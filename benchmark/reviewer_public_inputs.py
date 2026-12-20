"""Build public-only fixed-candidate inputs for offline Reviewer experiments."""
import argparse
import json
from pathlib import Path

from benchmark.product_runner import snapshot_digest, write_json
from benchmark.protocol import file_sha256, sha256_bytes
from core.candidate import committed_diff


def build(audit_path, pairs_path, replay_dir=None):
    audit = json.loads(audit_path.read_text(encoding="utf-8"))
    pairs = json.loads(pairs_path.read_text(encoding="utf-8"))["pairs"]
    batches = {row["instance"]: Path(row["batch"]) for row in audit}
    snapshot_hashes = {}
    inputs, unavailable = [], []
    replay = {}
    if replay_dir is not None:
        records = json.loads((replay_dir / "manifest.json").read_text(encoding="utf-8"))["records"]
        replay = {record["candidate_id"]: record for record in records}
        if len(replay) != len(records):
            raise ValueError("Duplicate replay candidate")
    for pair in pairs:
        if pair["reviewer_verdict"] is None:
            continue
        name = pair["instance"]
        candidate_id = f"{name}/round-{pair['round']}"
        record = replay.get(candidate_id)
        if pair["public_report_bytes"] != "hash_matched" and record is None:
            unavailable.append({"candidate_id": candidate_id, "reason": "public_report_bytes_unavailable"})
            continue
        batch = batches[name]
        public = batch / "public"
        tasks = json.loads((public / "tasks.json").read_text(encoding="utf-8"))["tasks"]
        matches = [task for task in tasks if task["instance_id"] == name]
        if len(matches) != 1:
            raise ValueError(f"Expected exactly one public task for {name}")
        task = matches[0]
        snapshot = public / "snapshots" / name
        if name not in snapshot_hashes:
            snapshot_hashes[name] = snapshot_digest(snapshot)
        if snapshot_hashes[name] != task["snapshot_sha256"]:
            raise ValueError(f"Public snapshot mismatch: {name}")
        run = batch / "runs" / name
        patch = committed_diff(run / "base", pair["base_commit"], pair["tree"])
        if sha256_bytes(patch.encode("utf-8")) != pair["candidate_sha256"]:
            raise ValueError(f"Candidate hash mismatch: {candidate_id}")
        report_kind = "historical"
        report = run / "test_report"
        report_hash = pair["public_report_sha256_recorded"]
        exit_code = pair["public_exit_code"]
        test_paths = task["public_test_paths"]
        if pair["public_report_bytes"] != "hash_matched":
            if (record["candidate_sha256"] != pair["candidate_sha256"]
                    or record["historical_report_sha256"] != report_hash
                    or record["runner_image_id"] != task["image_id"]
                    or record["snapshot_unchanged"] is not True):
                raise ValueError(f"Public replay provenance mismatch: {candidate_id}")
            report_kind = "replayed"
            report = replay_dir / Path(record["report_file"]).name
            report_hash = record["replay_report_sha256"]
            exit_code = record["replay_exit_code"]
            test_paths = record["selected_paths"]
        if file_sha256(report) != report_hash:
            raise ValueError(f"Public report hash mismatch: {candidate_id}")
        inputs.append({
            "candidate_id": candidate_id, "instance": name, "round": pair["round"],
            "issue": task["issue"], "base_commit": task["base_commit"],
            "public_snapshot": str(snapshot), "public_snapshot_sha256": task["snapshot_sha256"],
            "candidate_diff": patch, "candidate_sha256": pair["candidate_sha256"],
            "public_test_paths": test_paths, "public_test_exit_code": exit_code,
            "public_test_report": report.read_text(encoding="utf-8"),
            "public_report_sha256": report_hash, "public_report_kind": report_kind,
            "historical_test_exit_code": pair["public_exit_code"],
        })
    return {"inputs": inputs, "unavailable": unavailable,
            "note": "Fresh public inputs, not a reconstruction of historical Reviewer messages."}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("audit", type=Path)
    parser.add_argument("pairs", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--replay", type=Path)
    args = parser.parse_args()
    if args.output.exists():
        raise FileExistsError(args.output)
    write_json(args.output, build(args.audit, args.pairs, args.replay))


if __name__ == "__main__":
    main()
