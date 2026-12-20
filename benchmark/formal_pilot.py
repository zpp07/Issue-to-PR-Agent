"""Admit a small, fresh A-arm cohort using reference evidence before model runs."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from benchmark.evaluator import public_issue, run_tests
from benchmark.p0_meter import MAX_RUNS
from benchmark.product_runner import (
    LIMITS, isolated_git, make_base, public_preparation, snapshot_digest, validate_public_test_paths,
    verify_image, write_json,
)
from benchmark.protocol import canonical_hash, file_sha256
from benchmark.real_cases import read_jsonl, write_jsonl
from benchmark.real_snapshot import extract_archive, snapshot_directory
from benchmark.real_verify import _apply
from core.candidate import candidate, git_run
from core.sandbox import DockerSandbox
from core.verification import verify_public

# Frozen shortlist ordered before model execution, alternating repositories.
# Public modules come from the Issue's affected component, not hidden selectors.
DVC = "issue-to-pr-dvc:p0-nightly-compatible"
DVC_FUNCTIONAL = "issue-to-pr-dvc:formal-functional"
PYDANTIC = "issue-to-pr-pydantic:p0-nightly"
HYDRA = "issue-to-pr-hydra:phase45"
SHORTLIST = (
    ("iterative__dvc-4166", DVC, "tests/unit/test_ignore.py"),
    ("pydantic__pydantic-9066", PYDANTIC, "tests/test_json_schema.py::test_ipv4address_type"),
    ("iterative__dvc-4125", DVC_FUNCTIONAL, "tests/unit/test_ignore.py"),
    ("facebookresearch__hydra-1551", HYDRA, "tests/defaults_list/test_defaults_list.py"),
    ("pydantic__pydantic-8793", PYDANTIC, "tests/test_json_schema.py"),
)


def admit(root, cache, target, only=None, cohort=None):
    public, private = root / "public", root / "private"
    public.mkdir(parents=True, exist_ok=False)
    private.mkdir()
    cases = {case.instance_id: case for case in read_jsonl(cache / "swegym_lite.jsonl")}
    shortlist = [item for item in SHORTLIST if only is None or item[0] == only] if cohort is None else cohort
    if cohort is not None:
        repos = {cases[name].repo for name, _, _ in cohort}
        if len(cohort) != target or len(repos) != target:
            raise ValueError("Formal cohort requires exactly one case per distinct repository")
    write_json(root / "shortlist.json", {"arm": "A", "target": target, "selected_in_order": shortlist})
    write_jsonl([cases[name] for name, _, _ in shortlist], private / "cases.jsonl")
    history, rows, attestations = [], [], []
    isolated_git()
    for name, image, selection in shortlist:
        case = cases[name]
        snapshot = public / "snapshots" / name
        record = {"id": name, "ready": False}
        try:
            archive = snapshot_directory(cache, case).with_suffix(".zip")
            extract_archive(archive, snapshot)
            digest = snapshot_digest(snapshot)
            public_paths = [selection] if isinstance(selection, str) else selection
            validate_public_test_paths(public_paths, snapshot)
            image_id = verify_image(image, DockerSandbox(image, limits=LIMITS, probe_timeout=30))
            sandbox = DockerSandbox(image_id, limits=LIMITS, probe_timeout=30)
            issue = public_issue(case)
            row = {"instance_id": name, "repo": case.repo, "base_commit": case.base_commit,
                   "issue": issue, "snapshot_sha256": digest, "image_id": image_id,
                   "public_test_paths": public_paths}
            with TemporaryDirectory(dir=private, prefix="ref-") as temp:
                repo = Path(temp) / "repo"
                make_base(snapshot, repo)
                base = git_run(repo, ["rev-parse", "HEAD"]).stdout.strip()
                _apply(repo, case.gold_patch)
                patch = candidate(repo, base)
                code, output, evidence = verify_public(
                    repo, public_paths, sandbox, base_commit=base, expected_tree=patch.tree,
                    preparation=public_preparation(row), timeout=180,
                )
            reference = {"exit_code": code, "output": output, "verification": evidence}
            write_json(private / f"{name}.reference-public.json", reference)
            if code != 0:
                raise ValueError(f"Reference production patch failed unchanged public verification (exit {code})")
            baseline = run_tests(case, snapshot, private, sandbox,
                                 evidence_path=private / f"{name}.baseline.json")
            gold = run_tests(case, snapshot, private, sandbox, case.gold_patch,
                             evidence_path=private / f"{name}.gold.json",
                             pass_targets=baseline.get("pass_targets"))
            if not (baseline.get("baseline_failure_observed") and baseline.get("pass_to_pass")
                    and gold.get("resolved")):
                raise ValueError(f"Reference oracle did not reproduce: {baseline['outcome']}, {gold['outcome']}")
            python = sandbox.run(snapshot, ["python", "--version"], read_only_workspace=True, timeout=30)
            if python.exit_code:
                raise ValueError("Could not determine Python version")
            attestations.append({"id": name, "source": case.source, "repo": case.repo,
                                 "upstream_base": case.base_commit, "archive_sha256": file_sha256(archive),
                                 "snapshot_sha256": digest, "image_id": image_id, "python": python.output.strip(),
                                 "public_issue_sha256": canonical_hash(issue),
                                 "private_case_sha256": canonical_hash(case.to_dict()),
                                 "public_test_paths": public_paths, "reference_public": reference,
                                 "baseline": baseline, "gold": gold})
            rows.append(row)
            record["ready"] = True
        except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
            record["error"] = f"{type(exc).__name__}: {exc}"
        history.append(record)
        write_json(root / "intake.json", history)
        print(record, flush=True)
        if len(rows) >= target:
            break
    if cohort is not None and len(rows) != target:
        raise RuntimeError("Formal cohort did not fully qualify; see intake.json")
    if not rows:
        raise RuntimeError("No eligible formal pilot cases; see intake.json")
    write_json(private / "attestations.json", attestations)
    write_json(public / "tasks.json", {"schema": 1, "purpose": "fresh-formal-A-pilot", "tasks": rows})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--cache", type=Path, default=Path(".local/real_benchmark"))
    parser.add_argument("--target", type=int, choices=range(1, MAX_RUNS + 1), default=3)
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--only", choices=[item[0] for item in SHORTLIST])
    selection.add_argument("--cohort", type=Path,
                           help="JSON rows of [instance_id, image, public_selector_or_list]")
    args = parser.parse_args()
    cohort = json.loads(args.cohort.read_text(encoding="utf-8")) if args.cohort else None
    admit(args.output.resolve(), args.cache.resolve(), args.target, args.only, cohort)


if __name__ == "__main__":
    main()
