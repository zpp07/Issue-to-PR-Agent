# P0 overnight diagnostics — paused at user request

The paid runner stopped after two diagnostic cases had reached terminal
product states. Pydantic was interrupted during planning. No Smoke or formal
batch was started. Earlier results remain in
[p0_phase01_2026-11-16.md](p0_phase01_2026-11-16.md). Protocols differ and their
scores are not pooled.

## Results and usage

| Case | Product outcome | Independent result |
| --- | --- | --- |
| Hydra 1791 | This time Git and Docker started. Planner finished and Coder reached 15 steps with no mutation, so Reviewer did not run. Two unapproved command requests were rejected. | No candidate. |
| DVC 4185 | Planner and Coder produced a Diff confined to dvc/dependency/param.py. Reviewer accepted. Public pytest exited 4 because the frozen image lacks moto. | Evaluator stopped during patch application. Hidden result remains unscored. |
| Pydantic 8977 | User pause interrupted Planner. | No final result. |

- Previous protocol: 45 returned calls and 813,275 known tokens. Raw records at
  `.local/p0-v3/`.
- Diagnostic protocol:
  `5a2bc1e5b09670a776003e282e8671f481dd633355dfaeea3cfdd6d19dd01afa`.
  Hydra: 26 returned calls and 463,496 tokens. DVC: 41 returned calls and
  1,136,616 tokens. Pydantic: 10 returned calls and 176,545 tokens, plus one
  unsettled Planner request, call ID 78.
- Cumulative reported usage: **2,589,932 tokens across 122 returned calls**.
  One additional request has unknown usage. Do not assume zero or clear its
  pending entry. Reconcile with provider records before resuming paid work.
- The new runner charges prior usage against the new protocol's batch cap.
  The paused run's SQLite ledger and trace were left intact. Its state
  intentionally prevents an automatic replay or budget carry-forward until
  the incomplete request and run are reconciled.
- Git worktree and image checks, traces, product logs, Diffs and pause summary
  are in `.local/p0-nightly-runs/`. The raw stdout and scorer failure are in
  `.local/p0-nightly-live.log` and `.local/p0-nightly-score.log`.

## Evidence to pick up tomorrow

1. Fix candidate diff serialization before spending more on the model.
   The DVC Diff failed `git apply --no-index --check` with
   `corrupt patch at line 240`. On the same clean snapshot, the same byte
   sequence with one final LF appended passed the check. This comparison used
   stdin and did not write the original artifact or the snapshot. The current
   candidate builder's `.strip()` removes the needed terminator and may also
   remove trailing context whitespace. Preserve Git's output bytes, update
   approvals and candidate evidence together, and test a real git diff
   round trip. First score the saved candidate under a separately recorded
   import fix. Do not promote it to resolved until the hidden tests run.
2. Prepare Hydra's generated parsers before its read-only public validation.
   An isolated probe of `python setup.py antlr` succeeded, added eight files
   under `hydra/grammar/gen/`, and changed or deleted zero base files.
   Evidence is in `.local/p0-hydra-preparation-probe.json`. Keep generated
   artifacts distinct from approved source modifications.
3. The revised DVC image preserves the historical PyYAML and NetworkX pins,
   passes `pip check` and the moto import, and reproduced baseline failure /
   gold pass for DVC 4185. Its public preflight still hit a Docker daemon
   connection failure. The Pydantic dependency image built and passed
   `pip check`. Native public verification against the two rebuilt images
   has yet to pass. Build recipes, logs and private baseline/gold evidence
   remain under `.local/`, separately from the frozen scoring images.
4. Reconcile Pydantic's pending usage and record a bounded environment retry
   before the next paid run. Recheck the three-case gate before opening Smoke.

Preflight / budget code was committed as `86b47cd`. Six targeted P0 tests
passed, including carry-forward budget accounting. No public site edits were
included in this work.
