# Research Goal Workflow

**把开放问题写成可检验的 Goal，让 Codex 根据证据调整研究方向，并在新会话中接续。**

[English](README.md)

## v0.5.0 最小科研 Harness

当前分支将研究流程收敛为最小循环。固定最终 Goal，开放研究路径，让 Agent 根据证据选择调研、分析、实现、实验和验证。历史开发结果见[开发结果与复算](evaluations/dev/RESULTS.md)。更早的 field 与 drift 原始回放保留在本地科研记录中，不作为本次 Skill 发布内容。

核心状态是 `Goal → 当前未知 → 选择行动 → 原始证据 → 判断与限制 → 记忆与下一步`。简单问题保持轻量，复杂问题才使用台账。联网调研是可选行动，科研品味、开放式探索、竞争假设和经验学习是方法库，不是固定审批步骤。

- [最小科研 Harness](references/research-harness.md)描述状态、行动选择和经验沉淀。
- [科学发现](references/scientific-discovery.md)涵盖换观察单位、按可验证性选问题、保留可预测的中间发现和按反证转向。
- `plan` 可带 `question`、`forecast`，`review` 可带 `measurement`、`discovery`。`frontier` 只读复核问题、重开条件和经验。原 schema 1 台账无需迁移。[字段示例](references/execution.md)
- `--baseline` 按每个候选与指定基线的有效交集配对，给出逐项差、样本标准差、覆盖和缺失。全组共同均值单独保留。

历史开发对照没有证明 Skill 在短程任务上稳定优于强模型原生能力。这是停止扩大同构评测、转向真实开放研究的依据，不是对长期科研 Harness 的否定。

从仓库根目录可用下面的命令做离线核对。最后一行适用于已有台账的项目。真实模型评测另见[开发协议](evaluations/dev/README.md)。

```bash
python3 -m unittest discover -s tests -v
python3 scripts/scoreboard.py examples/scores.csv --metric error --direction lower --status status --baseline Baseline
python3 scripts/research_loop.py --project /path/to/project frontier
```

## v0.4.1 更新

- 并行研究可直接沿用已有调度器和训练框架，在原系统记录作业、成本、结果快照和重试。本地 CLI 可选，受管任务采用串行执行。[原生执行与成绩总账](references/project-runs.md)
- 每批实验结束后可从 CSV 或 JSON 快照刷新 Markdown 成绩表，列出逐种子结果、覆盖数、最佳值、均值和共同种子均值。下方合成示例中，两种方法在共同种子上的均值均为 10。
- 新的 `corroborated` 主张要求引用两个证据 ID，各自提供独有文件，并说明独立性。材料是否真正独立仍需人工复核。

```bash
python3 scripts/scoreboard.py examples/scores.csv --metric error --direction lower --status status
```

[三组预试验](evaluations/pilot/README.md)提供题目、评分规则和原始回答。每组一个会话，原生组 10/12，v0.3.0 与 v0.4.0 均为 11/12。单次非盲评分不足以证明能力提升，v0.4.1 未参与对照。

## v0.4.0 科研记忆

- **从反例提出新问题。** 多种方法反复在同一批样本上失败时，对照条件相近的成功样本，估算当前机制最多能消除多少错误，再决定下一次实验。[科学发现与路线修订](references/scientific-discovery.md)
- **追踪判断变化。** 在 review 中可选填 `insight`，记录主题、主张、证据状态、反例、下一项检验和被修订的历史轮次。只读命令 `brief` 从原台账生成摘要，沿用 schema 1，无需迁移。
- **复核完整对照。** 对有效验收执行 next 时，复核该轮验收的全部产物、日志和登记文件，包括决策中省略的对照。证据变化后可恢复原件，也可用空引用进入修复轮或以未达成目标的方式停止。[执行与恢复规则](references/execution.md)

科研工作往往不是缺少一个脚本，而是问题没有说清、比较口径中途改变、负结果被丢弃，或者下一轮实验没有解释自己为什么值得做。本项目把开放式研究整理成一条可追踪的循环：

