# Reviewer 消融完整对照

24 仓均已完成证据核对与独立评分。两组使用同题、同公开快照和相同独立验收定义。关闭组在首轮公开验证后结束，原基线可以继续修订。

| 指标 | 原基线 | Reviewer 关闭组 |
| --- | ---: | ---: |
| 独立验收通过 | 11/24 | 11/24 |
| 已确认 Tokens | 12,651,897 | 8,417,725 |
| 耗时中位数（秒） | 155.7 | 113.4 |

关闭组有 4 仓由失败转为通过、4 仓由通过转为失败、16 仓结果一致。11 个配对至少一组规划失败，其中 5 个验收结果改变。模型执行随机性以及首轮候选差异限制了归因。相同候选的 Reviewer 判断和修订结果另见阶段报告的逐轮回放。

关闭组账本 450 次请求结算。另有一次超时缺失用量，按 2,000,000 Tokens 全额保守占用阶段预算，累计 10,417,725 / 60,000,000。表中用量不含保守额度。星号表示至少一组用量不完整。

| 样本 | 原基线独立结果 | 关闭组独立结果 | 原基线 Tokens | 关闭组 Tokens | 原基线秒 | 关闭组秒 |
| --- | --- | --- | ---: | ---: | ---: | ---: |
| SirAnthony__slpp-32 | no_candidate | resolved | 87,087* | 359,036* | 104.4 | 163.7 |
| lukasgeiter__mkdocs-awesome-pages-plugin-59 | tests_failed | no_candidate | 1,210,698 | 160,869 | 337.7 | 67.7 |
| lucianopaz__compress_pickle-28 | no_candidate | resolved | 267,824 | 386,237 | 61.7 | 133.4 |
| lovasoa__marshmallow_dataclass-121 | resolved | no_candidate | 1,203,721 | 235,858 | 438.3 | 39.1 |
| hylang__hy-1294 | tests_failed | no_candidate | 790,293 | 252,408 | 755.7 | 122.8 |
| benmaier__binpacking-12 | resolved | resolved | 508,295 | 281,148 | 181.7 | 125.0 |
| geospace-code__pymap3d-66 | no_candidate | no_candidate | 217,005 | 236,744 | 99.5 | 108.3 |
| coddingtonbear__python-measurement-41 | tests_failed | no_candidate | 635,125 | 224,273 | 249.7 | 84.8 |
| johnsyweb__python_sparse_list-17 | resolved | resolved | 232,130 | 250,987 | 89.0 | 84.0 |
| amjith__fuzzyfinder-19 | tests_failed | tests_failed | 223,048 | 125,217 | 154.9 | 65.8 |
| ali-ramadhan__matplotloom-7 | tests_failed | tests_failed | 265,483 | 243,882 | 144.5 | 97.0 |
| Ouranosinc__xclim-214 | tests_failed | resolved | 1,210,292 | 525,702 | 420.5 | 151.9 |
| sympy__sympy-27462 | no_candidate | resolved | 307,842* | 641,819* | 160.7 | 349.6 |
| espdev__csaps-3 | resolved | resolved | 620,512 | 486,446 | 115.5 | 132.9 |
| coady__multimethod-26 | resolved | no_candidate | 585,012* | 38,771* | 246.4 | 118.4 |
| pythological__etuples-7 | no_candidate | tests_failed | 76,777* | 494,881* | 76.5 | 263.6 |
| cloudevents__sdk-python-172 | resolved | resolved | 470,448 | 279,887 | 122.0 | 88.6 |
| pavdmyt__yaspin-111 | resolved | no_candidate | 454,853 | 201,289 | 153.5 | 65.1 |
| networkx__networkx-4125 | tests_failed | no_candidate | 577,519* | 268,724* | 297.5 | 57.1 |
| allo-media__text2num-77 | resolved | resolved | 460,641 | 594,572 | 156.4 | 107.7 |
| Shopify__shopify_python_api-177 | resolved | candidate_touches_test_harness | 255,322 | 362,666 | 136.7 | 119.4 |
| ESSS__barril-46 | no_candidate | no_candidate | 746,066 | 706,691 | 82.6 | 85.0 |
| ASPP__pelita-696 | resolved | resolved | 529,529 | 635,739 | 246.0 | 175.7 |
| 12rambau__sepal_ui-411 | resolved | resolved | 716,375 | 423,879 | 359.6 | 198.0 |
