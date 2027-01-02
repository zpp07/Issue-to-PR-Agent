"""Deterministic acceptance, role allocation and command-boundary checks."""
import json
import sys
from types import SimpleNamespace as NS

import pytest

from core import quick_cli as cli
from core.agent import run_agent
from core.candidate import candidate, git_run
from core.quick_acceptance import CoverageTools, check_coverage, review_context, scenarios
from core.quick_quality import Quality
from core.quick_report import result
from core.tools import ToolResult, build_tool_registry
from core.workflow import _digest
from tests.test_phase_quick_cli import FixtureRunner, URL, checkout, response


def test_scenarios_ignore_unrelated_helpers_and_keep_two_input_variants():
    calls = 'Call `run(parse([]))` or `["sub"]`. Helpers are `main()` and `parse()`.'
    assert scenarios(dict(body=calls)) == ["run(parse([]))", '["sub"]']
    assert scenarios(dict(body="See `a()` and `b()`.")) == []
    assert scenarios(dict(body="Use `f(1)` or `f(2)` or `f(1)`.")) == ["f(1)", "f(2)"]
    assert scenarios(dict(body="- [ ] red\n- [ ] blue")) == ["red", "blue"]
    assert scenarios(dict(body="~~~python\nprint(f(1))\n\nprint(f(2))\n~~~")) == ["print(f(1))", "print(f(2))"]
    assert scenarios(dict(body="Use `expr[1:end]` and `expr[2:end]`.")) == ["expr[1:end]", "expr[2:end]"]
    assert scenarios(dict(body="~~~\n`f(0)` and `f(1)`\n~~~")) == []


def test_review_sees_sibling_access_from_the_candidate_not_the_working_copy(tmp_path):
    root = checkout("sample/package", tmp_path)
    old = "def first(args):\n    return args.parser.help()\n" + "\n"*12
    old += "def other(args):\n    return args.parser.dispatch()\n"
    (root/"buggy.py").write_bytes(old.encode())
    git_run(root, ["add", "."])
    git_run(root, ["-c", "user.name=test", "-c", "user.email=t@example.com", "commit", "-m", "setup"])
    (root/"buggy.py").write_bytes(old.replace("args.parser.help()", "fallback().help()").encode())
    patch = candidate(root, "HEAD")
    (root/"buggy.py").write_text("unrelated = True")
    repro = b"# input\nrun([])\n" + b"\n" * 8 + b"assert ok\n"
    record = review_context(dict(acceptance_cases=["empty", "sub"]), root, patch, repro)
    assert record["frozen"] == {"2": "run([])", "11": "assert ok"}
    assert _digest(record) == _digest(json.loads(json.dumps(record)))
    assert "return args.parser.dispatch()" in record["anchors"].values()
    assert record["tree"] == patch.tree
    tools = build_tool_registry("read_file", "review_finish")
    assert "coverage" in CoverageTools(tools).schemas()[1]["function"]["parameters"]["properties"]
    assert "coverage" not in tools.schemas()[1]["function"]["parameters"]["properties"]


@pytest.mark.parametrize("kind", ["missing", "duplicate", "invented", "empty", "unknown_line"])
def test_incomplete_verdict_is_not_accepted(kind):
    record = dict(anchors={"a.py:2": "return value"}, cases=["a", "b"], omitted=0, frozen={"3": "run(a)"})
    a = dict(id=1, satisfied=True, location="a.py:2", reason="case a", test_line=3)
    b = dict(a, id=2, reason="case b", test_line=0)
    bad = dict(missing=[a], duplicate=[a, a], invented=[a, dict(b, location="b.py:1")],
               empty=[a, dict(b, reason=" ")], unknown_line=[a, dict(b, test_line=45)])
    assert check_coverage(record, {"coverage": bad[kind]})
    assert "coverage" not in record
    assert not check_coverage(record, {"coverage": [a,b]})


