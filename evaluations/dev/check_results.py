"""One read-only check for the archived development runs. No model or network calls."""
import argparse
import json
from pathlib import Path
import random

from audit import check, read, summarize, verify
from recover import inspect
from replay_r1 import ALPHA, extract, instruction, reference
from retest import audit as followup
from run import BASE, EFFORT, HERE, MODEL, digest, prompt

REVISION = "3d558229c685878c9536518d35d183e8bac9ed35"


def check_replay(folder, threads, source=None):
    plan, rows = read(folder/"protocol.json"), read(folder/"input.json")
    check((plan["candidate"], plan["baseline"], plan["model"], plan["effort"], plan["order"])
          == (ALPHA, BASE, MODEL, EFFORT, ["C", "A", "B"]), "changed replay protocol")
    if source:
        check(digest(source.read_bytes()) == plan["source_sha256"], "different R1 snapshot")
        check(extract(read(source)) == rows, "different R1 rows")
    usage = {}
    for arm in plan["order"]:
        log = read(folder/arm/"session-1.json")
        events = log["events"]
        check(log["prompt_sha256"] == digest(prompt(arm, ALPHA, instruction(rows)).encode()),
              "different replay prompt")
        check(log["exit"] == 0 and events[0]["type"] == "thread.started"
              and events[-1]["type"] == "turn.completed", "incomplete replay")
        ident = events[0]["thread_id"]
        check(ident not in threads, "reused replay session")
        threads.add(ident)
        messages = events[1:-1]
        check(messages and all(e["type"] == "item.completed" and
                               e["item"]["type"] == "agent_message" for e in messages)
              and messages[-1]["item"].get("phase") == "final_answer", "unexpected replay tool or output")
        usage[arm] = dict(seconds=log["elapsed_s"], **events[-1]["usage"])
    return dict(source_verified=bool(source), rows=len(rows), usage=usage, metrics=reference(rows))


def check_all(root, source=None):
    threads, initial, versions = set(), [], set()
    for stage, cases in (("first", ["D1a", "D1b"]),
                         ("rest", ["D2a", "D2b", "D3a", "D3b", "D4a", "D4b"])):
        plan = read(root/stage/"protocol.json")
        order = [[case, arm] for case in cases for arm in "ABC"]
        random.Random(20261212).shuffle(order)
        check(plan["order"] == order and plan["seed"] == 20261212 and plan["candidate"] == ALPHA
              and "revisions" not in plan, "unexpected first round assignment")
        versions.add(plan["cli"])
        initial.extend(verify(root/stage, threads))
    check(len(threads) == 30, "incomplete first round")
    replay = check_replay(root/"replay", threads, source)
    plan = read(root/"followup"/"protocol.json")
    check(plan["candidate"] == REVISION and versions == {plan["cli"]}, "different revision or CLI")
    recovery = inspect(root/"followup")
    check(not recovery["pending"], "incomplete follow-up, inspect recover.py")
    retest = followup(root/"followup", threads)
    valid = len(threads) - len(recovery["interrupted"])
    check(valid == 45, "incomplete comparison")
    return dict(valid_sessions=valid, attempts=len(threads), initial=summarize(initial),
                replay=replay, followup=retest["groups"], interruptions=recovery["interrupted"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, help="optional exact development aggregate JSON snapshot")
    print(json.dumps(check_all(HERE/"results", parser.parse_args().source), indent=2))
