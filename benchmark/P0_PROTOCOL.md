# Product benchmark P0 protocol

The first batch is calibration only. The six previously verified SWE-Gym Lite
cases are development tasks. They are not eligible for the 50-issue holdout.
This protocol accepts at most six tasks and has no formal scoring batch mode.

## Phase 0 audit

| Concern | Historical runner | Phase 1 |
| --- | --- | --- |
| Entrypoint | `real_run.run_repair` and `run_review_revise` call the agent loop directly | `IssueToPRWorkflow.create_task`, `IssueToPRService.plan_existing`, hashed plan approval, atomic execution claim, `execute_after_plan_approval` |
| Scope | Editable Python files derived by the harness | Tool writes restricted to the actual approved Planner output |
| Test evidence | Harness-specific validation and controller | Product builds its own candidate, snapshots it and binds public verification to its hash and tree |
| Model and cost | Historical model defaults and fixed RMB approximation | Explicit Flash, metered responses, separate USD estimates and frozen price provenance |
| Retrieval | Changed-file overlap sometimes labeled recall | Ranked tool hits captured before edit. Gold labels and overlap are joined only in the evaluator |
| Publication | Harness produces evaluation results | Capture product outcome and diff, stop before Diff approval or publish |

The target is the first existing ordinary file in Planner order. Missing targets
remain recorded failures. The approval uses product path validation and only
accepts commands the current policy allows without separate human approval.
Runner does not pre-select targets, specialize the Planner prompt, or supply
test paths from the gold record. Product public tests use the native lookup
and fallback. Historical dependencies can cause native public collection to
fail, and that outcome stays visible alongside the independent result.
Hydra parser generation runs only as a separate evaluator preparation command.
It is not a public validation pass or a workaround for public read-only mounts.

## Inputs, isolation and evidence

The evaluator re-extracts the archived base snapshot, freezes file hashes and
Docker image IDs, and proves baseline regression failure, baseline pass-to-pass
success and gold success separately. The repo source and upstream commit remain
provenance; the product uses a new local Git root commit without upstream
history/remotes and a new task database. The six supplied problem statements
were inspected for answer material. The deterministic URL rule withholds
external URLs and retains reproduction steps. Historical corpus provenance is
not proof that a model has never seen the upstream fix during training.

Transfer only the public bundle and run code to the runner process. Never ship
the private attestations, dataset, hidden test patch or scoring output in that
bundle. Agent file tools are scoped to the worktree and exclude Git metadata.
Docker commands are networkless, non-root and use the product's read-only
workspace default. Only the fixed DeepSeek endpoint is intended for inference.
On the same host, separation relies on tool restrictions and Docker. This is
not a protection against arbitrary host execution or a container escape.

Score the saved candidate bytes on a fresh copy after the model has finished.
The frozen hidden test patch is applied only in that copy. Candidate edits to
test/configuration infrastructure or hidden patch targets are ineligible for
resolved credit. A candidate can be independently resolved even if the product
failed public validation or Reviewer rejected it. Report both. Evaluator logs
remain private and must not be sent into subsequent prompts. Test selection and
read-only mounts protect input integrity under normal test execution. Candidate
Python and pytest share a process, so runtime test spoofing needs a separate
adversarial suite and integrity checks before making security claims.

## Budget and reproducibility

A checkout of the recorded product HEAD and hashes covers code, prompts and
tools. Public manifest hashes bind snapshot bytes and image IDs. The evaluator
attestation binds the distinct private inputs and baseline/gold commands.
Re-freeze on meaningful changes. Existing terminal runs are resumed from
SQLite without new calls, and interrupted runs or calls fail closed pending
reconciliation. The batch uses one shared database and one in-flight model call.
Starting a competing batch with a different ledger would reset accounting and
is outside this protocol. Use one dedicated output directory. SDK retries are
disabled. Errors and missing usage stop live progression until checked against
provider records. A response may overshoot the 1.2M per-run or 150M aggregate
threshold by one call. Report cache fields as unavailable if absent. USD
estimates retain both off-peak and peak scenarios, since actual billing depends
on provider timing and reconciliation. Codex usage is a separate ledger.

