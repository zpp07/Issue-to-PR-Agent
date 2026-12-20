"""Prepare public P0 inputs and score frozen patches in fresh Docker workspaces."""
from __future__ import annotations

import argparse
from dataclasses import asdict
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory
from time import monotonic

from benchmark.product_runner import LIMITS, load_public, snapshot_digest, verify_image, write_json
from benchmark.protocol import canonical_hash, file_sha256
from benchmark.real_cases import is_test_path, read_jsonl
from benchmark.real_run import load_manifest
from benchmark.real_snapshot import extract_archive, snapshot_directory
from benchmark.real_verify import (
    _apply, _prepare_fixture_bridge, _pytest_command_for_targets,
    _selected_pass_targets, expected_pytest_failure,
)
from core.sandbox import DockerSandbox, DockerUnavailable

DATA = Path(__file__).parent / "real"
PASS_SAMPLE = 5
HARNESS_NAMES = {"conftest.py", "pytest.ini", "pyproject.toml", "setup.cfg", "setup.py",
                 "tox.ini", "sitecustomize.py", "usercustomize.py"}
TEST_EDIT_POLICY = "new-public-test-modules-v1"
ISSUE_URL = re.compile(r"https?://[^\s<>\])]+", re.IGNORECASE)
PASSED = re.compile(r"^(?:=+ )?[1-9]\d* passed(?:, [^\r\n]+)? in \d+(?:\.\d+)?s(?: \(\d+:\d{2}:\d{2}\))?(?: =+)?$", re.MULTILINE)


def selected():
    return load_manifest(DATA / "verified_manifest.json", DATA / "selected.jsonl")


def public_issue(case):
    # Prevent navigation to later discussions and solution links. Preserve
    # wording and code examples. A human must still check chronology/content.
    return ISSUE_URL.sub("[external URL withheld]", case.issue)


def diff_paths(snapshot, patch):
    environment = dict(os.environ, GIT_CEILING_DIRECTORIES=str(snapshot.resolve().parent))
    result = subprocess.run(
        ["git", "apply", "--numstat", "-z", "--no-index", "-"], cwd=snapshot,
        input=patch.encode("utf-8"), capture_output=True, check=False, timeout=30, env=environment,
    )
    if result.returncode:
        raise ValueError(result.stderr.decode("utf-8", "replace").strip())
    paths = set()
    for entry in result.stdout.rstrip(b"\0").split(b"\0"):
        fields = entry.decode("utf-8").split("\t", 2)
        if len(fields) != 3 or not fields[2] or any(
            part in {"", ".", "..", ".git"} or ":" in part or "\\" in part
            for part in fields[2].lower().split("/")
        ):
            raise ValueError("Unsupported or unsafe Git diff path")
        paths.add(fields[2])
    return paths


def protected_changes(snapshot, paths, hidden_paths, selectors):
    protected = {path.casefold() for path in hidden_paths}
    protected.update(target.split("::", 1)[0].casefold() for target in selectors)
    blocked = []
    for path in sorted(paths):
        key = path.casefold()
        name = Path(key).name
        if (key in protected or name in HARNESS_NAMES or key.startswith("build_helpers/")
                or (is_test_path(path) and (
                    (snapshot / path).exists()
                    or not (name.endswith(".py") and (name.startswith("test_") or name.endswith("_test.py")))
                ))):
            blocked.append(path)
    return blocked


