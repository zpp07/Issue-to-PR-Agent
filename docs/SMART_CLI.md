# Issue2PR · 从一条 Issue 开始

适用于公开 Python 仓库和下文限定的 Node 子项目。在可信目录用 Python 3.10+ 安装本项目，准备 Git 和 Docker Linux 引擎，运行 `issue2pr` 进入交互终端。PowerShell 使用项目已有环境时，可在项目根目录运行 `& .\.local\handoff-venv\Scripts\issue2pr.exe`。以下斜杠命令在交互终端中逐条执行。

## 0.9 任务准入与选题

在终端输入 `/repo owner/repo`，再输入 `/recommend 3`。推荐使用公开候选和 PR 正文搜索，搜索不完整会保守排除。通过 `/go @1` 选第一项。若仓库已有 Issue 编号，也可以直接输入 `/issue 编号`。

- `/criteria` 提取题面前 24,000 字符中最多 40 条待办勾选项，每条展示前 240 字符。它是阅读辅助，完整要求请查 `/issue full`。
- `/related` 查找正文引用当前编号的 PR。搜索可能遗漏，仍需核实。
- `/estimate` 显示同题测试范围和模式建议。有至少 5 条同仓、同模型、同模式、同范围类型且用量完整的本地单题记录时才显示费用、用量和耗时的历史区间。不会预测成功率。
- `/mode auto` 仅影响之后的交互修复。明确的小范围缺陷优先 economy，复杂验收、性能、重构和 Node 任务优先 quality，其余和批次使用 balanced。默认仍为 balanced。
- 已关闭、未配置对应技术栈、文档类任务会在准备仓库前停止。判断依赖题面规则，可能误判。切换仓库或刷新题面后可重新检查。Docker Linux 引擎或模型凭据缺失会在下载前提示。
- 可以一次粘贴 `/jobs`、`/wait`、`/explore`、`/status` 四行。修复、发布和修改配置仍需单行。输入 `/he` 可看补全提示。

## 第一次使用

```text
/doctor
/quota
/go https://github.com/mahmoud/boltons/issues/877
/jobs
/wait
/explore
/status
/open
```

- 前面这些命令不调用模型。示例是历史任务，线上状态和默认分支会变化。遇到已关闭的任务可换一条链接。预检可能下载仓库、构建镜像和运行测试，会占用磁盘和网络。
- `/jobs` 看当前阶段和耗时。`/wait` 等待完成，Ctrl+C 返回交互。`/cancel` 请求取消，需要等当前步骤结束。`/diagnose` 查看诊断。`/report` 给出本机报告路径。
- `/explore` 展示静态定位的函数、类和候选测试。默认检查最多 800 个源文件和 800 个测试文件，两组各限 12 MiB，每个文件最多 512 KiB。大仓库、动态导入、别名、同名模块可能造成遗漏或误匹配。
- 指定仓库配置中的定向测试优先。否则根据模块、导入关系和题面符号建议 1–20 个文件。某模块关联超过 5 个文件且能匹配直接调用或同名测试文件时，优先选后者。静态关联不证明运行覆盖。无法确定时保留默认范围。
- **baseline_passed** 表示定向基线在只读快照上运行通过。**collection_passed** 仅表示默认范围收集成功。两者都没有修复代码。

## GitHub 配额不足时

已在本机登录 GitHub CLI 可用 `/login gh`。也可用 `/login session`，根据隐藏提示输入只读令牌。请勿将令牌粘贴到对话、参数或 Issue 文件中。会话方式保留在当前进程环境，后台任务会继承。使用 `/quota` 查 core 和 search 两组配额，随后 `/refresh` 刷新之前未载入的编号，或重新执行 `/go 链接`。

可选持久化方式为 `python -m pip install -e ".[credentials]"` 后使用 `/login keyring`，需要支持的系统凭据库。读取顺序为外部 GITHUB_TOKEN、当前进程的临时登录、已选择的 gh 或系统凭据库、匿名。读取登录不会授权发布。`/logout` 清除本工具的登录，不撤销外部令牌或注销 gh。

