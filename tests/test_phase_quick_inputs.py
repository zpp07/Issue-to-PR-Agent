import hashlib
import json
from types import SimpleNamespace as NS
from urllib.error import HTTPError

import pytest

from core import quick_inputs as inputs
from core import quick_cli as cli
from core.github import GitHubAPI, GitHubError
from core.interactive import Assistant
from core.quick_report import last_result
from tests.test_phase_interactive import API, Fake
from tests.test_phase_quick_cli import checkout, FixtureRunner, URL


class Denied:
    def __init__(self, code=403, remaining="0"):
        self.code, self.remaining = code, remaining

    def open(self, request, **kwargs):
        raise HTTPError(request.full_url, self.code, "", {"X-RateLimit-Remaining":self.remaining}, None)


def test_public_cache_is_bounded_and_scoped(tmp_path, monkeypatch):
    clock = [10000]
    monkeypatch.setattr(inputs, "time", NS(time=lambda: clock[0]))
    issue, _ = inputs.resolve_issue(API(), tmp_path, "a/b", 31)
    api = GitHubAPI(opener=Denied())
    assert inputs.resolve_issue(api, tmp_path, "A/B", 31)[0]["title"] == issue["title"]
    for repo, n in [("a/b", 44), ("other/b", 31)]:
        with pytest.raises(GitHubError):
            inputs.resolve_issue(api, tmp_path, repo, n)
    with pytest.raises(GitHubError):
        inputs.resolve_issue(api, tmp_path, "a/b", 31, refresh=True)
    clock[0] += 1800
    assert "403" in inputs.resolve_issue(api, tmp_path, "a/b", 31)[1]["refresh_error"]
    for denied in (Denied(403,"12"), Denied(401), Denied(404)):
        with pytest.raises(GitHubError):
            inputs.resolve_issue(GitHubAPI(opener=denied), tmp_path, "a/b", 31)
    with pytest.raises(GitHubError):
        inputs.resolve_issue(GitHubAPI("token", opener=Denied()), tmp_path, "a/b", 31)
    clock[0] += 7 * 86400
    with pytest.raises(GitHubError):
        inputs.resolve_issue(api, tmp_path, "a/b", 31)
    inputs.remember_public(tmp_path, "a/b", 31, issue)
    file = inputs.cache_path(tmp_path, "a/b", 31)
    file.write_text(file.read_text().replace("bug 31","fake"))
    assert inputs.cached_public(tmp_path, "a/b", 31) is None


def test_chat_403_no_previous_issue_or_charge(tmp_path):
    bot = Assistant(tmp_path, None, API(), Fake())
    bot.turn("/repo a/b")
    bot.turn("/issue 31")
    bot.api = GitHubAPI(opener=Denied())
    assert "403" in bot.turn("/issue 44")
    assert bot.s["number"] is None
    assert "未调用模型" in bot.turn("帮我分析这个 Issue 的技术难点和验收条件")
    assert bot.available() == 2 and not bot.s["chat"]
    bot.turn("/resume " + bot.id)
    assert "未调用模型" in bot.turn("继续")
    bot.api = API()
    assert "#44 " in bot.turn("/refresh")
    assert bot.s["number"] == 44
    bot.db.close()


def test_cli_to_chat_includes_issue_body_without_second_request(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "clone_public_repository", checkout)
    monkeypatch.setattr(cli.GitHubAPI, "from_env", lambda: API())
    assert cli.main(["fix",URL,"--output",str(tmp_path),"--inspect-only"]) == 0
    class Model(Fake):
        def create(self, **kw):
            assert "steps pytest" in kw["messages"][1]["content"]
            return super().create(**kw)
    bot = Assistant(tmp_path, None, GitHubAPI(opener=Denied()), Model(dict(content="验收条件")))
    bot.turn("/repo sample/package")
    assert "本地快照" in bot.turn("/issue 17")
    assert "关联 PR 和负责人未知" in bot.turn("/analyze")
    assert bot.turn("帮我分析这个 Issue") == "验收条件"
    assert bot.s["chat"]["calls"] == 1
    bot.db.close()


