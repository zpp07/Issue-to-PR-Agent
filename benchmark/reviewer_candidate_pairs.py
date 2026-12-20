"""Verify historical candidate-to-verdict links for independent analysis."""
import argparse
from collections import Counter
import json
from pathlib import Path

from benchmark.protocol import file_sha256, sha256_bytes
from core.candidate import committed_diff


def build(audit_path, rounds_path):
    audit = json.loads(audit_path.read_text(encoding="utf-8"))
    runs = {row["instance"]: Path(row["batch"]) / "runs" / row["instance"] for row in audit}
    source = json.loads(rounds_path.read_text(encoding="utf-8"))
    pairs = []
    for task in source:
        run = runs[task["instance"]]
        result = json.loads((run / "result.json").read_text(encoding="utf-8"))
        events = json.loads((run / "events.json").read_text(encoding="utf-8"))
        candidates = [json.loads(event["payload"]) for event in events
                      if event["event_type"] == "public_candidate_verified"]
        trace = [json.loads(line) for line in (run / "trace.jsonl").read_text(encoding="utf-8").splitlines()]
        for row in task["rounds"]:
            number = row["round"]
            event = candidates[number - 1]
            patch = committed_diff(run / "base", result["workflow_base_commit"], event["tree"])
            if sha256_bytes(patch.encode("utf-8")) != event["diff_sha256"]:
                raise ValueError(f"Candidate hash mismatch: {task['instance']} round {number}")
            for field in ("tree", "diff_sha256", "test_report_sha256", "exit_code"):
                if event[field] != row[field]:
                    raise ValueError(f"Candidate evidence mismatch: {task['instance']} {field}")
            verdicts = [item for item in trace if item.get("action") == "review_finish"
                        and item.get("status") == "ok" and item.get("round") == number]
            if row.get("reviewer_verdict") != (verdicts[0]["args"] if len(verdicts) == 1 else None):
                raise ValueError(f"Verdict mapping mismatch: {task['instance']} round {number}")
            independent = row.get("independent", {})
            report_path = run / "test_report"
            if not report_path.is_file():
                report_bytes = "missing"
            elif file_sha256(report_path) == row["test_report_sha256"]:
                report_bytes = "hash_matched"
            else:
                report_bytes = "current_file_hash_differs"
            pairs.append({
                "instance": task["instance"], "round": number,
                "base_commit": result["workflow_base_commit"], "tree": row["tree"],
                "candidate_sha256": row["diff_sha256"],
                "public_report_sha256_recorded": row["test_report_sha256"],
                "public_exit_code": row["exit_code"],
                "reviewer_verdict": row.get("reviewer_verdict"),
                "independent_outcome": independent.get("outcome"),
                "independent_resolved": independent.get("resolved"),
                "reviewer_input_capture": "unverified",
                "public_report_bytes": report_bytes,
                "events_sha256": file_sha256(run / "events.json"),
                "trace_sha256": file_sha256(run / "trace.jsonl"),
            })
    matched = [row for row in pairs if row["reviewer_verdict"] is not None]
    matrix = Counter((str(row["reviewer_verdict"]["passed"]), str(row["independent_resolved"]))
                     for row in matched)
    return {"audit_sha256": file_sha256(audit_path), "replay_sha256": file_sha256(rounds_path),
            "candidate_count": len(pairs), "matched_count": len(matched),
            "verdict_vs_independent": {f"{a}/{b}": n for (a, b), n in matrix.items()}, "pairs": pairs}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("audit", type=Path)
    parser.add_argument("rounds", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    args.output.write_text(json.dumps(build(args.audit, args.rounds), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
