"""Conservative Python discovery. No project scripts or install hooks run on the host."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
import shutil
import subprocess
try:
    import tomllib
except ImportError:
    import tomli as tomllib

from packaging.specifiers import SpecifierSet

from core.candidate import git_run
from core.sandbox import DockerSandbox, DockerUnavailable

VERSIONS = ("3.11", "3.12", "3.13", "3.10")
LABEL = "io.issue2pr.quick=v1"


@dataclass(frozen=True)
class Environment:
    python: str
    tests: list[str]
    pythonpath: tuple[str, ...]
    manifests: list[str]


def discover(root: Path, python: str | None = None) -> Environment:
    files = set(git_run(root, ["ls-files", "-z"]).stdout.split("\0")) - {""}

    def read(name):
        path = root / name
        if name not in files:
            return ""
        if path.resolve() != path or path.stat().st_size > 512_000:
            raise ValueError(f"配置文件不是普通小文件: {name}")
        return path.read_text(encoding="utf-8-sig").strip()

    config = tomllib.loads(read("pyproject.toml"))
    project = config.get("project", {})
    if not isinstance(project, dict) or not isinstance(project.get("requires-python", ""), str):
        raise ValueError("pyproject.toml 的 project 配置无效")
    spec = SpecifierSet(project.get("requires-python", ""))
    pin = read(".python-version").splitlines()
    preferred = re.fullmatch(r"(3\.\d+)(?:\.\d+)?", pin[0]) if pin else None
    versions = [python] if python else list(VERSIONS)
    if not python and preferred:
        versions = [preferred[1]]
    selected = next((v for v in versions if v in VERSIONS and spec.contains(v + ".0")), None)
    if not selected:
        raise ValueError("没有兼容的 Python 小版本，请核对 requires-python 和 .python-version")
    names = ("pyproject.toml", "setup.cfg", "setup.py", "requirements.txt",
             "requirements-dev.txt", "uv.lock", "poetry.lock", "tox.ini", "pytest.ini")
    manifests = [f for f in names if f in files]
    tests = sorted(f for f in files if not any(p.startswith(".") for p in f.split("/"))
                   and re.fullmatch(r"(?:[^/]+/)*(?:test_[^/]+|[^/]+_test)\.py", f))
    if not tests:
        raise ValueError("没有找到 pytest 的 test_*.py 或 *_test.py，未调用模型")
    options = config
    for key in ("tool", "pytest", "ini_options"):
        options = options.get(key, {}) if isinstance(options, dict) else {}
    declared = options.get("testpaths", []) if isinstance(options, dict) else []
    if isinstance(declared, str):
        declared = declared.split()
    if not isinstance(declared, list) or not all(isinstance(p, str) for p in declared):
        raise ValueError("pytest testpaths 配置无效")
    roots = [p.removeprefix("./").rstrip("/") for p in declared]
    if not roots:
        roots = [p for p in ("test", "tests") if any(f.startswith(p + "/") for f in tests)]
    if roots and "." not in roots:
        if any(not p or not any(f == p or f.startswith(p + "/") for f in tests) for p in roots):
            raise ValueError("testpaths 必须指向存在的 pytest 文件或目录，暂不支持通配符")
        tests = [f for f in tests if any(f == p or f.startswith(p + "/") for p in roots)]
    # Directory selectors keep argv short. Do not accept options, node IDs or symlinks.
    selectors = set()
    for test in tests:
        path = root / test
        if (test.startswith(("-", "@")) or ":" in test or "\\" in test
                or not test.isprintable() or path.resolve() != path or not path.is_file()):
            raise ValueError("存在不安全的测试路径")
        selectors.add(next((p for p in roots if test.startswith(p + "/")), test))
    if sum(map(len, selectors)) > 12000:
        raise ValueError("测试入口过多，暂不支持此仓库布局")
    src = root / "src"
    paths = (".", "src") if src.is_dir() and src.resolve() == src else (".",)
    return Environment(selected, sorted(selectors), paths, manifests)


def check_space(path: Path, minimum_mib: int) -> None:
    if shutil.disk_usage(path).free < minimum_mib * 2**20:
        raise RuntimeError(f"任务目录可用空间不足，至少保留 {minimum_mib} MiB")


def check_size(root: Path, max_mib: int) -> None:
    size = 0
    for path in root.rglob("*"):
        if not path.is_symlink() and path.is_file():
            size += path.stat().st_size
            if size > max_mib * 2**20:
                raise RuntimeError(f"浅克隆超过 {max_mib} MiB，停止创建工作区")


class QuickSandbox(DockerSandbox):
    def container_argv(self, *args, **kwargs):
        argv = super().container_argv(*args, **kwargs)
        argv[2:2] = ["--env", "HOME=/tmp"]
        return argv


def prepare(env: Environment, image: str | None, max_images: int) -> DockerSandbox:
    if env.python not in VERSIONS or (image is not None and not re.fullmatch(r"[a-zA-Z0-9][\w.:/@-]*", image)):
        raise ValueError("Runner 参数不合法")
    tag = image or f"issue2pr-quick:py{env.python}-v1"
    sandbox = DockerSandbox(tag)
    sandbox.require_available()

    def docker(*args, **kwargs):
        return subprocess.run([sandbox.docker_binary, *args], capture_output=True,
                              text=True, encoding="utf-8", errors="replace", **kwargs)

    def inspect():
        return docker("image", "inspect", "--format", "{{.Id}}", tag, timeout=15)

    found = inspect()
    if found.returncode:
        if image:
            raise DockerUnavailable("指定的可信镜像不在本机，请先准备镜像")
        listing = docker("image", "ls", "--filter", "label=" + LABEL, "--quiet", timeout=15, check=True)
        if len(set(listing.stdout.split())) >= max_images:
            raise DockerUnavailable("已达到轻量镜像缓存上限，请检查 docker image ls 或指定已有 --image")
        # stdin Dockerfile only. Never expose checkout, credentials or project build steps to BuildKit.
        recipe = f"""FROM public.ecr.aws/docker/library/python:{env.python}-slim