@pytest.mark.parametrize("mode", ["direct", "repaired", "invalid"])
def test_full_product_checks_input_evidence_even_after_green_tests(tmp_path, monkeypatch, mode):
    covered = mode != "invalid"
    monkeypatch.setattr(cli, "clone_public_repository", checkout)
    monkeypatch.setattr(cli.GitHubAPI, "get_issue", lambda self, repo, n: dict(
        repository=repo, number=n, title="fix", body="- [ ] x is even\n- [ ] x > 0", html_url=URL, state="open"))
    runner = FixtureRunner()
    monkeypatch.setattr(cli.quick_admission, "require_runtime", lambda paid: None)
    monkeypatch.setattr(cli, "prepare", lambda *_: runner)
    coverage = [dict(id=1, satisfied=True, location="buggy.py:1", reason="2 is even", test_line=0),
                dict(id=2, satisfied=True, location="buggy.py:1", reason="2 is positive", test_line=0)]
    replies = iter([response("plan_finish", goal="fix", affected_files=["buggy.py"],
                             steps=["repair"], risks=[], allowed_commands=[]),
                    response("replace_text", path="buggy.py", old="x = 1", new="x = 2"),
                    response("finish", result="done"),
                    response("review_finish", passed=True, issues=[], coverage=coverage if mode == "direct" else []),
                    response("review_finish", passed=True, issues=[], coverage=coverage if covered else [])])
    calls = []

    def send(**kwargs):
        calls.append(kwargs)
        return next(replies)

    monkeypatch.setattr(cli, "make_client", lambda **_: NS(chat=NS(completions=NS(create=send))))
    rc = cli.main(["fix", URL, "--output", str(tmp_path), "--adaptive", "--round-limit", "1",
                   "--auto", "--max-calls", "20", "--python", f"3.{sys.version_info.minor}"])
    path, = tmp_path.glob("*/result.json")
    row = result(path.parent)
    assert len(calls) == (4 if mode == "direct" else 5)
    assert row["planner_limits"] == [7]
    assert row["step_allocations"][0]["review"] == 4
    assert row["review_route"].startswith("完整")
    assert "buggy.py:1" in calls[-1]["messages"][1]["content"]
    audit = row["acceptance_reviews"][0]
    assert audit["tree"] == row["rounds"][0]["tree"]
    if mode != "direct":
        assert [t["function"]["name"] for t in calls[-1]["tools"]] == ["review_finish"]
        assert "缺少" in audit["rejections"][0]
        assert audit["correction"] == ("finish" if covered else "invalid_review")
    assert (rc == 0) == (row["status"] == "awaiting_diff_approval") == covered
    assert (path.parent/"candidate.patch").exists() == covered
    if covered:
        assert audit["coverage"] == coverage
    else:
        assert "缺少" in audit["gap"]


@pytest.mark.parametrize("read_ok", [True, False])
def test_only_a_confirmed_targeted_read_unlocks_an_edit(read_ok):
    calls, trace, actions = [], [], []
    tools = build_tool_registry("read_file", "progress_decision", "replace_text", "finish")
    answers = iter([*[response("read_file", path=f"{i}.py") for i in range(5)],
                    response("progress_decision", choice="targeted_read", reason="verify the branch"),
                    response("read_file", path="a.py"),
                    response("read_file", path="b.py"),
                    response("replace_text", path="a.py", old="a", new="b")])

    def send(**kwargs):
        calls.append([s["function"]["name"] for s in kwargs["tools"]])
        return next(answers)

    def execute(name, args):
        actions.append(name)
        if name == "read_file" and args["path"] == "a.py" and not read_ok:
            return ToolResult("not allowed", "rejected")
        return "ok"

    run_agent(NS(chat=NS(completions=NS(create=send))), "system", tools, "task",
              max_steps=10, edit_reserve=2, no_progress_after=5, execute_tool=execute, trace=trace)
    assert len(calls) == (9 if read_ok else 8)
    assert calls[5:7] == [["progress_decision"], ["read_file"]]
    assert ("replace_text" in actions) == read_ok
    if read_ok:
        assert set(calls[-1]) == {"replace_text", "finish"}
        assert [e["reason"] for e in trace if e["action"] == "revision_budget_borrowed"] == ["targeted_read"]


def test_available_review_budget_keeps_a_revision_and_uses_actual_remaining_calls(tmp_path):
    summary = dict(round_limit=2, routing=[dict(route="full")], acceptance_cases=["a", "b"])
    q = Quality(tmp_path, summary, None, None, "HEAD")
    client = NS(args=NS(max_calls=20), stats=dict(calls=5))
    assert q.coder_steps(client) == 8
    client.stats["calls"] = 12
    assert q.reviewer_steps(client) == 5
    client.stats["calls"] = 14
    assert q.reviewer_steps(client) == 3
    client.stats["calls"] = 19
    assert q.reviewer_steps(client) == 1
    assert client.args.max_calls == 20
