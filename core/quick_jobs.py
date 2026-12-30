"""One local subprocess per interactive session. No publishing or session DB access in workers."""
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import time

from core.quick_control import watch


def files(root, key):
    directory = root / ".jobs"
    if not re.fullmatch(r"[a-f0-9]{12}", key) or directory.resolve() != directory:
        raise ValueError("后台任务路径无效")
    return directory / key


def worker(root, key, argv):
    from core.client import _load_env
    from core.quick_cli import build_parser, run_one
    record = files(root, key)
    watch(record.with_suffix(".cancel"))
    try:
        args = build_parser().parse_args(argv)
        if args.command != "review" and (args.command != "fix" or not (args.check or args.auto)):
            raise ValueError("后台仅支持预检或已确认的单题修复")
        _load_env()
        return run_one(args, root / key)
    finally:
        record.with_suffix(".done").touch()


def launch(bot, key, args):
    record = files(bot.root, key)
    record.parent.mkdir(mode=0o700, exist_ok=True)
    if (bot.root / key).exists() or record.with_suffix(".done").exists():
        raise ValueError("任务目录冲突")
    argv = ["fix", args.url]
    reserve = 0 if args.check else args.budget
    reviewing = getattr(args, "command", None) == "review"
    if reviewing:
        argv = ["review", args.review_from, *(["--check"] if args.check else ["--budget", str(reserve)])]
        if args.keep_workspace:
            argv.append("--keep-workspace")
    elif args.check:
        argv.append("--check")
    elif not args.auto:
        raise ValueError("后台修复需要明确授权")
    else:
        argv.extend(["--auto", "--adaptive", "--reproduce", "--budget", str(reserve), "--model", args.model])
        if args.keep_workspace:
            argv.append("--keep-workspace")
    if getattr(args, "retry_from", None):
        argv.extend(["--retry-from", args.retry_from])
    if args.focused:
        argv.append("--focused")
    if not reviewing:
        argv.extend(["--mode", getattr(args, "mode", "balanced")])
    if getattr(args, "smart", False):
        argv.append("--smart")
    for option in ("issue_json", "issue_digest", "checked", "review_model", "node_image"):
        value = getattr(args, option, None)
        if value:
            argv.extend(["--" + option.replace("_", "-"), str(value)])
    with record.with_suffix(".log").open("xb") as log:
        bot.s.update(job=key, batch="", background=dict(key=key, url=args.url, reserve=reserve,
                                                       start=time.time(), retry=getattr(args, "retry_from", None),
                                                       review=reviewing, focused=args.focused))
        try:
            bot.save()  # win the session revision and reserve the budget before spawning
        except Exception:
            bot.s.pop("background")
            bot.s["job"] = ""
            raise
        try:
            bot.workers[key] = subprocess.Popen(
                [sys.executable, "-u", "-m", "core.quick_jobs", str(bot.root), key, *argv],
                stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                env=dict(os.environ, PYTHONUTF8="1"),
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
                start_new_session=os.name != "nt")
        except OSError:
            bot.s.pop("background")
            bot.s["job"] = ""
            bot.save()
            raise
    label = "续审" if reviewing else "修复"
    note = f"{label}预留 ¥{reserve:.4f}" if reserve else "预检不调用模型"
    return f"后台任务 {key} · {note}。可继续对话，/jobs 查看进度，/wait 等待，/cancel 取消。"


def finished(bot):
    key = bot.s["background"]["key"]
    proc = bot.workers.get(key)
    if proc is not None:
        return proc.poll() is not None
    return files(bot.root, key).with_suffix(".done").is_file()


def progress(bot, *, short=False):
    job = bot.s.get("background")
    if not job:
        return bot.s.get("last_job", "没有后台任务")
    key = job["key"]
    record = files(bot.root, key)
    if finished(bot):
        return f"{key} 已结束 · 回车查看结果"
    elapsed = max(0, int(time.time() - job["start"]))
    if record.with_suffix(".cancel").exists():
        return f"{key} 取消中 · 等待当前操作结束和清理 · {elapsed}s"
    try:
        with record.with_suffix(".log").open("rb") as log:
            log.seek(max(0, os.fstat(log.fileno()).st_size - 4096))
            lines = log.read().decode("utf8", "replace").strip().splitlines()
    except OSError:
        lines = ["暂时无法读取进度日志"]
    label = "续审" if job.get("review") else "修复" if job["reserve"] else ("重验" if job.get("retry") else "预检")
    header = f"{label} {key} · {elapsed}s"
    if short:
        return header + " · " + (lines[-1][:110] if lines else "正在启动")
    return "\n".join([header, job["url"], *lines[-6:]])


