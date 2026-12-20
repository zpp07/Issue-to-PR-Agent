"""Durable provider metering for the P0 batch. No SDK retries behind the ledger."""
from __future__ import annotations

from contextlib import closing
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
from time import monotonic
from types import SimpleNamespace

from coder_reviewer import CODER_PROMPT, REVIEWER_PROMPT
from issue_to_pr import PLANNER_PROMPT

GLOBAL_LIMIT = 150_000_000
RUN_LIMIT = 1_200_000
MAX_RUNS = 10
PRICES = {
    "source": "https://api-docs.deepseek.com/quick_start/pricing/",
    "snapshot_date": "2026-11-16",
    "model_version": "DeepSeek-V4.1-Flash-1017",
    "currency": "USD",
    "per_million": {"off_peak": [0.003, 0.15, 0.60], "peak": [0.006, 0.30, 1.20]},
}


class BatchStopped(RuntimeError):
    pass


def usage_fields(response):
    usage = getattr(response, "usage", None)
    values = {}
    for field in ("prompt_tokens", "completion_tokens", "prompt_cache_hit_tokens",
                  "prompt_cache_miss_tokens", "total_tokens"):
        value = getattr(usage, field, None)
        values[field] = value if type(value) is int and value >= 0 else None
    prompt = values["prompt_tokens"]
    completion = values["completion_tokens"]
    total = values["total_tokens"]
    if prompt is None or completion is None or (total is not None and total != prompt + completion):
        return values, None
    return values, prompt + completion


def summarize_calls(rows, *, pricing=PRICES):
    rows = list(rows)
    complete = all(row["tokens"] is not None for row in rows)
    usage = [json.loads(row["usage"]) for row in rows if row["usage"] is not None]
    result = {"calls": len(rows), "usage_complete": complete,
              "known_tokens": sum(row["tokens"] or 0 for row in rows),
              "llm_seconds": sum(row["seconds"] or 0 for row in rows)}
    for key in ("prompt_tokens", "completion_tokens", "prompt_cache_hit_tokens", "prompt_cache_miss_tokens"):
        result[key] = (sum(item[key] for item in usage)
                       if complete and all(item[key] is not None for item in usage) else None)
    cost_known = (
        complete and all(item["prompt_cache_hit_tokens"] is not None
                         and item["prompt_cache_miss_tokens"] is not None
                         and item["prompt_cache_hit_tokens"] + item["prompt_cache_miss_tokens"]
                         == item["prompt_tokens"] for item in usage)
    )
    result["estimated_usd"] = {
        name: sum(result[key] * rate for key, rate in zip(
            ("prompt_cache_hit_tokens", "prompt_cache_miss_tokens", "completion_tokens"),
            rates, strict=True)) / 1_000_000 if cost_known else None
        for name, rates in pricing["per_million"].items()
    } if pricing is not None else None
    return result


