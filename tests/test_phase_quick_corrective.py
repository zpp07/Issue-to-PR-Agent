"""Budgeted repair, exact edits and static test discovery (no external services)."""
import hashlib
import json
from types import SimpleNamespace as NS

import pytest

from core.agent import run_agent
from core.candidate import git_run
from core.quick_context import failure_excerpt, revision_brief
from core.quick_environment import discover
from core.quick_quality import Quality
from core.quick_triage import analyze
from core.tools import build_tool_registry, make_executor, read_file
from tests.test_phase46 import _client, _tool_response
from tests.test_phase_quick_cli import checkout


@pytest.mark.parametrize("raw", ["null", "{", "[]", '"pytest"', "7", '{"argv":"pytest"}'])
@pytest.mark.parametrize("visible", [True, False])
def test_bad_command_arguments_are_rejected_without_losing_the_turn(raw, visible):
    bad = _tool_response("run_command", {}, "bad")
    bad.choices[0].message.tool_calls[0].function.arguments = raw
    responses = [bad, _tool_response("finish", {"result": "recovered"}, "done")]
    tools = build_tool_registry("run_command", "finish") if visible else build_tool_registry("finish")
    events, executed, state = [], [], {}

    def execute(name, args):
        executed.append(name)
        return "ok"

    result, _ = run_agent(_client(responses), "system", tools, "task", max_steps=2,
                          execute_tool=execute, on_event=events.append, run_state=state,
                          auto_finish_after_verified_patch=True)
    assert result == "recovered" and state["exit_reason"] == "finish"
    assert executed == ["finish"] and "completion_evidence" not in state
    calls = [(e["action"], e["status"]) for e in events if e["action"] in {"run_command", "finish"}]
    assert calls == [("run_command", "rejected"), ("finish", "ok")]


def test_anchor_hints_preserve_whitespace_and_never_guess_a_write(tmp_path):
    p = tmp_path / "mod.py"
    original = b"def one():\r\n    return 4  \r\ndef two():\r\n    return 4  \r\n"
    p.write_bytes(original)
    (tmp_path / "other.py").write_bytes(original)
    tool = make_executor(tmp_path, writable_files=["mod.py"])
    assert read_file(p, 2, 2) == "2:     return 4  \n"
    for old, reason in (("2:     return 4", "no_match"), ("return 4", "multiple_matches")):
        result = tool("replace_text", dict(path="mod.py", old=old, new="return 5"))
        assert result.metadata["edit_rejection"] == reason
        assert result.status == "rejected" and p.read_bytes() == original
        samples = [json.loads(s.split(" old=")[1]) for s in result.content.splitlines() if " old=" in s]
        assert len(samples) == 2 and all(original.count(s.encode()) == 1 for s in samples)
        assert "one()" in samples[0] and "two()" in samples[1]
    denied = tool("replace_text", dict(path="other.py", old="return 4", new="return 5"))
    assert "old=" not in denied.content and denied.metadata["edit_rejection"] == "not_in_plan"
    result = tool("replace_text", dict(path="mod.py", old=samples[1], new=samples[1].replace("4", "5")))
    assert result.metadata["mutation_applied"]
    assert p.read_bytes() == original.replace(b"two():\r\n    return 4", b"two():\r\n    return 5")


@pytest.mark.parametrize("old,path,extra", [
    ("  value = 4", "mod.py", True), ("value", "mod.py", True),
    ("value", "other.py", False), ("value = 4", "mod.py", False),
])
def test_only_exact_rejections_borrow_steps(tmp_path, old, path, extra):
    p = tmp_path / "mod.py"
    p.write_text("value = 4\nother = value\n")
    events = []
    replies = [_tool_response("replace_text", dict(path=path, old=old, new="value = 9"), "first"),
               _tool_response("replace_text", dict(path="mod.py", old="value = 4", new="value = 5"), "retry")]
    run_agent(_client(replies), "system", build_tool_registry("replace_text"), "task",
              max_steps=3, edit_reserve=2, execute_tool=make_executor(tmp_path, writable_files=["mod.py"]),
              on_event=events.append)
    edits = [e for e in events if e["action"] == "replace_text"]
    assert len(edits) == (2 if extra else 1)
    assert all("result_preview" not in e for e in edits)
    assert ("value = 5" in p.read_text()) == extra


