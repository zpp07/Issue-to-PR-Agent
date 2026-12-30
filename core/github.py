"""Minimal GitHub Issue/Draft-PR integration with explicit publication inputs."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener

from core.candidate import candidate, committed_diff, git_run as _git


REPOSITORY_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
BRANCH_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,199}$")


class GitHubError(RuntimeError):
    """GitHub or publication operation failed without exposing credentials."""

    temporary = False


def validate_repository(repository: str) -> str:
    repository = repository.strip()
    if repository.endswith(".git"):
        repository = repository[:-4]
    if not REPOSITORY_RE.fullmatch(repository) or ".." in repository:
        raise ValueError("repository 必须是 owner/name")
    return repository


def validate_branch(branch: str) -> str:
    branch = branch.strip()
    if (
        not BRANCH_RE.fullmatch(branch)
        or ".." in branch
        or "//" in branch
        or branch.endswith(("/", ".", ".lock"))
        or branch.startswith("/")
        or "@{" in branch
    ):
        raise ValueError("分支名不合法")
    return branch


def validate_fork(repository: str, fork: str) -> str:
    fork = validate_repository(fork)
    owner, name = fork.split("/")
    if (not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9-]*", owner) or name == "."
            or owner.lower() == repository.split("/")[0].lower()):
        raise ValueError("需要不同于上游的个人 Fork，格式为 owner/repo")
    return fork


def _check_fork_pr(pr, repository, fork, branch):
    head, base = pr.get("head") or {}, pr.get("base") or {}
    if (head.get("ref") != branch
            or (head.get("repo") or {}).get("full_name", "").lower() != fork.lower()
            or (base.get("repo") or {}).get("full_name", "").lower() != repository.lower()):
        raise GitHubError("Draft PR 来源或目标仓库与审批不一致")


def repository_from_remote(remote_url: str) -> str:
    value = remote_url.strip()
    if value.startswith("git@github.com:"):
        return validate_repository(value.split(":", 1)[1])
    parsed = urlparse(value)
    if (parsed.hostname != "github.com" or parsed.scheme not in {"https", "ssh"}
            or parsed.password or parsed.query or parsed.fragment or parsed.params
            or parsed.port is not None
            or (parsed.scheme == "https" and parsed.username is not None)
            or (parsed.scheme == "ssh" and parsed.username != "git")):
        raise ValueError("当前发布器只允许 github.com remote")
    return validate_repository(parsed.path.strip("/"))


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class GitHubAPI:
    def __init__(self, token: str | None = None, *, api_url: str = "https://api.github.com", opener=None):
        self._token = token
        self.api_url = api_url.rstrip("/")
        self._opener = opener or build_opener(_NoRedirect())

    @classmethod
    def from_env(cls) -> "GitHubAPI":
        return cls(os.environ.get("GITHUB_TOKEN"))

    def require_write_auth(self) -> None:
        if not self._token:
            raise GitHubError("创建 Draft PR 需要通过环境变量 GITHUB_TOKEN 提供 token")

    def verify_fork(self, repository: str, fork: str) -> None:
        self.require_write_auth()
        repository = validate_repository(repository)
        fork = validate_fork(repository, fork)
        user = self._request("GET", "/user")
        info = self._request("GET", f"/repos/{fork}")
        if (not user.get("id") or user["id"] != info.get("owner", {}).get("id")
                or info.get("full_name", "").lower() != fork.lower()
                or info.get("fork") is not True or info.get("archived") is not False
                or info.get("private") is not False
                or (info.get("parent") or {}).get("full_name", "").lower() != repository.lower()):
            raise GitHubError("请指定当前账号名下、直接派生自目标仓库的公开可用 Fork")

    def _request(self, method: str, path: str, payload: dict[str, Any] | None = None) -> Any:
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "issue-to-pr-agent",
        }
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        request = Request(f"{self.api_url}{path}", data=data, headers=headers, method=method)
        try:
            with self._opener.open(request, timeout=30) as response:
                return json.loads(response.read().decode("utf-8"))
        except HTTPError as exc:
            # GitHub error bodies do not need to be echoed; they may contain user data.
            message = f"GitHub API {method} {path} 返回 HTTP {exc.code}"
            if exc.code in (403, 429):
                info = exc.headers or {}
                if info.get("X-RateLimit-Remaining") == "0":
                    message += "，GitHub 配额耗尽"
                    reset = info.get("X-RateLimit-Reset", "")
                    if re.fullmatch(r"[0-9]{1,10}", reset):
                        when = datetime.fromtimestamp(int(reset), timezone.utc).astimezone()
                        message += f"，重置时间 {when:%m-%d %H:%M:%S %z}"
                elif exc.code == 429:
                    message += "，请求受限"
                else:
                    message += "，访问被拒，未确认是否限流"
                delay = info.get("Retry-After", "")
                if re.fullmatch(r"[0-9]{1,9}", delay):
                    message += f"，请等待 {delay} 秒"
                if not self._token:
                    message += "，当前为匿名访问，可配置只读 GITHUB_TOKEN"
            error = GitHubError(message)
            error.temporary = (exc.code == 429 or exc.code in (502, 503, 504)
                               or (exc.code == 403 and info.get("X-RateLimit-Remaining") == "0"))
            raise error from exc
        except (URLError, TimeoutError, json.JSONDecodeError) as exc:
            error = GitHubError(f"GitHub API {method} {path} 调用失败：{type(exc).__name__}")
            error.temporary = isinstance(exc, (URLError, TimeoutError))
            raise error from exc

    def get_issue(self, repository: str, number: int) -> dict[str, Any]:
        repository = validate_repository(repository)
        if int(number) <= 0:
            raise ValueError("issue number 必须为正整数")
        result = self._request("GET", f"/repos/{repository}/issues/{int(number)}")
        if "pull_request" in result:
            raise ValueError("给定编号是 Pull Request，不是 Issue。用 /issues 3 筛选开放问题")
        return self._issue(repository, result)

    @staticmethod
    def _issue(repository: str, result: dict) -> dict[str, Any]:
        return {
            "repository": repository,
            "number": int(result["number"]),
            "title": str(result.get("title") or "").strip(),
            "body": str(result.get("body") or "").strip(),
            "html_url": str(result.get("html_url") or ""),
            "state": str(result.get("state") or ""),
        }

    def list_open_issues(self, repository: str) -> list[dict[str, Any]]:
        repository = validate_repository(repository)
        query = urlencode({"state": "open", "sort": "updated", "per_page": 50})
        results = self._request("GET", f"/repos/{repository}/issues?{query}")
        if not isinstance(results, list):
            raise GitHubError("GitHub 未返回 Issue 列表")
        return [{**self._issue(repository, row),
                 "labels": [label["name"] for label in row.get("labels", [])],
                 "assigned": bool(row.get("assignees"))}
                for row in results if isinstance(row, dict) and "pull_request" not in row
                and row.get("state") == "open"]

    def find_open_pull(self, repository: str, owner: str, branch: str) -> dict[str, Any] | None:
        repository = validate_repository(repository)
        query = urlencode({"state": "open", "head": f"{owner}:{branch}"})
        result = self._request("GET", f"/repos/{repository}/pulls?{query}")
        return result[0] if result else None

    def create_draft_pr(self, repository: str, *, title: str, body: str,
                        head: str, base: str, fork_repository: str | None = None) -> dict[str, Any]:
        self.require_write_auth()
        repository = validate_repository(repository)
        source = head
        if fork_repository is not None:
            owner = validate_fork(repository, fork_repository).split("/")[0]
            source = f"{owner}:{validate_branch(head)}"
        result = self._request("POST", f"/repos/{repository}/pulls", {
            "title": title, "body": body, "head": source, "base": base, "draft": True,
        })
        if result.get("draft") is not True:
            raise GitHubError("GitHub 未返回 draft=true，拒绝把结果视为已完成")
        actual_head, actual_base = result.get("head") or {}, result.get("base") or {}
        if fork_repository is not None:
            _check_fork_pr(result, repository, fork_repository, head)
        if actual_head.get("ref") != head or actual_base.get("ref") != base:
            raise GitHubError("GitHub 返回的 Draft PR 分支与请求不一致")
        return {
            "number": int(result["number"]),
            "html_url": str(result["html_url"]),
            "draft": True,
            "head": head,
            "base": base,
            "commit": actual_head.get("sha"),
        }


def _diff(repo: Path, base_commit: str) -> str:
    return candidate(repo, base_commit).diff


@dataclass
class GitHubDraftPRPublisher:
    api: GitHubAPI

    def publish(self, *, workspace: str | Path, base_commit: str,
                request: dict[str, Any], expected_diff_sha256: str) -> dict[str, Any]:
        # Fail before any branch/commit/push mutation when publication credentials
        # are unavailable.
        self.api.require_write_auth()
        repo = Path(workspace).resolve()
        repository = validate_repository(request["repository"])
        base_branch = validate_branch(request["base_branch"])
        head_branch = validate_branch(request["head_branch"])
        remote = str(request.get("remote") or "origin")
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", remote):
            raise ValueError("remote 名称不合法")

        patch = candidate(repo, base_commit)
        if (not patch.diff or hashlib.sha256(patch.diff.encode("utf-8")).hexdigest() != expected_diff_sha256
                or request.get("candidate_tree", patch.tree) != patch.tree):
            raise GitHubError("发布前 diff 已变化，旧审批失效")

        push_urls = _git(repo, ["remote", "get-url", "--push", "--all", remote]).stdout.splitlines()
        if len(push_urls) != 1 or repository_from_remote(push_urls[0]).lower() != repository.lower():
            raise GitHubError("发布请求中的 repository 与 Git remote 不一致")
        fork = request.get("fork_repository")
        destination = push_urls[0]
        if fork is not None:
            fork = validate_fork(repository, fork)
            self.api.verify_fork(repository, fork)
            destination = f"https://github.com/{fork}.git"
            # A literal push URL is still subject to Git's URL rewrite rules.
            rules = _git(repo, ["config", "-z", "--get-regexp",
                                r"^url\..*\.(pushinsteadof|insteadof)$"], check=False)
            if rules.returncode not in (0, 1) or any(
                    destination.startswith(rule.partition("\n")[2])
                    for rule in rules.stdout.split("\0") if rule):
                raise GitHubError("Fork 推送 URL 被重写，停止发布")

        head_commit = _git(repo, ["rev-parse", "HEAD"]).stdout.strip()
        branch_result = _git(repo, ["symbolic-ref", "--quiet", "--short", "HEAD"], check=False)
        current_branch = branch_result.stdout.strip() if branch_result.returncode == 0 else None
        if head_commit == base_commit:
            if current_branch is None:
                _git(repo, ["checkout", "-b", head_branch])
            elif current_branch != head_branch:
                raise GitHubError("基础提交已位于其他分支，拒绝覆盖")
            _git(repo, ["read-tree", patch.tree])
            _git(repo, ["commit", "-m", request["commit_message"]])
        elif current_branch != head_branch:
            raise GitHubError("任务 worktree 已位于其他提交或分支，拒绝发布")

        head_commit = _git(repo, ["rev-parse", "HEAD"]).stdout.strip()
        if (_git(repo, ["rev-parse", f"{head_commit}^"]).stdout.strip() != base_commit
                or _git(repo, ["rev-parse", f"{head_commit}^{{tree}}"]).stdout.strip() != patch.tree
                or hashlib.sha256(committed_diff(repo, base_commit, head_commit).encode("utf-8")).hexdigest()
                != expected_diff_sha256):
            raise GitHubError("commit 后 diff 与审批对象不一致")

        owner = (fork or repository).split("/", 1)[0]
        existing = self.api.find_open_pull(repository, owner, head_branch)
        if existing:
            if fork is not None:
                _check_fork_pr(existing, repository, fork, head_branch)
            if existing.get("draft") is not True:
                raise GitHubError("相同分支已有非 Draft PR，拒绝复用")
            existing_base = (existing.get("base") or {}).get("ref")
            if existing_base != base_branch:
                raise GitHubError("相同分支的 Draft PR 指向不同 base branch")
            if existing.get("title") != request["title"]:
                raise GitHubError("已有 Draft PR 的标题与审批对象不一致")
            if existing.get("body") != request["body"]:
                raise GitHubError("已有 Draft PR 的正文与审批对象不一致")
            if (existing.get("head") or {}).get("sha") != head_commit:
                raise GitHubError("已有 Draft PR 的提交与已审批提交不一致")
            result = {
                "number": int(existing["number"]),
                "html_url": str(existing["html_url"]),
                "draft": True,
                "head": head_branch,
                "base": base_branch,
                "reused": True,
            }
        else:
            _git(repo, ["push", destination, f"{head_commit}:refs/heads/{head_branch}"])
            result = self.api.create_draft_pr(
                repository, title=request["title"], body=request["body"],
                head=head_branch, base=base_branch,
                **({"fork_repository": fork} if fork is not None else {}),
            )
            if result.get("commit") != head_commit:
                raise GitHubError("新建 Draft PR 的提交与已审批提交不一致")
            result["reused"] = False
        result["commit"] = head_commit
        result["repository"] = repository
        return result
