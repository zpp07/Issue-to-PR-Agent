# 从 GitHub Issue 到本地候选补丁

有现成链接时可先读[智能预检与费用控制](SMART_CLI.md)，从 `/go` 开始，确认测试范围后再运行 `/fix`。

## 使用前检查

`issue2pr doctor` 检查 Git、Docker Linux 引擎、实际输出盘剩余空间和密钥配置。可指定 `--output D:\issue2pr-runs --json`，退出码 0 表示通过本机基础检查，1 表示修复前需处理提示项。不会验证账户余额、服务可达性或凭据有效性。交互终端也可用 `/doctor`。

`issue2pr scan owner/repo` 和 `/issues 3` 根据候选优先级最多检查 8 个 Issue。每项检查最多读取 30 条 PR 正文，识别本仓库的 #编号、完整仓库引用或 Issue URL。按未检索到引用、状态未知、已提及排列。搜索失败后暂停余下搜索。GitHub 搜索索引可能延迟，评论、提交、未引用编号的 PR 可能遗漏。提交前请检查上游贡献指南、时间线、历史讨论和维护者意向。

`scan owner/repo --no-pr` 和自动选题的 `batch` 仅保留搜索完整且未发现正文引用的条目。显式 URL、交互指定的条目和 `--from-json` 仍遵循用户选择。旧列表用 `/list` 离线查看，`/analyze all` 会重新查询。状态不等于维护者接受贡献的承诺。

## 交互终端

真实终端里的单题 `/check` 和确认后的 `/fix` 会在本机后台执行。启动后可继续聊天、查询其他 Issue，底栏会更新当前步骤和耗时。也可直接输入“跑完了吗？”查询最近的后台任务。以下操作不调用模型。

```text
/repo OpenHands/software-agent-sdk
/check 7671 focused
/jobs
/status
/cost
/wait
/report
```

- 每个会话一次只运行一个后台任务。`/wait` 时按 Ctrl+C 返回对话，任务仍在运行。`/cancel` 请求取消，使用 `/jobs` 查看是否结束。Docker 测试会尝试强制移除该任务的独立容器；克隆、构建镜像或已经发出的模型请求需要等待当前操作结束或超时，已产生的费用仍会结算。出现容器清理提示时按提示核对。
- `/check` 不占模型预算。后台修复默认预留当时剩余额度的 90%，确认前显示，剩下的额度可用于对话。预留并非扣款，任务结束后按实际记录结算。异常退出且无法确认用量时，当前会话停止新的付费操作。修复只生成本地候选，发布仍需另行确认。
- 更换 Issue 不会改动正在运行的任务。`/jobs` 获取任务 ID，完成后用 `/task 任务ID` 切回，再用 `/report` 或 `/diff`。正常退出先等待任务结束。终端意外关闭后可尝试 `/history`、`/resume 会话ID`，只读取进度或补记已结束的任务，不重放任何动作。若操作系统直接终止工作进程，可能缺少完成标志，此时请核对任务目录与 `.jobs` 日志。
- `/batch`、脚本输入和直接调用 `issue2pr fix` 保持前台执行。定向模式需要提前准备本地测试配置和可信镜像。

安装后，在可信目录中运行 `issue2pr` 或 `issue2pr chat`。输入斜杠按 Tab 补全，方向键查看本次输入，Ctrl+C 中断前台输入或等待，`/exit` 退出。升级已有环境请先执行 `python -m pip install -e .`。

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
| 查看当前任务 | `/status`、`/status --json`、`/diagnose`、`/plan`、`/diff`、`/test`、`/report`、`/pr` |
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

成功读取 Issue 后，任务目录会保留 `issue.json`，并在 `result.json` 记录来源和文件 SHA-256。遇到 GitHub API 限流时，按终端提示等待重置，或复用同一条 Issue 的可信快照：

```powershell
issue2pr fix $url --issue-json .local\issue2pr\任务目录名\issue.json --check
```

也支持 GitHub REST 返回的单条 Issue JSON（最大 1 MiB）。该选项只跳过 Issue API 请求，仍需联网克隆公开仓库。程序会核对仓库与编号，无法证明快照正文的真实性或时效性。调用模型前请确认快照内容。

