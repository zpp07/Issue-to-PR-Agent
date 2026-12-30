"""Recompute the local CLI diagnostics. No network, model, or Docker required."""
import json
from decimal import Decimal
from pathlib import Path


def check(condition, label):
    if not condition:
        raise ValueError(label)


def summary(label, rows):
    delivered = verified = restored = calls = unknown = tokens = 0
    rmb = Decimal(0)
    for r in rows:
        u = r["usage"]
        calls += u["calls"]
        tokens += u["tokens"]
        unknown += u["unknown"]
        rmb += u["estimated_rmb"]
        ready = r["status"] == "awaiting_diff_approval"
        delivered += ready
        rounds = r["rounds"]
        green = bool(rounds) and rounds[-1]["public_exit"] == rounds[-1]["repro_exit"] == 0
        restored += green
        check(not ready or green, label)
        check(("checks" in r) == ready and not (ready and "diagnostic" in r), label)
        check(u["unknown"] == int("timeout" in r), label)
        checks = r.get("checks") or r.get("diagnostic")
        if checks:
            check({"accept", "public"} <= set(checks), label)
            check(all(c["exit"] == 0 and c["passed"] == c["cases"] > 0
                      for c in checks.values()), label)
            verified += ready
    print(f"{label:12} n={len(rows)} green={restored} ready={delivered} ready+verified={verified}"
          f" requests={calls} unknown={unknown} known_tokens={tokens} est_CNY={rmb:.6f}")
    return calls, unknown, tokens, rmb


def main():
    data = json.loads(Path(__file__).with_name("records.json").read_text(encoding="utf8"),
                      parse_float=Decimal)
    groups = {"fixed": ("repeat", "next"), "replay": ("plain", "guided"),
              "auto": ("budget", "nexttrial", "oracle11")}
    check([len(data[k]) for k in groups] == [3, 2, 5], "case counts")
    for name, arms in data["replay"].items():
        start = data["fixed"][name]["repeat"]["rounds"][0]
        check(start["public_exit"] == 1 and start["repro_exit"] == 0, name)
        check(all(arm["rounds"][0] == start for arm in arms.values()), name)
    new = []
    for group, arms in groups.items():
        for arm in arms:
            rows = [case[arm] for case in data[group].values()]
            totals = summary(arm, rows)
            if arm not in {"repeat", "budget"}:
                new.append(totals)
    print("New requests, unknown usage, known tokens, estimated CNY:", *map(sum, zip(*new)))


if __name__ == "__main__":
    main()
