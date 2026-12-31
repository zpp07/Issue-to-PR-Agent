"""Isolated recovery with a real worktree, synthetic pytest project and scripted model."""
import hashlib
import json
import sqlite3
import sys
from types import SimpleNamespace as NS

import pytest

from core import quick_cli as cli, quick_recovery, quick_review
from core.audit import TaskStore
from core.candidate import git_run
from core.interactive import Assistant
from core.quick_cache import store_pack
from core.quick_report import result
from core.sandbox import DockerLimits
from tests.test_phase_interactive import API, Fake
from tests.test_phase_quick_cli import checkout, response, URL, FixtureRunner


def setup_failure(tmp_path, monkeypatch, role):
    def clone(repo, scratch, **kw):
        root = checkout(repo, scratch)
        # Match discovery.clone_public_repository even on Windows with global autocrlf.
        git_run(root, ["config", "core.autocrlf", "false"])
        head = git_run(root, ["rev-parse", "HEAD"]).stdout.strip()
        store_pack(root, tmp_path / ".repo-cache", hashlib.sha256(repo.encode()).hexdigest(), head)
        return root

    monkeypatch.setattr(cli, "clone_public_repository", clone)
    monkeypatch.setattr(cli.GitHubAPI, "get_issue", lambda self, repo, n: dict(
        repository=repo, number=n, title="fix", body="x should be 2", html_url=URL, state="open"))
    runner = FixtureRunner()
    runner.image = "sha256:" + "f" * 64
    runner.limits = DockerLimits()
    monkeypatch.setattr(cli.quick_admission, "require_runtime", lambda paid: None)
    monkeypatch.setattr(cli, "prepare", lambda *_: runner)
    monkeypatch.setattr(quick_recovery, "prepare", lambda *_: runner)
    replies = [
        response("plan_finish", goal="fix", affected_files=["buggy.py", "test_new.py"],
                 steps=["repair"], risks=["minimal"], allowed_commands=[["python", "-m", "pytest", "-q"]]),
        response("replace_text", path="buggy.py", old="x = 1", new="x = 2"),
        response("write_file", path="test_new.py", content="def test_new():\n    import buggy\n    assert buggy.x == 2\n"),
    ]
    if role in ("Reviewer", "reserve"):
        replies.append(response("finish", result="done"))
    if role == "reserve":
        from core.quick_quality import Meter
        create = Meter.create

        def short_budget(self, **kwargs):
            if self.summary.get("active_role") == "Reviewer":
                self.args.token_limit = self.stats["tokens"] + 1
            return create(self, **kwargs)

        monkeypatch.setattr(Meter, "create", short_budget)
    calls = []

    def send(**kw):
        calls.append(kw)
        if not replies:
            raise TimeoutError("secret-timeout-detail")
        return replies.pop(0)
    monkeypatch.setattr(cli, "make_client", lambda **_: NS(chat=NS(completions=NS(create=send))))
    assert cli.main(["fix", URL, "--output", str(tmp_path), "--auto", "--adaptive",
                     "--python", f"3.{sys.version_info.minor}"]) == 1
    f, = tmp_path.glob("*/result.json")
    old = result(f.parent)
    assert old["status"] == "validation_failed" and old["rounds"][-1]["public_exit"] == 0
    if role == "reserve":
        monkeypatch.setattr(Meter, "create", create)
        assert old["usage"]["stop"] == "insufficient_request_reserve"
        assert old["usage"]["unknown"] == 0 and len(calls) == 4
        assert old["review_checkpoint"] == f.parent.name
    else:
        assert old["model_error"]["role"] == role and old["usage"]["unknown"] == 1
    monkeypatch.setattr(cli, "clone_public_repository", lambda *a, **kw: pytest.fail("no clone"))
    calls.clear()
    return f.parent, calls, replies


@pytest.mark.parametrize("role", ["Coder", "Reviewer", "reserve"])
def test_review_only_rebuild(tmp_path, monkeypatch, role):
    source, calls, replies = setup_failure(tmp_path, monkeypatch, role)
    before = (source / "result.json").read_bytes()
    old = result(source)
    replies.extend([response("read_file", path="buggy.py"), response("review_finish", passed=True, issues=[])])
    if role == "Coder":
        bot = Assistant(tmp_path, lambda _, phrase: phrase == "review", API(), Fake())
        bot.turn("/task " + source.name)
        assert "review_check_passed" in bot.turn("/review check")
        assert not calls and not (bot.folder() / "candidate.patch").exists()
        assert "awaiting_diff_approval" in bot.turn("/review")
        assert bot.s["repair"]["calls"] == 2
        dest = bot.folder()
        bot.db.close()
    else:
        assert cli.main(["review", source.name, "--output", str(tmp_path), "--budget", ".5",
                         "--keep-workspace"]) == 0
        dest, = [p.parent for p in tmp_path.glob("*/result.json") if p.parent != source]
    new = result(dest)
    assert old["task_id"] != new["task_id"] and new["review_from"] == source.name
    assert new["status"] == "awaiting_diff_approval" and new["prior_usage"] == old["usage"]
    assert new["usage"]["calls"] == len(calls) == 2 and new["usage"]["unknown"] == 0
    assert list(new["role_usage"]) == ["Reviewer"]
    for c in calls:
        assert {t["function"]["name"] for t in c["tools"]} <= {
            "read_file", "read_symbol", "search_code", "review_finish"}
    assert "test_new.py" in calls[0]["messages"][1]["content"]
    assert new["diff_sha256"] == old["diff_sha256"] == hashlib.sha256((dest/"candidate.patch").read_bytes()).hexdigest()
    assert new["rounds"][-1]["tree"] == old["rounds"][-1]["tree"]
    store = TaskStore(dest / "audit.sqlite3")
    assert not store.is_approved(new["task_id"], "diff", new["review_sha256"])
    assert cli.main(["review", source.name, "--output", str(tmp_path), "--budget", ".5"]) == 1
    assert len(calls) == 2
    assert (source / "result.json").read_bytes() == before
    assert not (source / "candidate.patch").exists()


