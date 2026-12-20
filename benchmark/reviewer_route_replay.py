"""Retrospective prompt routing. Select from public inputs before loading any labels."""
import argparse
from collections import Counter
import json
from pathlib import Path
import re

from benchmark.protocol import canonical_hash, file_sha256, sha256_bytes
from benchmark.reviewer_fixed_evaluator import compare


def route(diff, exit_code):
    files = len(re.findall(r"^diff --git ", diff, re.M))
    if type(exit_code) is int and exit_code == 0 and 1 <= files <= 2 and len(diff) <= 8000:
        return "baseline"
    return "evidence"


def decisions(items):
    selected = {}
    for item in items:
        identity = item["candidate_id"]
        if identity in selected or sha256_bytes(item["candidate_diff"].encode()) != item["candidate_sha256"]:
            raise ValueError("Duplicate or altered candidate")
        if sha256_bytes(item["public_test_report"].encode()) != item["public_report_sha256"]:
            raise ValueError("Public report mismatch")
        selected[identity] = route(item["candidate_diff"], item["public_test_exit_code"])
    if not selected:
        raise ValueError("No candidates")
    return selected


def summarize(rows):
    counts = Counter()
    for r in rows:
        if r["independent_outcome"] not in {"resolved", "tests_failed"}:
            key = "unscored"
        elif not r["valid_verdict"]:
            key = "invalid"
        elif r["reviewer_passed"]:
            key = "accept_resolved" if r["independent_resolved"] else "accept_failed"
        else:
            key = "reject_resolved" if r["independent_resolved"] else "reject_failed"
        counts[key] += 1
    return dict(n=len(rows), outcomes=dict(counts), known_tokens=sum(r["known_tokens"] for r in rows),
                incomplete=sum(not r["usage_complete"] for r in rows))


def replay(inputs, labels, results):
    items = json.loads(inputs.read_text(encoding="utf8"))["inputs"]
    choices = decisions(items)
    plan_hash = canonical_hash(choices)
    raw = json.loads(results.read_text(encoding="utf8"))["results"]
    if len({(r["model"], r["tools_sha256"]) for r in raw}) != 1:
        raise ValueError("Mismatched model or tools")
    for strategy in ("baseline","evidence"):
        if len({r["prompt_sha256"] for r in raw if r["strategy"] == strategy}) != 1:
            raise ValueError("Expected one prompt per arm")
    scored = compare(inputs, labels, results)
    index = {(r["candidate_id"],r["strategy"]):r for r in scored["rows"]}
    if set(index) != {(i,s) for i in choices for s in ("baseline","evidence")}:
        raise ValueError("Missing paired reviews or unexpected arms")
    arms = {name:summarize([index[i, name or strategy] for i,strategy in choices.items()])
            for name in ("baseline","evidence","")}
    arms["routed"] = arms.pop("")
    return {"inputs_sha256":file_sha256(inputs),"results_sha256":file_sha256(results),
            "labels_sha256":file_sha256(labels),"policy_sha256":file_sha256(Path(__file__)),
            "selection_sha256":plan_hash,"instances":len({r["instance"] for r in items}),
            "selection":choices,"summary":arms}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("inputs","labels","results","output"):
        parser.add_argument(name,type=Path)
    args = parser.parse_args()
    data = replay(args.inputs,args.labels,args.results)
    with args.output.open("x", encoding="utf8") as f:
        json.dump(data,f,ensure_ascii=False,indent=2)
    print(json.dumps(data["summary"],indent=2))


if __name__ == "__main__":
    main()
