"""Offline, non-publishable rechecks. No model, approval, or edits to original jobs."""
from dataclasses import asdict, replace
import hashlib
import json
import re
import subprocess

from core.candidate import candidate, git_run
from core.quick_cache import restore
from core.quick_control import checkpoint
from core.quick_environment import check_size, check_space, discover, prepare, preflight
from core.quick_inputs import focused_environment, local_profile
from core.quick_progress import Progress
from core.quick_quality import Quality, InvalidReproduction
from core.verification import verify_public


def checked_bytes(path, digest):
    if path.resolve() != path or not path.is_file():
        raise ValueError("缺少可信的本地文件 " + path.name)
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError("摘要不匹配，停止读取 " + path.name)
    return raw


def last_patch(folder, data):
    rounds = data.get("rounds") or []
    if data.get("unverified_tree"):
        return checked_bytes(folder / "unverified.diff", data["diff_sha256"])
    if not rounds:
        raise ValueError("没有留存候选，请先 /diagnose")
    row = rounds[-1]
    if not row.get("diff_sha256") or row["diff_sha256"] != data.get("diff_sha256"):
        raise ValueError("最终补丁与验证记录不匹配")
    return checked_bytes(folder / f"round-{len(rounds)}" / "unapproved.diff", data["diff_sha256"])


def selected_tests(root, base, patch, tests):
    added = git_run(root, ["diff", "--name-only", "--no-renames", "--diff-filter=A", "-z",
                           base, patch.tree]).stdout.split("\0")
    paths = list(tests)
    for path in added:
        name = path.split("/")[-1]
        if (name.endswith(".py") and (name.startswith("test_") or name.endswith("_test.py"))
                and not path.startswith("-") and "::" not in path
                and not any(path.startswith(p.rstrip("/") + "/") for p in tests)):
            paths.append(path)
    return paths


def retry(args, out, scratch, summary):
    from core.quick_cli import issue_ref
    repo, number = issue_ref(args.url)
    if not args.check or not re.fullmatch("[a-f0-9]{12}", args.retry_from):
        raise ValueError("只允许 --check --retry-from 单题任务ID")
    source = out.parent / args.retry_from
    if source.resolve() != source:
        raise ValueError("原任务路径不安全")
    old = json.loads((source / "result.json").read_bytes())
    if old.get("retry_from"):
        raise ValueError("请使用原任务 ID 重验，不能以重验结果替代原始复现证据")
    if old["issue"].lower() != args.url.lower():
        raise ValueError("任务与 Issue 不匹配")
    data = last_patch(source, old)
    summary["retry_from"] = args.retry_from
    root, q, invalid = prepare_recheck(args, out, scratch, summary, old, source, repo, number)
    base, env, sandbox = q.base, q.env, q.sandbox
    node, seconds = q.node, summary["test_timeout"]
    patch = apply_candidate(root, base, data, old)
    paths = selected_tests(root, base, patch, env.tests)
    summary.update(diff_sha256=old["diff_sha256"], status="recheck_incomplete")
    with Progress(summary, "重验原候选及新增测试") as progress:
        code, log, evidence = verify_public(root, paths, sandbox, base_commit=base, expected_tree=patch.tree,
            pythonpath=env.pythonpath, timeout=seconds, progress=progress, expected_python=env.python, node=node)
    code, log = q.checkpoint(root, patch, code, log, evidence)
    (out / "tests.log").write_bytes(log.encode())
    summary["test_report_sha256"] = hashlib.sha256(log.encode()).hexdigest()
    passed = not invalid and not code and evidence.get("runner_image_id") == old["image"]
    summary["status"] = "recheck_passed" if passed else "recheck_failed"
    print("仅离线重验，无 Reviewer、无审批或发布。", flush=True)
    return 0 if passed else 1


