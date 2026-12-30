import hashlib
import json
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace as NS

import pytest

from core import quick_cli as cli
from core import quick_environment as env
from core.candidate import git_run
from core.policy import CommandPolicy
from core.sandbox import SandboxResult

URL = "https://github.com/sample/package/issues/17"


def checkout(name, parent, *, timeout=30, env=None):
    assert name == "sample/package"
    root = parent / "source"
    root.mkdir()
    (root / "buggy.py").write_bytes(b"x = 1\n")
    (root / "pytest.ini").write_bytes(b"[pytest]\n")
    (root / "tests").mkdir()
    (root / "tests/test_existing.py").write_bytes(b"def test_existing(): assert True\n")
    git_run(root, ["init"])
    git_run(root, ["add", "."])
    git_run(root, ["-c", "user.name=test", "-c", "user.email=t@example.com", "commit", "-m", "base"])
    return root


@pytest.mark.parametrize("url", ["http://github.com/x/y/issues/1", "https://github.com/x/y/pull/4",
                                URL + "/extra", URL.replace("github.com", "github.com@elsewhere"),
                                URL.replace("package", ".."), URL.replace("17", "0")])
def test_urls(url):
    with pytest.raises(ValueError):
        cli.issue_ref(url)
    assert cli.issue_ref(URL + "#issuecomment-123") == ("sample/package", 17)


def test_issue_snapshot_reusable_without_api(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "clone_public_repository", checkout)
    issue = dict(number=17, title="example", body=None, state="open", html_url=URL)
    monkeypatch.setattr(cli.GitHubAPI, "get_issue", lambda *_: dict(issue, repository="sample/package", body=""))
    args = ["fix", URL, "--inspect-only", "--output", str(tmp_path / "jobs")]
    assert cli.main(args) == 0
    first = next((tmp_path / "jobs").glob("*/result.json")).parent
    snapshot = first / "issue.json"
    assert json.loads((first / "result.json").read_bytes())["issue_sha256"] == hashlib.sha256(snapshot.read_bytes()).hexdigest()
    monkeypatch.setattr(cli.GitHubAPI, "from_env", lambda: pytest.fail("unexpected API call"))
    assert cli.main([*args, "--issue-json", str(snapshot)]) == 0
    second, = {f.parent for f in (tmp_path / "jobs").glob("*/result.json")} - {first}
    assert json.loads((second / "result.json").read_bytes())["issue_source"] == "local_snapshot"
    assert (second / "issue.json").read_bytes() == snapshot.read_bytes()
    raw = tmp_path / "raw.json"
    raw.write_text(json.dumps(issue), encoding="utf-8-sig")
    assert cli.read_issue_snapshot(raw, "sample/package", 17)["body"] == ""
    for bad in [dict(number=18), dict(html_url=URL.replace("sample", "other")),
                dict(repository="other/package"), dict(pull_request={}), dict(body=42), dict(title="")]:
        raw.write_text(json.dumps({**issue, **bad}))
        with pytest.raises(ValueError):
            cli.read_issue_snapshot(raw, "sample/package", 17)


def test_cli_retains_github_diagnostics(tmp_path, monkeypatch, capsys):
    detail = "GitHub API GET 返回 HTTP 403，GitHub 配额耗尽，重置时间 12-20 22:01:53 +0800"
    def denied(*args):
        raise cli.GitHubError(detail)
    monkeypatch.setattr(cli.GitHubAPI, "get_issue", denied)
    assert cli.main(["fix", URL, "--check", "--output", str(tmp_path)]) == 1
    assert detail in capsys.readouterr().err
    assert json.loads(next(tmp_path.glob("*/result.json")).read_bytes())["github_error"] == detail


def test_layout_and_limits(tmp_path):
    root = checkout("sample/package", tmp_path)
    (root / "src").mkdir()
    (root / "pyproject.toml").write_text('[project]\nrequires-python=">=3.12"')
    git_run(root, ["add", "."])
    profile = env.discover(root)
    assert (profile.python, profile.tests, profile.pythonpath) == ("3.12", ["tests"], (".", "src"))
    with pytest.raises(ValueError):
        env.discover(root, "3.10")
    with pytest.raises(RuntimeError):
        env.check_size(root, 0)
    with pytest.raises(RuntimeError):
        env.check_space(root, 10**12)


def test_pytest_scope(tmp_path):
    root = checkout("sample/package", tmp_path)
    for folder in ("component", ".agents"):
        (root / folder).mkdir()
        (root / folder / "test_other.py").touch()
    git_run(root, ["add", "."])
    assert env.discover(root).tests == ["tests"]
    config = root / "pyproject.toml"
    config.write_text('[tool.pytest.ini_options]\ntestpaths=["component"]')
    git_run(root, ["add", "."])
    assert env.discover(root).tests == ["component"]
    config.write_text('[tool.pytest.ini_options]\ntestpaths=["../external"]')
    with pytest.raises(ValueError):
        env.discover(root)


@pytest.mark.parametrize("bad", ["../other.py", "tests/test_existing.py", "setup.py", ".github/a.py",
                                "conf.toml", "conftest.py", "@x.py", "other\\x.py"])
def test_scope(tmp_path, bad):
    root = checkout("sample/package", tmp_path)
    plan = {"affected_files": ["buggy.py", bad], "allowed_commands": []}
    with pytest.raises(ValueError):
        cli.select_target(plan, root, CommandPolicy())
    with pytest.raises(ValueError):
        cli.select_target(dict(plan, affected_files=["buggy.py"], allowed_commands=[["git", "push"]]),
                          root, CommandPolicy())


