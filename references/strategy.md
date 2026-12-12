# 项目级策略改进

先从 brief 和原始记录定位反复出现的决策偏差，例如多次优化代理指标后才发现直接指标没有改善。事前提出能区分新旧策略的任务，包含新策略可能更差的反例。让双方有相同的信息与筛选机会，按任务保留正确判断、错收、错拒和成本。在未见任务上验证是否能更快得到同样可靠的结论。若任务过少或仅覆盖单一类型，记录适用范围，避免外推。

可从仓库根目录运行以下合成案例，跟踪优先检查格式的诊断策略在不同留出任务上的晋级、拒绝、证据不足与回退。案例中即使平均检查次数下降，只要任一任务正确性退化，候选仍会被拒绝。

开启下一轮或回退至已晋级版本前，运行器会复核该策略试验的全部验收产物、日志和登记材料。若依据缺失，恢复原件或回退至有完整依据的版本。初始策略 base 不依赖试验。

```bash
python3 -m unittest discover -s tests -k strategy_promotion -v
```

区分「找到更好的解法」和「用更好的方式选问题、做检验」。仅在当前用户授权内，把反复遇到的失败改写成可验证的策略变更，如先查较能区分原因的源记录，能否减少找到正确原因前的核查次数。记录为何会改善、会在哪些条件下失效，不修改总 Goal、预算、权限或全局 Skill。

`strategy propose candidate.json` 记录变更、已有证据、留出文件、待比较任务和冻结阈值。例如：

```json
{
  "id": "schema-first",
  "change": "优先检查数据契约，再扩大到运行环境；依据前两轮的误判记录。",
  "expected": "用更少检查定位正确原因。",
  "falsifier": "核查次数收益不足或任一留出任务的定位正确性下降。",
  "development": ["development/cases.json"],
  "holdout": ["confirmation/cases.json"],
  "holdout_reason": "留出案例来自未参与策略设计的样本，任务单位不同。",
  "tasks": ["format-a", "source-b"],
  "primary": {"name": "checks", "direction": "lower", "min_gain": 1},
  "guards": [{"name": "correct", "direction": "higher", "max_loss": 0, "bound": 1}]
}
```

先独立划分真实任务单位，再冻结候选、基线、主指标、底线和评估协议。比较双方使用同一留出任务、资源上限、输入、筛选机会和指标。台账能拦截已登记的同路径或同字节材料，不能检测语义重复、设计时的未登记暴露或外部资源开销；由复核者核实。没有可核验的留出证据时，不晋级。

在后续 `plan` 或 `next` 的轮次中设置 `"strategy_trial": "schema-first"`，冻结 `incumbent` 和 `candidate` 两个 job。双方使用相同输入快照、工作目录和超时，参数明确区分两个版本；各自声明 `metrics.json` 和必要的原始证据。`metrics.json` 的形状是 `{"tasks":{"format-a":{"checks":2,"correct":1},"source-b":{"checks":3,"correct":1}}}`。这些只是字段示意；正式试验必须从实际任务结果计算，保留各任务的执行记录。主指标用配对平均改善，质量护栏逐任务限制退化，`bound` 是每个任务均须达到的绝对底线。

双方运行后，先 `review`：核对任务来源、等预算、真实结果和可能退化，再 `strategy assess N`。有效、结论支持采纳、收益与质量门槛均满足才是 `passed`；有效证据未达门槛为 `rejected`；证据不完整、无效或无法区分为 `insufficient`。只有 `passed` 会将策略切换为项目当前版本。后续轮读取 `status` 的 `active_strategy` 并按其中规则做决策；保留旧版本和全部试验。留出结果归入既有证据后，不拿同一批样本确认新改版。需要撤销时用 `strategy rollback VERSION --reason "可定位依据"` 返回已用版本；不撤销历史裁决。
