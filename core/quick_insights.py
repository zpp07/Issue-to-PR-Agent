"""Local outcome accounting and explicitly scoped cache maintenance."""
from collections import Counter
import json
from statistics import median
import re
import shutil
import time


def jobs(root):
    for item in sorted(root.glob("*/result.json")):
        if (item.resolve() != item or not re.fullmatch("[a-f0-9]{12}", item.parent.name)
                or item.stat().st_size > 4 * 1024**2):
            continue
        try:
            data = json.loads(item.read_bytes())
        except (OSError, ValueError):
            continue
        if isinstance(data, dict) and isinstance(data.get("issue"), str):
            yield data


def history(root):
    rows = list(jobs(root))
    paid = [r for r in rows if isinstance(r.get("usage"), dict) and r["usage"].get("calls")]
    if not paid:
        return "暂无含模型调用的单题记录"
    lines = [f"本地单题历史 {len(rows)} 条 · 含模型调用 {len(paid)} 条 · 不含对话和批次"]
    def category(row):
        return "单独续审" if row.get("review_from") else row.get("mode", "historical")
    for mode in sorted({category(r) for r in paid}):
        group = [r for r in paid if category(r) == mode]
        count = sum(r["status"] == "awaiting_diff_approval" for r in group)
        unknown = sum(r["usage"].get("unknown", 0) for r in group)
        cost = sum(r["usage"].get("estimated_rmb", 0) for r in group)
        durations = sorted(r["elapsed_seconds"] for r in group if "elapsed_seconds" in r)
        unit = f"¥{cost/count:.4f}" if count and not unknown else "不可计算"
        latency = (f"中位 {median(durations):.1f}s"
                   f" · P95 {durations[(95*len(durations)-1)//100]:.1f}s") if durations else "缺耗时"
        lines.append(f"{mode} · 待审 {count}/{len(group)} · 估算 ¥{cost:.4f} · 未知调用 {unknown}"
                     f" · 含失败的每份待审成本 {unit} · {latency}")
    return "\n".join(lines + ["不同任务和版本的描述统计。待审不代表独立验收通过。"])


def cache(root, clean=False, confirm=None):
    store = root / ".issue-cache"
    candidates = []
    cutoff = time.time() - 7 * 86400
    if store.resolve() == store:
        for file in store.glob("*.json"):
            if (re.fullmatch("[a-f0-9]{64}[.]json", file.name) and file.resolve() == file
                    and file.is_file() and file.stat().st_mtime < cutoff):
                candidates.append(file)
    size = sum(f.stat().st_size for f in candidates)
    note = f"超过 7 天的匿名题面缓存 {len(candidates)} 份 · {size} 字节。保留任务、Git 对象和 Docker 镜像。"
    if not clean or not candidates or not confirm(note, "clean"):
        return note
    removed = 0
    for file in candidates:
        if file.resolve() == file and file.is_file() and file.stat().st_mtime < cutoff:
            file.unlink()
            removed += 1
    return f"已清理 {removed} 份过期题面缓存"


def storage(root):
    sizes = Counter()
    for name, mask in [("Git 对象包",".repo-cache/*.pack"), ("匿名题面",".issue-cache/*.json"),
                       ("后台日志",".jobs/*.log")]:
        sizes[name] = sum(p.stat().st_size for p in root.glob(mask) if p.is_file() and p.resolve() == p)
    retained = sum(bool(r.get("retained")) for r in jobs(root))
    return "\n".join([str(root), f"剩余 {shutil.disk_usage(root).free / 2**30:.1f} GiB · 保留工作区标记 {retained} 个",
                      *[f"{key} {value/2**20:.2f} MiB" for key,value in sizes.items()],
                      "以上不含 Docker 存储。PowerShell 中用 docker system df 查看。"])
