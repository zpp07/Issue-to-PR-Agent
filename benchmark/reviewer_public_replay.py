"""Re-run public verification for archived candidates with missing report bytes."""
import argparse
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from benchmark.product_runner import LIMITS, PUBLIC_TEST_TIMEOUT, make_base, public_preparation, snapshot_digest, write_json
from benchmark.protocol import sha256_bytes
from core.candidate import candidate, committed_diff, git_run
from core.sandbox import DockerSandbox
from core.verification import verify_public


def replay(audit_path, pairs_path, output):
    audit = json.loads(audit_path.read_text(encoding="utf-8"))
    pairs = json.loads(pairs_path.read_text(encoding="utf-8"))["pairs"]
    batches = {row["instance"]: Path(row["batch"]) for row in audit}
    output.mkdir(parents=True, exist_ok=False)
    records = []
    for pair in pairs:
        if pair["reviewer_verdict"] is None or pair["public_report_bytes"] == "hash_matched":
            continue
        name = pair["instance"]
        candidate_id = f"{name}/round-{pair['round']}"
        batch = batches[name]
        tasks = json.loads((batch / "public" / "tasks.json").read_text(encoding="utf-8"))["tasks"]
        task = next(row for row in tasks if row["instance_id"] == name)
        snapshot = batch / "public" / "snapshots" / name
        if snapshot_digest(snapshot) != task["snapshot_sha256"]:
            raise ValueError(f"Public snapshot mismatch: {name}")
        source = batch / "runs" / name
        patch = committed_diff(source / "base", pair["base_commit"], pair["tree"])
        if sha256_bytes(patch.encode("utf-8")) != pair["candidate_sha256"]:
            raise ValueError(f"Candidate hash mismatch: {candidate_id}")
        with TemporaryDirectory(prefix="public-replay-", dir=output) as temp:
            workspace = Path(temp) / "repo"
            make_base(snapshot, workspace)
            base = git_run(workspace, ["rev-parse", "HEAD"]).stdout.strip()
            subprocess.run(["git", "-C", str(workspace), "apply", "--whitespace=nowarn", "-"],
                           input=patch.encode("utf-8"), check=True, capture_output=True)
            candidate_patch = candidate(workspace, base)
            if sha256_bytes(candidate_patch.diff.encode("utf-8")) != pair["candidate_sha256"]:
                raise ValueError(f"Applied candidate mismatch: {candidate_id}")
            new_paths = git_run(workspace, ["diff", "--name-only", "--no-renames", "--diff-filter=A",
                                                   "-z", base, candidate_patch.tree]).stdout.split("\0")
            new_tests = [p for p in new_paths if p and p.endswith(".py")
                         and (Path(p).name.startswith("test_") or Path(p).name.endswith("_test.py"))
                         and not p.startswith("-") and "::" not in p]
            paths = [*task["public_test_paths"], *new_tests]
            sandbox = DockerSandbox(task["image_id"], limits=LIMITS, probe_timeout=30)
            code, report, evidence = verify_public(
                workspace, paths, sandbox, base_commit=base, expected_tree=candidate_patch.tree,
                timeout=PUBLIC_TEST_TIMEOUT, preparation=public_preparation(task),
            )
        report_path = output / f"{name}-round-{pair['round']}.txt"
        report_path.write_text(report, encoding="utf-8", newline="")
        records.append({"candidate_id": candidate_id, "candidate_sha256": pair["candidate_sha256"],
                        "historical_report_sha256": pair["public_report_sha256_recorded"],
                        "historical_exit_code": pair["public_exit_code"], "replay_exit_code": code,
                        "replay_report_sha256": sha256_bytes(report.encode("utf-8")),
                        "report_file": report_path.name, "snapshot_unchanged": evidence.get("snapshot_unchanged"),
                        "selected_paths": paths, "runner_image_id": evidence.get("runner_image_id")})
        write_json(output / "manifest.json", {"records": records})
        print(f"{candidate_id}: exit={code} snapshot_unchanged={evidence.get('snapshot_unchanged')}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("audit", type=Path)
    parser.add_argument("pairs", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    replay(args.audit, args.pairs, args.output)


if __name__ == "__main__":
    main()
