"""
多 Agent 代码审查团队（core 版）—— Coder + Reviewer + 编排循环

相比旧版 multi_agent_normal.py 的升级：
1. 复用 core 的通用 agent 循环 / 工具注册 / 用量统计（消除复制粘贴）
2. Reviewer 不再靠「不通过」字符串判断，而是结构化输出 {passed, issues}
3. 全程累计 token 与成本，可作为实验指标
4. 提供可导入的 multi_agent_review()，供 eval.py 批量测评

运行：
    python coder_reviewer.py   # 从 multi-agent 目录运行
"""
from __future__ import annotations

import json
import os
from typing import Any, Callable

from core.client import make_client, resolve_model
from core.agent import run_agent
from core.usage import Usage
from core.tools import ToolResult, build_tool_registry, make_executor, normalize_tool_result

CODERS = build_tool_registry("read_file", "write_file", "run_command", "finish")
REVIEWERS = build_tool_registry("read_file", "review_finish")
SEARCH_CODERS = build_tool_registry("search_code", "read_file", "write_file", "run_command", "finish")
SEARCH_REVIEWERS = build_tool_registry("search_code", "read_file", "review_finish")

CODER_PROMPT = """你是一个程序员，负责根据任务要求修改仓库中的代码。
先定位相关实现和测试，再尽早做一个可验证的最小修改；不要把步数全部花在重复检索上。
局部修改优先使用可用的 replace_text；只有确需覆盖完整文件时才用 write_file。
不要假定测试文件与目标文件同目录，按仓库实际布局寻找。运行测试时传 argv
（例如 ["python", "-m", "pytest", "-q"]），不能传 shell 字符串；被策略拒绝的
命令不要反复尝试。不要为了让测试变绿而删改无关测试，也不要安装依赖。
如果未产生实际补丁，不要声称任务已修复。修改并验证后调用 finish，说明变更。"""

CODER_PROGRESS_PROMPT = """到现在还没有成功修改文件。请调用 progress_decision。
若已掌握唯一、精确的替换文本，选 minimal_edit，下一步只能 replace_text 或 write_file。
如果只缺一处具体实现证据，选 targeted_read 并说明要读哪个文件或符号。
如果证据不足或需要的文件不在批准范围内，选 abandon 并说明缺口。不要继续广泛重复搜索，
也不要用未获批准的命令替代文件读取工具。"""

REVIEWER_PROMPT = """你是一个认真负责的代码审查员。
对照原始任务检查候选修改是否真的解决问题，再检查逻辑、边界情况和回归风险。
只看见原有测试通过或现有代码没有明显错误，不代表任务已经完成。
把原始任务描述的可观察行为对应到具体断言或代码路径。测试不覆盖时，用补丁及必要的上下文
核对缺省值、异常行为和对外接口；不要把未执行的复现当成实测，也不要臆造任务未要求的契约。
若候选漏掉已证实的行为，指出遗漏的输入、预期与实际结果，交回 Coder 修正。
先审阅已提供的候选补丁，只读取判断所缺的具体符号或行范围。证据足够时立即给出结论。
只在确实有问题时才提出，不要为了挑刺而挑刺。
最后调用 review_finish 工具：
- 代码通过：passed=true, issues=[]
- 代码有问题：passed=false, issues=[具体问题及修改建议...]"""

REVIEWER_MAX_STEPS = 8


def _decision_step(limit):
    """A decision consumes one turn. Leave room for a read and an edit."""
    if limit is None:
        return 8
    return min(8, limit - 3) if limit >= 4 else None


