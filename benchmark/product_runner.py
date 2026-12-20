"""Run Phase 1 through the product, using an answer-free, frozen input bundle."""
from __future__ import annotations

import argparse
from dataclasses import asdict
from contextlib import closing
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic

from benchmark.p0_meter import (
    BatchStopped, GLOBAL_LIMIT, Ledger, MAX_RUNS, MeteredClient, PRICES, RUN_LIMIT, summarize_calls,
)
from benchmark.protocol import canonical_hash, file_sha256, sha256_bytes
from core.audit import TaskStore
from core.candidate import candidate, git_run, plan_paths
from core.client import make_client
from core.sandbox import DockerLimits, DockerSandbox, DockerUnavailable
from core.verification import PublicPreparation, verify_public
from core.workflow import IssueToPRWorkflow
from issue_to_pr import IssueToPRService, PlanningUnavailable

ROOT = Path(__file__).resolve().parents[1]
MODEL = "deepseek-flash"
LIMITS = DockerLimits(cpus=2.0, memory="2g", pids=256, timeout=300)
DOCKER_PROBE_TIMEOUT = 30
PUBLIC_TEST_TIMEOUT = 180
# Deliberately larger than the Flash input context plus maximum output.
INTERRUPTED_CALL_RESERVE = 2_000_000
PUBLIC_FIELDS = {"instance_id", "repo", "base_commit", "issue", "snapshot_sha256", "image_id"}
IDENTITY = re.compile(r"[\w.-]+__[\w.-]+-\d+", re.ASCII)
# Existing public tests for the component named in the issue. These do not
# select, replace, or expose the evaluator's frozen hidden selectors.
CALIBRATION_PUBLIC_PATHS = {
    "facebookresearch__hydra-1791": ("tests/defaults_list/test_defaults_list.py",),
    "iterative__dvc-4185": ("tests/unit/dependency/test_params.py",),
    "pydantic__pydantic-8977": ("tests/test_validate_call.py",),
}


def write_json(path, value):
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temp.replace(path)


def snapshot_digest(root, *, worktree=False):
    if not root.is_dir() or root.is_symlink():
        raise ValueError(f"Missing or unsafe snapshot: {root}")
    files = []
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root)
        if worktree and relative.as_posix() == ".git" and path.is_file():
            continue
        if path.is_symlink() or any(part.lower() == ".git" for part in relative.parts):
            raise ValueError(f"Unexpected symlink or Git metadata: {relative}")
        if path.is_file():
            files.append((relative.as_posix(), file_sha256(path)))
    if not files:
        raise ValueError("Empty snapshot")
    return canonical_hash(files)


def verify_image(image, sandbox):
    sandbox.require_available()
    try:
        return subprocess.run(
            [sandbox.docker_binary, "image", "inspect", "--format", "{{.Id}}", image],
            capture_output=True, text=True, timeout=DOCKER_PROBE_TIMEOUT, check=True,
        ).stdout.strip()
    except subprocess.SubprocessError as exc:
        raise DockerUnavailable(f"Required local image missing: {image}") from exc


def make_base(snapshot, destination):
    shutil.copytree(snapshot, destination)
    # No upstream history, remotes or evaluator Git objects.
    git_run(destination, ["init", "--template="])
    git_run(destination, ["config", "core.longpaths", "true"])
    git_run(destination, ["config", "core.autocrlf", "false"])
    git_run(destination, ["config", "core.hooksPath", ".git/hooks"])
    # A synthetic benchmark commit must round-trip the archive bytes even
    # when upstream requests platform-specific checkout line endings.
    attributes = destination / ".git/info/attributes"
    attributes.parent.mkdir(parents=True, exist_ok=True)
    attributes.write_bytes(b"* -text !eol\n")
    git_run(destination, ["add", "--force", "--all", "--", "."], timeout=120)
    git_run(destination, ["-c", "user.name=Benchmark", "-c", "user.email=benchmark@invalid",
                          "-c", "commit.gpgsign=false", "commit", "-m", "Frozen public snapshot"], timeout=120)


def isolated_git():
    # Repository attributes must not select developer-specific Git filters or hooks.
    for key in list(os.environ):
        if key.startswith("GIT_"):
            del os.environ[key]
    os.environ["GIT_CONFIG_NOSYSTEM"] = "1"
    os.environ["GIT_CONFIG_GLOBAL"] = os.devnull


