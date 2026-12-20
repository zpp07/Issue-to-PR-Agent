"""One public GitHub issue -> local candidate only. No remote writes."""
from __future__ import annotations

import argparse
from dataclasses import asdict
import hashlib
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import uuid
from urllib.request import getproxies, proxy_bypass

from core.audit import TaskStore
from core.candidate import git_run
from core.client import make_client, LLMCallError
from core.discovery import clone_public_repository, repository_name
from core.github import GitHubAPI, GitHubError
from core.quick_environment import VERSIONS, check_size, check_space, discover, prepare, preflight
from core.workflow import IssueToPRWorkflow
from core.quick_quality import Meter, Quality, generate_repro
from issue_to_pr import IssueToPRService


def issue_ref(url):
    match = re.fullmatch(r"https://github\.com/([A-Za-z0-9-]+/[A-Za-z0-9_.-]+)/issues/"
                         r"([1-9][0-9]{0,14})/?(?:[?#]\S*)?", url)
    if not match or match[1].endswith(".git"):
        raise ValueError("请输入完整的 https://github.com/owner/repo/issues/123 链接")
    return repository_name(match[1]), int(match[2])


def select_target(plan, root, policy):
    files = plan["affected_files"]
    if not 1 <= len(files) <= 12:
        raise ValueError("快速模式只接受 1–12 个 Python 文件")
    if any(not policy.evaluate(argv).allowed for argv in plan["allowed_commands"]):
        raise ValueError("计划包含需单独审批的命令，请使用交互工作台")
    targets = []
    for name in files:
        parts = name.split("/")
        path = root / name
        if (not name.endswith(".py") or not name.isprintable() or "\\" in name or ":" in name
                or any(not p or p.startswith((".", "-", "@")) for p in parts)
                or path.resolve() != path or path.name.lower() in {"setup.py", "conftest.py"}):
            raise ValueError("快速模式拒绝配置、特殊路径和非 Python 改动")
        test = path.name.startswith("test_") or path.name.endswith("_test.py") or any(
            p.lower() in {"test", "tests"} for p in parts[:-1])
        if path.is_file():
            if test:
                raise ValueError("快速模式保护既有测试，请在计划中新增独立测试文件")
            targets.append(name)
    if not targets:
        raise ValueError("计划缺少可定位的现有 Python 源文件")
    return targets[0]


