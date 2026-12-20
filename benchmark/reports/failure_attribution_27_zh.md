# 正式 27 仓执行与独立评分对照

独立测试被保护规则阻断的样本单列。调用异常和工作流结果可同时出现。

| 任务 | 独立结果 | 独立测试执行 | 产品结果 | 工作流状态 | 失败调用 | 目标/回归退出码 |
| --- | --- | --- | --- | --- | --- | --- |
| ESSS__barril-46 | no_candidate | not_executed_no_candidate | validation_failed | validation_failed | — | —/— |
| ASPP__pelita-696 | resolved | executed | awaiting_diff_approval | awaiting_diff_approval | — | 0/0 |
| 12rambau__sepal_ui-411 | resolved | executed | awaiting_diff_approval | awaiting_diff_approval | — | 0/0 |
| allo-media__text2num-77 | resolved | executed | awaiting_diff_approval | awaiting_diff_approval | — | 0/0 |
| networkx__networkx-4125 | tests_failed | executed | provider_failed | validation_failed | reviewer APITimeoutError: None | 1/0 |
| pavdmyt__yaspin-111 | resolved | executed | awaiting_diff_approval | awaiting_diff_approval | — | 0/0 |
| cloudevents__sdk-python-172 | resolved | executed | awaiting_diff_approval | awaiting_diff_approval | — | 0/0 |
| pythological__etuples-7 | no_candidate | not_executed_no_candidate | provider_failed | planning_failed | planner APITimeoutError: None | —/— |
| coady__multimethod-26 | resolved | executed | awaiting_diff_approval | awaiting_diff_approval | — | 0/0 |
| espdev__csaps-3 | resolved | executed | awaiting_diff_approval | awaiting_diff_approval | — | 0/0 |
| sympy__sympy-27462 | no_candidate | not_executed_no_candidate | provider_failed | validation_failed | coder APIConnectionError: None | —/— |
| Ouranosinc__xclim-214 | tests_failed | executed | budget_exhausted | validation_failed | — | 1/0 |
| ali-ramadhan__matplotloom-7 | tests_failed | executed | awaiting_diff_approval | awaiting_diff_approval | — | 1/0 |
| amjith__fuzzyfinder-19 | tests_failed | executed | awaiting_diff_approval | awaiting_diff_approval | — | 1/0 |
| johnsyweb__python_sparse_list-17 | resolved | executed | awaiting_diff_approval | awaiting_diff_approval | — | 0/0 |
| coddingtonbear__python-measurement-41 | tests_failed | executed | awaiting_diff_approval | awaiting_diff_approval | — | 1/0 |
| geospace-code__pymap3d-66 | no_candidate | not_executed_no_candidate | agent_failed | planning_failed | — | —/— |
| benmaier__binpacking-12 | resolved | executed | awaiting_diff_approval | awaiting_diff_approval | — | 0/0 |
| hylang__hy-1294 | tests_failed | executed | awaiting_diff_approval | awaiting_diff_approval | — | 1/1 |
| lovasoa__marshmallow_dataclass-121 | resolved | executed | budget_exhausted | validation_failed | — | 0/0 |
| lucianopaz__compress_pickle-28 | no_candidate | not_executed_no_candidate | agent_failed | planning_failed | — | —/— |
| lukasgeiter__mkdocs-awesome-pages-plugin-59 | tests_failed | executed | budget_exhausted | validation_failed | — | 1/0 |
| Shopify__shopify_python_api-177 | resolved | executed | awaiting_diff_approval | awaiting_diff_approval | — | 0/0 |
| SirAnthony__slpp-32 | no_candidate | not_executed_no_candidate | provider_failed | planning_failed | planner APITimeoutError: None | —/— |
| allenai__rslearn-142 | candidate_touches_test_harness | blocked_not_executed | awaiting_diff_approval | awaiting_diff_approval | — | —/— |
| litl__backoff-161 | resolved | executed | awaiting_diff_approval | awaiting_diff_approval | — | 0/0 |
| pact-foundation__pact-python-539 | resolved | executed | awaiting_diff_approval | awaiting_diff_approval | — | 0/0 |

源审计 SHA-256 为 `0eb1baa1f5963123b3842071720a1562b0a6596a44ec1a7fbf6942f0d64f6fde`。
逐项账本、轨迹和评分哈希见对应 JSON。失败请求的上游根因需要额外证据。