def public_preparation(row):
    if row.get("repo") == "facebookresearch/hydra":
        return PublicPreparation(("python", "setup.py", "antlr"), "hydra/grammar/gen")
    return None


def public_test_paths(row):
    return list(row.get("public_test_paths", CALIBRATION_PUBLIC_PATHS.get(row["instance_id"], ())))


def public_test_file(selector):
    return selector.split("::", 1)[0]


def validate_public_test_paths(paths, snapshot):
    if not isinstance(paths, list) or not paths or not all(
        isinstance(path, str) and re.fullmatch(r"[\w./-]+\.py(?:::[\w]+)?", path)
        and not path.startswith("-")
        and not any(part.lower() in {"", ".", "..", ".git"} for part in public_test_file(path).split("/"))
        and (snapshot / public_test_file(path)).is_file()
        for path in paths
    ) or len(paths) != len(set(paths)):
        raise ValueError("Invalid public test paths in runner task")


def formal_issue(row):
    issue = row["issue"]
    if "public_test_paths" not in row:
        return issue
    fixed = "、".join(row["public_test_paths"])
    return (issue + "\n\n评测约束：保留已有测试和测试配置。"
            f"工作台对候选运行固定公开测试：{fixed}。"
            "先找与问题描述直接相关的断言，不要把固定测试通过等同于复现已修复。"
            "若缺少直接覆盖，请在允许范围内计划独立回归测试文件；候选新增的常规 Python 测试模块也会执行。"
            "明确区分实测、静态推断和未经验证的行为。")


def preflight(bundle, output, rows, digest, *, diagnostic=False):
    """Validate the product's public baseline without a model or private data."""
    evidence = []
    for row in rows:
        instance = row["instance_id"]
        check = {"instance_id": instance, "protocol": digest, "ready": False}
        try:
            with TemporaryDirectory(dir=output, prefix="preflight-") as name:
                scratch = Path(name)
                sandbox = DockerSandbox(row["image_id"], limits=LIMITS, probe_timeout=DOCKER_PROBE_TIMEOUT)
                if verify_image(row["image_id"], sandbox) != row["image_id"]:
                    raise BatchStopped("Docker image identity drift")
                snapshot = bundle / "snapshots" / instance
                make_base(snapshot, scratch / "base")
                store = TaskStore(scratch / "tasks.sqlite3")
                workflow = IssueToPRWorkflow(store, scratch / "worktrees", checkout_timeout=120)
                context = workflow.create_task(scratch / "base", row["issue"])
                if snapshot_digest(context.workspace, worktree=True) != row["snapshot_sha256"]:
                    raise ValueError("Worktree bytes differ from frozen archive")
                probe = sandbox.run(context.workspace, ["python", "--version"], read_only_workspace=True)
                if probe.exit_code != 0:
                    raise DockerUnavailable(f"Sandbox Python probe failed: {probe.output}")
                patch = candidate(context.workspace, context.base_commit)
                test_paths = public_test_paths(row)
                if any(not (context.workspace / public_test_file(path)).is_file() for path in test_paths):
                    raise ValueError("Configured public calibration test is absent from the base")
                code, report, verification = verify_public(
                    context.workspace, test_paths, sandbox, base_commit=context.base_commit, expected_tree=patch.tree,
                    timeout=PUBLIC_TEST_TIMEOUT, preparation=public_preparation(row),
                )
                intact = verification.get("snapshot_unchanged") is True
                check.update(ready=intact and (code == 0 or diagnostic), public_tests_passed=code == 0,
                             exit_code=code, report=report, verification=verification)
        except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
            check["error"] = f"{type(exc).__name__}: {exc}"
        evidence.append(check)
        write_json(output / "preflight.json", evidence)
        print(json.dumps({key: check[key] for key in ("instance_id", "ready")}), flush=True)
    return all(check["ready"] for check in evidence)


def planned_target(plan, workspace, policy):
    """Only the approved public plan and this task's base files determine scope."""
    files = plan["affected_files"]
    if not files:
        return None, "planner_no_valid_target"
    plan_paths(workspace, files)
    if any(not policy.evaluate(argv).allowed for argv in plan["allowed_commands"]):
        return None, "plan_requires_manual_command_approval"
    for path in files:
        relative = path.replace(chr(92), "/")
        if (workspace / relative).is_file():
            return relative, "plan_paths_and_argv_checked"
    return None, "planner_no_valid_target"


