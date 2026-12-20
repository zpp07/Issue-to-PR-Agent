"""Run the fixed Optional Union diagnostic inside the archived candidate image."""
import argparse
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from benchmark.product_runner import LIMITS, make_base, snapshot_digest, write_json
from benchmark.protocol import file_sha256, sha256_bytes
from core.candidate import candidate, git_run
from core.sandbox import DockerSandbox


PROBE = Path(__file__).resolve().parent / "probes" / "marshmallow_union_probe.py"
CANDIDATE = "lovasoa__marshmallow_dataclass-121/round-1"


def run(inputs, output):
    items = json.loads(inputs.read_text(encoding="utf-8"))["inputs"]
    matches = [row for row in items if row["candidate_id"] == CANDIDATE]
    if len(matches) != 1:
        raise ValueError("Expected one public candidate")
    item = matches[0]
    snapshot = Path(item["public_snapshot"])
    if snapshot_digest(snapshot) != item["public_snapshot_sha256"]:
        raise ValueError("Public snapshot mismatch")
    patch = item["candidate_diff"]
    if sha256_bytes(patch.encode("utf-8")) != item["candidate_sha256"]:
        raise ValueError("Candidate mismatch")
    tasks = json.loads((snapshot.parent.parent / "tasks.json").read_text(encoding="utf-8"))["tasks"]
    task = next(row for row in tasks if row["instance_id"] == item["instance"])
    probe = PROBE.read_text(encoding="utf-8")
    output.mkdir(parents=True, exist_ok=False)
    with TemporaryDirectory(prefix="probe-", dir=output) as temp:
        workspace = Path(temp) / "repo"
        make_base(snapshot, workspace)
        base = git_run(workspace, ["rev-parse", "HEAD"]).stdout.strip()
        subprocess.run(["git", "-C", str(workspace), "apply", "--whitespace=nowarn", "-"],
                       input=patch.encode("utf-8"), check=True, capture_output=True)
        if sha256_bytes(candidate(workspace, base).diff.encode("utf-8")) != item["candidate_sha256"]:
            raise ValueError("Applied candidate mismatch")
        sandbox = DockerSandbox(task["image_id"], limits=LIMITS, probe_timeout=30)
        result = sandbox.run(workspace, ["python", "-I", "-B", "-c", probe],
                             read_only_workspace=True, timeout=60)
        if result.image_id != task["image_id"]:
            raise ValueError("Runner image mismatch")
        if sha256_bytes(candidate(workspace, base).diff.encode("utf-8")) != item["candidate_sha256"]:
            raise ValueError("Candidate changed during probe")
    write_json(output / "result.json", {"candidate_id": CANDIDATE, "candidate_sha256": item["candidate_sha256"],
                                        "probe_sha256": file_sha256(PROBE), "image_id": result.image_id,
                                        "exit_code": result.exit_code, "output": result.output})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inputs", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    run(args.inputs, args.output)


if __name__ == "__main__":
    main()
