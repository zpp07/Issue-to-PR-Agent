"""Recompute the 15-issue CLI trial from its redacted records, without a network."""
from collections import Counter
import json
from pathlib import Path
from statistics import median

ARMS = ("economy", "balanced", "claude")
STAGES = ("public", "provided", "accept")


def passed(row):
    if "checks" not in row:
        return False
    return all(row["checks"][key]["code"] == 0 and row["checks"][key]["passed"] > 0
               and row["checks"][key]["failed"] == 0 for key in STAGES)


def summarize(data):
    cases = data["cases"]
    assert len({c["issue"] for c in cases}) == len(cases) == 15
    assert len({c["issue"].split("/issues/")[0] for c in cases}) == 4
    for c in cases:
        base = c["base_checks"]["checks"]
        assert [base[k]["code"] for k in STAGES] == [0, 1, 1]
        for arm in ARMS:
            r = c[arm]
            if arm == "claude":
                assert r["tokens"] == sum(r["usage"].values())
            else:
                assert r["tokens"] == sum(r["role_tokens"].values())
                assert (r["status"] == "awaiting_diff_approval") == ("checks" in r)
                if "checks" in r:
                    assert r["patch_sha256"] == r["validation"][-1]["diff_sha256"]
                    assert r["validation"][-1]["public_exit"] == r["validation"][-1]["repro_exit"] == 0
            if "checks" in r:
                assert r["source_tree"] != c["base_checks"]["source_tree"]
                assert r["checks"]["public"]["collected"] >= base["public"]["collected"]
    for arm in ARMS:
        rows = [c[arm] for c in cases]
        n = sum(map(passed, rows))
        tokens = sum(r["tokens"] for r in rows)
        unit = "cli_usd" if arm == "claude" else "estimated_cny"
        print(arm, f"{n}/{len(rows)}", f"{tokens:,} tokens",
              f"tokens/success={tokens/n:.1f}" if n else "no successes",
              f"median={median(r['seconds'] for r in rows):.2f}s",
              f"{unit}={sum(r[unit] for r in rows):.6f}")
        print("  ", dict(Counter(r["status"] for r in rows)))
        if arm == "claude":
            print("  MCP used", sum(r["mcp_runs"] > 0 for r in rows),
                  "denied", sum(r["denials"] for r in rows), "turns", sum(r["turns"] for r in rows))
        else:
            rejected = Counter()
            for r in rows:
                rejected.update(r.get("rejections", {}))
            print("  early stops", sum(r["controller_stop"] for r in rows),
                  "requests", sum(r["calls"] for r in rows), "unknown", sum(r["unknown"] for r in rows),
                  "recorded rejected tools", dict(rejected))
    print("extra attempts", sum(r["tokens"] for r in data["extra"]),
          round(sum(r["estimated_cny"] for r in data["extra"]), 6))
    print("unreleased diagnostics (outside score)")
    for row in data["unreleased"]:
        print(" ", row["number"], row["arm"], [row["checks"][k]["code"] for k in STAGES])
    mutants = data["mutations"]
    print("mutants caught", *(sum(r[k] == 1 for r in mutants) for k in ("provided", "accept")),
          sum(1 in (r["provided"], r["accept"]) for r in mutants), "of", len(mutants))
    print("post-hoc #761 exit codes", {k: v["code"] for k, v in data["compatibility"].items()})


if __name__ == "__main__":
    summarize(json.loads(Path(__file__).with_name("records.json").read_bytes()))
