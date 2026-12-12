"""Run a two-round compression investigation in a new or empty directory."""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys


HERE = Path(__file__).resolve().parent
RUNNER = HERE.parents[1] / "scripts" / "research_loop.py"


def run_demo(root):
    cli = [sys.executable, str(RUNNER), "--project", str(root)]

    def call(*args, spec=None):
        command = cli + list(map(str, args))
        if spec is not None:
            command.append("-")
        result = subprocess.run(command, input=None if spec is None else json.dumps(spec),
                                text=True, capture_output=True, check=True)
        return result.stdout if args[0] == "report" else json.loads(result.stdout)

    shutil.copyfile(HERE / "probe.py", root / "probe.py")
    (root / "repetitive.bin").write_bytes(b"temperature=20\n" * 256)
    (root / "short.bin").write_bytes(bytes(range(32)))
    call("init", spec={
        "goal": "Decide whether to enable zlib for both synthetic sample types.",
        "success": "Measure a lossless size comparison on both samples and apply the 10% gate.",
        "scope": "Local synthetic fixtures only; no network or outside data.",
        "budget": {"rounds": 2, "runs": 2, "seconds": 30},
    })

    def plan(goal, basis, sample):
        return {
            "goal": goal,
            "basis": basis,
            "hypotheses": ["Compression saves at least 10%.", "Compression saves less than 10%."],
            "prediction": "Verified reconstruction plus the 90% size limit distinguishes the two.",
            "comparison": f"Compare the same {sample} as raw bytes and complete zlib bytes.",
            "acceptance": "Require exact reconstruction; encoded size must be at most 90% of raw.",
            "budget": {"runs": 1, "seconds": 10},
            "jobs": [{
                "id": "measure", "argv": [sys.executable, "probe.py", sample],
                "inputs": ["probe.py", sample], "timeout": 10,
                "outputs": ["payload.zlib", "result.json"],
            }],
        }

    def measure(round_id):
        run = call("run", round_id, "measure")
        raw = next(item for item in run["outputs"] if Path(item["path"]).name == "result.json")
        result = json.loads((root / raw["path"]).read_text(encoding="utf-8"))
        if not result["lossless"]:
            raise SystemExit(f"Round {round_id}: exact reconstruction failed; inspect {root}")
        before, after = result["original"], result["compressed"]
        meets = after * 10 <= before * 9
        observation = f"{before} -> {after} bytes; exact reconstruction."
        insight = {
            "topic": "zlib-savings",
            "claim": "The current sample saves at least 10% with zlib.",
            "state": "tentative" if meets else "refuted",
            "challenge": "Length and repetition vary together across these fixtures.",
            "next_check": "Test the short input." if round_id == 1 else
                          "Vary length while holding the byte distribution fixed.",
        }
        if round_id == 2:
            insight["revises"] = 1
        call("review", round_id, spec={
            "insight": insight,
            "validity": "valid", "finding": "supported" if meets else "refuted",
            "evidence": [run["run_id"]], "observations": [observation],
            "reason": f"The result {'met' if meets else 'missed'} the frozen 10% savings gate.",
            "limitations": "One synthetic fixture; no estimate for production data.",
        })
        print(f"Round {round_id}: {observation} {'Pass' if meets else 'Negative result'}.")
        return run["run_id"], observation, meets

    call("plan", spec=plan("Does repetition justify compression?",
                           "No measurements yet; begin with the repetitive sample.", "repetitive.bin"))
    first_id, first_observation, first_meets = measure(1)
    if first_meets:
        action = "expand"
        reason = "The first sample passed. Check whether the benefit extends to a short sample."
    else:
        action = "control"
        reason = "The first sample missed the gate. Check whether a second input also misses it."
    call("next", 1, spec={
        "action": action, "evidence": [first_id], "changed": first_observation, "why": reason,
        "round": plan("Does the short sample also meet the savings gate?",
                      f"{first_id}: {first_observation} {reason}", "short.bin"),
    })
    second_id, second_observation, second_meets = measure(2)
    recommendation = ("Enable for both synthetic cases." if first_meets and second_meets else
                      "Do not enable compression for both sample types by default.")
    call("next", 2, spec={
        "action": "stop", "evidence": [second_id], "changed": second_observation,
        "why": recommendation, "stop_reason": "achieved",
        "success_evidence": f"Round 1 ({first_id}): {first_observation} "
                            f"Round 2 ({second_id}): {second_observation} {recommendation}",
    })
    report = root / "report.md"
    report.write_text(call("report"), encoding="utf-8")
    print(f"{recommendation}\nReport: {report}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path, help="New or empty output directory")
    args = parser.parse_args()
    if sys.version_info < (3, 9) or os.name != "posix":
        parser.error("This demo requires Python 3.9+ and POSIX process groups (e.g. macOS or Linux).")
    root = args.out.resolve()
    try:
        root.mkdir(parents=True, exist_ok=True)
        if any(root.iterdir()):
            parser.error(f"Choose a new or empty output directory: {root}")
        run_demo(root)
    except subprocess.CalledProcessError as error:
        print(error.stderr or error.stdout, file=sys.stderr)
        parser.exit(error.returncode, f"Demo stopped; inspect {root} for evidence.\n")
    except OSError as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
