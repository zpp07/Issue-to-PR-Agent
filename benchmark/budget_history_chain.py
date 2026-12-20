"""Trace historical budget predecessor hashes without inferring missing usage."""
import argparse
import json
from pathlib import Path
import sqlite3

from benchmark.protocol import file_sha256


def trace(start, candidates):
    index = {}
    for path in candidates:
        index.setdefault(file_sha256(path), []).append(path)
    records = []
    seen = set()
    path = start
    while path is not None:
        digest = file_sha256(path)
        if digest in seen:
            raise ValueError("Cycle in historical ledger references")
        seen.add(digest)
        with sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True) as db:
            prior = db.execute("SELECT ledger_sha256, tokens, reserved_tokens FROM prior_budget").fetchone()
            calls, tokens, missing = db.execute(
                "SELECT count(*), coalesce(sum(tokens), 0), sum(tokens IS NULL) FROM calls"
            ).fetchone()
        record = {"path": str(path), "sha256": digest, "calls": calls, "known_tokens": tokens,
                  "missing_usage_calls": missing or 0, "prior": None}
        records.append(record)
        if not prior:
            break
        prior_hash, prior_tokens, reserved = prior
        matches = index.get(prior_hash, [])
        record["prior"] = {"ledger_sha256": prior_hash, "tokens": prior_tokens,
                           "reserved_tokens": reserved, "matching_paths": [str(p) for p in matches]}
        path = matches[0] if matches else None
    for current, predecessor in zip(records, records[1:]):
        parent_prior = predecessor["prior"]
        expected = predecessor["known_tokens"] + (parent_prior["tokens"] if parent_prior else 0)
        if current["prior"]["tokens"] != expected:
            raise ValueError(f"Historical token chain mismatch: {current['path']}")
    return {"records": records, "complete_to_origin": bool(records and not records[-1]["prior"]),
            "note": "Unknown usage remains reserved; matching hashes do not determine actual charges."}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("start", type=Path)
    parser.add_argument("candidate_root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    patterns = ("*/runs/*.sqlite3", "*/batch-01/runs/*.sqlite3", "formal50-rolling/wave-*/batch-01/runs/*.sqlite3")
    candidates = sorted({path for pattern in patterns for path in args.candidate_root.glob(pattern)})
    args.output.write_text(json.dumps(trace(args.start, candidates), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
