"""Durable shared usage gate for the new evaluation stage."""
from contextlib import closing, contextmanager
import sqlite3
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from benchmark.p0_meter import BatchStopped, usage_fields

STAGE_LIMIT = 60_000_000
# The existing benchmark reserves this bound for an unsettled Flash request.
REQUEST_RESERVE = 2_000_000


class StageBudget:
    def __init__(self, path):
        self.path = path
        with closing(self.connect()) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS reservations (
                key TEXT PRIMARY KEY, tokens INTEGER NOT NULL, state TEXT NOT NULL
            )""")

    def connect(self):
        return sqlite3.connect(self.path, timeout=15)

    def reserve(self, key, tokens=REQUEST_RESERVE):
        if type(tokens) is not int or tokens <= 0:
            raise ValueError("Reservation must be a positive integer")
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            total, pending = db.execute(
                "SELECT coalesce(sum(tokens), 0), count(*) FILTER (WHERE state IN ('pending', 'overrun')) "
                "FROM reservations"
            ).fetchone()
            if pending or total + tokens > STAGE_LIMIT:
                raise BatchStopped("Stage budget exhausted or unresolved")
            db.execute("INSERT INTO reservations VALUES (?, ?, 'pending')", (key, tokens))

    def retain_terminal_timeout(self, key, evidence_sha256):
        """Charge the full reservation for a verified terminal request."""
        if len(evidence_sha256) != 64 or any(c not in "0123456789abcdef" for c in evidence_sha256):
            raise ValueError("A SHA-256 of the terminal timeout evidence is required")
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT tokens, state FROM reservations WHERE key=?", (key,)).fetchone()
            if row != (REQUEST_RESERVE, "pending"):
                raise BatchStopped("Expected a pending full-bound reservation")
            db.execute("CREATE TABLE IF NOT EXISTS terminal_timeouts (key TEXT PRIMARY KEY, evidence_sha256 TEXT)")
            db.execute("INSERT INTO terminal_timeouts VALUES (?, ?)", (key, evidence_sha256))
            db.execute("UPDATE reservations SET state='reserved_timeout' WHERE key=?", (key,))

    def retain_failed_attempt(self, key, *, group_id, attempt, error_type, status_code):
        """Keep a full reservation for a finished failed request before retrying."""
        if (not group_id or type(attempt) is not int or attempt < 1 or not error_type
                or status_code is not None and type(status_code) is not int):
            raise ValueError("Invalid failed-attempt evidence")
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT tokens, state FROM reservations WHERE key=?", (key,)).fetchone()
            if row != (REQUEST_RESERVE, "pending"):
                raise BatchStopped("Expected a pending full-bound reservation")
            db.execute("""CREATE TABLE IF NOT EXISTS failed_attempts (
                key TEXT PRIMARY KEY, group_id TEXT NOT NULL, attempt INTEGER NOT NULL,
                error_type TEXT NOT NULL, status_code INTEGER
            )""")
            db.execute("INSERT INTO failed_attempts VALUES (?, ?, ?, ?, ?)",
                       (key, group_id, attempt, error_type, status_code))
            db.execute("UPDATE reservations SET state='reserved_failure' WHERE key=?", (key,))

    def settle(self, key, actual):
        if type(actual) is not int or actual < 0:
            raise ValueError("Actual usage must be a nonnegative integer")
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT tokens, state FROM reservations WHERE key=?", (key,)
            ).fetchone()
            if row is None or row[1] != "pending":
                raise BatchStopped("No pending stage reservation")
            reserved = row[0]
            state = "settled" if actual <= reserved else "overrun"
            db.execute("UPDATE reservations SET tokens=?, state=? WHERE key=?", (actual, state, key))
        if state == "overrun":
            raise BatchStopped("Provider reported usage above the reserved request bound")



class StageMeteredProvider:
    """Reserve before the outbound call and leave unknown usage unresolved."""

    def __init__(self, client, budget):
        self.client = client
        self.budget = budget
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    def create(self, **kwargs):
        key = uuid4().hex
        self.budget.reserve(key)
        response = self.client.chat.completions.create(**kwargs)
        _, tokens = usage_fields(response)
        if tokens is not None:
            self.budget.settle(key, tokens)
        return response



@contextmanager
def metered_product_runtime(runner, budget):
    """Apply stage accounting at provider construction without changing protocol hashes."""
    make_client = runner.make_client

    def create(*args, **kwargs):
        if budget is None:
            raise RuntimeError("A shared stage ledger is required before creating a provider")
        return StageMeteredProvider(make_client(*args, **kwargs), budget)

    with patch.object(runner, "make_client", create):
        yield
