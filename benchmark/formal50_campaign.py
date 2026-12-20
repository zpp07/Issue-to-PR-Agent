"""Freeze and run five batches of vetted, independently attested repository cases."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys

from benchmark.formal50_images import restore_image
from benchmark.formal_metrics import read_json
from benchmark.product_runner import (
    GLOBAL_LIMIT, MAX_RUNS, ROOT, historical_usage, load_public, protocol, usage_summary, write_json,
)
from benchmark.protocol import canonical_hash, file_sha256
from benchmark.real_cases import read_jsonl, write_jsonl

TARGET = 50
FROZEN = "formal50.lock.json"
EXCLUDED = {
    "0b01001001/spectree", "asfhyp3/hyp3-sdk", "15five/scim2-filter-parser",
    "3yourmind/django-migration-linter",
}
ORCHESTRATION = ("formal50_campaign.py", "formal50_images.py", "formal_metrics.py")


def orchestration_hashes():
    return {name: file_sha256(ROOT / "benchmark" / name) for name in ORCHESTRATION}


def attested_rows(sources, *, require_full=True):
    repos, instances, accepted = set(), set(), []
    for source in sources:
        public, private = source / "public", source / "private"
        attestations = {row["id"]: row for row in read_json(private / "attestations.json")}
        cases = {case.instance_id: case for case in read_jsonl(private / "cases.jsonl")}
        for row in load_public(public):
            instance = row["instance_id"]
            repo = row["repo"].lower()
            if repo in EXCLUDED or repo in repos or instance in instances:
                raise ValueError(f"Diagnostic or duplicate repository: {row['repo']}")
            case, proof = cases[instance], attestations[instance]
            if (case.repo != row["repo"] or case.base_commit != row["base_commit"]
                    or proof.get("upstream_base") != row["base_commit"]
                    or proof.get("snapshot_sha256") != row["snapshot_sha256"]
                    or proof.get("image_id") != row["image_id"]
                    or proof.get("private_case_sha256") != canonical_hash(case.to_dict())
                    or proof.get("public_issue_sha256") != canonical_hash(row["issue"])
                    or not row.get("public_test_paths")
                    or proof.get("public_test_paths") != row["public_test_paths"]
                    or proof.get("reference_public", {}).get("exit_code") != 0
                    or not proof.get("baseline", {}).get("baseline_failure_observed")
                    or not proof.get("baseline", {}).get("pass_to_pass")
                    or not proof.get("gold", {}).get("resolved")):
                raise ValueError(f"Independent intake evidence mismatch: {instance}")
            repos.add(repo)
            instances.add(instance)
            accepted.append((row, case, proof, public / "snapshots" / instance))
    if require_full and len(accepted) != TARGET:
        raise ValueError(f"Need {TARGET} attested repositories, found {len(accepted)}")
    return accepted


def collect_sources(intake_root, ordering):
    if not isinstance(ordering, list) or not all(isinstance(item, str) for item in ordering):
        raise ValueError("Reviewed order must be a JSON list of instance IDs")
    if len(ordering) != len(set(ordering)):
        raise ValueError("Reviewed order contains duplicate instance IDs")
    wanted = set(ordering)
    accepted = {}
    for directory in sorted(intake_root.glob("formal50-*-intake")):
        manifest = directory / "public" / "tasks.json"
        if not manifest.is_file():
            continue
        rows = read_json(manifest)["tasks"]
        if len(rows) != 1:
            continue
        instance = rows[0]["instance_id"]
        if instance not in wanted:
            continue
        row, _, proof, _ = attested_rows([directory], require_full=False)[0]
        if instance in accepted:
            previous, previous_row, previous_proof = accepted[instance]
            if previous_row != row or previous_proof != proof:
                raise ValueError(f"Conflicting attestations for {instance}: {previous.name}, {directory.name}")
            continue
        accepted[instance] = (directory, row, proof)
    collected, repositories = [], set()
    for instance in ordering:
        if instance not in accepted:
            continue
        directory, row, _ = accepted[instance]
        repo = row["repo"].lower()
        if repo in repositories:
            raise ValueError(f"Reviewed list includes two admitted issues from {row['repo']}")
        repositories.add(repo)
        collected.append(directory)
    return collected[:TARGET]


def freeze(destination, sources, prior_ledger, image_store=None):
    accepted = attested_rows(sources)
    prior = historical_usage(prior_ledger)
    if prior["tokens"] + prior["reserved_tokens"] >= GLOBAL_LIMIT:
        raise ValueError("Campaign budget already exhausted")
    destination.mkdir(parents=True, exist_ok=False)
    frozen_batches = []
    for offset in range(0, TARGET, MAX_RUNS):
        batch = destination / f"batch-{1 + offset // MAX_RUNS:02d}"
        public, private = batch / "public", batch / "private"
        (public / "snapshots").mkdir(parents=True)
        private.mkdir()
        items = accepted[offset:offset + MAX_RUNS]
        for row, _, _, snapshot in items:
            shutil.copytree(snapshot, public / "snapshots" / row["instance_id"])
        write_json(public / "tasks.json", {
            "schema": 1, "purpose": "formal50-A", "tasks": [item[0] for item in items],
        })
        write_json(private / "attestations.json", [item[2] for item in items])
        write_jsonl([item[1] for item in items], private / "cases.jsonl")
        load_public(public)
        frozen_batches.append(batch_record(batch))
    write_json(destination / FROZEN, {
        "target": TARGET, "gateway": "deepseek", "prior_ledger": str(prior_ledger),
        "prior": prior, "batches": frozen_batches, "orchestration": orchestration_hashes(),
        "image_store": str(image_store) if image_store is not None else None,
    })


def batch_record(batch):
    private = batch / "private"
    return {
        "name": batch.name, "protocol": json.loads(json.dumps(protocol(batch / "public"))),
        "attestations": file_sha256(private / "attestations.json"),
        "cases": file_sha256(private / "cases.jsonl"),
    }


def checked_campaign(destination):
    manifest = read_json(destination / FROZEN)
    expected = [f"batch-{number:02d}" for number in range(1, TARGET // MAX_RUNS + 1)]
    if (manifest["target"] != TARGET or manifest["gateway"] != "deepseek"
            or [row["name"] for row in manifest["batches"]] != expected):
        raise ValueError("Invalid campaign manifest")
    if manifest.get("orchestration") != orchestration_hashes():
        raise ValueError("Frozen campaign orchestration changed")
    prior = Path(manifest["prior_ledger"])
    if historical_usage(prior) != manifest["prior"]:
        raise ValueError("Prior campaign ledger changed")
    batches = [destination / name for name in expected]
    for batch, frozen in zip(batches, manifest["batches"]):
        if batch_record(batch) != frozen or len(load_public(batch / "public")) != MAX_RUNS:
            raise ValueError(f"Frozen input or product code changed: {batch.name}")
    attested_rows(batches)
    return list(zip(batches, manifest["batches"])), prior


def run_module(module, args, log):
    with log.open("ab") as output:
        subprocess.run([sys.executable, "-X", "utf8", "-u", "-m", module, *map(str, args)],
                       cwd=ROOT, stdout=output, stderr=subprocess.STDOUT, check=True)


def run_all(destination):
    batches, prior = checked_campaign(destination)
    image_store = read_json(destination / FROZEN)["image_store"]
    gate = destination / "active.lock"
    with gate.open("x", encoding="utf-8") as lock:
        lock.write("Formal50 process owns this campaign. Do not start a second runner.\n")
    try:
        for batch, checked_record in batches:
            if batch_record(batch) != checked_record:
                raise ValueError(f"Batch changed before execution: {batch.name}")
            public, private, runs = batch / "public", batch / "private", batch / "runs"
            rows = load_public(public)
            markers = [private / f"{row['instance_id']}.score.json" for row in rows]
            if not (batch / "complete.json").is_file():
                if image_store:
                    for identity in dict.fromkeys(row["image_id"] for row in rows):
                        restore_image(Path(image_store), identity)
                print(f"{batch.name}: product run, then independent scoring", flush=True)
                run_module("benchmark.product_runner", (
                    public, runs, "--live", "--gateway", "deepseek", "--limit", MAX_RUNS,
                    "--prior-ledger", prior,
                ), batch / "live.log")
                run_module("benchmark.evaluator", ("score", public, private, "--runs", runs), batch / "score.log")
                if not all(marker.is_file() for marker in markers):
                    raise RuntimeError(f"Independent scores missing: {batch.name}")
                write_json(batch / "complete.json", {
                    "ledger": file_sha256(runs / "batch.sqlite3"),
                    "scores": {marker.name: file_sha256(marker) for marker in markers},
                })
            completion = read_json(batch / "complete.json")
            prior = runs / "batch.sqlite3"
            if (completion["ledger"] != file_sha256(prior)
                    or completion["scores"] != {marker.name: file_sha256(marker) for marker in markers}):
                raise ValueError(f"Completed batch evidence changed: {batch.name}")
        report = destination / "report_zh.md"
        with report.open("wb") as output:
            subprocess.run([sys.executable, "-X", "utf8", "-m", "benchmark.formal_metrics",
                            *(str(batch) for batch, _ in batches)],
                           cwd=ROOT, stdout=output, check=True)
        write_json(destination / "budget.json", {
            "campaign": usage_summary(prior),
            "batches": {batch.name: usage_summary(batch / "runs" / "batch.sqlite3")["batch"]
                        for batch, _ in batches},
        })
    finally:
        gate.unlink()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("collect", "freeze", "check", "run"))
    parser.add_argument("destination", type=Path)
    parser.add_argument("--sources", type=Path, help="JSON list of explicitly vetted intake directories")
    parser.add_argument("--prior-ledger", type=Path)
    parser.add_argument("--image-store", type=Path, help="Optional verified Docker image archives to restore by ID")
    parser.add_argument("--intake-root", type=Path)
    parser.add_argument("--reviewed-order", type=Path, help="JSON list of reviewed instance IDs in cohort order")
    args = parser.parse_args()
    destination = args.destination.resolve()
    if args.action == "collect":
        if args.intake_root is None or args.reviewed_order is None:
            parser.error("collect needs --intake-root and --reviewed-order")
        sources = collect_sources(args.intake_root.resolve(), read_json(args.reviewed_order))
        print(json.dumps({"admitted": len(sources), "target": TARGET, "model_requests": 0}))
        if len(sources) != TARGET:
            sys.exit(3)
        if destination.exists():
            raise FileExistsError(destination)
        write_json(destination, [str(path) for path in sources])
    elif args.action == "freeze":
        if args.sources is None or args.prior_ledger is None:
            parser.error("freeze needs --sources and --prior-ledger")
        freeze(destination, [Path(path).resolve() for path in read_json(args.sources)], args.prior_ledger.resolve(),
               args.image_store.resolve() if args.image_store else None)
    elif args.action == "check":
        batches, _ = checked_campaign(destination)
        print(json.dumps({"frozen_cases": TARGET, "batches": len(batches), "model_requests": 0}))
    else:
        run_all(destination)


if __name__ == "__main__":
    main()
