import json

import pytest

from benchmark import reviewer_public_inputs
from benchmark.protocol import file_sha256, sha256_bytes


def test_public_inputs_verify_evidence_and_exclude_labels(tmp_path, monkeypatch):
    batch = tmp_path / "batch"
    snapshot = batch / "public" / "snapshots" / "owner__repo-1"
    snapshot.mkdir(parents=True)
    run = batch / "runs" / "owner__repo-1"
    run.mkdir(parents=True)
    report = run / "test_report"
    report.write_text("public test passed", encoding="utf-8")
    patch = "diff --git a/a b/a\n"
    task = {"instance_id": "owner__repo-1", "issue": "fix it", "base_commit": "base",
            "snapshot_sha256": "snapshot", "public_test_paths": ["test_a.py"], "image_id": "image"}
    (batch / "public" / "tasks.json").write_text(json.dumps({"tasks": [task]}), encoding="utf-8")
    audit = tmp_path / "audit.json"
    audit.write_text(json.dumps([{"instance": "owner__repo-1", "batch": str(batch)}]), encoding="utf-8")
    pairs = tmp_path / "pairs.json"
    pairs.write_text(json.dumps({"pairs": [{
        "instance": "owner__repo-1", "round": 1, "reviewer_verdict": {"passed": True},
        "public_report_bytes": "hash_matched", "base_commit": "base", "tree": "tree",
        "candidate_sha256": sha256_bytes(patch.encode()), "public_exit_code": 0,
        "public_report_sha256_recorded": file_sha256(report),
        "independent_resolved": True, "independent_outcome": "resolved",
    }]}), encoding="utf-8")
    monkeypatch.setattr(reviewer_public_inputs, "snapshot_digest", lambda path: "snapshot")
    monkeypatch.setattr(reviewer_public_inputs, "committed_diff", lambda *args: patch)
    result = reviewer_public_inputs.build(audit, pairs)
    assert len(result["inputs"]) == 1
    assert not {"reviewer_verdict", "independent_resolved", "independent_outcome"} & result["inputs"][0].keys()
    report.write_text("different", encoding="utf-8")
    with pytest.raises(ValueError, match="Public report hash mismatch"):
        reviewer_public_inputs.build(audit, pairs)

    saved = json.loads(pairs.read_text(encoding="utf-8"))
    item = saved["pairs"][0]
    item["public_report_bytes"] = "current_file_hash_differs"
    pairs.write_text(json.dumps(saved), encoding="utf-8")
    replay = tmp_path / "replay"
    replay.mkdir()
    new_report = replay / "report.txt"
    new_report.write_text("fresh public output", encoding="utf-8")
    record = {"candidate_id": "owner__repo-1/round-1", "candidate_sha256": item["candidate_sha256"],
              "historical_report_sha256": item["public_report_sha256_recorded"],
              "snapshot_unchanged": True, "report_file": "report.txt", "runner_image_id": "image",
              "replay_report_sha256": file_sha256(new_report), "replay_exit_code": 0,
              "selected_paths": ["test_a.py"]}
    (replay / "manifest.json").write_text(json.dumps({"records": [record]}), encoding="utf-8")
    result = reviewer_public_inputs.build(audit, pairs, replay)
    assert result["inputs"][0]["public_report_kind"] == "replayed"
    record["snapshot_unchanged"] = False
    (replay / "manifest.json").write_text(json.dumps({"records": [record]}), encoding="utf-8")
    with pytest.raises(ValueError, match="Public replay provenance mismatch"):
        reviewer_public_inputs.build(audit, pairs, replay)
