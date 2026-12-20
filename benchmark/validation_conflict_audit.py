"""Summarize public verification and independent replay for one historical task."""
import argparse
import json
from pathlib import Path

from benchmark.protocol import file_sha256, sha256_bytes
from core.candidate import committed_diff


def audit(audit_path, rounds_path, replay_path, instance):
    audits = json.loads(audit_path.read_text(encoding="utf-8"))
    tasks = json.loads(rounds_path.read_text(encoding="utf-8"))
    replay = json.loads((replay_path / "manifest.json").read_text(encoding="utf-8"))["records"]
    matches = [row for row in audits if row["instance"] == instance]
    historical = [row for row in tasks if row["instance"] == instance]
    if len(matches) != 1 or len(historical) != 1:
        raise ValueError("Expected one historical task")
    run = Path(matches[0]["batch"]) / "runs" / instance
    result = json.loads((run / "result.json").read_text(encoding="utf-8"))
    output = []
    for row in historical[0]["rounds"]:
        patch = committed_diff(run / "base", result["workflow_base_commit"], row["tree"])
        if sha256_bytes(patch.encode("utf-8")) != row["diff_sha256"]:
            raise ValueError("Historical patch hash mismatch")
        candidate_id = f"{instance}/round-{row['round']}"
        reports = [record for record in replay if record["candidate_id"] == candidate_id]
        if len(reports) > 1:
            raise ValueError("Duplicate public replay")
        if reports:
            if (reports[0]["candidate_sha256"] != row["diff_sha256"]
                    or reports[0]["historical_report_sha256"] != row["test_report_sha256"]
                    or reports[0]["historical_exit_code"] != row["exit_code"]
                    or reports[0]["snapshot_unchanged"] is not True):
                raise ValueError(f"Public replay provenance mismatch: {candidate_id}")
            source = replay_path / Path(reports[0]["report_file"]).name
            report_hash = reports[0]["replay_report_sha256"]
            report_kind = "replayed"
        else:
            source = run / "test_report"
            report_hash = row["test_report_sha256"]
            report_kind = "historical"
        if file_sha256(source) != report_hash:
            raise ValueError(f"Public report mismatch: {candidate_id}")
        text = source.read_text(encoding="utf-8")
        added_assert_false = sum(line.strip().startswith("+    assert False") for line in patch.splitlines())
        added_raise_assertion = sum("+    raise AssertionError(" in line for line in patch.splitlines())
        output.append({"round": row["round"], "candidate_sha256": row["diff_sha256"],
                       "historical_public_exit_code": row["exit_code"], "public_report_kind": report_kind,
                       "replay_public_exit_code": reports[0]["replay_exit_code"] if reports else None,
                       "public_report_path": str(source), "public_report_sha256": report_hash,
                       "public_failures": [line for line in text.splitlines() if line.startswith("FAILED ")],
                       "added_assert_false_count": added_assert_false,
                       "added_raise_assertion_count": added_raise_assertion,
                       "independent_resolved": row["independent"]["resolved"],
                       "independent_outcome": row["independent"]["outcome"]})
    return {"instance": instance, "rounds_source_sha256": file_sha256(rounds_path), "rounds": output}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("audit", type=Path)
    parser.add_argument("rounds", type=Path)
    parser.add_argument("replay", type=Path)
    parser.add_argument("instance")
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    args.output.write_text(json.dumps(audit(args.audit, args.rounds, args.replay, args.instance),
                                      ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
