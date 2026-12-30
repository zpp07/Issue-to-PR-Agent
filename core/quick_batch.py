"""Sequential local batches. An existing claim is never automatically re-executed."""
import json
import sys
import html
from pathlib import Path
from types import SimpleNamespace

from core.contribution import shortlist
from core.discovery import repository_name
from core import quick_auth
from core.github import GitHubAPI


def register(subs, parent, positive):
    scan = subs.add_parser("scan", help="筛选公开 Issue")
    scan.add_argument("repo")
    scan.add_argument("--no-pr", action="store_true", help="只显示搜索完整且未发现 PR 正文引用的候选")
    batch = subs.add_parser("batch", parents=[parent], add_help=False, help="批量生成本地候选")
    batch.add_argument("--limit", type=positive, default=3)
    batch.add_argument("--from-json", type=Path, help="GitHub Issue 快照数组")
    resume = subs.add_parser("resume", help="仅继续未开始的批次任务")
    resume.add_argument("directory", type=Path)
    resume.add_argument("--allow-model", action="store_true", help="允许继续未启动的付费任务")


def report(folder, queue):
    rows = []
    for issue in queue:
        name = str(issue["number"])
        job = folder / name
        path = job / "result.json"
        state = json.loads(path.read_text(encoding="utf8")) if path.exists() else {
            "status": "interrupted" if job.exists() else "pending"}
        usage = state.get("usage", {})
        rows.append(dict(number=name, url=issue["html_url"], status=state["status"],
                         level=state.get("level", "—"), tokens=usage.get("tokens", 0),
                         rmb=usage.get("estimated_rmb", 0), unknown=usage.get("unknown", 0),
                         seconds=state.get("elapsed_seconds", 0), patch=bool(state.get("patch"))))
    (folder / "summary.json").write_text(json.dumps(rows, indent=2), encoding="utf8")
    table = ["# 批次审查", "", "|Issue|状态|证据|Tokens|估算元|秒|产物|",
             "|---|---|---|---:|---:|---:|---|"]
    for r in rows:
        n = r["number"]
        link = f"[补丁]({n}/candidate.patch)" if r["patch"] else "—"
        table.append(f"|[#{n}]({r['url']})|{r['status']}|{r['level']}|{r['tokens']}|"
                     f"{r['rmb']:.4f}|{r['seconds']}|{link}|")
    (folder / "review.md").write_text("\n".join(table)+"\n", encoding="utf8")
    pages = []
    for row in rows:
        n = row["number"]
        link = f'<a href="{n}/candidate.patch" download>下载补丁</a>' if row["patch"] else ""
        if (folder / n / "result.json").is_file():
            link += f' <a href="{n}/result.json">详情</a>'
        pages.append(f'<tr><td><a href="{html.escape(row["url"])}">#{n}</a></td>'
                     f'<td>{html.escape(row["status"])}</td><td>{html.escape(row["level"])}</td>'
                     f'<td>{row["tokens"]:,}</td><td>{row["rmb"]:.3f}</td>'
                     f'<td>{row["seconds"]:.1f}</td><td>{link}</td></tr>')
    page = """<!doctype html><html lang="zh"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>Issue-to-PR · 本地审查</title><style>
    body{background:#f6f6f2;color:#21362e;font:16px system-ui;margin:7vw auto;width:90%;max-width:1100px}
    div{overflow:auto}table{border-collapse:collapse;width:100%;background:white;white-space:nowrap}
    td,th{text-align:left;padding:16px;border-bottom:1px solid #deded7}a{color:#09624e}
    </style><h1>候选补丁审查</h1><p>仅限本地 · 尚未发布 · L3 表示冻结用例先失败后通过，且公开回归通过。</p>
    <div><table><tr><th>Issue</th><th>流程状态</th><th>证据</th><th>Tokens</th>
    <th>估算元</th><th>秒</th><th>产物</th></tr>"""
    (folder / "index.html").write_text(page+"".join(pages)+"</table></div></html>", encoding="utf8")
    return rows


def run(args, run_one, issue_ref):
    if args.command == "scan":
        result = shortlist(quick_auth.reader(), args.repo, strict=args.no_pr)
        if args.no_pr and not result:
            print("本轮没有可确认的候选。去掉 --no-pr 查看 PR 和查询状态。", file=sys.stderr)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    resume = args.command == "resume"
    if resume:
        allow_model = args.allow_model
        folder = args.directory.resolve()
        spec = json.loads((folder / "queue.json").read_text(encoding="utf8"))
        args = SimpleNamespace(**spec["options"])
        if args.repro:
            raise ValueError("批次不接受外部复现路径")
        queue = spec["issues"]
    else:
        if args.repro or args.inspect_only or not (args.auto or args.check):
            raise ValueError("批次请指定 --auto 或 --check；每题独立复现使用 --reproduce")
        repo = repository_name(args.url)
        if args.from_json:
            queue = json.loads(args.from_json.read_text(encoding="utf-8-sig"))[:args.limit]
        else:
            api = quick_auth.reader()
            picks = shortlist(api, repo, min(5, args.limit), strict=True, node_image=getattr(args, "node_image",None))
            if not picks:
                raise ValueError("没有通过 PR 预筛的候选，请用 scan 核查。未启动模型")
            queue = [api.get_issue(repo, item["number"]) for item in picks]
        folder = args.output.resolve()
        spec = dict(options=vars(args), issues=queue)
    repo = repository_name(args.url)
    if not queue or len(set(i["number"] for i in queue)) != len(queue):
        raise ValueError("批次为空或编号重复")
    for i in queue:
        if (type(i["number"]) is not int or issue_ref(i["html_url"]) != (repo, i["number"])
                or i["repository"] != repo or not all(isinstance(i[k], str) for k in ("body","title","state"))):
            raise ValueError("Issue 快照与仓库不匹配")
    if not resume:
        import uuid
        folder = folder / ("batch-" + getattr(args, "batch_id", uuid.uuid4().hex[:12]))
        folder.mkdir(parents=True)
        (folder / "queue.json").write_text(json.dumps(spec, default=str, ensure_ascii=False), encoding="utf8")
    print(folder, flush=True)
    rows = report(folder, queue)
    if resume and not args.check and not allow_model and any(r["status"] == "pending" for r in rows):
        raise ValueError("已刷新审查页，继续未开始的付费任务请加 --allow-model")
    for issue, row in zip(queue, rows.copy()):
        if row["status"] != "pending":
            continue
        budget = args.budget - sum(r["rmb"] for r in rows)
        tokens = args.token_limit - sum(r["tokens"] for r in rows)
        if budget <= 0 or tokens <= 0 or any(r["unknown"] or r["status"] == "interrupted" for r in rows):
            print("额度不足、未知用量或中断任务待核实，停止批次")
            return 1
        job = SimpleNamespace(**vars(args))
        job.issue, job.url, job.budget, job.token_limit = issue, issue["html_url"], budget, tokens
        if (folder / row["number"]).exists():
            raise RuntimeError("任务已被其他进程认领")
        code = run_one(job, folder / row["number"])
        rows = report(folder, queue)
        if code == 2:
            return 2
    return int(any(r["status"] not in ("collection_passed", "awaiting_diff_approval") for r in rows))
