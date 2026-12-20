import sqlite3
import json

import pytest

from benchmark.protocol import canonical_hash, file_sha256
from benchmark import stage_budget_audit
from benchmark.stage_budget_audit import audit


def test_stage_audit_detects_amount_and_timeout_evidence_drift(tmp_path):
    stage = tmp_path / "stage.sqlite3"
    ledger = tmp_path / "run.sqlite3"
    evidence = tmp_path / "calls.json"
    evidence.write_text("timeout evidence")
    with sqlite3.connect(stage) as db:
        db.execute("CREATE TABLE reservations (key TEXT, tokens INTEGER, state TEXT)")
        db.execute("CREATE TABLE terminal_timeouts (key TEXT, evidence_sha256 TEXT)")
        db.executemany("INSERT INTO reservations VALUES (?, ?, ?)", [
            ("one", 17, "settled"), ("two", 200, "reserved_timeout"),
        ])
        db.execute("INSERT INTO terminal_timeouts VALUES (?, ?)", ("two", file_sha256(evidence)))
    with sqlite3.connect(ledger) as db:
        db.execute("CREATE TABLE calls (run_id TEXT, stage TEXT, status TEXT, tokens INTEGER)")
        db.executemany("INSERT INTO calls VALUES (?, ?, ?, ?)", [
            ("case", "planner", "ok", 17), ("case", "planner", "provider_failed", None),
        ])
    result = audit(stage, [ledger], [evidence])
    assert result["settled_amount_multisets_match"] is True
    assert result["timeout_evidence_hashes_match"] is True
    assert len(result["source_calls_without_usage"]) == 1
    evidence.write_text("different")
    with sqlite3.connect(ledger) as db:
        db.execute("UPDATE calls SET tokens=18 WHERE status='ok'")
    result = audit(stage, [ledger], [evidence])
    assert result["settled_amount_multisets_match"] is False
    assert result["timeout_evidence_hashes_match"] is False


def test_formal_chain_rejects_changed_prior_or_completed_ledger(tmp_path, monkeypatch):
    predecessor = tmp_path / "before.sqlite3"
    predecessor.write_bytes(b"prior")
    usage = {"ledger_sha256": file_sha256(predecessor), "tokens": 10, "reserved_tokens": 0}
    destination = tmp_path / "first"
    runs = destination / "batch-01" / "runs"
    runs.mkdir(parents=True)
    ledger = runs / "batch.sqlite3"
    ledger.write_bytes(b"completed")
    (destination / "formal50.lock.json").write_text(json.dumps({
        "prior_ledger": str(predecessor), "prior": usage,
    }))
    (runs.parent / "complete.json").write_text(json.dumps({"ledger": file_sha256(ledger)}))
    monkeypatch.setattr(stage_budget_audit, "historical_usage", lambda path, **kwargs: (
        usage if path == predecessor else {"ledger_sha256": file_sha256(path), "tokens": 20, "reserved_tokens": 0}
    ))
    assert stage_budget_audit.audit_formal_chain([destination])["final_usage"]["tokens"] == 20
    ledger.write_bytes(b"changed")
    with pytest.raises(ValueError, match="Completed ledger changed"):
        stage_budget_audit.audit_formal_chain([destination])


def test_fixed_batch_reconciliation_detects_changed_result(tmp_path):
    stage = tmp_path / "stage.sqlite3"
    with sqlite3.connect(stage) as db:
        db.execute("CREATE TABLE reservations (key TEXT, tokens INTEGER, state TEXT)")
        db.execute("CREATE TABLE terminal_timeouts (key TEXT, evidence_sha256 TEXT)")
        db.execute("INSERT INTO reservations VALUES ('key', 12, 'settled')")
    batch = tmp_path / "batch"
    batch.mkdir()
    protocol = {"candidates": ["case"], "public_inputs": ["input"], "strategies": {"baseline": "prompt"}}
    (batch / "protocol.json").write_text(json.dumps(protocol), encoding="utf-8")
    result = {"candidate_id": "case", "strategy": "baseline", "public_input_sha256": "input",
              "protocol_sha256": canonical_hash(protocol), "calls": [{"status": "ok", "tokens": 12}]}
    attempt = canonical_hash({"candidate": "case", "strategy": "baseline"})
    (batch / f"{attempt}.started.json").write_text(json.dumps({
        "candidate_id": "case", "strategy": "baseline", "public_input_sha256": "input"}), encoding="utf-8")
    (batch / f"{attempt}.result.json").write_text(json.dumps(result), encoding="utf-8")
    (batch / "results.json").write_text(json.dumps({"results": [result]}), encoding="utf-8")
    assert audit(stage, [], [], [batch])["settled_amount_multisets_match"] is True
    (batch / f"{attempt}.result.json").write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="evidence mismatch"):
        audit(stage, [], [], [batch])
