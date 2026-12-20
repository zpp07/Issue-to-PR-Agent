import sqlite3

import pytest

from benchmark.budget_history_chain import trace
from benchmark.protocol import file_sha256


def ledger(path, prior, tokens):
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE prior_budget (ledger_sha256 TEXT, tokens INTEGER, reserved_tokens INTEGER)")
        db.execute("CREATE TABLE calls (tokens INTEGER)")
        if prior is not None:
            db.execute("INSERT INTO prior_budget VALUES (?, ?, ?)", prior)
        db.execute("INSERT INTO calls VALUES (?)", (tokens,))


def test_historical_chain_verifies_totals_and_preserves_unknown_origin(tmp_path):
    first = tmp_path / "first.sqlite3"
    second = tmp_path / "second.sqlite3"
    ledger(first, ("unknown", 100, 20), 12)
    ledger(second, (file_sha256(first), 112, 20), 7)
    result = trace(second, [first, second])
    assert len(result["records"]) == 2
    assert result["complete_to_origin"] is False
    with sqlite3.connect(second) as db:
        db.execute("UPDATE prior_budget SET tokens=113")
    with pytest.raises(ValueError, match="token chain mismatch"):
        trace(second, [first, second])
