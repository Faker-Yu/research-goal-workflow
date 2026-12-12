# Research Goal Workflow

**A self-contained, evidence-gated research loop for Codex.**

[简体中文](README.zh-CN.md)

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
| `references/strategy.md` | Holdout-based project strategy trials and rollback |
| `tests/test_research_loop.py` | Synthetic tests for quantitative and non-model loops |

## Quick Start

Requirements: Python 3.9 or newer. No package installation is required.

```bash
git clone https://github.com/Faker-Yu/research-goal-workflow.git
cd research-goal-workflow
python3 -m unittest discover -s tests -v
```

The CLI is invoked against the project being investigated:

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
