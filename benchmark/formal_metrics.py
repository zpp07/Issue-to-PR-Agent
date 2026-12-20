"""从正式评测产物生成按网关划分的中文 Markdown 汇总。"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from contextlib import closing
import json
from pathlib import Path
import sqlite3
from statistics import median, quantiles

from benchmark.protocol import file_sha256


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def collect(directory):
    runs = directory / "runs"
    with closing(sqlite3.connect((runs / "batch.sqlite3").resolve().as_uri() + "?mode=ro", uri=True)) as db:
        calls = defaultdict(list)
        for case, stage, status, seconds, tokens in db.execute(
            "SELECT run_id,stage,status,seconds,tokens FROM calls ORDER BY id"
        ):
            calls[case].append((stage, status, seconds, tokens))

    for task in read_json(directory / "public/tasks.json")["tasks"]:
        name = task["instance_id"]
        folder = runs / name
        result = read_json(folder / "result.json")
        score = read_json(directory / "private" / f"{name}.score.json")
        digest = result["protocol"]
        patch = folder / "diff"
        expected_diff = result.get("diff_sha256")
        if (score["protocol"] != digest or score["candidate_sha256"] != expected_diff
                or (file_sha256(patch) if patch.is_file() else None) != expected_diff):
            raise ValueError(f"补丁或协议不一致：{name}")
        protocol = read_json(runs / f"protocol-{digest}.json")
        review = folder / "review_report"
        report = read_json(review) if review.is_file() else {}
        with (folder / "trace.jsonl").open(encoding="utf-8") as trace:
            command_blocks = sum(e.get("action") == "run_command" and e.get("status") in {"blocked", "rejected"}
                                 for e in map(json.loads, trace))
        yield (protocol.get("gateway", "deepseek"), protocol["model"], result, score,
               report, calls[name], command_blocks)


def latency(values):
    if not values:
        return "无"
    p95 = quantiles(values, n=20, method="inclusive")[18] if len(values) > 1 else values[0]
    return f"中位数 {median(values):.2f} 秒，P95 {p95:.2f} 秒"


def render(gateway, model, rows):
    n = len(rows)
    independent = sum(score["resolved"] for _, score, _, _, _ in rows)
    ready = sum(result.get("workflow_status") == "awaiting_diff_approval" for result, _, _, _, _ in rows)
    both = sum(score["resolved"] and result.get("workflow_status") == "awaiting_diff_approval"
               for result, score, _, _, _ in rows)
    print(f"\n## {gateway} · {model} · {n} 题\n")
    print(f"独立修复 {independent}/{n}，到达 Diff 待审批 {ready}/{n}，两项同时通过 {both}/{n}。\n")
    print("| 样本 | 独立评分 | 产品状态 | 执行秒数 | 模型秒数 | 独立测试秒数 | Tokens | 拒绝工具调用 | 快照完整 |")
    print("| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | --- |")
    calls = []
    for result, score, report, records, _ in rows:
        calls.extend(records)
        intact = report.get("public_verification", {}).get("snapshot_unchanged")
        intact_label = {True: "通过", False: "失败", None: "未验证"}[intact]
        tests = score.get("tests", {})
        test_seconds = f"{sum(record['seconds'] for record in tests.values()):.1f}" if tests else "未运行"
        print(f"| {result['instance_id']} | {score['outcome']} | {result['outcome']} | "
              f"{result['wall_seconds']:.1f} | {result['usage']['llm_seconds']:.1f} | "
              f"{test_seconds} | {result['usage']['known_tokens']:,} | "
              f"{result['trace_counts']['rejected_tool_calls']} | {intact_label} |")
    print(f"\n- 单题执行延迟：{latency([r['wall_seconds'] for r, _, _, _, _ in rows])}。")
    print(f"- 模型调用状态：{dict(Counter(status for _, status, _, _ in calls))}。"
          f"已确认用量 {sum(tokens or 0 for _, _, _, tokens in calls):,} Tokens。")
    for field, label in (("prompt_tokens", "输入"), ("completion_tokens", "输出"),
                         ("prompt_cache_hit_tokens", "缓存命中"), ("prompt_cache_miss_tokens", "缓存未命中")):
        values = [result["usage"].get(field) for result, _, _, _, _ in rows]
        total = f"{sum(values):,}" if all(value is not None for value in values) else "有字段缺失"
        print(f"- {label} Tokens：{total}。")
    print(f"- 全部成功模型调用：{latency([seconds for _, status, seconds, _ in calls if status == 'ok' and seconds is not None])}。")
    print(f"- 命令调用被拒绝 {sum(row[-1] for row in rows)} 次，"
          f"触及受保护测试 {sum(row[1]['outcome'] == 'candidate_touches_test_harness' for row in rows)} 题。")
    for stage in ("planner", "coder", "reviewer"):
        times = [seconds for phase, status, seconds, _ in calls if phase == stage and status == "ok" and seconds is not None]
        print(f"- {stage} 单次成功请求（{len(times)} 次）：{latency(times)}。")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("batches", type=Path, nargs="+")
    args = parser.parse_args()
    groups = defaultdict(list)
    seen = set()
    for batch in args.batches:
        for gateway, model, result, score, report, calls, command_blocks in collect(batch):
            key = (gateway, model, result["instance_id"])
            if key in seen:
                raise ValueError(f"同一网关内重复样本：{key}")
            seen.add(key)
            groups[gateway, model].append((result, score, report, calls, command_blocks))
    for (gateway, model), rows in groups.items():
        render(gateway, model, rows)


if __name__ == "__main__":
    main()
