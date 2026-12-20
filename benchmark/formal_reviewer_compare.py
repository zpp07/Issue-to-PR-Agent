"""Compare independently scored Reviewer-off runs with their frozen baseline."""
import argparse
from collections import Counter
from pathlib import Path

from benchmark.formal_metrics import collect, read_json
from benchmark.product_runner import load_public, write_json
from benchmark.protocol import canonical_hash, file_sha256

PAIR_FIELDS = (
    "code", "head", "model", "limits", "run_token_limit", "global_token_limit",
    "docker_probe_timeout", "public_test_timeout", "preflight_policy", "pricing",
)


def load_baseline(cohort):
    expected = {item["instance"]: item for item in cohort}
    if len(expected) != len(cohort):
        raise ValueError("Duplicate baseline instance")
    result = {}
    for batch in dict.fromkeys(Path(item["batch"]) for item in cohort):
        ledger = file_sha256(batch / "runs/batch.sqlite3")
        for gateway, _, product, score, _, _, _ in collect(batch):
            name = product["instance_id"]
            if name not in expected:
                continue
            record = expected[name]
            digest = product["protocol"]
            score_hash = file_sha256(batch / "private" / f"{name}.score.json")
            if (gateway != "deepseek" or digest != record["protocol_sha256"]
                    or ledger != record["ledger_sha256"] or score_hash != record["score_sha256"]
                    or score["resolved"] != record["resolved"]):
                raise ValueError(f"Baseline provenance mismatch: {name}")
            protocol = read_json(batch / "runs" / f"protocol-{digest}.json")
            if canonical_hash(protocol) != digest:
                raise ValueError(f"Baseline protocol hash mismatch: {name}")
            tasks = read_json(batch / "public/tasks.json")["tasks"]
            result[name] = (product, score, protocol, next(task for task in tasks if task["instance_id"] == name))
    if result.keys() != expected.keys():
        raise ValueError("Missing baseline results")
    return result


def report(cohort, experiment_batches):
    baseline = load_baseline(cohort)
    comparisons = {}
    for batch in experiment_batches:
        tasks = {row["instance_id"]: row for row in load_public(batch / "public")}
        for gateway, _, product, score, review, calls, _ in collect(batch):
            name = product["instance_id"]
            if name not in baseline or name in comparisons:
                raise ValueError(f"Unexpected or duplicate experiment result: {name}")
            base_product, base_score, base_protocol, task = baseline[name]
            digest = product["protocol"]
            protocol = read_json(batch / "runs" / f"protocol-{digest}.json")
            if (gateway != "deepseek" or canonical_hash(protocol) != digest
                    or protocol.get("arm") != "reviewer_off"
                    or any(protocol.get(key) != base_protocol.get(key) for key in PAIR_FIELDS)
                    or tasks[name] != task):
                raise ValueError(f"Experiment inputs differ: {name}")
            if (score.get("private_attestation_sha256") != base_score.get("private_attestation_sha256")
                    or score.get("candidate_sha256") != product.get("diff_sha256")
                    or score.get("protocol") != digest):
                raise ValueError(f"Independent score provenance mismatch: {name}")
            if (any(stage == "reviewer" for stage, *_ in calls)
                    or review.get("passed") is True
                    or product.get("workflow_status") == "awaiting_diff_approval"):
                raise ValueError(f"Unexpected review or approval in Reviewer-off arm: {name}")
            if (product["usage"]["known_tokens"] != sum(tokens or 0 for _, _, _, tokens in calls)
                    or product["usage"]["calls"] != len(calls)
                    or product["usage"]["usage_complete"] != all(tokens is not None for _, _, _, tokens in calls)):
                raise ValueError(f"Experiment ledger mismatch: {name}")
            comparisons[name] = {
                "baseline_resolved": base_score["resolved"], "reviewer_off_resolved": score["resolved"],
                "baseline_outcome": base_score["outcome"], "reviewer_off_outcome": score["outcome"],
                "baseline_workflow_status": base_product.get("workflow_status"),
                "reviewer_off_workflow_status": product.get("workflow_status"),
                "either_planning_failed": "planning_failed" in (
                    base_product.get("workflow_status"), product.get("workflow_status"),
                ),
                "baseline_has_candidate": bool(base_product.get("diff_sha256")),
                "reviewer_off_has_candidate": bool(product.get("diff_sha256")),
                "baseline_tokens": base_product["usage"]["known_tokens"],
                "reviewer_off_tokens": product["usage"]["known_tokens"],
                "both_usage_complete": base_product["usage"]["usage_complete"] and product["usage"]["usage_complete"],
                "baseline_wall_seconds": base_product["wall_seconds"],
                "reviewer_off_wall_seconds": product["wall_seconds"],
                "reviewer_off_protocol": digest,
            }
    counts = Counter(
        f"{int(item['baseline_resolved'])}->{int(item['reviewer_off_resolved'])}"
        for item in comparisons.values()
    )
    return {"cohort_size": len(baseline), "paired": len(comparisons), "transitions": dict(counts),
            "pairs_with_planning_failure": sum(
                row["either_planning_failed"] for row in comparisons.values()
            ),
            "changed_pairs_with_planning_failure": sum(
                row["either_planning_failed"]
                and row["baseline_resolved"] != row["reviewer_off_resolved"]
                for row in comparisons.values()
            ),
            "missing": sorted(baseline.keys() - comparisons.keys()), "rows": comparisons}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cohort", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("experiment_batches", type=Path, nargs="*")
    args = parser.parse_args()
    write_json(args.output, report(read_json(args.cohort), args.experiment_batches))


if __name__ == "__main__":
    main()
