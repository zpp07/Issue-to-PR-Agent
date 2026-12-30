import json
import sys
from types import SimpleNamespace

import pytest

from core import quick_cache, quick_control, quick_jobs
from core.candidate import git_run
from core.interactive import Assistant
from core.verification import verify_public
from tests.test_phase_interactive import API, Fake
from tests.test_phase_quick_cli import checkout, FixtureRunner


def test_cache_restores_only_checked_head(tmp_path, monkeypatch):
    root = checkout("sample/package", tmp_path)
    head = git_run(root, ["rev-parse", "HEAD"]).stdout.strip()
    cache = tmp_path / "cache"
    scratch = tmp_path / "work"
    scratch.mkdir()
    (root / ".git/shallow").write_text(head + "\n", encoding="ascii")
    calls = []

    def clone(*args, **kwargs):
        calls.append(args)
        return root

    def run(refresh=False):
        state = {}
        folder = quick_cache.checkout("sample/package", scratch, cache, {}, clone, state, refresh)
        return folder, state["repository_cache"]

    assert run() == (root, "miss")
    monkeypatch.setattr(quick_cache, "remote_head", lambda *_: (head, "main"))
    (root / "buggy.py").write_text("local edit")
    folder, source = run()
    assert source == "hit" and len(calls) == 1
    assert (folder / "buggy.py").read_text() == "x = 1\n"
    assert git_run(folder, ["rev-parse", "HEAD"]).stdout.strip() == head
    assert not git_run(folder, ["status", "--porcelain"]).stdout
    assert not (folder / ".git/objects/info/alternates").exists()
    assert git_run(folder, ["remote", "get-url", "origin"]).stdout.strip() == "https://github.com/sample/package.git"
    pack, = cache.glob("*.pack")
    pack.write_bytes(b"broken")
    assert run() == (root, "miss")
    assert list(scratch.iterdir()) == [folder]
    monkeypatch.setattr(quick_cache, "remote_head", lambda *_: ("1"*40, "main"))
    assert run() == (root, "miss")
    assert run(refresh=True) == (root, "refresh")
    assert len(calls) == 4


def test_snapshot_rejects_wrong_interpreter(tmp_path):
    root = checkout("sample/package", tmp_path)
    code, output, evidence = verify_public(root, ["tests"], FixtureRunner(), expected_python="0.0")
    assert code and "version mismatch" in output and not evidence["junit"]


@pytest.fixture
def bot(tmp_path, monkeypatch):
    session = Assistant(tmp_path, lambda *_: True, API(), Fake({"content":"OK"}), background=True)
    session.turn("/repo a/b")
    session.turn("/issue 31")
    proc = SimpleNamespace(code=None)
    proc.poll = lambda: proc.code

    def start(argv, **kwargs):
        proc.argv = argv
        kwargs["stdout"].write("复制验证快照\n".encode())
        return proc

    monkeypatch.setattr(quick_jobs.subprocess, "Popen", start)
    yield session, proc
    session.db.close()


def complete(bot, proc, **data):
    key = bot.s["background"]["key"]
    folder = bot.root / key
    folder.mkdir()
    payload = dict(issue="https://github.com/A/B/issues/31", status="cancelled", elapsed_seconds=3, **data)
    (folder / "result.json").write_text(json.dumps(payload))
    proc.code = 2
    return key


def test_free_check_and_cancel(bot):
    b, proc = bot
    assert "后台任务" in b.turn("/check focused")
    assert "--check" in proc.argv and "--focused" in proc.argv and "--auto" not in proc.argv
    assert "复制验证快照" in b.turn("/status")
    assert "复制验证快照" in b.turn("跑完了吗？")
    assert not b.s["chat"]
    assert "复制验证快照" in b.turn("/diff")
    assert "请先" in b.turn("/fix")
    assert "请先" in b.turn("/publish main")
    assert b.turn("hi") == "OK"
    assert "取消中" in b.turn("/cancel")
    assert quick_jobs.files(b.root, b.s["job"]).with_suffix(".cancel").exists()
    complete(b, proc)
    assert "cancelled" in b.turn("/wait")
    assert b.s["chat"]["calls"] == 1 and not b.s["repair"]
    assert "没有 candidate.patch" in b.turn("/diff")


