"""Local, script-free review pages and explicit human-only publication."""
import hashlib
import json
from html import escape
from pathlib import Path
import re

from core.audit import TaskStore
from core.workflow import IssueToPRWorkflow, _digest


def result(folder):
    return json.loads((folder / "result.json").read_text(encoding="utf8"))


def last_result(root, report_only=False, diff=False):
    from core.quick_recovery import blocked_candidate

    jobs = [p for p in root.glob("*/result.json") if re.fullmatch("[a-f0-9]{12}", p.parent.name)
            and p.resolve() == p and p.is_file()]
    if not jobs:
        raise ValueError("暂无已结束的单题任务")
    folder = max(jobs, key=lambda p: p.stat().st_mtime_ns).parent
    data = result(folder)
    page = folder / "review.html"
    if report_only:
        if not page.is_file() or page.resolve() != page:
            raise ValueError("暂无可打开的报告")
        return str(page)
    lines = [f"{folder.name} · {data['status']} · {data['issue']}"]
    if data.get("review_checkpoint") == folder.name:
        lines.append(f"原版本可重验并续审 · issue2pr review {folder.name} --check（沿用原输出目录）")
    if blocked := blocked_candidate(data):
        lines.append(" · ".join(blocked))
    if data.get("validation_state") == "no_candidate":
        lines.append("未生成候选补丁，未执行候选验证。")
    if data.get("validation_state") == "passed" and data.get("review_skipped"):
        lines.append("本地验证通过，当前补丁未审查，不可审批或发布。")
    if data.get("test_scope") == "focused":
        lines.append("仅定向回归，未覆盖全仓")
    if data.get("reason") or data.get("github_error"):
        lines.append(data.get("reason") or data["github_error"])
    patch = folder / "candidate.patch"
    if data["status"] != "awaiting_diff_approval" or not patch.is_file():
        lines.append("此任务未导出候选补丁。")
    elif diff:
        lines.append(evidence(folder, patch.name))
    else:
        lines.append(str(patch))
    return "\n".join([*lines, str(page)])


def evidence(folder, name):
    data = result(folder)
    key = {"candidate.patch": "diff_sha256", "tests.log": "test_report_sha256"}[name]
    raw = (folder / name).read_bytes()
    if not data.get(key) or hashlib.sha256(raw).hexdigest() != data[key]:
        raise ValueError("证据摘要缺失或内容变化，停止使用 " + name)
    return raw.decode("utf8")


def acceptance_notes(data):
    checks = [*data.get("admission", {}).get("criteria", []), *data.get("expectations", []),
              *data.get("acceptance_cases", [])]
    rows = [f"待人工核验 · {item}" for item in dict.fromkeys(checks)]
    last = (data.get("rounds") or [{}])[-1]
    for record in data.get("acceptance_reviews", []):
        if record["tree"] != last.get("tree"):
            continue
        if record.get("omitted"):
            rows.append(f"另有 {record['omitted']} 条线索未纳入逐项审查，需人工核验。")
        if record.get("rejections"):
            rows.append("审查证据首次被拒 · " + record["rejections"][0])
            if record.get("correction"):
                rows.append("原候选补交审查 · " + ("已核对逐项引用" if record.get("coverage") else "未通过"))
        if record.get("gap"):
            rows.append("逐项审查未通过 · " + record["gap"])
        for defect in record.get("defects", []):
            rows.append("逐项否决 · " + defect)
        for item in record.get("coverage", []):
            test = f"frozen.py:{item['test_line']}" if item.get("test_line") else "无直接复现证据"
            rows.append(f"模型核对（非测试结果） · {record['cases'][item['id'] - 1]} · "
                        f"{item['location']} · {test} · {item['reason'][:320]}")
    if data.get("repro_sha256") and last.get("repro_exit") == 0:
        rows.insert(0, "最后一轮通过冻结复现，仅覆盖该用例。")
    if data.get("requires_tests"):
        rows.append("题面可能要求补充测试，请核对候选是否交付回归用例。")
    return rows