RUN python -m pip install --no-cache-dir --only-binary=:all: pytest==8.3.5 ruff==0.11.2
LABEL {LABEL}
USER 65532:65532
WORKDIR /workspace
"""
        print(f"首次构建 {tag}，需要联网下载 Python 基础镜像、pytest 和 ruff", flush=True)
        built = docker("build", "-t", tag, "-", input=recipe, timeout=360)
        if built.returncode:
            raise DockerUnavailable("轻量镜像构建失败，请检查 AWS Public ECR、PyPI 网络或使用 --image")
        found = inspect()
    digest = found.stdout.strip()
    if found.returncode or not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
        raise DockerUnavailable("无法固定 Runner 镜像 ID")
    return QuickSandbox(digest)


def preflight(sandbox: DockerSandbox, root: Path, env: Environment, output: Path) -> int:
    # Same isolated interpreter, pytest settings and import paths as public verification.
    probe = ("import sys,os; assert '%d.%d'%sys.version_info[:2]==" + repr(env.python)
             + "; os.environ['PYTEST_DISABLE_PLUGIN_AUTOLOAD']='1'; "
             "os.environ.pop('PYTEST_ADDOPTS',None); import pytest\n"
             "class Count:\n n=0\n def pytest_collection_finish(self,session): self.n=len(session.items)\n"
             "c=Count(); code=pytest.main(sys.argv[1:], plugins=[c]); "
             "print('ISSUE2PR_COUNT',c.n); sys.exit(code)")
    result = sandbox.run(root, ["python", "-I", "-B", "-c", probe, "--collect-only", "-q",
                                "-p", "no:cacheprovider", "-o", "addopts=", "-o",
                                "pythonpath=" + " ".join(env.pythonpath), *env.tests],
                         read_only_workspace=True)
    (output / "collection.log").write_text(result.output, encoding="utf-8")
    if result.timed_out or result.exit_code == 124:
        raise RuntimeError("Docker 收集测试超时，未调用模型。请查看 collection.log，"
                           "可用 --test-timeout 300 调整时限（最多 900 秒）")
    if result.exit_code:
        missing = re.search(r"ModuleNotFoundError: No module named '([A-Za-z0-9_.]{1,120})'", result.output)
        hint = f"未找到模块 {missing[1]}。" if missing else ""
        raise RuntimeError(f"pytest 收集失败（退出码 {result.exit_code}），未调用模型。"
                           f"{hint}请查看 collection.log，缺依赖时使用含依赖的可信 --image")
    matches = re.findall(r"^ISSUE2PR_COUNT (\d+)$", result.output, re.M)
    if len(matches) != 1 or int(matches[0]) <= 0:
        raise RuntimeError("无法确认基线测试数量")
    return int(matches[0])
