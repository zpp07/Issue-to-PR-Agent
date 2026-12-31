"""Offline consistency checks and metrics. No network, models, Docker or third-party modules."""
import hashlib
import json
from pathlib import Path
from statistics import median

HERE = Path(__file__).resolve().parent
ARMS = ("economy", "balanced", "claude")
GATES = ("public", "provided", "accept")


def check(condition, where):
    if not condition:
        raise ValueError(f"Inconsistent evidence at {where}")


def verify_run(case, arm):
    run = case["runs"][arm]
    key = f"{case['issue']} {arm}"
    check(run["seconds"] > 0 and run["tokens"] == sum(run["usage"].values()), key)
    if arm != "claude":
        for field in ("calls", "tokens", "unknown"):
            check(run[field] == sum(role[field] for role in run["roles"].values()), key)
        check(run["calls"] <= 20 and run["tokens"] <= 200_000, key)
        check(run["unknown"] == len(run["errors"]), key)
        u = run["usage"]
        check(round(run["estimate_cny"] * 1_000_000) == 2 * u["input"] + 8 * u["output"], key)
        delivered = run["status"] == "awaiting_diff_approval"
        if delivered:
            last = run["validation"][-1]
            check(last["diff_sha256"] == run["patch_sha256"], key)
            check(last["public_exit"] == last["repro_exit"] == 0, key)
            check(run["roles"]["Reviewer"]["calls"] > 0 and not run["unknown"], key)
    else:
        check(run["turns"] <= 20 and run["mcp_runs"] <= 3, key)
        delivered = run["changed_files"] > 0 and not run["scope_rejected"]
    check(delivered == ("checks" in run) == ("patch_sha256" in run), key)
    if not delivered:
        if arm != "claude" and run["validation"]:
            replay = run["posthoc_unapproved"]
            last = run["validation"][-1]
            check(replay["patch_sha256"] == last["diff_sha256"], key)
            check(replay["source_tree"] == last["tree"], key)
            check(set(replay["checks"]) == set(GATES), key)
            for gate in ("public", "provided"):
                code = last["public_exit" if gate == "public" else "repro_exit"]
                check(replay["checks"][gate]["exit"] == code, key)
        return False, False
    check(set(run["checks"]) == set(GATES), key)
    success = True
    for gate, evidence in run["checks"].items():
        evidence_key = f"{key} {gate}"
        counts = evidence["counts"]
        original = case["baseline"]["base-" + gate]["counts"]
        check(counts and counts["collected"] == original["collected"], evidence_key)
        check(evidence["exit"] in (0, 1), evidence_key)
        check((evidence["exit"] == 0) == (counts["failed"] == 0), evidence_key)
        if evidence["exit"] == 0:
            check(counts["passed"] >= max(original["passed"], 1), evidence_key)
        else:
            success = False
    return True, success


def summarize(data):
    check(data["head"] == "fe6b03a77055a6ff26166363c270150d723e6325", "commit")
    check(tuple(data["arms"]) == ARMS and data["model"] == "deepseek-flash", "protocol")
    cases = data["cases"]
    check(len(cases) == len({c["issue"].split("/issues/")[0] for c in cases}) == 8, "cases")
    for case in cases:
        base = case["baseline"]
        check(set(case["runs"]) == set(ARMS), case["issue"])
        check(base["origin"]["code"] == base["base-public"]["code"] == 0, case["issue"])
        for name in ("base-provided", "base-accept"):
            red = base[name]
            check(red["code"] == red["counts"]["failed"] == 1, case["issue"])
            check(red["counts"]["failure"]["phase"] == "call", case["issue"])
    totals = {}
    for arm in ARMS:
        pairs = [verify_run(case, arm) for case in cases]
        runs = [case["runs"][arm] for case in cases]
        tokens = sum(run["tokens"] for run in runs)
        passes = sum(success for _, success in pairs)
        money = "cli_usd" if arm == "claude" else "estimate_cny"
        totals[arm] = {
            "delivered": sum(delivered for delivered, _ in pairs),
            "passed": passes,
            "unapproved_passed_posthoc": sum(
                all(e["exit"] == 0 for e in r["posthoc_unapproved"]["checks"].values())
                for r in runs if "posthoc_unapproved" in r
            ) if arm != "claude" else None,
            "total": len(runs),
            "reported_tokens": tokens,
            "tokens_per_pass": round(tokens / passes, 2) if passes else None,
            "unknown_product_requests": None if arm == "claude" else sum(r["unknown"] for r in runs),
            "median_seconds": round(median(r["seconds"] for r in runs), 2),
            money: round(sum(r[money] for r in runs), 6),
        }
    return totals


if __name__ == "__main__":
    raw = (HERE / "records.json").read_bytes().replace(b"\r\n", b"\n")
    check(hashlib.sha256(raw).hexdigest() == "b28bd7eb4ccac814acd54b877e6c3fdbcfe4a681fb29367d5ba97361cc25031f", "records.json (LF)")
    print(json.dumps(summarize(json.loads(raw)), indent=2))
