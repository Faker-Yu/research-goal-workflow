"""Preview quota interruptions, or retry just those cells in separate fresh contexts."""
import argparse
import json
from pathlib import Path
import subprocess

from audit import check, check_inputs, quota_failure, read
from replay_r1 import ALPHA
from retest import FILES, SEED, order
from run import BASE, run_case


def inspect(folder):
    plan = read(folder/"protocol.json")
    check_inputs(plan)
    check(plan["revisions"] == {"B": BASE, "C": ALPHA, "D": plan["candidate"]}
          and len(set(plan["revisions"].values())) == 3, "revision mismatch")
    check(set(plan["inputs"]) == set(FILES) and list(map(tuple, plan["order"])) == order()
          and plan["seed"] == SEED, "unexpected matrix")
    interrupted, pending, threads = [], [], set()
    for case, arm in order():
        dest = folder/f"{case}-{arm}"
        retry = folder/"recovery"/dest.name
        if read(dest/"session-1.json")["exit"] == 0:
            check(not retry.exists(), f"unexpected retry for {dest.name}")
            continue
        interrupted.append(quota_failure(dest, case, arm, plan["revisions"][arm], threads))
        if not retry.exists():
            pending.append((case, arm))
        else:
            check(read(retry/"session-1.json")["exit"] == 0, "retry incomplete, inspect receipt")
    return dict(interrupted=interrupted, pending=pending)


def resume(folder):
    plan = read(folder/"protocol.json")
    pending = inspect(folder)["pending"]
    if not pending:
        return
    check(subprocess.check_output(["codex", "--version"], text=True).strip() == plan["cli"],
          "different CLI version")
    recovery = folder/"recovery"
    recovery.mkdir(exist_ok=True)
    # Stop on the first failure. Never overwrite or choose between answers.
    for case, arm in pending:
        run_case(recovery, case, arm, plan["revisions"][arm])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--run", action="store_true", help="launch only missing quota retries")
    args = parser.parse_args()
    if args.run:
        resume(args.folder.resolve())
    print(json.dumps(inspect(args.folder), indent=2))