def run_product(row, snapshot, directory, ledger, client, sandbox, protocol, *, pricing=PRICES):
    instance = row["instance_id"]
    directory.mkdir(parents=True)
    store = TaskStore(directory / "task.sqlite3")
    workflow = IssueToPRWorkflow(store, directory / "worktrees", checkout_timeout=120)
    metered = MeteredClient(client, ledger, instance)
    context = None
    target = None
    result = {}
    start = monotonic()
    with (directory / "trace.jsonl").open("x", encoding="utf-8") as trace:
        counters = {"rejected_tool_calls": 0, "successful_mutations": 0, "search_calls": 0}
        exits = []

        def record(event):
            counters["rejected_tool_calls"] += event.get("status") in {"blocked", "rejected"}
            counters["successful_mutations"] += event.get("mutation_applied") is True
            counters["search_calls"] += event.get("action") == "search_code"
            if event.get("action") == "agent_exit":
                exits.append({"phase": event["phase"], "reason": event.get("exit_reason")})
            trace.write(json.dumps(event, ensure_ascii=False) + "\n")
            trace.flush()

        prep = public_preparation(row)
        test_paths = public_test_paths(row)
        profile = None
        if prep or test_paths:
            def profile(_repo_path):
                return {"sandbox": sandbox, "test_paths": test_paths, "pythonpath": (".",),
                        "load_conftest": True, "preparation": prep,
                        "include_new_test_modules": "public_test_paths" in row}

        service = IssueToPRService(workflow, metered, model=MODEL, sandbox=sandbox, trace=record,
                                   public_verification_timeout=PUBLIC_TEST_TIMEOUT,
                                   verification_profile=profile)
        try:
            base = directory / "base"
            make_base(snapshot, base)
            context = workflow.create_task(base, formal_issue(row))
            if snapshot_digest(context.workspace, worktree=True) != row["snapshot_sha256"]:
                result["outcome"] = "integrity_failed"
                raise RuntimeError("Worktree bytes differ from frozen archive")
            # These are exactly the two operations of create_and_plan. Keep the
            # task id even if plan_existing raises, for failure evidence.
            plan, plan_hash = service.plan_existing(context.task_id)
            target, reason = planned_target(plan, context.workspace, workflow.policy)
            workflow.approve_plan(context.task_id, plan_hash, "p0-deterministic-policy",
                                  "approved" if target else "rejected", reason)
            if target:
                store.claim_execution(context.task_id)
                service.execute_after_plan_approval(context.task_id, target)
                result["outcome"] = store.task(context.task_id)["status"]
            else:
                result["outcome"] = reason
        except (DockerUnavailable, OSError, subprocess.SubprocessError) as exc:
            stderr = getattr(exc, "stderr", None)
            result.update(outcome="environment_failed", error=str(exc))
            if isinstance(stderr, str) and stderr.strip():
                result["error_stderr"] = stderr.strip()
        except (ValueError, PlanningUnavailable) as exc:
            result.update(outcome="agent_failed", error=str(exc))
        except Exception as exc:
            result.setdefault("outcome", "execution_error")
            result["error"] = f"{type(exc).__name__}: {exc}"
        if context:
            status = store.task(context.task_id)["status"]
            if status == "executing":
                store.transition_status(context.task_id, "executing", "execution_failed")
                store.event(context.task_id, "execution_failed", {"outcome": result["outcome"]})
            status = store.task(context.task_id)["status"]
            result.update(task_id=context.task_id, workflow_status=status,
                          workflow_base_commit=context.base_commit, target=target)
            events = store.events(context.task_id)
            for kind in ("plan", "diff", "test_report", "review_report", "diff_review"):
                try:
                    artifact = store.latest_artifact(context.task_id, kind)
                except KeyError:
                    continue
                (directory / kind).write_bytes(artifact["content"].encode("utf-8"))
                result[f"{kind}_sha256"] = artifact["sha256"]
                if kind == "review_report":
                    report = json.loads(artifact["content"])
                    result["reviewer_passed"] = report.get("passed")
                    result["public_test_exit_code"] = report.get("tests_exit_code")
                    result["review_rounds"] = report.get("rounds")
                    verification = report.get("public_verification", {})
                    if verification.get("snapshot_unchanged") is False:
                        result["outcome"] = "integrity_failed"
            if "diff_sha256" in result:
                patch = candidate(context.workspace, context.base_commit)
                if file_sha256(directory / "diff") != result["diff_sha256"] or patch.diff != (
                    directory / "diff"
                ).read_bytes().decode("utf-8"):
                    result["outcome"] = "integrity_failed"
                result["candidate_tree"] = patch.tree
                result["candidate_paths"] = list(patch.paths)
            if any(event["event_type"] == "validation_failed"
                   and json.loads(event["payload"])["reason"] in {"outside_approved_plan", "candidate_changed"}
                   for event in events):
                result["outcome"] = "integrity_failed"
            write_json(directory / "events.json", events)
    calls = ledger.calls(instance)
    usage = summarize_calls(calls, pricing=pricing)
    if result["outcome"] != "integrity_failed":
        if metered.failure:
            result["outcome"] = metered.failure
        elif (any(exit["reason"] == "max_tokens" for exit in exits)
              or usage["known_tokens"] >= RUN_LIMIT) and result["outcome"] != "awaiting_diff_approval":
            result["outcome"] = "budget_exhausted"
    result.update(instance_id=instance, upstream_base_commit=row["base_commit"],
                  image_id=row["image_id"], protocol=protocol, usage=usage,
                  trace_counts=counters, agent_exits=exits, wall_seconds=monotonic()-start)
    write_json(directory / "calls.json", calls)
    write_json(directory / "result.json", result)
    return result


