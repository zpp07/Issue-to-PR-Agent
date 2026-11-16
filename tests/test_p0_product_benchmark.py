from types import SimpleNamespace as NS

import pytest

from benchmark import p0_meter
from benchmark.p0_meter import BatchStopped, Ledger, summarize_calls
from benchmark.product_runner import planned_target, run_product, snapshot_digest
from core.policy import CommandPolicy
from core.sandbox import SandboxResult
from issue_to_pr import PLANNER_PROMPT


def reply(name, args, tokens=30):
    import json

    return NS(
        usage=NS(prompt_tokens=tokens-5, completion_tokens=5,
                 prompt_cache_hit_tokens=0, prompt_cache_miss_tokens=tokens-5),
        choices=[NS(message=NS(content=None, tool_calls=[
            NS(id=name, type="function", function=NS(name=name, arguments=json.dumps(args)))
        ]))],
    )


def plan(paths):
    return {"goal": "fix", "affected_files": paths, "steps": ["repair"],
            "risks": ["none known"], "allowed_commands": []}


def test_target_cannot_come_from_answers_or_disallowed_argv(tmp_path):
    (tmp_path / "present.py").write_text("x = 1")
    assert planned_target(plan(["missing.py"]), tmp_path, CommandPolicy())[0] is None
    assert planned_target(plan(["missing.py", "present.py"]), tmp_path, CommandPolicy())[0] == "present.py"
    with pytest.raises(ValueError):
        planned_target(plan(["../private/answer.py"]), tmp_path, CommandPolicy())
    assert planned_target({**plan(["present.py"]), "allowed_commands": [["git", "push"]]},
                          tmp_path, CommandPolicy())[0] is None


def test_budget_checks_after_crossing_and_unknown_usage(tmp_path, monkeypatch):
    monkeypatch.setattr(p0_meter, "RUN_LIMIT", 3)
    monkeypatch.setattr(p0_meter, "GLOBAL_LIMIT", 5)
    ledger = Ledger(tmp_path / "ledger.db")
    ledger.claim("a", "p")
    call = ledger.begin_call("a", "planner")
    with pytest.raises(BatchStopped):
        ledger.begin_call("a", "coder")
    ledger.end_call(call, status="ok", tokens=4, seconds=1)
    with pytest.raises(BatchStopped, match="Run token budget"):
        ledger.begin_call("a", "coder")
    ledger.finish("a", {"outcome": "budget_exhausted"})
    assert ledger.claim("a", "p")["outcome"] == "budget_exhausted"
    ledger.claim("b", "p")
    call = ledger.begin_call("b", "reviewer")
    ledger.end_call(call, status="ok", tokens=2, seconds=1)
    ledger.finish("b", {"outcome": "budget_exhausted"})
    with pytest.raises(BatchStopped, match="Global token budget"):
        ledger.claim("c", "p")


def test_new_protocol_counts_previous_charges(tmp_path, monkeypatch):
    from benchmark.product_runner import historical_usage

    baseline = Ledger(tmp_path / "old.db")
    baseline.claim("a", "old")
    call = baseline.begin_call("a", "planner")
    baseline.end_call(call, status="ok", tokens=4, seconds=1)
    baseline.finish("a", {"outcome": "environment_failed"})
    prior = historical_usage(baseline.path)
    assert prior["tokens"] == 4

    monkeypatch.setattr(p0_meter, "GLOBAL_LIMIT", 5)
    current = Ledger(tmp_path / "new.db")
    current.reserve_prior_usage(prior["ledger_sha256"], prior["tokens"])
    current.claim("a", "new")
    call = current.begin_call("a", "planner")
    current.end_call(call, status="ok", tokens=2, seconds=1)
    current.finish("a", {"outcome": "environment_failed"})
    with pytest.raises(BatchStopped, match="Global token budget"):
        current.claim("b", "new")


