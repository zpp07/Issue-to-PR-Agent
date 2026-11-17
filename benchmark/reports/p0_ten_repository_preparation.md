# Ten-repository benchmark preparation

The target is at least six independent repairs out of ten new Issues, one per
repository. Also report how many of those same ten reach Diff approval with
public tests and Reviewer passing. Keep all scored failures. Count the DVC
diagnostic separately because the Issue was already used for development.

## Product revision

`6a05b4d` reserves two Reviewer steps for the validated `review_finish` tool.
The terminal Flash request disables thinking and requests that specific tool.
Other steps retain the original request configuration. The benchmark prompt
informs the agent to preserve existing tests and create a separate test file
when needed. The evaluator still enforces its independent test boundary.
Local regression passed 176 tests with 4 skips.

DVC #4125 was rerun using the same base, image and independent tests. In the
first review round the provider still returned unavailable read tools in both
reserved steps. In the second round it returned a valid passing verdict.
The candidate passed the independent target regression and all seven
regression instances, and reached `awaiting_diff_approval`. The replay used
56 requests and 1,111,572 confirmed tokens. Evidence is in
`.local/a17-review-recheck/`. Campaign usage reached 11,328,376 confirmed
tokens plus 4,000,000 separately reserved for earlier uncertain usage.

## New candidates

The preliminary shortlist favors reports with a specific behavior or
component. These Issues were selected before running the model on any of them.

| Repository | Issue | Scope |
| --- | ---: | --- |
| MONAI | 2454 | Tensor conversion dimensions |
| Conan | 12397 | Meson linker arguments |
| Dask | 9212 | Enum hashing |
| Hydra | 2290 | Instantiation error message |
| Moto | 5865 | ECS missing-cluster error |
| DVC | 5148 | Empty `.gitignore` cleanup |
| Modin | 6298 | Argmin/argmax on NaN inputs |
| pandas | 51605 | Empty iterable with `MultiIndex.isin` |
| Pydantic | 6283 | Root-model construction |
| mypy | 10174 | Strict equality and optional types |

The first pass with existing images identified a missing pytest marker plugin
on Dask, a reference change to an existing public assertion on Hydra, a
missing WebDAV test dependency on DVC, and an incompatible pydantic-core on
Pydantic. The raw outcomes live in `.local/formal-ten-existing-images/`.
All ten upstream snapshots have been downloaded. With `pydantic-core==0.42.0`
pinned to its project declaration, Pydantic #6283 passed intake. Its image tag
is `issue-to-pr-formal:pyd6283`, and the attestation is in `.local/pyd6283-intake/`.
Dask's explicit `pytest-rerunfailures==10.3` load restored public verification
(91 passed, 34 skipped). The independent reference still failed in the
adjusted image. Evidence is in `.local/dask9212-explicit-intake/`.
The other six repositories still need case-specific images and intake.
The ten-case formal run is pending.

Pin dependencies and rerun the base and reference for each chosen Issue. If
the existing public suite encodes behavior the reference intentionally changes,
select another Issue based on pre-run compatibility or evaluate migrations
in a separately declared cohort.

The runner supports ten entries. A formal manifest lists each entry as
`[instance_id, docker_tag, public_test_selector]`. All ten must qualify before
the formal manifest is emitted. Then run the same frozen revision across all
ten and score from the exact saved candidates.

```powershell
python -m benchmark.formal_pilot .local/formal-ten --target 10 --cohort .local/formal-ten-cohort.json
python -m benchmark.product_runner .local/formal-ten/public .local/formal-ten/runs --limit 10 --live --prior-ledger .local/a17-review-recheck/runs/batch.sqlite3
python -m benchmark.evaluator score .local/formal-ten/public .local/formal-ten/private --runs .local/formal-ten/runs
python -m benchmark.product_runner .local/formal-ten/public .local/formal-ten/runs --summarize
```
