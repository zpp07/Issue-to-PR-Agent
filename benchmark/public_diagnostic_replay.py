"""Run a single public test selector against a frozen public candidate."""
import argparse
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from benchmark.product_runner import LIMITS, PUBLIC_TEST_TIMEOUT, make_base, public_preparation, snapshot_digest, write_json
from benchmark.protocol import sha256_bytes
from core.candidate import candidate, git_run
from core.sandbox import DockerSandbox
from core.verification import verify_public


def replay(item, selector, output):
    test_file = selector.split("::", 1)[0]
    if test_file not in item["public_test_paths"] or not selector.startswith(test_file + "::"):
        raise ValueError("Selector must be a test inside an existing public test file")
    snapshot = Path(item["public_snapshot"])
    if snapshot_digest(snapshot) != item["public_snapshot_sha256"]:
        raise ValueError("Public snapshot mismatch")
    patch = item["candidate_diff"]
    if sha256_bytes(patch.encode("utf-8")) != item["candidate_sha256"]:
        raise ValueError("Candidate mismatch")
    tasks = json.loads((snapshot.parent.parent / "tasks.json").read_text(encoding="utf-8"))["tasks"]
    task = next(row for row in tasks if row["instance_id"] == item["instance"])
    output.mkdir(parents=True, exist_ok=False)
    with TemporaryDirectory(prefix="focused-public-", dir=output) as temp:
        workspace = Path(temp) / "repo"
        make_base(snapshot, workspace)
        base = git_run(workspace, ["rev-parse", "HEAD"]).stdout.strip()
        subprocess.run(["git", "-C", str(workspace), "apply", "--whitespace=nowarn", "-"],
                       input=patch.encode("utf-8"), check=True, capture_output=True)
        applied = candidate(workspace, base)
        if sha256_bytes(applied.diff.encode("utf-8")) != item["candidate_sha256"]:
            raise ValueError("Applied candidate mismatch")
        sandbox = DockerSandbox(task["image_id"], limits=LIMITS, probe_timeout=30)
        code, report, evidence = verify_public(workspace, [selector], sandbox, base_commit=base,
                                               expected_tree=applied.tree, timeout=PUBLIC_TEST_TIMEOUT,
                                               preparation=public_preparation(task))
    (output / "report.txt").write_text(report, encoding="utf-8", newline="")
    write_json(output / "result.json", {"candidate_id": item["candidate_id"], "selector": selector,
                                         "candidate_sha256": item["candidate_sha256"], "exit_code": code,
                                         "report_sha256": sha256_bytes(report.encode("utf-8")),
                                         "verification": evidence})
    print(f"Diagnostic exit={code}; report saved to {output}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inputs", type=Path)
    parser.add_argument("candidate_id")
    parser.add_argument("selector")
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    items = json.loads(args.inputs.read_text(encoding="utf-8"))["inputs"]
    matching = [item for item in items if item["candidate_id"] == args.candidate_id]
    if len(matching) != 1:
        raise ValueError("Expected one public candidate")
    replay(matching[0], args.selector, args.output)


if __name__ == "__main__":
    main()