单题任务在输出根目录的 `.repo-cache` 下缓存浅克隆的 Git 对象包，按仓库更新并按最近使用时间淘汰，目标总量上限 512 MiB（并发写入时可短暂超出）。每次仍向 GitHub 核实远端默认分支 HEAD。只有提交一致时才重建独立工作区，缓存不包含旧工作区配置和未提交文件。远端变化、校验失败或缓存损坏时重新浅克隆，离线时不擅用旧版本。命令行 `--refresh` 可同时跳过仓库与 Issue 缓存读取。交互 `/refresh` 只刷新 Issue。仓库命中情况记录在 `result.json` 的 `repository_cache` 字段。测试结果不缓存。

OpenHands 本机 Python 3.12 测试镜像可以预编译依赖。示例仅适用于已有且已核实的可信基础镜像，保留原镜像以便回退。将新镜像 ID 显式传给 `--image` 验证后，再更新本地 `profiles` 配置。不会在每次任务中自动构建预热层。

```powershell
Get-Content -Raw docker/OpenHands.warm.Dockerfile | docker build --network=none --pull=false -t issue2pr-openhands:py312-63e73d8-warm -
docker image inspect issue2pr-openhands:py312-63e73d8-warm --format '{{.Id}}'
```

默认输出目录下，交互终端和单题命令共享匿名读取的 Issue 缓存。15 分钟内直接复用。遇到确认的配额耗尽、429、暂时性网络故障或网关错误，可回退到不足 7 天、仓库与编号匹配且摘要校验通过的记录。会提示快照时间。登录后的请求和手动传入的文件均不写入匿名缓存。普通 403、401 和 404 不使用旧数据。使用 `--refresh` 或交互终端的 `/refresh` 强制在线刷新。没有可用快照时，可配置只读 `GITHUB_TOKEN`。首次成功读取前仍需联网。

交互终端可直接粘贴 Issue 链接。选中后再用自然语言提问，模型可看到标题和最多 16,000 字符的正文。若 `/issue` 加载失败，后续对话暂停计费，直到重新选中或刷新。用 `/check` 检查测试收集，用 `/check focused` 执行已配置的定向基线。`/issue full` 展开已选正文。当前会话最近成功的预检若与待修复的仓库、编号一致，`/fix` 和对话发起的单题修复沿用该范围。确认时会列出上次收集数和耗时。每次修复仍重新核对提交和测试。用 `/fix focused` 显式选择定向，`/fix full` 切回仓库默认测试入口。可用 `/task 预检任务ID` 重新载入成功预检。

若终端把多行粘贴作为一条消息传入，最多一次处理 10 行查询和预检命令。修复、重验和发布分开输入。

在 PowerShell 中查看最近结束的单题任务，无需自行推断补丁路径。

```powershell
issue2pr last
issue2pr last --diff
$report = issue2pr last --report
if ($LASTEXITCODE -eq 0) { Invoke-Item -LiteralPath $report }
```

### 大型仓库与定向测试

可在可信的输出目录下放置 `profiles/owner--repo.json`（小写，默认位于 `.local/issue2pr`），仅对单题模式生效。以下模板的镜像 ID 必须替换成本机已安装的可信依赖镜像 ID。可以使用 `docker image inspect --format '{{.Id}}' 镜像名` 获取。不要直接复制待修复仓库提供的配置或使用含有旧版项目源码的镜像。

```json
{
  "repository": "owner/repo",
  "image": "sha256:请替换为本机镜像的64位摘要",
  "python": "3.12",
  "timeout": 420,
  "focus": {"123": ["tests/test_example.py"]}
}
```

配置存在时默认保留仓库测试入口，默认范围的容器使用 2 CPU、2 GiB 内存，定向模式沿用轻量限制。可用 `--test-timeout` 覆盖收集及每次验证时限，最多 900 秒。非交互命令需传入 `--focused` 才使用该编号对应的测试文件，路径须是 Git 跟踪、位于默认测试范围的普通测试文件。候选额外包含新增的测试。通过定向验证不能推断全仓通过。