def report(folder):
    from core.quick_recovery import blocked_candidate, checked_bytes, diagnose

    data = result(folder)
    page = folder / "review.html"
    usage = data.get("usage", {})
    items = [
        ("生成时状态", data["status"]), ("验证等级", data.get("level", "—")),
        ("耗时 / 秒", data.get("elapsed_seconds", "—")),
        ("Tokens", usage.get("tokens", "—")), ("未知用量", usage.get("unknown", "—")),
        ("估算 / 元", round(usage.get("estimated_rmb", 0), 5) if usage else "—")]
    blocked = blocked_candidate(data)
    reverted = blocked and data.get("diff_sha256") == hashlib.sha256(b"").hexdigest()
    if blocked:
        items[0] = ("生成时状态", blocked[0])
        items[1] = ("最后一轮验证", "仅对应旧补丁" if reverted else data["rounds"][-1]["level"])
    elif data.get("validation_state") == "no_candidate":
        items[0] = ("生成时状态", "未生成候选补丁")
        items[1] = ("候选验证", "未执行")
    elif data.get("model_error"):
        items[0] = ("生成时状态", data["model_error"]["role"] + " 请求失败 · 不可发布")
        if data["model_error"]["role"] == "Reviewer":
            items[1] = ("Reviewer", "无有效结论")
        elif data.get("review_skipped"):
            items[1] = ("当前补丁审查", "未执行 · 不可发布")
    elif data.get("review_skipped"):
        items[0] = ("本地验证", {"passed": "通过", "failed": "未通过"}.get(
            data.get("validation_state"), "未确认"))
        items[1] = ("当前补丁审查", "未执行 · 不可发布")
    cards = "".join(f"<div>{k}<strong>{escape(str(v))}</strong></div>" for k, v in items)
    details = diagnose(data)
    sections = f"<div><strong>任务诊断</strong><pre>{escape(details)}</pre></div>" if details else ""
    if blocked and not reverted and data.get("review_notes_sha256"):
        try:
            notes = checked_bytes(folder / "review-notes.txt", data["review_notes_sha256"]).decode("utf8")
            sections += ("<div><strong>审查反馈 · 模型意见，需人工核对</strong><pre>"
                         + escape(notes) + "</pre></div>")
        except (ValueError, OSError):
            sections += "<div>审查反馈缺失或摘要不匹配。</div>"
    if notes := acceptance_notes(data):
        sections += "<div><strong>验收清单</strong><pre>" + escape("\n".join(notes)) + "</pre></div>"
    if data["status"] == "awaiting_diff_approval":
        try:
            body = draft(folder)
        except (KeyError, ValueError, OSError):
            body = "证据不完整，请先核对原任务。"
        sections += "<details><summary>PR 草稿 · 尚需人工审批</summary><pre>" + escape(body) + "</pre></details>"
    if data.get("triage"):
        from core.quick_triage import describe
        sections += "<div><strong>源码定位与范围依据</strong><pre>" + escape(describe(data["triage"])) + "</pre></div>"
    if data.get("repository_cache"):
        source = "已核实远程 HEAD，复用本地 Git 对象" if data["repository_cache"] == "hit" else "全新浅克隆"
        if data.get("base_commit"):
            sections += f'<div>{source} · {escape(data["base_commit"])}</div>'
    counts = data.get("baseline_verification", {}).get("junit")
    if counts and data.get("status") == "baseline_passed":
        sections += f'<div>定向基线通过 {int(counts["passed"])}/{int(counts["collected"])} 项。未调用模型。</div>'
    if data.get("timings"):
        rows = "".join(f"<li>{escape(row['step'])} · {row['seconds']:.1f} 秒</li>"
                       for row in data["timings"])
        sections += f"<details open><summary>预检与复现步骤耗时</summary><ol>{rows}</ol></details>"
    if data.get("test_scope") == "focused" and data.get("environment"):
        sections += "<div>仅定向回归，未覆盖全仓。<br>" + "<br>".join(
            escape(p) for p in data["environment"]["tests"]) + "</div>"
    if data.get("issue_source") in ("cache", "local_snapshot"):
        sections += "<div>使用本地 Issue 快照，最新状态未核实。</div>"
    if not details and (data.get("reason") or data.get("github_error")):
        sections += "<div>" + escape(data.get("reason") or data["github_error"]) + "</div>"
    if not (folder / "candidate.patch").is_file():
        message = {"inspected": "仅完成静态检查，使用 --check 继续检查测试环境。",
                   "collection_passed": f"仅收集了 {data.get('baseline_collected', 0)} 项测试，尚未执行修复。",
                   "baseline_passed": "定向基线已通过，尚未执行修复。",
                   "preflight_failed": "预检失败，请核对日志。", "invalid_reproduction": "未确认有效复现，已停止修复。"}.get(data["status"], "当前阶段没有可导出的候选。")
        if data.get("model_error"):
            message = "模型请求未完成。"
        sections += "<div>" + message + "未生成 candidate.patch。</div>"
    if not reverted and (data.get("rounds") or data.get("unverified_tree")):
        from core.quick_recovery import last_patch
        if not (folder / "candidate.patch").is_file():
            try:
                raw = last_patch(folder, data).decode("utf8")
                sections += f"<details><summary>未批准候选 · 仅供诊断</summary><pre>{escape(raw[:50000])}</pre></details>"
            except (OSError, ValueError, KeyError):
                sections += "<div>未批准候选缺失或摘要不匹配</div>"
    for name, title in [("collection.log", "测试收集"), ("baseline.log", "定向基线"), ("repro.log", "复现")]:
        if (folder / name).is_file():
            sections += f'<div><a href="{name}">查看{title}日志</a></div>'
    for name, title in [("candidate.patch", "候选变更"), ("tests.log", "公开验证"),
                        ("plan.json", "计划"), ("result.json", "运行记录")]:
        if not (folder / name).is_file():
            continue
        try:
            text = (folder / name).read_text(encoding="utf8") if name.endswith(".json") else evidence(folder, name)
            link = '<a href="candidate.patch" download>下载补丁</a>' if name == "candidate.patch" else ""
        except ValueError as exc:
            text, link = str(exc), ""
        lines = "".join('<span class="' + {"+":"add", "-":"del"}.get(line[:1],"") +
                        '">' + escape(line) + "</span>\n" for line in text.splitlines())
        sections += f'<details {"open" if link else ""}><summary>{title}</summary>{link}<pre>{lines}</pre></details>'
    page.write_text(f"""<!doctype html><html lang="zh"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none';style-src 'unsafe-inline'">
<title>Issue2PR · 审查报告</title><style>
body{{max-width:1000px;margin:5vh auto;padding:0 4%;background:#f2f6f7;color:#143244;
font:16px/1.6 system-ui;overflow-wrap:anywhere}}article{{display:grid;gap:12px;
grid-template-columns:repeat(auto-fit,minmax(145px,1fr))}}div,details{{background:white;
border:1px solid #dae6e8;padding:16px;border-radius:12px;margin:8px 0}}
strong{{display:block;font-size:18px}}summary{{cursor:pointer;font-weight:bold}}
a,b,.add{{color:#007462}}.del{{color:#a22538}}pre{{white-space:pre-wrap;font:14px/1.6 monospace}}
</style><body><b>ISSUE2PR　/　本地审查</b><h1>{escape(data.get('title') or data.get('issue',''))}</h1>
{escape(data.get('issue',''))}<article>{cards}</article>这是生成时的记录。公开验证通过不代表独立验收或发布完成。
{sections}</body></html>""", encoding="utf8")
    return page