def load_public(bundle):
    data = json.loads((bundle / "tasks.json").read_text(encoding="utf-8"))
    rows = data["tasks"]
    if not 1 <= len(rows) <= MAX_RUNS or data["schema"] != 1:
        raise ValueError(f"Expected a bundle of 1–{MAX_RUNS} tasks")
    seen = set()
    for row in rows:
        if set(row) - {"public_test_paths"} != PUBLIC_FIELDS or not IDENTITY.fullmatch(row["instance_id"]):
            raise ValueError("Unexpected or private data in runner task")
        if "public_test_paths" in row:
            validate_public_test_paths(row["public_test_paths"], bundle / "snapshots" / row["instance_id"])
        if row["instance_id"] in seen or not re.fullmatch(r"sha256:[a-f0-9]{64}", row["image_id"]):
            raise ValueError("Duplicate task or unpinned Docker image")
        seen.add(row["instance_id"])
        if snapshot_digest(bundle / "snapshots" / row["instance_id"]) != row["snapshot_sha256"]:
            raise ValueError("Public snapshot differs from frozen input")
    return rows


def protocol(bundle):
    files = ["issue_to_pr.py", "coder_reviewer.py", "benchmark/product_runner.py",
             "benchmark/p0_meter.py", "benchmark/evaluator.py", "benchmark/real_verify.py",
             "benchmark/formal_pilot.py", "benchmark/real_snapshot.py", "benchmark/real_cases.py",
             "benchmark/protocol.py"]
    files.extend(str(path.relative_to(ROOT)) for path in sorted((ROOT / "core").glob("*.py")))
    return {
        "arm": "A", "model": MODEL, "pricing": PRICES, "limits": asdict(LIMITS),
        "run_token_limit": RUN_LIMIT, "global_token_limit": GLOBAL_LIMIT,
        "docker_probe_timeout": DOCKER_PROBE_TIMEOUT, "public_test_timeout": PUBLIC_TEST_TIMEOUT,
        "max_runs": MAX_RUNS, "public_manifest": file_sha256(bundle / "tasks.json"),
        "calibration_public_paths": CALIBRATION_PUBLIC_PATHS,
        "code": {path: file_sha256(ROOT / path) for path in files},
        "head": git_run(ROOT, ["rev-parse", "HEAD"]).stdout.strip(),
    }


def _prior_budget(db):
    columns = {row[1] for row in db.execute("PRAGMA table_info(prior_budget)")}
    if not columns:
        return 0, 0
    reserved = "coalesce(sum(reserved_tokens), 0)" if "reserved_tokens" in columns else "0"
    return tuple(db.execute(f"SELECT coalesce(sum(tokens), 0), {reserved} FROM prior_budget").fetchone())


