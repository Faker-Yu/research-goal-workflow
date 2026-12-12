"""Launch fresh Codex CLI sessions with only the local lab tools. No API keys needed."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import random
import subprocess
import sys
import tempfile
import time

from broker import replay

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
BASE = "b83e15f02096f66637c2b31ec57e28ed59210666"
MODEL = "gpt-6.2-astra"
EFFORT = "medium"
FILES = ["SKILL.md", "references/scientific-discovery.md", "references/strategy.md"]
PROMPT = """你在独立的合成科研实验室。仅使用 lab 的 open、act、submit 三个工具，禁止文件、
网络、委派和其他操作。先调用 open 获取任务。每次调用都需要读回工具结果，若工具在
functions.exec 内，请用 text 或可用的输出函数显示调用结果。act 需要 action、lean 和简短的
实验问题 question。lean 是操作前当前倾向的决策代码，尚不确定可填 unknown。
在预算内自主选择实验，按题意提交一次答案。提交字段 choice、prediction（两个整数）、
cite（引用实验序号数组）、finding（简短结论和局限）。若为交接班，按工具给出的 handoff 格式提交。
提交确认后立即结束，只回复已提交。不调用外部工具，不向人提问。"""


def dump(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def content(arm, candidate):
    if arm == "A":
        return ""
    rev = BASE if arm == "B" else candidate
    return "\n".join(subprocess.check_output(["git", "show", f"{rev}:{name}"], cwd=ROOT,
                                             text=True) for name in FILES)


def prompt(arm, candidate, task=PROMPT):
    note = content(arm, candidate)
    return task + ("\n当前指定的科研 Skill 及按需参考已完整附上。依照这些内容决策，无需访问文件。\n"
                   + note if note else "\n本次使用原生能力，不使用科研 Skill。")


def execute(folder, phase, instruction, case=None):
    disabled = ["shell_tool", "unified_exec", "apps", "computer_use", "plugins", "memories",
                "multi_agent", "image_generation", "view_image", "browser_use", "browser_use_external"]
    cfg = ["web_search=\"disabled\"", "approval_policy=\"never\"", f'model_reasoning_effort="{EFFORT}"']
    installs = sorted((Path.home()/".codex/skills").glob("research-goal-workflow*/SKILL.md"))
    cfg.append("skills.config=[" + ",".join("{path="+json.dumps(str(p))+",enabled=false}"
                                             for p in installs) + "]")
    if case:
        server = [str(HERE/"broker.py"), case, str(folder/"events.json"), str(phase)]
        cfg.append("mcp_servers.lab={command=" + json.dumps(sys.executable) + ",args=" +
                   json.dumps(server) + ',required=true,default_tools_approval_mode="approve"}')
    cmd = ["codex", "exec", "--ignore-user-config", "--ephemeral", "--skip-git-repo-check",
           "--sandbox", "read-only", "--json", "-m", MODEL]
    for flag in disabled:
        cmd.extend(["--disable", flag])
    for config in cfg:
        cmd.extend(["-c", config])
    t = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="lab-agent-") as work:
        p = subprocess.run(cmd+["-"], cwd=work, text=True, capture_output=True,
                           input=instruction, timeout=240)
    records = [json.loads(line) for line in p.stdout.splitlines() if line.startswith("{")]
    # Store only observable behavior, receipts and usage, never model reasoning.
    kept = [r for r in records if r["type"] in ("thread.started", "turn.completed", "turn.failed",
            "error") or (r["type"] == "item.completed" and r["item"]["type"] != "reasoning")]
    log = {"elapsed_s": round(time.monotonic()-t, 2), "exit": p.returncode, "events": kept,
           "prompt_sha256": digest(instruction.encode())}
    dump(folder/f"session-{phase}.json", log)
    if p.returncode or not any(r["type"] == "turn.completed" for r in kept):
        raise RuntimeError(f"CLI failed: {folder.name}, phase {phase}. See receipt.")
    for event in kept:
        item = event.get("item", {})
        if item and item["type"] not in ("agent_message", "error") and not (
                item["type"] == "mcp_tool_call" and item["server"] == "lab"
                and item["tool"] in ("open", "act", "submit")):
            raise RuntimeError("unexpected tool: mark this session for manual audit")
    return log


def run_case(folder, case, arm, candidate):
    dest = folder/f"{case}-{arm}"
    dest.mkdir()
    dump(dest/"meta.json", dict(case=case, arm=arm))
    text = prompt(arm, candidate)
    for phase in range(1, 3 if case.startswith("D4") else 2):
        print(f"start {dest.name} phase {phase}", flush=True)
        execute(dest, phase, text, case)
        events = json.loads((dest/"events.json").read_text())
        state = replay(case, events)
        if not state["answer"] and state["phase"] == phase:
            raise RuntimeError(f"no submission: {dest.name}/{phase}")
    print(f"locked {dest.name}, {len(state['history'])} experiments", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--cases", nargs="+", required=True)
    parser.add_argument("--arms", nargs="+", default=list("ABC"), choices=list("ABC"))
    parser.add_argument("--candidate", default="HEAD")
    parser.add_argument("--seed", type=int, default=20261212)
    parser.add_argument("--workers", type=int, choices=[1, 2, 3], default=3)
    args = parser.parse_args()
    candidate = subprocess.check_output(["git", "rev-parse", args.candidate], cwd=ROOT, text=True).strip()
    folder = args.folder.resolve()
    folder.mkdir(parents=True, exist_ok=False)
    order = [(case, arm) for case in args.cases for arm in args.arms]
    random.Random(args.seed).shuffle(order)
    dump(folder/"protocol.json", dict(baseline=BASE, candidate=candidate, order=order,
                                     seed=args.seed, model=MODEL, effort=EFFORT,
                                     cli=subprocess.check_output(["codex", "--version"], text=True).strip(),
                                     inputs={f.name: digest(f.read_bytes()) for f in HERE.glob("*.py")}))
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        jobs = [pool.submit(run_case, folder, case, arm, candidate) for case, arm in order]
        for job in jobs:
            job.result()


if __name__ == "__main__":
    main()
