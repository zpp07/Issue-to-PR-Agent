"""Bounded pack cache. Always check remote HEAD, never reuse a checkout or Git config."""
from contextlib import suppress
import hashlib
from pathlib import Path
import re
import subprocess
from tempfile import NamedTemporaryFile, TemporaryDirectory
import uuid
import time
import json

from core.candidate import git_run
from core.discovery import repository_name
from core.quick_control import checkpoint

_LIMIT = 512 * 1024**2


def remote_head(directory, url, env):
    lines = git_run(directory, [
        "-c", "credential.helper=", "-c", "protocol.file.allow=never", "-c", "protocol.ext.allow=never",
        "ls-remote", "--symref", "--", url, "HEAD",
    ], timeout=15, env=env).stdout.splitlines()
    if len(lines) != 2:
        raise ValueError("无法核实远程默认分支")
    ref = re.fullmatch(r"ref: refs/heads/([^\s]+)\tHEAD", lines[0])
    head = re.fullmatch(r"([0-9a-f]{40})\tHEAD", lines[1])
    if not ref or not head or ref[1].startswith("-"):
        raise ValueError("默认分支无效")
    git_run(directory, ["check-ref-format", "refs/heads/" + ref[1]])
    return head[1], ref[1]


def restore(pack, scratch, url, head, branch, *, short_path=False):
    # Nested worktrees add .git/worktrees/<id> to the absolute Git directory.
    # The recovery scratch directory is fresh and exclusive to one job.
    root = scratch.resolve() / ("base" if short_path else uuid.uuid4().hex)
    root.mkdir()
    git_run(root, ["init", "-q"])
    git_run(root, ["config", "core.longpaths", "true"])
    git_run(root, ["config", "core.autocrlf", "false"])
    git_run(root, ["remote", "add", "--no-tags", "-t", branch, "origin", url])
    (root / ".git/shallow").write_text(head + "\n", encoding="ascii", newline="\n")
    with pack.open("rb") as stream:
        subprocess.run(["git", "index-pack", "--stdin"], cwd=root, stdin=stream,
                       capture_output=True, timeout=45, check=True)
    ref = "refs/remotes/origin/" + branch
    git_run(root, ["update-ref", ref, head])
    git_run(root, ["symbolic-ref", "refs/remotes/origin/HEAD", ref])
    git_run(root, ["checkout", "-q", "-B", branch, head], timeout=60)
    git_run(root, ["branch", "--set-upstream-to=" + ref, branch])
    if git_run(root, ["rev-parse", "HEAD"]).stdout.strip() != head:
        raise ValueError("缓存版本不匹配")
    return root


def recovery_packs(cache):
    """Prefer recent recoverable commits within the existing global byte cap."""
    keep = set()
    cutoff = time.time() - 7 * 86400
    for path in cache.parent.glob("????????????/result.json"):
        if not re.fullmatch("[0-9a-f]{12}", path.parent.name):
            continue
        try:
            if path.resolve() != path or path.stat().st_mtime < cutoff or path.stat().st_size > 4 * 1024**2:
                continue
            row = json.loads(path.read_bytes())
            if not isinstance(row, dict) or not (row.get("rounds") or row.get("unverified_tree")):
                continue
            match = re.fullmatch(r"https://github.com/([\w.-]+/[\w.-]+)/issues/\d+", str(row.get("issue")))
            if match and row.get("status") != "awaiting_diff_approval":
                key = hashlib.sha256(match[1].lower().encode()).hexdigest()
                keep.add(f"{key}-{row.get('base_commit')}.pack")
        except (OSError, ValueError, RuntimeError):
            continue
    return keep


def store_pack(root, cache, key, head):
    cache.mkdir(mode=0o700, exist_ok=True)
    with NamedTemporaryFile(dir=cache, delete=False) as stream:
        tmp = Path(stream.name)
    try:
        with tmp.open("wb") as stream:
            subprocess.run(["git", "pack-objects", "--stdout", "--revs"], cwd=root, input=b"HEAD\n",
                           stdout=stream, stderr=subprocess.PIPE, timeout=30, check=True)
        if tmp.stat().st_size > _LIMIT:
            return
        new = cache / f"{key}-{head}.pack"
        tmp.replace(new)
        size = new.stat().st_size
        keep = recovery_packs(cache)
        files = sorted(cache.glob("*.pack"), key=lambda p: (p.name in keep, p.stat().st_mtime), reverse=True)
        for path in files:
            if path == new or not re.fullmatch(r"[0-9a-f]{64}-[0-9a-f]{40}\.pack", path.name):
                continue
            if (path.name.startswith(key) and path.name not in keep) or size + path.stat().st_size > _LIMIT:
                path.unlink()
            else:
                size += path.stat().st_size
    finally:
        tmp.unlink(missing_ok=True)


def checkout(repo, scratch, cache, env, clone, summary, refresh=False):
    url = f"https://github.com/{repository_name(repo)}.git"
    key = hashlib.sha256(repo.lower().encode()).hexdigest()
    summary["repository_cache"] = "refresh" if refresh else "miss"
    usable = cache.resolve() == cache.absolute()
    if usable and not refresh and any(cache.glob(key + "-*.pack")):
        try:
            head, branch = remote_head(scratch, url, env)
            pack = cache / f"{key}-{head}.pack"
            if pack.is_file() and not pack.is_symlink() and pack.stat().st_size <= _LIMIT:
                print("已核实远程 HEAD，正在从本地 Git 对象创建独立工作区", flush=True)
                checkpoint()
                with TemporaryDirectory(dir=scratch) as staging:
                    staged = restore(pack, Path(staging), url, head, branch)
                    root = staged.rename(scratch.resolve() / staged.name)
                summary["repository_cache"] = "hit"
                with suppress(OSError):
                    if pack.is_file():
                        pack.touch(exist_ok=True)
                return root
        except (OSError, ValueError, subprocess.SubprocessError):
            print("无法验证或读取缓存，回退到全新浅克隆", flush=True)
    checkpoint()
    root = clone(repo, scratch, timeout=120, env=env)
    checkpoint()
    if usable and (root / ".git/shallow").is_file():
        with suppress(OSError, subprocess.SubprocessError):
            head = git_run(root, ["rev-parse", "HEAD"]).stdout.strip()
            store_pack(root, cache, key, head)
    return root
