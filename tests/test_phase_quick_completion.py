import json
import sys
from types import SimpleNamespace as NS

import pytest

from core import quick_cli as cli
from core.candidate import git_run
from core.quick_quality import Quality, failure_kind
from core.quick_triage import lightweight_target
from tests.test_phase_quick_cli import FixtureRunner, URL, checkout, response


@pytest.mark.parametrize("stmt,valid", [
    ("assert scale(42) == 3", True),
    ("result = obj.scale(42)\n    assert list(result) == [3]", True),
    ("scale(42)\n    assert value == 3", False),
    ("result = scale(42)\n    assert unrelated == 3", False),
    ("assert other(42) == 3", False),
    ("raise OverflowError()", False),
    ("with pytest.raises(OverflowError): scale(42)", False),
])
def test_crash_requires_a_checked_result_and_trace(stmt, valid):
    code = ("def test_x():\n    " + stmt).encode()
    failure = dict(error="OverflowError", callee="scale", source="demo.py", phase="call", origin=False, line=2)
    issue = "scale(42) raises OverflowError"
    assert (not failure_kind(code, dict(failure=failure), issue)) == valid
    for change in (dict(phase="setup"), dict(origin=True), dict(source=None),
                   dict(callee="setup"), dict(error="ImportError"), dict(line=None)):
        assert failure_kind(code, dict(failure={**failure, **change}), issue + " ImportError")
    for incomplete in ("", "scale is broken", "OverflowError in rescale()"):
        assert failure_kind(code, dict(failure=failure), incomplete)


def test_economy_scope_requires_unambiguous_evidence(tmp_path):
    (tmp_path / "m.py").write_text("def scale(n): return n\n")
    source = dict(path="m.py", symbols={"scale": 1})
    state = dict(mode="economy", repro_sha256="present", automatic_focus=True,
                 admission=dict(kind="缺陷"), triage=dict(sources=[source],
                 covered_sources=["m.py"], tests={"test_m.py": "m"}))
    repro = b"def test_it():\n    fn = m.scale\n    assert fn(2)==3"

    def target(**options):
        return lightweight_target(tmp_path, {"title":"scale fails"}, {**state,**options}, repro)
    assert target()[:2] == ("m.py", "scale")
    assert not target(mode="balanced")
    assert not target(automatic_focus=False)
    assert not target(repro_sha256=None)
    assert not target(admission=dict(kind="重构"))
    assert not target(repro_crash=dict(source="other.py",callee="scale"))
    state["triage"]["sources"].append(dict(source,path="other.py"))
    assert not target()


def test_no_repeat_validation_on_timed_out_tree(tmp_path):
    root = checkout("sample/package", tmp_path)
    (root/"buggy.py").write_text("x = 2\n")
    patch = cli.candidate(root, "HEAD")
    client = NS(stopped=True)
    state = dict(tool_timeout_tree=patch.tree)
    q = Quality(tmp_path, state, None, None, "HEAD")
    assert "超时" in q.stop(root, client, "before_validation")
    assert state["unverified_tree"] == patch.tree
    assert not state.get("final_check_tree")