def remember_check(state, data, key=None):
    if data.get("status") in ("baseline_passed", "collection_passed") and "baseline_collected" in data:
        if state.get("smart_pending") == data["issue"].lower():
            state.pop("smart_pending")
        state["last_check"] = {k: data[k] for k in ("issue","test_scope","baseline_collected","elapsed_seconds")}
        if key and data.get("smart") and data.get("issue_sha256") and data.get("environment"):
            state["last_check"].update(smart=True, key=key, tests=data["environment"]["tests"],
                                       local=data.get("issue_source") == "local_snapshot", digest=data["issue_sha256"])


def settle(bot):
    job = bot.s.get("background")
    if not job or not finished(bot):
        return ""
    key = job["key"]
    folder = bot.root / key
    bot.workers.pop(key, None)
    try:
        data = json.loads((folder / "result.json").read_bytes())
        if data["issue"].lower() != job["url"].lower() or not isinstance(data["status"], str):
            raise ValueError("结果与任务不匹配")
        usage = data.get("usage", {})
        if job["reserve"] and (usage or data.get("stage") in ("model", "reproduction", "planning", "execution")):
            cost = usage.get("estimated_rmb")
            if (type(cost) not in (float, int) or not math.isfinite(cost) or cost < 0
                    or any(type(usage.get(k)) is not int or usage[k] < 0 for k in ("tokens", "calls"))
                    or type(usage.get("unknown", 0)) is not int or usage.get("unknown", 0) < 0):
                raise ValueError("账本无效")
        note = f"{key} · {data['status']} · {data['elapsed_seconds']:.1f}s"
        from core.quick_recovery import diagnose
        if details := diagnose(data):
            note += "\n" + details
        if data.get("smart") and data["status"] in ("baseline_passed", "collection_passed"):
            note += f" · 收集 {data['baseline_collected']} 项。/explore 查看定位，/fix 确认修复"
        if data.get("baseline_verification", {}).get("junit"):
            counts = data["baseline_verification"]["junit"]
            note += f" · 定向基线 {counts['passed']}/{counts['collected']}，未覆盖全仓"
        if data.get("status") == "cancelled":
            note += " · 已取消，未发布"
        if data.get("status") == "awaiting_diff_approval":
            note += " · 候选待人工审阅，未发布"
        if data.get("cleanup_failed") or data.get("container_cleanup_unconfirmed"):
            note += f" · 清理未确认，检查 .jobs/{key}.log"
        note += f"\n/task {key} 选择任务，/report 查看报告"
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        usage = {"unknown": 1} if job["reserve"] else {}
        note = f"{key} 后台进程异常，缺少有效结果。请检查 .jobs/{key}.log"
        data = {}
    remember_check(bot.s, data, key)
    if bot.s["job"] == key:
        if not data:
            bot.s["job"] = ""
        elif data.get("stage") == "issue" and data["status"] == "preflight_failed":
            bot.s["load_failed"] = bot.s["number"]
        elif (folder / "issue.json").is_file():
            try:
                item = json.loads((folder / "issue.json").read_bytes())
                bot.s["selected_issue"] = dict(issue=item, info={"issue_source": data.get("issue_source")})
                bot.s.pop("load_failed", None)
            except (OSError, ValueError):
                pass
    bot.s.pop("background")
    bot.s["last_job"] = note
    if job["reserve"]:
        bucket = bot.s["repair"]
        for field in ("tokens", "calls", "estimated_rmb", "unknown"):
            bucket[field] = bucket.get(field, 0) + usage.get(field, 0)
    bot.save()  # release and reconcile in one revision, never clear a pending chat
    return note


def control(bot, cmd):
    job = bot.s.get("background")
    if job and cmd == "cancel":
        files(bot.root, job["key"]).with_suffix(".cancel").touch()
    if cmd == "wait":
        tick = time.monotonic() + 10
        while bot.s.get("background") and not finished(bot):
            if time.monotonic() >= tick:
                print(f"后台任务 {job['key']} · 已用 {int(time.time() - job['start'])} 秒 · Ctrl+C 返回对话", flush=True)
                tick = time.monotonic() + 10
            time.sleep(0.3)
    return settle(bot) or progress(bot)


if __name__ == "__main__":
    raise SystemExit(worker(Path(sys.argv[1]).resolve(), sys.argv[2], sys.argv[3:]))
