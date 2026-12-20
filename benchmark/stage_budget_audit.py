"""Compare settled stage reservations with historical per-run ledgers."""
import argparse
from collections import Counter
import json
from pathlib import Path
import sqlite3

from benchmark.protocol import canonical_hash, file_sha256
from benchmark.product_runner import historical_usage


def audit(stage_path, ledgers, timeout_evidence, fixed_batches=()):
    observed = []
    missing = []
    sources = []
    for path in ledgers:
        with sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True) as db:
            calls = db.execute("SELECT run_id, stage, status, tokens FROM calls").fetchall()
        sources.append({"path": str(path), "sha256": file_sha256(path), "calls": len(calls)})
        for run, phase, status, tokens in calls:
            if tokens is None:
                missing.append({"ledger": str(path), "run": run, "stage": phase, "status": status})
            else:
                observed.append(tokens)
    for batch in fixed_batches:
        protocol = json.loads((batch / "protocol.json").read_text(encoding="utf-8"))
        results = json.loads((batch / "results.json").read_text(encoding="utf-8"))["results"]
        expected = {(candidate, strategy) for candidate in protocol["candidates"]
                    for strategy in protocol["strategies"]}
        actual = {(row["candidate_id"], row["strategy"]) for row in results}
        if expected != actual or len(results) != len(expected):
            raise ValueError(f"Incomplete fixed-review batch: {batch}")
        inputs = dict(zip(protocol["candidates"], protocol["public_inputs"]))
        for result in results:
            identity = {"candidate": result["candidate_id"], "strategy": result["strategy"]}
            attempt = canonical_hash(identity)
            saved = json.loads((batch / f"{attempt}.result.json").read_text(encoding="utf-8"))
            started = json.loads((batch / f"{attempt}.started.json").read_text(encoding="utf-8"))
            if (saved != result or result["protocol_sha256"] != canonical_hash(protocol)
                    or result["public_input_sha256"] != inputs[result["candidate_id"]]
                    or started != {"candidate_id": result["candidate_id"], "strategy": result["strategy"],
                                   "public_input_sha256": result["public_input_sha256"]}):
                raise ValueError(f"Fixed-review evidence mismatch: {batch}")
            for call in result["calls"]:
                if call["tokens"] is None:
                    missing.append({"ledger": str(batch), "run": result["candidate_id"],
                                    "stage": "reviewer", "status": call["status"]})
                else:
                    observed.append(call["tokens"])
        sources.append({"path": str(batch / "results.json"), "sha256": file_sha256(batch / "results.json"),
                        "calls": sum(len(row["calls"]) for row in results)})
    with sqlite3.connect(stage_path.resolve().as_uri() + "?mode=ro", uri=True) as db:
        rows = db.execute("SELECT tokens, state FROM reservations").fetchall()
        timeouts = db.execute("SELECT evidence_sha256 FROM terminal_timeouts").fetchall()
    settled = [tokens for tokens, state in rows if state == "settled"]
    evidence = [file_sha256(path) for path in timeout_evidence]
    return {
        "stage_ledger_sha256": file_sha256(stage_path), "source_ledgers": sources,
        "source_calls_with_usage": len(observed), "source_confirmed_tokens": sum(observed),
        "stage_settled_calls": len(settled), "stage_settled_tokens": sum(settled),
        "settled_amount_multisets_match": Counter(observed) == Counter(settled),
        "state_counts": dict(Counter(state for _, state in rows)),
        "reserved_timeout_tokens": sum(tokens for tokens, state in rows if state == "reserved_timeout"),
        "reserved_failure_tokens": sum(tokens for tokens, state in rows if state == "reserved_failure"),
        "other_unsettled_tokens": sum(tokens for tokens, state in rows if state in {"pending", "overrun"}),
        "timeout_evidence_hashes_match": Counter(evidence) == Counter(row[0] for row in timeouts),
        "source_calls_without_usage": missing,
        "limitation": "Equal token multisets do not establish individual reservation-to-call identity.",
    }


def audit_formal_chain(destinations):
    previous = None
    rows = []
    for destination in destinations:
        manifest = json.loads((destination / "formal50.lock.json").read_text(encoding="utf-8"))
        prior_path = Path(manifest["prior_ledger"])
        prior = historical_usage(prior_path, reserve_timeout=True)
        if prior != manifest["prior"]:
            raise ValueError(f"Frozen prior usage mismatch: {destination}")
        if previous is not None and prior_path.resolve() != previous.resolve():
            raise ValueError(f"Unexpected prior ledger chain: {destination}")
        ledger = destination / "batch-01" / "runs" / "batch.sqlite3"
        complete = json.loads((ledger.parent.parent / "complete.json").read_text(encoding="utf-8"))
        if file_sha256(ledger) != complete["ledger"]:
            raise ValueError(f"Completed ledger changed: {destination}")
        next_path = ledger
        if destination.name == "wave-09":
            evidence = json.loads((ledger.parent / "connection-reserve.json").read_text(encoding="utf-8"))
            next_path = ledger.parent / "connection-reserve.sqlite3"
            expected = {key: evidence[key] for key in ("ledger_sha256", "tokens", "reserved_tokens")}
            if file_sha256(ledger) != evidence["source_sha256"] or historical_usage(next_path) != expected:
                raise ValueError("Connection reserve bridge does not match its evidence")
        previous = next_path
        rows.append({"destination": str(destination), "prior": prior,
                     "completed_ledger_sha256": complete["ledger"], "carry_ledger": str(next_path)})
    if not rows:
        raise ValueError("No formal campaign destinations")
    return {"rows": rows, "final_usage": historical_usage(previous, reserve_timeout=True)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("ledgers", type=Path, nargs="+")
    parser.add_argument("--timeout-evidence", type=Path, action="append", default=[])
    parser.add_argument("--formal-destination", type=Path, action="append", default=[])
    parser.add_argument("--fixed-batch", type=Path, action="append", default=[])
    args = parser.parse_args()
    result = audit(args.stage, args.ledgers, args.timeout_evidence, args.fixed_batch)
    if args.formal_destination:
        result["formal_campaign"] = audit_formal_chain(args.formal_destination)
    args.output.write_text(json.dumps(result,
                                      ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
