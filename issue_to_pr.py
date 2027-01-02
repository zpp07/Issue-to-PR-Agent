"""Application adapter that joins planner, Coder/Reviewer, and Phase-2 workflow."""
from __future__ import annotations

import json
import math
import os
from pathlib import Path
from typing import Any

from core.agent import run_agent
from core.client import resolve_model
from core.candidate import candidate, git_run, plan_paths
from core.github import GitHubAPI
from core.policy import CommandPolicy
from core.search import build_code_search
from core.tools import ToolResult, build_tool_registry, make_executor
from core.usage import Usage
from core.sandbox import DockerUnavailable
from core.verification import verify_public
from core.workflow import IssueToPRWorkflow, TaskContext, _digest
from coder_reviewer import evidence_excerpt, multi_agent_review

PLANNER_TOOLS = build_tool_registry("search_code", "read_file", "read_symbol", "plan_finish")
SEARCH_CODER_TOOLS = build_tool_registry(
    "search_code", "read_file", "read_symbol", "replace_text", "write_file", "run_command", "finish",
    "progress_decision",
)
SEARCH_REVIEWER_TOOLS = build_tool_registry("search_code", "read_file", "read_symbol", "review_finish")
PLANNER_RULES = """只做计划，绝不修改代码或运行命令。最后必须调用 plan_finish，给出：目标、可能受影响
文件、可验证的步骤、风险和拟执行的 argv 命令。允许命令只限于：
["python", "-m", "pytest", "-q"]、["pytest", "-q"]、["ruff", "check", "."]、
["git", "status"]、["git", "diff"]。绝不能运行 python 文件、shell、网络或写 Git 命令。
affected_files 每项必须是一个确切的工作区相对文件路径。新增文件也要写出完整文件名，
不要填写目录、通配符或带括号说明的占位项。对新增文件的说明写在 steps 或 risks。
不确定的文件或风险应明确写出，不要编造。"""
PLANNER_PROMPT = """你是 Python 项目的变更规划员。先阅读与 issue 相关的文件，
优先使用 search_code 找到符号、调用方、测试和文档契约，再用 read_file 精读证据。
""" + PLANNER_RULES
SHORT_PLANNER_PROMPT = """你是 Python 项目的变更规划员。核对已给出的基线函数和冻结复现，
证据充分直接 plan_finish。需要补充时按行或符号精读。每个步骤只写一句。
""" + PLANNER_RULES

# This is a limit on browser-visible progress events, not on audit/status events.
MAX_PROGRESS_EVENTS_PER_TASK = 2000
_PUBLIC_ACTIONS = {
    "search_code", "read_file", "read_symbol", "write_file", "replace_text",
    "run_command", "run_tests", "finish", "review_finish", "plan_finish", "progress_decision",
    "no_progress_intervention", "controller_finish", "candidate_patch_missing", "revision_budget_borrowed",
    "llm_error", "text", "agent_exit",
}
_PUBLIC_STATUSES = {"ok", "error", "blocked", "rejected"}
_PUBLIC_EXIT_REASONS = {
    "llm_error", "max_tokens", "max_cost", "free_text", "no_progress", "invalid_review",
    "verified_patch", "finish", "max_steps_unverified_patch", "max_steps_no_patch",
}


def review_prompt_evidence(patch, code, output, evidence):
    summary = {key: evidence[key] for key in (
        "snapshot_sha256", "snapshot_unchanged", "junit", "runner_image_id", "selected_paths"
    ) if key in evidence}
    if "preparation" in evidence:
        summary["preparation_exit_code"] = evidence["preparation"]["exit_code"]
    return (f"候选 Git tree: {patch.tree}\n完整候选 Diff:\n{patch.diff}\n\n"
            f"公开验证退出码: {code}\n证据: {json.dumps(summary, ensure_ascii=False)}\n"
            f"{evidence_excerpt(output, 2_000)}")


