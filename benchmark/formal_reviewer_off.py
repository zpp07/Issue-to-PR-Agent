"""Experimental runner that stops after public verification, before LLM review.

This entry point leaves the product implementation and baseline files intact.
Run it in a separate process and a separate output directory.
"""
from contextlib import contextmanager
from pathlib import Path
import sys
from unittest.mock import patch

import coder_reviewer
import issue_to_pr
from benchmark import product_runner
from benchmark.protocol import file_sha256
from benchmark.quality_budget import REQUEST_RESERVE, STAGE_LIMIT, metered_product_runtime


class ReviewOmitted(Exception):
    def __init__(self, usage):
        self.usage = usage


def without_reviewer(*args, **kwargs):
    run_agent = coder_reviewer.run_agent
    emit = kwargs.get("on_event")

    def stop_before_review(client, prompt, *agent_args, **agent_kwargs):
        if prompt == coder_reviewer.REVIEWER_PROMPT:
            if emit is not None:
                emit({"action": "reviewer_omitted", "status": "not_run", "phase": "reviewer", "round": 1})
            raise ReviewOmitted(agent_kwargs["usage"])
        return run_agent(client, prompt, *agent_args, **agent_kwargs)

    with patch.object(coder_reviewer, "run_agent", stop_before_review):
        try:
            return coder_reviewer.multi_agent_review(*args, **kwargs)
        except ReviewOmitted as omitted:
            # The product interprets False as absence of the required approval.
            # The reason and trace distinguish intentional omission from rejection.
            return False, ["reviewer_not_run: experiment"], 1, omitted.usage


@contextmanager
def experiment_runtime(budget=None):
    original_protocol = product_runner.protocol

    def experiment_protocol(bundle):
        return {
            **original_protocol(bundle),
            "arm": "reviewer_off",
            "reviewer_policy": "omit_llm_review_after_first_public_verification",
            "experiment_source_sha256": file_sha256(Path(__file__)),
            "stage_budget": {"limit": STAGE_LIMIT, "request_reserve": REQUEST_RESERVE},
        }

    with (patch.object(issue_to_pr, "multi_agent_review", without_reviewer),
          patch.object(product_runner, "protocol", experiment_protocol),
          metered_product_runtime(product_runner, budget)):
        yield


def main():
    if any(arg.startswith("--") and "--live".startswith(arg) for arg in sys.argv[1:]):
        raise SystemExit("Paid execution requires the shared stage budget coordinator")
    with experiment_runtime():
        product_runner.main()


if __name__ == "__main__":
    main()
