"""Read-only GitHub hints. Search hits are leads, not proof of linked PRs."""
from base64 import b64decode
from urllib.parse import urlencode

from core.github import GitHubError, validate_repository


class PartialResult(str):
    """Display available evidence without asking the model to retry a failed lookup."""


def cached_issue(row):
    return (f"#{row['number']} {row['title']}（列表快照，当前状态及负责人未知）\n"
            + row["url"] + "\n" + "、".join(row["reasons"]) + "\n" + row["excerpt"])


def _pulls(api, repo, number):
    query = urlencode({"q": f"repo:{repo} is:pr in:body #{number}", "per_page": 5})
    rows = api._request("GET", "/search/issues?" + query)
    lines = ["可能相关的 PR（正文搜索，不能排除遗漏）"]
    lines.extend(f"https://github.com/{repo}/pull/{int(p['number'])} {p['state']} {p['title']}"
                 for p in rows["items"])
    if rows.get("incomplete_results"):
        lines.append("搜索不完整")
    elif not rows["items"]:
        lines.append("未检索到相关正文，不代表没有 PR")
    return "\n".join(lines)


def _guide(api, repo):
    for name in ("CONTRIBUTING.md", ".github/CONTRIBUTING.md", "docs/CONTRIBUTING.md"):
        try:
            doc = api._request("GET", f"/repos/{repo}/contents/{name}")
            if doc.get("encoding") == "base64":
                return name + "\n" + b64decode(doc["content"][:4000]).decode("utf8","replace")[:1400]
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
            lines.append(_pulls(api, repo, int(row["number"])))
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
        lines.append(_pulls(api, repo, number))
    except GitHubError as exc:
        lines.append(f"关联 PR 未知，{exc}")
        return PartialResult("\n".join(lines))
    lines.append(_guide(api, repo))
    return "\n".join(lines)