def draft(folder):
    from core.quick_cli import issue_ref
    data = result(folder)
    repo, n = issue_ref(data["issue"])
    if data["status"] != "awaiting_diff_approval":
        raise ValueError("没有通过公开验证和审查的候选")
    diff = evidence(folder, "candidate.patch")
    evidence(folder, "tests.log")
    # Never copy arbitrary issue text, model replies or logs into a public PR.
    files = [line[6:] for line in diff.splitlines() if line.startswith("+++ b/")]
    def literal(path):
        return "\x60" + re.sub(r"[^a-zA-Z0-9_./ -]", "?", path)[:180] + "\x60"
    scope = ("Focused checks only (not the entire suite)" if data.get("test_scope") == "focused"
             else "Configured public checks")
    tests = data.get("environment", {}).get("tests", [])
    row = (data.get("rounds") or [{}])[-1]
    aligned = bool(row.get("diff_sha256") == data["diff_sha256"] and row.get("public_exit") == 0)
    lines = ["## Summary", "", f"Addresses {repo}#{n}.", "", "Changed paths"]
    lines.extend("- " + literal(f) for f in files[:20])
    symbols = list(dict.fromkeys(re.findall(r"(?m)^@@ [^@\n]+@@\s*(?:async )?(?:def|class) (\w+)", diff)))
    if symbols:
        lines += ["", "Diff context: " + ", ".join(literal(s) for s in symbols[:8])]
    lines += ["", "## Verification", "", f"{scope} passed against base {data['base_commit']}."]
    if tests:
        lines.append("- Configured targets: " + ", ".join(literal(p) for p in tests[:10]))
    if aligned and type(row.get("passed")) is int and type(row.get("collected")) is int:
        lines.append(f"- {row['passed']} passed, {row['collected']} collected.")
    if aligned and data.get("repro_sha256") and row.get("repro_exit") == 0:
        lines.append("- Frozen reproduction failed on the base and passed on this patch.")
    else:
        lines.append("- No confirmed before/after reproduction in this report.")
    lines += ["", "## Review checklist", "",
              "- [ ] Check the issue requirements and edge cases beyond the tested inputs.",
              "- [ ] Verify regression coverage and run upstream CI before merge.", "",
              f"Test report SHA-256: {data['test_report_sha256']}",
              f"Patch SHA-256: {data['diff_sha256']}", "", "AI-assisted change. Please review before merging."]
    return "\n".join(lines)