def historical_usage(path, pause_summary=None, *, reserve_timeout=False):
    """Carry earlier settled usage into a new protocol without merging scores."""
    checksum = file_sha256(path)
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        runs = [dict(row) for row in db.execute("SELECT id, result IS NOT NULL AS done FROM runs ORDER BY rowid")]
        unsettled = [dict(row) for row in db.execute(
            "SELECT id, run_id, stage, status, started_at FROM calls WHERE tokens IS NULL ORDER BY id"
        )]
        tokens = db.execute("SELECT coalesce(sum(tokens), 0) FROM calls").fetchone()[0]
        prior, reserved = _prior_budget(db)
        timeout_failures = db.execute(
            "SELECT count(*) FROM calls JOIN runs ON runs.id=calls.run_id "
            "WHERE calls.tokens IS NULL AND calls.status='provider_failed' "
            "AND calls.detail='APITimeoutError: None' "
            "AND json_extract(runs.result, '$.outcome')='provider_failed'"
        ).fetchone()[0]
    interrupted = {row["id"] for row in runs if not row["done"]}
    evidence = None
    terminal_timeout = reserve_timeout and not interrupted and len(unsettled) == timeout_failures == 1
    if terminal_timeout:
        reserved += INTERRUPTED_CALL_RESERVE
    elif interrupted or unsettled:
        if pause_summary is None:
            raise BatchStopped("Previous ledger has unresolved runs or charges")
        raw = pause_summary.read_bytes()
        summary = json.loads(raw)
        if (summary.get("paused_by_user") is not True or summary.get("runs") != runs
                or summary.get("unsettled_calls") != unsettled
                or summary.get("usage", {}).get("known_tokens") != tokens
                or len(interrupted) != 1 or len(unsettled) > 1
                or any(row["status"] != "pending" or row["run_id"] not in interrupted for row in unsettled)):
            raise BatchStopped("Pause evidence does not match the interrupted ledger")
        reserved += INTERRUPTED_CALL_RESERVE * len(unsettled)
        evidence = sha256_bytes(raw)
    if checksum != file_sha256(path):
        raise BatchStopped("Previous ledger changed while reading")
    result = {"ledger_sha256": checksum, "tokens": tokens + prior, "reserved_tokens": reserved}
    if evidence is not None:
        result["pause_summary_sha256"] = evidence
    if terminal_timeout:
        result["reserved_timeout_call_id"] = unsettled[0]["id"]
    return result


