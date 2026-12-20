from types import SimpleNamespace as NS

import pytest

from benchmark import p0_meter
from benchmark.p0_meter import BatchStopped, Ledger, summarize_calls
from benchmark.product_runner import planned_target, run_product, snapshot_digest
from core.policy import CommandPolicy
from core.sandbox import SandboxResult
from issue_to_pr import PLANNER_PROMPT


def test_formal_public_suite_accepts_multiple_frozen_selectors(tmp_path):
    from benchmark.product_runner import formal_issue, validate_public_test_paths

    first = "test_component.py"
    second = "test_cli.py"
    for path in (first, second, "-options.py"):
        (tmp_path / path).touch()
    selectors = [first, f"{second}::test_regression"]
    validate_public_test_paths(selectors, tmp_path)
    issue = {"issue": "Preserve the CLI option", "public_test_paths": selectors}
    assert "、".join(selectors) in formal_issue(issue)
    assert formal_issue({"issue": "plain"}) == "plain"
    for invalid in ([], [first, first], ["../test.py"], ["-options.py"], ["test_missing.py"]):
        with pytest.raises(ValueError, match="Invalid public test paths"):
            validate_public_test_paths(invalid, tmp_path)


def test_frozen_snapshot_checkout_preserves_archive_bytes(tmp_path):
    from benchmark.product_runner import make_base
    from core.candidate import git_run

    archive = tmp_path / "archive"
    archive.mkdir()
    (archive / ".gitattributes").write_bytes(b"*.py text eol=crlf\n")
    (archive / "sample.py").write_bytes(b"answer = 42\n")
    base = tmp_path / "base"
    checkout = tmp_path / "checkout"
    make_base(archive, base)
    git_run(base, ["worktree", "add", "--detach", str(checkout)])
    assert snapshot_digest(checkout, worktree=True) == snapshot_digest(archive)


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


def test_paused_request_reserves_budget_without_altering_old_ledger(tmp_path):
    from benchmark.product_runner import INTERRUPTED_CALL_RESERVE, historical_usage, usage_summary, write_json
    from benchmark.protocol import file_sha256

    previous = Ledger(tmp_path / "old.db")
    previous.claim("paused", "old")
    previous.begin_call("paused", "planner")
    with pytest.raises(BatchStopped):
        historical_usage(previous.path)
    summary = tmp_path / "pause.json"
    call = previous.calls()[0]
    pause = {"paused_by_user": True, "runs": [{"id": "paused", "done": 0}],
             "unsettled_calls": [{key: call[key] for key in
                                  ("id", "run_id", "stage", "status", "started_at")}],
             "usage": {"known_tokens": 0}}
    write_json(summary, pause)
    before = file_sha256(previous.path)
    prior = historical_usage(previous.path, summary)
    assert prior["tokens"] == 0 and prior["reserved_tokens"] == INTERRUPTED_CALL_RESERVE
    current = Ledger(tmp_path / "new.db")
    current.reserve_prior_usage(prior["ledger_sha256"], prior["tokens"], prior["reserved_tokens"])
    assert usage_summary(current.path)["campaign_budget_tokens"] == INTERRUPTED_CALL_RESERVE
    assert usage_summary(current.path)["campaign_known_tokens"] == 0
    assert file_sha256(previous.path) == before
    write_json(summary, {**pause, "unsettled_calls": []})
    with pytest.raises(BatchStopped):
        historical_usage(previous.path, summary)


