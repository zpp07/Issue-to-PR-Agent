# 测试通过，为什么仍不交付？

在 [boltons #859](https://github.com/mahmoud/boltons/issues/859) 的一次失败补丁回放中，修订后的源码通过了 **3 项独立用例和 621 项原仓回归**。Reviewer 仍拒绝交付。补丁通过类名识别特殊集合，还留下了一个重复的 `if False` 分支。死代码可以直接从 Diff 确认，子类兼容性是 Reviewer 提出的风险，尚未用独立测试验证。

这给出了一个可检查的例子。**测试覆盖的功能、补丁质量、产品是否允许进入人工审批**，这三件事要分开记录。本页只讨论 Python CLI 的工程诊断，和历史 27 仓正式评测分开统计。

## 同一组 Issue，预算调整前后表现如何？

每题每版运行一次。使用 `deepseek-flash`、智能定向测试、自动复现与策略内计划审批。每题最多 20 次模型请求、20 万 tokens、2 轮编码，估算费用上限 1 元。所有运行只生成本地候选。

| 版本 | 待人工审查 | 交付且独立通过 | 总请求 | 总 tokens | 估算费用 |
|---|---:|---:|---:|---:|---:|
| 改动前 before | 4/5 | 4/5 | 53 | 318,576 | ¥0.7243 |
| 首轮自适应 after | 2/5 | 2/5 | 81 | 488,464 | ¥1.0720 |
| 增加规划上限与修订预留 budget | 4/5 | 4/5 | 68 | 352,675 | ¥0.8033 |

第三版恢复了 [boltons #859](https://github.com/mahmoud/boltons/issues/859) 和 [more-itertools #1418](https://github.com/more-itertools/more-itertools/issues/1418) 的交付。[boltons #887](https://github.com/mahmoud/boltons/issues/887) 和 [humanize #602](https://github.com/python-humanize/humanize/issues/602) 三版均通过。[boltons #855](https://github.com/mahmoud/boltons/issues/855) 三版均未交付。第三版与改动前交付数相同，用量仍高约 10.7%。

**核对方式**　固定每题的题面、基线、Docker 镜像、验收脚本和限制。对已交付任务，在干净快照只应用包内 Python 源码，分别执行预置验收和原仓回归。未交付任务保留在分母，独立评分记为 `not_executed`。boltons 和 more-itertools 回归 tests 目录，humanize 仅回归数字模块的 241 项测试。后两仓使用上游归档重建本地提交，humanize 补入生成版本号占位值。详见[逐题数据](end_to_end.json)。

## 固定失败现场，只比较第二轮修订

选用三份实际首轮失败补丁，来自两个 Issue，其中 #855 占两份。经工具还原计划和文件写入，重新执行验证，核对计划、候选 Git tree、冻结复现、镜像和失败计数。只有第二轮 Coder 和实际进入的 Reviewer 调用真实模型。每份每组最多 5 次请求、9 万 tokens、估算 ¥0.40。其中 Coder 最多 2 次，审查预留 3 次。独立用例在两组结束后才运行。

- **tail** 将验证文本最后 3,500 个字符交给修订轮。新增测试和日志可能挤掉源码。
- **brief** 分别保留公开验证和复现日志，再从已验证 Diff 提取修改后的源码，优先呈现堆栈命中的片段。没有根据日志路径打开文件，也不把独立答案发给模型。上下文长度和指令都发生了变化。

| 固定起点 | tail 独立验收 | brief 独立验收 | brief 的产品结果 |
|---|---|---|---|
| #859 · after | 未过 | 通过 | 公开测试及复现通过，Reviewer 拒绝 |
| #855 · after | 未过 | 通过 | 冻结复现通过，新增测试仍有 1 项失败 |
| #855 · budget | 通过 | 未过 | 未产生新修改，停止重复验证 |
| 合计 | 1/3 · 33,922 tokens | 2/3 · 44,594 tokens | 两组均 0/3 到达待审批 |

这里对**所有**最终诊断补丁做了源码独立评分，包括未审批补丁，未改变产品判定。独立通过要求预置验收与原仓回归均通过。三对中两对改善、一对退化，不能据此声称提升总体成功率。此处的 brief 尚未重跑上面的端到端五题。

### 另一个反例，生成的测试也可能错

#855 的 budget 起点中，模型为输入 `2**1024` 生成了一个写死的大整数预期值，开头是 `1487016908477783259`。按题面换算为 Y 单位后，准确前缀应为 `1487016908477783062`。可以在 Python 中独立复算。

```python
assert 2**1024 // 1024**8 == 2**944
print(str(2**944)[:19])
```

tail 组修订在独立评分中通过，但该冻结断言和两项新增测试仍失败。这个案例说明，基线报错只能证明触发了异常，不能证明修复后的预期值写对了。保留原失败记录，后续应在冻结前检查测试预期的来源，避免事后放松断言。

## 离线复算

在项目根目录运行以下命令，输出路径需尚不存在。脚本不联网，不调用模型。

```bash
python -m benchmark.quick_pairs benchmark/reports/quick_revision/manifest.json benchmark/reports/quick_revision/records.jsonl revision-summary.json
```

[配对清单](manifest.json)以 Issue URL 和起点组成唯一键。[记录](records.jsonl)中 `accept` 与 `public` 均为“通过数、收集数”，`public_exit` 与 `repro_exit` 是产品工作流的退出码。各组费用均按配置费率估算。清单由运行记录整理而来，命令核对配对关系、缺失项与统计值，不能还原模型输出或验证外部账单。原始本地审计库、完整仓库快照和模型上下文未随摘要分发。

[修订上下文](../../../core/quick_context.py) · [验证记录](../../../core/quick_quality.py) · [角色编排](../../../coder_reviewer.py) · [回归测试](../../../tests/test_phase_quick_completion.py)