def save_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def fix(args, out, scratch, summary):
    repo, number = issue_ref(args.url)
    print(f"读取 {repo}#{number}，仅生成本地候选", flush=True)
    try:
        issue = getattr(args, "issue", None) or GitHubAPI.from_env().get_issue(repo, number)
    except GitHubError as exc:
        if "HTTP 403" in str(exc) or "HTTP 429" in str(exc):
            raise GitHubError("GitHub 限流或拒绝访问，请等待配额恢复或配置只读 GITHUB_TOKEN") from exc
        raise
    actual_repo, actual_number = issue_ref(issue["html_url"])
    if issue["number"] != number or actual_repo.lower() != repo.lower() or actual_number != number:
        raise ValueError("GitHub 返回的 Issue 与输入不一致，请核实仓库重定向")
    check_space(scratch, args.min_free_mib)
    git_env = os.environ.copy()
    # Git for Windows may ignore the OS proxy used by urllib. Scope to this clone.
    proxy = getproxies().get("https", "")
    if (os.name == "nt" and not proxy_bypass("github.com")
            and re.fullmatch(r"https?://(?:localhost|127\.0\.0\.1):[0-9]+/?", proxy)):
        git_env.setdefault("HTTPS_PROXY", proxy)
    root = clone_public_repository(repo, scratch, timeout=120, env=git_env)
    check_size(root, args.max_repo_mib)
    check_space(scratch, args.min_free_mib)
    base = git_run(root, ["rev-parse", "HEAD"]).stdout.strip()
    summary.update(issue=issue["html_url"], base_commit=base, title=issue["title"])
    env = discover(root, args.python)
    summary["environment"] = asdict(env)
    print(f"固定基线 {base}，Python {env.python}，pytest 入口 {len(env.tests)} 个", flush=True)
    if args.inspect_only:
        summary["status"] = "inspected"
        print("已完成静态识别，未启动 Docker 或模型。详情见 result.json")
        return 0

    sandbox = prepare(env, args.image, args.max_images)
    summary["image"] = sandbox.image
    summary["baseline_collected"] = preflight(sandbox, root, env, out)
    if args.check:
        summary["status"] = "collection_passed"
        print("Docker 测试收集通过，未执行测试或调用模型。详情见 collection.log")
        return 0

    client = Meter(make_client(max_retries=0), args, out, summary)
    store = TaskStore(out / "audit.sqlite3")
    workflow = IssueToPRWorkflow(store, scratch / "work")
    quality = Quality(out, summary, env, sandbox, base)
    profile = {"checkpoint": quality.checkpoint, "adaptive": args.adaptive,
               "sandbox": sandbox, "test_paths": env.tests, "pythonpath": env.pythonpath,
               "load_conftest": True, "include_new_test_modules": True}
    service = IssueToPRService(workflow, client, model=getattr(args, "model", None), sandbox=sandbox,
                               verification_profile=lambda _: profile)
    text = (f"GitHub Issue {repo}#{number}: {issue['title']}\n\n{issue['body']}\n\n"
            f"Source: {issue['html_url']}\n快速模式仅允许修改普通 Python 源文件，"
            "保留现有测试，回归测试请新增 test_*.py。仅允许 python -m pytest -q。")
    if args.reproduce or args.repro:
        data = args.repro.read_bytes() if args.repro else generate_repro(client, service.model, root, text)
        quality.freeze(root, data)
        text += "\n冻结复现用例（无需写入仓库）\n" + data.decode()
    if args.adaptive:
        text += ("\n限制计划步骤为简短要点。定位后尽早提交计划。"
                 "若已有冻结测试，请勿复制或修改它。优先只做最小源文件修改，避免重写整个文件。")
    ctx = workflow.create_task(root, text)
    tid = ctx.task_id
    summary.update(task_id=tid, model=service.model)
    if ctx.base_commit != base:
        raise RuntimeError("基线变更，停止任务")
    store.event(tid, "github_issue_imported", {k: issue[k] for k in
                                              ("repository", "number", "html_url", "state", "title")})
    print("测试收集成功，开始规划", flush=True)
    plan, digest = service.plan_existing(
        tid, validate_scope=lambda proposal: select_target(proposal, ctx.workspace, workflow.policy))
    save_json(out / "plan.json", plan)
    summary["plan_sha256"] = digest
    try:
        target = select_target(plan, ctx.workspace, workflow.policy)
    except ValueError as exc:
        workflow.approve_plan(tid, digest, "quick-policy", "rejected", str(exc))
        raise
    if not args.auto:
        print(json.dumps(plan, ensure_ascii=False, indent=2))
        if input("批准以上计划并在隔离工作区执行？[y/N] ").lower().strip() != "y":
            workflow.approve_plan(tid, digest, "local-user", "rejected")
            summary["status"] = "plan_rejected"
            return 2
    workflow.approve_plan(tid, digest, "quick-policy" if args.auto else "local-user", "approved")
    store.claim_execution(tid)
    print("执行修复、Docker 公开验证与 Reviewer 审查", flush=True)
    try:
        result = service.execute_after_plan_approval(tid, target, max_rounds=args.round_limit)
    except BaseException:
        store.transition_status(tid, "executing", "execution_failed")
        raise
    status = store.task(tid)["status"]
    summary.update(result)
    for kind in ("test_report", "diff"):
        data = store.latest_artifact(tid, kind)["content"].encode("utf-8")
        if hashlib.sha256(data).hexdigest() != result[kind + "_sha256"]:
            raise RuntimeError("导出前证据校验失败")
        if kind == "test_report":
            (out / "tests.log").write_bytes(data)
        elif status == "awaiting_diff_approval" and data:
            patch = out / "candidate.patch"
            subprocess.run(["git", "-C", str(root), "apply", "--check", "-"], input=data,
                           check=True, capture_output=True, timeout=30)
            patch.write_bytes(data)
            summary["patch"] = patch.name
    summary["status"] = status
    if summary.get("patch"):
        summary["level"] = summary["rounds"][-1]["level"]
    if status != "awaiting_diff_approval":
        print("候选未通过验证，详情见 tests.log 和 audit.sqlite3", file=sys.stderr)
        return 1
    print(f"公开验证和审查通过，等待人工审阅，未发布。补丁 {out / 'candidate.patch'}")
    return 0


def positive(raw):
    n = int(raw)
    if n <= 0:
        raise argparse.ArgumentTypeError("请输入正整数")
    return n


def rate(raw):
    value = float(raw)
    if not math.isfinite(value) or value <= 0:
        raise argparse.ArgumentTypeError("费用必须是正数")
    return value