> **设立 Goal → 冻结方案 → 执行或登记证据 → 验收有效性 → 作出判断 → 更新 Goal 或停止**

它由一个可复用的 Codex Skill 和一个本地 Python CLI 组成，不依赖服务器、调度器、外部实验平台或额外模型 API。它不限定领域：模型消融、数据质量诊断、资料核查、工程方案比较和复现任务都可以使用同一套证据规则。

## 项目目标

把“让 Agent 自己研究”约束成一种可复核的工作方式：目标由用户确定，路径由证据决定；每轮都有授权范围、预算、比较对象和验收标准；每个结论都能回到原始产物；下一轮必须说明上一轮证据改变了什么判断。

## 核心方法

### 把决策转成短而可检验的 Goal

Skill 首先追问用户要作出的决定，以及什么观察会改变这个决定。每轮冻结：

- 问题及其用途；
- 竞争解释与各自预言；
- 比较单位和基线；
- 验收标准与重要退化项；
- 授权范围和资源预算。

调查路径不预设。只有当训练模型、写代码或查资料确实是区分当前解释的最低成本可靠方式时，才选择它。

### 执行受边界约束的工作并保存原始证据

`research_loop.py` 在项目的 `.research-loop/ledger.sqlite3` 中保存总契约和轮次历史，登记实际命令、工作目录、输入指纹、超时、退出状态、日志、产物路径和耗时。受管执行一次只启动一个已授权命令，显式声明输入、输出和超时；不适合启动的资料或观察则用 `record` 登记，不把它伪装成实验运行。

### 分开验收“检查是否有效”和“结果说明什么”

审查先判断证据是否完整、未被改写、可读且比较公平，再判断结果支持、反驳还是无法区分。这样不会把进程成功等同于实验成功，也不会把命令失败当成假设失败。

有效的负结果可以结束一个“是否值得”问题；无效运行不能成为反证。

### 让下一轮有可追踪的理由

`next` 要求以如下结构作出决策：

> **证据 → 判断变化 → 下一轮 Goal 或停止理由**

后续轮次必须引用已有证据，并写明新增信息是什么。重复相同条件需要额外说明；可选择扩大验证、补对照、修复无效检查、切换解释或停止。

### 用留出任务检验项目级策略改进

当问题变成“选择实验和验收的方法是否变好了”时，`strategy propose` 与 `strategy assess` 会在冻结的留出任务上比较现行策略和候选策略。只有主指标改善且质量护栏不退化，候选策略才会在当前项目启用；证据不足、被拒绝或回退都保留在台账中。

这是项目级、可回退的 RSI 机制，不是对所有未来研究任务的性能承诺，也不能自行修改总目标、权限、质量底线或全局 Skill。

## 功能

| 功能 | 作用 |
| --- | --- |
| `init` | 锁定总目标、成功标准、授权范围和预算 |
| `plan` | 冻结首轮问题、假设、比较、验收和任务 |
| `run` | 在超时和输出约束下运行已授权命令 |
| `record` | 登记不启动进程的本地证据 |
| `review` | 验收证据并记录科学判断 |
| `next` | 创建下一轮或按理由停止 |
| `resume` | 接续未登记回执，不重复启动 |
| `status` / `report` | 查看状态、预算、产物和完整 Markdown 记录 |
| `brief` | 按主题回顾最近验收、判断变化和证据完整性 |
| `strategy propose/assess/rollback` | 验证、启用或回退项目级策略 |

## 安装到 Codex

在 macOS 或 Linux 上，将当前 main 分支克隆到用户级 Skill 目录。运行器仅使用 Python 3.9 及以上版本的标准库。

```bash
mkdir -p "$HOME/.agents/skills"
git clone --branch main https://github.com/Faker-Yu/research-goal-workflow.git \
  "$HOME/.agents/skills/research-goal-workflow"
```

