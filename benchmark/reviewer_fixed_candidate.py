"""Review a public candidate in an isolated workspace with read-only tools."""
import argparse
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from time import monotonic
from types import SimpleNamespace

from benchmark.product_runner import RUN_LIMIT, make_base, snapshot_digest
from benchmark.p0_meter import usage_fields
from benchmark.protocol import canonical_hash, sha256_bytes
from coder_reviewer import REVIEWER_MAX_STEPS, REVIEWER_PROMPT, evidence_excerpt
from core.agent import run_agent
from core.candidate import candidate, git_run
from core.search import build_code_search
from core.tools import ToolResult, build_tool_registry, make_executor, normalize_tool_result


TOOLS = build_tool_registry("search_code", "read_file", "read_symbol", "review_finish")
REQUIRED = {"candidate_id", "instance", "round", "issue", "base_commit", "public_snapshot",
            "public_snapshot_sha256", "candidate_diff", "candidate_sha256", "public_test_paths",
            "public_test_exit_code", "public_test_report", "public_report_sha256", "public_report_kind",
            "historical_test_exit_code"}


def review_one(item, client, scratch_root, *, model="deepseek-flash", prompt=REVIEWER_PROMPT):
    if set(item) != REQUIRED:
        raise ValueError("Unexpected public input fields")
    snapshot = Path(item["public_snapshot"]).resolve()
    if snapshot_digest(snapshot) != item["public_snapshot_sha256"]:
        raise ValueError("Public snapshot hash changed")
    patch = item["candidate_diff"]
    if sha256_bytes(patch.encode("utf-8")) != item["candidate_sha256"]:
        raise ValueError("Candidate hash changed")
    if sha256_bytes(item["public_test_report"].encode("utf-8")) != item["public_report_sha256"]:
        raise ValueError("Public report hash changed")
    with TemporaryDirectory(prefix="fixed-review-", dir=scratch_root) as temp:
        workspace = Path(temp) / "repo"
        make_base(snapshot, workspace)
        base = git_run(workspace, ["rev-parse", "HEAD"]).stdout.strip()
        subprocess.run(["git", "-C", str(workspace), "apply", "--whitespace=nowarn", "-"],
                       input=patch.encode("utf-8"), check=True, capture_output=True)
        if sha256_bytes(candidate(workspace, base).diff.encode("utf-8")) != item["candidate_sha256"]:
            raise ValueError("Applied candidate differs")
        executor = make_executor(workspace, writable_files=[], code_search=build_code_search(workspace))

        def readonly(name, args):
            if name not in {"search_code", "read_file", "read_symbol", "review_finish"}:
                return ToolResult("拒绝操作：该实验只允许只读审查", "rejected")
            result = normalize_tool_result(executor(name, args), name)
            if name in {"read_file", "read_symbol"} and len(result.content) > 4000:
                return ToolResult("读取结果过长，请缩小读取范围。", "rejected")
            return result

        task = (f"原始任务：{item['issue']}\n\n请审查以下候选修改。\n\n完整候选 Diff:\n{patch}"
                f"\n\n公开验证退出码: {item['public_test_exit_code']}\n"
                f"公开测试报告（{item['public_report_kind']}）:\n{evidence_excerpt(item['public_test_report'], 2000)}")
        trace = []
        state = {}
        calls = []

        def measured_create(**kwargs):
            started = monotonic()
            try:
                response = client.chat.completions.create(**kwargs)
            except Exception as exc:
                calls.append({"status": type(exc).__name__, "seconds": monotonic() - started, "tokens": None})
                raise
            _, tokens = usage_fields(response)
            calls.append({"status": "ok", "seconds": monotonic() - started, "tokens": tokens})
            return response

        measured_client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=measured_create)))
        verdict, usage = run_agent(measured_client, prompt, TOOLS, task, model=model, execute_tool=readonly,
                                   trace=trace, run_state=state, max_steps=REVIEWER_MAX_STEPS,
                                   max_tokens=RUN_LIMIT,
                                   terminal_tool_reserve=2, final_step_tool_names={"review_finish"},
                                   final_step_prompt="请用 review_finish 给出结论。证据不足时说明具体缺口，勿判定通过。")
        if sha256_bytes(candidate(workspace, base).diff.encode("utf-8")) != item["candidate_sha256"]:
            raise ValueError("Candidate changed during review")
    return {"candidate_id": item["candidate_id"], "candidate_sha256": item["candidate_sha256"],
            "public_input_sha256": canonical_hash(item), "prompt_sha256": sha256_bytes(prompt.encode("utf-8")),
            "tools_sha256": canonical_hash(TOOLS.schemas()), "model": model,
            "verdict": verdict, "exit_reason": state.get("exit_reason"),
            "known_tokens": sum(call["tokens"] for call in calls if call["tokens"] is not None),
            "usage_complete": all(call["tokens"] is not None for call in calls),
            "calls": calls, "trace": trace}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inputs", type=Path)
    parser.add_argument("--check-only", action="store_true", required=True)
    args = parser.parse_args()
    data = json.loads(args.inputs.read_text(encoding="utf-8"))
    if any(set(item) != REQUIRED for item in data["inputs"]):
        raise ValueError("Unexpected public input fields")
    print(f"Public inputs: {len(data['inputs'])}; model calls: 0")


if __name__ == "__main__":
    main()