```powershell
issue2pr fix $url --check --focused
issue2pr fix $url --check --focused --repro .\repro.py
issue2pr fix $url --focused --repro .\repro.py --adaptive --budget 3
```

前两条不调用模型，第二条还检查本地单用例能否在基线上失败。请查看 `repro.log` 的具体断言。第三条会调用模型。每次都重新获取默认分支，比较结果前请核对 `base_commit`。仅测试收集通过不足以证明完整测试能在沙箱内通过。

`/check focused` 会直接复制并校验完整仓库快照，在只读容器内独立收集、执行定向测试并核对数量，最后检查快照和工作区。定向范围只限制测试文件。较长步骤每隔约 10 秒打印当前等待时间，计时只能说明 CLI 仍在等待。Docker 时限按单次容器调用计算。完成后可在 HTML 报告和 `result.json` 的 `timings` 中查看分段耗时，未记录的准备和清理时间计入总耗时。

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

该命令只导出本地候选，不创建远程分支或 Draft PR。原工作区清理后，审计库配合缓存和验证产物可用于单独恢复审查。

## 异常复现与多路径审查

使用 Python 的 `--repro` 或 `--reproduce` 时，基线必须能复现题面中的问题。现在也能识别单个 `pytest.raises` 块内的直接调用抛错类型不符，以及比较、成员测试和下标访问触发的特定方法异常。需要测试调用阶段、失败行、仓库调用帧、题面异常名与方法名相互印证。异常类型不符时还要求题面提到预期类型。准备阶段失败、缺依赖或只给出泛化的 `Exception` 仍不能作为这类证据。

使用 `--adaptive` 时，已识别的多条输入和题面明确提到的关联入口会进入逐项审查，最多八条。在报告中查看候选位置、冻结用例行号和模型解释。行号 0 表示没有直接复现证据。候选引用可指向同一 Diff 中未改动的相邻分支。引用有效只能证明位置存在，无法证明解释正确。

- 首次通过结论若缺项或引用错误，Reviewer 在原请求预算内最多补交一次，补交时仅开放 `review_finish`。预算不足、再次格式错误或没有结构化结论时停止。不会因格式错误自动启动下一轮编码。
- 明确否决的子项会阻止整体通过。有具体问题和剩余轮次时交回 Coder 修订。修改后的版本仍需重新验证和审查，最终保留人工审批。
- 同一版候选通过 `run_tests` 得到退出码后，本轮 Coder 暂时不再看到测试和命令工具。新编辑实际生效后恢复。工作流仍会独立执行最终验证。

## 修复中止后，检查并重验原补丁

```text
/task 任务ID
/diagnose
/diff
/retry focused
```

- `/diagnose` 查看验证轮数、不同补丁数、超时和预算停止原因。`/diff` 可以查看摘要匹配的未批准候选。用 `/report` 找到 HTML 报告。
- `/retry focused` 需要该题的定向配置。`/retry full` 使用仓库默认测试入口。二者都包含候选新增的测试，按当前配置重建范围。后台运行时用 `/jobs`、`/wait` 查看结果。
- 非交互示例为 `issue2pr fix $url --check --retry-from $originalTaskId --focused`。填入原始单题任务 ID。省略 `--focused` 使用默认测试入口。
- 重验需要本地保留的原提交对象包、原镜像、补丁和当时冻结的复现文件（如有）。系统核对补丁摘要与重建的 Git 树，缺失或不一致时停止。旧复现若在准备阶段异常，可能继续收集公开测试诊断，但无法判为重验通过。
- 结果另存到新任务。重验不调用模型，不运行 Reviewer，不授予审批，也不导出可发布补丁。`recheck_passed` 仅代表所选范围内的重验通过。

## 单独恢复审查

适用于 Python 单题任务。最后一版补丁已通过公开验证及已配置的冻结复现，但 Reviewer 请求中断，或 Coder 停止后系统完成了最终验证，已无额度进入审查。没有候选、测试没过或 Reviewer 已明确拒绝时，不能用此命令反复请求通过。

