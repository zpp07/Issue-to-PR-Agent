"""Local issue classification, hard admission decisions and descriptive estimates."""
import re
from core.quick_insights import jobs

KINDS = [
    ("缺陷", r"\b(bug|regression|fails?|incorrect|crash|broken)\b|报错|异常|错误"),
    ("文档", r"\b(doc[s]?|documentation|readme|typo)\b|文档"),
    ("性能", r"\b(perf|performance|slow|speedup|optimize)\b|性能|耗时"),
    ("重构", r"\b(refactor|restructure)\b|重构"),
    ("功能", r"\b(feature|enhancement|support|implement|add|allow)\b|支持|新增"),
]
NODE = re.compile(r"\b(typescript|javascript|node\.js|npm|jest|vitest)\b|\.[cm]?[jt]sx?\b", re.I)
OTHER = re.compile(r"\b(golang|rust|java|kotlin|ruby)\b|\.(go|rs|java|kt|rb)\b", re.I)


def expectations(issue):
    """Extract explicit expected behavior for manual review. Ignore fenced snippets."""
    lines, active, fence = [], False, ""
    for raw in (issue.get("body") or "")[:24000].splitlines():
        line = raw.strip()
        if fence:
            if line.startswith(fence):
                fence = ""
            continue
        if line.startswith(("\x60\x60\x60", "~~~")):
            fence = line[:3]
            continue
        match = re.match(r"^#*\s*\**(?:expected(?: behavio[u]?r| result| output)?|acceptance criteria|预期(?:结果|行为)?|验收标准)\**(?:\s*[:：]\s*(.*))?$", line, re.I)
        if match:
            active, line = True, (match[1] or "").strip()
        elif line.startswith("#") or re.match(r"^(actual|steps|实际)\b", line, re.I):
            active = False
        if active and line:
            item = re.sub(r"^(?:[-*] |\d+[.)] )", "", line).strip()[:240]
            if item and item not in lines:
                lines.append(item)
        if len(lines) == 10:
            break
    return lines


def classify(issue, node_image=None):
    title = issue["title"][:512]
    body = (issue.get("body") or "")[:24000]
    kind = next((name for name, rx in KINDS if re.search(rx, title, re.I)), "待确认")
    criteria = [s.strip()[:240] for s in re.findall(r"(?m)^\s*[-*] \[ \]\s+(.+)$", body)][:40]
    if kind == "待确认" and re.search(r"\b(incorrectly|unexpected|accepts? (?:invalid|out-of-range)|overflow\w*|traceback)\b", title, re.I):
        kind = "缺陷"
    if kind == "待确认" and criteria:
        kind = "功能"
    stack = "python"
    if NODE.search(title) or (not re.search(r"python|\.py\b", title, re.I) and
                             re.search(r"\b(?:npm run|clients/typescript/|vitest run|npx jest)\b", body, re.I)):
        stack = "node"
    if OTHER.search(title):
        stack = "other"
    blocks, warnings = [], []
    if "pull_request" in issue:
        blocks.append(("unsupported_task", "PR 不能作为 Issue 运行"))
    if issue.get("state", "open") != "open":
        blocks.append(("issue_closed", "已关闭，请先核实当前版本"))
    if stack == "other":
        blocks.append(("unsupported_stack", "非 Python 技术栈，当前没有适配的验证器"))
    if stack == "node" and not re.fullmatch("sha256:[0-9a-f]{64}", node_image or ""):
        blocks.append(("unsupported_stack", "非 Python 任务，需要通过 /node-image 或 --node-image 指定可信 Node 镜像摘要"))
    if kind == "文档":
        blocks.append(("unsupported_task", "文档任务暂不能用源码修复策略验收"))
    text = title + "\n" + body
    if re.search(r"\b(?:cuda|gpu|postgresql|redis|kubernetes|external service)\b", text, re.I):
        warnings.append("可能依赖外部资源或服务")
    if kind in ("待确认","缺陷") and not criteria and not re.search(
            r"reproduc|traceback|pytest|expected|复现|预期|\x60{3}", text, re.I):
        warnings.append("题面缺少明确复现线索")
    if kind == "性能":
        warnings.append("功能回归无法证明性能提升，需要独立基准")
    if kind == "重构":
        warnings.append("需核实既有行为是否保持，优先运行完整回归")
    return dict(status=blocks[0][0] if blocks else "issue_loaded", stack=stack, kind=kind,
                criteria=criteria, blocks=[b[1] for b in blocks], warnings=warnings)


