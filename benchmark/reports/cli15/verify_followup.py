"""Recompute the selected rerun from redacted records. Does not execute patches."""
import hashlib
import json
from pathlib import Path

from verify import STAGES, passed


def main():
    here = Path(__file__).parent
    raw = (here / "records.json").read_text(encoding="utf8")
    prior = json.loads(raw)
    data = json.loads((here / "followup.json").read_bytes())
    assert data["previous_sha256"] == hashlib.sha256(raw.encode()).hexdigest()
    assert prior["head"] == data["previous_head"] != data["head"]
    assert prior["image"] == data["image"]
    arms = ("economy", "balanced")
    selected = {c["issue"]: c for c in prior["cases"] if not all(passed(c[a]) for a in arms)}
    assert len(data["cases"]) == len(selected) == 5
    assert {c["issue"] for c in data["cases"]} == set(selected)
    for case in data["cases"]:
        old = selected[case["issue"]]
        assert all(case[k] == old[k] for k in ("files", "base", "public"))
        for arm in arms:
            row = case[arm]
            assert row["tokens"] == sum(row["role_tokens"].values()) <= 200000
            assert row["calls"] <= 20 and row["unknown"] == 0 and row["estimated_cny"] <= 1
            assert (row["status"] == "awaiting_diff_approval") == ("checks" in row)
            if "checks" in row:
                last = row["validation"][-1]
                assert row["reviewer_started"] and row["review_passed"]
                assert last["diff_sha256"] == row["patch_sha256"] == row["final_diff_sha256"]
                assert last["public_exit"] == last["repro_exit"] == 0
                assert row["source_tree"] != old["base_checks"]["source_tree"]
                for stage in STAGES:
                    assert row["checks"][stage]["collected"] >= old["base_checks"]["checks"][stage]["collected"]
    for arm in arms:
        rows = [c[arm] for c in data["cases"]]
        before = sum(passed(c[arm]) for c in selected.values())
        print(arm, f"{before}/5 -> {sum(map(passed, rows))}/5",
              sum(r["calls"] for r in rows), "calls", sum(r["tokens"] for r in rows), "tokens",
              f"estimated CNY {sum(r['estimated_cny'] for r in rows):.6f}")
    extra = data["posthoc_order"]
    case, = (c for c in data["cases"] if c["issue"] == extra["issue"])
    target = case[extra["arm"]]
    assert "checks" not in target and target["validation"][-1]["tree"] == extra["tree"]
    print("post-hoc only, exit code", extra["code"])


if __name__ == "__main__":
    main()