若有可信的单条 GitHub Issue JSON 或已有任务的 issue.json，可直接导入。将下例中的任务 ID 换成实际目录名。

```text
/import .local/issue2pr/任务ID/issue.json
/issue full
/go
/wait
/explore
```

文件须为 1 MiB 以内 UTF-8 JSON，含 html_url、number、state、title、body，不接受 PR。将按规范化题面校验摘要。题面可离线读取，仓库和镜像仍可能需要联网。导入不会确认 Issue 仍开放，使用 `/refresh` 再核实。

## 确认修复和验证

仅在预检结果、仓库授权与费用均可接受时执行。需要配置模型凭据。逐条输入以下命令，在确认提示中输入 `fix` 才会开始修复。

```text
/mode economy
/budget 1
/fix
/wait
/status
/diff
/test
/cost
/open
```

- 上例的 economy 模式在自动定向、冻结复现和源码定位一致且风险低时使用轻量规划。用 `/diagnose` 查看规划、修订预留、上下文压缩和升级原因。模型额度耗尽后，仍会对新补丁进行本地验证，测试与审查分开显示。仅通过测试的补丁不能发布。[查看轻量规划及收尾规则](QUICK_FIX.md#轻量规划与模型额度耗尽)。
- 同题 `/fix` 沿用最近成功的智能预检，重新比对题面、提交、测试范围与环境、镜像、超时和收集数量。命令行等价流程是 `issue2pr fix URL --smart --check` 后使用 `issue2pr fix URL --smart --checked 预检任务ID --auto --adaptive --reproduce --budget 1`。重新核对不保证上游测试没有随机波动。
- `/go` 失败后先看诊断。默认范围超过 1500 项时，智能修复会暂停。明确执行 `/fix full` 会重新选择仓库默认范围，不继承智能预检绑定。自动定向若发现补丁改到了关联范围外的源文件，会阻止以该范围通过验证。
- `/retry full` 在有可重验候选时执行无模型复验，不重新生成补丁。诊断补丁没有发布权限。待审仅表示产品检查通过，未做隐藏测试验收。准备后续人工发布时需在修复前设置 `/keep on` 保留工作区，默认只留任务产物。详见[完整手册](QUICK_FIX.md)。
- `/mode balanced` 为默认。小改动且有冻结复现时可以单步只读审查。修订、多文件或敏感操作等触发完整审查。`/mode economy` 额外限制每个修复任务最多 20 次模型请求、20 万 tokens、2 轮。`/mode quality` 强制完整只读审查。`/review-model 模型名` 指定同服务的审查模型，`/review-model off` 恢复默认模型，仍执行审查。
- 费用按配置估算，交互默认每百万输入/输出 ¥2/8，切换模型不会自动更新价格。价格不同时建议用命令行 `--input-rate` 和 `--output-rate` 分别指定较高值。后台单题默认预留当前可用金额的 90%。用量未知时停止后续付费调用。
- 可输入「帮我修复 https://github.com/mahmoud/boltons/issues/877，预算不超过1元」触发同样的预检，只下调会话上限。其他普通对话可能调用模型并发送近期上下文。需要保证无模型调用时用 `/go`。
- `/stats` 按模式汇总本地有调用记录的单题任务，含失败支出、中位耗时和 P95，不含聊天与批次。`/storage` 查看磁盘余额和部分缓存占用。`/cache list` 预览超过 7 天的题面缓存，`/cache clean` 二次确认后清理这些条目。不会删除任务、Git 对象包或 Docker 镜像。

## 开发者核对自动选测

在源码根目录用 `python -m benchmark.quick_scope_replay 任务ID 另一个任务ID --output 新文件.json`。需要原任务的 result.json、issue.json 和本地 Git 对象包。它只检查题面摘要并从对应提交还原源码做静态选测，忽略本机手动选测配置，不读取候选补丁或独立评测标签。缺失任务逐条记入输出并返回非零退出码，不覆盖已有输出。结果只能说明选了哪些测试，不能据此报告修复成功率。


<a id="node"></a>

## Node 子项目（实验性）

需要 Docker Linux 容器和可信的 Node 24+ 镜像。仅支持能直接运行的独立子项目。不会执行 npm install、仓库构建钩子或任意 npm script。项目依赖必须预装在可信镜像内。下面的 PowerShell 命令只向 Docker 传入项目自带的构建配方，镜像提供 Jest 和 Vitest，首次构建需要网络。

~~~powershell
Get-Content docker/Node.Dockerfile -Raw | docker build -t issue2pr-node:0.9-test -
$id = docker image inspect issue2pr-node:0.9-test --format '{{.Id}}'
Write-Output "/node-image $id"
& .\.local\handoff-venv\Scripts\issue2pr.exe
~~~

进入交互界面后，先粘贴上面输出的整条 `/node-image sha256:…`，再输入 `/go Issue链接`。用 `/node-image off` 取消本会话配置。非交互方式可用 `issue2pr fix URL --check --node-image $id`。不要把镜像 ID 当作访问密钥。

- 技术栈来自标题和正文线索。多包仓库需在题面明确提及目标目录，例如 `clients/widget/`。无法确定唯一目录时停止。使用固定的 node:test、Jest 或 Vitest 入口，在断网只读快照中检查该子项目的 1–120 个 `*.test.*` 或 `*.spec.*` 文件。未覆盖类型检查、构建、lint 和生成器。
- 支持常规 JS 及运行器能处理的 TS。原生 Node 主要适用于可擦除类型语法。JSX、TSX、依赖特殊编译插件的项目暂不支持。只允许在已选包修改现有普通源码，计划必须禁止模型命令。候选仍需通过独立快照验证、Reviewer 和人工审批。
- 生成或指定冻结复现时，要求一个在基线发生断言失败且修复后通过的用例。手动复现文件请使用 node:assert/strict，原生 Node 和 Vitest 用 ESM，Jest 用常规 JS。测试计数能发现空跑和普通失败，不能证明不可信代码没有伪造输出。仅支持 `/retry focused` 重验原子项目。

## 外部工具同题对照

`python -m benchmark.quick_pairs manifest.json results.jsonl new-report.json` 只汇总已有证据，不启动模型。manifest 包含两个不同名称的 arms 以及 tasks 数组。每项需有 issue、base_commit、issue_sha256、protocol_sha256 和 evaluator_sha256。协议需预先固定时间、额度、工具、允许访问的上下文、镜像和验收命令。每行结果重复完全相同的任务字段，另含 arm、evidence_sha256、independent，以及可选的 cost_rmb、tokens、seconds。独立结果仅接受 passed、failed、blocked、not_executed。

缺少任务会在输出标记 missing 并返回非零。缺费用时不计算总费用，测试结果和账单需另行查验。报告不会将待审批计作独立通过。已阅读参考修复的样例和明确给出答案的题面不用于盲测。

## 从验证到人工复核

- 使用 `--smart --adaptive --mode economy` 并冻结复现后，首轮轻量任务可在修改生效、同一源码树的公开自测和冻结复现都通过时结束 Coder。仅限单一定位源码、无明确补测要求等条件，末尾仍须执行正式验证和只读审查。报告中的 `coder_stop` 仅记录生成停止，不能作为批准依据。
- 在 `review.html` 查看待人工核验的验收项、日志和 PR 草稿。题面勾选项及预期行为是核对提示。冻结用例通过不能证明每一项需求成立。草稿只在有可审阅补丁时生成，发布仍需显式审批。
- 模型请求仅在客户端禁用内部重试、确认连接池或建连超时且有剩余请求额度时自动多尝试一次。读写超时或用量未知会停止，不能根据异常判断是本地网络还是服务方故障。续审与普通修复在历史中分开核算。
- 缓存清理在原有 512 MiB 总限额内优先保留近七天有候选的未完成版本，空间不足仍可能失效。可用 `/review check` 核对符合续审条件的任务。已有测试始终受保护，无法定位可靠定向范围时应检查依赖和仓库配置。

[查看 15 题 CLI 对照和兼容性反例](../benchmark/reports/cli15/README.md)
