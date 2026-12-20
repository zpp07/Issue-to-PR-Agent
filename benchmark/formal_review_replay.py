"""Reconstruct and independently score archived pre-Reviewer candidate trees."""
import argparse
import json
from pathlib import Path
import subprocess

from benchmark.evaluator import diff_paths, protected_changes, run_tests
from benchmark.formal50_campaign import attested_rows
from benchmark.formal_metrics import read_json
from benchmark.product_runner import LIMITS, write_json
from benchmark.protocol import sha256_bytes
from core.candidate import committed_diff
from core.sandbox import DockerSandbox


def replay(batches, output, only, score):
    selected = attested_rows(batches, require_full=False)
    origins = {p.name: batch for batch in batches for p in (batch / "public/snapshots").iterdir()}
    output.mkdir(parents=True, exist_ok=False)
    rows = []
    for task, case, proof, snapshot in selected:
        name = task["instance_id"]
        if only and name != only:
            continue
        run = origins[name] / "runs" / name
        result = read_json(run / "result.json")
        events_path = run / "events.json"
        events = read_json(events_path) if events_path.is_file() else []
        candidates = [json.loads(event["payload"]) for event in events
                      if event["event_type"] == "public_candidate_verified"]
        with (run / "trace.jsonl").open(encoding="utf-8") as source:
            verdicts = [event for event in map(json.loads, source)
                        if event.get("action") == "review_finish" and event.get("status") == "ok"]
        notes = {"instance": name, "rounds": [], "unmapped_verdicts": []}
        rows.append(notes)
        for number, event in enumerate(candidates, 1):
            record = {"round": number, **event, "recoverable": False}
            notes["rounds"].append(record)
            try:
                patch = committed_diff(run / "base", result["workflow_base_commit"], event["tree"])
            except subprocess.CalledProcessError as exc:
                record["error"] = exc.stderr.decode("utf-8", "replace").strip()
                continue
            if sha256_bytes(patch.encode("utf-8")) != event["diff_sha256"]:
                raise ValueError(f"Candidate digest mismatch: {name}, round {number}")
            record["recoverable"] = True
            matches = [verdict["args"] for verdict in verdicts if verdict.get("round") == number]
            record["reviewer_verdict"] = matches[0] if len(matches) == 1 else None
            if not score:
                continue
            pass_targets = proof["baseline"]["pass_targets"]
            blocked = protected_changes(snapshot, diff_paths(snapshot, patch),
                                        diff_paths(snapshot, case.test_patch), [*case.fail_to_pass, *pass_targets])
            record["independent"] = (
                {"outcome": "candidate_touches_test_harness", "resolved": False, "protected_paths": blocked}
                if blocked else run_tests(case, snapshot, output, DockerSandbox(task["image_id"], limits=LIMITS),
                                          patch, pass_targets=pass_targets)
            )
        notes["unmapped_verdicts"] = [verdict.get("round") for verdict in verdicts
                                     if not 1 <= (verdict.get("round") or 0) <= len(candidates)]
        write_json(output / "rounds.json", rows)
    if not rows:
        raise ValueError("No matching repositories")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("batches", type=Path, nargs="+")
    parser.add_argument("--only")
    parser.add_argument("--score", action="store_true")
    args = parser.parse_args()
    replay(args.batches, args.output, args.only, args.score)


if __name__ == "__main__":
    main()