def build_parser():
    parser = argparse.ArgumentParser(prog="issue2pr", description="从 GitHub Issue 生成本地候选补丁")
    subs = parser.add_subparsers(required=True, dest="command")
    cmd = subs.add_parser("fix", help="处理公开 Python 仓库")
    repro = cmd.add_mutually_exclusive_group()
    repro.add_argument("--repro", type=Path)
    repro.add_argument("--reproduce", action="store_true")
    cmd.add_argument("--adaptive", action="store_true")
    cmd.add_argument("--keep-workspace", action="store_true", help="保留工作区供后续人工发布")
    cmd.add_argument("--model", help="指定模型，费用按指定费率估算")
    cmd.add_argument("--review-model", help="显式指定同一服务的审查模型，按两种模型中较高费率设置预算")
    cmd.add_argument("--round-limit", type=positive, default=3)
    cmd.add_argument("--token-limit", type=positive, default=400000)
    cmd.add_argument("--max-calls", type=positive, default=35)
    cmd.add_argument("--budget", type=rate, default=2.0, help="人民币估算停止阈值")
    cmd.add_argument("--input-rate", type=rate, default=2)
    cmd.add_argument("--output-rate", type=rate, default=8)
    cmd.add_argument("url")
    cmd.add_argument("--output", type=Path, default=Path(".local/issue2pr"), help="任务输出根目录")
    cmd.add_argument("--python", choices=VERSIONS, help="指定兼容的 Python 小版本")
    cmd.add_argument("--image", help="本机已准备依赖的可信 Docker 镜像")
    cmd.add_argument("--max-images", type=positive, default=2, help="自动构建的轻量镜像数量上限")
    cmd.add_argument("--max-repo-mib", type=positive, default=256, help="浅克隆完成后的大小准入上限")
    cmd.add_argument("--min-free-mib", type=positive, default=2048, help="工作盘可用空间准入下限")
    group = cmd.add_mutually_exclusive_group()
    group.add_argument("--inspect-only", action="store_true", help="只读取 Issue 和仓库配置，无 Docker 和模型调用")
    group.add_argument("--check", action="store_true", help="检查到 Docker 收集测试为止，无模型调用")
    group.add_argument("--auto", action="store_true", help="授权策略内计划自动执行，不审批 Diff 或发布")
    from core import quick_batch
    quick_batch.register(subs, cmd, positive)
    subs.add_parser("chat", help="交互式终端")
    doctor = subs.add_parser("doctor", help="检查本地修复条件，不调用模型")
    doctor.add_argument("--json", action="store_true")
    doctor.add_argument("--output", type=Path, default=Path(".local/issue2pr"))
    return parser


def main(argv=None):
    from core import quick_batch
    argv = sys.argv[1:] if argv is None else argv
    parser = build_parser()
    if not argv or argv == ["chat"]:
        from core.interactive import terminal
        return terminal()
    args = parser.parse_args(argv)
    if args.command in ("scan","batch","fix"):
        from core.client import _load_env
        _load_env()
    if args.command == "doctor":
        from core.quick_doctor import run
        return run(args)
    if args.command != "fix":
        try:
            return quick_batch.run(args, run_one, issue_ref)
        except (ValueError, RuntimeError, OSError, KeyError, TypeError) as exc:
            print(f"批次停止 {str(exc)!r}", file=sys.stderr)
            return 1
    return run_one(args)


def run_one(args, output=None):
    start = time.monotonic()
    summary = {"status": "error", "issue": args.url}
    try:
        issue_ref(args.url)
        out = output or args.output.resolve() / uuid.uuid4().hex[:12]
        out.mkdir(parents=True, mode=0o700)
        print(f"任务目录 {out}", flush=True)
        try:
            if getattr(args, "keep_workspace", False):
                summary["retained"] = True
                (out / "checkout").mkdir()
                return fix(args, out, out / "checkout", summary)
            tmp = tempfile.TemporaryDirectory(dir=out, prefix="checkout-")
            try:
                return fix(args, out, Path(tmp.name), summary)
            finally:
                # Windows may retain a transient handle after Git or Docker exits.
                for delay in (0, 0.2, 0.5, 1):
                    time.sleep(delay)
                    try:
                        tmp.cleanup()
                        break
                    except PermissionError:
                        if delay == 1:
                            summary["cleanup_failed"] = tmp.name
                            raise
        except (KeyboardInterrupt, EOFError):
            summary["status"] = "interrupted"
            raise
        except Exception as exc:
            summary["error_type"] = type(exc).__name__
            raise
        finally:
            summary["elapsed_seconds"] = round(time.monotonic() - start, 3)
            save_json(out / "result.json", summary)
            from core.quick_report import report
            try:
                print("审查报告", report(out))
            except (OSError, ValueError) as exc:
                print("报告不可用", type(exc).__name__, file=sys.stderr)
    except (EOFError, KeyboardInterrupt):
        print("审批未完成或操作中断", file=sys.stderr)
        return 2
    except (OSError, ValueError, RuntimeError, LLMCallError, subprocess.SubprocessError) as exc:
        print(f"任务停止 [{type(exc).__name__}] {str(exc)!r}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
