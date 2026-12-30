"""Local readiness checks. No model, GitHub, image build, container or credential output."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

from core.client import _load_env, resolve_model


def _probe(*command):
    try:
        # Docker Desktop can take several seconds to answer during startup.
        timeout = 10 if command[1:2] == ("version",) else 3
        result = subprocess.run(command, capture_output=True, text=True, timeout=timeout, errors="replace")
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return result.stdout.strip() if result.returncode == 0 else ""


def docker_linux(binary="docker"):
    return _probe(binary, "version", "--format", "{{.Server.Os}}") == "linux"


def diagnose(root):
    root = Path(root).resolve()
    probe = root
    while not probe.exists() and probe.parent != probe:
        probe = probe.parent
    git = bool(_probe("git", "--version"))
    linux = docker_linux()
    free = shutil.disk_usage(probe).free // 2**20
    key = bool(os.getenv("DEEPSEEK_API_KEY", "").strip())
    from core.quick_auth import source
    github = source() != "anonymous"
    return {"python": sys.version.split()[0], "model": resolve_model(), "git": git,
            "docker_linux": linux, "output": str(root), "free_mib": free,
            "model_key_present": key, "github_token_present": github,
            "check_ready": git and linux and free >= 2048 and probe.is_dir(),
            "fix_ready": git and linux and free >= 2048 and probe.is_dir() and key}


def render(info):
    def line(ok, good, bad):
        return ("[就绪] " + good) if ok else ("[提示] " + bad)
    return "\n".join([
        f"Python {info['python']} · {info['model']} · 本地预检",
        line(info["git"], "Git", "请安装 Git 并加入 PATH"),
        line(info["docker_linux"], "Docker Linux 引擎", "请启动 Docker 并使用 Linux 容器"),
        line(info["free_mib"] >= 2048, f"输出盘可用 {info['free_mib']} MiB", "输出盘至少需 2048 MiB"),
        "输出目录 " + info["output"],
        line(info["model_key_present"], "已配置模型密钥", "修复需设置 DEEPSEEK_API_KEY"),
        line(info["github_token_present"], "已配置 GitHub 凭据", "匿名访问，限流时可设置只读 GITHUB_TOKEN 或用 /login session"),
        "可尝试 fix" if info["fix_ready"] else "可先用 scan 筛选公开 Issue",
        "未验证网络、凭据有效性、镜像依赖或 Docker 存储空间。"])


def run(args):
    _load_env()
    info = diagnose(args.output)
    print(json.dumps(info, ensure_ascii=False, indent=2) if args.json else render(info))
    return 0 if info["fix_ready"] else 1
