import json
import sqlite3

import pytest

from benchmark.failure_attribution_27 import build
from benchmark.protocol import file_sha256


def test_historical_attribution_requires_unchanged_ledger(tmp_path):
    batch = tmp_path / "batch"
    runs = batch / "runs"
    runs.mkdir(parents=True)
    ledger = runs / "batch.sqlite3"
    with sqlite3.connect(ledger) as db:
        db.execute("CREATE TABLE calls (run_id TEXT, stage TEXT, status TEXT, seconds REAL, detail TEXT)")
        db.execute("INSERT INTO calls VALUES ('case-0', 'planner', 'provider_failed', 60, 'APITimeoutError')")
    row = {
        "instance": "case-0", "batch": str(batch), "ledger_sha256": file_sha256(ledger),
        "outcome": "candidate_touches_test_harness", "resolved": False, "tests": {},
        "workflow_status": "awaiting_diff_approval", "product_outcome": "awaiting_diff_approval",
        "call_status": {"provider_failed": 1}, "missing_call_tokens": 1,
        "command_blocks": 0, "tool_rejections": 0, "candidate_sha256": "candidate",
        "score_sha256": "score", "trace_sha256_observed": "trace", "protocol_sha256": "protocol",
    }
    audit = tmp_path / "audit.json"
    audit.write_text(json.dumps([dict(row, instance=f"case-{n}") for n in range(27)]))
    summary = build(audit)
    assert summary["rows"][0]["independent_test_execution"] == "blocked_not_executed"
    assert summary["rows"][0]["failed_call_evidence"][0]["detail"] == "APITimeoutError"
    with sqlite3.connect(ledger) as db:
        db.execute("INSERT INTO calls VALUES ('other', 'coder', 'provider_failed', 1, 'error')")
    with pytest.raises(ValueError, match="Ledger hash mismatch"):
        build(audit)
