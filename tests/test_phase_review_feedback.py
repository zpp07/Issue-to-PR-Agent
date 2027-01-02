"""Reproduction evidence, bounded review repair and adaptive call economy."""
from types import SimpleNamespace as NS

import pytest

from coder_reviewer import multi_agent_review, review_candidate
from core.agent import run_agent
from core.quick_acceptance import brief, locations, scenarios
from core.quick_quality import Quality, failure_kind
from core.tools import ToolResult, build_tool_registry
from tests.test_phase_quick_cli import response


@pytest.mark.parametrize("stmt,callee,ok", [
    ("assert (headers == None) is False", "__eq__", True),
    ("assert headers != missing", "__ne__", True),
    ("assert other in headers", "__contains__", True),
    ("assert headers[0] == value", "__getitem__", True),
    ("assert headers is None", "__eq__", False),
    ("assert headers != None", "__eq__", False),
    ("assert headers == a == b", "__eq__", False),
    ("value = headers == None\n    assert other", "__eq__", False),
    ("with pytest.raises(ExpectedError):\n        pkg.search('x')", "search", True),
    ("with pytest.raises(ExpectedError):\n        other(search('x'))", "search", False),
    ("with pytest.raises(ExpectedError):\n        pkg.search('x')\n        other()", "search", False),
    ("with pytest.raises(TypeError):\n        pkg.search('x')", "search", False),
    ("with pytest.raises(Exception):\n        pkg.search('x')", "search", False),
    ("with pytest.raises(AbsentError):\n        pkg.search('x')", "search", False),
    ("with obj.raises(ExpectedError):\n        pkg.search('x')", "search", False),
])
def test_documented_crash_requires_the_actual_operation(stmt, callee, ok):
    data = ("def test_api():\n    " + stmt).encode()
    issue = f"{callee} raises TypeError instead of ExpectedError (Exception)"
    failure = dict(phase="call", line=3 if stmt.startswith("with") else 2,
                   error="TypeError", callee=callee, origin=False, source="pkg/api.py")
    assert (not failure_kind(data, dict(failure=failure), issue)) == ok
    for change in (dict(source="test_issue2pr_frozen.py"), dict(origin=True), dict(phase="setup"),
                   dict(line=1), dict(error="ImportError"), dict(callee="other_api")):
        assert failure_kind(data, dict(failure={**failure, **change}), issue)
    assert failure_kind(data, dict(failure=failure), issue.replace(callee, "another_api"))
    assert failure_kind(data, dict(failure=failure), issue.replace("TypeError", "KeyError"))


def fake(replies, calls):
    replies = iter(replies)

    def send(**kwargs):
        calls.append([tool["function"]["name"] for tool in kwargs["tools"]])
        return next(replies)

    return NS(chat=NS(completions=NS(create=send)))


def record():
    return dict(tree="same", cases=["a", "b"], anchors={"m.py:1": "return value"}, frozen={"2": "f(a)"})


def verdict(**change):
    a = dict(id=1, satisfied=True, location="m.py:1", reason="case a", test_line=2)
    b = dict(a, id=2, reason="case b", test_line=0)
    return response("review_finish", passed=True, issues=[], coverage=[a, {**b, **change}])


@pytest.mark.parametrize("change,field", [
    (dict(id=1), "id"), (dict(location="m.py:9"), "location"),
    (dict(test_line=55), "test_line"), (dict(reason="  "), "reason"), (dict(test_line=True), "整数"),
])
def test_single_correction_never_executes_invalid_verdict(change, field):
    calls, trace, executed, state, audit = [], [], [], {}, record()
    passed, issues, usage = review_candidate(
        fake([verdict(**change), verdict()], calls), build_tool_registry("read_file", "review_finish"),
        lambda name, args: executed.append(name) or "ok", brief(audit["cases"]), "m.py", "verified",
        model="deepseek-flash", usage=None, review_limit=5, review_state=state, on_event=None,
        trace=trace, acceptance=audit)
    assert passed and not issues and usage.total_tokens == 60
    assert calls == [["read_file", "review_finish"], ["review_finish"]]
    assert executed == ["review_finish"] and trace[0]["status"] == "rejected"
    assert field in audit["rejections"][0] and audit["correction"] == "finish"
    assert audit["tree"] == "same" and len(audit["coverage"]) == 2


