from pathlib import Path

import pytest

from benchmark import formal_reviewer_compare as compare
from benchmark.protocol import canonical_hash


def test_comparison_counts_only_valid_scored_pairs(monkeypatch):
    task = {"instance_id": "one", "issue": "example"}
    product = {"instance_id": "one", "usage": {"known_tokens": 20, "usage_complete": True, "calls": 1},
               "wall_seconds": 1.0, "workflow_status": "validation_failed"}
    baseline_score = {"resolved": False, "outcome": "tests_failed"}
    control_score = {"resolved": True, "outcome": "resolved"}
    protocol = {"arm": "reviewer_off", "model": "deepseek-flash"}
    product["protocol"] = canonical_hash(protocol)
    control_score["protocol"] = product["protocol"]
    baseline = (product, baseline_score, {"model": "deepseek-flash"}, task)
    monkeypatch.setattr(compare, "load_baseline", lambda _: {"one": baseline, "two": baseline})
    monkeypatch.setattr(compare, "read_json",
                        lambda path: {"tasks": [task]} if path.name == "tasks.json" else protocol)
    monkeypatch.setattr(compare, "load_public", lambda _: [task])
    calls = [("coder", "ok", 0.1, 20)]
    monkeypatch.setattr(compare, "collect",
                        lambda _: [("deepseek", "deepseek-flash", product, control_score, {}, calls, 0)])
    summary = compare.report([], [Path("experiment")])
    assert summary["transitions"] == {"0->1": 1}
    assert summary["missing"] == ["two"]
    with pytest.raises(ValueError, match="duplicate"):
        compare.report([], [Path("experiment"), Path("experiment")])
    before = product["protocol"]
    protocol["run_token_limit"] = 123
    product["protocol"] = canonical_hash(protocol)
    with pytest.raises(ValueError, match="inputs differ"):
        compare.report([], [Path("experiment")])
    del protocol["run_token_limit"]
    product["protocol"] = before
    control_score["private_attestation_sha256"] = "mismatch"
    with pytest.raises(ValueError, match="score provenance mismatch"):
        compare.report([], [Path("experiment")])
    del control_score["private_attestation_sha256"]
    calls[0] = ("coder", "ok", 0.1, 21)
    with pytest.raises(ValueError, match="ledger mismatch"):
        compare.report([], [Path("experiment")])
    calls.append(("reviewer", "ok", 0.1, 1))
    with pytest.raises(ValueError, match="Unexpected review"):
        compare.report([], [Path("experiment")])