def test_full_review_and_revision_fit_under_same_call_limit(tmp_path):
    s = dict(round_limit=2, routing=[dict(route="standard")])
    q = Quality(tmp_path, s, None, None, "base")
    q.repro = b"nonempty"
    client = NS(args=NS(max_calls=20), stats=dict(calls=6))
    assert q.coder_steps(client) == 7
    assert s["step_allocations"][0] == dict(remaining=14, coder=7, revision=4, review=3, edit_reserve=2)
    s["rounds"].append({"level": "L0"})
    client.stats["calls"] += 7
    assert q.coder_steps(client) == 4
    assert s["step_allocations"][-1]["review"] == 3
    assert "edit_reserve" not in s["step_allocations"][-1]


def test_failure_and_last_edit_survive_very_long_logs():
    noise = "warnings...\n" * 200
    log = noise + "E   assert got == want\n" + noise + "FAILED tests/test_example.py\n"
    text = failure_excerpt(log)
    assert "got == want" in text and "FAILED" in text and len(text) <= 1200
    diff = ("diff --git a/a.py b/a.py\n--- a/a.py\n+++ b/a.py\n@@ -1,52 +1,52 @@\n"
            "+first_change\n" + " other\n" * 50 + "-wrong\n+last_change\n")
    brief = revision_brief(NS(tree="abc", diff=diff), log, "")
    assert "first_change" in brief and "last_change" in brief and "wrong" not in brief


def test_reexported_class_needs_usage_and_named_member(tmp_path):
    root = checkout("sample/package", tmp_path)
    lib = root / "src/package"
    lib.mkdir(parents=True)
    (lib / "internals.py").write_text("class Storage:\n    def items(self): pass\n")
    (lib / "adapter.py").write_text("from .internals import Storage\nclass Cache(Storage): pass\n")
    examples = {"active": "from package import Storage as Alias\nAlias().items()",
                "child": "from package import Cache\nCache().items()",
                "import_only": "from package import Storage\nother.items()",
                "other": "from elsewhere import Storage\nStorage().items()",
                "no_call": "from package import Storage\nStorage()"}
    for name, source in examples.items():
        (root / f"tests/test_{name}.py").write_text(source)
    git_run(root, ["add", "."])
    data = analyze(root, discover(root), dict(title="items broken", body="Storage Cache"))
    assert set(data["tests"]) == {"tests/test_active.py", "tests/test_child.py"}
    assert data["covered_sources"] == ["src/package/internals.py"]
    (lib / "unrelated.py").write_text("class Other:\n    def items(self): pass\n")
    git_run(root, ["add", "."])
    assert not analyze(root, discover(root), dict(title="items broken", body="Storage Cache"))["tests"]


def test_short_class_name_disambiguates_generic_method(tmp_path):
    root = checkout("sample/package", tmp_path)
    (root / "cache.py").write_text("class TTL:\n    def count(self): pass\n")
    (root / "b.py").write_text("def count(): return 1\n")
    (root / "tests/test_cache.py").write_text("from cache import TTL\n")
    git_run(root, ["add", "."])
    result = analyze(root, discover(root), dict(title="TTL count wrong"))
    assert result["covered_sources"] == ["cache.py"]


def test_reverted_candidate_and_review_block_are_not_reported_as_failed_tests(tmp_path):
    from core.quick_recovery import blocked_candidate, diagnose
    from core.quick_report import last_result, report
    folder = tmp_path / "123456789abc"
    folder.mkdir()
    digest = hashlib.sha256(b"changed").hexdigest()
    data = dict(status="validation_failed", issue="example", active_role="Reviewer",
                reviewer_started=True, diff_sha256=digest,
                rounds=[dict(level="L3", public_exit=0, repro_exit=0, diff_sha256=digest)])
    notes = b"<script>unsafe()</script>"
    (folder / "review-notes.txt").write_bytes(notes)
    data["review_notes_sha256"] = hashlib.sha256(notes).hexdigest()
    def render():
        (folder / "result.json").write_text(json.dumps(data))
        return report(folder).read_text(encoding="utf8")

    page = render()
    assert "审查后未放行" in page and "审查后未放行" in last_result(tmp_path)
    assert "&lt;script&gt;" in page and "<script>" not in page
    (folder / "review-notes.txt").write_text("changed")
    assert "审查反馈缺失或摘要不匹配" in render()
    for flags in [dict(review_skipped="model_limit"), dict(model_error={"role":"Reviewer"}),
                  dict(diff_sha256="other"), dict(status="awaiting_diff_approval")]:
        assert blocked_candidate(dict(data, **flags)) is None
    data.update(diff_sha256=hashlib.sha256(b"").hexdigest(), active_role="Coder", reviewer_started=False)
    assert "修订后无候选" in render() and "修订后无候选" in last_result(tmp_path)
    assert "/retry" not in diagnose(data) and "未批准候选缺失" not in render()
