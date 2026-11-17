# Formal A-arm pilot — 2026-11-17

We ran the production Planner, Coder, Reviewer, approval workflow, and Docker
verification on fresh Issues with `deepseek-flash` and independent scoring. We started the formal
pilot directly, before completing the proposed ten-case Smoke cohort. Each
case had a fixed upstream base, Docker image ID, public selector, and private
scoring attestation before its first model request. No GitHub PR was created.

## Results

| Repository and Issue | Product result | Independent score | Calls | Tokens | Wall time |
| --- | --- | --- | ---: | ---: | ---: |
| Hydra #1551 | Plan approved. Coder exhausted 15 steps with an empty diff. | `no_candidate` | 26 | 361,462 | 128 s |
| Pydantic #9066 | Candidate passed the selected public test. Reviewer crossed the 1.2M per-task threshold on its fourth call. | `candidate_touches_test_harness` | 30 | 1,226,207 | 268 s |
| DVC #4125 | Candidate passed public tests. Two Reviewer rounds used their full step allowance without a passing conclusion. The third Coder round reached the 1.2M per-task threshold. | `resolved` | 61 | 1,201,556 | 256 s |

Independent resolution was **1/3** and product readiness was **0/3**.
DVC passed the independent target regression and all seven parametrized
pass-to-pass test instances. Its 1,735-byte, 48-line candidate changed
`dvc/output/base.py` and `dvc/output/local.py`. It had no CRLF sequences.
The two rates are descriptive results from three different Issues and
successive code revisions. No comparison arms were run.

### Protocol and evidence

- Hydra #1551 used `04d0f4c` and protocol `6888eb1bf4c61e6f6488a883c27e662a8bccc8663237aaeea20fe19901a67214` under `.local/a17/`.
- Pydantic #9066 used `775c643` and protocol `24d29a08adf7f99ba2f293368c3602cb03423290f7993a50ca81e86f0323b2b9` under `.local/a17p/`.
- DVC #4125 used `7f5689e` and protocol `ce44d98244418ebda4c79d7507f20b25b7ece4b65ce186091a8e745de281cdf1` under `.local/a17d2/`.
- Each run directory contains the exact candidate, plan, trace, reports, result,
  and SQLite call ledger. The independent result lives in `private/*.score.json`.
  Its `protected_paths` shows that Pydantic modified the existing scoring file
  `tests/test_json_schema.py`. Hidden tests were gated off for that candidate.
- All 117 requests returned usage for 2,789,225 tokens. The recorded pricing
  snapshot gives an estimated USD 0.127935–0.255870. Including previous runs,
  10,216,804 tokens are confirmed. Two earlier requests with unknown usage
  have a combined 4,000,000-token reserve, for 14,216,804 budgeted tokens
  against the runner's 150M cap. `usage.json` in each run's parent directory
  records prompt, cache, completion, and rate breakdowns.

## Fixes between runs

- The archived Pydantic candidate was 616,492 bytes and 16,910 lines, including
  8,465 CRLF sequences. The Windows file tool had converted untouched LF lines
  when writing text. Writes now explicitly preserve the source line endings,
  and newly created files preserve the supplied content bytes. The archived
  candidate and score are preserved as run. Impact on model spend is unmeasured.
- DVC fixture routing now limits the `--confcutdir` and synthetic pass-to-pass
  selection shortcuts to unit-test cases. DVC #4125 uses the original functional
  fixtures and the frozen pass-to-pass list. Its evaluator image registers the
  existing runner UID/GID 65532 so the Git branch fixture can resolve its user.
- Full local regression in the project virtual environment with
  `python -m pytest -q --tb=short` passed 175 tests with 4 skips. The suite
  checks LF and CRLF edits and a newly created LF file. Existing FastAPI
  startup deprecation warnings were present. `git diff --check` passed for
  the benchmark and product changes.

## Intake

- DVC #4166 and Pydantic #8793 failed reference public verification in their
  current images. Those intake failures are in `.local/a17/intake.json`.
- The first Pydantic #9066 intake attempt exercised a whole module and found
  two unrelated Callable warning failures even with the reference production
  patch. Before any model call for this Issue, the public selector was fixed to
  `tests/test_json_schema.py::test_ipv4address_type`. The independent suite was
  retained. The case qualified on this focused protocol.
- DVC #4125 required native functional fixtures and the benchmark user in the
  Docker image. The qualified intake and attestation are in `.local/a17d2/`.
  The base reproduced the target failure and the reference passed both gates.
  The image `issue-to-pr-dvc:formal-functional` was derived from
  `issue-to-pr-dvc:p0-nightly-compatible` with the following Dockerfile.

  ```dockerfile
  FROM issue-to-pr-dvc:p0-nightly-compatible
  RUN groupadd --gid 65532 benchmark && useradd --uid 65532 --gid 65532 --home-dir /tmp --no-create-home --shell /usr/sbin/nologin benchmark
  ```

  The base digest was `sha256:67a869438a147e49667784ed5901714a70c4f449fa92435370486e1a2cd21204`.
  The final image ID returned by Docker is pinned by the case attestation.

## Recompute the DVC result

Run from the repository root with the project Python environment and Docker.
These commands reuse the exact saved candidate and request ledger offline.

```powershell
python -m benchmark.product_runner .local/a17d2/public .local/a17d2/runs --summarize
python -m benchmark.evaluator score .local/a17d2/public .local/a17d2/private --runs .local/a17d2/runs
```

## Next batch

The three repositories produced usable scoring and budget evidence. Two cases
exposed a recurring gap between public-test completion and a valid review
conclusion. The Hydra trace also recorded five rejected Coder tool calls,
including three commands outside the approved plan, and no mutations. Before
starting the 50-by-3 comparison, diagnose the review termination path and the
Coder's handling of refused commands. Freeze the ensuing product revision
and test the next small cohort directly on new formal Issues. Retain valid
failures in the denominator and keep this pilot separate from that cohort.
