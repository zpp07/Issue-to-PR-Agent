import json

import pytest

from benchmark.protocol import canonical_hash
from benchmark.reviewer_fixed_evaluator import compare


def test_fixed_evaluator_enforces_provenance_and_excludes_blocked(tmp_path):
    item = {"candidate_id": "owner/repo/round-1", "candidate_sha256": "hash"}
    label = {"instance": "owner/repo", "round": 1, "candidate_sha256": "hash",
             "reviewer_verdict": {"passed": True}, "independent_resolved": False,
             "independent_outcome": "candidate_touches_test_harness"}
    result = {"strategy": "baseline", "candidate_id": item["candidate_id"], "candidate_sha256": "hash",
              "public_input_sha256": canonical_hash(item), "exit_reason": "finish",
              "verdict": {"passed": True, "issues": []}, "known_tokens": 12, "usage_complete": True}
    public, labels, output = (tmp_path / name for name in ("public.json", "labels.json", "results.json"))
    public.write_text(json.dumps({"inputs": [item]}), encoding="utf-8")
    labels.write_text(json.dumps({"pairs": [label]}), encoding="utf-8")
    output.write_text(json.dumps({"results": [result]}), encoding="utf-8")
    summary = compare(public, labels, output)["summary"]["baseline"]
    assert summary["matrix"] == {}
    assert summary["unscored_outcomes"] == 1
    label["independent_outcome"] = "tests_failed"
    labels.write_text(json.dumps({"pairs": [label]}), encoding="utf-8")
    assert compare(public, labels, output)["summary"]["baseline"]["matrix"] == {"True/False": 1}
    result["public_input_sha256"] = "changed"
    output.write_text(json.dumps({"results": [result]}), encoding="utf-8")
    with pytest.raises(ValueError, match="provenance mismatch"):
        compare(public, labels, output)
