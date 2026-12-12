# Research Goal Workflow

**A research workflow for Codex that turns an open question into testable Goals and keeps evidence across sessions.**

[简体中文](README.zh-CN.md)

## v0.5.0 minimal research harness

The branch now centers on a minimal research loop. The final goal stays fixed while the agent chooses among research, analysis, implementation, experiments and validation. The tracked [development results](evaluations/dev/RESULTS.md) remain available. Earlier field and drift replays remain in the local research record and are intentionally excluded from this Skill release.

The core state is `Goal → unknown → action → raw evidence → judgment and limits → memory and next step`. Simple tasks stay lightweight. Web research is optional. Research taste, open-ended exploration, competing hypotheses and experience learning are methods the agent can call when useful, not mandatory approval stages.

- [Minimal research harness](references/research-harness.md) describes the state, action choices and experience layers.
- [Discovery guidance](references/scientific-discovery.md) covers changing the unit of observation, choosing tractable questions, retaining predictive intermediate findings and revising hypotheses after counterexamples.
- `plan` accepts optional `question` and `forecast` fields. `review` can link `measurement` and `discovery` to evidence. The read-only `frontier` view rechecks questions, reopening criteria and reusable experience on schema 1. [Field examples](references/execution.md)
- `--baseline` adds pairwise differences, sample SD, coverage and missingness for each comparison while preserving the all-group intersection.

Historical development comparisons did not establish a stable short-horizon advantage over a strong native model. That is the reason to stop expanding homogeneous evaluations and build a real open-ended research workflow. It is not a claim that long-horizon research has no value.

Run the offline checks from this checkout. The final command requires an existing ledger. [Live development evaluations](evaluations/dev/README.md) are separate.

```bash
python3 -m unittest discover -s tests -v
python3 scripts/scoreboard.py examples/scores.csv --metric error --direction lower --status status --baseline Baseline
python3 scripts/research_loop.py --project /path/to/project frontier
```

## What's new in v0.4.1

- Use an existing cluster scheduler or training framework for parallel work. Track external job IDs, costs, immutable results and retries there. The local CLI is optional and its managed jobs are serial. [Project workflow](references/project-runs.md)
- Refresh a Markdown score table from a CSV or JSON snapshot after each batch. See individual seeds, coverage, best, mean and the mean on seeds shared by every group. With the synthetic example below, both methods average 10 on shared seeds.
- New `corroborated` insights require two cited evidence IDs with distinct source files and an explanation of independence. A reviewer still needs to check whether the observations are independent.

```bash
python3 scripts/scoreboard.py examples/scores.csv --metric error --direction lower --status status
```

The [three-arm pilot](evaluations/pilot/README.md) contains the tasks, scoring rubric and answers. One session per condition scored 10/12 without the Skill, 11/12 on v0.3.0 and 11/12 on v0.4.0. This small, unblinded exercise cannot establish a performance gain or evaluate v0.4.1.

## Research memory in v0.4.0

- **Find the next question.** When several approaches fail on the same cases, compare those cases against nearby successes. Estimate which errors the proposed mechanism could possibly fix before spending another run. See [the discovery guide](references/scientific-discovery.md).
- **Revisit a claim.** A review can include an `insight` with a topic, claim, evidence state, challenge, next check and an optional earlier round it revises. The read-only `brief` command reconstructs this history from the existing ledger. Schema 1 projects need no migration.
- **Check the entire comparison.** Before advancing a valid review, the runner rechecks all reviewed outputs, logs and recorded files, including uncited controls. If evidence has changed, restore the originals or use an uncited repair or non-achievement stop. See [recovery and review rules](references/execution.md).

Research rarely fails because an agent cannot produce another script. It fails when the question is vague, the comparison changes halfway through, a negative result is discarded, or the next experiment is chosen without explaining what was learned. This project turns an open-ended investigation into a traceable loop:

> **Goal → plan → run or record evidence → review validity → decide → next Goal or stop**

The project is a reusable Codex Skill plus a local Python CLI. It is domain-agnostic: the same evidence contract can support a model ablation, a data-quality diagnosis, a literature check, an engineering comparison, or a reproducibility task.

## What It Does

### 1. Turns a decision into a short, testable Goal

The Skill starts from the decision the user needs to make and asks what observation could change it. Each round freezes:

- the question and its intended use;
- competing explanations and predictions;
- the comparison unit and baseline;
- acceptance criteria and important failure modes;
- authorized scope and resource budget.

The route remains open. Training a model, writing code, or searching the literature is selected only when it is the cheapest reliable way to distinguish the live explanations.

### 2. Runs bounded work and keeps raw evidence

`research_loop.py` stores a project contract and round history in `.research-loop/ledger.sqlite3`. It records the exact command, working directory, input fingerprints, timeout, exit status, logs, output files, and elapsed time. It does not require a server, scheduler, external platform, or additional model API.

The managed runner is deliberately narrow: one authorized command at a time, explicit output paths, a frozen timeout, and a process group that can be terminated on timeout. For work that should not be launched by the runner, `record` registers a local file, source locator, and observation without pretending that a command was executed.

### 3. Separates “did the check work?” from “what does it mean?”

The workflow does not treat a successful process as a successful experiment. A review first checks whether the evidence is complete, unchanged, interpretable, and comparable. Only then does it classify the finding as supported, refuted, or inconclusive.

This keeps three cases distinct:

- a command failed;
- the check ran but did not support the hypothesis;
- the result is valid and negative.

An intact negative result can close a yes/no question. A broken run cannot be used as a counterexample.

### 4. Makes the next round explainable