def prepare_recheck(args, out, scratch, summary, old, source, repo, number, *, restoring_review=False):
    base = old["base_commit"]
    if not re.fullmatch("[a-f0-9]{40}", base) or not re.fullmatch("sha256:[a-f0-9]{64}", old["image"]):
        raise ValueError("基线或镜像无效")
    summary.update(stage="recheck", base_commit=base,
                   test_scope="focused" if args.focused else "default", image=old["image"],
                   title=old.get("title", args.url), issue_source="local_snapshot")
    key = hashlib.sha256(repo.lower().encode()).hexdigest()
    pack = out.parent / ".repo-cache" / f"{key}-{base}.pack"
    if pack.resolve() != pack or not pack.is_file():
        raise ValueError("没有原提交的缓存，不能用新版本替代。请恢复原版本对象包")
    if old["environment"].get("runner") and not args.focused:
        raise ValueError("Node 暂仅支持 /retry focused 重验原子项目，无法重验全仓")
    check_space(scratch, args.min_free_mib)
    checkpoint()
    with Progress(summary, "恢复原始 Git 提交和已核对的候选，不调用模型"):
        root = restore(pack, scratch, f"https://github.com/{repo}.git", base, "recheck",
                       short_path=restoring_review)
        check_size(root, args.max_repo_mib)
    node = None
    if old["environment"].get("runner"):
        from core.quick_node import discover_node, prepare_node
        issue = json.loads(checked_bytes(source/"issue.json", old["issue_sha256"]))
        node = env = discover_node(root, issue)
        if json.loads(json.dumps(asdict(env))) != old["environment"]:
            raise ValueError("Node 子项目验证范围变化，停止重验")
        settings = {}
        summary.update(test_scope="focused", node_scope=old["node_scope"])
    else:
        env = discover(root, old["environment"]["python"])
        settings = local_profile(out.parent, repo)
    if args.focused and not node:
        paths = settings.get("focus", {}).get(str(number))
        if restoring_review or old.get("automatic_focus"):
            paths = old["environment"]["tests"]
            if old.get("automatic_focus"):
                summary["automatic_focus"] = True
                summary["triage"] = old["triage"]
        env = focused_environment(env, root, paths)
    summary["environment"] = asdict(env)
    seconds = args.test_timeout or old["test_timeout"]
    if type(seconds) is not int or not 1 <= seconds <= 900:
        raise ValueError("超时时限无效")
    summary["test_timeout"] = seconds
    sandbox = prepare_node(old["image"]) if node else prepare(env, old["image"], args.max_images)
    if sandbox.image != old["image"]:
        raise ValueError("原镜像不可用")
    sandbox.limits = replace(sandbox.limits, timeout=seconds)
    if settings and not args.focused:
        sandbox.limits = replace(sandbox.limits, memory="2g", cpus=2)
    with Progress(summary, "核对原始基线测试数量"):
        if node:
            code, log, ev = verify_public(root, env.tests, sandbox, base_commit=base,
                expected_tree=candidate(root,base).tree, timeout=seconds, node=node)
            (out/"baseline.log").write_text(log, encoding="utf8")
            if code or ev["runner_image_id"] != old["image"] or ev["junit"]["collected"] != old["baseline_collected"]:
                raise ValueError("Node 重验基线不一致")
            summary["baseline_collected"] = ev["junit"]["collected"]
        else:
            summary["baseline_collected"] = preflight(sandbox, root, env, out)
    q = Quality(out, summary, env, sandbox, base)
    invalid = False
    if old.get("repro_sha256"):
        frozen = checked_bytes(source / ("frozen.mjs" if node else "frozen.py"), old["repro_sha256"])
        try:
            issue_text = ""
            if old.get("repro_crash"):
                issue = json.loads(checked_bytes(source/"issue.json", old["issue_sha256"]))
                issue_text = issue["title"] + "\n" + issue["body"]
            q.freeze(root, frozen, issue=issue_text)
        except InvalidReproduction:
            invalid = True
            q.repro = None
            summary["invalid_repro"] = summary.pop("reason")
            print("原复现无效，仅继续诊断公开测试，不能通过验收", flush=True)
    return root, q, invalid


def apply_candidate(root, base, data, old):
    checkpoint()
    subprocess.run(["git", "-C", str(root), "apply", "--index", "-"], input=data,
                   capture_output=True, timeout=30, check=True)
    patch = candidate(root, base)
    tree = old.get("unverified_tree") or old["rounds"][-1]["tree"]
    if patch.tree != tree or patch.diff.encode() != data:
        raise ValueError("重建后的 Git 树或补丁不一致")
    return patch


def blocked_candidate(data):
    """Explain a blocked revision from local evidence. Never change approval state."""
    rounds = data.get("rounds") or []
    if (data.get("status") != "validation_failed" or not rounds or data.get("model_error")
            or data.get("unverified_tree") or data.get("review_skipped") or data.get("retry_from")):
        return None
    final, last = data.get("diff_sha256"), rounds[-1]
    if not final or not last.get("diff_sha256"):
        return None
    if final == hashlib.sha256(b"").hexdigest() and final != last["diff_sha256"]:
        return ("修订后无候选", "此前验证仅对应旧版本，当前差异为空。请重新规划修复。")
    if (final == last["diff_sha256"] and last.get("level") in ("L2", "L3")
            and last.get("public_exit") == 0 and last.get("repro_exit", 0) == 0
            and data.get("active_role") == "Reviewer" and data.get("reviewer_started")):
        if data.get("review_checkpoint"):
            return ("本地验证通过，审查中断", "没有有效的审查结论，重验并续审前不可审批或发布。")
        return ("本地验证通过，审查后未放行", "请核对审查记录和计划约束。补丁不可审批或发布。")
    return None


