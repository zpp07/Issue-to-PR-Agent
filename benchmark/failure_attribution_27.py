"""Summarize verified historical audit records without exposing hidden tests."""
import argparse
from collections import Counter
import json
from pathlib import Path
import sqlite3

from benchmark.protocol import file_sha256


def build(source):
    rows = json.loads(source.read_text(encoding="utf-8"))
    if len(rows) != 27 or len({row["instance"] for row in rows}) != 27:
        raise ValueError("Expected 27 distinct historical audit records")
    results = []
    for row in rows:
        outcome = row["outcome"]
        ledger = Path(row["batch"]) / "runs" / "batch.sqlite3"
        if file_sha256(ledger) != row["ledger_sha256"]:
            raise ValueError(f"Ledger hash mismatch: {row['instance']}")
        with sqlite3.connect(ledger.resolve().as_uri() + "?mode=ro", uri=True) as connection:
            failures = connection.execute(
                "SELECT stage, status, seconds, detail FROM calls WHERE run_id=? AND status != 'ok'",
                (row["instance"],),
            ).fetchall()
        if outcome == "candidate_touches_test_harness":
            execution = "blocked_not_executed"
        elif outcome == "no_candidate":
            execution = "not_executed_no_candidate"
        elif row["tests"]:
            execution = "executed"
        else:
            execution = "unknown"
        results.append({
            "instance": row["instance"],
            "independent_outcome": outcome,
            "independent_resolved": row["resolved"],
            "independent_test_execution": execution,
            "workflow_status": row["workflow_status"],
            "product_outcome": row["product_outcome"],
            "independent_tests": {
                name: {"exit_code": test.get("exit_code"), "timed_out": test.get("timed_out")}
                for name, test in row["tests"].items()
            },
            "failed_call_evidence": [
                {"stage": stage, "status": status, "seconds": seconds, "detail": detail}
                for stage, status, seconds, detail in failures
            ],
            "command_blocks": row["command_blocks"],
            "tool_rejections": row["tool_rejections"],
            "failed_calls": row["call_status"].get("provider_failed", 0),
            "missing_call_tokens": row["missing_call_tokens"],
            "candidate_sha256": row["candidate_sha256"],
            "score_sha256": row["score_sha256"],
            "ledger_sha256": row["ledger_sha256"],
            "trace_sha256_observed": row["trace_sha256_observed"],
            "protocol_sha256": row["protocol_sha256"],
            "evidence_batch": row["batch"],
        })
    return {
        "audit_source": str(source),
        "audit_source_sha256": file_sha256(source),
        "count": len(results),
        "independent_outcomes": dict(Counter(r["independent_outcome"] for r in results)),
        "rows": results,
    }


def render_markdown(summary):
    lines = ["# 正式 27 仓执行与独立评分对照", "",
             "独立测试被保护规则阻断的样本单列。调用异常和工作流结果可同时出现。", "",
             "| 任务 | 独立结果 | 独立测试执行 | 产品结果 | 工作流状态 | 失败调用 | 目标/回归退出码 |",
             "| --- | --- | --- | --- | --- | --- | --- |"]
    for row in summary["rows"]:
        calls = " / ".join(f"{item['stage']} {item['detail']}" for item in row["failed_call_evidence"]) or "—"
        tests = row["independent_tests"]
        exits = "/".join(str(tests[name].get("exit_code", "—")) if name in tests else "—"
                         for name in ("fail_to_pass", "pass_to_pass"))
        lines.append(f"| {row['instance']} | {row['independent_outcome']} | {row['independent_test_execution']} | "
                     f"{row['product_outcome']} | {row['workflow_status']} | {calls} | {exits} |")
    lines.extend(["", f"源审计 SHA-256 为 `{summary['audit_source_sha256']}`。",
                  "逐项账本、轨迹和评分哈希见对应 JSON。失败请求的上游根因需要额外证据。", ""])
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("audit", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--markdown", type=Path)
    args = parser.parse_args()
    summary = build(args.audit)
    args.output.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if args.markdown:
        args.markdown.write_text(render_markdown(summary), encoding="utf-8")


if __name__ == "__main__":
    main()
