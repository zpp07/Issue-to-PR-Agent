import json

import pytest

from benchmark import validation_conflict_audit
from benchmark.protocol import file_sha256, sha256_bytes


def test_validation_audit_separates_replay_and_detects_wrong_candidate(tmp_path, monkeypatch):
    instance = "owner__repo-1"
    run = tmp_path / "batch" / "runs" / instance
    run.mkdir(parents=True)
    (run / "result.json").write_text(json.dumps({"workflow_base_commit": "base"}), encoding="utf-8")
    patch = "+def test_probe():\n+    assert False\n"
    diff_hash = sha256_bytes(patch.encode())
    replay = tmp_path / "replay"
    replay.mkdir()
    report = replay / "report.txt"
    report.write_text("FAILED tests/test_probe.py::test_probe\n", encoding="utf-8")
    record = {"candidate_id": f"{instance}/round-1", "candidate_sha256": diff_hash,
              "historical_report_sha256": "history", "historical_exit_code": 1,
              "snapshot_unchanged": True, "report_file": report.name,
              "replay_report_sha256": file_sha256(report), "replay_exit_code": 1}
    (replay / "manifest.json").write_text(json.dumps({"records": [record]}), encoding="utf-8")
    audit = tmp_path / "audit.json"
    audit.write_text(json.dumps([{"instance": instance, "batch": str(tmp_path / "batch")}]), encoding="utf-8")
    rounds = tmp_path / "rounds.json"
    rounds.write_text(json.dumps([{"instance": instance, "rounds": [{
        "round": 1, "tree": "tree", "diff_sha256": diff_hash, "exit_code": 1,
        "test_report_sha256": "history", "independent": {"resolved": True, "outcome": "resolved"}
    }]}]), encoding="utf-8")
    monkeypatch.setattr(validation_conflict_audit, "committed_diff", lambda *args: patch)
    row = validation_conflict_audit.audit(audit, rounds, replay, instance)["rounds"][0]
    assert row["added_assert_false_count"] == 1
    assert row["public_report_kind"] == "replayed"
    assert row["independent_resolved"] is True
    record["candidate_sha256"] = "wrong"
    (replay / "manifest.json").write_text(json.dumps({"records": [record]}), encoding="utf-8")
    with pytest.raises(ValueError, match="provenance mismatch"):
        validation_conflict_audit.audit(audit, rounds, replay, instance)
