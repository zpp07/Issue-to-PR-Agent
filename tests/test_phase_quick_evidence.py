import ast
import hashlib
import json
import time
from types import SimpleNamespace as NS

import httpx
import pytest

from core import quick_quality
from core.quick_admission import expectations
from core.quick_cache import recovery_packs
from core.quick_context import compact
from core.quick_insights import history
from core.quick_oracle import assertion_warnings
from core.quick_report import draft, report


def test_nested_exception_requires_actual_checked_call():
    data = b"def test_read():\n    with open_file() as f:\n        assert f.read(None) == 'ok'\n"
    failure = dict(error="TypeError", callee="read", source="file.py", phase="call", origin=False, line=3)
    issue = "read(None) raises TypeError"
    assert not quick_quality.failure_kind(data, dict(failure=failure), issue)
    assert quick_quality.failure_kind(data.replace(b"assert f.read", b"f.read"), dict(failure=failure), issue)
    assert quick_quality.failure_kind(data, dict(failure=dict(failure, line=2)), issue)


def test_criteria_are_review_hints_not_grades(tmp_path):
    items = expectations({"body": "### Expected behavior\n- keep <b>tags</b>\n- raise on invalid input\n"
                                  "~~~\nexample\n~~~\n### Actual behavior\nbad"})
    assert items == ["keep <b>tags</b>", "raise on invalid input"]
    assert assertion_warnings(ast.parse("assert x == x"))
    assert not assertion_warnings(ast.parse("assert x == 2"))
    def save(name, data):
        (tmp_path / name).write_bytes(data)
        return hashlib.sha256(data).hexdigest()
    patch = save("candidate.patch", b"+++ b/lib.py\n@@ -2 +2 @@ def fix(x):\n-    pass\n+    return x")
    log = save("tests.log", b"do not copy this to GitHub")
    row = dict(status="awaiting_diff_approval", issue="https://github.com/org/project/issues/4",
               expectations=items, base_commit="a"*40, diff_sha256=patch, test_report_sha256=log,
               test_scope="focused", environment=dict(tests=["tests/test_a.py"]), repro_sha256="b"*64,
               rounds=[dict(tree="c"*40, level="L3", diff_sha256=patch, public_exit=0, repro_exit=0, passed=2, collected=3)])
    save("result.json", json.dumps(row).encode())
    body = draft(tmp_path)
    assert "2 passed, 3 collected" in body and "not the entire suite" in body
    assert "Frozen reproduction failed" in body and "do not copy" not in body and "<b>" not in body
    report(tmp_path)
    html = (tmp_path / "review.html").read_text(encoding="utf8")
    assert "待人工核验" in html and "&lt;b&gt;" in html
    row["rounds"][0]["diff_sha256"] = "changed"
    save("result.json", json.dumps(row).encode())
    assert "Frozen reproduction failed" not in draft(tmp_path)
    save("candidate.patch", b"changed")
    with pytest.raises(ValueError):
        draft(tmp_path)


@pytest.mark.parametrize("change", [
    dict(mode="balanced"), dict(routing=[dict(route="full")]), dict(rounds=[{}]),
    dict(requires_tests=True), dict(admission={"criteria":["a"]}), dict(expectations=["a","b"]),
    dict(repro_warnings=["check"]), dict(adaptive=False), dict(lightweight=dict(path="other.py")),
])
def test_early_finish_is_opt_in(tmp_path, monkeypatch, change):
    summary = dict(mode="economy", routing=[dict(route="light")], adaptive=True,
                   lightweight=dict(path="fix.py"))
    quality = quick_quality.Quality(tmp_path, summary, None, None, "base")
    quality.repro = b"test"
    patch = NS(paths=["fix.py"], tree="abc", diff="+ return 1")
    monkeypatch.setattr(quick_quality, "candidate", lambda *_: patch)
    meta = dict(verified_tree="abc", command_exit_code=0)
    assert not quality.finish_coder(tmp_path, dict(meta, verified_tree="old"))
    assert not quality.finish_coder(tmp_path, dict(meta, command_exit_code=124))
    assert quality.finish_coder(tmp_path, meta)
    summary.update(change)
    assert not quality.finish_coder(tmp_path, meta)


