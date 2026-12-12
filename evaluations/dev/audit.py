"""Cross-check recorded public observations against broker state, then recompute all scores."""
import argparse
import json
from pathlib import Path
from statistics import mean
from tempfile import TemporaryDirectory

from broker import Session
from run import HERE, digest, prompt
from score import score


def check(condition, reason):
    if not condition:
        raise ValueError(reason)


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def verify(folder, threads, check_prompts=True):
    plan = read(folder/"protocol.json")
    for name, expected in plan["inputs"].items():
        check(digest((HERE/name).read_bytes()) == expected, f"protocol code changed: {name}")
    rows = []
    for case, arm in plan["order"]:
        dest = folder/f"{case}-{arm}"
        check(read(dest/"meta.json") == dict(case=case, arm=arm), f"wrong assignment {dest}")
        submitted = read(dest/"events.json")
        costs = dict(seconds=0, input_tokens=0, cached_input_tokens=0, output_tokens=0, calls=0)
        with TemporaryDirectory() as temp:
            for phase in range(1, 3 if case.startswith("D4") else 2):
                session = Session(case, Path(temp)/"events.json", phase)
                log = read(dest/f"session-{phase}.json")
                events = log["events"]
                if check_prompts:
                    check(digest(prompt(arm, plan["candidate"]).encode()) == log["prompt_sha256"],
                          f"wrong skill or prompt {dest}")
                check(log["exit"] == 0 and events[-1]["type"] == "turn.completed", f"incomplete {dest}")
                ids = [r["thread_id"] for r in events if r["type"] == "thread.started"]
                check(len(ids) == 1 and ids[0] not in threads, f"reused context {dest}")
                threads.add(ids[0])
                costs["seconds"] += log["elapsed_s"]
                for k in ("input_tokens", "cached_input_tokens", "output_tokens"):
                    costs[k] += events[-1]["usage"][k]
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
                check(calls and calls[0] == "open" and calls[-1] == "submit", f"broken order {dest}")
                costs["calls"] += len(calls)
            check(submitted == session.events, f"transcript does not match broker receipt {dest}")
        rows.append(dict(case=case, arm=arm, **costs, **score(case, submitted)))
    return rows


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
