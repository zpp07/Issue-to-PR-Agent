"""Resume a verified Python candidate in a new task. No Coder, tool replay or remote writes."""
from contextlib import closing
from pathlib import Path
import json
import os
import re
import sqlite3

from coder_reviewer import review_candidate
from core.audit import TaskStore
from core.candidate import candidate, plan_paths
from core.quick_control import checkpoint
from core.quick_inputs import checked_issue
from core.quick_quality import Meter
from core.quick_recovery import apply_candidate, checked_bytes, last_patch, prepare_recheck, selected_tests
from core.search import build_code_search
from core.tools import ToolResult
from core.usage import Usage
from core.verification import verify_public
from core.workflow import IssueToPRWorkflow, _digest
from issue_to_pr import IssueToPRService, SEARCH_REVIEWER_TOOLS, review_prompt_evidence


def register(subs, positive, rate, default_root):
    cmd = subs.add_parser("review", help="恢复已通过验证但缺少审查结论的 Python 候选")
    cmd.add_argument("review_from", help="原任务或已通过续审预检的 12 位目录名")
    cmd.add_argument("--output", type=Path, default=default_root)
    action = cmd.add_mutually_exclusive_group(required=True)
    action.add_argument("--check", action="store_true", help="仅重建和验证，不调用模型")
    action.add_argument("--budget", type=rate, help="明确授权本次只读审查的新预算（元）")
    cmd.add_argument("--keep-workspace", action="store_true")
    cmd.add_argument("--max-calls", type=positive, default=6)
    cmd.add_argument("--token-limit", type=positive, default=80000)
    cmd.add_argument("--input-rate", type=rate, default=2)
    cmd.add_argument("--output-rate", type=rate, default=8)
    cmd.set_defaults(mode="quality", adaptive=True, review_model=None, max_images=1,
                     min_free_mib=2048, max_repo_mib=256, test_timeout=None, focused=False)


def local_file(path):
    if path.resolve() != path or not path.is_file():
        raise ValueError("缺少可信原任务文件 " + path.name)
    return path


def source_data(root, key):
    if not re.fullmatch("[0-9a-f]{12}", key):
        raise ValueError("请提供原任务的 12 位目录名")
    folder = root / key
    data = json.loads(local_file(folder / "result.json").read_bytes())
    if not eligible(data):
        raise ValueError("仅可恢复已通过验证、因模型中断或预算不足缺少审查的 Python 候选")
    return folder, data


def resolve_source(root, key):
    """A free check is only a pointer. Never treat it as an approval or skip verification."""
    if not re.fullmatch("[0-9a-f]{12}", key):
        raise ValueError("请提供原任务的 12 位目录名")
    checked = json.loads(local_file(root / key / "result.json").read_bytes())
    if checked.get("status") != "review_check_passed":
        return source_data(root, key)
    folder, data = source_data(root, checked.get("review_from") or "")
    require(checked.get("prior_task") == data["task_id"] and
            all(checked.get(k) == data.get(k) for k in (
                "base_commit", "issue_sha256", "diff_sha256", "plan_sha256", "image", "repro_sha256")),
            "预检指向的原候选已变化")
    return folder, data


def reserve_exhausted(data):
    usage = data.get("usage", {})
    return bool(data.get("active_role") == "Reviewer" and usage.get("calls")
                and usage.get("stop") == "insufficient_request_reserve")


def eligible(data):
    rows = data.get("rounds") or []
    return bool(rows and data.get("status") == "validation_failed"
                and not any(data.get(k) for k in ("retry_from", "unverified_tree", "scope_gap", "node_scope"))
                and not data.get("environment", {}).get("runner")
                and data.get("test_scope") in ("default", "focused")
                and rows[-1].get("level") in ("L2", "L3")
                and rows[-1].get("public_exit") == 0 and rows[-1].get("repro_exit", 0) == 0
                and rows[-1].get("diff_sha256") == data.get("diff_sha256")
                and (data.get("review_skipped") == "model_limit"
                     or reserve_exhausted(data)
                     or (data.get("active_role") == "Reviewer" and data.get("usage", {}).get("unknown"))))


def require(condition, detail):
    if not condition:
        raise ValueError("无法恢复审查：" + detail)


