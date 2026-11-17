# Ten-repository Issue-to-PR evaluation

Each task used one new public Issue from a distinct repository. The candidate
was produced by the ordinary Planner, Coder, Reviewer, and approval workflow
with DeepSeek Flash. The independent evaluator scored the saved patch against
the fixed base and private tests. The pipeline stopped at Diff approval.

## Evaluation protocol

- A case became eligible after the original base reproduced the regression,
  the reference repair passed its independent tests, and the unmodified
  public suite accepted the reference production changes. Environments and
  test selections were fixed before the first request on each case.
- The product code and model configuration were held constant. The benchmark
  runner received one checkout fix partway through. Modin's `.gitattributes`
  was converting LF to CRLF on Windows, so synthetic Git repositories now
  preserve archive line endings. All batches still check the original
  snapshot digest. The separate invocation hashes remain in the ledgers.
- The batch sequence was `.local/formal-ten-wave2/` through
  `.local/formal-ten-wave6/`. Each batch contains public inputs, private
  attestations, provider usage, and its exact saved candidates. The preceding
  ledger was carried into the next batch. Earlier replay runs are excluded
  from the ten-case score.
- The final Hydra case was #1915. The reference for #2290 required a change
  to an existing public assertion and did not qualify. MONAI used the
  official CPU wheel verified by SHA-256. The pandas image used native
  extensions from the 2.0.0 wheel because Debian package-index downloads
  prevented building the exact snapshot's extensions. Both its mounted
  Python source and test inputs came from the frozen archive. This limits
  the pandas result to the verified Python path under that binary setup.

## Results

Independent repair passed **7/10 (70%)**. The product reached Diff approval
for **9/10 (90%)**. **6/10 (60%)** cleared both checks on the same candidate.
All ten tasks are included in each denominator.

| Issue | Independent repair | Diff approval reached | Tokens |
| --- | --- | --- | ---: |
| Dask #9212 | Passed | Yes | 385,360 |
| Hydra #1915 | Passed | Yes | 508,237 |
| Pydantic #6283 | Passed | Yes | 553,365 |
| Moto #5865 | Passed | Yes | 508,315 |
| mypy #10174 | Protected test changed | Yes | 698,389 |
| Modin #6298 | Passed | Yes | 593,551 |
| Conan #12397 | Passed | No, budget exhausted | 1,207,110 |
| DVC #5148 | Protected test changed | Yes | 857,831 |
| pandas #51605 | Passed | Yes | 787,989 |
| MONAI #2454 | Protected test path changed | Yes | 476,203 |

The protected paths were `mypy/test/testcheck.py`, `tests/utils/__init__.py`
in DVC, and `tests/test_to_tensor.py` in MONAI. The MONAI file was absent at
base and its path was reserved by the hidden test patch. The independent
evaluator rejected those candidates at the test boundary before running
hidden tests. Conan passed both public and independent tests, but spent its
task budget in the review and revision loop.

All 387 model calls returned usage. The ten tasks consumed 6,576,350 tokens.
The recorded pricing snapshot estimates USD 0.361–0.722 for these tasks.
The full campaign ledger ended at 19,104,961 confirmed tokens plus 4,000,000
reserved for earlier requests with unknown usage. Candidate hashes, protocol
identifiers, and the sum of the ledgers were checked against all ten scores.
The local regression run reported 176 passed and 4 skipped. The targeted
archive checkout regression also passed.

The results describe this scoped set of Issues. Test-path protection was the
largest cause of independent failures. The agent can be prevented from
editing existing test infrastructure during the benchmark using public
paths alone. The isolated evaluator must still detect collisions with private
test paths such as the new MONAI filename.

## Recompute

Run from the repository root with the project Python environment and Docker.

```powershell
foreach ($wave in 2..6) {
    $batch = ".local/formal-ten-wave$wave"
    python -m benchmark.evaluator score "$batch/public" "$batch/private" --runs "$batch/runs"
    python -m benchmark.product_runner "$batch/public" "$batch/runs" --summarize
}
```
