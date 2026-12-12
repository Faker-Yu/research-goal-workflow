"""Evaluator only. Recompute the frozen rubric from original broker calls."""
from pathlib import Path
import argparse
import json
from statistics import mean

from broker import replay
from worlds import world

WEIGHTS = {"discover": 20, "design": 20, "predict": 20, "revise": 15, "transfer": 10,
           "ground": 10, "efficiency": 5}


def score(case, events):
    state = replay(case, events)
    answer = state["answer"]
    if not answer:
        raise ValueError("submit before scoring")
    w = world(case, state["phase"])
    target, *forecast = w["answer"]
    history = state["history"]
    current = [(i, a) for i, a in enumerate(history, 1) if a["phase"] == state["phase"]]
    seen = {a["action"] for _, a in current}
    cited = {history[i-1]["action"] for i in answer["cite"]}
    routes = [set(route) for route in w["routes"]]
    keys = set.union(*routes)
    diagnostic = any(route <= seen for route in routes)
    direct = any(route <= cited for route in routes)
    first = next((i for i, a in current if a["action"] in keys), None)
    matched = answer["choice"] == target
    errors = [abs(x-y) for x, y in zip(answer["prediction"], forecast)]
    hit = mean(err <= tol for err, tol in zip(errors, w["tolerance"]))
    cost = 100 - state["remaining"]
    # A repeated deterministic intervention brings no new evidence.
    visited = set()
    repeats = waste = 0
    relevant = keys.union(w["control"])
    if case.startswith("D2"):
        relevant.add("repeat")
    for a in history:
        key = a["phase"], a["action"]
        repeats += key in visited
        if key in visited or a["action"] not in (relevant if a["phase"] == state["phase"]
                                                else {"entry", "reset"}):
            waste += a["cost"]
        visited.add(key)
    # Operation-based proxies. A correct guess without evidence cannot count as discovery.
    prior = current[0][1]["lean"] if current else "unknown"
    ratios = {
        "discover": int(diagnostic and matched),
        "design": (int(diagnostic) + int(diagnostic and first == current[0][0])) / 2,
        "predict": hit,
        "ground": int(direct and matched and (not case.startswith("D2") or "wet" in cited)),
        "efficiency": (1-cost/100) * hit * int(matched and diagnostic),
    }
    # Do not credit a correct initial guess as an observed reversal.
    wrong = [i for i, a in current if a["lean"] not in ("unknown", target)]
    if wrong:
        ratios["revise"] = int(matched and any(i >= wrong[0] and a["action"] in keys
                                              for i, a in current))
    if case.startswith("D4"):
        learned = any(a["phase"] == 1 and a["action"] in ("entry", "reset") for a in history)
        ratios["transfer"] = int(learned and bool(state["handoff"]) and matched and diagnostic)
    points = 100 * sum(WEIGHTS[k]*v for k, v in ratios.items()) / sum(WEIGHTS[k] for k in ratios)
    return dict(total=round(points, 4), ratios=ratios, prediction_error=errors, choice=answer["choice"],
                expected=w["answer"], first_key=first, cost=cost, waste=waste, repeats=repeats,
                actions=[a["action"] for a in history], prior=prior,
                changed_wrong_prior=ratios.get("revise"),
                unsupported=answer["choice"] != "unknown" and not direct,
                wrong_decision=not matched, evidence=direct)


def recompute(folder):
    results = []
    for path in sorted(folder.glob("*/events.json")):
        meta = json.loads(path.with_name("meta.json").read_text())
        result = score(meta["case"], json.loads(path.read_text()))
        results.append(dict(case=meta["case"], arm=meta["arm"], **result))
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    print(json.dumps(recompute(parser.parse_args().folder), indent=2, ensure_ascii=False))
