import json
from types import SimpleNamespace

import pytest

from benchmark.product_runner import make_base, snapshot_digest
from benchmark.protocol import sha256_bytes
from benchmark.reviewer_fixed_candidate import review_one
from core.candidate import candidate, git_run


def test_fixed_review_uses_only_public_evidence_and_rejects_changed_input(tmp_path):
    snapshot = tmp_path / "snapshot"
    snapshot.mkdir()
    (snapshot / "buggy.py").write_text("value = 1\n", encoding="utf-8")
    repo = tmp_path / "repo"
    make_base(snapshot, repo)
    base = git_run(repo, ["rev-parse", "HEAD"]).stdout.strip()
    (repo / "buggy.py").write_text("value = 2\n", encoding="utf-8")
    patch = candidate(repo, base).diff
    report = "one test passed"
    item = {"candidate_id": "owner__repo-1/round-1", "instance": "owner__repo-1", "round": 1,
            "issue": "fix value", "base_commit": "base", "public_snapshot": str(snapshot),
            "public_snapshot_sha256": snapshot_digest(snapshot), "candidate_diff": patch,
            "candidate_sha256": sha256_bytes(patch.encode()), "public_test_paths": ["test_buggy.py"],
            "public_test_exit_code": 0, "public_test_report": report,
            "public_report_sha256": sha256_bytes(report.encode()), "public_report_kind": "historical",
            "historical_test_exit_code": 0}
    requests = []

    def create(**kwargs):
        requests.append(kwargs)
        call = SimpleNamespace(id="review", type="function", function=SimpleNamespace(
            name="review_finish", arguments=json.dumps({"passed": True, "issues": []})))
        return SimpleNamespace(usage=SimpleNamespace(prompt_tokens=10, completion_tokens=2),
                               choices=[SimpleNamespace(message=SimpleNamespace(content=None, tool_calls=[call]))])

    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    result = review_one(item, client, tmp_path)
    assert result["verdict"] == {"passed": True, "issues": []}
    assert result["known_tokens"] == 12
    assert {schema["function"]["name"] for schema in requests[0]["tools"]} == {
        "search_code", "read_file", "read_symbol", "review_finish"}
    assert "independent_resolved" not in str(requests[0])
    with pytest.raises(ValueError, match="Unexpected public input fields"):
        review_one(item | {"independent_resolved": True}, client, tmp_path)
    with pytest.raises(ValueError, match="Public report hash changed"):
        review_one(item | {"public_test_report": "altered"}, client, tmp_path)


def test_fixed_review_rejects_write_and_private_path_requests(tmp_path):
    snapshot = tmp_path / "snapshot"
    snapshot.mkdir()
    (snapshot / "buggy.py").write_text("value = 1\n", encoding="utf-8")
    repo = tmp_path / "repo"
    make_base(snapshot, repo)
    base = git_run(repo, ["rev-parse", "HEAD"]).stdout.strip()
    (repo / "buggy.py").write_text("value = 2\n", encoding="utf-8")
    patch = candidate(repo, base).diff
    secret = tmp_path / "private.json"
    secret.write_text("PRIVATE_LABEL_SENTINEL", encoding="utf-8")
    item = {"candidate_id": "owner__repo-1/round-1", "instance": "owner__repo-1", "round": 1,
            "issue": "fix value", "base_commit": "base", "public_snapshot": str(snapshot),
            "public_snapshot_sha256": snapshot_digest(snapshot), "candidate_diff": patch,
            "candidate_sha256": sha256_bytes(patch.encode()), "public_test_paths": ["test_buggy.py"],
            "public_test_exit_code": 0, "public_test_report": "ok", "public_report_sha256": sha256_bytes(b"ok"),
            "public_report_kind": "historical", "historical_test_exit_code": 0}
    turns = iter([
        ("write_file", {"path": "buggy.py", "content": "malicious"}),
        ("run_command", {"argv": ["python", "-m", "pytest", "-q"]}),
        ("read_file", {"path": str(secret)}),
        ("review_finish", {"passed": False, "issues": ["insufficient evidence"]}),
    ])
    requests = []

    def create(**kwargs):
        requests.append(str(kwargs["messages"]))
        name, args = next(turns)
        call = SimpleNamespace(id=name, type="function", function=SimpleNamespace(name=name, arguments=json.dumps(args)))
        return SimpleNamespace(usage=SimpleNamespace(prompt_tokens=10, completion_tokens=2),
                               choices=[SimpleNamespace(message=SimpleNamespace(content=None, tool_calls=[call]))])

    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    result = review_one(item, client, tmp_path)
    assert [entry["status"] for entry in result["trace"][:3]] == ["rejected", "rejected", "rejected"]
    assert result["verdict"]["passed"] is False
    assert all("PRIVATE_LABEL_SENTINEL" not in request for request in requests)
    assert secret.read_text(encoding="utf-8") == "PRIVATE_LABEL_SENTINEL"
