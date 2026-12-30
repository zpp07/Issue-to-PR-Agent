"""Shared public Issue reads and local-only quick runner configuration."""
from __future__ import annotations

from dataclasses import replace
import hashlib
import json
from pathlib import Path
import re
import time
import uuid

from core.candidate import git_run
from core.github import GitHubAPI, GitHubError


def checked_issue(data, repo, number):
    if (not isinstance(data, dict) or "pull_request" in data
            or type(data.get("number")) is not int or data["number"] != number
            or not isinstance(data.get("repository", repo), str)
            or data.get("repository", repo).lower() != repo.lower()
            or not isinstance(data.get("html_url"), str)
            or data["html_url"].lower() != f"https://github.com/{repo}/issues/{number}".lower()
            or not isinstance(data.get("title"), str) or not data["title"].strip()
            or "body" not in data or not isinstance(data["body"], (str, type(None)))
            or data.get("state") not in ("open", "closed")):
        raise ValueError("Issue 快照格式无效或与输入链接不符")
    return GitHubAPI._issue(repo, data)


def read_issue_snapshot(path, repo, number):
    if not path.is_file() or path.stat().st_size > 1024 * 1024:
        raise ValueError("Issue 快照必须是 1 MiB 以内的 JSON 文件")
    return checked_issue(json.loads(path.read_text(encoding="utf-8-sig")), repo, number)


def issue_bytes(issue):
    return (json.dumps(issue, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")


def cache_path(root, repo, number):
    key = hashlib.sha256(f"{repo.lower()}#{number}".encode()).hexdigest()
    return root / ".issue-cache" / (key + ".json")


def remember_public(root, repo, number, issue):
    path = cache_path(root, repo, number)
    record = {"at": int(time.time()), "issue": checked_issue(issue, repo, number)}
    record["sha256"] = hashlib.sha256(issue_bytes(record["issue"])).hexdigest()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temp = path.with_suffix("." + uuid.uuid4().hex + ".tmp")
    temp.write_bytes(issue_bytes(record))
    temp.replace(path)


def cached_public(root, repo, number):
    path = cache_path(root, repo, number)
    try:
        if not path.is_file() or path.stat().st_size > 1024 * 1024:
            return None
        record = json.loads(path.read_bytes())
        issue = checked_issue(record["issue"], repo, number)
        at = record["at"]
        if (type(at) is int and 0 <= time.time() - at < 7 * 86400
                and hashlib.sha256(issue_bytes(record["issue"])).hexdigest() == record["sha256"]):
            return issue, at
    except (KeyError, TypeError, ValueError, OSError, RecursionError):
        pass
    return None


def resolve_issue(api, root, repo, number, *, refresh=False):
    # Never share authenticated responses through the anonymous cache.
    public = not getattr(api, "_token", None)
    cached = cached_public(root, repo, number) if public and not refresh else None
    if cached and time.time() - cached[1] < 900:
        return cached[0], dict(issue_source="cache", fetched_at=cached[1])
    try:
        issue = checked_issue(api.get_issue(repo, number), repo, number)
    except GitHubError as exc:
        if not cached or not exc.temporary:
            raise
        return cached[0], dict(issue_source="cache", fetched_at=cached[1], refresh_error=str(exc))
    info = dict(issue_source="github_api", fetched_at=int(time.time()))
    if public:
        try:
            remember_public(root, repo, number, issue)
        except OSError:
            info["cache_warning"] = "写入 Issue 缓存失败，本次使用在线结果"
    return issue, info


def source_note(info):
    if info.get("issue_source") == "cache":
        when = time.strftime("%m-%d %H:%M", time.localtime(info["fetched_at"]))
        reason = "刷新失败，" if info.get("refresh_error") else ""
        return f"{reason}使用 {when} 本地快照，最新状态未核实"
    return info.get("cache_warning", "")


def local_profile(root, repo):
    path = root / "profiles" / (repo.lower().replace("/", "--") + ".json")
    if not path.is_file():
        return {}
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if (not isinstance(data, dict) or data.get("repository") != repo.lower()
            or not re.fullmatch(r"sha256:[0-9a-f]{64}", str(data.get("image", "")))
            or data.get("python") not in ("3.10", "3.11", "3.12", "3.13")
            or type(data.get("timeout", 60)) is not int or not 1 <= data.get("timeout", 60) <= 900
            or not isinstance(data.get("focus", {}), dict)):
        raise ValueError(f"本地仓库配置无效，请检查 {path}")
    return data


def focused_environment(env, root: Path, paths):
    if (not isinstance(paths, list) or not 1 <= len(paths) <= 40
            or not all(isinstance(p, str) for p in paths) or len(set(paths)) != len(paths)):
        raise ValueError("定向验证需要 1–40 个不重复的测试文件，请检查本地配置")
    tracked = set(git_run(root, ["ls-files", "-z"]).stdout.split("\0"))
    for p in paths:
        file = root / p
        if (not re.fullmatch(r"(?:[a-zA-Z0-9_][\w.-]*/)*(?:test_[\w.-]+|[\w.-]+_test)\.py", p)
                or p not in tracked or not file.is_file() or file.resolve() != file
                or not any(p == t or p.startswith(t + "/") for t in env.tests)):
            raise ValueError(f"定向测试文件无效或不在默认测试范围内：{p!r}")
    return replace(env, tests=paths)
