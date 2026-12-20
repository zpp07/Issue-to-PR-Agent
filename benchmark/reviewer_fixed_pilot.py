"""Run a small pre-registered fixed-candidate Reviewer pilot on the official API."""
import argparse
import json
import os
from pathlib import Path
import zipfile

from benchmark.p0_meter import BatchStopped
from benchmark.protocol import canonical_hash, file_sha256, sha256_bytes
from benchmark.quality_budget import StageBudget
from benchmark.reviewer_fixed_batch import STRATEGIES, run_batch
from benchmark.reviewer_fixed_candidate import TOOLS
from benchmark.stage_budget_audit import audit
from coder_reviewer import REVIEWER_PROMPT
from core.client import make_client


ROOT = Path(__file__).resolve().parents[1]
LOCAL = ROOT / ".local"
INPUTS = LOCAL / "reviewer-public-inputs-v3.json"
STAGE = LOCAL / "formal-quality-stage.sqlite3"
ARCHIVE = LOCAL / "formal-quality-baseline-source.zip"


def verify_preflight():
    data = json.loads(INPUTS.read_text(encoding="utf-8"))
    items = data["inputs"]
    if len(items) != 22 or data["unavailable"] or len({x["candidate_id"] for x in items}) != 22:
        raise ValueError("Expected 22 distinct public candidate inputs")
    with zipfile.ZipFile(ARCHIVE) as archive:
        config = json.loads(archive.read("baseline-config.json"))
    if sha256_bytes(REVIEWER_PROMPT.encode("utf-8")) != config["prompts"]["reviewer"]["sha256"]:
        raise ValueError("Reviewer prompt differs from archived baseline")
    if canonical_hash(TOOLS.schemas()) != canonical_hash(config["tool_schemas"]["reviewer"]):
        raise ValueError("Reviewer tools differ from archived baseline")
    ledgers = [p / "runs" / "batch.sqlite3" for p in sorted((LOCAL / "qpair").glob("[0-9][0-9]"))]
    ledgers.extend(LOCAL / "formal50-rolling" / f"wave-{n:02d}" / "batch-01" / "runs" / "batch.sqlite3"
                   for n in (23, 24, 25))
    fixed_batches = [LOCAL / name for name in ("fixed-review-official-pilot-v1",
                                                "fixed-review-official-remaining-v1")
                     if (LOCAL / name).exists()]
    result = audit(STAGE, ledgers, [LOCAL / "qpair" / "15" / "runs" / "coady__multimethod-26" / "calls.json"],
                   fixed_batches)
    if (not result["settled_amount_multisets_match"] or not result["timeout_evidence_hashes_match"]
            or result["other_unsettled_tokens"]):
        raise BatchStopped("Stage ledger requires reconciliation before the pilot")
    return items


def remaining_after_pilot(items):
    pilot = LOCAL / "fixed-review-official-pilot-v1"
    protocol = json.loads((pilot / "protocol.json").read_text(encoding="utf-8"))
    expected_ids = [item["candidate_id"] for item in items[:2]]
    if (protocol["candidates"] != expected_ids
            or protocol["public_inputs"] != [canonical_hash(item) for item in items[:2]]
            or protocol["strategies"] != {name: sha256_bytes(text.encode("utf-8"))
                                           for name, text in STRATEGIES.items()}
            or protocol["runner_sha256"] != file_sha256(ROOT / "benchmark" / "reviewer_fixed_candidate.py")):
        raise ValueError("Pilot protocol does not match the planned full comparison")
    return items[2:]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--mode", choices=("pilot", "remaining"), default="pilot")
    parser.add_argument("--live", action="store_true", required=True)
    args = parser.parse_args()
    destination = args.output.resolve()
    if LOCAL.resolve() not in destination.parents:
        parser.error("Output must be inside the local experiment directory")
    if destination.exists():
        parser.error("Output already exists; inspect existing attempt")
    items = verify_preflight()
    if args.mode == "remaining":
        items = remaining_after_pilot(items)
    else:
        if (LOCAL / "fixed-review-official-pilot-v1").exists():
            raise ValueError("Pilot already exists; preserve the first attempt")
        items = items[:2]
    client = make_client(base_url="https://api.deepseek.com", max_retries=0)
    if any(os.environ.get(name, "").strip() for name in ("AGENT_DENSE_MODEL", "AGENT_RERANKER_MODEL")):
        raise ValueError("Pilot requires the frozen hash encoder and lexical reranker")
    budget = StageBudget(STAGE)
    results = run_batch(items, ["baseline", "evidence"], client, budget, destination, LOCAL)
    print(f"Pilot completed: {len(results)} reviews; model calls and usage stored in output")


if __name__ == "__main__":
    main()