## Formal experiment decision

Use A as the native product baseline. For B the same model plans and then codes
as a single agent sharing context. It must submit the same structured plan
to the same approval gate before tools can mutate. For C keep Planner and Coder
with the same tool and public gates and record Reviewer as skipped. Neither B
nor C can reuse A's plan, patch or outputs. Before implementing B/C, freeze the
state that replaces Reviewer approval, the limits and which feedback can drive
extra revisions. Report equal-budget comparisons separately from native defaults.

Freeze the 50 tasks before inspecting A results. Keep every instance and
outcome in the denominator, with distinct reporting for infrastructure failures
and any protocol-defined retries. Compute paired differences by Issue and
cluster by repository for uncertainty when feasible. Six tasks are enough to
exercise the pipeline and show per-case costs. Tail quantiles from this set
are descriptive and cannot support a reliable p95 budget commitment.

## Commands

Run from the repository root. Install the project's existing dependencies and
build the four pinned historical benchmark images if absent.

```text
python -m benchmark.evaluator prepare .local/p0/public .local/p0/private
python -m benchmark.product_runner .local/p0/public .local/p0/runs
python -m benchmark.product_runner .local/p0/public .local/p0/runs --limit 3 --live
python -m benchmark.evaluator score .local/p0/public .local/p0/private --runs .local/p0/runs
python -m benchmark.product_runner .local/p0/public .local/p0/runs --summarize
```

Keep the public, private and result directories disjoint. Before spending verify
the exact input attestations, provider endpoint and frozen protocol. Keep the
SQLite ledger, JSON results, traces, test reports and diffs for independent
recomputation. Never enable a host execution fallback.

## 2026-11-17 calibration protocol revision

The three historical calibration cases now use the public component paths
listed in `product_runner.CALIBRATION_PUBLIC_PATHS`. The paths correspond
to the public Issue areas (Hydra defaults, DVC parameter dependencies, and
Pydantic validate_call) and point to pre-existing base tests. They apply to
both preflight and production candidate verification. This scope is smaller
than a full upstream test suite and is not the independent score. Archive
the earlier whole-suite timeouts and collection errors. Never use hidden
selectors or substitute these checks for the private fail-to-pass and
pass-to-pass tests.

The Hydra profile generates ANTLR artifacts in a disposable Docker snapshot
before verification. Preparation may only add ordinary files or directories
within `hydra/grammar/gen`. Original snapshot bytes and modes are checked
after preparation. The test phase runs in the same pinned image with the
prepared snapshot mounted read-only and checks its digest afterwards.

New diffs retain Git's line endings and trailing context. Existing approvals
remain bound to their stored digest. If an old artifact no longer matches the
current serialization, it must be revalidated and approved as a new artifact.
A recovery score for an archived candidate must record original and
reconstructed digests separately, with the candidate tree as provenance.

For a deliberately stopped runner, prefer actual provider usage if it can be
recovered. If the original runner is stopped and the single pending request
matches the exact pause record, `--prior-ledger` plus
`--prior-pause-summary` carries confirmed usage and a conservative 2M token
reserve into the next ledger. It does not modify the previous ledger or
claim the reserved amount was billed. Unexplained usage loss still blocks
progress. Only use `--diagnostic` for limited calibration, and keep its
results separate from strict runs.

## Reviewer and independent test-edit policy

The Reviewer receives the complete candidate diff and summarized public
verification evidence. Full test output remains in task artifacts. Repository
reads over 4,000 characters prompt a narrower read. Review is bounded to eight
turns, with the final turn reserved for a structured conclusion. A reviewer
unable to finish with sufficient evidence fails closed.

The evaluator independently derives paths from Git's parsed diff and checks
them against the runner inventory. A candidate may add a new ordinary
test module outside the protected paths. Existing test files, fixture files,
hidden patch paths, selected hidden targets, and harness/build configuration
remain protected. Apply the whole candidate and run the frozen hidden commands
without collecting the candidate's added tests as scoring targets. This check
protects test inputs against ordinary edits, with the same shared-Python
process threat-model limitation described above. Keep old protocol scores
separate from the revised policy.
