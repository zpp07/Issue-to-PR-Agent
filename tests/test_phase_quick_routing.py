"""Offline checks for adaptive request views, plan recovery and stage budgets."""
import copy
from types import SimpleNamespace as NS

import pytest

from core.quick_context import PlanEvidence, compact, revision_brief
from core.quick_quality import Quality
from core.quick_triage import route
from issue_to_pr import IssueToPRService, PlanningUnavailable, ShortPlanIncomplete
from tests.test_phase_planner_termination import _workflow, _response, PLAN
from tests.test_phase_quick_cli import response


def test_repair_sees_exact_failing_code_despite_large_test_diff():
    diff = ("diff --git a/other.py b/other.py\n--- a/other.py\n+++ b/other.py\n"
            "@@ -1 +1 @@\n+" + "x"*8000 + "\n"
            "diff --git a/lib/a.py b/lib/a.py\n--- a/lib/a.py\n+++ b/lib/a.py\n"
            "@@ -8,2 +8,2 @@ def f():\n     if n:\n-        return old(n)\n+        return broken(n)\n"
            "diff --git a/tests/test_a.py b/tests/test_a.py\n--- /dev/null\n+++ b/tests/test_a.py\n"
            "@@ -0,0 +1 @@\n+def test_huge(): " + "x"*8000 + "\n")
    public = "x"*5000 + "\nlib/a.py:9: NameError\nFAILED tests/test_a.py\n"
    frozen = "y"*5000 + "\nAssertionError: example\nPUBLIC_JUNIT_abc123=" + "z"*2000
    brief = revision_brief(NS(tree="abc123", diff=diff), public, frozen)
    assert "abc123" in brief and "lib/a.py:8\n    if n:\n        return broken(n)" in brief
    assert "old(n)" not in brief and "test_huge" not in brief
    assert "FAILED tests/test_a.py" in brief and "AssertionError: example" in brief
    assert "PUBLIC_JUNIT" not in brief and len(brief) < 6300


def test_repair_brief_without_code_does_not_infer_file_access():
    brief = revision_brief(NS(tree="hash", diff=""), "../../outside.py:1: error", "")
    assert "未提取到源码" in brief and "冻结复现" not in brief


def exchange(name, text, **args):
    return [response(name, **args).choices[0].message,
            {"role": "tool", "tool_call_id": name, "content": text}]


def test_context_is_a_view_with_version_boundaries():
    text = "a" * 200
    a = exchange("read_file", text, path="a.py")
    b = exchange("read_file", text, path="b.py")
    messages = a + b + a
    saved = copy.deepcopy(messages)
    stats = {}
    view = compact(messages, stats)
    assert messages == saved and len(view) == len(messages)
    assert stats["duplicate_reads"] == 1 and 0 < stats["chars_removed"] < 200
    assert view[1]["tool_call_id"] == "read_file" and view[3:] == messages[3:]
    for name in ("replace_text", "write_file", "run_command", "run_tests"):
        seq = a + exchange(name, "changed") + a
        assert compact(seq) == seq


def test_overlap_uses_line_and_path_not_just_numbers():
    line = "2: " + "z"*80 + "\n"
    early = exchange("read_file", "1: before\n"+line, path="a", start_line=1)
    later = exchange("read_file", line+"3: after\n", path="a", start_line=2)
    stats = {}
    view = compact(early+later, stats)
    assert stats["overlap_lines"] == 1
    assert "1: before" in view[1]["content"] and line not in view[1]["content"]
    assert view[3] == later[1]
    for path, text in [("b", line), ("a", line.replace("z","w"))]:
        assert compact(early+exchange("read_file", text, path=path, start_line=2))[1] == early[1]


def test_search_preserves_rank_and_reference():
    text = "".join(f"[{i}] a.py:{i} symbol=f kind=function score=3\n" + str(i)*1600+"\n"
                   for i in (1, 2, 3))
    view = compact(exchange("search_code", text, query="f"))[1]["content"]
    assert len(view) < len(text)
    assert "[3] a.py:3" in view and "3"*300 not in view and "1"*300 in view


