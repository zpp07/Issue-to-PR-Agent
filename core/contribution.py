"""Read-only GitHub hints. Search hits are leads, not proof of linked PRs."""
from base64 import b64decode
from binascii import Error as Base64Error
import re
from urllib.parse import urlencode

from core.discovery import recommend_issues, repository_name
from core.github import GitHubError, validate_repository


class PartialResult(str):
    """Display available evidence without asking the model to retry a failed lookup."""


def cached_issue(row):
    return (f"#{row['number']} {row['title']}（列表快照，当前状态及负责人未知）\n"
            + row["url"] + "\n" + "、".join(row["reasons"]) + "\n" + row["excerpt"])


def _search(api, repo, number):
    query = urlencode({"q": f"repo:{repo} is:pr in:body {number}", "per_page": 30})
    rows = api._request("GET", "/search/issues?" + query)
    # Numeric search also finds other tickets, versions and unrelated numbers.
    reference = re.compile(
        rf"(?<![\w./-])(?:{re.escape(repo)})?#{number}\b|"
        rf"https?://github\.com/{re.escape(repo)}/issues/{number}\b", re.I)
    hits = [p for p in rows["items"] if reference.search(p.get("body") or "")]
    incomplete = (rows.get("incomplete_results", False)
                  or rows.get("total_count", 0) > len(rows["items"])
                  or any("body" not in p for p in rows["items"]))
    return hits, incomplete


def shortlist(api, repo, limit=5, *, strict=False, node_image=None):
    """At most eight searches. Unknown results never enter an automatic queue."""
    repo = repository_name(repo)
    groups = {"no_match": [], "unknown": [], "referenced": []}
    error = None
    from core.quick_admission import classify
    for row in recommend_issues(api, repo, limit=8):
        d = classify({"title":row["title"], "body":row.get("excerpt", "")}, node_image)
        row["warnings"] = d["blocks"] + d["warnings"]
        if row["warnings"]:
            row["reasons"].extend(row["warnings"])
        if strict and d["blocks"]:
            continue
        hits, incomplete = [], True
        if error is None:
            try:
                hits, incomplete = _search(api, repo, row["number"])
            except GitHubError as exc:
                error = str(exc)
        status = "referenced" if hits else "unknown" if incomplete else "no_match"
        pulls = [{"number": int(p["number"]), "state": p["state"]} for p in hits]
        row.update(pr_status=status, related_prs=pulls)
        if hits:
            reason = "已有 PR 提及 " + ", ".join(f"#{p['number']} ({p['state']})" for p in pulls)
        elif incomplete:
            reason = "PR 未知 · " + (error or "搜索结果不完整")
        else:
            reason = "未检索到 PR 正文引用，仍需核实"
        row["reasons"].insert(0, reason)
        groups[status].append(row)
        if len(groups["no_match"]) >= limit:
            break
    if strict:
        return groups["no_match"][:limit]
    return (groups["no_match"] + groups["unknown"] + groups["referenced"])[:limit]


def related(api, repo, number):
    hits, incomplete = _search(api, repo, number)
    lines = ["可能相关的 PR（正文搜索，不能排除遗漏）"]
    lines.extend(f"https://github.com/{repo}/pull/{int(p['number'])} {p['state']} {p['title']}"
                 for p in hits)
    if incomplete:
        lines.append("搜索不完整")
    elif not hits:
        lines.append("未检索到相关正文，不代表没有 PR")
    return "\n".join(lines)


def _guide(api, repo):
    for name in ("CONTRIBUTING.md", ".github/CONTRIBUTING.md", "docs/CONTRIBUTING.md"):
        try:
            doc = api._request("GET", f"/repos/{repo}/contents/{name}")
            if doc.get("encoding") == "base64":
                encoded = doc.get("content")
                if not isinstance(encoded, str) or not encoded or len(encoded) > 2_000_000:
                    return "贡献指南为空或过大，未读取"
                text = b64decode("".join(encoded.split()), validate=True).decode("utf8", "replace")
                return name + "\n" + text[:1400]
        except (ValueError, Base64Error, AttributeError):
            return "贡献指南内容格式无效，已保留其他分析结果"
        except GitHubError as exc:
            if "HTTP 404" not in str(exc):
                return f"贡献指南读取失败，{exc}"
    return "常用路径未读取到贡献指南"


def inspect_list(api, repo, items):
    """Keep the displayed order and selection. Stop on the first search error."""
    repo = validate_repository(repo)
    lines = []
    search_error = None
    for i, row in enumerate(items, 1):
        lines.append(f"@{i} " + cached_issue(row))
        if search_error:
            lines.append("关联 PR 未知，本次已暂停后续搜索")
            continue
        try:
            lines.append(related(api, repo, int(row["number"])))
        except GitHubError as exc:
            search_error = exc
            lines.append(f"关联 PR 未知，{exc}")
    if search_error:
        return PartialResult("\n".join(lines))
    lines.append(_guide(api, repo))
    return "\n".join(lines)


def inspect_issue(api, repo, number):
    repo = validate_repository(repo)
    number = int(number)
    item = api._request("GET", f"/repos/{repo}/issues/{number}")
    if "pull_request" in item or item["number"] != number:
        raise ValueError("请指定 Issue")
    lines = [f"{repo}#{number} {item['title']} · {item['state']}",
             "负责人 " + (", ".join(a["login"] for a in item["assignees"]) or "暂无"
                       if "assignees" in item else "未知"),
             (item.get("body") or "")[:1200]]
    try:
        lines.append(related(api, repo, number))
    except GitHubError as exc:
        lines.append(f"关联 PR 未知，{exc}")
        return PartialResult("\n".join(lines))
    lines.append(_guide(api, repo))
    return "\n".join(lines)