def usage_summary(path):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        calls = [dict(row) for row in db.execute("SELECT * FROM calls ORDER BY id")]
        protocols = [row[0] for row in db.execute("SELECT DISTINCT protocol FROM runs")]
        prior, reserved = _prior_budget(db)
    pricing = PRICES
    for digest in protocols:
        definition = path.with_name(f"protocol-{digest}.json")
        if definition.is_file() and json.loads(definition.read_text(encoding="utf-8")).get("gateway") == "ustc":
            pricing = None
    summary = summarize_calls(calls, pricing=pricing)
    confirmed = summary["known_tokens"] + prior
    return {"batch": summary, "prior_tokens": prior, "reserved_prior_tokens": reserved,
            "campaign_known_tokens": confirmed, "campaign_budget_tokens": confirmed + reserved,
            "by_stage": {stage: summarize_calls((row for row in calls if row["stage"] == stage), pricing=pricing)
                         for stage in ("planner", "coder", "reviewer")}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--limit", type=int, default=3)
    parser.add_argument("--gateway", choices=("deepseek", "ustc"), default="deepseek")
    parser.add_argument("--live", action="store_true", help="Permit metered DeepSeek API requests")
    parser.add_argument("--preflight", action="store_true", help="Verify Git, Docker, and native public tests without a model")
    parser.add_argument("--diagnostic", action="store_true",
                        help="Permit public test failure in calibration after Git, Docker and integrity probes")
    parser.add_argument("--prior-ledger", type=Path, help="Carry the preceding protocol's recorded charges into the batch cap")
    parser.add_argument("--prior-pause-summary", type=Path,
                        help="Reserve for the unresolved request in an explicitly stopped previous run")
    parser.add_argument("--reserve-prior-timeout", action="store_true",
                        help="Reserve the documented upper bound for one terminal provider timeout")
    parser.add_argument("--summarize", action="store_true", help="Recompute usage from saved call ledger")
    args = parser.parse_args()
    if args.summarize:
        path = args.output / "batch.sqlite3"
        if not path.is_file():
            parser.error("No saved batch ledger")
        print(json.dumps(usage_summary(path), indent=2))
        return
    if not 1 <= args.limit <= MAX_RUNS:
        parser.error(f"limit must be 1–{MAX_RUNS}")
    bundle, output = args.bundle.resolve(), args.output.resolve()
    if output == bundle or output in bundle.parents or bundle in output.parents:
        parser.error("public bundle and output directory must be disjoint")
    rows = load_public(bundle)
    definition = protocol(bundle)
    if args.gateway == "ustc":
        definition.update(gateway="ustc", base_url="https://api.llm.ustc.edu.cn/v1", pricing=None)
    definition["preflight_policy"] = "diagnostic" if args.diagnostic else "strict"
    if args.prior_pause_summary and not args.prior_ledger:
        parser.error("--prior-pause-summary requires --prior-ledger")
    if args.reserve_prior_timeout and (not args.prior_ledger or args.prior_pause_summary):
        parser.error("--reserve-prior-timeout requires --prior-ledger and excludes --prior-pause-summary")
    prior = (historical_usage(args.prior_ledger, args.prior_pause_summary, reserve_timeout=args.reserve_prior_timeout)
             if args.prior_ledger else None)
    if prior is not None:
        definition["prior_usage"] = prior
    digest = canonical_hash(definition)
    if not args.live and not args.preflight:
        print(json.dumps({"tasks": len(rows), "protocol": digest, "model_requests": 0}))
        return
    output.mkdir(parents=True, exist_ok=True)
    isolated_git()
    if not preflight(bundle, output, rows[:args.limit], digest, diagnostic=args.diagnostic):
        raise BatchStopped("Public verification preflight failed. Inspect preflight.json.")
    if not args.live:
        return
    ledger = Ledger(output / "batch.sqlite3")
    if prior is not None:
        ledger.reserve_prior_usage(prior["ledger_sha256"], prior["tokens"], prior["reserved_tokens"])
    # Check all selected images before the first paid call.
    for row in rows[:args.limit]:
        sandbox = DockerSandbox(row["image_id"], limits=LIMITS, probe_timeout=DOCKER_PROBE_TIMEOUT)
        if verify_image(row["image_id"], sandbox) != row["image_id"]:
            raise BatchStopped("Docker image identity drift")
    if args.gateway == "ustc":
        from getpass import getpass

        if not os.environ.get("USTC_API_KEY") and not sys.stdin.isatty():
            parser.error("Set USTC_API_KEY or run in an interactive terminal")
        api_key = (os.environ.get("USTC_API_KEY") or getpass("USTC API Key: ")).strip()
        if not api_key:
            parser.error("USTC API Key is required")
        provider = make_client(api_key=api_key, base_url=definition["base_url"], max_retries=0)
    else:
        provider = make_client(max_retries=0)
    for key in ("AGENT_DENSE_MODEL", "AGENT_RERANKER_MODEL", "AGENT_TASK_MAX_COST_RMB"):
        if os.environ.get(key, "").strip():
            raise BatchStopped(f"Clear {key} for the frozen P0 protocol")
    os.environ["AGENT_TASK_MAX_TOKENS"] = str(RUN_LIMIT)
    isolated_git()
    write_json(output / f"protocol-{digest}.json", definition)
    environment_failures = 0
    for row in rows[:args.limit]:
        instance = row["instance_id"]
        previous = ledger.claim(instance, digest)
        result = previous or run_product(
            row, bundle / "snapshots" / instance, output / instance, ledger, provider,
            DockerSandbox(row["image_id"], limits=LIMITS, probe_timeout=DOCKER_PROBE_TIMEOUT), digest,
            pricing=definition["pricing"],
        )
        if previous is None:
            ledger.finish(instance, result)
        print(json.dumps(result, ensure_ascii=False), flush=True)
        outcome = result["outcome"]
        environment_failures = environment_failures + 1 if outcome == "environment_failed" else 0
        if environment_failures >= 3 or outcome in {
            "integrity_failed", "provider_failed", "usage_missing", "budget_or_batch_stopped", "execution_error"
        }:
            raise BatchStopped(f"Calibration stopped at {instance}: {outcome}")


if __name__ == "__main__":
    main()