def test_handoff_is_only_approved_successful_locations():
    trace = PlanEvidence()
    event = dict(action="read_file", phase="planner", status="ok",
                 args={"path": "a", "start_line": 2, "content": "secret"})
    for changes in ({}, {}, {"status":"error","args":{"path":"b"}},
                    {"phase":"coder","args":{"path":"c"}}, {"args":{"path":"d"}}):
        trace.observe({**event, **changes})
    view = trace.handoff(dict(affected_files=["a","b","c"]),
                         dict(plan_sha256="p", base_commit="b", repro_sha256="r",
                              lightweight=dict(path="d",symbol="f")))
    assert view == dict(plan_sha256="p", base="b", repro="r", reads=[dict(path="a",start_line=2)])


@pytest.mark.parametrize("mode,adaptive,title,expected", [
    ("balanced", True, "scale fails", "light"),
    ("balanced", False, "scale fails", "standard"),
    ("economy", True, "scale fails with concurrency race", "full"),
    ("quality", True, "scale fails", "full"),
    ("economy", True, "other fails", "standard"),
])
def test_route_requires_evidence(tmp_path, mode, adaptive, title, expected):
    (tmp_path/"a.py").write_text("def scale(x): return x\n")
    summary = dict(mode=mode, smart=True, adaptive=adaptive, automatic_focus=True, repro_sha256="r",
                   admission=dict(kind="缺陷", stack="python", criteria=[], warnings=[]),
                   triage=dict(sources=[dict(path="a.py", symbols={"scale":1})],
                               covered_sources=["a.py"], tests={"test_a.py":"a"}))
    hint = route(tmp_path, dict(title=title), summary, b"assert scale(3) == 1")
    assert summary["routing"][0]["route"] == expected
    assert bool(hint) == (expected == "light")


def test_revision_keeps_budget_and_escalates_once(tmp_path):
    summary = dict(round_limit=2, routing=[dict(route="light", reason="test")])
    q = Quality(tmp_path, summary, None, None, "HEAD")
    client = NS(args=NS(max_calls=20), stats=dict(calls=5))
    q.repro = b"assert example(3)"
    assert q.coder_steps(client) == 10
    assert summary["step_allocations"][0] == dict(remaining=15, coder=10, revision=4, review=1)
    summary["rounds"].append({"level":"L0"})
    client.stats["calls"] = 15
    q.role("Coder", 2)
    q.escalate("second reason")
    assert q.coder_steps(client) == 2
    assert len(summary["routing"]) == 2 and summary["routing"][-1]["route"] == "full"
    assert not q.brief_review(NS(paths=["a.py"],diff="tiny"))
    assert client.stats["calls"] == 15 and client.args.max_calls == 20


@pytest.mark.parametrize("invalid", [True, False])
def test_short_plan_retries_only_if_no_rejected_plan(tmp_path, invalid):
    workflow, task_id = _workflow(tmp_path)
    calls = []

    def create(**kwargs):
        calls.append(kwargs)
        if invalid:
            return _response("plan_finish", dict(PLAN, affected_files=["../outside"]), len(calls))
        return _response("read_file", {"path":"web/app.js"}, len(calls))

    client = NS(chat=NS(completions=NS(create=create)))
    service = IssueToPRService(workflow, client)
    with pytest.raises(PlanningUnavailable) as exc:
        service.plan_existing(task_id, planner_hint="short")
    assert isinstance(exc.value, ShortPlanIncomplete) is (not invalid)
    assert workflow.store.task(task_id)["status"] == "planning_failed"
    assert len(calls) <= 4
    if not invalid:
        client.chat.completions.create = lambda **_: _response("plan_finish", PLAN, 5)
        assert service.plan_existing(task_id, planner_steps=3)[0] == PLAN
        assert workflow.store.task(task_id)["status"] == "awaiting_plan_approval"
