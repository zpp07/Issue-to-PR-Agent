<p align="center">
  <img src="docs/images/issue2pr.svg" width="100%" alt="Issue-to-PR Agent — Reproduce. Patch. Verify. Review.">
</p>

<p align="center">
  <a href="https://github.com/zpp07/Issue-to-PR-Agent/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/zpp07/Issue-to-PR-Agent/actions/workflows/ci.yml/badge.svg"></a>
  <img alt="Python 3.10+" src="https://img.shields.io/badge/Python-3.10%2B-3975a6">
  <img alt="Docker verification" src="https://img.shields.io/badge/Docker-verification-2476d1">
  <img alt="Human approval" src="https://img.shields.io/badge/PR-human%20approval-087f73">
</p>

<p align="center">
  <strong>给一个 Python 仓库的 GitHub Issue，拿回一份可审查的补丁、测试记录和费用明细。</strong>
</p>

<p align="center">
  <a href="https://zpcode.online/replay.html#demo"><strong>▶ 观看实录 · 2:07</strong></a>　·　
  <a href="#start">快速开始</a>　·　
  <a href="benchmark/reports/cli15/README.md">15 题工具对照</a>　·　<a href="#evaluation">27 仓评测</a>　·　
  <a href="#source">源码导航</a>　·　
  <a href="docs/QUICK_FIX.md">CLI 手册</a>
</p>

## 一次真实修复