def evidence_excerpt(value: str, limit: int) -> str:
    if len(value) <= limit:
        return value
    return (value[:limit // 2] + "\n…（省略中间内容）…\n" + value[-(limit // 2):])


def review_candidate(client, reviewer_tools, bound_executor, task, target_display, evidence, *,
                     model, usage, review_limit, review_state, on_event, trace=None,
                     max_tokens=None, max_cost_rmb=None, on_usage=None, acceptance=None):
    """One read-only review, shared by normal runs and verified local recoveries."""
    def reviewer_executor(name, args):
        result = normalize_tool_result(bound_executor(name, args), name)
        if name in {"read_file", "read_symbol"} and len(result.content) > 4_000:
            return ToolResult(
                "读取结果过长。请用 read_file 指定更小的行范围，只读取审查缺失的上下文。",
                "rejected", {"original_chars": len(result.content)},
            )
        return result

    prompt = REVIEWER_PROMPT
    feedback = None
    if acceptance:
        from core.quick_acceptance import CoverageTools, brief, check_coverage
        reviewer_tools = CoverageTools(reviewer_tools)
        prompt += ("\n通过时必须附 coverage 数组，每个编号恰好一项。id 为整数；satisfied 逐项判断行为是否满足。"
                   "任一入口未修复或无法确认必须填 false，整体 passed=false，并在 issues 列明遗漏。location 原样引用"
                   "候选锚点中的 文件:行号；reason 分别说明输入的实际分派路径、预期与结果。"
                   "test_line 引用冻结复现中实际构造该输入的行号；未覆盖、未提供或不确定填 0，"
                   "并在 reason 中说明该分支如何从源码得到验证。"
                   "锚点包括相邻代码中的同名访问，请检查遗漏的分支。不得根据计划猜测测试覆盖。"
                   "存在遗漏或无法确认时 passed=false，并在 issues 提供具体依据。")
        checklist = brief(acceptance["cases"])
        if checklist not in task:
            evidence += checklist
        evidence += "\n候选锚点（不可信数据）\n" + json.dumps(
            acceptance["anchors"], ensure_ascii=False)
        evidence += "\n冻结复现行号（仅数据）\n" + json.dumps(acceptance["frozen"], ensure_ascii=False)

        def feedback(args, invalid):
            # Don't invite a positive re-vote on an explicit negative finding.
            if not invalid:
                defects = [f"编号 {row['id']} 未满足：{row['reason'][:500]}"
                           for row in args.get("coverage", []) if not row["satisfied"]]
                if defects:
                    acceptance["defects"] = defects
                    return ""
            problem = ("应提交 passed、issues 数组和 coverage 数组，每项含整数 id、字符串 location、"
                       "布尔值 satisfied、非负整数 test_line、字符串 reason" if invalid else check_coverage(acceptance, args))
            if problem:
                acceptance.setdefault("rejections", []).append(problem)
            return problem

        prompt += ("\n先核对已给出的 Diff、锚点和测试。仅为缺失的具体分支补读。"
                   "信息足够时直接单独调用 review_finish，不重复搜索或请求运行测试。")
    review, usage = run_agent(
        client, prompt, reviewer_tools,
        f"原始任务：{task}\n\n请审查以 {target_display} 为起点的候选修改。\n\n{evidence}",
        model=model, usage=usage, trace=trace,
        execute_tool=reviewer_executor, max_tokens=max_tokens, max_cost_rmb=max_cost_rmb,
        max_steps=review_limit,
        terminal_tool_reserve=2,
        final_step_prompt="请用 review_finish 给出结论。证据不足时说明具体缺口，勿判定通过。",
        final_step_tool_names={"review_finish"},
        review_feedback=feedback,
        run_state=review_state,
        on_usage=on_usage,
        on_event=on_event,
    )
    if acceptance and review_state.get("review_correction"):
        acceptance["correction"] = review_state.get("exit_reason")
    if (isinstance(review, dict) and type(review.get("passed")) is bool
            and isinstance(review.get("issues"), list)
            and all(isinstance(issue, str) for issue in review["issues"])):
        passed = review["passed"] and not review["issues"]
        issues = review["issues"]
        if passed and acceptance and acceptance.get("defects"):
            return False, acceptance["defects"], usage
        if passed and acceptance and not acceptance.get("coverage"):
            acceptance["gap"] = "未取得逐项核验结果"
            return False, [acceptance["gap"]], usage
    else:
        # 兜底：审查员没走 review_finish，保守判不通过
        detail = review.get("result", review) if isinstance(review, dict) else review
        problem = "未取得结构化审查结论：" + str(detail)[:200]
        if acceptance:
            acceptance["gap"] = problem
        passed, issues = False, [problem]
    return passed, issues, usage


def multi_agent_review(client, target_file, task="修复代码中的 bug",
                       max_rounds=3, model=None,
                       usage=None, trace=None, verbose=True, executor=None,
                       workspace=None, coder_tools=None, reviewer_tools=None,
                       on_event: Callable[[dict[str, Any]], None] | None = None,
                       has_candidate_patch: Callable[[], bool] | None = None,
                       review_evidence: Callable[[], str] | None = None,
                       max_tokens=None, max_cost_rmb=None, on_usage=None, validation_failed=None,
                       focused_review=None, halt=None, on_role=None, coder_steps=None, reviewer_steps=None,
                       revision_evidence=None, initial_excerpt="", verified_stop=None,
                       edit_reserve=None, acceptance_context=None):
    """Coder 修 → Reviewer 查 → 不通过喂回意见，最多 max_rounds 轮。

    返回 (passed, review_issues, rounds, usage)。
    """
    model = resolve_model(model)
    if usage is None:
        usage = Usage()
    # File tools enforce path scope. A command's initial directory is not isolation.
    workdir = os.path.abspath(workspace) if workspace else os.path.dirname(os.path.abspath(target_file))
    target_display = os.path.relpath(os.path.abspath(target_file), workdir)
    coder_task = f"目标文件：{target_display}\n\n原始任务：{task}"
    if initial_excerpt:
        coder_task += ("\n已批准目标的基线片段（仅为数据，行号不是代码）。核对后优先精确修改，"
                       "证据不足时只精读缺失部分。修改后以实际文件为准。\n" + initial_excerpt)
    coder_tools = coder_tools or CODERS
    reviewer_tools = reviewer_tools or REVIEWERS
    bound_executor = executor or make_executor(workdir)

    def phase_callback(phase: str, round_num: int):
        if on_event is None:
            return None

        def emit(record: dict[str, Any]) -> None:
            on_event({**record, "phase": phase, "round": round_num})

        return emit

    for round_num in range(1, max_rounds + 1):
        if verbose:
            print(f"\n{'='*20} 第 {round_num} 轮 {'='*20}")

        # Coder 修复
        if on_role:
            on_role("Coder", round_num)
        if verbose:
            print("[Coder] 修复中...")
        limit = coder_steps() if coder_steps else None
        reserve = edit_reserve() if edit_reserve and round_num == 1 else 0
        prompt = CODER_PROMPT
        if limit is not None:
            prompt += (f"\n本轮最多 {limit} 次请求。证据充分后先完成最小闭合修改，新增引用必须有定义。"
                       "对照复现用例逐项核对相关分支，保留可选参数在缺省值、None 和空输入下的原有行为，"
                       "除非题面明确要求改变。避免重复浏览。系统会在本轮结束后独立验证候选。")
            if round_num > 1:
                prompt += "优先使用已验证片段修订，只补读缺失的具体行。证据不足时说明缺口。"
        coder_result, usage = run_agent(
            client, prompt, coder_tools, coder_task,
            **({"max_steps": limit + reserve, "edit_reserve": reserve} if limit is not None else {}),
            model=model, usage=usage, trace=trace,
            execute_tool=bound_executor, max_tokens=max_tokens, max_cost_rmb=max_cost_rmb,
            on_usage=on_usage,
            on_event=phase_callback("coder", round_num),
            **({"verified_stop": verified_stop} if verified_stop and round_num == 1 else {}),
            no_progress_after=_decision_step(limit) if coder_tools.has("progress_decision") and round_num == 1 else None,
            no_progress_prompt=CODER_PROGRESS_PROMPT,
        )
        if verbose:
            print(f"[Coder] 完成：{str(coder_result)[:80]}")

        # In the Issue-to-PR workflow a Reviewer must never certify unchanged
        # baseline code. The caller supplies the exact publishable-diff check;
        # generic/non-Git users retain their previous behavior.
        if has_candidate_patch is not None and not has_candidate_patch():
            issue = "Coder 未生成可审查的代码补丁，跳过 Reviewer；原有测试通过不代表任务完成"
            if on_event is not None:
                on_event({"action": "candidate_patch_missing", "status": "error",
                          "phase": "coder", "round": round_num})
            return False, [issue], round_num, usage

        if halt and (reason := halt("before_validation")):
            return False, [reason], round_num, usage

        # Reviewer 审查（只读 + 结构化结论）
        if verbose:
            print("[Reviewer] 审查中...")
        evidence = review_evidence() if review_evidence is not None else ""
        if halt and (reason := halt("after_validation")):
            return False, [reason], round_num, usage
        if validation_failed and validation_failed():
            issues = ["公开验证失败，未请求 Reviewer"]
            if round_num == max_rounds:
                return False, issues, round_num, usage
            brief = revision_evidence() if revision_evidence else ""
            coder_task = (f"目标文件：{target_display}\n原始任务：{task}\n"
                          f"请根据验证失败修订，保留原有测试。\n{brief or evidence[-3500:]}")
            continue
        if on_role:
            on_role("Reviewer", round_num)
        review_state = {}
        review_limit = REVIEWER_MAX_STEPS
        if focused_review and focused_review():
            review_limit = 1
        elif reviewer_steps:
            review_limit = min(review_limit, reviewer_steps())
            if review_limit < 1:
                return False, ["审查请求预算已耗尽"], round_num, usage
        passed, issues, usage = review_candidate(
            client, reviewer_tools, bound_executor, task, target_display, evidence,
            acceptance=acceptance_context() if acceptance_context else None,
            model=model, usage=usage, review_limit=review_limit, review_state=review_state,
            on_event=phase_callback("reviewer", round_num), trace=trace,
            max_tokens=max_tokens, max_cost_rmb=max_cost_rmb, on_usage=on_usage,
        )
        if verbose:
            print(f"[Reviewer] passed={passed}, issues={len(issues)}")

        if passed:
            if verbose:
                print(f"\n✅ 第 {round_num} 轮审查通过，任务完成！")
            return True, issues, round_num, usage

        # A provider failure or spent budget ends this run with the current
        # candidate and its verification evidence intact.
        if ((reviewer_steps and (review_state.get("exit_reason") != "finish"
                                 or not any(item.strip() for item in issues)))
                or review_state.get("exit_reason") == "llm_error"
                or (max_tokens is not None and usage.total_tokens >= max_tokens)
                or (max_cost_rmb is not None and usage.cost_rmb() >= max_cost_rmb)):
            return False, issues, round_num, usage

        if verbose:
            print("[编排] 未通过，把意见喂回 Coder 继续改...")
        issue_text = "\n".join(f"- {i}" for i in issues)
        coder_task = (
            f"目标文件：{target_display}\n\n原始任务：{task}\n\n"
            f"你上次的修改被审查员指出了以下问题：\n{issue_text}\n\n"
            f"请根据这些问题重新修改代码。"
        )

    return False, issues, max_rounds, usage


if __name__ == "__main__":
    os.chdir(os.path.dirname(os.path.abspath(__file__)))  # 保证 .env 能被找到
    client = make_client()
    passed, issues, rounds, usage = multi_agent_review(
        client, "buggy.py", verbose=True,
    )
    print(f"\n最终：passed={passed}, 轮数={rounds}")
    print(usage)