def _public_agent_event(record: dict[str, Any]) -> dict[str, Any]:
    """Project a raw Agent trace record onto the local HTTP event schema."""
    action = record.get("action")
    phase = record.get("phase")
    payload: dict[str, Any] = {
        "phase": phase if isinstance(phase, str) and phase in {"coder", "reviewer"} else "unknown",
        "action": action if isinstance(action, str) and action in _PUBLIC_ACTIONS else "other",
    }
    for key in ("round", "step", "result_chars", "command_exit_code",
                "patch_revision", "remaining_steps", "threshold"):
        value = record.get(key)
        if type(value) is int:
            payload[key] = value
    status = record.get("status")
    if isinstance(status, str) and status in _PUBLIC_STATUSES:
        payload["status"] = status
    exit_reason = record.get("exit_reason")
    if isinstance(exit_reason, str) and exit_reason in _PUBLIC_EXIT_REASONS:
        payload["exit_reason"] = exit_reason
    reason = record.get("edit_rejection")
    if action == "replace_text" and status == "rejected" and isinstance(reason, str) and reason in {
        "outside_workspace", "not_in_plan", "no_match", "multiple_matches", "edit_failed",
    }:
        payload["edit_rejection"] = reason
    for key in ("mutation_applied", "retryable"):
        value = record.get(key)
        if type(value) is bool:
            payload[key] = value

    args = record.get("args")
    if isinstance(args, dict):
        path = args.get("path")
        if isinstance(path, str) and len(path) <= 256:
            candidate = Path(path)
            if (not candidate.is_absolute() and not candidate.drive
                    and ".." not in path.replace("\\", "/").split("/")):
                payload["path"] = path
        for key in ("start_line", "end_line"):
            value = args.get(key)
            if type(value) is int and value > 0:
                payload[key] = value
        choice = args.get("choice")
        if choice in ("minimal_edit", "targeted_read", "abandon", "finish"):
            payload["choice"] = choice
    return payload


class PlanningUnavailable(RuntimeError):
    """The task/worktree exists, but the LLM plan can safely be retried later."""


class ShortPlanIncomplete(PlanningUnavailable):
    """A bounded investigation ended without a submission or policy rejection."""


def _validate_plan(plan: Any) -> dict[str, Any]:
    if not isinstance(plan, dict):
        raise ValueError("Planner 未返回结构化计划")
    required = {"goal", "affected_files", "steps", "risks", "allowed_commands"}
    if set(plan) != required:
        raise ValueError("Planner 输出字段不符合计划协议")
    if not isinstance(plan["goal"], str) or not plan["goal"].strip():
        raise ValueError("Planner 目标必须是非空文本")
    for field in ("affected_files", "steps", "risks"):
        value = plan[field]
        if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
            raise ValueError(f"Planner 的 {field} 必须是文本列表")
    if not isinstance(plan["allowed_commands"], list):
        raise ValueError("Planner 的 allowed_commands 必须是 argv 列表")
    policy = CommandPolicy()
    for argv in plan["allowed_commands"]:
        if not isinstance(argv, list) or not argv or not all(
            isinstance(part, str) and part for part in argv
        ):
            raise ValueError("Planner 的每条命令必须是非空 argv 字符串列表")
        if policy.evaluate(argv).level.value == "deny":
            raise ValueError(f"Planner 请求了被拒绝的命令：{argv!r}")
    return plan


def _has_candidate_patch(workspace: Path, base_commit: str) -> bool:
    return bool(candidate(workspace, base_commit).diff)