@pytest.mark.parametrize("error,phase,retry", [
    (httpx.PoolTimeout, "pool", True), (httpx.ConnectTimeout, "connect", True),
    (httpx.ReadTimeout, "read", False), (httpx.WriteTimeout, "write", False),
    (TimeoutError, "unknown", False),
])
def test_transport_retry_never_replays_uncertain_request(tmp_path, error, phase, retry):
    calls = []
    def request(**kw):
        calls.append(kw)
        if len(calls) == 2:
            return NS(usage=NS(prompt_tokens=10, completion_tokens=2))
        raise RuntimeError("private") from error("sensitive")
    state = dict(active_role="Reviewer")
    args = NS(max_calls=4, adaptive=False, token_limit=10000, budget=1, input_rate=2, output_rate=8, review_model=None)
    client = NS(chat=NS(completions=NS(create=request)), max_retries=0)
    meter = quick_quality.Meter(client, args, tmp_path, state)
    if retry:
        meter.create(model="m", messages=[])
        assert state["transport_retry"]["phase"] == phase
        assert state["usage"]["tokens"] == 12 and len(calls) == 2
    with pytest.raises(quick_quality.LLMCallError):
        meter.create(model="m", messages=[])
    assert meter.stopped and state["transport_phase"] == phase
    assert len(calls) == state["usage"]["calls"] == (3 if retry else 1)
    assert state["usage"]["unknown"] == 1
    assert "sensitive" not in (tmp_path / "calls.jsonl").read_text()


def test_recovery_retention_and_accounting(tmp_path):
    import os
    src = tmp_path / ("1"*12)
    src.mkdir()
    row = dict(issue="https://github.com/Org/Project/issues/4", status="validation_failed",
               base_commit="a"*40, rounds=[{}], usage={"calls":1}, mode="quality")
    file = src / "result.json"
    file.write_text(json.dumps(row))
    cache = tmp_path / ".repo-cache"
    assert recovery_packs(cache) == {hashlib.sha256(b"org/project").hexdigest()+"-"+"a"*40+".pack"}
    past = time.time() - 8*86400
    os.utime(file, (past, past))
    assert not recovery_packs(cache)
    nxt = tmp_path / ("2"*12)
    nxt.mkdir()
    (nxt/"result.json").write_text(json.dumps(dict(row, review_from=src.name, status="awaiting_diff_approval")))
    assert "单独续审 · 待审 1/1" in history(tmp_path) and "quality · 待审 0/1" in history(tmp_path)


def test_only_economy_compresses_latest_long_read():
    msgs = [dict(role="assistant",tool_calls=[dict(id="a",function=dict(name="read_symbol",arguments="{}"))]),
            dict(role="tool",tool_call_id="a",content="x"*9000)]
    assert compact(msgs) == msgs
    assert len(compact(msgs,economy=True)[-1]["content"]) < 6400
    assert len(msgs[-1]["content"]) == 9000


def test_local_verification_never_collects_parent_config(tmp_path, monkeypatch):
    import tempfile
    from core.verification import verify_public
    from tests.test_phase_quick_cli import checkout
    root = checkout("sample/package", tmp_path)
    (root / "pytest.ini").unlink()
    (tmp_path / "pytest.ini").write_text("[pytest]\npython_files=host_only.py\n")
    (tmp_path / "conftest.py").write_text("raise RuntimeError('host config imported')\n")
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    code, log, evidence = verify_public(root, ["tests/test_existing.py"], None)
    assert code == 0, log
    assert evidence["junit"]["passed"] == 1


def test_replace_rejections_explain_without_source(tmp_path):
    from core.tools import make_executor
    from issue_to_pr import _public_agent_event
    path = tmp_path / "lib.py"
    path.write_text("repeat\nrepeat\n")
    execute = make_executor(tmp_path, writable_files=["lib.py"])
    for name, text, reason in (("lib.py", "private", "no_match"),
                               ("lib.py", "repeat", "multiple_matches"),
                               ("other.py", "repeat", "not_in_plan"),
                               ("../other.py", "repeat", "outside_workspace")):
        args = dict(path=name, old=text, new="private replacement")
        result = execute("replace_text", args)
        assert result.status == "rejected"
        event = _public_agent_event(dict(action="replace_text", args=args, status=result.status,
                                         **result.metadata))
        assert event["edit_rejection"] == reason and "private" not in json.dumps(event)
        assert path.read_text() == "repeat\nrepeat\n"
    assert "edit_rejection" not in _public_agent_event(dict(
        action="replace_text", status="rejected", edit_rejection="unknown sensitive text"))


def test_probe_checks_server_not_client(monkeypatch):
    from core import quick_doctor
    def check(command, **kw):
        assert command == ("docker", "version", "--format", "{{.Server.Os}}")
        assert kw["timeout"] == 10
        return NS(returncode=0,stdout="linux\n")
    monkeypatch.setattr(quick_doctor.subprocess, "run", check)
    assert quick_doctor.docker_linux()
