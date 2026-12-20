"""Run either evaluation arm with the shared, official Flash stage ledger."""
import argparse
from pathlib import Path
import sys
from unittest.mock import patch

from benchmark import formal_reviewer_off, product_runner
from benchmark.quality_budget import StageBudget, metered_product_runtime

STAGE_LEDGER = Path(__file__).resolve().parents[1] / ".local" / "formal-quality-stage.sqlite3"
OFFICIAL_URL = "https://api.deepseek.com"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("arm", choices=("baseline", "reviewer-off"))
    parser.add_argument("runner_args", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    STAGE_LEDGER.parent.mkdir(parents=True, exist_ok=True)
    budget = StageBudget(STAGE_LEDGER)
    runtime = (
        formal_reviewer_off.experiment_runtime(budget)
        if args.arm == "reviewer-off"
        else metered_product_runtime(product_runner, budget)
    )
    make_client = product_runner.make_client

    def official_client(**kwargs):
        if kwargs.get("base_url", OFFICIAL_URL) != OFFICIAL_URL:
            parser.error("The evaluation stage uses the official DeepSeek route")
        if product_runner.MODEL != "deepseek-flash":
            parser.error("The shared reservation is configured for deepseek-flash")
        return make_client(**(kwargs | {"base_url": OFFICIAL_URL}))

    with (
        patch.object(sys, "argv", [sys.argv[0], *args.runner_args]),
        patch.object(product_runner, "make_client", official_client),
        runtime,
    ):
        product_runner.main()


if __name__ == "__main__":
    main()