`next` requires a decision in the form:

> **evidence → changed judgment → next Goal or stop reason**

Later rounds must cite the previous evidence and state what new information they are designed to add. Repeating the same conditions requires an explicit rationale. The loop can expand validation, add a control, repair an invalid check, pivot to another explanation, or stop when the goal is achieved, the budget is exhausted, or no useful information remains.

### 5. Tests project-level strategy changes without self-approval

When the question is whether the way of choosing experiments has improved, `strategy propose` and `strategy assess` compare an incumbent and candidate strategy on a frozen holdout. Promotion requires a paired primary improvement plus quality guards. Failed, insufficient, and later rollback outcomes remain in the ledger.

This is a project-scoped RSI mechanism, not a claim that one successful trial improves every future research problem. It cannot change the total goal, permissions, quality floor, or global Skill by itself.

## Included

| Path | Purpose |
| --- | --- |
| `SKILL.md` | Codex routing, Goal design, evidence rules, and stopping logic |
| `scripts/research_loop.py` | Standard-library CLI and SQLite ledger |
| `references/execution.md` | Command contract, JSON shapes, recovery, and review rules |
| `references/research-methods.md` | Evidence selection for literature, diagnosis, comparison, change, and reproduction |
| `references/scientific-discovery.md` | Counterexamples, competing mechanisms, feasibility bounds and changes of direction |
| `references/strategy.md` | Holdout-based project strategy trials and rollback |
| `tests/test_research_loop.py` | Synthetic tests for quantitative and non-model loops |

## Install in Codex

For a user-wide installation on macOS or Linux, clone the current main branch into the local skills directory. The runner uses the Python 3.9+ standard library.

```bash
mkdir -p "$HOME/.agents/skills"
git clone --branch main https://github.com/Faker-Yu/research-goal-workflow.git \
  "$HOME/.agents/skills/research-goal-workflow"
```

Keep the entire folder: `SKILL.md` links to the runners and references beside it. For a project-only installation, use `<project>/.agents/skills/research-goal-workflow` instead. If you already installed this skill, update that copy rather than adding a duplicate. Reopen Codex if the skill does not appear. See [Codex skill discovery](https://learn.chatgpt.com/docs/build-skills#where-codex-loads-local-skills).

Open the project you want to investigate and mention `$research-goal-workflow` in a Codex chat. In the CLI or IDE, use `$` or `/skills` to select it:

```text
$research-goal-workflow Draft a Goal for determining why a CSV import
collapses into one column. Only write the Goal; do not run anything.
```

```text
$research-goal-workflow Investigate the CSV issue in this project.
Use only local synthetic inputs, with no network access. Write only test
artifacts and the ledger. Allow at most 2 rounds, 2 commands and 30 seconds
of managed execution. Report the evidence behind the final decision.
```

To continue in a later chat, specify the same project directory and ask the skill to check the existing ledger and resume within the original scope and budget.

```text
$research-goal-workflow Review the last three failed retrieval experiments.
Which documents did every method miss? Check whether they were indexed
before recommending another ranker. Only inspect existing evidence.
```

## Run the Two-Round Demo

From the repository root, run this on macOS or Linux (no Codex session required):

```bash
python3 examples/compression/run_demo.py --out ./demo-output
```

Round 1 measures whether a repetitive fixture saves at least 10% with exact reconstruction. The observed gain triggers a second round on a short fixture, where the complete compressed file can be larger than the input. That valid negative result rules out enabling compression by default for both sample types, within this demo only. Open `demo-output/report.md` for evidence IDs, the round transition, and the stop decision. Logs and raw outputs are in `demo-output/.research-loop/runs/`. Choose a new or empty directory for another run.

Inspect the decisions from a fresh session in the same directory:

```bash
python3 scripts/research_loop.py --project ./demo-output brief --topic zlib-savings
python3 scripts/research_loop.py --project ./demo-output status --round 1
```

Expect round 2 to revise round 1. The examples differ in both length and repetition. A follow-up would hold the byte distribution fixed while varying length. The demo records this open question and stops at the two-round cap.

`brief` defaults to the last five reviews. Its integrity check reads the selected evidence files again. Use `--limit 1` for a large project. Use `status` for a quick state check and `report` for the historical record. A verified fingerprint does not establish causality or revalidate every previous round.

Run the synthetic test suite or just the [strategy comparison and rollback example](references/strategy.md):

```bash
python3 -m unittest discover -s tests -v
python3 -m unittest discover -s tests -k strategy_promotion -v
```

## CLI Reference

The CLI is invoked against an existing project. `status` reads an initialized ledger; use `init` for a new project and see [the JSON examples](references/execution.md) for the full command contract.

```bash
python3 /path/to/research-goal-workflow/scripts/research_loop.py \
  --project /path/to/my-project status
```

The normal sequence is:

```text
init → plan → run/record → review → next → status/report
```

For a run that was interrupted, use `status` and then `resume`. Recovery reads a durable receipt and does not start the job again. If the state cannot establish whether the old process is still active, the run remains unconfirmed until the user authorizes a bounded resolution.

## Design Boundaries

- The CLI enforces structure, hashes and budgets; it does not decide whether a scientific claim is true.
- The runner is not a security sandbox. Codex must check the user-authorized scope before executing a command.
- POSIX process-group management is required for managed `run`; other environments can still use `record` for traceable evidence.
- Closing Codex does not schedule another round. A later session can continue from the project ledger.
- Automated tests use synthetic fixtures. They validate workflow invariants, not model quality, clinical validity, or generalization.

## License

MIT. See [LICENSE](LICENSE).
