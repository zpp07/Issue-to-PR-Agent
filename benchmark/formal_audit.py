"""Read-only provenance and failure evidence for completed product benchmarks."""
import argparse
from collections import Counter
from pathlib import Path

from benchmark.formal50_campaign import FROZEN, attested_rows, batch_record
from benchmark.formal_metrics import collect, read_json
from benchmark.product_runner import write_json
from benchmark.protocol import canonical_hash, file_sha256


def audit(destinations):
    batches = [destination / "batch-01" for destination in destinations]
    attested = attested_rows(batches, require_full=False)
    if not attested:
        raise ValueError("No attested cases")
    rows = []
    for destination, batch in zip(destinations, batches):
        manifest = read_json(destination / FROZEN)
        frozen = manifest["batches"][0]
        current = batch_record(batch)
        complete = read_json(batch / "complete.json")
        ledger = batch / "runs/batch.sqlite3"
        if file_sha256(ledger) != complete["ledger"]:
            raise ValueError(f"Ledger hash mismatch: {batch}")
        for name, digest in complete["scores"].items():
            if file_sha256(batch / "private" / name) != digest:
                raise ValueError(f"Score hash mismatch: {name}")
        for gateway, model, result, score, review, calls, command_blocks in collect(batch):
            name = result["instance_id"]
            protocol_path = batch / "runs" / f"protocol-{result['protocol']}.json"
            protocol = read_json(protocol_path)
            expected = dict(frozen["protocol"], preflight_policy="strict", prior_usage=manifest["prior"])
            if protocol != expected or canonical_hash(protocol) != result["protocol"]:
                raise ValueError(f"Executed protocol mismatch: {name}")
            if (sum(tokens or 0 for _, _, _, tokens in calls) != result["usage"]["known_tokens"]
                    or len(calls) != result["usage"]["calls"]):
                raise ValueError(f"Usage mismatch: {name}")
            rows.append({
                "instance": name, "gateway": gateway, "model": model, "batch": str(batch),
                "protocol_sha256": result["protocol"], "current_inputs_match": current == frozen,
                "code_head": protocol["head"], "code_hashes": protocol["code"],
                "trace_sha256_observed": file_sha256(batch / "runs" / name / "trace.jsonl"),
                "current_protocol_matches": current["protocol"] == frozen["protocol"],
                "ledger_sha256": complete["ledger"], "score_sha256": complete["scores"][f"{name}.score.json"],
                "candidate_sha256": score["candidate_sha256"], "outcome": score["outcome"],
                "resolved": score["resolved"], "workflow_status": result.get("workflow_status"),
                "product_outcome": result["outcome"], "error": result.get("error"),
                "usage": result["usage"], "call_status": dict(Counter(call[1] for call in calls)),
                "missing_call_tokens": sum(call[3] is None for call in calls),
                "tool_rejections": result["trace_counts"]["rejected_tool_calls"],
                "command_blocks": command_blocks, "tests": score.get("tests", {}),
                "snapshot_unchanged": review.get("public_verification", {}).get("snapshot_unchanged"),
            })
    if len(rows) != len(attested):
        raise ValueError("Incomplete audit coverage")
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("destinations", type=Path, nargs="+")
    args = parser.parse_args()
    write_json(args.output, audit(args.destinations))


if __name__ == "__main__":
    main()