class Ledger:
    def __init__(self, path: Path):
        self.path = path
        with closing(self.connect()) as connection, connection:
            connection.executescript("""
                CREATE TABLE IF NOT EXISTS runs (
                    id TEXT PRIMARY KEY, protocol TEXT NOT NULL, result TEXT
                );
                CREATE TABLE IF NOT EXISTS calls (
                    id INTEGER PRIMARY KEY, run_id TEXT NOT NULL, stage TEXT NOT NULL,
                    started_at TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
                    tokens INTEGER, usage TEXT, seconds REAL, request_id TEXT, detail TEXT, model TEXT
                );
                CREATE TABLE IF NOT EXISTS prior_budget (
                    singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
                    ledger_sha256 TEXT NOT NULL, tokens INTEGER NOT NULL,
                    reserved_tokens INTEGER NOT NULL DEFAULT 0
                );
            """)
            connection.execute("BEGIN IMMEDIATE")
            if not any(row["name"] == "reserved_tokens" for row in connection.execute("PRAGMA table_info(prior_budget)")):
                connection.execute("ALTER TABLE prior_budget ADD COLUMN reserved_tokens INTEGER NOT NULL DEFAULT 0")

    def reserve_prior_usage(self, sha256, tokens, reserved_tokens=0):
        with closing(self.connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            current = connection.execute("SELECT ledger_sha256, tokens, reserved_tokens FROM prior_budget").fetchone()
            if current is None:
                if connection.execute("SELECT 1 FROM runs LIMIT 1").fetchone():
                    raise BatchStopped("Prior budget must be frozen before starting this batch")
                connection.execute("INSERT INTO prior_budget VALUES (1, ?, ?, ?)", (sha256, tokens, reserved_tokens))
            elif tuple(current) != (sha256, tokens, reserved_tokens):
                raise BatchStopped("Prior usage ledger changed")

    def connect(self):
        connection = sqlite3.connect(self.path, timeout=15, isolation_level="IMMEDIATE")
        connection.row_factory = sqlite3.Row
        return connection

    def claim(self, run_id, protocol):
        with closing(self.connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute("SELECT protocol, result FROM runs WHERE id=?", (run_id,)).fetchone()
            if row:
                if row["protocol"] != protocol or row["result"] is None:
                    raise BatchStopped("Frozen protocol changed or previous run is unfinished")
                return json.loads(row["result"])
            if connection.execute("SELECT 1 FROM runs WHERE protocol<>?", (protocol,)).fetchone():
                raise BatchStopped("Use the frozen protocol for this batch")
            if connection.execute("SELECT 1 FROM runs WHERE result IS NULL").fetchone():
                raise BatchStopped("Unfinished run requires reconciliation before proceeding")
            if connection.execute("SELECT count(*) FROM runs").fetchone()[0] >= MAX_RUNS:
                raise BatchStopped(f"Batch is limited to {MAX_RUNS} runs")
            self._check_batch(connection)
            connection.execute("INSERT INTO runs (id, protocol) VALUES (?, ?)", (run_id, protocol))
        return None

    def finish(self, run_id, result):
        with closing(self.connect()) as connection, connection:
            connection.execute("UPDATE runs SET result=? WHERE id=? AND result IS NULL",
                               (json.dumps(result, ensure_ascii=False), run_id))

    def _check_batch(self, connection):
        if connection.execute("SELECT 1 FROM calls WHERE tokens IS NULL").fetchone():
            raise BatchStopped("Provider usage is unresolved. Reconcile before spending more.")
        if connection.execute(
            "SELECT 1 FROM runs WHERE json_extract(result, '$.outcome') = 'integrity_failed'"
        ).fetchone():
            raise BatchStopped("Candidate integrity violation. Investigate before proceeding.")
        current = connection.execute("SELECT coalesce(sum(tokens), 0) FROM calls").fetchone()[0]
        previous = connection.execute("SELECT coalesce(sum(tokens + reserved_tokens), 0) FROM prior_budget").fetchone()[0]
        if current + previous >= GLOBAL_LIMIT:
            raise BatchStopped("Global token budget reached")

    def begin_call(self, run_id, stage):
        # The durable pending row is a global reservation for one in-flight call.
        # A crash or unknown provider usage therefore fails closed across processes.
        with closing(self.connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            self._check_batch(connection)
            run = connection.execute("SELECT result FROM runs WHERE id=?", (run_id,)).fetchone()
            if run is None or run["result"] is not None:
                raise BatchStopped("Model calls require an active run")
            total = connection.execute(
                "SELECT coalesce(sum(tokens), 0) FROM calls WHERE run_id=?", (run_id,)
            ).fetchone()[0]
            if total >= RUN_LIMIT:
                raise BatchStopped("Run token budget reached")
            return connection.execute(
                "INSERT INTO calls (run_id, stage, started_at) VALUES (?, ?, ?)",
                (run_id, stage, datetime.now(timezone.utc).isoformat()),
            ).lastrowid

    def end_call(self, call_id, *, status, seconds, tokens=None, usage=None,
                 request_id=None, detail=None, model=None):
        with closing(self.connect()) as connection, connection:
            connection.execute(
                "UPDATE calls SET status=?, seconds=?, tokens=?, usage=?, request_id=?, detail=?, model=? WHERE id=?",
                (status, seconds, tokens, json.dumps(usage) if usage is not None else None,
                 request_id, detail, model, call_id),
            )

    def calls(self, run_id=None):
        with closing(self.connect()) as connection:
            if run_id is None:
                return [dict(row) for row in connection.execute("SELECT * FROM calls ORDER BY id")]
            return [dict(row) for row in connection.execute(
                "SELECT * FROM calls WHERE run_id=? ORDER BY id", (run_id,))]


class MeteredClient:
    def __init__(self, client, ledger, run_id):
        self.client = client
        self.ledger = ledger
        self.run_id = run_id
        self.failure = None
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    def create(self, **kwargs):
        phase = {PLANNER_PROMPT: "planner", CODER_PROMPT: "coder", REVIEWER_PROMPT: "reviewer"}
        stage = phase[kwargs["messages"][0]["content"]]
        try:
            call = self.ledger.begin_call(self.run_id, stage)
        except BatchStopped:
            self.failure = self.failure or "budget_or_batch_stopped"
            raise
        start = monotonic()
        try:
            response = self.client.chat.completions.create(**kwargs)
        except Exception as exc:
            self.failure = "provider_failed"
            self.ledger.end_call(call, status="provider_failed", seconds=monotonic()-start,
                                 detail=f"{type(exc).__name__}: {getattr(exc, 'status_code', None)}",
                                 request_id=getattr(exc, "request_id", None))
            raise
        fields, tokens = usage_fields(response)
        self.ledger.end_call(call, status="ok" if tokens is not None else "usage_missing",
                             seconds=monotonic()-start, tokens=tokens, usage=fields,
                             request_id=getattr(response, "_request_id", None), model=getattr(response, "model", None))
        if tokens is None:
            self.failure = "usage_missing"
            raise BatchStopped("Provider returned missing or inconsistent token usage")
        return response
