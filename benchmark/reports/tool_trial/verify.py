"""Recompute reported metrics using only the public JSON export (no model, network or Docker)."""
import json
from pathlib import Path

CHANNELS = ("public", "provided", "accept")


def passed(checks, base):
    for name in CHANNELS:
        code, ok, total = checks[name]
        if code != 0 or ok != total or total != base[name][2] or total < 1:
            return False
    return True


def replay(mutations):
    """Replay the four assertion predicates on these inputs, without executing generated code."""
    expected = mutations["budget"]["expected"]
    reference = str(2**944) + "Y"
    for label, fn in {
        "correct": lambda x: str(x // (1024**8)) + "Y",
        "wrong": lambda x: str(x // (1024**8) + 1) + "Y",
        "unsigned": lambda x: str(abs(x) // (1024**8)) + "Y",
        "suffix": lambda x: "invalidY",
    }.items():
        pos, neg = fn(2**1024), fn(-(2**1024))
        assertions = {
            "after": pos == "1431979786515" + "070" * 0 + "Y" or pos.endswith("Y"),
            "budget": pos == expected and neg == "-" + pos and neg.startswith("-") and neg[1:] == pos,
            "provided": pos == reference,
            "signed": pos == reference and neg == "-" + reference,
        }
        for name, accepted in assertions.items():
            if int(not accepted) != mutations[name]["checks"][label]:
                raise ValueError(f"Replay mismatch: {name}/{label}")


def summarize(data):
    replay(data["mutations"])
    cases = data["cases"]
    for case in cases.values():
        base = case["base_checks"]
        if [base[k][0] for k in CHANNELS] != [0, 1, 1]:
            raise ValueError("Unexpected baseline")
    for arm in ("product", "repeat", "claude"):
        successes = tokens = 0
        elapsed = 0.0
        for case in cases.values():
            row = case["runs"][arm]
            tokens += row["tokens"]
            elapsed += row["seconds"]
            if arm == "claude":
                if sum(row["usage"].values()) != row["tokens"]:
                    raise ValueError("Inconsistent CLI token counts")
                produced = row["status"] == "local_patch"
            else:
                produced = row["status"] == "awaiting_diff_approval"
                if produced and (row["rounds"][-1]["public_exit"] or row["rounds"][-1]["repro_exit"]):
                    raise ValueError("Failed internal gate")
            if produced != ("checks" in row):
                raise ValueError("Missing score or score assigned to a rejected patch")
            successes += int(produced and passed(row["checks"], case["base_checks"]))
        print(f"{arm}: {successes}/{len(cases)}, tokens={tokens:,}, seconds={elapsed:.1f}")
    for name, row in data["mutations"].items():
        checks = row["checks"]
        if set(checks) != {"correct", "wrong", "unsigned", "suffix"} or set(checks.values()) - {0, 1}:
            raise ValueError("Missing run or execution error")
        caught = sum(checks[k] for k in ("wrong", "unsigned", "suffix"))
        print(f"{name}: correct accepted={checks['correct'] == 0}, faulty rejected={caught}/3")


if __name__ == "__main__":
    summarize(json.loads(Path(__file__).with_name("records.json").read_bytes()))
