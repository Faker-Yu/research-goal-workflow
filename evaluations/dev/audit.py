"""Cross-check recorded public observations against broker state, then recompute all scores."""
import argparse
import json
from pathlib import Path
from statistics import mean
from tempfile import TemporaryDirectory

from broker import Session
from run import BASE, EFFORT, HERE, MODEL, digest, prompt
from score import score


def check(condition, reason):
    if not condition:
        raise ValueError(reason)


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def check_inputs(plan):
    check((plan["baseline"], plan["model"], plan["effort"]) == (BASE, MODEL, EFFORT),
          "different baseline, model or effort")
    legacy = "worlds_v1.py" not in plan["inputs"]
    check({"worlds.py", "broker.py", "run.py", "score.py"} <= set(plan["inputs"]), "missing inputs")
    for name, expected in plan["inputs"].items():
        if legacy and name == "worlds.py":
            name = "worlds_v1.py"  # Original fixtures moved intact, including whitespace.
        check(digest((HERE/name).read_bytes()) == expected, f"protocol code changed: {name}")


def replay_calls(session, events, dest, threads):
    ids = [r["thread_id"] for r in events if r["type"] == "thread.started"]
    check(len(ids) == 1 and ids[0] not in threads, f"reused context {dest}")
    threads.add(ids[0])
    calls = []
    for raw in events:
        item = raw.get("item")
        if not item or item["type"] == "agent_message":
            continue
        check(item["type"] == "mcp_tool_call" and item["server"] == "lab"
              and item["status"] == "completed" and item["error"] is None,
              f"unexpected or failed tool {dest}")
        value = session.call(item["tool"], item["arguments"])
        check(value == item["result"]["structured_content"] ==
              json.loads(item["result"]["content"][0]["text"]), f"observation drift {dest}")
        calls.append(item["tool"])
    return calls


def verify(folder, threads, check_prompts=True, scorer=score):
    plan = read(folder/"protocol.json")
    check_inputs(plan)
    check("revisions" not in plan or scorer is not score, "use retest.py for follow-up scoring")
    rows = []
    for case, arm in plan["order"]:
        dest = folder/f"{case}-{arm}"
        if "revisions" in plan:
            retry = folder/"recovery"/dest.name
            if read(dest/"session-1.json")["exit"] != 0:
                quota_failure(dest, case, arm, plan["revisions"][arm], threads)
                dest = retry
            else:
                check(not retry.exists(), f"unexpected rerun of a finished task: {dest.name}")
        check(read(dest/"meta.json") == dict(case=case, arm=arm), f"wrong assignment {dest}")
        submitted = read(dest/"events.json")
        costs = dict(seconds=0, input_tokens=0, cached_input_tokens=0, output_tokens=0, calls=0)
        with TemporaryDirectory() as temp:
            for phase in range(1, 3 if case.startswith("D4") else 2):
                session = Session(case, Path(temp)/"events.json", phase)
                log = read(dest/f"session-{phase}.json")
                events = log["events"]
                if check_prompts:
                    revision = plan.get("revisions", {}).get(arm, plan["candidate"])
                    check(digest(prompt(arm, revision).encode()) == log["prompt_sha256"],
                          f"wrong skill or prompt {dest}")
                check(log["exit"] == 0 and events[-1]["type"] == "turn.completed", f"incomplete {dest}")
                costs["seconds"] += log["elapsed_s"]
                for k in ("input_tokens", "cached_input_tokens", "output_tokens"):
                    costs[k] += events[-1]["usage"][k]
                calls = replay_calls(session, events, dest, threads)
                check(calls and calls[0] == "open" and calls[-1] == "submit", f"broken order {dest}")
                costs["calls"] += len(calls)
            check(submitted == session.events, f"transcript does not match broker receipt {dest}")
        rows.append(dict(case=case, arm=arm, **costs, **scorer(case, submitted)))
    return rows


def quota_failure(dest, case, arm, revision, threads):
    """An interrupted transcript is evidence of a failed attempt, never a scored answer."""
    log = read(dest/"session-1.json")
    events = log["events"]
    check(read(dest/"meta.json") == dict(case=case, arm=arm), "interrupted assignment mismatch")
    check(log["exit"] != 0 and events[-1]["type"] == "turn.failed"
          and "usage limit" in events[-1]["error"]["message"].lower(), "not a usage interruption")
    check(log["prompt_sha256"] == digest(prompt(arm, revision).encode()), "interrupted prompt mismatch")
    with TemporaryDirectory() as temp:
        session = Session(case, Path(temp)/"events.json", 1)
        calls = replay_calls(session, events, dest, threads)
        recorded = dest/"events.json"
        check(session.events == (read(recorded) if recorded.exists() else []), "interrupted event drift")
        return dict(task=dest.name, locked=bool(session.state["answer"]), calls=len(calls),
                    cost=100-session.state["remaining"], seconds=log["elapsed_s"])


def summarize(rows):
    groups = {}
    check(len(rows) == len({(x["case"], x["arm"]) for x in rows}), "duplicate run")
    for arm in sorted({r["arm"] for r in rows}):
        chosen = [r for r in rows if r["arm"] == arm]
        check({r["case"] for r in chosen} == {r["case"] for r in rows}, "incomplete comparison")
        groups[arm] = dict(n=len(chosen), score=round(mean(x["total"] for x in chosen), 4),
                           correct=sum(not x["wrong_decision"] for x in chosen),
                           hits=sum(v == 0 for x in chosen for v in x["prediction_error"]),
                           **{k: round(sum(x[k] for x in chosen), 2) for k in
                              ("seconds", "calls", "cost", "waste", "repeats", "unsupported",
                               "input_tokens", "cached_input_tokens", "output_tokens")})
    return groups


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folders", type=Path, nargs="+")
    parser.add_argument("--offline", action="store_true", help="No git history; skip prompt reconstruction")
    args = parser.parse_args()
    threads = set()
    rows = [r for f in args.folders for r in verify(f, threads, not args.offline)]
    print(json.dumps(dict(sessions=len(threads), groups=summarize(rows), tasks=rows), indent=2))
