# Can patch size tell us when to ask for a more careful review?

**Engineering note · Issue-to-PR Agent · Retrospective analysis**

When a patch passes public tests, asking a language model to check each requirement against the evidence seems like a sensible next step. On our historical sample, that extra instruction still let through **four of nine patches that failed independent tests**. A simple routing rule changed how often the reviewer returned a usable verdict, but it did little to reduce token usage.

## What we measured

We reused 44 recorded reviews of 22 fixed patch candidates from 17 tasks. Every candidate had two reviews with the same model and read-only tools. One used the original prompt. The other explicitly asked the reviewer to check the task requirements against the patch, public tests and source code.

For the offline routing experiment, we selected the original prompt when public tests passed and the diff touched one or two files and contained at most 8,000 characters. We selected the evidence prompt otherwise. This chose 8 original-prompt reviews and 14 evidence-prompt reviews. The routing function had no access to independent test labels.

| Review policy | Correct approvals | Correct rejections | False approvals | False rejections | Invalid verdicts | Review tokens |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Original | 9 | 4 | 4 | 3 | 2 | 1,389,066 |
| Evidence | 8 | 5 | 4 | 4 | 1 | 1,436,178 |
| Offline routing | 10 | 5 | 4 | 3 | 0 | 1,379,632 |

We counted a candidate as resolved if it passed the independent target and regression checks. Thirteen candidates met that criterion. We reported invalid verdicts separately so that a failure to return a decision would earn no credit.

## What we decided

**Keep the existing production policy.** The replay used 0.68% fewer review tokens than the original prompt. All three policies had the same false-approval count. A valid verdict can still be wrong.

This was an exploratory analysis of previously inspected data. Some candidates came from successive rounds of the same task. We did not measure how the reviewer would change a subsequent edit, and the inputs did not include the current product's frozen reproduction gate.

The next experiment should freeze new candidates from held-out repositories, compare full tool access with evidence-only review and a routing policy, and measure false approvals before comparing costs. A separate test should start each revision from the same patch and include the cost of failed tasks in cost per resolved issue.

[Policy and scoring code](../benchmark/reviewer_route_replay.py) · [Per-candidate choices and hashes](../benchmark/reports/reviewer_route_offline_v1.json) · [Chinese note and reproduction instructions](REVIEW_ROUTING.md)

The published summary supports inspection of the choices and counts. Recomputing all scores requires the original local artifacts.