def audit(source, old, issue, patch, log, plan, evidence):
    # Read the original database without opening a TaskStore (which initializes a schema).
    path = local_file(source / "audit.sqlite3")
    tid = old["task_id"]
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row

        def latest(table, selector="", value=None):
            where = "task_id=?" + (" AND " + selector + "=?" if selector else "")
            params = (tid, value) if selector else (tid,)
            row = db.execute(f"SELECT * FROM {table} WHERE {where} ORDER BY rowid DESC LIMIT 1", params).fetchone()
            require(row is not None, "缺少审计记录 " + str(value or table))
            return row

        task = db.execute("SELECT * FROM tasks WHERE id=?", (tid,)).fetchone()
        require(task and task["base_commit"] == old["base_commit"] and task["status"] == "validation_failed",
                "原任务状态或基线变化")
        prefix = f"GitHub Issue {issue['repository']}#{issue['number']}: {issue['title']}\n\n{issue['body']}\n\nSource: {issue['html_url']}"
        require(task["issue"].startswith(prefix), "题面与原始任务不一致")
        approval = latest("approvals", "kind", "plan")
        require(approval["decision"] == "approved" and approval["subject_hash"] == old["plan_sha256"],
                "原计划没有匹配的审批")
        for kind, expected, digest in (("plan", plan, old["plan_sha256"]),
                                       ("diff", patch.decode(), old["diff_sha256"]),
                                       ("test_report", log.decode(), old["test_report_sha256"])):
            item = latest("artifacts", "kind", kind)
            actual = json.loads(item["content"]) if kind == "plan" else item["content"]
            require(actual == expected and _digest(actual) == item["sha256"] == digest, kind + " 与审计不符")
        report = latest("artifacts", "kind", "review_report")
        reviewed = json.loads(report["content"])
        require(_digest(reviewed) == report["sha256"] and reviewed["passed"] is False
                and reviewed["tests_exit_code"] == 0 and reviewed["public_verification"] == evidence,
                "审查或验证证据不一致")

        def event(name):
            return json.loads(latest("audit_events", "event_type", name)["payload"])

        require(event("validation_failed")["reason"] == "review_or_tests_failed"
                and event("public_candidate_verified") == dict(
                    tree=old["rounds"][-1]["tree"], diff_sha256=old["diff_sha256"],
                    test_report_sha256=old["test_report_sha256"], exit_code=0), "最后一次验证不匹配")
        step = event("agent_step")
        require(step.get("action") == "agent_exit", "审查状态不完整")
        if old.get("review_skipped") == "model_limit":
            require(step["phase"] == "coder" and old.get("final_check_tree") == old["rounds"][-1]["tree"]
                    and old.get("validation_state") == "passed", "没有可接续的最终验证")
        else:
            require(step["phase"] == "reviewer" and step["exit_reason"] == "llm_error",
                    "已有审查结论或中断原因未确认")
        return task["issue"]


def inputs(source, old):
    from core.quick_cli import issue_ref
    repo, number = issue_ref(old["issue"])
    raw = checked_bytes(source / "issue.json", old["issue_sha256"])
    issue = checked_issue(json.loads(raw), repo, number)
    plan = json.loads(local_file(source / "plan.json").read_bytes())
    patch = last_patch(source, old)
    log = checked_bytes(source / "tests.log", old["test_report_sha256"])
    rows = old["rounds"]
    item = json.loads(local_file(source / f"round-{len(rows)}" / "evidence.json").read_bytes())
    ev = item.pop("verification")
    require(item == rows[-1] and ev["snapshot_unchanged"] and ev["runner_image_id"] == old["image"]
            and ev.get("reproduction", {}).get("repro_sha256") == old.get("repro_sha256")
            and bool(old.get("repro_sha256")) == (item["level"] == "L3"), "快照或冻结用例不匹配")
    text = audit(source, old, issue, patch, log, plan, ev)
    last = verify_ledger(source, old)
    model = last["model"] if last["role"] == "Reviewer" else old.get("review_model") or old["model"]
    return raw, text, plan, patch, ev, model