def response(name, **args):
    call = NS(id=name, type="function", function=NS(name=name, arguments=json.dumps(args)))
    return NS(usage=NS(prompt_tokens=25, completion_tokens=5),
              choices=[NS(message=NS(content=None, tool_calls=[call]))])


class FixtureRunner:
    image = "fixture"
    def require_available(self):
        pass

    def command_runner(self, workspace):
        return lambda *a, **kw: pytest.fail("unexpected agent command")

    def run(self, workspace, argv, **kwargs):
        # Only the synthetic files created above, never a downloaded checkout.
        assert kwargs["read_only_workspace"]
        assert workspace.joinpath("buggy.py").read_text().strip() in ("x = 1", "x = 2")
        proc = subprocess.run([sys.executable, *argv[1:]], cwd=workspace, capture_output=True,
                              text=True, encoding="utf-8", errors="replace", timeout=30)
        return SandboxResult(proc.returncode, proc.stdout + proc.stderr, image_id=self.image)


@pytest.mark.parametrize("mode", ["auto", "failed", "decline", "inspect", "check", "blocked"])
def test_cli_real_product(tmp_path, monkeypatch, mode):
    monkeypatch.setattr(cli, "clone_public_repository", checkout)
    monkeypatch.setattr(cli.GitHubAPI, "get_issue", lambda self, repo, n: dict(
        repository=repo, number=n, title="fix", body="x should be 2", html_url=URL, state="open"))
    runner = FixtureRunner()
    if mode == "blocked":
        runner.run = lambda *a, **kw: SandboxResult(2, "missing dependency")
    def prepare(*args):
        assert mode != "inspect"
        return runner
    monkeypatch.setattr(cli.quick_admission, "require_runtime", lambda paid: None)
    monkeypatch.setattr(cli, "prepare", prepare)
    expected = 3 if mode == "failed" else 2
    replies = iter([
        response("plan_finish", goal="fix", affected_files=["buggy.py", "test_new.py"],
                 steps=["repair"], risks=["minimal"], allowed_commands=[]),
        response("replace_text", path="buggy.py", old="x = 1", new="x = 2"),
        response("write_file", path="test_new.py",
                 content=f"def test_new():\n    import buggy\n    assert buggy.x == {expected}\n"),
        response("finish", result="fixed"),
        response("review_finish", passed=True, issues=[]),
    ])
    def client(**kwargs):
        assert mode in ("auto", "failed", "decline")
        return NS(chat=NS(completions=NS(create=lambda **kw: next(replies))))
    monkeypatch.setattr(cli, "make_client", client)
    monkeypatch.setattr("builtins.input", lambda prompt: "n")
    flags = {"decline": [], "inspect": ["--inspect-only"], "check": ["--check"]}.get(mode, ["--auto"])
    code = cli.main(["fix", URL, "--output", str(tmp_path), "--python", f"3.{sys.version_info.minor}", "--min-free-mib", "1", *flags])
    out, = (f.parent for f in tmp_path.glob("*/result.json"))
    result = json.loads((out / "result.json").read_text(encoding="utf-8"))
    assert not list(out.glob("checkout-*"))
    patch = out / "candidate.patch"
    assert patch.exists() == (mode == "auto")
    if mode == "auto":
        assert code == 0 and result["status"] == "awaiting_diff_approval"
        assert hashlib.sha256(patch.read_bytes()).hexdigest() == result["diff_sha256"]
        assert "2 passed" in (out / "tests.log").read_text(encoding="utf-8")
        replica = checkout("sample/package", tmp_path)
        git_run(replica, ["apply", str(patch)])
        assert (replica / "test_new.py").is_file()
    else:
        assert code == {"decline": 2, "inspect": 0, "check": 0}.get(mode, 1)
        if mode == "failed":
            assert result["status"] == "validation_failed"




def test_cache_limit_and_custom_image(monkeypatch):
    monkeypatch.setattr(env.DockerSandbox, "require_available", lambda self: None)
    calls = []
    def command(argv, **kw):
        calls.append(argv)
        return NS(returncode=int("inspect" in argv), stdout="img-a\nimg-b\n")
    monkeypatch.setattr(env.subprocess, "run", command)
    profile = env.Environment("3.11", ["tests"], (".",), [])
    with pytest.raises(env.DockerUnavailable, match="缓存上限"):
        env.prepare(profile, None, 2)
    with pytest.raises(env.DockerUnavailable, match="指定"):
        env.prepare(profile, "my-runner:v1", 2)
    assert all("build" not in argv for argv in calls)


def test_runner_no_repository_build_context(monkeypatch):
    monkeypatch.setattr(env.DockerSandbox, "require_available", lambda self: None)
    built = []
    def command(argv, **kw):
        if "build" in argv:
            assert argv[-1] == "-"
            assert "COPY" not in kw["input"] and "ADD" not in kw["input"]
            built.append(kw["input"])
        if "inspect" in argv:
            return NS(returncode=0 if built else 1, stdout="sha256:" + "2" * 64)
        return NS(returncode=0, stdout="")
    monkeypatch.setattr(env.subprocess, "run", command)
    profile = env.Environment("3.11", ["tests"], (".",), [])
    assert env.prepare(profile, None, 2).image == "sha256:" + "2" * 64
    assert len(built) == 1