[Inspect AI 的 JSONL 加载器](https://github.com/UKGovernmentBEIS/inspect_ai/issues/6474) 遇到空白行就会中断。修复时还要守住一个边界：**可以跳过空白行，格式错误的 JSON 仍须报错。**

Agent 在基线 `d1684677d` 上修改了读取逻辑，补充回归测试。工作台记录了 **294 项测试通过**，随后完成了人工 Diff 审批和模拟发布。点击画面查看完整操作。

[![Inspect AI 实录：查看读取逻辑、回归测试和审批对象](docs/images/inspect-ai-demo.jpg)](https://zpcode.online/replay.html#demo)

[直接播放 MP4](https://zpcode.online/inspect-ai-demo.mp4) · [免密钥回放](https://zpcode.online/replay.html) · [项目设计](https://zpcode.online/project.html)

<a id="start"></a>

## 快速开始

在可信目录中使用 Python 3.10+ 和 Git。下面的命令只查询公开 Issue，无需模型密钥或 Docker。

```bash
git clone https://github.com/zpp07/Issue-to-PR-Agent.git
cd Issue-to-PR-Agent
python -m pip install -e .
issue2pr scan mahmoud/boltons
```

想减少重复贡献，可用 `issue2pr scan mahmoud/boltons --no-pr` 只看尚未检索到 PR 正文引用的候选。运行 `issue2pr doctor` 可检查 Git、Docker Linux 引擎、输出盘和密钥配置。两者均不调用模型。

**想边聊边选？** 运行 `issue2pr`，在终端里输入以下命令。用 `@2` 指向列表第二项，用 `#2` 指向仓库的 2 号 Issue。

```text
/repo mahmoud/boltons
/issues 3
/analyze all
```

`/analyze all` 搜索提及这些 Issue 的 PR，并查找贡献指南。搜索可能遗漏关联，限流时可用 `/list` 查看已保存的候选。配置模型后，还可以直接问「比较这三个问题的复现难度，先不要改代码」。

**0.9 预览版**　输入 `/recommend` 筛选本仓库任务，`/criteria` 查看验收项，`/estimate` 查看成本依据。支持 Python 以及显式配置可信镜像的 [Node 子项目](docs/SMART_CLI.md#node)。

**已有 Issue 链接？** 输入 `/go 链接` 开始无模型预检，`/wait` 等待完成，`/explore` 查看相关源码和建议测试。GitHub 限流时可用 `/quota`、`/login session` 或 `/import 题面.json`。[智能预检与费用控制](docs/SMART_CLI.md)

**选好后再修。** 启动 Docker Linux 引擎，在本地环境配置 `DEEPSEEK_API_KEY`。只处理有权发送给模型的代码。自然语言对话和生成补丁会产生模型费用。

```text
/budget 2
/fix @2
/jobs
/wait
/diff
/test
/cost
/report
```

在交互终端里，`/check @2` 可先免费检查测试收集。单题预检和确认后的修复在后台执行，期间可以继续对话。`/jobs` 查看进度，`/wait` 等待结果，`/cancel` 请求取消。

有定向配置时可先用 `/check focused`。同题修复默认沿用本会话最近成功预检的范围，`/fix full` 切回仓库默认范围。任务中断后，用 `/diagnose` 查原因、`/diff` 看留存的候选。用 [`/retry focused` 或 `/retry full`](docs/QUICK_FIX.md#修复中止后检查并重验原补丁) 仅在本机重验，不消耗模型额度，也不会批准补丁。

**测试已过，模型却超时了？** 对已验证的 Python 候选，可用 [`/review` 单独恢复审查](docs/QUICK_FIX.md#单独恢复审查)。从原始提交重建同一份补丁，重新核对 Docker 测试后仅请求 Reviewer。原任务保留，未确认用量单列，后续审批仍由你决定。

终端会在修复前要求确认。`/budget 2` 设置会话的人民币估算停止阈值，后台修复预留剩余额度的 90%，结束后按用量记录结算。实际账单取决于服务商。修复结束后，打开 `.local/issue2pr/<运行编号>/review.html` 查看记录。只有通过验证和审查的候选才会导出 `candidate.patch`。

<details>
<summary><strong>已有 Issue 链接？用一条命令复现并修复</strong></summary>

将示例链接替换为目标 Issue。命令使用运行时的默认分支，不保证历史问题仍可复现。

```bash
issue2pr fix https://github.com/mahmoud/boltons/issues/896 --reproduce --adaptive --budget 1 --token-limit 320000
```

- 先用 `--inspect-only` 检查仓库配置，或用 `--check` 在 Docker 中收集测试。这两种检查均不调用模型。
- `--reproduce` 在规划前冻结复现用例，要求它在基线失败、在候选上通过。`--adaptive` 根据验证结果和变更规模调整审查路径。
- 默认先展示计划。快速模式保护已有测试，仅接受受限的 Python 改动。依赖无法满足、测试无法收集或复现失败时，先查看报告。

批量处理、费用计算、会话恢复及验证等级见 [CLI 手册](docs/QUICK_FIX.md)。如需在个人 Fork 上创建分支，请在修复前阅读 [Fork 贡献流程](docs/QUICK_FIX.md#fork-贡献流程)。

</details>

<details>
<summary><strong>用本地工作台审阅补丁，或运行离线测试</strong></summary>

```bash
python -m pip install -e ".[dev,web]"
python -m pytest -q
docker build -t issue-to-pr-runner:phase3 -f docker/Dockerfile .
python service_http.py --open --fake-publisher
```

工作台默认位于 `http://127.0.0.1:8765/`。离线测试无需模型密钥。`--fake-publisher` 仅模拟发布，实际规划和修复仍会调用模型。

[工作台部署](docs/WORKBENCH_DEPLOYMENT.md) · [Draft PR 发布流程](docs/GITHUB_DRAFT_PR.md)

</details>

<a id="evaluation"></a>

## 补丁真的修好了吗？

**[四仓原用例复测](benchmark/reports/cli_replay4/README.md)**　修复两类异常复现误拦后，均衡模式交付且三项通过 **4/4**，经济模式 **2/4**。经济模式有一份补丁通过全部公开测试，却漏掉题面明确提到的另一条执行路径。补强逐项审查后单独复测两条失败任务，结果单列。已知题复测不代表新仓泛化能力。[离线复算](benchmark/reports/cli_replay4/verify.py)

**[新版复测与 4 个新仓库对照](benchmark/reports/cli_followup4/README.md)**　旧题 10 个失败组合中有 6 个重新运行后交付并通过。新题首轮经济模式 **2/4**、均衡模式 **1/4**、Claude Code 受限工具循环 **4/4**。两题的异常复现写法阻塞了模型调用。改写断言后的诊断补丁均通过原版复现，单列记录，未回填首轮成绩。[离线复算](benchmark/reports/cli_followup4/verify.py)

**[8 个新仓库盲测](benchmark/reports/cli_blind8/README.md)**　同一模型、固定定向测试，每组每题只跑一次。经济模式交付 3 份、三项全过 **2/8**，均衡模式交付 5 份、全过 **4/8**，Claude Code 受限工具循环全过 **8/8**。两种产品模式都漏掉了 semver 的第二条输入路径。另有一份连接中断后未审查的补丁在事后复查中全过，仍计为未交付。[逐题记录](benchmark/reports/cli_blind8/records.json) · [离线复算](benchmark/reports/cli_blind8/verify.py)

**[同一模型、三种工具流程、15 个真实 Issue](benchmark/reports/cli15/README.md)**　用 DeepSeek Flash 生成本地候选，在干净基线上检查原仓回归、公开复现和独立用例。经济模式交付并通过 **11/15**，均衡模式 **10/15**，Claude Code 工具循环 **15/15**。本组没有显示出相对 Claude Code 的成本或成功率优势。对照的交付要求不同，详见协议。

**[5 道失败题复测](benchmark/reports/cli15/README.md#失败题复测)**　改进精确编辑提示、修订预算和按类定位测试后，两种模式各交付并通过 **4/5**。未放行的 anytree #290 在修订后通过 96 项定向测试和复现，事后检查仍发现回滚会改变兄弟节点顺序。复测只涵盖已知难题，单独统计。

**一个漏检案例**　[boltons #761](https://github.com/mahmoud/boltons/issues/761) 的经济组候选通过 621 项公开回归和两份用例，事后发现显式传入 `schemes=None` 会触发异常。[下载逐题结果页](https://raw.githubusercontent.com/zpp07/Issue-to-PR-Agent/master/benchmark/reports/cli15/review.html)后可离线展开查看三组结果，也可直接[复算记录](benchmark/reports/cli15/verify.py)。

**[Agent 写错了测试怎么办？](benchmark/reports/oracle_revision/README.md)**　boltons #855 的复现用例凭空补了 269 个零。查看系统如何在冻结前发现问题，以及为什么五题中只有两题最终进入人工审批。附[可离线复算的记录](benchmark/reports/oracle_revision/records.json)。

**[从失败候选到上游 Draft PR](benchmark/reports/tool_trial/README.md)**　anytree 的修改通过 7 项独立用例，却被 Agent 自己写的测试拦下。查看[修订后的上游草稿 #297](https://github.com/c0fec0de/anytree/pull/297)、三题 Claude Code 工具对照和 16 次断言验证。

**[一次失败补丁复盘](benchmark/reports/quick_revision/README.md)**　boltons #859 的修订通过了 3 项独立用例和 621 项原仓回归，Reviewer 仍发现死代码并拒绝交付。复盘包含五题预算对照、三组固定补丁回放和可离线复算的记录。

在 [Nebius SWE-rebench](https://huggingface.co/datasets/nebius/SWE-rebench) 的 `default/test` 中选取 **27 个仓库各 1 题**，用冻结的产品工作流生成候选，再由独立评分器运行目标测试和回归测试。这是项目历史样本的结果，不代表官方排行榜或当前版本重跑成绩。

| 评测问题 | 结果 | 判定依据 |
| :--- | ---: | :--- |
| 补丁是否通过独立验收？ | **13 / 27** · 48.1% | 独立目标测试、回归测试均通过 |
| 工作流是否交付了可审查的 Diff？ | **17 / 27** · 63.0% | 到达 `awaiting_diff_approval` |
| 两项是否同时满足？ | **12 / 27** · 44.4% | 同一任务同时满足以上条件 |

**为什么要分开看？** 在 17 个待审批任务中，4 个未通过独立测试，另有 1 个因触及测试保护范围被阻断，独立测试未执行。反过来，`marshmallow_dataclass-121` 的候选通过了独立测试，工作流却在交付前耗尽预算。

**Reviewer 值得多少成本？** 24 题配对对照中，原流程与关闭 Reviewer 的流程均有 **11/24** 通过独立验收，但有 4 题变好、4 题变差。关闭组已确认的 Token 用量少约 **33%**。两组首轮候选和修订机会不同，部分调用用量缺失，无法据此断言 Reviewer 没有价值。

[逐题来源与基线](benchmark/reports/正式27题来源核对表.md) · [27 题评分明细](benchmark/reports/failure_attribution_27_zh.md) · [Reviewer 对照](benchmark/reports/p0_reviewer_comparison_zh.md) · [22 个固定候选的离线策略回放](docs/REVIEW_ROUTING.md) · [English research note](docs/REVIEW_ROUTING_EN.md) · [早期 E2 实验](benchmark/real/experiments/E2_REPORT.md)

<a id="source"></a>

## 从一次请求读懂源码

| 入口 | 关键问题 | 实现 |
| :--- | :--- | :--- |
| **交互与调度** | 一句「修第二个」怎么落到具体任务？ | [会话与工具路由](core/interactive.py) 保存候选次序，确认后交给 [CLI](core/quick_cli.py) 调用产品服务。 |
| **定位与修复** | 模型如何找到代码并限制改动范围？ | [检索](core/search.py) 默认组合 BM25、哈希向量和词法重排。[产品服务](issue_to_pr.py) 协调 Planner、Coder 与只读 Reviewer。 |
| **验证** | 测试跑的是哪一版代码？ | [候选快照](core/candidate.py) 和 [公开验证](core/verification.py) 核对 Git tree，在断网、非 root 的 Docker 环境运行测试。 |
| **审批与发布** | 审批后补丁变了怎么办？ | [工作流](core/workflow.py) 将候选、测试报告摘要绑定到审批对象。[发布器](core/github.py) 再次检查提交内容和远端，内容漂移时拒绝沿用旧审批。 |
| **独立评测** | 产品验证与隐藏验收如何隔离？ | [Runner](benchmark/product_runner.py) 驱动产品链路，[Evaluator](benchmark/evaluator.py) 单独评分。模型生成的公开复现用例不计作独立验收。 |

> 默认只在本地生成候选，结束后清理临时工作区。真实 Draft PR 需要预先保留工作区、确认变更和发布请求。支持同仓库分支和已有的个人 Fork。Fork 发布经过离线替身测试，尚未向真实上游提交。

[开发与实验沿革](docs/PROJECT_HISTORY.md) · [反馈问题](https://github.com/zpp07/Issue-to-PR-Agent/issues)
