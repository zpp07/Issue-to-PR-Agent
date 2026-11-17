# P0 calibration continuation — 2026-11-17

## Archived DVC recovery

The archived DVC 4185 diagnostic patch was reconstructed from the saved Git
base and candidate tree `da787330606d52130cefe1bc163372e6ac042bf7`. Its legacy
serialization (universal newlines, then trim) reproduces the original artifact
exactly. The restored diff retained 119 CRLF payload line endings and the final
newline. The new SHA-256 and original SHA-256 are in
`.local/p0-nov17-dvc-recovery/reconstruction.json`. It passed `git apply --check`
on the frozen base. Independent tests ran in the original pinned image and
passed 7 fail-to-pass and 5 pass-to-pass tests. The original product status
remains `validation_failed` because the old public test image lacked moto.
No additional model calls were used for this recovery.

## Strict three-case calibration

Code: `f1f9628`. Protocol:
`44ca899391900296c76bb662bec9665c7182b2ea7b4822952eee5605a222b43d`.

All three cases passed public component preflight on pinned images and had
independent baseline failure, baseline pass-to-pass, and gold success
attestations. Hydra's public prep added eight parser artifacts inside the
allowed directory. The strict fixture did not use the diagnostic bypass.

| Issue | Product result | Independent outcome | Provider tokens |
| --- | --- | --- | ---: |
| Hydra 1791 | Approved plan. Coder reached 15 steps without a mutation. Unsafe or unapproved shell commands were refused. | No candidate | 547,428 |
| DVC 4185 | Ready for Diff approval, with passing public tests and an accepting Reviewer. | Candidate changed protected test files, including a private patch target. Frozen policy rejected it before hidden execution. | 1,043,835 |
| Pydantic 8977 | Approved plan. Coder reached 15 steps without a mutation. | No candidate | 695,409 |

All 90 provider calls returned usage. This round consumed 2,286,672 tokens
(2,221,900 input, 64,772 output). Of input, 1,853,184 hit the cache and
368,716 missed. The frozen rate estimate is USD 0.09973 to 0.19946.
Cumulative confirmed usage before targeted follow-up is 4,876,604 tokens.
The separate 2M reserve for the earlier interrupted request brings budget
accounting to 6,876,604 tokens. The reserve is not an estimate of billed usage.
Per-model Codex task tokens are unavailable.

Raw records are in `.local/p0-nov17-frozen/`. The score of the restored DVC
candidate belongs to the earlier diagnostic protocol. The current strict run
resolved 0/3 under its frozen policy. The two runs are not pooled.

## Decision

The infrastructure fix is separately verified, but this cohort does not
justify broader spending. Two Coder traces show extensive search and reads
without an edit. Product approval of a candidate that changes public tests
also does not mean that its hidden evaluator will accept it. The next
controlled change is an explicit no-progress decision in Coder and read-only
protection for the independent oracle. Keep legitimate test edits and
protected evaluator paths as an explicit protocol decision before Smoke.
No Smoke, formal 50-case run, or GitHub PR has been started.

The full product test suite passed 175 with 4 skipped when rerun without
concurrent container load. The product Coder now uses the existing structured
no-progress controller after eight turns without an edit in its first round.
It can make a justified minimal edit, request one targeted read, or report
insufficient evidence. It retains the same approval and command limits.
The evaluator now injects hidden tests after Hydra's writable preparation,
and rejects prep that changes original bytes or adds files outside the parser
directory. The focused P0 and controller suite passed 32 tests.

## Targeted follow-up

- Pydantic 8977 on `91c48d7`: the Coder received the eighth-turn reminder,
  chose a minimal edit, and changed only `pydantic/_internal/_std_types_schema.py`.
  Independent scoring passed 4 fail-to-pass and 284 pass-to-pass test
  instances. Public tests passed. Reviewer did not certify the candidate
  because a response crossed the 1.2M run cap. The run used 39 calls and
  1,276,210 tokens. This is a successful candidate for the fixed test
  selection, with an unsuccessful product approval workflow. One pair of runs
  cannot isolate the effect of the controller from sampling.
- Hydra 1791 first failed before any model call because Git's real run
  directory crossed Windows' path limit. A dry-run Git add on the same
  directory failed without `core.longpaths` and passed with it. Commit
  `1f518b7` enables it on each new benchmark repository.
- Hydra then passed preflight and reached Planner, which emitted prose
  embedded in an affected file path. Safety validation rejected the plan.
  It used 11 calls and 309,879 tokens. No Coder or Reviewer ran. The planner
  now specifies concrete paths and records submit-time validation errors as a
  retryable planning failure. Review orchestration also exits after the
  exhausted round to prevent duplicate public verification.

Follow-up artifacts are under `.local/p0-nov17-coder-followup/` and
`.local/p0-n17h/`. Across today's paid work, 140 calls returned 3,872,761
tokens. Total confirmed campaign usage is 6,462,693 with a separately
recorded 2M reserve, for 8,462,693 in total budget accounting.
Today's estimated cost was USD 0.17154 to 0.34308. The latest planner and
review-budget fixes were exercised offline. No further paid runs were
started after the targeted checks.

Smoke remains gated on repeatable candidate generation, approved product
outcomes, and a frozen test-edit policy for the independent evaluator. The
four additional Smoke cases still require verified base/gold test evidence.
Final offline validation: full suite 175 passed, 4 skipped. Explicit P0 suite 14 passed, including invalid-plan retry and single verification on budget exhaustion.
