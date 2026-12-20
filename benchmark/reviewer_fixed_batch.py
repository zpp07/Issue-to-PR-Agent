"""Run a pre-frozen public-only Reviewer comparison with stage accounting."""
import json
import os
from pathlib import Path

from benchmark.p0_meter import BatchStopped
from benchmark.product_runner import RUN_LIMIT
from benchmark.protocol import canonical_hash, file_sha256, sha256_bytes
from benchmark.quality_budget import StageMeteredProvider
from benchmark.reviewer_fixed_candidate import TOOLS, review_one
from coder_reviewer import REVIEWER_MAX_STEPS, REVIEWER_PROMPT


EVIDENCE_PROMPT = REVIEWER_PROMPT + (
    "\n逐项核对任务要求与补丁、公开测试和读取到的代码证据。"
    "证据不足时明确指出未验证内容，不要猜测隐藏测试结果。"
)
STRATEGIES = {"baseline": REVIEWER_PROMPT, "evidence": EVIDENCE_PROMPT}


def run_batch(items, strategies, client, budget, output, scratch_root):
    if not items or not strategies or len({item["candidate_id"] for item in items}) != len(items):
        raise ValueError("Expected distinct candidates and at least one strategy")
    if len(set(strategies)) != len(strategies) or any(name not in STRATEGIES for name in strategies):
        raise ValueError("Unknown or duplicate review strategy")
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    protocol = {"model": "deepseek-flash", "candidates": [item["candidate_id"] for item in items],
                "public_inputs": [canonical_hash(item) for item in items],
                "strategies": {name: sha256_bytes(STRATEGIES[name].encode("utf-8")) for name in strategies},
                "max_reviewer_steps": REVIEWER_MAX_STEPS, "tools_sha256": canonical_hash(TOOLS.schemas()),
                "per_review_token_limit": RUN_LIMIT,
                "runner_sha256": file_sha256(Path(__file__).with_name("reviewer_fixed_candidate.py")),
                "stage_budget_required": True}
    (output / "protocol.json").write_text(json.dumps(protocol, ensure_ascii=False, indent=2), encoding="utf-8")
    provider = StageMeteredProvider(client, budget)
    results = []
    for item in items:
        for strategy in strategies:
            attempt = canonical_hash({"candidate": item["candidate_id"], "strategy": strategy})
            marker = output / f"{attempt}.started.json"
            with marker.open("x", encoding="utf-8") as file:
                json.dump({"candidate_id": item["candidate_id"], "strategy": strategy,
                           "public_input_sha256": canonical_hash(item)}, file, ensure_ascii=False)
                file.flush()
                os.fsync(file.fileno())
            result = review_one(item, provider, scratch_root, prompt=STRATEGIES[strategy])
            result["strategy"] = strategy
            result["protocol_sha256"] = canonical_hash(protocol)
            result_path = output / f"{attempt}.result.json"
            with result_path.open("x", encoding="utf-8") as file:
                json.dump(result, file, ensure_ascii=False, indent=2)
                file.flush()
                os.fsync(file.fileno())
            results.append(result)
            if not result["usage_complete"]:
                raise BatchStopped("Reviewer call usage unresolved; preserve attempt and reconcile")
    with (output / "results.json").open("x", encoding="utf-8") as file:
        json.dump({"results": results}, file, ensure_ascii=False, indent=2)
    return results
