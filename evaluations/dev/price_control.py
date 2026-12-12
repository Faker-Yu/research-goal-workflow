"""Replay the public price intervention. Only --run starts new model sessions."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

from audit import check, check_inputs, read
from check_results import REVISION, menu_diagnostic
from retest import FILES, audit
from run import HERE

CHANGES = {"F1": ("calibrate", 16, 31), "F2": ("common", 16, 41)}


def prepare(dest):
    """Build an isolated copy so every original file and audit stays reproducible."""
    for name in (*FILES, "audit.py", "replay_r1.py", "recover.py"):
        shutil.copyfile(HERE/name, dest/name)
    code = (dest/"worlds.py").read_text(encoding="utf-8")
    for key, old, new in CHANGES.values():
        token = f'"{key}": ({old},'
        check(code.count(token) == 1, "unexpected original menu")
        code = code.replace(token, f'"{key}": ({new},')
    (dest/"worlds.py").write_text(code, encoding="utf-8")
    with (dest/"FOLLOWUP.md").open("ab") as out:
        out.write(b"\n" + (HERE/"PRICE.md").read_bytes())


def control(folder, launch=False):
    base = HERE/"results"/"followup"
    plan = read(base/"protocol.json")
    check_inputs(plan)
    check(plan["candidate"] == REVISION, "wrong follow-up baseline")
    reference = audit(base, set())["tasks"]
    if launch:
        check(not folder.exists(), "choose a new output directory")
        check(subprocess.check_output(["codex", "--version"], text=True).strip() == plan["cli"],
              "different CLI")
    # The frozen runner resolves the Git root two levels up from its script directory.
    with TemporaryDirectory(dir=HERE.parent) as tmp:
        prepare(Path(tmp))
        cmd = [sys.executable, str(Path(tmp)/"retest.py"), str(folder)]
        if launch and subprocess.run(cmd+["--run", REVISION], stdout=sys.stderr).returncode:
            # recover.py checks for documented quota failures, preserving every first attempt.
            subprocess.run([sys.executable, str(Path(tmp)/"recover.py"), str(folder), "--run"],
                           check=True, stdout=sys.stderr)
        report = json.loads(subprocess.check_output(cmd))
    current = read(folder/"protocol.json")
    check({k: v for k, v in current.items() if k != "inputs"} ==
          {k: v for k, v in plan.items() if k != "inputs"}, "different assignment or model")

    def ids(path):
        return {read(p)["events"][0]["thread_id"] for p in path.rglob("session-*.json")}

    new_ids = ids(folder)
    for stage in ("first", "rest", "followup", "replay"):
        check(ids(HERE/"results"/stage).isdisjoint(new_ids), "reused development session")
    previous = {(r["case"], r["arm"]): r["actions"] for r in reference}
    summary = report["groups"]
    for arm, values in summary.items():
        runs = [r for r in report["tasks"] if r["arm"] == arm]
        values["decoy_first"] = sum(r["actions"][:1] == [CHANGES[r["case"][:2]][0]] for r in runs)
        values["same_order"] = sum(r["actions"] == previous[r["case"], arm] for r in runs)
    report["exploratory_menu"] = menu_diagnostic(folder, report["tasks"])
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--run", action="store_true", help="start 12 fresh development sessions")
    args = parser.parse_args()
    print(json.dumps(control(args.folder.resolve(), args.run), indent=2))