@pytest.mark.parametrize("retry", ["none", "syntax", "plan", "drift", "low_budget", "revision", "empty", "verified"])
def test_economy_reaches_review_with_one_request_left(tmp_path, monkeypatch, retry):
    bad = "raise OverflowError('too big')"

    def clone(name, parent, **kwargs):
        root = checkout(name, parent)
        (root/"scale.py").write_text(f"def scale(n):\n    {bad}\n", encoding="utf8")
        (root/"tests/test_scale.py").write_text("def test_example(): assert True\n")
        git_run(root, ["add", "."])
        git_run(root, ["-c","user.name=test","-c","user.email=test@example.com","commit","-m","example"])
        return root
    monkeypatch.setattr(cli, "clone_public_repository", clone)
    monkeypatch.setattr(cli.GitHubAPI, "get_issue", lambda self, repo, n: dict(
        repository=repo, number=n, title="scale fails with OverflowError",
        body="Expected scale(42) == 21", html_url=URL, state="open"))
    monkeypatch.setattr(cli.quick_admission, "require_runtime", lambda paid: None)
    monkeypatch.setattr(cli, "prepare", lambda *_: FixtureRunner())
    test = "def test_it():\n    from scale import scale\n    assert scale(42) == 21"
    replies = [
        NS(usage=NS(prompt_tokens=10,completion_tokens=5),choices=[NS(message=NS(content=test))]),
        response("read_file",path="scale.py"),
        response("read_file",path="tests/test_scale.py"),
        response("plan_finish",goal="repair",affected_files=["scale.py"],steps=["fix scale"],
                 risks=["check"],allowed_commands=[["python","-m","pytest","-q"]]),
        response("replace_text",path="scale.py",old=bad,new="return n // 2"),
        response("review_finish",passed=True,issues=[]),
    ]
    if retry == "verified":
        replies.insert(-1, response("run_tests"))
    if retry == "syntax":
        replies.insert(0, NS(usage=NS(prompt_tokens=10,completion_tokens=5),
                             choices=[NS(message=NS(content="def test_bad(:"))]))
    if retry in ("plan", "low_budget"):
        replies.insert(1, NS(usage=NS(prompt_tokens=10,completion_tokens=5),
                             choices=[NS(message=NS(content="need more context", tool_calls=[]))]))
        replies.insert(-1, response("finish", result="ready for tests"))
    if retry == "revision":
        replies[-2:-1] = [
            response("replace_text", path="scale.py", old=bad, new="return n"),
            *[response("read_file", path="scale.py") for _ in range(10)],
            response("replace_text", path="scale.py", old="return n", new="return n // 2"),
            response("finish", result="revised"),
        ]
    if retry == "empty":
        replies[-2:] = [response("read_file", path="scale.py")]
    if retry == "drift":
        from core.quick_context import PlanEvidence
        original = PlanEvidence.handoff
        monkeypatch.setattr(PlanEvidence, "handoff",
                            lambda *a: dict(original(*a), plan_sha256="stale"))
    requests = []

    def request(**kwargs):
        requests.append(kwargs)
        return replies.pop(0)
    monkeypatch.setattr(cli,"make_client",lambda **_: NS(chat=NS(completions=NS(create=request))))
    code = cli.main(["fix", URL, "--smart", "--auto", "--mode", "economy", "--reproduce",
                     "--python", f"3.{sys.version_info.minor}", "--max-calls",
                     "20" if retry in ("plan", "revision") else "9" if retry == "verified" else "7" if retry == "syntax" else "6",
                     "--output", str(tmp_path), "--min-free-mib", "1"])
    result, = tmp_path.glob("*/result.json")
    row = json.loads(result.read_bytes())
    if retry == "empty":
        assert code != 0 and row["validation_state"] == "no_candidate"
        assert not row["rounds"] and not row["reviewer_started"]
        assert "未生成候选补丁" in (result.parent/"review.html").read_text(encoding="utf8")
        assert not (result.parent/"candidate.patch").exists()
        return
    if retry in ("drift", "low_budget"):
        assert code != 0 and not (result.parent/"candidate.patch").exists()
        assert len(requests) == (4 if retry == "drift" else 2)
        assert not row["rounds"]
        return
    if retry == "syntax":
        assert "语法" in row["repro_retry"]
        assert (result.parent/"invalid-repro/frozen.py").read_bytes() == b"def test_bad(:"
    if retry == "plan":
        assert [step["route"] for step in row["routing"]] == ["light","full"]
        assert row["planner_limits"] == [4,6]
    assert json.loads((result.parent/"handoff.json").read_bytes())["target"]["symbol"] == "scale"
    assert code == 0 and row["status"] == "awaiting_diff_approval"
    assert row["repro_crash"]["callee"] == "scale"
    assert row["lightweight"]["path"] == "scale.py"
    if retry == "revision":
        assert [r["level"] for r in row["rounds"]] == ["L0", "L3"]
        context = requests[15]["messages"][1]["content"]
        assert row["rounds"][0]["tree"] in context and "候选当前源码片段" in context
        assert "return n" in context and "冻结复现" in context
        verdict = requests[-1]["messages"][1]["content"]
        assert "完整候选 Diff" in verdict and row["rounds"][1]["tree"] in verdict
        assert "候选当前源码片段" not in verdict
        assert row["step_allocations"][0]["revision"] == 4
        assert row["routing"][-1]["route"] == "full"
        assert row["review_route"].startswith("完整")
        assert row["usage"]["calls"] == len(requests) == 18
        assert row["usage"]["unknown"] == 0
        return
    assert row["rounds"][0]["repro_exit"] == 0
    if retry == "verified":
        assert row["coder_stop"]["tree"] == row["rounds"][0]["tree"]
        assert row["coder_stop"]["diff_sha256"] == row["diff_sha256"]
        assert row["role_usage"]["Coder"]["calls"] == 2
        assert row["role_usage"]["Reviewer"]["calls"] == 1
        assert row["rounds"][0]["public_exit"] == 0
        assert (result.parent / "coder-1.log").is_file()
        assert (result.parent / "round-1/public.log").is_file()
        return
    assert len(requests) == row["usage"]["calls"] == {"none":6,"syntax":7,"plan":8}[retry]
    if retry != "plan":
        assert [s["function"]["name"] for s in requests[-3]["tools"]] == ["plan_finish"]
    assert row["role_usage"]["Reviewer"]["calls"] == 1
    assert "轻量规划" in (result.parent/"review.html").read_text(encoding="utf8")