**在交互终端中**，用 `/task 原任务ID` 选择任务，再输入 `/review`。确认新预算后，后台会重建补丁、重验、续审。用 `/jobs` 查看进度，`/wait` 等待，`/report` 查看新报告。想先免费检查可使用 `/review check`。若旧会话有未结算用量，先核实提供商账单，再用 `/new` 开新会话并重新选择任务。旧账本不变。交互续审最多 6 次模型请求、8 万 tokens，新增费用估算上限取 0.50 元与可分配余额中的较低值。

**在 PowerShell 中**，下面两条命令可分别执行。第一条只用本地 Git 和 Docker，第二条会调用模型。第二条自带相同的预检，也可以直接用已通过续审预检的 12 位任务 ID。两种 ID 都会回到同一来源任务，复核候选和占用记录。使用自定义输出目录时两条命令都加 `--output 路径`。

```powershell
$id = Read-Host '请输入中断任务的 12 位目录名'
issue2pr review $id --check
issue2pr review $id --budget 0.50 --max-calls 6 --token-limit 80000
```

- 要保留新工作区供人工发布，在付费命令中加 `--keep-workspace` 或在交互终端先执行 `/keep on`。成功最多到 `awaiting_diff_approval`。旧 Diff 和发布审批不会转移。
- 需要保留原 Git 对象包、镜像、审计库、调用账本、计划和验证材料。恢复使用本地 Issue 快照，不访问 GitHub。核对原计划审批、候选 Git 树和 Diff、测试范围、镜像、快照及计数。任一不符都会在模型请求前停止。若原模型使用自定义单价，请在 CLI 指定 `--input-rate` 和 `--output-rate`（元/百万 tokens）。
- 新任务的 `result.json` 中，`review_checkpoint` 标识可尝试恢复的候选，`review_cache_ready` 仅表示本地基线包存在。缺包时会尝试在清理工作区前保存，仍受缓存上限约束。缺包或镜像变化时以 `--check` 结果为准。
- 若 Reviewer 因输入输出预留不足而未发出首个请求，账本最后一条可能仍在 Coder。续审会核对审查中断事件。连接建立前的自动重试可能与后续请求共用一行，按尝试序号、角色、阶段、已知 tokens 和未知请求数核账。
- 续审不重放 Planner、Coder 或之前的写入操作。只向新 Reviewer 提供只读检索和审查工具。每个来源任务在同一输出根目录最多发起一次付费续审，`.review-claims` 记录接续任务 ID。若又发生请求超时，请先核账，再使用**新中断任务**的 ID。进程异常退出且没有完整结果时先人工核对，不要删除占用记录强制重跑。
- `/recover` 仅补记会话用量，`/retry` 仅本地验测。两者都不请求 Reviewer。`review_check_passed` 只表示本机已重建并重验，未产生审查结论。本地证据用于检测内容变化，不能抵御有权限同时重写全部本地记录的人。

## 轻量规划与模型额度耗尽

