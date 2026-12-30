"""Freeze public validation input and check evidence outside the test process."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import posixpath
import secrets
import shutil
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory

from core.candidate import candidate


@dataclass(frozen=True)
class PublicPreparation:
    """Trusted repository profile for generating public build artifacts."""

    argv: tuple[str, ...]
    output_directory: str
    timeout: int = 120


_HARNESS = r"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

with tempfile.TemporaryDirectory() as temp:
    report = Path(temp) / "junit.xml"
    collection = Path(temp) / "collection.json"
    env = dict(os.environ, PYTEST_DISABLE_PLUGIN_AUTOLOAD="1")
    env.pop("PYTEST_ADDOPTS", None)
    options = ["-o", "addopts=", "-p", "no:cacheprovider", "-q"] + PYTEST_OPTIONS
    if LOCAL_VERIFY:
        # A trusted local snapshot may live under another project's TMP.
        # Keep pytest from collecting parent conftests and sibling worktrees.
        env.pop("PYTEST_PLUGINS", None)
        options.extend(["--rootdir=.", "--confcutdir=."])
        if not any(Path(name).is_file() for name in
                   ("pytest.toml", ".pytest.toml", "pytest.ini", ".pytest.ini", "pyproject.toml", "tox.ini", "setup.cfg")):
            config = Path(temp) / "pytest.ini"
            config.write_text("[pytest]", encoding="utf-8")
            options.extend(["-c", str(config)])
    collector = '''
import json
from pathlib import Path
import sys
import pytest
class Collection:
    def pytest_collection_finish(self, session):
        Path(sys.argv[1]).write_text(json.dumps([item.nodeid for item in session.items]), encoding="utf-8")
raise SystemExit(pytest.main(sys.argv[2:], plugins=[Collection()]))
'''
    collected = subprocess.run(
        [sys.executable, "-I", "-B", "-c", collector, str(collection),
         *options, "--collect-only", *sys.argv[2:]], env=env,
    )
    if collected.returncode:
        sys.exit(collected.returncode)
    if COLLECTION_NOTICE:
        print(COLLECTION_NOTICE, flush=True)
    runner = ["-m", "pytest"]
    failure_path = Path(temp) / "failure.json"
    if REPRO_MODE:
        runner = ["-c", '''
import json, sys, pytest
from pathlib import Path
class Observe:
    def pytest_runtest_makereport(self, item, call):
        if call.excinfo is None:
            return
        exc = call.excinfo
        frames = [entry for entry in exc.traceback if Path(str(entry.path)).name == "test_issue2pr_frozen.py"]
        info = dict(phase=call.when, error=exc.typename, line=frames[-1].lineno+1 if frames else None,
                    origin=bool(frames and str(exc.traceback[-1].path)==str(frames[-1].path)),
                    missing_exception=exc.typename=="Failed" and "DID NOT RAISE" in str(exc.value))
        # Record only the immediate call into the checkout, never exception text or locals.
        for caller, callee in zip(exc.traceback, exc.traceback[1:]):
            if frames and caller is frames[-1]:
                path = Path(str(callee.path)).resolve()
                if path.is_relative_to(Path.cwd()) and path.suffix == ".py":
                    info["callee"] = callee.name
                    info["source"] = path.relative_to(Path.cwd()).as_posix()
        Path(sys.argv[1]).write_text(json.dumps(info), encoding="utf8")
raise SystemExit(pytest.main(sys.argv[2:], plugins=[Observe()]))
''', str(failure_path)]
    result = subprocess.run(
        [sys.executable, "-I", "-B", *runner, *options, "--junitxml", str(report), *sys.argv[2:]], env=env,
    )
    try:
        if (not report.is_file() or report.stat().st_size > 4_000_000
                or not collection.is_file() or collection.stat().st_size > 4_000_000):
            raise ValueError("missing or oversized report")
        expected = json.loads(collection.read_text(encoding="utf-8"))
        suites = ET.parse(report).getroot().findall("./testsuite")
        cases = [case for suite in suites for case in suite.findall("testcase")]
        declared = sum(int(suite.attrib["tests"]) for suite in suites)
        if not isinstance(expected, list) or not expected or declared != len(cases) or declared != len(expected):
            raise ValueError("inconsistent report")
        passed = sum(not any(case.find(tag) is not None for tag in
                             ("failure", "error", "skipped")) for case in cases)
        failed = sum(int(suite.attrib["failures"]) + int(suite.attrib["errors"]) for suite in suites)
        stats = dict(cases=declared, collected=len(expected), passed=passed, failed=failed)
        if REPRO_MODE and failure_path.is_file() and failure_path.stat().st_size <= 4096:
            stats["failure"] = json.loads(failure_path.read_text(encoding="utf8"))
        print(sys.argv[1] + json.dumps(stats), flush=True)
        sys.exit(result.returncode or (0 if passed > 0 and failed == 0 else 5))
    except (OSError, ValueError, KeyError, ET.ParseError):
        sys.exit(result.returncode or 5)
"""