def diagnose(data):
    lines = []
    blocked = blocked_candidate(data)
    if blocked:
        lines.append(" · ".join(blocked))
    if data.get("review_from"):
        prior = data.get("prior_usage", {})
        lines.append(f"仅恢复审查 · 原任务 {data['review_from']} · 原账本 {prior.get('tokens', 0)} tokens，"
                     f"未知 {prior.get('unknown', 0)} 次 · 本次单独计费，不重跑编码")
        if data.get("status") == "review_check_passed":
            lines.append("续审预检通过，未调用模型。使用原任务 ID 或本次预检 ID 续审时仍会重验。")
    if data.get("status") == "validation_failed":
        from core.quick_review import eligible
        if eligible(data):
            lines.append("可用 /review check 免费重验，/review 单独续审。用量未知时请核账后在新会话 /task 原任务ID。")
            key = data.get("review_checkpoint", "")
            if re.fullmatch("[a-f0-9]{12}", key):
                lines.append(f"续审断点 {key} · 不会重新编码。使用相同输出根目录执行 issue2pr review {key} --check")
                if data.get("review_cache_ready") is False:
                    lines.append("未能保存基线对象包，续审前需要恢复原提交的缓存。")
    if error := data.get("model_error"):
        lines.append(f"第 {error['call']} 次模型请求失败 · {error['role']} · {error['kind']}，未确认该次用量。")
        if error["role"] == "Reviewer":
            lines.append("Reviewer 未返回有效结论，不能批准或发布。")
    if data.get("transport_phase"):
        lines.append("请求阶段 " + data["transport_phase"] + " · 无法据此判断网络或服务端根因")
    if data.get("transport_retry"):
        lines.append("曾在发送前超时，计入一次额外尝试。未重放工具调用。")
    if data.get("coder_stop"):
        lines.append("Coder 已在同版本测试与复现通过后提前结束。最终状态以工作流重验和审查为准。")
    if edits := data.get("edit_counts"):
        labels = {"applied": "生效", "no_match": "未匹配", "multiple_matches": "匹配不唯一",
                  "not_in_plan": "计划外", "outside_workspace": "越界", "other": "其他未生效"}
        lines.append("精确替换 · " + "、".join(f"{label} {edits[k]} 次" for k, label in labels.items() if edits.get(k)))
    for warning in data.get("repro_warnings", []):
        lines.append("复现断言需人工核对 · " + warning)
    if data.get("routing"):
        lines.append("执行策略 · " + " → ".join(
            f"{item['route']}（{item['reason']}）" for item in data["routing"]))
    for i, budget in enumerate(data.get("step_allocations", []), 1):
        lines.append(f"第 {i} 轮 · 剩余 {budget['remaining']} 次 · Coder 上限 {budget['coder']} 次 · "
                     f"计划预留修订 {budget['revision']} 次、审查 {budget['review']} 次")
        if budget.get("edit_reserve"):
            lines.append(f"未修改且已定向精读或替换未命中时，可借用至多 {budget['edit_reserve']} 次修订预算，"
                         f"实际借用 {len(budget.get('borrowed', []))} 次。")
        if "review_limit" in budget:
            lines.append(f"审查前剩余 {budget['review_remaining']} 次，本轮审查上限 {budget['review_limit']} 次。")
    if data.get("repro_retry"):
        lines.append("首次复现无效，已请求一次修正 · " + data["repro_retry"])
    if data.get("handoff"):
        lines.append(f"计划交接 · {len(data['handoff']['reads'])} 个已批准路径内的读取位置")
    if data.get("context"):
        c = data["context"]
        lines.append(f"请求上下文累计缩减 {c['chars_removed']} 字符 · 重复读取 {c['duplicate_reads']} 次 · 重叠 {c['overlap_lines']} 行")
    if data.get("lightweight"):
        target = data["lightweight"]
        lines.append(f"轻量规划 · {target['path']} · {target['symbol']} · 最多 {target['planner_max_steps']} 步")
    if data.get("repro_crash"):
        crash = data["repro_crash"]
        lines.append(f"已复现 {crash['error']} · {crash['source']} · {crash['callee']}")
    if data.get("review_skipped") == "model_limit":
        label = {"passed": "本地验证通过", "failed": "本地验证未通过"}.get(
            data.get("validation_state"), "候选与验证记录不一致")
        lines.append(f"{label} · 当前补丁未审查，不可审批或发布")
    if data.get("admission") and not data["admission"]["blocks"]:
        from core.quick_admission import overview
        lines.append(overview(data["admission"], expand=True).split(" · ", 1)[-1])
    rounds = data.get("rounds", [])
    if rounds:
        lines.append(f"{len(rounds)} 轮验证 · {len({r['diff_sha256'] for r in rounds})} 份不同补丁")
        timeouts = sum(r["public_exit"] == 124 for r in rounds)
        if timeouts:
            lines.append(f"公开验证超时 {timeouts} 次，单次时限 {data.get('test_timeout', '?')} 秒")
        row = rounds[-1]
        for index, attempt in enumerate(rounds, 1):
            if attempt.get("new_test_failures"):
                lines.append(f"第 {index} 轮冻结复现通过，失败摘要仅指向新增测试，需核对断言与实现 · "
                             + "、".join(attempt["new_test_failures"]))
            if attempt.get("test_guard"):
                lines.append(f"第 {index} 轮拒绝放行 · 新增测试消失或断言减少 · " + "、".join(attempt["test_guard"]))
            if attempt.get("execution_floor"):
                lines.append(f"第 {index} 轮拒绝放行 · 通过数低于冲突轮实际执行数 {attempt['execution_floor']}")
        if row.get("passed") is not None:
            lines.append(f"最近一轮实测通过 {row['passed']}/{row['collected']}，失败 {row.get('failed', '?')}")
        if row["public_exit"] not in (0, 124):
            lines.append(f"公开验证退出码 {row['public_exit']}，查看 round-{len(rounds)}/public.log")
        if row.get("repro_exit"):
            lines.append("冻结用例未通过，请核对失败位置")
    if data.get("node_scope"):
        lines.append("Node 子项目限定范围 " + data["node_scope"])
    if data.get("automatic_focus"):
        lines.append("自动定向范围 · 依据源码名称和导入关系选择，未覆盖全仓")
    if data.get("scope_gap"):
        lines.append("自动选测未覆盖 " + "、".join(data["scope_gap"]) + "。请 /retry full 或 /fix full")
    if data.get("review_route"):
        lines.append(data["review_route"])
    for role, row in data.get("role_usage", {}).items():
        lines.append(f"{role} · {row['calls']} 次 · {row['tokens']} tokens · 估算 ¥{row['estimated_rmb']:.5f} · {row['seconds']:.1f}s · 未知 {row['unknown']} 次")
    if data.get("tool_timeout_tree"):
        lines.append("Coder 测试超时，请核对测试范围")
    if data.get("unverified_tree"):
        lines.append("最后一次修改尚未验证，可用 /diff 查看")
    if data.get("reviewer_started") is False and not data.get("retry_from"):
        lines.append("未进入 Reviewer")
    if data.get("invalid_repro"):
        lines.append("原始复现无效 · " + data["invalid_repro"])
    if data.get("reason"):
        lines.append(data["reason"])
    if data.get("stop_reason"):
        lines.append(data["stop_reason"])
    if data.get("usage", {}).get("stop"):
        lines.append("模型请求停止 · " + data["usage"]["stop"])
    if data.get("retry_from"):
        lines.append("仅重验，未审查或批准 · 原任务 " + data["retry_from"])
    elif blocked and data.get("diff_sha256") == hashlib.sha256(b"").hexdigest():
        lines.append(f"旧版补丁仅供诊断，见 round-{len(rounds)}/unapproved.diff")
    elif (rounds or data.get("unverified_tree")) and data.get("status") == "validation_failed":
        lines.append("用 /diff 查看未批准补丁，/retry focused 离线重验子项目" if data.get("node_scope")
                     else "用 /diff 查看未批准补丁，/retry focused 或 /retry full 离线重验")
    if data.get("model_error"):
        lines.append("请核实服务连通性与用量后再试，当前请求不会自动重发。")
    elif data.get("status") in ("preflight_failed","not_reproduced","invalid_reproduction","error"):
        advice = {
            "issue":"用 /quota 核对额度，或 /import 导入同题可信快照",
            "environment":"核对项目依赖、版本、子项目及测试入口，/criteria 查看题面",
            "clone":"检查 Git 对 github.com 的访问以及工作盘空间",
            "image":"用 /doctor 检查 Docker，确认配置的依赖镜像存在",
            "collection":"检查 collection.log 中的依赖和收集错误",
            "baseline":"检查 baseline.log，确认改动前的定向用例可运行",
            "reproduction":"检查 repro.log 和 frozen.py，先核实失败是否命中预期行为",
        }.get(data.get("stage"))
        if advice:
            lines.append(advice)
    return "\n".join(lines)