def test_focused_validation_and_last(tmp_path, monkeypatch):
    import sys
    from core.sandbox import DockerLimits
    monkeypatch.setattr(cli, "clone_public_repository", checkout)
    monkeypatch.setattr(cli.GitHubAPI, "from_env", lambda: API())
    runner = FixtureRunner()
    runner.image = "sha256:" + "f" * 64
    runner.limits = DockerLimits()
    monkeypatch.setattr(cli.quick_admission, "require_runtime", lambda paid: None)
    monkeypatch.setattr(cli, "prepare", lambda *_: runner)
    monkeypatch.setattr(cli, "make_client", lambda **kw: pytest.fail("paid call"))
    config = tmp_path / "profiles" / "sample--package.json"
    config.parent.mkdir()
    config.write_text(json.dumps(dict(repository="sample/package", image=runner.image,
        python=f"3.{sys.version_info.minor}", timeout=120, focus={"17":["tests/test_existing.py"]})))
    monkeypatch.setattr(cli, "preflight", lambda *_: pytest.fail("duplicate collection"))
    assert cli.main(["fix",URL,"--output",str(tmp_path),"--check","--focused"]) == 0
    assert "未导出" in last_result(tmp_path, diff=True)
    assert runner.limits.timeout == 120
    path, = tmp_path.glob("*/result.json")
    result = json.loads(path.read_bytes())
    assert result["baseline_verification"]["junit"]["passed"] == 1
    steps = [item["step"] for item in result["timings"]]
    assert "复核快照和原工作区有无变化" in steps
    assert all(item["seconds"] >= 0 for item in result["timings"])
    assert steps[-1] in (path.parent / "review.html").read_text(encoding="utf8")
    assert result["test_scope"] == "focused" and result["status"] == "baseline_passed"
    assert "未覆盖全仓" in (path.parent / "review.html").read_text(encoding="utf8")
    bot = Assistant(tmp_path, None, API(), Fake())
    bot.turn("/task " + path.parent.name)
    assert "没有 candidate.patch" in bot.turn("/diff")
    assert "没有 tests.log" in bot.turn("/test")
    bot.db.close()
    patch = path.parent / "candidate.patch"
    patch.write_bytes(b"abc")
    result.update(status="awaiting_diff_approval", diff_sha256=hashlib.sha256(b"abc").hexdigest())
    path.write_text(json.dumps(result))
    assert "abc" in last_result(tmp_path,diff=True)
    patch.write_bytes(b"modified")
    with pytest.raises(ValueError):
        last_result(tmp_path,diff=True)


def test_scope_cannot_inject_options_or_bypass_roots(tmp_path):
    root = checkout("sample/package", tmp_path)
    env = cli.discover(root)
    for name in ["../test.py", "--help", "tests/test_existing.py::test_existing", "buggy.py",
                 "tests/test_unknown.py", "tests/../test_x.py"]:
        with pytest.raises(ValueError):
            inputs.focused_environment(env, root, [name])


def test_parallel_manifest_preserves_order_and_detects_changes(tmp_path):
    from core.verification import _manifest
    src, dst = tmp_path / "src", tmp_path / "dst"
    src.mkdir()
    names = [f"dir{i%5}/file{i}.txt" for i in range(269)]
    for name in names:
        (src / name).parent.mkdir(exist_ok=True)
        (src / name).write_bytes(name.encode())
    paths = names + ["deleted.txt"]
    serial = _manifest(src, paths, {})
    assert _manifest(src, paths, {}, dst, workers=8) == serial
    assert _manifest(dst, paths, {}, workers=8) == serial
    (dst / names[257]).write_bytes(b"changed")
    assert _manifest(dst, paths, {}, workers=8) != serial
    assert _manifest(src, paths, {}) == serial
    with pytest.raises(ValueError, match="非普通文件"):
        _manifest(src, ["dir1"], {}, workers=8)


def test_progress_stops_on_error_and_records_elapsed(monkeypatch):
    from core import quick_progress
    import threading
    summary = {}
    seen = threading.Event()
    def observe(message, **kwargs):
        if "等待中" in message:
            seen.set()
    monkeypatch.setattr(quick_progress, "print", observe, raising=False)
    with pytest.raises(RuntimeError, match="offline"):
        with quick_progress.Progress(summary, "snapshot", interval=0.01) as progress:
            progress("docker")
            assert seen.wait(timeout=3)
            raise RuntimeError("offline")
    assert not progress.thread.is_alive()
    assert [step["step"] for step in summary["timings"]] == ["snapshot", "docker"]
    assert summary["timings"][-1]["seconds"] >= 0.01