- 在交互终端使用 `/mode economy`，再用 `/go` 智能预检并执行同题 `/fix`。命令行可使用 `issue2pr fix URL --mode economy --smart --reproduce --auto`。最后一条命令会调用模型并自动批准策略内计划，仍需人工审阅 Diff。
- `economy` 自动开启 `--adaptive`。使用 `balanced` 时也可显式开启。轻量规划还要求 `--smart`、已冻结的 Python 复现、自动定向选出 1–8 个测试入口、题面风险低，且标题、调用和已覆盖源码指向同一短函数。Planner 最多收到 3000 字符片段，最多两步调查和两步提交计划。仅在轻量调查未提交计划、没有计划校验拒绝且预算允许时，才在原任务重试一次常规规划。模型错误不触发该重试。
- 自适应规划通常取剩余请求数的三分之一，向下取整，限制在 3–12 步。识别到多条验收线索且至少剩 18 次时增加一步，仍受 12 步上限约束。首轮为审查预留至多 4 次，为修订预留至多 4 次。实际审查上限根据编码后的剩余请求重新计算。余额很少时会优先完成编码和本地验证。
- 完整审查路线的首轮 Python 任务若有足够修订预留，Coder 选择定向精读并成功读到源码、仍未尝试编辑时，可借一次修订额度做首次编辑。精确替换未命中或匹配多处时也可借额度纠错。合计最多两次，借用时只能编辑或结束，仍需遵守计划和权限。查看 `step_allocations[].borrowed`。请求次数、tokens 和费用上限不变。
- 自适应 Python 任务和单独续审会从题面勾选项、预期行为及多组调用示例提取验收线索。发现多条时进入完整审查。可在 `review.html` 和 `result.json` 的 `acceptance_reviews` 查看候选版本、输入和模型依据。结构化核对上限为前 8 条，其余提示人工核验。自然语言提取可能遗漏或误判。
- Reviewer 给出肯定结论时，每项须引用候选源码行，并标明冻结复现的输入行号或填 0 表示无直接证据。缺项、编号重复、引用清单外的位置或空解释会阻止通过。引用来自有限的源码和复现片段，行号有效只能证明该行存在，行为推断仍需人工确认。例如 [semver #573](../benchmark/reports/cli_blind8/README.md) 的空参数复现通过，不能据此认定 `bump` 分支也通过。
- `quality`、高风险任务和修订轮使用完整只读审查。升级不会放宽计划范围、验证要求或费用上限。模型自动编写的 Python 复现为空、语法错误或失败位置不符合要求时，允许在原预算下重写一次，首次材料在 `invalid-repro/`。不会改写用户指定的 `--repro`，也不会重写已冻结的用例。
- 自动生成的 Python 复现若用题面未提供的长数字判等，或允许只匹配前后缀就通过，会在冻结前被拦下，共用上述一次重写机会。请对照 `rejected-repro.txt` 和最终的 `frozen.py` 检查预期值。传入自己的 `--repro` 时这类疑点只作提示。
- 若冻结复现通过、公开失败全部指向新测试，自适应修订会提示核对夹具与断言。删除相关测试、减少可识别断言或通过数低于冲突轮执行数都会阻止放行。仍需检查测试是否真正覆盖需求，见[真实案例与对照](../benchmark/reports/oracle_revision/README.md)。
- 自适应请求只压缩发送给模型的上下文。对相同请求和响应、重叠行及过长搜索结果做摘要，写入或命令操作前后的读取分开处理。Python 的 `handoff.json` 只传递已批准路径内的定位信息和版本标识，不能授权写入。可在 `/diagnose` 或 `review.html` 查看策略与预留。查看 `result.json` 的 `routing`、`planner_limits`、`step_allocations` 和 `context` 可逐项复核。累计减少的字符量包含多次请求中的相同历史，实际 tokens 以 `calls.jsonl` 为准。
- 若没有生成补丁且没有进入候选验证，`validation_state` 标记为 `no_candidate`。请查看 `stop_reason` 及各角色用量，再决定是否调整范围或预算。
- 自适应 Python 任务的公开验证或冻结复现失败后，若仍有修订轮，Coder 会分别收到两份日志的摘要及当前补丁中的源码片段。片段优先匹配报错位置，只来自本轮已验证的 Diff。Reviewer 仍使用完整候选 Diff。可查看[失败补丁对照与边界](../benchmark/reports/quick_revision/README.md)。
- 当模型请求停止且存在新补丁时，仍按原范围执行一次本地验证，包括新增测试和已冻结的复现。已验证过的同一版本、相同版本的 Coder 测试超时或用户取消时不会强制重跑。若最后一轮因此未进入审查，`result.json` 的 `review_skipped` 为 `model_limit`，`validation_state` 单列本地测试结果。原工作流仍记为 `validation_failed`，因为尚未完成审查。可用 `/diff` 查看诊断补丁，不能发布。离线重验不会补发审查结论。

## 复现验证与批量审查

以下命令在项目虚拟环境中运行。仅处理获准向模型发送的公开代码。首次使用先运行 --check，真实生成会产生模型费用。

```powershell
issue2pr scan mahmoud/boltons
issue2pr fix https://github.com/mahmoud/boltons/issues/896 --adaptive --reproduce --auto --budget 1 --token-limit 320000
issue2pr batch mahmoud/boltons --limit 3 --adaptive --auto --reproduce --budget 3 --token-limit 950000
issue2pr resume .local/issue2pr/batch-实际编号 --allow-model
```

- scan 从 GitHub API 返回的首批开放条目中排除 PR、已指派和缺少正文的条目，按缺陷标签、复现线索等选最多 5 题。batch 默认取 3 题。也可指定 --from-json issues.json，传入可信的 Issue 快照数组，每条包含 repository、number、title、body、html_url、state。仅冻结 Issue 文本，每题重新克隆默认分支，比较前核对 result.json 的 base_commit。
- --reproduce 从题面和检索结果生成单用例，或用 --repro 文件路径指定一个自备 pytest 文件。用例在计划前冻结，单独注入只读验证快照，基线须有单用例执行失败的证据。没有复现时停止。模型生成的测试可被 Coder 看见，无法替代独立验收。系统核对 pytest 实际失败阶段和位置，可接受复现文件的行为断言失败、预期异常未抛出，或题面明确描述的目标调用异常。最后一种要求题面同时点名异常和函数，调用栈从测试直接进入仓库 Python 文件，且调用出现在断言中，或返回值紧接着被断言检查。支持 OverflowError、NotImplementedError、ValueError、TypeError、IndexError、KeyError、ZeroDivisionError。缺少证据时保守停止。模型生成的单用例若失败位置不合格，最多重写一次。手写用例不会被改动。断言本身仍可能偏离 Issue，需人工阅读 `frozen.py` 和 `repro.log`。
- 计划批准受限 pytest 命令后，Coder 可使用无参数 `run_tests` 在只读快照执行选定测试。相同版本的工具调用去重，最终公开验证单独执行。连续修订的候选树未变化、相同版本工具测试超时、公开验证超时或模型预算触顶时停止自动重复验证。新改动若尚未验证，会保留为 `unverified.diff` 供诊断。
- L0 表示未通过公开或复现验证。L2 表示公开测试通过。L3 还要求同一镜像上冻结用例在基线失败、候选通过。等级描述测试证据，只有工作流到达 awaiting_diff_approval 时才导出 candidate.patch。round-N/unapproved.diff 是诊断用的未审批历史版本，不能直接发布。现有测试数量下降会被拒绝，数量相同仍不能证明所有节点身份一致。
- `--adaptive` 压缩旧工具输出，确定性验证失败时直接把诊断交给 Coder 修订。通过复现且变更不超过两个文件和 8000 字符的小型低风险任务才可能进入单步审查。多条验收线索、高风险或修订轮保留完整只读审查。`--review-model` 可指定同一提供商的审查模型，使用不同模型时请按较贵者设置两项估算单价。
- 费用按 --input-rate 和 --output-rate 计算，每百万 Token 默认估算 2 元和 8 元，未计缓存折扣、机器费用。--budget 和 --token-limit 是停止阈值，批次共享，默认 2 元和 400000 Token。--max-calls 默认每题 35 次，--round-limit 默认 3 轮。请求前按序列化输入字节和余量预留，输出最多 4096 Token。服务端分词及额外计费不可精确预知，阈值不能当作账单硬上限。用量未知时停止继续计费。查看 calls.jsonl 逐笔核对。
- 批次输出 index.html、review.md、summary.json、queue.json。resume 只调度未创建任务目录的条目，已有结果不会重跑。发现目录存在但无完整结果时保留现场并阻断后续自动请求。只对自己的可信目录执行恢复。单任务中断后暂不能重放工具或在原轮次续写。
- GitHub Actions 工作流 issue2pr.yml 仅在默认分支手动触发，需要仓库配置 DEEPSEEK_API_KEY。仅上传候选、用量、冻结测试与状态，保留 3 天。未在线验收，不能将未审阅的补丁自动合并。不要把密钥放入 Issue。
