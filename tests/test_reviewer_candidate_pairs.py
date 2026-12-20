import hashlib
import json

import pytest

from benchmark import reviewer_candidate_pairs


def test_candidate_pair_verifies_provenance_and_marks_missing_input(tmp_path, monkeypatch):
    run = tmp_path / "batch" / "runs" / "owner__repo-1"
    run.mkdir(parents=True)
    patch = "diff --git a/a b/a\n"
    digest = hashlib.sha256(patch.encode()).hexdigest()
    report = b"test output"
    (run / "test_report").write_bytes(report)
    report_hash = hashlib.sha256(report).hexdigest()
    (run / "result.json").write_text(json.dumps({"workflow_base_commit": "base"}))
    event = {"tree": "tree", "diff_sha256": digest, "test_report_sha256": report_hash, "exit_code": 0}
    (run / "events.json").write_text(json.dumps([{"event_type": "public_candidate_verified", "payload": json.dumps(event)}]))
    verdict = {"passed": True, "issues": []}
    (run / "trace.jsonl").write_text(json.dumps({"action": "review_finish", "status": "ok", "round": 1, "args": verdict}))
    audit = tmp_path / "audit.json"
    audit.write_text(json.dumps([{"instance": "owner__repo-1", "batch": str(tmp_path / "batch")}]))
    replay = tmp_path / "rounds.json"
    replay.write_text(json.dumps([{"instance": "owner__repo-1", "rounds": [{
        "round": 1, **event, "reviewer_verdict": verdict, "independent": {"resolved": False}
    }]}]))
    monkeypatch.setattr(reviewer_candidate_pairs, "committed_diff", lambda *args: patch)

    result = reviewer_candidate_pairs.build(audit, replay)
    assert result["verdict_vs_independent"] == {"True/False": 1}
    assert result["pairs"][0]["public_report_bytes"] == "hash_matched"
    assert result["pairs"][0]["reviewer_input_capture"] == "unverified"

    (run / "test_report").write_bytes(b"different round")
    assert reviewer_candidate_pairs.build(audit, replay)["pairs"][0]["public_report_bytes"] == "current_file_hash_differs"
    monkeypatch.setattr(reviewer_candidate_pairs, "committed_diff", lambda *args: "changed patch")
    with pytest.raises(ValueError, match="Candidate hash mismatch"):
        reviewer_candidate_pairs.build(audit, replay)