def test_terminal_provider_timeout_is_only_reserved_with_explicit_opt_in(tmp_path):
    from benchmark.product_runner import INTERRUPTED_CALL_RESERVE, historical_usage

    ledger = Ledger(tmp_path / "timeout.sqlite3")
    ledger.claim("hydra", "protocol")
    call = ledger.begin_call("hydra", "reviewer")
    ledger.end_call(call, status="provider_failed", seconds=60, detail="APITimeoutError: None")
    with pytest.raises(BatchStopped):
        historical_usage(ledger.path, reserve_timeout=True)
    ledger.finish("hydra", {"outcome": "provider_failed"})
    with pytest.raises(BatchStopped):
        historical_usage(ledger.path)
    reserved = historical_usage(ledger.path, reserve_timeout=True)
    assert reserved["reserved_timeout_call_id"] == call
    assert reserved["tokens"] == 0 and reserved["reserved_tokens"] == INTERRUPTED_CALL_RESERVE
    assert ledger.calls()[0]["tokens"] is None


@pytest.mark.parametrize(("token_limit", "reviewer_off"), [("1200000", False), ("60", False), ("1200000", True)])
def test_actual_product_calls_and_candidate_export(tmp_path, monkeypatch, token_limit, reviewer_off):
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
            assert argv[argv.index(marker) + 1:] == ["test_existing.py", "test_fresh.py"]
            return SandboxResult(0, marker + json.dumps({"collected": 1, "cases": 1, "passed": 1,
                                                        "failed": 0, "errors": 0, "skipped": 0}))

    snapshot = tmp_path / "snapshot"
    snapshot.mkdir()
    (snapshot / "buggy.py").write_text("x = 1\n", encoding="utf-8")
    (snapshot / "test_existing.py").touch()
    private_file = tmp_path / "private.txt"
    private_file.write_text("HIDDEN_SENTINEL", encoding="utf-8")
    decisions = iter([
        reply("read_file", {"path": str(private_file)}),
        reply("plan_finish", plan(["buggy.py", "test_fresh.py"])),
        reply("replace_text", {"path": "buggy.py", "old": "x = 1", "new": "x = 2"}),
        reply("write_file", {"path": "test_fresh.py", "content": "def test_new(): pass\n"}),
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
    if reviewer_off:
        from benchmark.formal_reviewer_off import without_reviewer
        from benchmark.quality_budget import StageBudget, StageMeteredProvider

        monkeypatch.setattr("issue_to_pr.multi_agent_review", without_reviewer)
        budget = StageBudget(tmp_path / "stage.sqlite3")
        client = StageMeteredProvider(client, budget)
    monkeypatch.setenv("AGENT_TASK_MAX_TOKENS", token_limit)
    result = run_product({"instance_id": "fixture", "issue": "Set x to 2.", "base_commit": "upstream",
                          "public_test_paths": ["test_existing.py"],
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
    if reviewer_off:
        from contextlib import closing
        from benchmark.evaluator import run_tests

        assert result["workflow_status"] == "validation_failed", result
        assert result["reviewer_passed"] is False and result["public_test_exit_code"] == 0
        assert not (directory / "diff_review").exists()
        assert [call["stage"] for call in calls] == ["planner", "planner", "coder", "coder", "coder"]
        with closing(budget.connect()) as db:
            assert db.execute("SELECT sum(tokens) FROM reservations WHERE state='settled'").fetchone()[0] == 150
        case = NS(repo="example/project", instance_id="fixture", fail_to_pass=("test_private.py::test_fix",),
                  pass_to_pass=("test_existing.py::test_regression",),
                  test_patch="diff --git a/test_private.py b/test_private.py\nnew file mode 100644\n"
                             "--- /dev/null\n+++ b/test_private.py\n@@ -0,0 +1 @@\n+HIDDEN_SENTINEL = True\n")

        class IndependentSandbox:
            def run(self, workspace, argv, *, read_only_workspace, timeout):
                assert read_only_workspace
                assert (workspace / "test_private.py").is_file()
                assert (workspace / "buggy.py").read_text(encoding="utf-8") == "x = 2\n"
                return SandboxResult(0, "1 passed in 0.10s")

        score = run_tests(case, snapshot, tmp_path, IndependentSandbox(),
                          (directory / "diff").read_bytes().decode("utf-8"),
                          pass_targets=list(case.pass_to_pass))
        assert score["resolved"]
        assert not (snapshot / "test_private.py").exists()
        assert "reviewer_omitted" in (directory / "trace.jsonl").read_text(encoding="utf-8")
        return

    assert result["workflow_status"] == "awaiting_diff_approval", result
    assert result["candidate_paths"] == ["buggy.py", "test_fresh.py"]
    assert [call["stage"] for call in calls] == ["planner", "planner", "coder", "coder", "coder", "reviewer"]
    assert summarize_calls(calls)["known_tokens"] == 180
    assert summarize_calls(calls)["estimated_usd"]["off_peak"] > 0
    assert summarize_calls(calls, pricing=None)["known_tokens"] == 180
    assert summarize_calls(calls, pricing=None)["estimated_usd"] is None



@pytest.mark.parametrize("repository", ["example/project", "facebookresearch/hydra"])
def test_evaluator_applies_candidate_and_hidden_tests_only_to_fresh_copy(tmp_path, repository):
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
        repo=repository, instance_id="example__project-1",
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
            if not read_only_workspace:
                assert repository == "facebookresearch/hydra"
                assert argv == ["python", "setup.py", "antlr"]
                assert not (workspace / "tests/test_private.py").exists()
                generated = workspace / "hydra/grammar/gen/parser.py"
                generated.parent.mkdir(parents=True)
                generated.write_bytes(b"generated\n")
                return SandboxResult(0, "prepared")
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


def test_product_coder_surfaces_no_progress_before_exhausting_steps(tmp_path):
    from coder_reviewer import multi_agent_review
    from core.tools import make_executor
    from issue_to_pr import SEARCH_CODER_TOOLS

    path = tmp_path / "buggy.py"
    path.write_text("x = 1\n", encoding="utf-8")
    turns = iter([reply("read_file", {"path": "buggy.py"}) for _ in range(8)] + [
        reply("progress_decision", {"choice": "abandon", "reason": "Evidence is insufficient"}),
    ])
    client = NS(chat=NS(completions=NS(create=lambda **_: next(turns))))
    trace = []
    passed, _, _, usage = multi_agent_review(
        client, path, workspace=tmp_path, coder_tools=SEARCH_CODER_TOOLS, max_rounds=1,
        has_candidate_patch=lambda: False, executor=make_executor(tmp_path), on_event=trace.append,
        verbose=False,
    )
    assert not passed and usage.total_tokens == 270
    assert any(row["action"] == "no_progress_intervention" for row in trace)
    assert any(row.get("exit_reason") == "no_progress" for row in trace)
    assert path.read_text(encoding="utf-8") == "x = 1\n"


def test_invalid_planner_paths_can_be_corrected_before_approval(tmp_path):
    from benchmark.product_runner import make_base
    from core.audit import TaskStore
    from core.workflow import IssueToPRWorkflow
    from issue_to_pr import IssueToPRService

    snapshot = tmp_path / "snapshot"
    snapshot.mkdir()
    (snapshot / "buggy.py").write_text("x = 1\n", encoding="utf-8")
    base = tmp_path / "base"
    make_base(snapshot, base)
    workflow = IssueToPRWorkflow(TaskStore(tmp_path / "tasks.sqlite3"), tmp_path / "workspaces")
    context = workflow.create_task(base, "Fix the issue")
    replies = iter([
        reply("plan_finish", plan(["buggy.py", "tests/(add a fixture: config.yaml)"])),
        reply("plan_finish", plan(["buggy.py", "tests/config.yaml"])),
    ])
    client = NS(chat=NS(completions=NS(create=lambda **_: next(replies))))
    service = IssueToPRService(workflow, client)
    service.plan_existing(context.task_id)
    assert workflow.store.task(context.task_id)["status"] == "awaiting_plan_approval"


def test_budget_exhaustion_does_not_repeat_public_verification(tmp_path):
    from coder_reviewer import multi_agent_review
    from core.tools import make_executor

    replies = iter([reply("finish", {"result": "candidate"}),
                    reply("review_finish", {"passed": True, "issues": []})])
    client = NS(chat=NS(completions=NS(create=lambda **_: next(replies))))
    checks = []

    def evidence():
        checks.append("verified")
        return "verified"

    passed, _, rounds, usage = multi_agent_review(
        client, tmp_path / "buggy.py", workspace=tmp_path, executor=make_executor(tmp_path),
        has_candidate_patch=lambda: True, review_evidence=evidence, max_tokens=50, verbose=False,
    )
    assert not passed and rounds == 1 and usage.total_tokens == 60
    assert checks == ["verified"]


def test_reviewer_requires_bounded_reads_but_keeps_full_candidate(tmp_path):
    from coder_reviewer import multi_agent_review

    patch = "FULL_CANDIDATE_" + "a" * 6_000
    oversized = "LARGE_SOURCE_" + "b" * 5_000
    turns = iter([
        reply("finish", {"result": "edited"}),
        reply("read_file", {"path": "buggy.py"}),
        reply("review_finish", {"passed": True, "issues": []}),
    ])
    requests = []

    def completion(**kwargs):
        requests.append(str(kwargs["messages"]))
        return next(turns)

    client = NS(chat=NS(completions=NS(create=completion)))
    passed, _, _, _ = multi_agent_review(
        client, tmp_path / "buggy.py", workspace=tmp_path,
        executor=lambda name, args: oversized if name == "read_file" else args,
        has_candidate_patch=lambda: True, review_evidence=lambda: patch, verbose=False,
    )
    assert passed and patch in requests[1]
    assert oversized not in requests[2]


def test_reviewer_provider_error_does_not_restart_verification(tmp_path):
    from coder_reviewer import multi_agent_review
    from core.client import LLMCallError

    checks = []
    calls = []

    def complete(**kwargs):
        calls.append(kwargs)
        if len(calls) == 1:
            return reply("finish", {"result": "edited"})
        raise LLMCallError("timed out", retryable=True)

    def evidence():
        checks.append("verified")
        return "verified"

    client = NS(chat=NS(completions=NS(create=complete)))
    passed, _, rounds, _ = multi_agent_review(
        client, tmp_path / "buggy.py", workspace=tmp_path, review_evidence=evidence,
        has_candidate_patch=lambda: True, verbose=False,
    )
    assert not passed and rounds == 1
    assert len(calls) == 2 and checks == ["verified"]


def test_evaluator_allows_only_new_unprotected_test_modules(tmp_path):
    from benchmark.evaluator import diff_paths, protected_changes

    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "test_existing.py").write_text("assert True", encoding="utf-8")
    candidate = """diff --git a/tests/test_new.py b/tests/test_new.py
new file mode 100644
--- /dev/null
+++ b/tests/test_new.py
@@ -0,0 +1 @@
+assert True
"""
    allowed = diff_paths(tmp_path, candidate)
    assert allowed == {"tests/test_new.py"}
    assert protected_changes(tmp_path, allowed, set(), []) == []
    assert protected_changes(tmp_path, allowed, {"tests/test_new.py"}, []) == ["tests/test_new.py"]
    added = {"tests/test_existing.py", "tests/conftest.py", "module.py", "tests/fixture.yml"}
    assert protected_changes(tmp_path, added, set(), ["module.py::test_example"]) == sorted(added)


def test_product_diff_round_trips_through_evaluator(tmp_path):
    from benchmark.product_runner import make_base
    from benchmark.real_verify import _apply
    from core.candidate import candidate, committed_diff, git_run

    original = tmp_path / "original"
    original.mkdir()
    original_bytes = b"before\r\nkeep context  \r\n"
    (original / "mixed.txt").write_bytes(original_bytes)
    repo = tmp_path / "repo"
    make_base(original, repo)
    base = git_run(repo, ["rev-parse", "HEAD"]).stdout.strip()
    expected = b"after\r\nkeep context  \r\n"
    (repo / "mixed.txt").write_bytes(expected)
    patch = candidate(repo, base)
    assert patch.diff.endswith(" keep context  \r\n")
    assert committed_diff(repo, base, patch.tree) == patch.diff
    _apply(original, patch.diff)
    assert (original / "mixed.txt").read_bytes() == expected


@pytest.mark.parametrize("eol", [b"\n", b"\r\n"])
def test_agent_file_edits_preserve_existing_line_endings(tmp_path, eol):
    from core.tools import replace_text, write_file

    source = tmp_path / "existing.py"
    source.write_bytes(eol.join([b"a = 1", b"b = 2", b"tail = True", b""]))
    assert replace_text(source, "a = 1\nb = 2", "a = 4\nb = 2").startswith("已更新")
    assert source.read_bytes() == eol.join([b"a = 4", b"b = 2", b"tail = True", b""])
    assert write_file(source, "a = 5\ntail = True\n").startswith("已写入")
    assert source.read_bytes() == eol.join([b"a = 5", b"tail = True", b""])
    new = tmp_path / "new.py"
    write_file(new, "value = 1\n")
    assert new.read_bytes() == b"value = 1\n"


@pytest.mark.parametrize("tamper", [False, True])
def test_public_preparation_is_scoped_and_verification_read_only(tmp_path, tamper):
    import json
    from benchmark.product_runner import make_base
    from core.candidate import candidate, git_run
    from core.verification import PublicPreparation, verify_public

    source = tmp_path / "original"
    source.mkdir()
    (source / "parser.g4").write_bytes(b"grammar")
    (source / "gen").mkdir()
    (source / "gen/.gitignore").write_text("*.py\n", encoding="utf-8")
    repo = tmp_path / "repo"
    make_base(source, repo)
    base = git_run(repo, ["rev-parse", "HEAD"]).stdout.strip()
    seen = []

    class SandboxDouble:
        def run(self, workspace, argv, *, workdir, read_only_workspace, timeout):
            seen.append(read_only_workspace)
            assert workspace != repo
            if not read_only_workspace:
                assert tuple(argv) == ("python", "setup.py", "antlr")
                (workspace / "gen/parser.py").write_text("a = 1", encoding="utf-8")
                if tamper:
                    (workspace / "parser.g4").write_bytes(b"tampered")
                return SandboxResult(0, "generated", image_id="pinned")
            assert (workspace / "gen/parser.py").is_file()
            marker = next(part for part in argv if part.startswith("PUBLIC_JUNIT_"))
            counts = {"cases": 1, "collected": 1, "passed": 1, "failed": 0}
            return SandboxResult(0, marker + json.dumps(counts), image_id="pinned")

    code, _, evidence = verify_public(
        repo, [], SandboxDouble(), base_commit=base, expected_tree=candidate(repo, base).tree,
        preparation=PublicPreparation(("python", "setup.py", "antlr"), "gen"),
    )
    assert evidence["snapshot_unchanged"] is not tamper
    assert seen == ([False] if tamper else [False, True])
    assert bool(code) is tamper
    assert not (repo / "gen/parser.py").exists()
    assert (repo / "parser.g4").read_bytes() == b"grammar"



@pytest.mark.parametrize(
    ("summary", "passed"),
    [
        ("7 passed in 86.73s (0:01:26)", True),
        ("===== 5 passed in 85.30s (0:01:25) =====", True),
        ("1 passed in 0.05s", True),
        ("1 failed, 5 passed in 85.30s (0:01:25)", False),
        ("0 passed in 85.30s (0:01:25)", False),
    ],
)
def test_independent_evaluator_accepts_pytest_long_duration_summary(summary, passed):
    from benchmark.evaluator import PASSED

    assert bool(PASSED.search(summary)) is passed
