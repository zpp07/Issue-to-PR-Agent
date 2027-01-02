"""Offline arithmetic and consistency checks for the follow-up. Python 3.10+."""
import hashlib
import json
from pathlib import Path
import runpy
from statistics import median

HERE = Path(__file__).resolve().parent
previous = runpy.run_path(str(HERE.parent / "cli_blind8" / "verify.py"))
check = previous["check"]
verify_run = previous["verify_run"]
PRODUCT = ("economy", "balanced")
ALL = (*PRODUCT, "claude")
HEAD = "e79e8f07c5b8c61448dfccc79319efd73e97a5ab"


def read(name, digest):
    raw = (HERE / name).read_bytes().replace(b"\r\n", b"\n")
    check(hashlib.sha256(raw).hexdigest() == digest, name)
    return json.loads(raw)


def indexed(data):
    rows = {c["issue"]: c for c in data["cases"]}
    check(len(rows) == len(data["cases"]), "duplicate issue")
    return rows


def summarize(group, cases):
    for arm in ALL:
        rows = [c for c in cases.values() if arm in c["runs"]]
        if not rows:
            continue
        runs = [c["runs"][arm] for c in rows]
        pairs = [verify_run(c, arm) for c in rows]
        delivered = sum(d for d, _ in pairs)
        passed = sum(p for _, p in pairs)
        tokens = sum(r["tokens"] for r in runs)
        cost = "cli_usd" if arm == "claude" else "estimate_cny"
        total = sum(r[cost] for r in runs)
        times = [r["seconds"] for r in runs if r["tokens"]]
        print(group, arm, f"delivered={delivered}/{len(runs)} passed={passed}/{len(runs)}",
              f"tokens={tokens} per_pass={tokens / passed if passed else 'n/a'}",
              f"median_s={median(r['seconds'] for r in runs):.3f}",
              f"active_median_s={median(times):.3f}", f"{cost}={total:.6f}")


def main():
    old = read("../cli_blind8/records.json", "b28bd7eb4ccac814acd54b877e6c3fdbcfe4a681fb29367d5ba97361cc25031f")
    previous["summarize"](old)
    prior = indexed(old)
    retry = read("retry.json", "20d3bb24fc5cab65a1e8f2546553e8f2f31adf5bf5a8e804d7171377db27c835")
    fresh = read("fresh.json", "a6c51526931ef22f88ead58e9c502937537cdaa532df86be4c5f8ba4a4336d40")
    probe = read("probe.json", "3753267c47f46acf6c05b5b1076a7e47d0a3d2669a4e0b0694d34aa0b5c97ada")
    for group, data in (("retry", retry), ("fresh", fresh), ("probe", probe)):
        check(data["head"] == HEAD and data["model"] == old["model"], group)
        check(data["limits"] == old["limits"], "limits")
        for case in data["cases"]:
            base = case["baseline"]
            check(base["origin"]["code"] == base["base-public"]["code"] == 0, "baseline")
            for key in ("base-provided", "base-accept"):
                check(base[key]["code"] == base[key]["counts"]["failed"] == 1, key)
                check(base[key]["counts"]["failure"]["phase"] == "call", key)
            for arm, run in case["runs"].items():
                if arm == "claude":
                    check(not run["is_error"] and run["mcp_runs"] > 0, "control")
                    continue
                check(not run["unknown"], "unknown usage")
                if run["status"] == "invalid_reproduction":
                    check(run["calls"] == 0 and not run["validation"], "preflight")
                for record in run["acceptance"]:
                    check(record["tree"] in {v["tree"] for v in run["validation"]}, "tree")
                    if record["coverage"]:
                        ids = sorted(z["id"] for z in record["coverage"])
                        check(ids == list(range(1, record["count"] + 1)), "coverage IDs")
        summarize(group, indexed(data))

    failed = {(url, arm) for url, c in prior.items() for arm in PRODUCT if not verify_run(c, arm)[1]}
    retried = {(url, arm) for url, c in indexed(retry).items() for arm in c["runs"]}
    check(failed == retried and len(failed) == 10, "retry cohort")
    for url, c in indexed(retry).items():
        check(all(c[k] == prior[url][k] for k in c if k != "runs"), "retry inputs")
    originals = indexed(fresh)
    repos = {url.split("/issues/")[0] for url in originals}
    check(len(originals) == len(repos) == 4, "fresh repos")
    check(repos.isdisjoint(url.split("/issues/")[0] for url in prior), "repeated repo")
    check(all(set(c["runs"]) == set(ALL) for c in originals.values()), "missing arm")
    stopped = {(url, a) for url, c in originals.items() for a in PRODUCT
               if c["runs"][a]["status"] == "invalid_reproduction"}
    check(stopped == {(url, a) for url, c in indexed(probe).items() for a in c["runs"]}, "probe cohort")
    for url, c in indexed(probe).items():
        orig = originals[url]
        check(all(c[k] == orig[k] for k in ("base", "pkg", "image", "public")), "probe environment")
        for key in ("accept.py", "issue.json"):
            check(c["sha256"][key] == orig["sha256"][key], key)
        check(c["sha256"]["provided.py"] != orig["sha256"]["provided.py"], "changed repro")
        for r in c["runs"].values():
            extra = r["original_recheck"]
            check(extra["tree"] == r["source_tree"], "recheck tree")
            check(extra["repro_sha256"] == orig["sha256"]["provided.py"], "original repro")
            check(extra["exit"] == 0 and extra["counts"]["passed"] == 1, "original result")
    print("Cohorts, input digests, token sums, delivery gates and original rechecks verified.")


if __name__ == "__main__":
    main()
