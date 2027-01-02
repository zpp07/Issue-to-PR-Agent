"""Check the four paired product reruns without model, network or Docker access."""
from collections import Counter
from pathlib import Path
import runpy


def main():
    parent = Path(__file__).resolve().parent.parent
    prior = runpy.run_path(str(parent / "cli_followup4" / "verify.py"))
    read, check = prior["read"], prior["check"]
    old = read("fresh.json", "a6c51526931ef22f88ead58e9c502937537cdaa532df86be4c5f8ba4a4336d40")
    new = read("../cli_replay4/records.json", "7afc306d647601500cc866a7c3f5beb68908e5b4c1c34ac59867de645016d9ea")
    focused = read("../cli_replay4/focused.json", "33725445ab1a124421721efac5f5c46c1540d4685cdb05021b111d806532c156")
    check(focused["head"] == "67cc42ebb04cf8ec700b375431bd8f1d5e57dc80", "focused product")
    check(new["head"] == "4497308a21686ce3b0b4ad34fd4f1fefe7f9330c", "product")
    for field in ("model", "limits", "freeze_sha256"):
        check(focused[field] == new[field] == old[field], field)
    before, after = map(prior["indexed"], (old, new))
    check(len(after) == 4 and before.keys() == after.keys(), "same issue set")
    for issue, case in after.items():
        for field in ("base", "image", "public", "pkg", "sha256", "baseline"):
            check(case[field] == before[issue][field], (issue, field))
        check(set(case["runs"]) == set(prior["PRODUCT"]), issue)
        for run in case["runs"].values():
            check(not run["unknown"] and run["estimate_cny"] <= 1, issue)
            check(len(run["validation"]) <= 2, issue)
            for audit in run["acceptance"]:
                check(audit["tree"] in {v["tree"] for v in run["validation"]}, issue)
                check(len(audit["rejections"]) <= 2, issue)
                if audit["coverage"]:
                    ids = sorted(v["id"] for v in audit["coverage"])
                    check(ids == list(range(1, audit["count"] + 1)), issue)
    subset = prior["indexed"](focused)
    failed = {i for i, c in after.items() if not prior["verify_run"](c, "economy")[1]}
    check(set(subset) == failed and len(subset) == 2, "focused selection")
    for issue, case in subset.items():
        for field in ("base", "image", "public", "pkg", "sha256", "baseline"):
            check(case[field] == before[issue][field], (issue, field))
        check(set(case["runs"]) == {"economy"}, issue)
        run = case["runs"]["economy"]
        check(len(run["validation"]) <= 2 and run["estimate_cny"] <= 1, issue)
        audit = run["acceptance"][-1]
        check(audit["tree"] == run["validation"][-1]["tree"], issue)
        check(sorted(v["id"] for v in audit["coverage"]) == list(range(1, audit["count"] + 1)), issue)
        check(all(v["satisfied"] is True for v in audit["coverage"]), issue)
    prior["summarize"]("original", before)
    prior["summarize"]("replay", after)
    prior["summarize"]("focused", subset)
    for label, data in (("original", before), ("replay", after), ("focused", subset)):
        runs = [r for case in data.values() for a, r in case["runs"].items() if a in prior["PRODUCT"]]
        rejections = sum((Counter(r.get("rejections", {})) for r in runs), Counter())
        print(label, "calls", sum(r["calls"] for r in runs), "tokens", sum(r["tokens"] for r in runs),
              "rejections", dict(rejections))


if __name__ == "__main__":
    main()