def verify_ledger(source, old):
    """Meter records a pre-send retry and the following request in one row."""
    attempted = tokens = unknown = 0
    retry = last = None
    for line in local_file(source / "calls.jsonl").read_text(encoding="utf8").splitlines():
        row = json.loads(line)
        if "pre_send_retry" in row:
            item = row["pre_send_retry"]
            require(retry is None and item["phase"] in ("pool", "connect")
                    and item["role"] == row["role"] and item["call"] == attempted + 1,
                    "发送前重试记录不一致")
            retry = item
            attempted += 1
        attempted += 1
        require(row["call"] == attempted and not unknown, "请求序号或中断记录不一致")
        if row["tokens"] is None:
            unknown += 1
        else:
            require(row["prompt"] + row["completion"] == row["tokens"], "请求用量不一致")
            tokens += row["tokens"]
        last = row
    usage = old["usage"]
    # If the first review cannot be sent, the last metered request is still Coder's.
    # audit() separately requires an actual reviewer llm_error and a verified candidate.
    require(last and (last["role"] == old["active_role"]
                      or (reserve_exhausted(old) and last["role"] == "Coder" and not unknown))
            and retry == old.get("transport_retry")
            and (attempted, tokens, unknown) == (usage["calls"], usage["tokens"], usage["unknown"]),
            "原任务调用账本不完整")
    return last