def test_tamper_rejected_before_request(tmp_path, monkeypatch):
    source, calls, _ = setup_failure(tmp_path, monkeypatch, "Reviewer")
    old = result(source)
    for name in ("round-1/unapproved.diff", "tests.log", "issue.json", "plan.json", "round-1/evidence.json"):
        f = source / name
        raw = f.read_bytes()
        f.write_bytes(b"{}")
        with pytest.raises((ValueError, KeyError)):
            quick_review.inputs(source, old)
        f.write_bytes(raw)
    with sqlite3.connect(source / "audit.sqlite3") as db:
        db.execute("UPDATE approvals SET decision='rejected' WHERE kind='plan'")
    assert cli.main(["review", source.name, "--output", str(tmp_path), "--budget", ".5"]) == 1
    assert not calls and not (tmp_path / ".review-claims").exists()


def test_no_reroll_after_negative_verdict(tmp_path, monkeypatch):
    source, calls, replies = setup_failure(tmp_path, monkeypatch, "Reviewer")
    replies.append(response("review_finish", passed=False, issues=["missing case"]))
    assert cli.main(["review", source.name, "--output", str(tmp_path), "--budget", ".5"]) == 1
    dest, = [p.parent for p in tmp_path.glob("*/result.json") if p.parent != source]
    assert result(dest)["review_exit"] == "finish" and not (dest / "candidate.patch").exists()
    assert not quick_review.eligible(result(dest))
    assert len(calls) == 1
    assert cli.main(["review", dest.name, "--output", str(tmp_path), "--budget", ".5"]) == 1
    assert len(calls) == 1


def test_review_requires_an_explicit_choice():
    with pytest.raises(SystemExit):
        cli.main(["review", "a" * 12])
    with pytest.raises(SystemExit):
        cli.main(["review", "a" * 12, "--check", "--budget", "1"])


def test_repeated_timeout_separate_ledger(tmp_path, monkeypatch):
    origin, calls, replies = setup_failure(tmp_path, monkeypatch, "Reviewer")
    args = ["--output", str(tmp_path), "--budget", ".50"]
    assert cli.main(["review", origin.name, *args]) == 1
    retry, = [p.parent for p in tmp_path.glob("*/result.json") if p.parent != origin]
    row = result(retry)
    assert row["review_exit"] == "llm_error" and row["usage"]["unknown"] == 1
    assert row["usage"]["calls"] == 1 and not (retry/"candidate.patch").exists()
    assert "secret-timeout-detail" not in (retry/"review.html").read_text(encoding="utf8")
    replies.append(response("review_finish", passed=True, issues=[]))
    assert cli.main(["review", retry.name, *args]) == 0
    assert len(calls) == 2
    assert result(origin)["usage"]["unknown"] == result(retry)["usage"]["unknown"] == 1


def test_check_id_resolves_to_original_and_cannot_bypass_tamper(tmp_path, monkeypatch):
    monkeypatch.setattr("tests.test_phase_quick_review.store_pack", lambda *_: None)
    source, calls, _ = setup_failure(tmp_path, monkeypatch, "Coder")
    data = result(source)
    assert data["review_cache_ready"] and data["review_checkpoint"] == source.name
    assert cli.main(["review", source.name, "--output", str(tmp_path), "--check"]) == 0
    check, = [p.parent for p in tmp_path.glob("*/result.json") if p.parent != source]
    assert quick_review.resolve_source(tmp_path, check.name)[0] == source
    (check / "result.json").write_text(json.dumps(dict(result(check), diff_sha256="0"*64)))
    assert cli.main(["review", check.name, "--output", str(tmp_path), "--budget", ".5"]) == 1
    assert not calls


def test_retry_attempt_is_counted_once_and_ledger_gaps_are_not_accepted(tmp_path):
    retry = dict(role="Coder", phase="connect", call=1)
    row = dict(role="Coder", call=2, tokens=7, prompt=4, completion=3, pre_send_retry=retry)
    end = dict(role="Reviewer", call=3, tokens=None)
    old = dict(usage=dict(tokens=7, calls=3, unknown=1), active_role="Reviewer", transport_retry=retry)
    ledger = tmp_path / "calls.jsonl"
    ledger.write_text(json.dumps(row) + "\n" + json.dumps(end))
    assert quick_review.verify_ledger(tmp_path, old) == end
    for bad in (dict(row, call=1), dict(row, pre_send_retry=dict(retry, phase="read")),
                dict(row, prompt=8), dict(row, tokens=None)):
        ledger.write_text(json.dumps(bad) + "\n" + json.dumps(end))
        with pytest.raises(ValueError):
            quick_review.verify_ledger(tmp_path, old)