@pytest.mark.parametrize("kind,limit,expected", [
    ("spent", 1, 2), ("invalid", 6, 3), ("read", 6, 3), ("text", 6, 2),
    ("malformed_negative", 6, 2), ("malformed_item", 6, 2), ("silent", 6, 2), ("budget", 6, 2),
])
def test_no_actionable_verdict_does_not_start_a_second_coder(kind, limit, expected):
    calls, roles, audit = [], [], record()
    first = verdict(location="unknown")
    if kind == "text":
        first = NS(usage=NS(prompt_tokens=25, completion_tokens=5),
                   choices=[NS(message=NS(content="looks good", tool_calls=[]))])
    if kind == "malformed_negative":
        first = response("review_finish", passed=False, issues="broken")
    if kind == "malformed_item":
        first = verdict(satisfied=False, test_line="wrong")
    if kind == "silent":
        first = response("review_finish", passed=False, issues=[])
    second = response("read_file", path="m.py") if kind == "read" else verdict(id=1)
    passed, _, rounds, usage = multi_agent_review(
        fake([response("finish", result="done"), first, second, verdict()], calls), "m.py",
        executor=lambda *_: "ok", acceptance_context=lambda: audit, reviewer_steps=lambda: limit,
        on_role=lambda role, n: roles.append(role), max_tokens=60 if kind == "budget" else None,
        verbose=False)
    assert not passed and rounds == 1 and roles == ["Coder", "Reviewer"]
    assert len(calls) == expected and usage.total_tokens == expected * 30 and "coverage" not in audit


def test_explicit_defect_goes_to_coder_with_fresh_review():
    calls, records, roles = [], [], []

    def context():
        records.append(record())
        return records[-1]

    done = response("finish", result="done")
    reject = response("review_finish", passed=False, issues=["wrong default"])
    passed, _, rounds, _ = multi_agent_review(
        fake([done, reject, done, verdict()], calls), "m.py", executor=lambda *_: "ok",
        reviewer_steps=lambda: 4, acceptance_context=context, on_role=lambda role, n: roles.append(role),
        verbose=False)
    assert passed and rounds == 2 and roles == ["Coder", "Reviewer"] * 2
    assert "correction" not in records[0] and "coverage" in records[1]


def test_explicit_related_path_and_conflicting_verdict():
    cases = scenarios(dict(body="~~~python\nprint(actions)\nprint(len(queue))\n~~~\n"
                                "\x60other()\x60 has the same problem. A helper is \x60util()\x60."))
    assert cases == ["other()", "print(actions)", "print(len(queue))"]
    calls, audit = [], record()
    passed, issues, usage = review_candidate(
        fake([verdict(satisfied=False, reason="other still fails"), verdict()], calls),
        build_tool_registry("review_finish"), lambda *_: "ok", "task", "m.py", "verified",
        model="deepseek-flash", usage=None, review_limit=4, review_state={}, on_event=None, acceptance=audit)
    assert not passed and issues == audit["defects"] and "other still fails" in issues[0]
    assert "coverage" not in audit and "correction" not in audit and usage.total_tokens == 30


def test_unchanged_branch_is_citable_only_from_new_side_of_diff(tmp_path):
    patch = NS(diff="diff --git a/m.py b/m.py\n--- a/m.py\n+++ b/m.py\n@@ -20,4 +20,4 @@\n"
                    " if decimal:\n     return floating\n else:\n-    return old\n+    return new\n")
    anchors = locations(tmp_path, patch)
    assert anchors["m.py:21"] == "return floating" and anchors["m.py:23"] == "return new"
    assert "return old" not in anchors.values()


def test_test_tools_return_only_after_a_real_mutation():
    calls = []
    tools = build_tool_registry("replace_text", "finish", "run_tests", "run_command")
    edit = response("replace_text", path="m.py", old="1", new="2")
    replies = [response("run_tests"), edit, edit, response("finish", result="done")]
    edits = iter([False, True])

    def execute(name, args):
        if name == "replace_text":
            return ToolResult("edited", "ok", dict(mutation_applied=next(edits)))
        return ToolResult("result", "ok", dict(command_exit_code=1))

    run_agent(fake(replies, calls), "system", tools, "task", execute_tool=execute, verified_stop=lambda _: False)
    assert calls[1] == calls[2] == ["replace_text", "finish"]
    assert calls[3] == calls[0] == tools.tool_names


@pytest.mark.parametrize("mode,diff,limit", [
    ("balanced", "+return x", 4), ("economy", "-def login(token):", 8),
    ("quality", "+return x", 8), ("balanced", "+" * 2401, 8),
])
def test_small_review_keeps_extra_capacity_for_sensitive_or_large_changes(tmp_path, mode, diff, limit):
    summary = dict(mode=mode, acceptance_cases=["a", "b"], step_allocations=[{"revision": 2}])
    q = Quality(tmp_path, summary, None, None, "HEAD")
    q.repro = b"assert f(a)"
    assert not q.brief_review(NS(paths=["m.py"], diff=diff))
    assert q.reviewer_steps(NS(args=NS(max_calls=20), stats=dict(calls=10))) == limit
