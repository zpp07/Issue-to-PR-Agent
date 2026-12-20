# 从 GitHub Issue 到本地候选补丁

## 使用前检查

`issue2pr doctor` 检查 Git、Docker Linux 引擎、实际输出盘剩余空间和密钥配置。可指定 `--output D:\issue2pr-runs --json`，退出码 0 表示通过本机基础检查，1 表示修复前需处理提示项。不会验证账户余额、服务可达性或凭据有效性。交互终端也可用 `/doctor`。

`issue2pr scan owner/repo` 和 `/issues 3` 根据候选优先级最多检查 8 个 Issue。每项检查最多读取 30 条 PR 正文，识别本仓库的 #编号、完整仓库引用或 Issue URL。按未检索到引用、状态未知、已提及排列。搜索失败后暂停余下搜索。GitHub 搜索索引可能延迟，评论、提交、未引用编号的 PR 可能遗漏。提交前请检查上游贡献指南、时间线、历史讨论和维护者意向。

`scan owner/repo --no-pr` 和自动选题的 `batch` 仅保留搜索完整且未发现正文引用的条目。显式 URL、交互指定的条目和 `--from-json` 仍遵循用户选择。旧列表用 `/list` 离线查看，`/analyze all` 会重新查询。状态不等于维护者接受贡献的承诺。

## 交互终端

安装后，在可信目录中运行 `issue2pr` 或 `issue2pr chat`。输入斜杠按 Tab 补全，方向键查看本次输入，Ctrl+C 中断当前操作，`/exit` 退出。升级已有环境请先执行 `python -m pip install -e .`。

```text
/repo mahmoud/boltons
/budget 2
/issues 3
帮我比较这三个候选的复现难度，先不要改代码
/analyze @2
/fix @2
```

列表根据最近更新的最多 50 条 GitHub 返回记录筛选，最多展示五项。直接输入“第二个”查询最近列表第二项，`#2` 表示仓库编号。也可以粘贴完整 Issue 链接。`/analyze` 查询负责人、PR 正文提及和常见贡献指南路径，可能有误匹配和遗漏。切换仓库请用 `/repo`，切换后列表和对话会清空。

修复确认时核对仓库、编号、模型和额度，在交互终端输入 `fix`。支持 `/batch @1 @3`，最多五项共享剩余额度和 40 万 token 限制。默认采用 `--auto --adaptive --reproduce`，自动批准策略范围内的计划。非交互输入无法确认。模型只能查询已注册的工具或提议修复，无法调用发布、审批或任意 shell。

| 目的 | 命令 |
|---|---|
| 恢复候选 | `/list` 离线查看列表。未选单题时 `/analyze` 查询上次列表的相关 PR，已选单题时用 `/analyze all`。搜索失败的项标为未知 |
| 查看当前任务 | `/status`、`/plan`、`/diff`、`/test`、`/report`、`/pr` |
| 找回旧任务 | `/tasks` 列出最近结果，`/task 85e9c209d590` 或 `/task batch-xxxxxxxxxxxx/31` 加载，`/report` 生成本地页面 |
| 切换会话 | `/history`、`/resume 会话ID`、`/new`。恢复会话只载入状态，不重放任务 |
| 查看开销 | `/cost` 区分对话与修复，`/budget 3` 设置会话总额，`/model` 查看模型，`/model deepseek-flash` 切换模型 |

自然语言会把近期对话和必要工具结果发给配置的模型。每轮最多 6 次请求，最多保留最近四轮截断文本。会话在 `.local/issue2pr/sessions.sqlite3` 明文保存，聊天账本在 `chat/<会话ID>/calls.jsonl`，修复账本在各任务目录。请勿输入密钥。`/clear` 清除近期对话，不删除任务、账本或重置预算。默认按每百万输入 2 元、输出 8 元估算，切换模型后不会自动改价。额度仅是估算停止阈值。未知用量或异常退出留下未结算标记时，会话阻止后续收费，先核对账本和供应商记录。另开会话的预算独立。

若单题已经生成完整待审批结果，但终端在结算前中断，可先 `/resume 会话ID`，再输入 `/recover`。仅核对原任务的补丁、测试摘要、逐笔调用序号、Token 和费用并补记一次。不会重跑模型、工具或发布。日志不完整、未结算聊天或批次不能用这条命令恢复。

## Fork 贡献流程