def test_reserve_and_reconcile_once_even_after_selection_change(bot):
    b, proc = bot
    assert "预留" in b.turn("/fix focused")
    assert "--auto" in proc.argv and "--focused" in proc.argv
    assert b.available() == pytest.approx(.2)
    assert "请先" in b.turn("/budget 8")
    assert "预留" in b.turn("/cost")
    b.turn("/issue 44")
    assert b.turn("hi") == "OK"
    key = complete(b, proc, usage=dict(tokens=128, calls=2, estimated_rmb=.1))
    assert key in b.turn("/jobs")
    assert b.s["number"] == 44 and not b.s["job"]
    assert b.available() == pytest.approx(1.9 - b.s["chat"]["estimated_rmb"])
    b.turn("/jobs")
    assert b.s["repair"]["calls"] == 2
    b.resume(b.id)
    assert "background" not in b.s


def test_failed_launch_and_worker_crash(bot, monkeypatch):
    b, proc = bot
    with monkeypatch.context() as patch:
        def fail(*a, **kw):
            raise OSError("spawn")
        patch.setattr(quick_jobs.subprocess, "Popen", fail)
        with pytest.raises(OSError):
            b.turn("/fix")
        assert b.available() == 2 and not b.s.get("background")
    b.turn("/fix")
    proc.code = 1
    assert "异常" in b.turn("/jobs")
    assert b.s["repair"]["unknown"] == 1
    with pytest.raises(ValueError, match="未知"):
        b.turn("/fix")


def test_resume_reconciles_without_restarting(bot):
    b, proc = bot
    b.turn("/fix")
    key = complete(b, proc, usage=dict(tokens=128, calls=1, estimated_rmb=.12))
    quick_jobs.files(b.root, key).with_suffix(".done").touch()
    other = Assistant(b.root, None, API(), Fake(), background=True)
    other.turn("/resume " + b.id)
    assert other.s["repair"]["calls"] == 1 and other.available() == pytest.approx(1.88)
    assert not other.workers and not other.s.get("background")
    other.db.close()


def test_worker_cancel_before_issue(tmp_path, monkeypatch):
    key = "a"*12
    record = quick_jobs.files(tmp_path, key)
    record.parent.mkdir()
    record.with_suffix(".cancel").touch()
    monkeypatch.setattr(quick_control, "_stop", None)
    monkeypatch.setattr("core.client._load_env", lambda: None)
    assert quick_jobs.worker(tmp_path, key, ["fix", "https://github.com/a/b/issues/1", "--check"]) == 2
    assert json.loads((tmp_path / key / "result.json").read_bytes())["status"] == "cancelled"
    assert record.with_suffix(".done").exists()


def test_cancel_running_process(tmp_path, monkeypatch):
    import threading
    flag = tmp_path / "stop"
    monkeypatch.setattr(quick_control, "_stop", flag)
    timer = threading.Timer(.2, flag.touch)
    timer.start()
    try:
        with pytest.raises(quick_control.Cancelled):
            quick_control.container_run([sys.executable, "-c", "import time;time.sleep(10)"], 4)
    finally:
        timer.join()


def test_stdout_progress_preserves_streams():
    lines = []
    proc = quick_control.container_run(
        [sys.executable, "-c", "import sys;print('phase');print('done');print('err',file=sys.stderr)"],
        8, lines.append)
    assert lines == ["phase", "done"]
    assert proc.stdout == "phase\ndone\n" and proc.stderr == "err\n"


def test_invalid_budget_record_blocks_calls(bot):
    b, proc = bot
    b.turn("/fix")
    complete(b, proc, usage=dict(tokens=1, calls=1, estimated_rmb=-1))
    assert "异常" in b.turn("/jobs")
    with pytest.raises(ValueError, match="未知"):
        b.turn("hi")