def overview(d, *, expand=False):
    checks = d["criteria"]
    lines = [f"{d['status']} · {d['kind']} · {d['stack']} · 题面勾选项 {len(checks)} 条",
             *d["blocks"], *d["warnings"]]
    if expand:
        lines += [f"{n}. {s}" for n, s in enumerate(checks, 1)]
    if d["blocks"]:
        lines.append("未启动修复。/criteria 查看验收项，/related 搜索 PR，/recommend 换题")
    return "\n".join(lines)


def suggest(d, prior):
    if len(d["criteria"]) >= 4 or d["kind"] in ("性能","重构") or d["stack"] == "node":
        return "quality"
    if (d["kind"] == "缺陷" and not d["warnings"] and prior.get("test_scope") == "focused"
            and 0 < prior.get("baseline_collected", 0) <= 200):
        return "economy"
    return "balanced"


def forecast(root, issue, mode, model, prior):
    d = classify(issue)
    count = len(d["criteria"])
    if prior.get("issue","").lower() != issue["html_url"].lower():
        prior = {}
    suggestion = suggest(d, prior)
    lines = [f"建议 {suggestion} · 依据任务类型和 {count} 条题面勾选项，配置模式 {mode}"]
    if mode == "auto":
        mode = suggestion
    if prior.get("tests"):
        lines.append("预检入口 " + "、".join(prior["tests"][:5])[:360])
    url = issue["html_url"].lower()
    if prior.get("issue","").lower() != url:
        return "\n".join(lines + ["未完成同题预检，测试规模、费用和时长未知"])
    lines.append(f"上次预检 {prior['baseline_collected']} 项 · {prior['elapsed_seconds']:.1f}s")
    rows = [r for r in jobs(root) if r["issue"].lower().split("/issues/")[0] == url.split("/issues/")[0]
            and r.get("mode") == mode and r.get("model") == model
            and r.get("test_scope") == prior["test_scope"] and r.get("usage", {}).get("calls")
            and not r["usage"].get("unknown") and "elapsed_seconds" in r
            and all(k in r["usage"] for k in ("estimated_rmb","tokens"))]
    if len(rows) < 5:
        return "\n".join(lines + [f"同仓库、模型、模式和范围类型仅 {len(rows)} 条记录，低于 5 条，不估价"])
    lines.append(f"历史中间 50% 范围，含失败，共 {len(rows)} 条，非本题报价")
    for field, label in [("estimated_rmb","¥"),("tokens","tokens"),("elapsed_seconds","秒")]:
        vals = sorted(r.get(field,r["usage"].get(field)) for r in rows)
        lines.append(f"{label} {vals[(len(rows)-1)//4]:.3f}–{vals[3*(len(rows)-1)//4]:.3f}")
    return "\n".join(lines)


def require_runtime(paid):
    import os
    from core.quick_doctor import _probe
    from core.sandbox import DockerSandbox
    if _probe(DockerSandbox().docker_binary, "info", "--format", "{{.OSType}}") != "linux":
        raise RuntimeError("Docker Linux 引擎不可用。请启动 Docker Desktop，/doctor 就绪后重新 /go")
    if paid and not os.getenv("DEEPSEEK_API_KEY", "").strip():
        raise RuntimeError("缺少模型密钥，请配置 DEEPSEEK_API_KEY 后重新启动。/go 可免费预检")