1. 对照项目贡献说明，先确认允许 AI 辅助贡献、需求明确、没有重复工作。使用已有的个人公开 Fork，须直接派生自目标仓库。配置提交身份、Git HTTPS 推送认证和有权限的 GITHUB_TOKEN。工具不创建 Fork。
2. 修复前输入 `/keep on` 或使用 `fix --keep-workspace`。保留模式会占用额外磁盘，包括失败任务。`/keep off` 只影响以后的任务。清理后的历史临时工作区无法凭报告恢复发布。
3. 用 `/diff`、`/test`、`/pr` 阅读补丁、测试证据和英文草稿。这些命令不会发布。需要自定义提交或手动补充说明时，可选择下载补丁自行贡献。
4. 只有决定向真实上游发起 Draft PR 时，才在交互终端使用 `/publish main --fork alice/project`，替换目标分支与个人 Fork。直接向有写权限的原仓库推送时使用 `/publish main`。分别核对变更与完整发布请求，按提示输入带摘要的确认短语。
5. 最终确认会在保留工作区提交、推送分支并向上游请求 Draft PR。Fork 名纳入发布审批摘要，发布前核对账号、父仓库与推送地址。网络异常可能留下已推送的分支，重试前检查远端。已完成离线替身测试，尚未验收真实跨仓库发布。参考 [GitHub 跨仓库 PR 参数](https://docs.github.com/en/rest/pulls/pulls#create-a-pull-request)。

## 首次使用

需要 Python 3.10+、Git、Docker Linux 引擎。在可信的项目目录运行 `python -m pip install -e .`。配置已有的 `DEEPSEEK_API_KEY`，可通过 `AGENT_MODEL` 指定模型。不要在下载的陌生仓库里启动 CLI，模型客户端会读取当前目录及父目录的 .env。GitHub 的匿名调用可能限流，可在进程环境提供只读 `GITHUB_TOKEN`，只用于 GitHub API。浅克隆只支持公开仓库。

```powershell
$url = 'https://github.com/OWNER/REPO/issues/123'
issue2pr fix $url --inspect-only
issue2pr fix $url --check
issue2pr fix $url
```

将链接替换为实际 Issue。每次运行从当前默认分支重新获取基线，前两次检查可跳过。每次运行都打印独立的输出目录。通过 `--output D:\issue2pr-runs` 可改输出位置。

| 参数 | 执行范围 | 调用模型 |
|---|---|---|
| --inspect-only | 获取 Issue，浅克隆，记录提交、Python 版本、依赖清单文件名和测试入口 | 否 |
| --check | 额外准备 Docker 镜像、执行 pytest 收集。收集会在容器内导入项目代码 | 否 |
| 默认 | 收集成功后生成计划，用户输入 y 后执行 | 是，计划也消耗用量 |
| --auto | 自动批准通过受限策略的计划，仍保留原子抢占、候选验证、Reviewer 和 Diff 审批边界 | 是 |

## 支持范围与边界

- 当前默认按 .python-version 和 pyproject.toml 的 requires-python 选择 3.11、3.12、3.13、3.10 中兼容的小版本，可用 --python 3.12 指定。按小版本的 .0 预判兼容性，无法锁定补丁版本。
- 识别常见依赖清单与 src 布局。优先使用 pyproject.toml 中 tool.pytest.ini_options.testpaths 的普通路径，然后使用 test/、tests/，最后查找 test_*.py、*_test.py。不执行 CI 脚本或仓库安装钩子。
- 首次从 AWS Public ECR 的 Python slim 镜像构建轻量 Runner，仅安装 pytest 8.3.5 与 ruff 0.11.2。Docker 构建只接收固定配方。仓库代码在无网络、非 root、只读挂载的容器内验证。禁用 pytest 第三方插件自动加载。缺少项目依赖时查看 collection.log，通过 --image my-trusted-runner:v1 指定本地可信、含匹配 Python 和 pytest 的镜像。暂不自动安装任意仓库依赖，不支持需要联网、外部数据库或特殊构建步骤的通用场景。
- 快速模式限制在 1 至 12 个普通 Python 文件，至少包含一个已有源文件。保护按常规命名识别的既有测试，拒绝 setup.py、conftest.py、隐藏路径和需要额外授权的命令。命令执行仍受产品策略限制。遇到不支持的计划请改用工作台。
- 默认最多缓存两个带 io.issue2pr.quick=v1 标签的自动构建镜像。达到 --max-images 上限后拒绝继续构建，不自动删除用户镜像。--max-repo-mib 默认 256，在浅克隆完成后检查。--min-free-mib 默认 2048，检查任务盘可用空间。以上属于准入检查，不提供下载期间、并发运行或 Docker 虚拟磁盘的全局硬配额。正常退出时清理临时仓库和工作区，持久保留结果目录。
- 仅处理允许发送给所选模型的仓库和 Issue 内容。公开测试及审查通过不代表独立验收成功。容器内项目代码仍可影响 pytest 行为。

## 阅读结果

`result.json` 包含当前状态和已完成的阶段信息。完整执行时可查看 `plan.json`、`collection.log`、`tests.log` 与 `audit.sqlite3`。失败时按实际完成阶段保留文件。退出码 0 表示所选操作成功，1 表示失败，2 表示参数错误、拒绝或中断。

仅当状态为 `awaiting_diff_approval` 且证据哈希一致、补丁可在基线上应用时，才导出 `candidate.patch`。请先审查内容，在自己的干净仓库中核对 git rev-parse HEAD 与 result.json 的 base_commit 一致后再使用。

```bash
git apply --stat /path/to/candidate.patch
git apply --check /path/to/candidate.patch
git apply /path/to/candidate.patch
```

该命令只导出本地候选，不创建远程分支或 Draft PR。输出中的审计库用于事后检查，临时工作区清理后不能从该库恢复执行。

## 复现验证与批量审查

以下命令在项目虚拟环境中运行。仅处理获准向模型发送的公开代码。首次使用先运行 --check，真实生成会产生模型费用。

```powershell
issue2pr scan mahmoud/boltons
issue2pr fix https://github.com/mahmoud/boltons/issues/896 --adaptive --reproduce --auto --budget 1 --token-limit 320000
issue2pr batch mahmoud/boltons --limit 3 --adaptive --auto --reproduce --budget 3 --token-limit 950000
issue2pr resume .local/issue2pr/batch-实际编号 --allow-model
```

- scan 从 GitHub API 返回的首批开放条目中排除 PR、已指派和缺少正文的条目，按缺陷标签、复现线索等选最多 5 题。batch 默认取 3 题。也可指定 --from-json issues.json，传入可信的 Issue 快照数组，每条包含 repository、number、title、body、html_url、state。仅冻结 Issue 文本，每题重新克隆默认分支，比较前核对 result.json 的 base_commit。
- --reproduce 从题面和检索结果生成单用例，或用 --repro 文件路径指定一个自备 pytest 文件。用例在计划前冻结，单独注入只读验证快照，基线须有单用例执行失败的证据。没有复现时停止。模型生成的测试可被 Coder 看见，无法替代独立验收。测试失败也可能来自无关异常，应人工阅读 repro.log。
- L0 表示未通过公开或复现验证。L2 表示公开测试通过。L3 还要求同一镜像上冻结用例在基线失败、候选通过。等级描述测试证据，只有工作流到达 awaiting_diff_approval 时才导出 candidate.patch。round-N/unapproved.diff 是诊断用的未审批历史版本，不能直接发布。现有测试数量下降会被拒绝，数量相同仍不能证明所有节点身份一致。
- --adaptive 压缩旧工具输出，确定性验证失败时直接把诊断交给 Coder 修订。通过复现且变更不超过两个文件和 8000 字符时，Reviewer 只看现有证据并提交结构化结论，其他情况按原有只读审查流程执行。没有伪造通过。--review-model 可指定同一提供商的审查模型，使用不同模型时请按较贵者设置两项估算单价。
- 费用按 --input-rate 和 --output-rate 计算，每百万 Token 默认估算 2 元和 8 元，未计缓存折扣、机器费用。--budget 和 --token-limit 是停止阈值，批次共享，默认 2 元和 400000 Token。--max-calls 默认每题 35 次，--round-limit 默认 3 轮。请求前按序列化输入字节和余量预留，输出最多 4096 Token。服务端分词及额外计费不可精确预知，阈值不能当作账单硬上限。用量未知时停止继续计费。查看 calls.jsonl 逐笔核对。
- 批次输出 index.html、review.md、summary.json、queue.json。resume 只调度未创建任务目录的条目，已有结果不会重跑。发现目录存在但无完整结果时保留现场并阻断后续自动请求。只对自己的可信目录执行恢复。单任务中断后暂不能重放工具或在原轮次续写。
- GitHub Actions 工作流 issue2pr.yml 仅在默认分支手动触发，需要仓库配置 DEEPSEEK_API_KEY。仅上传候选、用量、冻结测试与状态，保留 3 天。未在线验收，不能将未审阅的补丁自动合并。不要把密钥放入 Issue。