def recover(args, out, scratch, summary):
    from core import quick_cli as cli
    source, old = source_data(out.parent, args.review_from)
    require(old["issue"] == args.url, "原任务链接变化")
    args.focused = old["test_scope"] == "focused"
    repo, number = cli.issue_ref(args.url)
    summary.update(review_from=source.name, stage="restore", prior_usage=old["usage"],
                   prior_task=old["task_id"], prior_test_sha256=old["test_report_sha256"])
    try:
        raw, text, plan, data, ev, model = inputs(source, old)
    except (KeyError, IndexError, TypeError, AttributeError, sqlite3.Error) as exc:
        raise ValueError("原任务审计材料不完整，不能续审") from exc
    summary.update(model=model, issue_sha256=old["issue_sha256"], plan_sha256=old["plan_sha256"],
                   diff_sha256=old["diff_sha256"], adaptive=True, reviewer_started=False)
    (out / "issue.json").write_bytes(raw)
    cli.save_json(out / "plan.json", plan)
    claim = out.parent / ".review-claims" / old["task_id"]
    require(re.fullmatch("[0-9a-f]{32}", old["task_id"]) and claim.resolve() == claim, "任务路径不安全")
    if not args.check and claim.exists():
        raise ValueError("此任务已有续审请求，请核对任务 " + local_file(claim).read_text(encoding="ascii"))
    root, q, invalid = prepare_recheck(args, out, scratch, summary, old, source, repo, number,
                                      restoring_review=True)
    require(not invalid and json.loads(json.dumps(summary["environment"])) == old["environment"]
            and summary["baseline_collected"] == old["baseline_collected"], "复现、环境或基线收集数变化")
    store = TaskStore(out / "audit.sqlite3")
    flow = IssueToPRWorkflow(store, scratch / "work")
    ctx = flow.create_task(root, text)
    tid = ctx.task_id
    summary.update(task_id=tid, status="recheck_incomplete")
    target = cli.select_target(plan, ctx.workspace, flow.policy)
    require(ctx.base_commit == old["base_commit"] and flow.submit_plan(tid, plan) == old["plan_sha256"],
            "基线或计划变化")
    patch = apply_candidate(ctx.workspace, q.base, data, old)
    allowed = plan_paths(ctx.workspace, plan["affected_files"])
    require(patch.paths and all(os.path.normcase(p) in allowed for p in patch.paths), "候选超出批准范围")
    paths = selected_tests(ctx.workspace, q.base, patch, q.env.tests)
    require(list(paths) == ev["selected_paths"], "测试选择器变化")
    with q.progress("重验原补丁与冻结复现，不执行 Planner 或 Coder") as progress:
        code, log, fresh = verify_public(
            ctx.workspace, paths, q.sandbox, base_commit=q.base, expected_tree=patch.tree,
            pythonpath=q.env.pythonpath, timeout=summary["test_timeout"], progress=progress,
            expected_python=q.env.python)
    code, log = q.checkpoint(ctx.workspace, patch, code, log, fresh)
    (out / "tests.log").write_bytes(log.encode())
    summary["test_report_sha256"] = _digest(log)
    summary["status"] = "recheck_failed"
    require(not code and fresh["snapshot_unchanged"] and fresh["selected_paths"] == ev["selected_paths"]
            and fresh["snapshot_sha256"] == ev["snapshot_sha256"]
            and fresh["junit"] == ev["junit"] and summary["rounds"][-1]["level"] == old["rounds"][-1]["level"],
            "新验证失败，或快照、测试计数发生变化")
    if q.repro:
        require(fresh["reproduction"]["snapshot_sha256"] == ev["reproduction"]["snapshot_sha256"]
                and fresh["reproduction"]["snapshot_unchanged"], "复现快照变化")
    require(candidate(ctx.workspace, q.base) == patch, "候选在重验后变化")
    if args.check:
        summary["status"] = "review_check_passed"
        print("续审条件满足，未请求模型，未批准补丁。可用原任务 ID 或本次预检 ID 续审。")
        return 0
    checkpoint()
    summary.update(stage="review", status="review_incomplete", review_route="仅恢复 Reviewer · 完整只读审查")
    store.event(tid, "review_recovered", dict(source=source.name, original_task=old["task_id"],
                original_report=old["test_report_sha256"], issue_sha256=old["issue_sha256"],
                plan_sha256=old["plan_sha256"], tree=patch.tree, diff_sha256=old["diff_sha256"]))
    flow.approve_plan(tid, old["plan_sha256"], "verified-prior-plan", "approved",
                      "仅复用已批准的原计划与同一补丁，不执行编码或命令")
    store.claim_execution(tid)
    store.event(tid, "public_candidate_verified", dict(
        tree=patch.tree, diff_sha256=_digest(patch.diff), test_report_sha256=_digest(log), exit_code=0))
    client = Meter(cli.make_client(max_retries=0), args, out, summary)
    service = IssueToPRService(flow, client, model=model, sandbox=q.sandbox)
    persist = service._execution_event_callback(tid)
    execute = flow.executor_for(tid, code_search=build_code_search(ctx.workspace), writable_files=[])

    def read_only(name, arguments):
        if name not in {"read_file", "read_symbol", "search_code"}:
            return ToolResult("恢复审查仅允许读取", "rejected")
        return execute(name, arguments)

    text += "\n已批准计划（仅作上下文）\n" + json.dumps(plan, ensure_ascii=False)
    claim.parent.mkdir(exist_ok=True, mode=0o700)
    try:
        with claim.open("x", encoding="ascii") as f:
            f.write(out.name)
    except FileExistsError as exc:
        raise ValueError("该任务已由其他续审请求接管，未重复调用") from exc
    try:
        q.role("Reviewer", 1)
        state = {}
        from core.quick_acceptance import review_context, scenarios
        summary["acceptance_cases"] = scenarios(json.loads(raw))
        acceptance = review_context(summary, ctx.workspace, patch, q.repro)
        passed, issues, usage = review_candidate(
            client, SEARCH_REVIEWER_TOOLS, read_only, text, target,
            review_prompt_evidence(patch, code, log, fresh), model=service.model, usage=Usage(),
            acceptance=acceptance,
            review_limit=min(8, args.max_calls), review_state=state,
            on_event=lambda event: persist(dict(event, phase="reviewer", round=1)))
        checkpoint()
        review = dict(passed=passed and state.get("exit_reason") == "finish", issues=issues,
                      rounds=1, tokens=usage.total_tokens, tests_exit_code=code,
                      test_argv=["python", "-m", "pytest", *paths, "-q"], public_verification=fresh)
        summary["review_exit"] = state.get("exit_reason")
        if acceptance:
            review["acceptance_reviews"] = summary["acceptance_reviews"]
        result = flow.record_execution(tid, log, review, tested_diff=_digest(patch.diff), tested_tree=patch.tree)
    except BaseException:
        store.transition_status(tid, "executing", "execution_failed")
        raise
    finally:
        if not client.stats["calls"]:
            claim.unlink(missing_ok=True)
    return cli.export_result(store, tid, result, root, out, summary, args.focused)
