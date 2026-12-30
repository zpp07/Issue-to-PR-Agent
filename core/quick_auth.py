"""Explicit, read-only GitHub accounts for the CLI. Never used by publication."""
import getpass
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

from core.github import GitHubAPI


def preference():
    return Path.home() / ".config" / "issue2pr" / "github-reader"


def source():
    if os.environ.get("GITHUB_TOKEN", "").strip():
        return "GITHUB_TOKEN"
    if os.environ.get("ISSUE2PR_SESSION_READER"):
        return "session"
    try:
        choice = preference().read_text(encoding="ascii").strip()
    except FileNotFoundError:
        return "anonymous"
    if choice not in ("gh", "keyring"):
        raise ValueError("GitHub 登录方式无效，请重新 login")
    return choice


def gh_token():
    exe = shutil.which("gh")
    if not exe or Path(exe).resolve().is_relative_to(Path.cwd()):
        raise ValueError("未找到已安装的 GitHub CLI。可改用 /login session")
    proc = subprocess.run([exe, "auth", "token", "--hostname", "github.com"],
                          env=dict(os.environ, GH_PROMPT_DISABLED="1"),
                          capture_output=True, timeout=10, check=False)
    if proc.returncode:
        raise ValueError("请先用 gh auth login 登录 github.com")
    return proc.stdout.decode("ascii").strip()


def vault():
    try:
        import keyring
        backend = keyring.get_keyring()
    except Exception:
        raise ValueError("请安装可选依赖 [credentials]，也可用 /login session") from None
    if type(backend).__module__ not in ("keyring.backends.Windows", "keyring.backends.macOS",
                                        "keyring.backends.SecretService"):
        raise ValueError("未识别到支持的系统凭据库，请改用 /login session")
    return backend


def reader():
    method = source()
    if method in ("anonymous", "GITHUB_TOKEN"):
        return GitHubAPI.from_env()
    if method == "session":
        return GitHubAPI(os.environ["ISSUE2PR_SESSION_READER"])
    token = gh_token() if method == "gh" else vault().get_password("issue2pr", "github.com")
    if not token:
        raise ValueError("没有已保存的 GitHub 凭据。请重新 login")
    return GitHubAPI(token)


def quota(api):
    groups = api._request("GET", "/rate_limit")["resources"]
    lines = []
    for key in ("core", "search"):
        item = groups[key]
        when = time.strftime("%m-%d %H:%M:%S %z", time.localtime(int(item["reset"])))
        lines.append(f"{key} 剩余 {int(item['remaining'])}/{int(item['limit'])} · 重置 {when}")
    return "\n".join(lines)


def login(method, *, interactive=False):
    if not method:
        return ("用 /login session 在本进程隐藏输入只读令牌，/login gh 使用已登录的 GitHub CLI，"
                "/login keyring 存入系统凭据库。/quota 查额度，/logout 取消本工具保存的登录。"
                if interactive else "issue2pr login gh 或 issue2pr login keyring。临时登录请在交互终端输入 /login session")
    if method == "logout":
        if preference().is_file():
            if preference().read_text(encoding="ascii").strip() == "keyring":
                store = vault()
                if store.get_password("issue2pr", "github.com"):
                    store.delete_password("issue2pr", "github.com")
            preference().unlink()
        os.environ.pop("ISSUE2PR_SESSION_READER", None)
        return "已清除本工具的登录。不会注销 gh，也不会撤销或移除外部 GITHUB_TOKEN。"
    if method not in ("gh", "keyring", "session") or (method == "session" and not interactive):
        raise ValueError("不接受明文参数。请输入 /login 查看用法")
    if os.getenv("GITHUB_TOKEN"):
        return "已使用 GITHUB_TOKEN。请先移除该环境变量再切换登录方式。"
    if method == "keyring":
        store = vault()
    if method != "gh" and not sys.stdin.isatty():
        raise ValueError("需要交互终端隐藏输入凭据")
    token = gh_token() if method == "gh" else getpass.getpass("GitHub read-only token > ").strip()
    if not token or not token.isascii() or any(ord(c) < 33 or ord(c) > 126 for c in token):
        raise ValueError("凭据为空或格式有误")
    status = quota(GitHubAPI(token))
    if method == "session":
        os.environ["ISSUE2PR_SESSION_READER"] = token
    else:
        path = preference()
        path.parent.mkdir(parents=True, exist_ok=True)
        if method == "keyring":
            store.set_password("issue2pr", "github.com", token)
        if method == "gh" and path.exists() and path.read_text().strip() == "keyring":
            raise ValueError("请先 logout 清除已存凭据再切换为 gh")
        path.write_text(method, encoding="ascii")
        os.environ.pop("ISSUE2PR_SESSION_READER", None)
    return f"已验证 GitHub 读取凭据 · {method}\n{status}"
