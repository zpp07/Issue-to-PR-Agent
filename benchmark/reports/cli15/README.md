# 给定复现用例，三种工具流程能交付多少补丁？

**4 个 Python 仓库，15 个公开 Issue，三组都接入 `deepseek-flash`。** 每题给出相同的公开复现，另留一份不同输入的独立测试。只评估能否在本地交付并通过检查，不发布 PR。被测产品版本为 [cf10318](https://github.com/zpp07/Issue-to-PR-Agent/commit/cf10318900954142fb566d17709f7493d4676301)。

| 工具流程 | 交付且通过三项检查 | 记录的 tokens | 含失败开销的每份通过补丁 | 运行中位数 |
|---|---:|---:|---:|---:|
| Issue2PR 经济模式 | **11/15** | 889,381 | 80,853 tokens | 69.0 秒 |
| Issue2PR 均衡模式 | **10/15** | 967,590 | 96,759 tokens | 73.6 秒 |
| Claude Code 本地工具循环 | **15/15** | 678,957 | 45,264 tokens | 43.1 秒 |

就这组任务而言，Claude Code 交付更多，记录的 token 用量也更低。Issue2PR 多做了计划范围检查、只读验证和 Reviewer 审查，并保存可供人工审批的补丁与报告摘要。这里没有分离这些环节各自的收益与代价。经济模式比均衡模式少用 **8.1%** tokens，仅 #879 和 #566 触发了 Coder 提前收尾。没有证据证明提前收尾本身能节省 30%。

[逐题原始指标及摘要](records.json) · [离线复算](verify.py) · [打开交互结果页的源文件](review.html)（下载后用浏览器打开）

## 测试通过仍可能漏掉什么？

**[boltons #761](https://github.com/mahmoud/boltons/issues/761)** 要求过滤 HTTPS 链接时忽略大小写。经济组修复了大写与混合大小写，通过了 621 项公开回归、冻结复现和独立用例。但它先遍历传入的 `schemes`，调用者显式传入 `None` 时会触发 `TypeError`。事后追加的兼容性检查在原始基线、均衡组和 Claude Code 补丁上都通过。原始的 11/15 保持不变，其中这一份仍需修订。这里验证的是历史行为，尚未确认上游是否承诺支持该输入。

**[anytree #293](https://github.com/c0fec0de/anytree/issues/293)** 的均衡组通过了冻结复现，但新增的自定义分隔符测试失败，公开验证为 43/44。把生产源码单独应用到干净基线后，原仓定向回归、复现和独立测试都通过。是否应支持自定义分隔符仍需核实。产品没有放行，独立诊断不改变交付结果。

**[more-itertools #1416](https://github.com/more-itertools/more-itertools/issues/1416)** 有两个触发方式。两组最终未放行的源码补丁均通过了 633 项原仓回归和独立的有限序列用例，但公开复现中 `seekable(count(), maxlen=2)` 前进后再相对移动 0 步，下一项仍是 0，预期为 10。只看独立用例也会误判。

## 逐题记录

“通过”要求交付补丁，并在原仓回归、公开复现和独立测试三项中全部通过。Issue2PR 只导出到达 Diff 待审批的补丁。Claude Code 取临时工作区的源码补丁，不要求通过 Issue2PR 的审批流程。

| 仓库与编号 | 主要行为 | 经济 | 均衡 | Claude Code |
|---|---|---|---|---|
| [boltons #921](https://github.com/mahmoud/boltons/issues/921) | Unicode 空白分隔 | 通过 | 通过 | 通过 |
| [boltons #880](https://github.com/mahmoud/boltons/issues/880) | LRU 软未命中计数 | 无候选 | 无候选 | 通过 |
| [boltons #879](https://github.com/mahmoud/boltons/issues/879) | 不可哈希输入分割 | 通过 | 通过 | 通过 |
| [boltons #877](https://github.com/mahmoud/boltons/issues/877) | 端口范围 | 通过 | 通过 | 通过 |
| [boltons #868](https://github.com/mahmoud/boltons/issues/868) | 日期迭代越界 | 通过 | 验证失败 | 通过 |
| [boltons #860](https://github.com/mahmoud/boltons/issues/860) | 超大时间长度报错 | 通过 | 通过 | 通过 |
| [boltons #816](https://github.com/mahmoud/boltons/issues/816) | 大写十六进制前缀 | 通过 | 通过 | 通过 |
| [boltons #805](https://github.com/mahmoud/boltons/issues/805) | 显式传入 read(None) | 通过 | 通过 | 通过 |
| [boltons #796](https://github.com/mahmoud/boltons/issues/796) | 多值字典关键字参数 | 通过 | 通过 | 通过 |
| [boltons #761](https://github.com/mahmoud/boltons/issues/761) | URL scheme 大小写 | 通过，有兼容性反例 | 通过 | 通过 |
| [anytree #293](https://github.com/c0fec0de/anytree/issues/293) | 通配符与分隔符 | 计划被拒 | 新增测试失败 | 通过 |
| [anytree #290](https://github.com/c0fec0de/anytree/issues/290) | 非法赋值后保留父节点 | 环境阻塞 | 环境阻塞 | 通过 |
| [more-itertools #1416](https://github.com/more-itertools/more-itertools/issues/1416) | 有界缓存相对定位 | 复现失败 | 复现失败 | 通过 |
| [humanize #566](https://github.com/python-humanize/humanize/issues/566) | 文件大小进位 | 通过 | 通过 | 通过 |
| [humanize #423](https://github.com/python-humanize/humanize/issues/423) | 极大数有效位数 | 通过 | 通过 | 通过 |

### 失败和额外尝试

- **#880** 两个 Coder 都用完首轮 9 步，没有产生补丁。审计中分别有 7 次和 1 次 `replace_text` 被拒。旧记录无法确定每次是匹配、权限还是其他原因。后续代码增加分类字段，不追填历史原因。
- **#290** 自动定位没有可靠的定向入口，全仓收集缺少 `test2ref`。Claude Code 的 MCP 工具使用预先指定的 3 个测试文件，未遇到相同环境门槛。产品两组另行使用这三份文件重试，均进入编码，分别通过 30/36 和 38/52（后者含新增测试），复现仍失败。额外 243,555 tokens，估算 ¥0.550176，单列于 `extra`。
- **#921** 首次两组均在 Docker 就绪检查停止，0 次模型调用。原始状态和摘要保留在 `extra`。主表采用引擎恢复后的首次有模型运行。若坚持按首次启动统计，经济和均衡分别为 10/15、9/15。Claude Code 未重复运行。
- **快照校验** 产品导入时去掉题目首尾空白。#880 的末尾换行导致评分脚本初次比对失败。后续仅对标题和正文两端做同样的规范化，保留原输入的 SHA-256。未修改题目、模型提交、验收规则或结果。

## 额外验证：五个刻意构造的变异

在三份经济组补丁的独立副本上逐次引入单一错误，保持两类测试不变。数字为测试进程退出码，1 表示检出，0 表示漏检。

| 人为改动 | 公开复现 | 独立用例 |
|---|---:|---:|
| #877 错拒端口 0 | 0 | 1 |
| #877 错拒端口 65535 | 0 | 1 |
| #877 错放端口 65536 | 1 | 0 |
| #761 只规范化全大写，漏掉混合大小写 | 0 | 1 |
| #805 将未指定读取长度固定成 2 | 0 | 1 |

公开复现检出 1 个，独立用例检出另外 4 个。五个反例是看过候选后构造的诊断样本，不能外推成真实缺陷检出率。这项检查没有参与 Agent 决策。

## 协议和复算范围

1. 选取四个已有固定快照的仓库，按公开题面编写单用例复现及独立用例，提前固定文件哈希。各基线公开回归通过、两类用例分别在调用阶段失败。boltons 十题复用同一份 621 项基线回归。另三仓按表中 `public` 的测试文件定向跑。humanize 和 more-itertools 的本地快照提交与上游 SHA 分列。
2. 产品走 [CLI](../../../core/quick_cli.py) 的 `fix --smart --auto --adaptive --repro`，仅将网络取仓替换为固定 Git 对象恢复。Python 3.11，Docker 镜像按摘要固定。每题每组最多 20 次请求、20 万 tokens、估算 ¥1、两轮编码。模型没有收到独立测试。未检验自主生成复现、GitHub 网络可用性或 PR 合并率。
3. Claude Code 在隔离副本中使用文件工具与限定的 MCP 回归工具，每题最多 20 轮和 CLI 预算 $0.50。15 题均有调用 MCP 的记录。两类工具的提示词、推理设置、上下文与检查不同，不能单独归因给多 Agent 架构。
4. 统一评分只应用包目录内的 Python 源码到新基线，排除新增测试对外部判分的影响。产品内部仍须通过新增测试。每份交付物的三项检查都核对同一个 Git 树、只读快照与镜像。未交付不计通过，另测的未批准候选记录在 `unreleased`。
5. 用量包含失败任务。产品两组分别 168 和 179 次模型请求，未知用量 0 次，按输入/输出每百万 2/8 元估算为 ¥2.016716 和 ¥2.188452。Claude Code 记录输入、缓存读取、缓存创建与输出共 678,957 tokens，CLI 显示 $1.778585。两种金额均非服务商账单。耗时从启动子进程至退出，不含外部评分，并发负载可能影响结果。
6. 样本集中在单模块可复现缺陷，其中 10/15 来自 boltons，部分题面提供解决线索。每组每题一次，不能外推到大型仓库、复杂需求或模型总体表现。与早期三题和 SWE-rebench 27 仓分别统计。

在仓库根目录运行以下命令，无需密钥、网络或 Docker。

```bash
python benchmark/reports/cli15/verify.py
```

复算脚本依据脱敏记录核对计数、状态和用量，无法凭哈希重建本地原始日志或重跑模型。Git 对象包、私有验收用例、运行数据库和未批准补丁未提交到公开仓库。