class IssueToPRService:
    def __init__(self, workflow: IssueToPRWorkflow, client, model: str | None = None, sandbox=None,
                 *, trusted_local: bool = False, verification_profile=None, trace=None,
                 public_verification_timeout: int = 60):
        self.workflow = workflow
        self.client = client
        self.model = resolve_model(model)
        self.sandbox = sandbox
        self.trusted_local = trusted_local
        self.verification_profile = verification_profile
        self.trace = trace
        self.public_verification_timeout = public_verification_timeout

    def _budget(self, task_id):
        usage = Usage()
        for event in self.workflow.store.events(task_id):
            if event["event_type"] == "model_usage":
                item = json.loads(event["payload"])
                usage.add(item["prompt_tokens"], item["completion_tokens"])
        tokens = int(os.environ["AGENT_TASK_MAX_TOKENS"]) if "AGENT_TASK_MAX_TOKENS" in os.environ else None
        cost = float(os.environ["AGENT_TASK_MAX_COST_RMB"]) if "AGENT_TASK_MAX_COST_RMB" in os.environ else None
        if (tokens is not None and tokens <= 0) or (cost is not None and (cost <= 0 or not math.isfinite(cost))):
            raise ValueError("任务预算必须为正数")

        def record(prompt, completion):
            self.workflow.store.event(task_id, "model_usage", {
                "prompt_tokens": prompt, "completion_tokens": completion,
            })

        return {"usage": usage, "max_tokens": tokens, "max_cost_rmb": cost, "on_usage": record}

    def create_and_plan(self, repo_path: str | Path, issue: str) -> tuple[TaskContext, dict[str, Any], str]:
        context = self.workflow.create_task(repo_path, issue)
        plan, plan_hash = self.plan_existing(context.task_id)
        return context, plan, plan_hash

    def create_from_github_issue(
        self, repo_path: str | Path, repository: str, issue_number: int,
        github: GitHubAPI | None = None,
    ) -> tuple[TaskContext, dict[str, Any], str, dict[str, Any]]:
        issue = (github or GitHubAPI.from_env()).get_issue(repository, issue_number)
        issue_text = (
            f"GitHub Issue {issue['repository']}#{issue['number']}: {issue['title']}\n\n"
            f"{issue['body']}\n\nSource: {issue['html_url']}"
        ).strip()
        context, plan, plan_hash = self.create_and_plan(repo_path, issue_text)
        branch = git_run(Path(repo_path).resolve(), ["symbolic-ref", "--quiet", "--short", "HEAD"], check=False)
        self.workflow.store.event(context.task_id, "github_issue_imported", {
            "repository": issue["repository"], "number": issue["number"],
            "html_url": issue["html_url"], "state": issue["state"], "title": issue["title"],
            "base_branch": branch.stdout.strip() if branch.returncode == 0 else None,
        })
        return context, plan, plan_hash, issue

    def plan_existing(self, task_id: str, *, validate_scope=None, node=False,
                      planner_hint="", planner_steps=12) -> tuple[dict[str, Any], str]:
        task = self.workflow.store.task(task_id)
        if task["status"] not in {"created", "plan_rejected", "planning_failed"}:
            raise RuntimeError(f"任务状态 {task['status']} 不能重新生成计划")
        planner_state: dict[str, Any] = {}

        def validate_planner_submission(plan):
            _validate_plan(plan)
            plan_paths(Path(task["workspace_path"]), plan["affected_files"])
            if validate_scope:
                validate_scope(plan)

        result, _ = run_agent(
            self.client, (PLANNER_PROMPT.replace("Python 项目", "Node 项目").split("允许命令")[0] +
                          "allowed_commands 必须为空列表，验证由外部沙箱执行。affected_files 只列出已存在的源码路径。"
                          if node else SHORT_PLANNER_PROMPT if planner_hint else PLANNER_PROMPT), PLANNER_TOOLS,
            self._task_with_memory(task_id, task["issue"]) + planner_hint, model=self.model,
            execute_tool=make_executor(
                task["workspace_path"], code_search=build_code_search(task["workspace_path"]),
            ), max_steps=4 if planner_hint else planner_steps,
            final_step_prompt=(
                "调查时间已结束。现在必须调用 plan_finish 提交五字段计划：goal、"
                "affected_files、steps、risks、allowed_commands。证据不足时在 risks 中"
                "说明不确定性，不要继续检索或编造。"
            ),
            final_step_tool_names={"plan_finish"}, terminal_tool_reserve=2,
            validate_plan_finish=validate_planner_submission,
            run_state=planner_state, on_event=self._trace_for("planner"), **self._budget(task_id),
        )
        exit_reason = str(planner_state.get("exit_reason", "unknown"))
        steps_used = planner_state.get("budget_state", {}).get("steps_used", 0)

        def planning_failed(reason: str) -> None:
            self.workflow.store.complete_operation(
                task_id, task["status"], "planning_failed", artifacts=[],
                event=("planning_failed", {
                    "reason": reason, "exit_reason": exit_reason, "steps_used": steps_used,
                }),
            )

        if isinstance(result, dict) and result.get("retryable"):
            planning_failed("llm_error")
            raise PlanningUnavailable(result["result"])
        try:
            plan = _validate_plan(result)
            plan_hash = self.workflow.submit_plan(task_id, plan)
        except ValueError as exc:
            rejected_plan = planner_state.get("last_plan_rejection")
            planning_failed("invalid_plan" if exit_reason == "finish" or rejected_plan else "agent_exit")
            if rejected_plan and exit_reason != "finish":
                detail = (f"Planner 提交的计划无效：{rejected_plan}"
                          f"（退出原因：{exit_reason}，已用 {steps_used} 步）")
            elif exit_reason != "finish":
                detail = (f"Planner 未提交 plan_finish（退出原因：{exit_reason}，"
                          f"已用 {steps_used} 步）")
            else:
                detail = f"Planner 提交的计划无效：{exc}"
            if (planner_hint and not rejected_plan and exit_reason in
                    ("max_steps_no_patch", "free_text")):
                raise ShortPlanIncomplete(detail) from exc
            raise PlanningUnavailable(
                f"{detail}。请重试现有任务，不要重新创建任务。"
            ) from exc
        return plan, plan_hash

    def execute_after_plan_approval(self, task_id: str, target_file: str, max_rounds: int = 3) -> dict[str, str]:
        if self.sandbox is None and not self.trusted_local:
            raise DockerUnavailable("执行仓库代码需要 Docker；可信本地执行须显式启用 trusted_local")
        task = self.workflow.store.task(task_id)
        profile = self.verification_profile(task["repo_path"]) if self.verification_profile else None
        sandbox = profile["sandbox"] if profile else self.sandbox
        if sandbox is not None:
            sandbox.require_available()
        workspace = Path(task["workspace_path"]).resolve()
        target = (workspace / target_file).resolve()
        if workspace not in target.parents or not target.is_file():
            raise ValueError("target_file 必须是任务工作区内的现有文件")
        command_runner = sandbox.command_runner(workspace) if sandbox else None
        quick = profile.get("quick") if profile else None
        pytest_commands = (["python", "-m", "pytest", "-q"], ["pytest", "-q"])
        if quick and sandbox:
            default_runner = command_runner

            def command_runner(argv, **kwargs):
                if argv in pytest_commands:
                    return quick.run_tests(workspace)
                return default_runner(argv, **kwargs)

        code_search = build_code_search(workspace)
        executor = self.workflow.executor_for(
            task_id, workspace, command_runner=command_runner, code_search=code_search,
            enforce_plan=True,
        )
        # Prefer the conventional target-specific test.  It prevents unrelated
        # benchmark fixtures with duplicate names from poisoning independent
        # validation.  If absent, the approved broad pytest command is used and
        # a non-zero result is a hard validation failure.
        # Benchmark seeds keep test_buggy.py next to buggy.py; conventional
        # repositories usually keep it under tests/.  Support both without
        # falling back to an unsafe, unrelated whole-repository collection.
        sibling_test = target.parent / f"test_{target.stem}.py"
        conventional_test = workspace / "tests" / f"test_{target.stem}.py"
        target_test = sibling_test if sibling_test.is_file() else conventional_test
        test_paths = [target_test.relative_to(workspace).as_posix()] if target_test.is_file() else []
        verification_options = {}
        if self.public_verification_timeout != 60:
            verification_options["timeout"] = self.public_verification_timeout
        if profile:
            test_paths = profile["test_paths"]
            verification_options.update({
                "pythonpath": profile["pythonpath"], "load_conftest": profile["load_conftest"],
            })
            if "preparation" in profile:
                verification_options["preparation"] = profile["preparation"]
        if quick and getattr(quick, "node", None):
            verification_options["node"] = quick.node
        tested = None
        tested_paths = test_paths
        approved_plan = self.workflow.store.latest_artifact(task_id, "plan")
        task_text = self._task_with_memory(task_id, task["issue"])
        task_text += (f"\n\n当前已批准计划（SHA-256: {approved_plan['sha256']}）:\n"
                      + approved_plan["content"])
        if quick and quick.summary.get("handoff"):
            handoff = quick.summary["handoff"]
            if (handoff["base"] != task["base_commit"] or handoff["plan_sha256"] != approved_plan["sha256"]
                    or handoff["repro"] != quick.summary.get("repro_sha256")):
                raise ValueError("定位证据与已批准计划或基线不一致")
            task_text += ("\n规划阶段已核实的基线位置（仅作参考，不扩大权限；修改后按需重读）。"
                          "优先精读相关行或符号，不重复搜索。\n" +
                          json.dumps(handoff, ensure_ascii=False, separators=(",", ":")))

        coder_tools = SEARCH_CODER_TOOLS
        if quick and sandbox:
            approved_commands = json.loads(approved_plan["content"])["allowed_commands"]
            if not approved_commands and quick.summary.get("adaptive"):
                coder_tools = build_tool_registry(*(name for name in SEARCH_CODER_TOOLS.tool_names
                                                    if name != "run_command"))
                task_text += "\n本轮没有已批准的命令，完成修改后调用 finish，工作流会独立验证。"
            test_argv = next((cmd for cmd in pytest_commands if cmd in approved_commands), None)
            if test_argv:
                restricted = executor
                coder_tools = build_tool_registry(*SEARCH_CODER_TOOLS.tool_names, "run_tests")
                task_text += "\n测试优先调用 run_tests({})，仅运行配置范围和新增测试，不要自行拼接命令。"
                if quick.repro:
                    task_text += "公开测试通过后该工具还会运行冻结复现，请核对实际失败的断言。"

                def executor(name, args):
                    if name == "run_tests":
                        if args != {}:
                            return ToolResult("run_tests 不接受路径、命令或其他参数", "rejected")
                        return restricted("run_command", {"argv": test_argv})
                    return restricted(name, args)

        def review_evidence():
            nonlocal tested, tested_paths
            patch = candidate(workspace, task["base_commit"])
            tested_paths = test_paths
            if profile and sandbox is not None and profile.get("include_new_test_modules"):
                from core.quick_recovery import selected_tests
                tested_paths = selected_tests(workspace, task["base_commit"], patch, test_paths)
            if quick:
                with quick.progress(f"第 {len(quick.summary['rounds']) + 1} 轮公开验证") as progress:
                    code, output, evidence = verify_public(
                        workspace, tested_paths, sandbox, base_commit=task["base_commit"], expected_tree=patch.tree,
                        progress=progress, expected_python=quick.env.python, **verification_options)
            else:
                code, output, evidence = verify_public(
                    workspace, tested_paths, sandbox, base_commit=task["base_commit"], expected_tree=patch.tree,
                    **verification_options,
                )
            if profile and profile.get("checkpoint"):
                code, output = profile["checkpoint"](workspace, patch, code, output, evidence)
            tested = (patch, code, output, evidence)
            self.workflow.store.event(task_id, "public_candidate_verified", {
                "tree": patch.tree, "diff_sha256": _digest(patch.diff),
                "test_report_sha256": _digest(output), "exit_code": code,
            })
            return review_prompt_evidence(patch, code, output, evidence)

        def acceptance_context():
            from core.quick_acceptance import review_context
            return review_context(quick.summary, workspace, tested[0], quick.repro)

        passed, issues, rounds, usage = multi_agent_review(
            self.client, str(target), task=task_text,
            max_rounds=max_rounds,
            model=self.model, verbose=False, executor=executor, workspace=workspace,
            coder_tools=coder_tools, reviewer_tools=SEARCH_REVIEWER_TOOLS,
            **({"halt": lambda phase: quick.stop(workspace, self.client, phase), "on_role": quick.role} if quick else {}),
            **({"coder_steps": lambda: quick.coder_steps(self.client),
                "acceptance_context": acceptance_context,
                "edit_reserve": lambda: quick.summary["step_allocations"][-1].get("edit_reserve", 0),
                "initial_excerpt": quick.baseline_excerpt,
                "verified_stop": lambda meta: quick.finish_coder(workspace, meta),
                "revision_evidence": lambda: quick.revision_evidence,
                "reviewer_steps": lambda: quick.reviewer_steps(self.client)}
               if quick and quick.summary.get("adaptive") and quick.summary.get("routing") else {}),
            on_event=self._execution_event_callback(task_id),
            has_candidate_patch=lambda: _has_candidate_patch(workspace, task["base_commit"]),
            review_evidence=review_evidence, **self._budget(task_id),
            **({"validation_failed": lambda: tested is not None and tested[1] != 0,
                "focused_review": lambda: tested is not None and tested[1] == 0
                and (quick.brief_review(tested[0]) if quick else (
                    "reproduction" in tested[3] and len(tested[0].paths) <= 2
                    and len(tested[0].diff) <= 8000))}
               if profile and profile.get("adaptive") else {}),
        )
        if quick and quick.summary.get("unverified_tree"):
            reason = "已保存未验证的候选补丁。" + quick.summary["stop_reason"]
            return self.workflow.record_execution(task_id, reason,
                                                  {"passed": False, "issues": issues, "tests_exit_code": 5})
        if tested is None:
            return self.workflow.record_execution(task_id, "没有可验证的候选补丁",
                                                  {"passed": False, "issues": issues, "tests_exit_code": 5})
        patch, test_code, test_report, evidence = tested
        review = {"passed": passed, "issues": issues, "rounds": rounds,
                  "tokens": usage.total_tokens, "tests_exit_code": test_code,
                  "test_argv": evidence.get("test_argv", ["python", "-m", "pytest", *tested_paths, "-q"]),
                  "public_verification": evidence}
        if quick and quick.summary.get("acceptance_reviews"):
            review["acceptance_reviews"] = quick.summary["acceptance_reviews"]
        return self.workflow.record_execution(task_id, test_report, review, tested_diff=_digest(patch.diff),
                                              tested_tree=patch.tree)

    def _execution_event_callback(self, task_id: str):
        """Persist bounded, public progress; keep all other audit events intact."""
        events = self.workflow.store.events(task_id)
        emitted = sum(event["event_type"] == "agent_step" for event in events)
        truncated = any(event["event_type"] == "agent_trace_truncated" for event in events)

        def persist(record: dict[str, Any]) -> None:
            nonlocal emitted, truncated
            if self.trace is not None:
                self.trace(record)
            if emitted >= MAX_PROGRESS_EVENTS_PER_TASK:
                if not truncated:
                    self.workflow.store.event(task_id, "agent_trace_truncated", {
                        "limit": MAX_PROGRESS_EVENTS_PER_TASK,
                        "reason": "progress_event_limit",
                        "further_progress_events_omitted": True,
                    })
                    truncated = True
                return
            self.workflow.store.event(task_id, "agent_step", _public_agent_event(record))
            emitted += 1

        return persist

    def _trace_for(self, phase):
        if self.trace is None:
            return None
        return lambda record: self.trace({**record, "phase": phase})

    def _task_with_memory(self, task_id: str, task: str) -> str:
        memory = self.workflow.memory.render_context(task_id)
        return task if not memory else f"{task}\n\n{memory}"
