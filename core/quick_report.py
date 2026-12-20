"""Local, script-free review pages and explicit human-only publication."""
import hashlib
import json
from html import escape
from pathlib import Path

from core.audit import TaskStore
from core.workflow import IssueToPRWorkflow, _digest


def result(folder):
    return json.loads((folder / "result.json").read_text(encoding="utf8"))


def evidence(folder, name):
    data = result(folder)
    key = {"candidate.patch": "diff_sha256", "tests.log": "test_report_sha256"}[name]
    raw = (folder / name).read_bytes()
    if not data.get(key) or hashlib.sha256(raw).hexdigest() != data[key]:
        raise ValueError("证据摘要缺失或内容变化，停止使用 " + name)
    return raw.decode("utf8")


def report(folder):
    data = result(folder)
    page = folder / "review.html"
    usage = data.get("usage", {})
    items = [
        ("生成时状态", data["status"]), ("验证等级", data.get("level", "—")),
        ("耗时 / 秒", data.get("elapsed_seconds", "—")),
        ("Tokens", usage.get("tokens", "—")), ("未知用量", usage.get("unknown", "—")),
        ("估算 / 元", round(usage.get("estimated_rmb", 0), 5) if usage else "—")]
    cards = "".join(f"<div>{k}<strong>{escape(str(v))}</strong></div>" for k, v in items)
    sections = ""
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
    files = [line[6:] for line in diff.splitlines() if line.startswith("+++ b/")]
    return (f"## Summary\n\nAddresses {repo}#{n}.\n\nChanged paths\n" +
            "\n".join("- " + f for f in files[:20]) +
            f"\n\n## Verification\n\nPublic checks passed against base {data['base_commit']}.\n"
            f"Test report SHA-256: {data['test_report_sha256']}\n"
            f"Patch SHA-256: {data['diff_sha256']}\n\nAI-assisted change. Please review before merging.")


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