def run_tests(case, snapshot, scratch, sandbox, patch=None, evidence_path=None,
              pass_targets=None):
    with TemporaryDirectory(dir=scratch, prefix="p0-eval-") as directory:
        workspace = Path(directory) / "workspace"
        shutil.copytree(snapshot, workspace)
        if patch:
            try:
                _apply(workspace, patch)
                snapshot_digest(workspace)  # reject unexpected links or Git metadata
            except (RuntimeError, ValueError) as exc:
                return {"outcome": "candidate_apply_failed", "resolved": False,
                        "error": str(exc), "tests": {}}
        records = {}

        def run(name, argv, *, read_only=True):
            start = monotonic()
            try:
                result = sandbox.run(workspace, argv, read_only_workspace=read_only, timeout=300)
            except DockerUnavailable as exc:
                records[name] = {"argv": argv, "error": str(exc), "seconds": monotonic()-start}
                if evidence_path:
                    write_json(evidence_path, records)
                raise
            records[name] = {**asdict(result), "argv": argv, "seconds": monotonic()-start}
            if evidence_path:
                write_json(evidence_path, records)
            return result

        if case.repo == "facebookresearch/hydra":
            source_files = {path.relative_to(workspace): file_sha256(path)
                            for path in workspace.rglob("*") if path.is_file()}
            prepared = run("prepare", ["python", "setup.py", "antlr"], read_only=False)
            if prepared.exit_code:
                return {"outcome": "environment_failed", "tests": records}
            try:
                snapshot_digest(workspace)
                prepared_files = {path.relative_to(workspace): file_sha256(path)
                                  for path in workspace.rglob("*") if path.is_file()}
                unchanged = all(prepared_files.get(path) == digest for path, digest in source_files.items())
                generated = set(prepared_files) - set(source_files)
                confined = all(path.as_posix().startswith("hydra/grammar/gen/") for path in generated)
            except (OSError, ValueError):
                unchanged = confined = False
            if not unchanged or not confined:
                return {"outcome": "preparation_integrity_failed", "tests": records}
        # Hidden tests become available only after the writable preparation
        # container exits. Both scoring commands mount the result read-only.
        _apply(workspace, case.test_patch)
        _prepare_fixture_bridge(case, workspace)
        passes = pass_targets if pass_targets is not None else _selected_pass_targets(case, workspace, PASS_SAMPLE)
        if not passes or not case.fail_to_pass:
            return {"outcome": "missing_test_targets", "tests": records}
        fail = run("fail_to_pass", _pytest_command_for_targets(case, list(case.fail_to_pass)))
        regress = run("pass_to_pass", _pytest_command_for_targets(case, passes))
        fixed = fail.exit_code == 0 and bool(PASSED.search(fail.output))
        preserved = regress.exit_code == 0 and bool(PASSED.search(regress.output))
        invalid = [result.exit_code for result in (fail, regress) if result.exit_code not in (0, 1)]
        return {
            "outcome": ("environment_or_collection_failed" if invalid else
                        "resolved" if fixed and preserved else "tests_failed"),
            "baseline_failure_observed": expected_pytest_failure(fail),
            "resolved": fixed and preserved,
            "fail_to_pass": fixed,
            "pass_to_pass": preserved,
            "pass_targets": passes,
            "tests": records,
        }


def prepare(bundle, private, cache, limit=6):
    if (bundle == private or bundle in private.parents or private in bundle.parents):
        raise ValueError("Public and private output directories must be disjoint")
    for directory in (bundle, private):
        directory.mkdir(parents=True, exist_ok=False)
    rows, attestations = [], []
    for case, image in selected()[:limit]:
        source = snapshot_directory(cache, case)
        archive = source.with_suffix(".zip")
        snapshot = bundle / "snapshots" / case.instance_id
        extract_archive(archive, snapshot)
        digest = snapshot_digest(snapshot)
        image_id = verify_image(image, DockerSandbox(image, limits=LIMITS))
        sandbox = DockerSandbox(image_id, limits=LIMITS)
        python = sandbox.run(snapshot, ["python", "--version"], read_only_workspace=True)
        if python.exit_code:
            raise DockerUnavailable(f"Could not identify Python for {case.instance_id}")
        baseline = run_tests(case, snapshot, private, sandbox,
                             evidence_path=private / f"{case.instance_id}.baseline.json")
        gold = run_tests(case, snapshot, private, sandbox, case.gold_patch,
                         evidence_path=private / f"{case.instance_id}.gold.json",
                         pass_targets=baseline.get("pass_targets"))
        attestation = {"id": case.instance_id, "source": case.source, "repo": case.repo,
                       "upstream_base": case.base_commit, "snapshot_sha256": digest,
                       "archive_sha256": file_sha256(archive), "image_id": image_id,
                       "python": python.output.strip(), "public_issue_sha256": canonical_hash(public_issue(case)),
                       "private_case_sha256": canonical_hash(case.to_dict()),
                       "baseline": baseline, "gold": gold}
        attestations.append(attestation)
        write_json(private / "attestations.json", attestations)
        if not (baseline.get("baseline_failure_observed") and baseline.get("pass_to_pass")
                and gold.get("resolved")):
            raise RuntimeError(f"Baseline/gold gate failed: {case.instance_id}")
        rows.append({"instance_id": case.instance_id, "repo": case.repo, "base_commit": case.base_commit,
                     "issue": public_issue(case), "snapshot_sha256": digest, "image_id": image_id})
    write_json(bundle / "tasks.json", {"schema": 1, "tasks": rows})


