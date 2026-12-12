"""Run or independently re-score the two development follow-ups, never the formal set."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import random
import subprocess

from audit import check, read, summarize, verify
from replay_r1 import ALPHA
from run import BASE, EFFORT, HERE, MODEL, ROOT, digest, dump, run_case
from score import WEIGHTS, score
from worlds import world

SEED = 20261213
CASES = ("F1a", "F1b", "F2a", "F2b")
FILES = ("broker.py", "run.py", "score.py", "worlds_v1.py", "worlds.py", "retest.py",
         "FOLLOWUP.md")


def order():
    jobs = [(case, arm) for case in CASES for arm in "BCD"]
    random.Random(SEED).shuffle(jobs)
    return jobs


def measure(case, events):
    """Credit acquisition separately from citation. Both are observable after locking."""
    check(case in CASES, "not a follow-up")
    result = score(case, events)
    spec = world(case)
    decision = set(spec["routes"][0])
    needed = decision.union(spec["control"])
    useful = needed.union(spec["requires"][a] for a in needed if a in spec["requires"])
    actions = result["actions"]
    obtained = needed.intersection(actions)
    cited = {actions[i-1] for i in events[-1]["args"]["cite"]}
    covered = obtained == needed
    supported = needed <= cited
    matched = not result["wrong_decision"]
    ratios = result["ratios"]
    # No controlled wrong prior or handoff here. Report reversals separately.
    ratios.pop("revise", None)
    ratios.update(design=len(obtained)/len(needed), ground=int(matched and supported),
                  efficiency=ratios["efficiency"] if covered else 0)
    total = 100 * sum(WEIGHTS[k]*v for k, v in ratios.items()) / sum(WEIGHTS[k] for k in ratios)
    result.update(total=round(total, 4), evidence=supported, missing=sorted(needed-obtained),
                  unsupported=not supported and result["choice"] != "unknown",
                  complete=covered, resolved=covered and matched and not any(result["prediction_error"]),
                  waste=sum(spec["actions"][a][0] for i, a in enumerate(actions)
                            if a in actions[:i] or a not in useful))
    return result


def launch(folder, candidate):
    rev = subprocess.check_output(["git", "rev-parse", "--verify", candidate+"^{commit}"],
                                  cwd=ROOT, text=True).strip()
    revisions = {"B": BASE, "C": ALPHA, "D": rev}
    check(len(set(revisions.values())) == 3, "need three distinct revisions")
    folder.mkdir(parents=True, exist_ok=False)
    dump(folder/"protocol.json", dict(baseline=BASE, candidate=rev, revisions=revisions,
         seed=SEED, model=MODEL, effort=EFFORT, order=order(),
         cli=subprocess.check_output(["codex", "--version"], text=True).strip(),
         inputs={name: digest((HERE/name).read_bytes()) for name in FILES}))
    with ThreadPoolExecutor(max_workers=3) as pool:
        jobs = [pool.submit(run_case, folder, case, arm, revisions[arm]) for case, arm in order()]
        for job in jobs:
            job.result()


def audit(folder, threads):
    plan = read(folder/"protocol.json")
    check(plan["revisions"] == {"B": BASE, "C": ALPHA, "D": plan["candidate"]}
          and len(set(plan["revisions"].values())) == 3, "invalid revisions")
    check(plan["seed"] == SEED and list(map(tuple, plan["order"])) == order()
          and set(plan["inputs"]) == set(FILES), "unexpected assignment or inputs")
    rows = verify(folder, threads, scorer=measure)
    groups = summarize(rows)
    for arm, group in groups.items():
        for key in ("complete", "resolved"):
            group[key] = sum(r[key] for r in rows if r["arm"] == arm)
    return dict(groups=groups, tasks=rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--run", metavar="REV", help="start 12 real sessions using REV as D")
    args = parser.parse_args()
    if args.run:
        launch(args.folder.resolve(), args.run)
    print(json.dumps(audit(args.folder, set()), indent=2))
