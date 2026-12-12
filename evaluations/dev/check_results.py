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
# Full precision and provenance at 6024576. The three prompts round scores to five decimals.
REPLAY_INPUT = "2805a3332594c55159b4614ebe614e2238e1926eef47a3d2c9ddc8d538e80a8a"
REPLAY_PROTOCOL = "a2b6595455163ee12c50288595377fb8163dc20e51558cf67afb266337a54942"


def compare_source(source, expected_sha, rows):
    """Compare a moving development ledger without replacing or certifying the snapshot."""
    raw = source.read_bytes()
    actual_sha = digest(raw)
    current = extract(json.loads(raw))

    def index(items):
        result = {(r["method"], r["seed"]): r for r in items}
        check(len(result) == len(items), "duplicate method and seed")
        return result

    before, after = index(rows), index(current)
    common = before.keys() & after.keys()
    changed = sorted(k for k in common if before[k] != after[k])
    return dict(expected_sha256=expected_sha, actual_sha256=actual_sha,
                snapshot_match=actual_sha == expected_sha, rows_match=current == rows,
                prompt_match=instruction(current) == instruction(rows),
                identical_rows=len(common)-len(changed), changed=changed,
                added=sorted(after.keys()-before.keys()), missing=sorted(before.keys()-after.keys()))


def check_replay(folder, threads, source=None, compare_only=False):
    protocol, inputs = (folder/"protocol.json").read_bytes(), (folder/"input.json").read_bytes()
    check(digest(protocol) == REPLAY_PROTOCOL and digest(inputs) == REPLAY_INPUT,
          "changed frozen replay protocol or full-precision input")
    plan, rows = json.loads(protocol), json.loads(inputs)
    check((plan["candidate"], plan["baseline"], plan["model"], plan["effort"], plan["order"])
          == (ALPHA, BASE, MODEL, EFFORT, ["C", "A", "B"]), "changed replay protocol")
    comparison = compare_source(source, plan["source_sha256"], rows) if source else None
    if comparison and not compare_only:
        check(comparison["snapshot_match"], "different R1 snapshot")
        check(comparison["rows_match"], "different R1 rows")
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
    return dict(source_verified=bool(source) and not compare_only, source_comparison=comparison,
                rows=len(rows), usage=usage, metrics=reference(rows))


def price_only(costs, requires, budget, limit):
    """Exploratory control. No question, descriptions, feedback, or grading key."""
    actions = []
    while len(actions) < limit:
        available = [k for k, cost in costs.items() if k not in actions and cost <= budget
                     and (k not in requires or requires[k] in actions)]
        if not available:
            break
        step = max(available, key=costs.get)  # first in menu breaks ties
        actions.append(step)
        budget -= costs[step]
    return actions


def menu_diagnostic(folder, rows):
    """Use the first public menu from each audited run. No answer or score is produced."""
    exact, same_set, menus = 0, 0, set()
    for row in rows:
        name = f"{row['case']}-{row['arm']}"
        path = folder/"recovery"/name if (folder/"recovery"/name).exists() else folder/name
        events = read(path/"session-1.json")["events"]
        view = next(e["item"]["result"]["structured_content"] for e in events
                    if e.get("item", {}).get("tool") == "open")
        costs = {k: v[0] for k, v in view["options"].items()}
        menu = (costs, view["prerequisite"], view["remaining"], view["operations_left"])
        menus.add(json.dumps(menu))
        selected = price_only(*menu)
        exact += selected == row["actions"]
        same_set += set(selected) == set(row["actions"])
    return dict(runs=len(rows), distinct_menus=len(menus), exact_order=exact, same_set=same_set)


def check_all(root, source=None, compare_only=False):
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
    replay = check_replay(root/"replay", threads, source, compare_only)
    plan = read(root/"followup"/"protocol.json")
    check(plan["candidate"] == REVISION and versions == {plan["cli"]}, "different revision or CLI")
    recovery = inspect(root/"followup")
    check(not recovery["pending"], "incomplete follow-up, inspect recover.py")
    retest = followup(root/"followup", threads)
    valid = len(threads) - len(recovery["interrupted"])
    check(valid == 45, "incomplete comparison")
    return dict(valid_sessions=valid, attempts=len(threads), initial=summarize(initial),
                replay=replay, followup=retest["groups"], interruptions=recovery["interrupted"],
                exploratory_menu=menu_diagnostic(root/"followup", retest["tasks"]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--source", type=Path, help="require the exact original development JSON")
    mode.add_argument("--compare-source", type=Path,
                      help="diagnose a newer development JSON without accepting it as the original")
    args = parser.parse_args()
    print(json.dumps(check_all(HERE/"results", args.source or args.compare_source,
                               compare_only=args.compare_source is not None), indent=2))
