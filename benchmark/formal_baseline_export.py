"""Export reviewable product configuration from an attested baseline."""
import argparse
from pathlib import Path

import coder_reviewer
import issue_to_pr
from benchmark.formal_metrics import read_json
from benchmark.product_runner import ROOT, write_json
from benchmark.protocol import file_sha256, prompt_digest


def export(audit_path, output):
    rows = read_json(audit_path)
    if not rows or len({row["instance"] for row in rows}) != len(rows):
        raise ValueError("Expected distinct audited baseline instances")
    first = rows[0]
    hashes = first["code_hashes"]
    for row in rows:
        if (not row["current_inputs_match"] or not row["current_protocol_matches"]
                or row["code_hashes"] != hashes or row["code_head"] != first["code_head"]
                or row["gateway"] != "deepseek" or row["model"] != "deepseek-flash"):
            raise ValueError(f"Baseline provenance differs: {row['instance']}")
    for name, digest in hashes.items():
        if file_sha256(ROOT / name) != digest:
            raise ValueError(f"Audited source changed: {name}")
    prompts = {
        "planner": issue_to_pr.PLANNER_PROMPT,
        "coder": coder_reviewer.CODER_PROMPT,
        "coder_progress": coder_reviewer.CODER_PROGRESS_PROMPT,
        "reviewer": coder_reviewer.REVIEWER_PROMPT,
    }
    protocol = read_json(Path(first["batch"]) / "runs" / f"protocol-{first['protocol_sha256']}.json")
    tools = {
        "planner": issue_to_pr.PLANNER_TOOLS.schemas(),
        "coder": issue_to_pr.SEARCH_CODER_TOOLS.schemas(),
        "reviewer": issue_to_pr.SEARCH_REVIEWER_TOOLS.schemas(),
    }
    write_json(output, {
        "audit_sha256": file_sha256(audit_path),
        "head": first["code_head"],
        "code_hashes": hashes,
        "gateway": first["gateway"],
        "model": first["model"],
        "prompts": {name: {**prompt_digest(text), "text": text} for name, text in prompts.items()},
        "tool_schemas": tools,
        "policy": {key: protocol[key] for key in (
            "limits", "run_token_limit", "global_token_limit", "public_test_timeout",
            "docker_probe_timeout", "preflight_policy"
        )},
        "instances": [{key: row[key] for key in (
            "instance", "protocol_sha256", "ledger_sha256", "score_sha256", "candidate_sha256"
        )} for row in rows],
    })


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("audit", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    export(args.audit, args.output)


if __name__ == "__main__":
    main()
