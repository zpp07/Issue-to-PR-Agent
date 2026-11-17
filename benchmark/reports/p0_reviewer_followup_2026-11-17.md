# P0 Planner and Reviewer follow-up — 2026-11-17

Product and evaluator code: `3602970`. Input snapshots and images match the
previous two targeted cases. Protocol:
`b0129a929d9ad19a4a9ff98c7370da7a1d2c2751f6819ed65c26bdd815d5c7fd`.
Both cases passed strict public preflight. The earlier
[calibration report](p0_calibration_2026-11-17.md) remains separate.

- **Hydra 1791:** Planner produced concrete paths and passed approval.
  At Coder step 8 the no-progress controller prompted a minimal edit.
  The candidate modifies only `hydra/core/default_element.py`.
  Its independent suite passed 18 fail-to-pass and 34 pass-to-pass test
  instances. The product suite independently found a compatibility regression:
  97 passed, 1 failed. The failing case was
  `test_include_nested_group_global[option_override:include_nested_config_item_global]`.
  The proposed override key changed from `group1/group2` to
  `group1/group2@_global_` and no longer accepted the existing override syntax.
  The first Reviewer correctly refused approval and pointed to that error.
- The next Reviewer round timed out at request 55 with unknown usage. The
  meter blocked further requests and the batch stopped. The planned Pydantic
  case never started. This run does not provide a paired comparison of
  Reviewer spend on Pydantic. Hydra's Reviewer returned usage for 13 requests
  across two rounds, totaling 165,787 known tokens.
- The new `new-public-test-modules-v1` scoring rule parses the actual diff
  with Git, permits additions of standalone public test modules, and rejects
  changes to existing tests, hidden patch targets, selected scoring paths,
  fixtures, and harness configuration. The candidate is applied in full.
  Keep hidden resolution and product readiness as separate fields in score
  artifacts. A candidate must clear both gates for expansion.

The ledger records 54 returned calls, 964,886 confirmed tokens in this
protocol, and 7,427,579 confirmed tokens across the campaign. Previously
reserved unknown usage is 2M. The newly timed-out request is still unresolved
and is not included in either number. Its provider request ID is unavailable.
Do not discard the ledger entry or replay it automatically.

After the run, Reviewer failures were made terminal for the current workflow,
so a timeout no longer starts another Coder/Reviewer cycle or repeats public
verification on the same candidate. The budget guard remains in force.
Evidence, logs, and the exact patch are in `.local/r17b/`. No Smoke run,
formal score, or PR was initiated. Twelve additional version-compatible
Smoke candidates were identified from the local corpus and remain metadata
only. Before expansion, verify baseline/gold, reconcile the timeout, and
require candidates to pass both product and independent validation.

## Reference compatibility check

The published production fix was applied to a fresh evaluator-only workspace.
With the unchanged public acceptance suite, it produced the same result as
the candidate: 97 passed and the same nested global override case failed.
The upstream test patch changes this case from `group1/group2=file2` to
`group1/group2@_global_=file2`. The pre-existing test expresses behavior
that the upstream fix intentionally revised.

Keep Hydra 1791 as a migration calibration case, with its original product
and independent outcomes retained. Treat reference/public compatibility
as an intake requirement for the backward-compatible Smoke cohort. Run both
the base and official production patch against the declared public commands
before freezing case eligibility. Record cases when the reference requires
legitimate updates to existing tests and evaluate them under a separate
migration protocol. Apply this rule before measuring agents.
The reference-only evidence is in `.local/r17b/private/reference-public-check.json`.

Final full regression: 175 passed, 4 skipped.
Focused P0 suite: 17 passed, including termination on a Reviewer timeout.
