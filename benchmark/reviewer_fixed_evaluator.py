"""Score completed fixed-candidate reviews using private historical labels."""
import argparse
from collections import Counter
import json
from pathlib import Path

from benchmark.protocol import canonical_hash, file_sha256


def compare(inputs_path, labels_path, results_path):
    inputs = json.loads(inputs_path.read_text(encoding="utf-8"))["inputs"]
    pairs = json.loads(labels_path.read_text(encoding="utf-8"))["pairs"]
    results = json.loads(results_path.read_text(encoding="utf-8"))["results"]
    public = {row["candidate_id"]: row for row in inputs}
    labels = {f"{row['instance']}/round-{row['round']}": row for row in pairs
              if row["reviewer_verdict"] is not None}
    if len(public) != len(inputs) or len(labels) != sum(row["reviewer_verdict"] is not None for row in pairs):
        raise ValueError("Duplicate candidate identifiers")
    seen = set()
    output = []
    for result in results:
        identity = (result["strategy"], result["candidate_id"])
        if identity in seen:
            raise ValueError("Duplicate review result")
        seen.add(identity)
        item = public[result["candidate_id"]]
        label = labels[result["candidate_id"]]
        if (result["candidate_sha256"] != item["candidate_sha256"]
                or label["candidate_sha256"] != item["candidate_sha256"]
                or result["public_input_sha256"] != canonical_hash(item)):
            raise ValueError("Candidate or public input provenance mismatch")
        if type(label["independent_resolved"]) is not bool:
            raise ValueError("Independent outcome is missing")
        verdict = result.get("verdict")
        valid = (result.get("exit_reason") == "finish" and isinstance(verdict, dict)
                 and type(verdict.get("passed")) is bool and isinstance(verdict.get("issues"), list)
                 and all(isinstance(issue, str) for issue in verdict["issues"])
                 and not (verdict["passed"] and verdict["issues"]))
        output.append({"strategy": result["strategy"], "candidate_id": result["candidate_id"],
                       "candidate_sha256": result["candidate_sha256"], "valid_verdict": valid,
                       "reviewer_passed": verdict["passed"] if valid else None,
                       "independent_outcome": label["independent_outcome"],
                       "independent_resolved": label["independent_resolved"],
                       "known_tokens": result["known_tokens"], "usage_complete": result["usage_complete"]})
    summaries = {}
    for strategy in sorted({row["strategy"] for row in output}):
        rows = [row for row in output if row["strategy"] == strategy]
        matrix = Counter(f"{row['reviewer_passed']}/{row['independent_resolved']}"
                         for row in rows if row["valid_verdict"]
                         and row["independent_outcome"] in {"resolved", "tests_failed"})
        summaries[strategy] = {"expected": len(public), "observed": len(rows),
                               "invalid_verdicts": sum(not row["valid_verdict"] for row in rows),
                               "unscored_outcomes": sum(row["independent_outcome"] not in {"resolved", "tests_failed"}
                                                        for row in rows),
                               "matrix": dict(matrix),
                               "known_tokens": sum(row["known_tokens"] for row in rows),
                               "missing_usage_rows": sum(not row["usage_complete"] for row in rows)}
    return {"inputs_sha256": file_sha256(inputs_path), "labels_sha256": file_sha256(labels_path),
            "results_sha256": file_sha256(results_path), "summary": summaries, "rows": output}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inputs", type=Path)
    parser.add_argument("labels", type=Path)
    parser.add_argument("results", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.output.exists():
        raise FileExistsError(args.output)
    args.output.write_text(json.dumps(compare(args.inputs, args.labels, args.results),
                                      ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