def _paths(workspace: Path) -> list[str]:
    result = subprocess.run(
        ["git", "-C", str(workspace), "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        capture_output=True, check=True, timeout=30,
    )
    return sorted(set(result.stdout.decode("utf-8").split("\0")) - {""})


def _gitlinks(workspace: Path) -> dict[str, bytes]:
    result = subprocess.run(
        ["git", "-C", str(workspace), "ls-files", "--stage", "-z"],
        capture_output=True, check=True, timeout=30,
    )
    links = {}
    for entry in result.stdout.split(b"\0"):
        if entry.startswith(b"160000 "):
            metadata, relative = entry.split(b"\t", 1)
            _, commit, stage = metadata.split()
            if stage != b"0":
                raise ValueError("公开验证拒绝存在冲突的 Git 子模块")
            links[relative.decode("utf-8")] = commit
    return links


def _link_target(workspace: Path, path: Path, relative: str) -> str:
    target = os.readlink(path)
    joined = posixpath.normpath(posixpath.join(posixpath.dirname(relative), target))
    if (not target or "\\" in target or ":" in target or target.startswith("/")
            or joined == ".." or joined.startswith("../")
            or any(part.lower() == ".git" for part in target.split("/"))):
        raise ValueError(f"公开验证拒绝指向工作区外或 Git 元数据的链接：{relative}")
    try:
        resolved = path.resolve().relative_to(workspace)
    except (OSError, RuntimeError, ValueError):
        raise ValueError(f"公开验证无法安全解析链接：{relative}") from None
    if any(part.lower() == ".git" for part in resolved.parts):
        raise ValueError(f"公开验证拒绝指向 Git 元数据的链接：{relative}")
    return target


def _manifest(workspace: Path, paths: list[str], gitlinks: dict[str, bytes],
              snapshot: Path | None = None, *, workers: int = 1) -> tuple[str, list[str]]:
    digest = hashlib.sha256()
    present = []

    def entry(relative):
        path = workspace / relative
        if path.parent.resolve() != path.parent:
            raise ValueError(f"公开验证拒绝通过链接目录读取文件：{relative}")
        try:
            mode = path.lstat().st_mode
        except FileNotFoundError:
            return None
        if relative in gitlinks:
            if not stat.S_ISDIR(mode) or path.resolve() != path or any(path.iterdir()):
                raise ValueError(f"公开验证仅支持未初始化的空子模块目录：{relative}")
            kind, data = b"gitlink", gitlinks[relative]
        elif stat.S_ISLNK(mode):
            target = _link_target(workspace, path, relative)
            kind, data = b"link", os.fsencode(target)
        elif stat.S_ISREG(mode):
            kind, data = b"file", path.read_bytes()
        else:
            raise ValueError(f"公开验证暂不支持非普通文件：{relative}")
        if snapshot is not None:
            dest = snapshot / relative
            dest.parent.mkdir(parents=True, exist_ok=True)
            if kind == b"gitlink":
                dest.mkdir()
            elif kind == b"link":
                dest.symlink_to(target, target_is_directory=path.is_dir())
            else:
                dest.write_bytes(data)
                shutil.copymode(path, dest)
        return relative.encode("utf-8") + b"\0" + kind + b"\0" + hashlib.sha256(data).digest()

    def consume(batch, entries):
        # executor.map preserves path order. No worker updates the shared hash.
        for relative, record in zip(batch, entries):
            if record is not None:
                present.append(relative)
                digest.update(record)

    if workers > 1:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for offset in range(0, len(paths), 256):
                batch = paths[offset:offset + 256]
                consume(batch, pool.map(entry, batch))
    else:
        consume(paths, map(entry, paths))
    return digest.hexdigest(), present


def _snapshot_entries(snapshot: Path) -> dict[str, int]:
    return {path.relative_to(snapshot).as_posix(): path.lstat().st_mode
            for path in snapshot.rglob("*")}


def verify_public(workspace: Path, test_paths: list[str], sandbox, *,
                  base_commit: str | None = None, expected_tree: str | None = None,
                  pythonpath: tuple[str, ...] = (".",), load_conftest: bool = True,
                  timeout: int = 60, preparation: PublicPreparation | None = None,
                  repro: bytes | None = None, progress=None,
                  expected_python: str | None = None, node=None) -> tuple[int, str, dict]:
    """Report counts detect ordinary empty/aborted runs, not malicious pytest."""
    marker = f"PUBLIC_JUNIT_{secrets.token_hex(12)}="
    python = "python" if sandbox else sys.executable
    options = ["-o", "pythonpath=" + " ".join(pythonpath)]
    if repro is not None:
        # Keep the failing assertion visible within the sandbox output limit.
        options.append("--tb=short")
    if not load_conftest:
        options.append("--noconftest")
    streaming = {}
    notice = ""
    if progress is not None and sandbox and not node:
        from core.sandbox import DockerSandbox
        if isinstance(sandbox, DockerSandbox):
            notice = f"COLLECTION_FINISHED_{secrets.token_hex(12)}"
            seen = False

            def on_line(line):
                # Untrusted container output only affects the UI, never the verdict.
                nonlocal seen
                if not seen and line == notice:
                    seen = True
                    progress("Docker 独立收集结束，执行测试并生成 JUnit 报告")

            streaming["on_line"] = on_line
    harness = f"LOCAL_VERIFY = {sandbox is None}\nREPRO_MODE = {repro is not None}\nPYTEST_OPTIONS = {options!r}\nCOLLECTION_NOTICE = {notice!r}\n" + _HARNESS
    if expected_python is not None:
        harness = ("import sys\nif '%d.%d'%sys.version_info[:2] != " + repr(expected_python)
                   + ": sys.exit('Runner Python version mismatch')\n" + harness)
    argv = [python, "-I", "-B", "-c", harness, marker, *test_paths]
    if node:
        from core.quick_node import command
        if not sandbox or preparation:
            raise ValueError("Node 仅允许只读 Docker 验证")
        argv = command(node, test_paths, marker)
    notify = progress or (lambda message: None)
    paths = _paths(workspace)
    gitlinks = _gitlinks(workspace)
    preparation_evidence = None
    with TemporaryDirectory(prefix="issue-to-pr-verify-") as directory:
        snapshot = Path(directory).resolve()
        # The Docker runner's unprivileged UID needs to traverse this directory.
        snapshot.chmod(0o755)
        workers = 8 if os.name == "nt" and len(paths) >= 256 else 1
        notify(f"复制验证快照并计算摘要（{len(paths)} 个路径）")
        before, present = _manifest(workspace, paths, gitlinks, snapshot, workers=workers)
        notify("核对快照摘要和 Git 目录树")
        if (before, present) != _manifest(snapshot, paths, gitlinks, workers=workers):
            return 1, "公开验证快照与工作区清单不一致", {
                "snapshot_sha256": before, "snapshot_unchanged": False,
            }
        if base_commit and candidate(workspace, base_commit, snapshot=snapshot).tree != expected_tree:
            return 1, "公开验证快照与候选 Git tree 不一致", {
                "snapshot_sha256": before, "snapshot_unchanged": False,
            }
        prepared_paths = paths
        expected_snapshot = (before, present)
        if preparation:
            if sandbox is None:
                raise ValueError("公开验证准备仅支持 Docker")
            prefix = Path(preparation.output_directory).as_posix()
            if (prefix != preparation.output_directory or any(part in {"", ".", "..", ".git"}
                    or ":" in part or "\\" in part for part in prefix.lower().split("/"))):
                raise ValueError("公开验证准备路径不安全")
            entries = _snapshot_entries(snapshot)
            result = sandbox.run(snapshot, preparation.argv, workdir=snapshot,
                                 read_only_workspace=False, timeout=preparation.timeout)
            after = _snapshot_entries(snapshot)
            added = sorted(set(after) - set(entries))
            try:
                intact = (all(after.get(path) == mode for path, mode in entries.items())
                          and (before, present) == _manifest(snapshot, paths, gitlinks)
                          and all((path == prefix or path.startswith(prefix + "/"))
                                  and (stat.S_ISREG(after[path]) or stat.S_ISDIR(after[path]))
                                  for path in added))
            except (OSError, RuntimeError, ValueError):
                intact = False
            preparation_evidence = {
                "argv": list(preparation.argv), "image_id": result.image_id,
                "exit_code": result.exit_code, "generated_paths": added, "output": result.output,
            }
            if result.exit_code or not intact:
                return result.exit_code or 1, result.output, {
                    "snapshot_sha256": before, "snapshot_unchanged": intact,
                    "preparation": preparation_evidence,
                }
            prepared_paths = sorted(set(paths) | {path for path in added if stat.S_ISREG(after[path])})
            expected_snapshot = _manifest(snapshot, prepared_paths, gitlinks, workers=workers)
        if repro is not None:
            if not sandbox or preparation or test_paths != [node.frozen if node else "test_issue2pr_frozen.py"]:
                raise ValueError("复现测试只允许单独在 Docker 中验证")
            with (snapshot / test_paths[0]).open("xb") as stream:
                stream.write(repro)
            prepared_paths = sorted([*paths, test_paths[0]])
            expected_snapshot = _manifest(snapshot, prepared_paths, gitlinks, workers=workers)
        expected_entries = _snapshot_entries(snapshot)
        if streaming:
            notify(f"Docker 加载依赖并独立收集测试（含执行共限时 {timeout} 秒）")
        else:
            notify(f"{'Docker' if sandbox else '本机'} 加载依赖、收集并执行测试（时限 {timeout} 秒）")
        if sandbox:
            cwd = snapshot / node.package if node else snapshot
            result = sandbox.run(snapshot, argv, workdir=cwd, read_only_workspace=True, timeout=timeout, **streaming)
            code, output = result.exit_code, result.output
            if notice:
                output = output.replace(notice + "\n", "")
            image_id = getattr(result, "image_id", None)
        else:
            try:
                result = subprocess.run(argv, cwd=snapshot, capture_output=True, text=True,
                                        encoding="utf-8", errors="replace", timeout=timeout)
                code, output = result.returncode, result.stdout + result.stderr
            except subprocess.TimeoutExpired:
                code, output = 124, "可信本地验证超时"
            image_id = None
        notify("复核快照和原工作区有无变化")
        try:
            unchanged = (_snapshot_entries(snapshot) == expected_entries
                         and expected_snapshot == _manifest(snapshot, prepared_paths, gitlinks, workers=workers)
                         and paths == _paths(workspace)
                         and gitlinks == _gitlinks(workspace)
                         and (before, present) == _manifest(workspace, paths, gitlinks, workers=workers))
        except (OSError, RuntimeError, ValueError):
            unchanged = False
        if preparation_evidence and preparation_evidence["image_id"] != image_id:
            unchanged = False
    matches = [line[len(marker):] for line in output.splitlines() if line.startswith(marker)]
    try:
        counts = json.loads(matches[0]) if len(matches) == 1 else {}
    except ValueError:
        counts = {}
    valid = (isinstance(counts, dict) and type(counts.get("cases")) is int
             and type(counts.get("collected")) is int and counts["collected"] == counts["cases"]
             and type(counts.get("passed")) is int and type(counts.get("failed")) is int
             and counts["cases"] >= counts["passed"] > 0 and counts["failed"] == 0)
    evidence = {"selected_paths": test_paths, "snapshot_sha256": before, "snapshot_unchanged": unchanged,
                "junit": counts if valid else None, "runner_image_id": image_id,
                "execution_mode": "docker" if sandbox else "trusted_local"}
    if node:
        evidence.update(runner=node.runner, package=node.package, test_argv=argv,
                        count_source="node-tap" if node.runner == "node" else "runner-json")
    if not valid and isinstance(counts, dict) and counts:
        evidence["observed_counts"] = counts
    if repro is not None:
        evidence["repro_sha256"] = hashlib.sha256(repro).hexdigest()
        evidence["observed_counts"] = counts
    if preparation_evidence:
        evidence["preparation"] = preparation_evidence
        evidence["prepared_snapshot_sha256"] = expected_snapshot[0]
    return code or (0 if unchanged and valid else 1), output or "(无测试输出)", evidence