@pytest.mark.parametrize("token_limit", ["1200000", "60"])
def test_actual_product_calls_and_candidate_export(tmp_path, monkeypatch, token_limit):
    import json
    import re

    class ReadOnlySandbox:
        def require_available(self):
            pass

        def command_runner(self, workspace):
            def reject(*args, **kwargs):
                raise AssertionError("No repository command was requested in this fixture")
            return reject

        def run(self, workspace, argv, **kwargs):
            assert kwargs["read_only_workspace"]
            marker = next(item for item in argv if re.fullmatch(r"PUBLIC_JUNIT_[a-f0-9]+=", item))
            return SandboxResult(0, marker + json.dumps({"collected": 1, "cases": 1, "passed": 1,
                                                        "failed": 0, "errors": 0, "skipped": 0}))

    snapshot = tmp_path / "snapshot"
    snapshot.mkdir()
    (snapshot / "buggy.py").write_text("x = 1\n", encoding="utf-8")
    private_file = tmp_path / "private.txt"
    private_file.write_text("HIDDEN_SENTINEL", encoding="utf-8")
    decisions = iter([
        reply("read_file", {"path": str(private_file)}),
        reply("plan_finish", plan(["buggy.py", "fresh.py"])),
        reply("replace_text", {"path": "buggy.py", "old": "x = 1", "new": "x = 2"}),
        reply("write_file", {"path": "fresh.py", "content": "value = 2\n"}),
        reply("finish", {"result": "repaired"}),
        reply("review_finish", {"passed": True, "issues": []}),
    ])

    def complete(**kwargs):
        messages = str(kwargs["messages"])
        assert "HIDDEN_SENTINEL" not in messages
        return next(decisions)

    client = NS(chat=NS(completions=NS(create=complete)))
    directory = tmp_path / "result"
    ledger = Ledger(tmp_path / "ledger.db")
    ledger.claim("fixture", "protocol")
    # Let the Planner finish at its exact cap in the budget scenario. The
    # Coder must inherit the persisted total instead of getting fresh tokens.
    monkeypatch.setenv("AGENT_TASK_MAX_TOKENS", token_limit)
    result = run_product({"instance_id": "fixture", "issue": "Set x to 2.", "base_commit": "upstream",
                          "image_id": "fixture-image", "snapshot_sha256": snapshot_digest(snapshot)},
                         snapshot, directory, ledger, client,
                         ReadOnlySandbox(), "protocol")
    calls = ledger.calls()
    assert result["trace_counts"]["rejected_tool_calls"] >= 1
    if token_limit == "60":
        assert result["outcome"] == "budget_exhausted", result
        assert [call["stage"] for call in calls] == ["planner", "planner"]
        assert summarize_calls(calls)["known_tokens"] == 60
        return
    assert result["workflow_status"] == "awaiting_diff_approval", result
    assert result["candidate_paths"] == ["buggy.py", "fresh.py"]
    assert [call["stage"] for call in calls] == ["planner", "planner", "coder", "coder", "coder", "reviewer"]
    assert summarize_calls(calls)["known_tokens"] == 180
    assert summarize_calls(calls)["estimated_usd"]["off_peak"] > 0



def test_evaluator_applies_candidate_and_hidden_tests_only_to_fresh_copy(tmp_path):
    from benchmark.evaluator import run_tests

    snapshot = tmp_path / "snapshot"
    snapshot.mkdir()
    (snapshot / "buggy.py").write_bytes(b"x = 1\n")
    candidate = """diff --git a/buggy.py b/buggy.py
--- a/buggy.py
+++ b/buggy.py
@@ -1 +1 @@
-x = 1
+x = 2
"""
    testcase = NS(
        repo="example/project", instance_id="example__project-1",
        fail_to_pass=("tests/test_private.py::test_fix",),
        pass_to_pass=("tests/test_existing.py::test_unrelated",),
        test_patch="""diff --git a/tests/test_private.py b/tests/test_private.py
new file mode 100644
--- /dev/null
+++ b/tests/test_private.py
@@ -0,0 +1 @@
+HIDDEN_SENTINEL = True
""",
    )

    class SandboxDouble:
        def run(self, workspace, argv, *, read_only_workspace, timeout):
            assert read_only_workspace
            assert (workspace / "tests/test_private.py").is_file()
            assert workspace != snapshot
            if argv[-1].endswith("::test_fix") and (workspace / "buggy.py").read_text() == "x = 1\n":
                return SandboxResult(1, "1 failed")
            return SandboxResult(0, "1 passed in 0.10s")

    first = run_tests(testcase, snapshot, tmp_path, SandboxDouble())
    assert first["baseline_failure_observed"] and first["pass_to_pass"] and not first["resolved"]
    second = run_tests(testcase, snapshot, tmp_path, SandboxDouble(), candidate,
                       pass_targets=first["pass_targets"])
    assert second["resolved"]
    assert not (snapshot / "tests").exists()
    assert (snapshot / "buggy.py").read_bytes() == b"x = 1\n"