def publish(folder, base, confirm, publisher=None, *, fork=None):
    from core.quick_cli import issue_ref
    from core.github import validate_branch, validate_fork
    data = result(folder)
    if not data.get("retained") or not (folder / "checkout").is_dir():
        raise ValueError("临时工作区已清理。可用 /pr 查看草稿，新任务先 /keep on")
    repo, n = issue_ref(data["issue"])
    base = validate_branch(base)
    if fork is not None:
        fork = validate_fork(repo, fork)
    body = draft(folder)
    tid = data["task_id"]
    store = TaskStore(folder / "audit.sqlite3")
    task = store.task(tid)
    if (not Path(task["workspace_path"]).resolve().is_relative_to((folder / "checkout").resolve())
            or task["base_commit"] != data["base_commit"]):
        raise ValueError("任务工作区或基线不一致")
    flow = IssueToPRWorkflow(store, folder / "checkout" / "work")
    review = store.latest_artifact(tid, "diff_review")
    pair = json.loads(review["content"])
    if (review["sha256"] != data["review_sha256"] or _digest(pair) != review["sha256"]
            or any(pair[k] != data[k] for k in ("diff_sha256", "test_report_sha256"))):
        raise ValueError("审批证据不一致")
    if task["status"] == "awaiting_diff_approval":
        preview = evidence(folder, "candidate.patch") + "\n" + evidence(folder, "tests.log")
        if not confirm(preview, "approve " + review["sha256"][:12]):
            return "未批准变更"
        flow.approve_diff(tid, review["sha256"], "local-user", "approved")
    if store.task(tid)["status"] in {"approved_for_pr", "publish_rejected"}:
        flow.prepare_draft_pr(tid, repository=repo, base_branch=base, head_branch=f"fix-{n}-{tid[:8]}",
                              title=f"Fix #{n} " + " ".join(data.get("title","").split())[:180],
                              body=body, fork_repository=fork)
    req = store.latest_artifact(tid, "draft_pr_request")
    obj = json.loads(req["content"])
    if (_digest(obj) != req["sha256"] or obj["repository"] != repo or obj["base_branch"] != base
            or obj.get("fork_repository") != fork
            or obj["diff_review_sha256"] != review["sha256"]):
        raise ValueError("发布请求与所选目标不符")
    preview = f"推送 {fork or repo}:{obj['head_branch']} → 创建 Draft PR 到 {repo}:{base}\n"
    if not confirm(preview + req["content"], "publish " + req["sha256"][:12]):
        return "未发布"
    if store.task(tid)["status"] == "awaiting_publish_approval":
        flow.approve_publish(tid, req["sha256"], "local-user", "approved")
    return str(flow.publish_draft_pr(tid, req["sha256"], publisher=publisher))