保留整个目录，`SKILL.md` 会引用旁边的运行器和参考文档。仅供某个项目使用时，可改装到 `<项目目录>/.agents/skills/research-goal-workflow`。已经装过时更新原副本，不要重复安装；未显示时重启 Codex。参见 [Codex 的 Skill 加载规则](https://learn.chatgpt.com/docs/build-skills#where-codex-loads-local-skills)。

在 Codex 打开待研究项目，在聊天里提及 `$research-goal-workflow`；CLI 或 IDE 中可以用 `$` 或 `/skills` 选择。

```text
$research-goal-workflow 帮我起草一个 Goal，弄清 CSV 导入后为何只剩一列。
只写 Goal，不执行。
```

```text
$research-goal-workflow 启动本地诊断，弄清本项目 CSV 导入后为何只剩一列。
只用本地合成输入，不联网，只写测试产物与台账。最多 2 轮、2 次命令、
30 秒受管运行。最后说明结论和它所依据的证据。
```

换聊天续研时，指定同一个项目目录，让 Skill 先核对已有台账，再按原授权和剩余预算接续。

```text
$research-goal-workflow 回看最近三次失败的检索实验。各方法共同漏掉了
哪些文档？先确认它们当时是否已进入索引，再判断值不值得换排序器。
本次只读已有证据。
```

## 一键跑两轮演示

在 macOS 或 Linux 的仓库根目录运行，无需启动 Codex：

```bash
python3 examples/compression/run_demo.py --out ./demo-output
```

第一轮检查重复内容能否在无损前提下至少节省 10% 的空间。实测达标后，第二轮用短样本检查收益能否延续；计入压缩封装开销后，文件反而变大。这个有效负结果足以否决对两类样本统一默认开启压缩，但不外推到真实数据。打开 `demo-output/report.md` 可查看证据 ID、轮次衔接与停止理由；日志和原始产物在 `demo-output/.research-loop/runs/`。复跑时指定新的或空的输出目录。

在新会话中进入同一目录，回看当时的决策：

```bash
python3 scripts/research_loop.py --project ./demo-output brief --topic zlib-savings
python3 scripts/research_loop.py --project ./demo-output status --round 1
```

可以看到第 2 轮修订了第 1 轮的判断。两个样本的长度和重复度同时变化，尚无法单独归因于长度。下一次可固定字节分布，只改变长度。示例记录这个待解问题，在两轮预算处停止。

`brief` 默认回顾最近 5 个已验收轮次，并重新读取选中的证据文件。大项目可用 `--limit 1`。快速查看进度用 `status`，查看历史记录用 `report`。指纹核对仅覆盖选中的证据，因果解释与其他历史轮次仍需单独复核。

可以运行全部合成测试，或单独验证[策略比较与回退案例](references/strategy.md)：

```bash
python3 -m unittest discover -s tests -v
python3 -m unittest discover -s tests -k strategy_promotion -v
```

## CLI 用法

CLI 针对已有项目目录运行。`status` 读取已初始化台账；新项目先用 `init`，完整参数与 JSON 示例见[执行与验收文档](references/execution.md)。

```bash
python3 /path/to/research-goal-workflow/scripts/research_loop.py \
  --project /path/to/my-project status
```

标准顺序是：

```text
init → plan → run/record → review → next → status/report
```

中断后先查看 `status`，再调用 `resume`。恢复逻辑读取已落盘回执，不会直接重启任务；如果无法确认旧进程是否仍在运行，会保留“待核验”状态，直到用户授权处理。

## 边界

- CLI 负责结构、哈希和预算；科学结论仍需研究者阅读原始证据并判断。
- 运行器不是安全沙箱，Codex 必须先检查用户授权范围。
- 受管 `run` 依赖 POSIX 进程组；其他环境仍可用 `record` 保存可追踪证据。
- 关闭 Codex 不会自动调度下一轮；之后可从项目台账继续。
- 自动化测试使用合成数据，只验证循环规则，不代表模型质量、临床有效性或泛化能力。

## 许可证

MIT，详见 [LICENSE](LICENSE)。