def retrieval_metrics(trace_path, gold, paths):
    searches = []
    reads = set()
    for line in trace_path.read_text(encoding="utf-8").splitlines():
        event = json.loads(line)
        if event.get("status") != "ok":
            continue
        if event["action"] == "search_code" and "retrieved_paths" in event:
            searches.append(event["retrieved_paths"])
        if event["action"] in {"read_file", "read_symbol"}:
            path = event.get("args", {}).get("path")
            if isinstance(path, str):
                reads.add(path.replace(chr(92), "/"))
    result = {"edited_gold_file_overlap": sorted(set(paths) & gold),
              "agent_read_gold_file": sorted(reads & gold)}
    if not gold:
        return result
    for k in (5, 10):
        result[f"first_search_recall_at_{k}"] = len(gold.intersection(
            searches[0][:k] if searches else [])) / len(gold)
        result[f"any_search_recall_at_{k}"] = len(gold.intersection(
            path for search in searches for path in search[:k])) / len(gold)
    return result


def score(bundle, runs, private):
    attestations = {row["id"]: row for row in json.loads(
        (private / "attestations.json").read_text(encoding="utf-8"))}
    catalog = private / "cases.jsonl"
    cases = {case.instance_id: case for case in (
        read_jsonl(catalog) if catalog.is_file() else (case for case, _ in selected())
    )}
    for row in load_public(bundle):
        instance = row["instance_id"]
        directory = runs / instance
        result_path = directory / "result.json"
        if not result_path.is_file():
            continue
        case = cases[instance]
        attestation = attestations[instance]
        if (attestation["private_case_sha256"] != canonical_hash(case.to_dict())
                or attestation["snapshot_sha256"] != row["snapshot_sha256"]
                or attestation["public_issue_sha256"] != canonical_hash(row["issue"])
                or attestation["image_id"] != row["image_id"]
                or ("public_test_paths" in row and (
                    attestation.get("public_test_paths") != row["public_test_paths"]
                    or attestation.get("reference_public", {}).get("exit_code") != 0
                ))
                or not attestation["baseline"].get("baseline_failure_observed")
                or not attestation["baseline"].get("pass_to_pass")
                or not attestation["gold"].get("resolved")):
            raise ValueError(f"Evaluator protocol drift: {instance}")
        result = json.loads(result_path.read_text(encoding="utf-8"))
        diff = directory / "diff"
        record = {"instance_id": instance, "protocol": result["protocol"],
                  "private_attestation_sha256": canonical_hash(attestation),
                  "candidate_sha256": result.get("diff_sha256"), "resolved": False,
                  "workflow_status": result.get("workflow_status"),
                  "public_test_exit_code": result.get("public_test_exit_code"),
                  "test_edit_policy": TEST_EDIT_POLICY}
        if result["outcome"] == "integrity_failed":
            raise RuntimeError(f"Candidate integrity violation: {instance}")
        if not diff.is_file() or not diff.stat().st_size:
            record["outcome"] = "no_candidate"
        else:
            if file_sha256(diff) != result["diff_sha256"]:
                raise ValueError(f"Candidate diff changed: {instance}")
            patch = diff.read_bytes().decode("utf-8")
            snapshot = bundle / "snapshots" / instance
            try:
                paths = diff_paths(snapshot, patch)
            except ValueError as exc:
                record.update(outcome="candidate_apply_failed", error=str(exc))
                paths = None
            if paths is not None and paths != set(result["candidate_paths"]):
                raise ValueError(f"Candidate path inventory differs from Git diff: {instance}")
            if paths is not None:
                pass_targets = attestation["baseline"]["pass_targets"]
                blocked = protected_changes(
                    snapshot, paths, diff_paths(snapshot, case.test_patch), [*case.fail_to_pass, *pass_targets],
                )
                if blocked:
                    record.update(outcome="candidate_touches_test_harness", protected_paths=blocked)
            if paths is not None and "outcome" not in record:
                sandbox = DockerSandbox(row["image_id"], limits=LIMITS)
                record.update(run_tests(case, snapshot, private, sandbox, patch,
                                        pass_targets=pass_targets))
            if paths is not None:
                record.update(retrieval_metrics(directory / "trace.jsonl", set(case.production_files), paths))
        write_json(private / f"{instance}.score.json", record)
        print(json.dumps({key: value for key, value in record.items() if key != "tests"}))
        if record["outcome"] == "preparation_integrity_failed":
            raise RuntimeError(f"Independent preparation changed the inputs: {instance}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("prepare", "score"))
    parser.add_argument("bundle", type=Path)
    parser.add_argument("private", type=Path)
    parser.add_argument("--cache", type=Path, default=Path(".local/real_benchmark"))
    parser.add_argument("--runs", type=Path)
    parser.add_argument("--limit", type=int, choices=range(1, 7), default=6)
    args = parser.parse_args()
    if args.action == "prepare":
        prepare(args.bundle.resolve(), args.private.resolve(), args.cache.resolve(), args.limit)
    elif args.runs is None:
        parser.error("score requires --runs")
    else:
        score(args.bundle.resolve(), args.runs.resolve(), args.private.resolve())


if __name__ == "__main__":
    main()
