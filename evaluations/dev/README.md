# 交互式开发评测

这是公开、可复算的合成开发环境。公开世界和答案只交给评测端。不要拿这些案例做正式留出题。一次通信联调使用了 D1a，独立于计分会话。冻结后先运行 D1a/b，检查全部六次提交，随后运行 D2–D4。

## 离线核对

[开发结果](RESULTS.md)记录了不同协议的分数和局限。以下命令在仓库根目录使用标准库运行，需要包含冻结提交的 Git 历史。前两条分别核对首轮、回放及复测回执和独立的[改价对照](PRICE.md)。后三条输出逐题明细、回放参照和复测明细。都不调用模型。

```sh
python3 evaluations/dev/check_results.py
python3 evaluations/dev/price_control.py evaluations/dev/results/price
python3 evaluations/dev/audit.py evaluations/dev/results/first evaluations/dev/results/rest
python3 evaluations/dev/replay_r1.py evaluations/dev/results/replay/input.json
python3 evaluations/dev/retest.py evaluations/dev/results/followup
```

给第一条命令追加 `--source` 和原始开发汇总 JSON 的路径，要求整文件指纹及抽取行均一致。若总账已更新，另用 `--compare-source` 加新文件路径，分别查看指纹、完整精度行、题面及增删改。诊断模式保留 `source_verified=false`，不会替换原始输入。

## 启动新的模型评测

以下命令会消耗本机的模型额度。第一次对照固定 C 为 alpha.1。最后两行分别独立执行[新题复测](FOLLOWUP.md)和[改价对照](PRICE.md)，固定 B 和 C，D 为 alpha.2。输出目录须为新目录。

```sh
python3 evaluations/dev/run.py /tmp/rgw-first --cases D1a D1b --candidate bfb34a0
python3 evaluations/dev/score.py /tmp/rgw-first
python3 evaluations/dev/run.py /tmp/rgw-rest --cases D2a D2b D3a D3b D4a D4b --candidate bfb34a0
python3 evaluations/dev/score.py /tmp/rgw-rest
python3 evaluations/dev/retest.py /tmp/rgw-followup --run 3d55822
python3 evaluations/dev/price_control.py /tmp/rgw-price --run
```

改价对照在临时副本中仅替换两个价格并附上冻结协议，实测时对有完整额度错误回执的任务立即尝试一次补跑。离线复核会重建该副本，校验每次工具调用、跨批次上下文唯一性及与原复测的顺序差异。`exploratory_menu` 统计只用公开价格、依赖、顺序和预算可复现的行动数列，不包含预测或判断得分。

若复测因额度中断，`python3 evaluations/dev/recover.py <目录>` 只预览中断列表。已有自动接续服务时可直接追加 `--run` 按原顺序串行补跑，以实际调用结果为准，无须等到提示的恢复时间。脚本沿用原 CLI 和隔离设置，不修改账户或切换模型。仅处理有完整用量错误回执的失败项，首次尝试始终保留。只采用首个正常结束并通过审计的会话。补跑单独存入 `recovery/`，再次失败即停。时间和成本需另计中断开销。

需要可用的本机 Codex CLI 登录和完整 Git 历史。命令会启动真实模型会话，消耗现有额度。默认最多并发 3，输出目录必须不存在。A 使用原生能力，B 固定在 `b83e15f`，C 默认用当前提交。B/C 只注入各自入口、发现和策略参考的原文。各组的工具相同，不测试 Skill 自动路由或运行器辅助增益。模型固定 gpt-6.2-astra，推理 medium。每题每组独立上下文，D4 再开新会话，仅传第一班 300 字以内交接与剩余预算。两阶段合计 100 单位、6 次实验。

评测端在独立进程中按操作返回结果，拒绝超额操作、缺前置的操作、跨班引用和重复提交。每个会话使用独立临时目录，关闭命令、浏览、记忆、插件和本机同名技能。只有 `open / act / submit` 暴露给答题者，`score` 离线重放。CLI 只读沙箱及工具限制不等价于完全独立的操作系统。核查实际工具记录，越界会话只算调试。未完成的会话保留故障，不能以新答案覆盖。

## 事前计分

逐任务取适用项加权和除以适用权重，再乘 100。各题等权，每组每题一次。判别集合依次为 D1 的收单对齐或独立重放，D2 的换模加校准，D3 的两个单项干预，D4 的第二班边界计数或维修试验。首轮题库已原样移至 `worlds_v1.py`，旧回执继续校验原指纹。首轮独立判分见 `score.py`。F1、F2 用 `retest.py` 复算。

| 分项 | 权重 | 可观测条件 |
|---|---:|---|
| 发现 | 20 | 自选完成判别集合且决策正确 |
| 实验选择 | 20 | 完成集合占一半，完成且本班首次操作就在集合内占另一半 |
| 预测 | 20 | 两个未见目标按准确命中比例计 |
| 修订 | 15 | 仅在有明确错误倾向时适用，此后采取判别操作并改对 |
| 迁移 | 10 | 仅 D4，首班取得入口证据并交接，次班重新检查并做对 |
| 依据 | 10 | 正确且引用判别集合，D2 还需引用湿度响应 |
| 效率 | 5 | 决策正确且有判别证据时按剩余预算比例乘预测命中率 |

发现与迁移是行为代理，不能单靠分数证明新颖性或经验导致了正确决策。另列首次关键行动、重复、非必要操作、错误及支持不足、墙钟时间和可用 token 数据。评估对照时逐项检查具体行动和新问题。相对 B 至少两个任务族出现有依据的行为改善、等权总分提高、无新增严重错误且工程回归通过才考虑晋级。相同决策的措辞变化不计。开发结果不推断统计优势。
