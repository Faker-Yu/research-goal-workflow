#!/usr/bin/env python3
"""Local, single-project research ledger and bounded experiment runner."""

import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
from fractions import Fraction
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import signal
import sqlite3
import stat
import subprocess
import sys
import time
import uuid


STATE = ".research-loop"
SCHEMA_VERSION = 1
SCHEMA = """
CREATE TABLE project (
    id INTEGER PRIMARY KEY CHECK (id = 1), contract TEXT NOT NULL, created TEXT NOT NULL
);
CREATE TABLE rounds (
    id INTEGER PRIMARY KEY, parent INTEGER REFERENCES rounds, strategy TEXT NOT NULL,
    spec TEXT NOT NULL, created TEXT NOT NULL
);
CREATE TABLE runs (
    id TEXT PRIMARY KEY, round_id INTEGER NOT NULL REFERENCES rounds, job TEXT NOT NULL,
    timeout INTEGER NOT NULL, created TEXT NOT NULL, worker_pid INTEGER, child_pid INTEGER,
    receipt TEXT, UNIQUE (round_id, job)
);
CREATE TABLE records (
    id TEXT PRIMARY KEY, round_id INTEGER NOT NULL REFERENCES rounds,
    evidence TEXT NOT NULL, created TEXT NOT NULL
);
CREATE TABLE reviews (
    round_id INTEGER PRIMARY KEY REFERENCES rounds, review TEXT NOT NULL, created TEXT NOT NULL
);
CREATE TABLE decisions (
    round_id INTEGER PRIMARY KEY REFERENCES rounds, decision TEXT NOT NULL, created TEXT NOT NULL
);
CREATE TABLE strategies (
    id TEXT PRIMARY KEY, parent TEXT REFERENCES strategies, spec TEXT NOT NULL, created TEXT NOT NULL
);
CREATE TABLE assessments (
    round_id INTEGER PRIMARY KEY REFERENCES rounds, strategy TEXT NOT NULL REFERENCES strategies,
    outcome TEXT NOT NULL, created TEXT NOT NULL
);
CREATE TABLE activations (
    id INTEGER PRIMARY KEY, strategy TEXT NOT NULL REFERENCES strategies,
    reason TEXT NOT NULL, created TEXT NOT NULL
);
"""


class LoopError(Exception):
    pass


def require(condition, message):
    if not condition:
        raise LoopError(message)


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)


def unique_keys(pairs):
    value = {}
    for key, item in pairs:
        require(key not in value, f"Duplicate JSON key: {key}")
        value[key] = item
    return value


def decode(value):
    def reject_constant(token):
        raise LoopError(f"Invalid JSON number: {token}")

    return json.loads(value, object_pairs_hook=unique_keys, parse_constant=reject_constant)


def read_spec(path):
    return decode(sys.stdin.read() if path == "-" else Path(path).read_text(encoding="utf-8"))


def shape(value, required, optional=()):
    require(isinstance(value, dict), "Expected a JSON object")
    missing = set(required) - value.keys()
    extra = value.keys() - set(required) - set(optional)
    require(not (missing or extra), f"Missing keys: {sorted(missing)}; unknown keys: {sorted(extra)}")
    return value


def text(value, field):
    require(isinstance(value, str) and value.strip() and "\x00" not in value,
            f"{field} must be nonempty text")
    return value


def label(value, field):
    require(isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}", value),
            f"{field} must be a short identifier")
    return value


def integer(value, field, minimum=0):
    require(type(value) is int and minimum <= value <= 1_000_000_000,
            f"{field} must be an integer in [{minimum}, 1000000000]")
    return value


def number(value, field):
    require(type(value) in (int, float) and abs(value) <= 1e300, f"{field} must be finite")
    return float(value)


def array(value, field, minimum=0):
    require(isinstance(value, list) and len(value) >= minimum,
            f"{field} must be a list with at least {minimum} item(s)")
    return value


def strings(value, field, minimum=0):
    items = [text(item, field) for item in array(value, field, minimum)]
    require(len(set(items)) == len(items), f"{field} contains duplicates")
    return items


def relative(value, allow_root=False):
    path = Path(text(value, "path"))
    require(not path.is_absolute() and ".." not in path.parts and
            (path.parts or allow_root), f"Expected a project-relative path: {value}")
    return path


def inside(base, value, allow_root=False):
    path = (base / relative(value, allow_root)).resolve()
    require(path.is_relative_to(base) and (path != base or allow_root),
            f"Path leaves its allowed directory: {value}")
    return path


def project_path(root, value, allow_root=False):
    path = inside(root, value, allow_root)
    require(not path.is_relative_to(root / STATE), f"Not a project input path: {value}")
    return path


def fingerprint(path, nonempty=True):
    # Open regular files only; device files and pipes cannot be evidence.
    require(stat.S_ISREG(path.stat().st_mode), f"Not a regular file: {path}")
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
            size += len(block)
    require(size or not nonempty, f"Empty evidence file: {path}")
    return {"bytes": size, "sha256": digest.hexdigest()}


def artifact(root, path, nonempty=True):
    return {"path": path.relative_to(root).as_posix(), **fingerprint(path, nonempty)}


def check_artifact(root, item):
    actual = artifact(root, inside(root, item["path"]), nonempty=item["bytes"] > 0)
    require(actual == item, f"Evidence changed since registration: {item['path']}")


def reusable_input(db, root, value):
    path = inside(root, value)
    if not path.is_relative_to(root / STATE):
        return artifact(root, path)
    parts = path.relative_to(root).parts
    require(len(parts) >= 4 and parts[1] == "runs", f"Not a reusable run output: {value}")
    run_id = parts[2]
    row = one(db, """SELECT runs.round_id, runs.receipt, reviews.review FROM runs
        JOIN reviews ON runs.round_id=reviews.round_id WHERE runs.id=?""", run_id)
    require(row and row["receipt"], f"Run output has not been reviewed: {value}")
    result, verdict = decode(row["receipt"]), decode(row["review"])
    require(result["status"] == "ok" and verdict["validity"] == "valid" and
            run_id in verdict["evidence"], f"Run output was not accepted as valid: {value}")
    item = next((item for item in result["outputs"]
                 if item["path"] == path.relative_to(root).as_posix()), None)
    require(item is not None, f"Not a registered raw output: {value}")
    verify_evidence(db, root, row["round_id"], verdict["evidence"], valid=True)
    return item


@contextmanager
def transaction(db):
    db.execute("BEGIN IMMEDIATE")
    try:
        yield
        db.commit()
    except BaseException:
        db.rollback()
        raise


def database(root, readonly=False, create=False):
    folder = root / STATE
    path = folder / "ledger.sqlite3"
    require(not folder.is_symlink() and not path.is_symlink(), "Ledger paths cannot be symlinks")
    if not create:
        require(path.is_file(), "No research ledger in this project; initialize it first")
    mode = "ro" if readonly else "rwc" if create else "rw"
    db = sqlite3.connect(path.as_uri() + "?mode=" + mode,
                         uri=True, isolation_level=None, timeout=10)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    if not create:
        require(db.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION,
                "Unsupported ledger schema; use its matching Skill version")
        require(db.execute("SELECT id FROM project WHERE id=1").fetchone(),
                "Incomplete ledger initialization; inspect it before retrying")
    return db


def unpack(row, *fields):
    if row is None:
        return None
    result = dict(row)
    for field in fields:
        if result[field] is not None:
            result[field] = decode(result[field])
    return result


def one(db, sql, *params):
    return db.execute(sql, params).fetchone()


def contract(db):
    return decode(one(db, "SELECT contract FROM project WHERE id=1")[0])


def budget_spec(value, project=False):
    fields = ("rounds", "runs", "seconds") if project else ("runs", "seconds")
    shape(value, fields)
    result = {key: integer(value[key], key, 1 if key == "rounds" else 0) for key in fields}
    require(bool(result["runs"]) == bool(result["seconds"]),
            "Run and time limits must both be positive or both be zero (evidence only)")
    return result


def init(root, spec):
    shape(spec, ("goal", "success", "scope", "budget"), ("strategy",))
    for key in ("goal", "success", "scope"):
        text(spec[key], key)
    spec["budget"] = budget_spec(spec["budget"], project=True)
    strategy = text(spec.pop("strategy", "Choose the lowest-cost observation that can change the decision."),
                    "strategy")
    require(root.is_dir(), "The project directory must exist")
    (root / STATE).mkdir(mode=0o700)
    (root / STATE / "runs").mkdir(mode=0o700)
    db = database(root, create=True)
    try:
        db.executescript(SCHEMA)
        with transaction(db):
            db.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            db.execute("INSERT INTO project VALUES (1, ?, ?)", (encode(spec), now()))
            db.execute("INSERT INTO strategies VALUES ('base', NULL, ?, ?)",
                       (encode({"change": strategy}), now()))
            db.execute("INSERT INTO activations (strategy,reason,created) VALUES ('base',?,?)",
                       ("Project initialization", now()))
    finally:
        db.close()
    return {"contract": spec, "active_strategy": "base"}


def round_by_id(db, round_id):
    row = unpack(one(db, "SELECT * FROM rounds WHERE id=?", round_id), "spec")
    require(row is not None, f"Unknown round: {round_id}")
    return row


def latest_round(db):
    return unpack(one(db, "SELECT * FROM rounds ORDER BY id DESC LIMIT 1"), "spec")


def review_by_id(db, round_id):
    row = one(db, "SELECT review FROM reviews WHERE round_id=?", round_id)
    return decode(row[0]) if row else None


def decision_by_id(db, round_id):
    row = one(db, "SELECT decision FROM decisions WHERE round_id=?", round_id)
    return decode(row[0]) if row else None


def active_strategy(db):
    return unpack(one(db, """SELECT s.* FROM strategies s
        JOIN activations a ON a.strategy=s.id ORDER BY a.id DESC LIMIT 1"""), "spec")


def strategy_by_id(db, version):
    row = unpack(one(db, "SELECT * FROM strategies WHERE id=?", version), "spec")
    require(row is not None, f"Unknown strategy: {version}")
    return row


def runs_for(db, round_id=None):
    if round_id is None:
        rows = db.execute("SELECT * FROM runs ORDER BY rowid")
    else:
        rows = db.execute("SELECT * FROM runs WHERE round_id=? ORDER BY rowid", (round_id,))
    return [unpack(row, "receipt") for row in rows]


def usage(db, round_id=None):
    runs = runs_for(db, round_id)
    spent = sum(run["receipt"]["elapsed_ms"] for run in runs if run["receipt"] is not None)
    reserved = sum(run["timeout"] * 1000 for run in runs if run["receipt"] is None)
    return {"runs": len(runs), "spent_ms": spent, "reserved_ms": reserved}


def budget_status(db):
    limits = contract(db)["budget"]
    used = usage(db)
    used["rounds"] = one(db, "SELECT COUNT(*) FROM rounds")[0]
    left = {"rounds": limits["rounds"] - used["rounds"], "runs": limits["runs"] - used["runs"],
            "ms": limits["seconds"] * 1000 - used["spent_ms"] - used["reserved_ms"]}
    return {"limits": limits, "used": used, "remaining": left}


def exhausted(budget):
    limits, left = budget["limits"], budget["remaining"]
    return (left["rounds"] <= 0 or (limits["runs"] > 0 and left["runs"] <= 0) or
            (limits["seconds"] > 0 and left["ms"] < 1000))


def check_reserved_holdouts(db, items, trial=None):
    reserved = {(item["path"], item["sha256"])
                for row in db.execute("""SELECT id, spec FROM strategies AS s
                    WHERE parent IS NOT NULL AND NOT EXISTS (
                        SELECT 1 FROM assessments WHERE strategy=s.id)""")
                if row["id"] != trial for item in decode(row["spec"])["holdout"]}
    paths, hashes = {p for p, _ in reserved}, {h for _, h in reserved}
    require(not any(item["path"] in paths or item["sha256"] in hashes for item in items),
            "Input uses material reserved for a different strategy trial")


def normalize_job(db, root, job):
    shape(job, ("id", "argv", "timeout", "outputs"), ("inputs", "cwd"))
    label(job["id"], "job id")
    argv = [text(item, "argv") for item in array(job["argv"], "argv", 1)]
    cwd = project_path(root, job.get("cwd", "."), allow_root=True)
    require(cwd.is_dir(), f"Job cwd does not exist: {cwd}")
    executable = argv[0]
    if "/" in executable or os.sep in executable:
        if not Path(executable).is_absolute():
            executable = str(inside(cwd, executable))
    resolved = shutil.which(executable)
    require(resolved, f"Executable not available: {argv[0]}")
    # Keep the venv entrypoint rather than resolving that symlink to base Python.
    argv[0] = os.path.abspath(resolved)
    inputs = sorted((reusable_input(db, root, p) for p in strings(job.get("inputs", []), "inputs")),
                    key=lambda item: item["path"])
    require(len({item["path"] for item in inputs}) == len(inputs), "Duplicate input path")
    output_paths = [relative(p).as_posix() for p in strings(job["outputs"], "outputs", 1)]
    reserved = {"receipt.json", "receipt.tmp", "stdout.log", "stderr.log"}
    require(len(set(output_paths)) == len(output_paths) and
            all(Path(path).parts[0] not in reserved for path in output_paths),
            "Output paths must be unique and cannot use receipt or log filenames")
    return {"id": job["id"], "argv": argv, "timeout": integer(job["timeout"], "timeout", 1),
            "cwd": cwd.relative_to(root).as_posix(), "inputs": inputs, "outputs": output_paths}


def normalize_round(db, root, spec, parent):
    shape(spec, ("goal", "basis", "hypotheses", "prediction", "comparison", "acceptance", "budget"),
          ("jobs", "strategy_trial", "repeat_reason", "question", "forecast"))
    if "question" in spec:
        label(spec["question"], "question")
    if "forecast" in spec:
        forecast = shape(spec["forecast"], ("condition", "metric", "low", "high"))
        for key in ("condition", "metric"):
            text(forecast[key], key)
        require(number(forecast["low"], "low") <= number(forecast["high"], "high"),
                "Invalid forecast interval")
    for key in ("goal", "basis", "prediction", "comparison", "acceptance"):
        text(spec[key], key)
    # A complex discovery round may keep competing explanations, while a
    # straightforward project round can use one explicit working hypothesis.
    strings(spec["hypotheses"], "hypotheses", 1)
    limit = spec["budget"] = budget_spec(spec["budget"])
    current = budget_status(db)
    require(not exhausted(current), "Project budget exhausted; cannot open another round")
    verify_strategy(db, root, active_strategy(db)["id"])
    left = current["remaining"]
    require(limit["runs"] <= left["runs"] and limit["seconds"] * 1000 <= left["ms"],
            "Round budget exceeds remaining project budget")
    jobs = spec["jobs"] = [normalize_job(db, root, job)
                           for job in array(spec.get("jobs", []), "jobs")]
    check_reserved_holdouts(db, (item for job in jobs for item in job["inputs"]),
                            trial=spec.get("strategy_trial"))
    require(len({job["id"] for job in jobs}) == len(jobs), "Duplicate job identifier")
    require(len(jobs) <= limit["runs"] and sum(job["timeout"] for job in jobs) <= limit["seconds"],
            "Jobs exceed the frozen round budget")
    repeat_reason = spec.get("repeat_reason")
    if repeat_reason is not None:
        text(repeat_reason, "repeat_reason")
    if parent is not None and not repeat_reason:
        # Ignore per-round labels and resource ceilings when comparing actual conditions.
        def signature(job):
            return encode({key: job[key] for key in ("argv", "cwd", "inputs")})

        earlier = db.execute("SELECT spec FROM rounds")
        previous = {signature(job) for row in earlier for job in decode(row[0])["jobs"]}
        require(not any(signature(job) in previous for job in jobs),
                "A job repeats earlier conditions; specify what new information rerunning adds")
    if "strategy_trial" in spec:
        strategy = strategy_by_id(db, label(spec["strategy_trial"], "strategy_trial"))
        require(strategy["id"] != "base" and strategy["parent"] == active_strategy(db)["id"],
                "The trial must compare a candidate against the current incumbent")
        require(not one(db, "SELECT round_id FROM assessments WHERE strategy=?", strategy["id"]),
                "Strategy already assessed; use a new candidate and fresh holdout for another trial")
        validate_trial_jobs(root, strategy, jobs)
    return spec


def insert_round(db, spec, parent=None):
    strategy = active_strategy(db)["id"]
    cursor = db.execute("INSERT INTO rounds (parent,strategy,spec,created) VALUES (?,?,?,?)",
                        (parent, strategy, encode(spec), now()))
    return round_by_id(db, cursor.lastrowid)


def plan(db, root, spec):
    with transaction(db):
        require(latest_round(db) is None, "Only the first round uses plan; use next afterwards")
        return insert_round(db, normalize_round(db, root, spec, None))


def require_open(db, round_id):
    row = latest_round(db)
    require(row is not None and row["id"] == round_id and review_by_id(db, round_id) is None,
            "Only the latest unreviewed round can receive experiments or evidence")
    return row


def job_by_id(row, job_id):
    for job in row["spec"]["jobs"]:
        if job["id"] == job_id:
            return job
    raise LoopError(f"Job not frozen in round {row['id']}: {job_id}")


def reserve(db, root, round_id, job_id):
    with transaction(db):
        row = require_open(db, round_id)
        job = job_by_id(row, job_id)
        require(one(db, "SELECT id FROM runs WHERE round_id=? AND job=?", round_id, job_id) is None,
                "Job already registered; inspect or resume its existing run")
        require(one(db, "SELECT id FROM runs WHERE receipt IS NULL") is None,
                "An earlier run is unresolved; use resume before starting a job")
        for snapshot in job["inputs"]:
            check_artifact(root, snapshot)
        left = budget_status(db)["remaining"]
        used, limit = usage(db, round_id), row["spec"]["budget"]
        required = job["timeout"] * 1000
        require(left["runs"] > 0 and left["ms"] >= required and used["runs"] < limit["runs"] and
                limit["seconds"] * 1000 - used["spent_ms"] - used["reserved_ms"] >= required,
                "Insufficient run/time budget for the frozen timeout")
        run_id = uuid.uuid4().hex
        db.execute("INSERT INTO runs (id,round_id,job,timeout,created) VALUES (?,?,?,?,?)",
                   (run_id, round_id, job_id, job["timeout"], now()))
        return run_id


def run_dir(root, run_id):
    folder = root / STATE / "runs" / label(run_id, "run id")
    require(not folder.parent.is_symlink() and not folder.is_symlink(),
            "Run directories cannot be symlinks")
    return folder


def receipt(run_id, status, elapsed_ms, **fields):
    return {"run_id": run_id, "status": status, "elapsed_ms": elapsed_ms,
            "exit_code": None, "outputs": [], "logs": [], "issues": [], "finished": now(), **fields}


def settle(db, result):
    db.execute("UPDATE runs SET receipt=? WHERE id=? AND receipt IS NULL",
               (encode(result), result["run_id"]))


def persist_receipt(db, folder, result):
    # The receipt survives the gap between process exit and the database commit.
    temporary = folder / "receipt.tmp"
    with temporary.open("x", encoding="utf-8") as stream:
        stream.write(encode(result) + "\n")
        stream.flush()
        os.fsync(stream.fileno())
    temporary.replace(folder / "receipt.json")
    with transaction(db):
        settle(db, result)


def execute_job(db, root, folder, run_id, job):
    env = {key: os.environ[key] for key in ("PATH", "LANG", "LC_ALL", "LC_CTYPE", "TZ", "TMPDIR")
           if key in os.environ}
    env.update(RESEARCH_RUN_DIR=str(folder), RESEARCH_RUN_ID=run_id, PYTHONUNBUFFERED="1")
    started = time.monotonic()
    status, exit_code, outputs, logs, issues = "error", None, [], [], []
    process = None
    try:
        cwd = project_path(root, job["cwd"], allow_root=True)
        for snapshot in job["inputs"]:
            check_artifact(root, snapshot)
        with (folder / "stdout.log").open("xb") as stdout, (folder / "stderr.log").open("xb") as stderr:
            process = subprocess.Popen(job["argv"], cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                                       stdout=stdout, stderr=stderr, start_new_session=True)
            try:
                with transaction(db):
                    db.execute("UPDATE runs SET child_pid=? WHERE id=?", (process.pid, run_id))
                exit_code = process.wait(timeout=max(0, job["timeout"] - (time.monotonic() - started)))
                status = "ok" if exit_code == 0 else "failed"
            except subprocess.TimeoutExpired:
                status = "timeout"
            finally:
                # A job owns its process group and cannot leave background work in it.
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                if process.returncode is None:
                    exit_code = process.wait()
    except (OSError, LoopError, sqlite3.Error) as error:
        issues.append(str(error))
    elapsed = math.ceil((time.monotonic() - started) * 1000)
    for name in ("stdout.log", "stderr.log"):
        path = folder / name
        try:
            require(inside(folder, name) == path, f"Unexpected log alias: {name}")
            logs.append(artifact(root, path, nonempty=False))
        except (OSError, LoopError) as error:
            issues.append(str(error))
            if status == "ok":
                status = "error"
    for name in job["outputs"]:
        try:
            path = inside(folder, name)
            require(path == folder / name, f"Unexpected output alias: {name}")
            outputs.append(artifact(root, path))
        except (OSError, LoopError) as error:
            issues.append(f"{name}: {error}")
            if status == "ok":
                status = "missing_output"
    for snapshot in job["inputs"]:
        try:
            check_artifact(root, snapshot)
        except (OSError, LoopError) as error:
            issues.append(str(error))
            if status == "ok":
                status = "changed_input"
    return receipt(run_id, status, elapsed, exit_code=exit_code, outputs=outputs,
                   logs=logs, issues=issues)


def worker(db, root, run_id):
    with transaction(db):
        row = one(db, "SELECT * FROM runs WHERE id=?", run_id)
        require(row and row["receipt"] is None and row["worker_pid"] is None,
                "Run is already claimed or settled")
        db.execute("UPDATE runs SET worker_pid=? WHERE id=?", (os.getpid(), run_id))
    job = job_by_id(round_by_id(db, row["round_id"]), row["job"])
    folder = run_dir(root, run_id)
    folder.mkdir(mode=0o700)
    result = execute_job(db, root, folder, run_id, job)
    persist_receipt(db, folder, result)
    return result


def run_job(db, root, round_id, job_id):
    require(os.name == "posix", "Managed run requires POSIX process groups; record evidence instead")
    run_id = reserve(db, root, round_id, job_id)
    try:
        # This worker runs one authorized job, not additional rounds or a daemon.
        process = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "--project",
                                    str(root), "_worker", run_id], cwd=root, stdin=subprocess.DEVNULL,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                   start_new_session=True)
    except OSError as error:
        result = receipt(run_id, "launch_error", 0, issues=[str(error)])
        with transaction(db):
            settle(db, result)
        return result
    try:
        process.wait()
    except KeyboardInterrupt:
        return {"run_id": run_id, "status": "wait_interrupted", "next": "resume"}
    row = one(db, "SELECT receipt FROM runs WHERE id=?", run_id)
    if row and row["receipt"]:
        return decode(row["receipt"])
    return {"run_id": run_id, "status": "unconfirmed", "next": "resume"}


def alive(pid):
    if not pid or os.name != "posix":
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def run_state(run):
    if run["receipt"] is not None:
        return run["receipt"]["status"]
    if alive(run["worker_pid"]) or alive(run["child_pid"]):
        return "process_present"
    return "unconfirmed"


def resume(db, root, abandon=None, reason=None):
    recovered = []
    with transaction(db):
        for run in runs_for(db):
            if run["receipt"] is not None:
                continue
            path = inside(run_dir(root, run["id"]), "receipt.json")
            if not path.is_file():
                continue
            result = decode(path.read_text(encoding="utf-8"))
            shape(result, ("run_id", "status", "elapsed_ms", "exit_code", "outputs", "logs", "issues",
                           "finished"))
            require(result["run_id"] == run["id"], f"Receipt identity mismatch: {path}")
            require(type(result["elapsed_ms"]) is int and result["elapsed_ms"] >= 0,
                    "Invalid receipt elapsed time")
            require(result["status"] in ("ok", "timeout", "failed", "error",
                                         "missing_output", "changed_input"),
                    f"Invalid durable receipt: {path}")
            text(result["finished"], "receipt finished")
            strings(result["issues"], "receipt issues")
            require(result["exit_code"] is None or type(result["exit_code"]) is int,
                    "Invalid receipt exit code")
            job = job_by_id(round_by_id(db, run["round_id"]), run["job"])
            prefix = f"{STATE}/runs/{run['id']}/"
            paths = {prefix + name for name in job["outputs"]}
            for key, allowed in (("outputs", paths),
                                 ("logs", {prefix + "stdout.log", prefix + "stderr.log"})):
                for item in array(result[key], f"receipt {key}"):
                    shape(item, ("path", "bytes", "sha256"))
                    require(text(item["path"], "receipt path") in allowed and
                            type(item["bytes"]) is int and item["bytes"] >= (1 if key == "outputs" else 0)
                            and re.fullmatch(r"[0-9a-f]{64}", text(item["sha256"], "receipt hash")),
                            f"Invalid artifact in durable receipt: {path}")
            if result["status"] == "ok":
                require(type(result["exit_code"]) is int and result["exit_code"] == 0 and
                        {item["path"] for item in result["outputs"]} == paths and
                        {item["path"] for item in result["logs"]} ==
                        {prefix + "stdout.log", prefix + "stderr.log"},
                        f"Successful receipt does not match the frozen job: {path}")
            settle(db, result)
            recovered.append(run["id"])
        if abandon is not None:
            row = unpack(one(db, "SELECT * FROM runs WHERE id=?", abandon), "receipt")
            require(row and row["receipt"] is None and run_state(row) == "unconfirmed",
                    "Only an unconfirmed run with no observed live process can be abandoned")
            note = text(reason, "reason (what confirms the old process stopped)")
            settle(db, receipt(row["id"], "abandoned", row["timeout"] * 1000, issues=[note]))
    return {"recovered": recovered, **status(db)}


def record(db, root, round_id, spec):
    shape(spec, ("id", "source", "locator", "observation", "files"))
    key = f"record:{round_id}:{label(spec.pop('id'), 'record id')}"
    for field in ("source", "locator", "observation"):
        text(spec[field], field)
    files = [artifact(root, project_path(root, path)) for path in strings(spec["files"], "files", 1)]
    require(len({f["path"] for f in files}) == len(files), "Duplicate evidence path")
    spec["files"] = files
    with transaction(db):
        require_open(db, round_id)
        check_reserved_holdouts(db, files)
        db.execute("INSERT INTO records VALUES (?,?,?,?)", (key, round_id, encode(spec), now()))
    return {"id": key, "evidence": spec}


def verify_evidence(db, root, round_id, ids, valid=False):
    paths = {}
    for key in ids:
        run = unpack(one(db, "SELECT * FROM runs WHERE id=? AND round_id=?", key, round_id), "receipt")
        if run:
            result = run["receipt"]
            require(result is not None, f"Run not settled: {key}")
            require(not valid or result["status"] == "ok", f"Run did not produce valid evidence: {key}")
            if valid:
                require(result["outputs"], f"Run lacks raw outputs: {key}")
                paths[key] = {item["path"] for item in result["outputs"]}
                for item in result["outputs"] + result["logs"]:
                    check_artifact(root, item)
            continue
        note = unpack(one(db, "SELECT * FROM records WHERE id=? AND round_id=?", key, round_id),
                      "evidence")
        require(note is not None, f"Evidence does not belong to round {round_id}: {key}")
        if valid:
            paths[key] = {item["path"] for item in note["evidence"]["files"]}
            for item in note["evidence"]["files"]:
                check_artifact(root, item)
    return paths


def validate_insight(db, round_id, spec, paths):
    """Keep revisions in the original review JSON so schema-1 ledgers stay readable."""
    insight = shape(spec["insight"], ("topic", "claim", "state", "challenge", "next_check"),
                    ("revises", "corroboration"))
    topic = label(insight["topic"], "topic")
    for field in ("claim", "challenge", "next_check"):
        text(insight[field], field)
    states = {
        "supported": ("tentative", "corroborated"),
        "refuted": ("refuted",),
        "inconclusive": ("open", "conflicting"),
    }
    require(insight["state"] in states.get(spec["finding"], ()),
            "Insight state must match a valid finding")
    if insight["state"] == "corroborated":
        require("corroboration" in insight, "A corroborated claim requires corroboration sources")
        sources = shape(insight["corroboration"], ("primary", "check", "independence"))
        primary = text(sources["primary"], "primary")
        check = text(sources["check"], "check")
        text(sources["independence"], "independence")
        require(primary in paths and check in paths and primary != check,
                "Use two different evidence IDs cited in this review")
        require(paths[primary] - paths[check] and paths[check] - paths[primary],
                "Each source needs a distinct file beyond shared materials")
    else:
        require("corroboration" not in insight, "Only corroborated claims use corroboration")
    if "revises" in insight:
        earlier = integer(insight["revises"], "revises", 1)
        previous = review_by_id(db, earlier)
        require(earlier < round_id and previous and previous.get("insight", {}).get("topic") == topic,
                "Revisions must point to an earlier insight on the same topic")


def review(db, root, round_id, spec):
    shape(spec, ("validity", "finding", "evidence", "observations", "reason", "limitations"),
          ("insight", "discovery", "measurement"))
    validity = spec["validity"]
    require(validity in ("valid", "invalid", "insufficient"), "Invalid validity verdict")
    findings = ("supported", "refuted", "inconclusive") if validity == "valid" else ("not_evaluated",)
    require(spec["finding"] in findings, "Finding must match the experiment validity")
    strings(spec["evidence"], "evidence", 1 if validity == "valid" else 0)
    strings(spec["observations"], "observations", 1)
    text(spec["reason"], "reason")
    text(spec["limitations"], "limitations")
    with transaction(db):
        row = require_open(db, round_id)
        runs = runs_for(db, round_id)
        require(all(run["receipt"] is not None for run in runs), "Settle earlier runs before review")
        if validity == "valid":
            successful = {run["job"]: run["id"] for run in runs if run["receipt"]["status"] == "ok"}
            require(all(successful.get(job["id"]) in spec["evidence"] for job in row["spec"]["jobs"]),
                    "Valid review must cite every frozen job with successful raw outputs")
        paths = verify_evidence(db, root, round_id, spec["evidence"], valid=validity == "valid")
        forecast = row["spec"].get("forecast")
        if "measurement" in spec:
            require(forecast and validity == "valid", "A measurement needs a valid frozen forecast")
            measured = shape(spec["measurement"], ("evidence", "file", "key"))
            source = text(measured["evidence"], "evidence")
            name = text(measured["file"], "file")
            key = text(measured["key"], "key")
            require(name in paths.get(source, set()) and key == forecast["metric"],
                    "Measurement must match the reviewed source and frozen metric")
            data = read_spec(inside(root, name))
            require(isinstance(data, dict) and data.get("condition") == forecast["condition"],
                    "Measurement does not match frozen condition")
            value = number(data.get(key), key)
            measured.update(value=value, hit=forecast["low"] <= value <= forecast["high"])
        elif forecast and validity == "valid":
            raise LoopError("Missing measurement for frozen forecast")
        if "discovery" in spec:
            require(validity == "valid", "A discovery requires valid evidence")
            item = shape(spec["discovery"], ("question", "ask", "impact", "next_check", "state"),
                         ("reopen", "experience", "tool"))
            label(item["question"], "question")
            for key in ("ask", "impact", "next_check"):
                text(item[key], key)
            require(item["state"] in ("open", "parked", "closed"), "Invalid question state")
            if item["state"] == "parked" or "reopen" in item:
                text(item.get("reopen"), "reopen")
            if "experience" in item:
                rule = shape(item["experience"], ("when", "action", "except", "recheck"))
                for key, value in rule.items():
                    text(value, key)
            if "tool" in item:
                tool = shape(item["tool"], ("path", "test", "contract"))
                for key in ("path", "test"):
                    require(text(tool[key], key) in set().union(*paths.values()),
                            "Tool and test evidence must be cited files")
                text(tool["contract"], "contract")
        if "insight" in spec:
            validate_insight(db, round_id, spec, paths)
        db.execute("INSERT INTO reviews VALUES (?,?,?)", (round_id, encode(spec), now()))
    return {"round": round_id, "review": spec}


def advance(db, root, round_id, spec):
    shape(spec, ("action", "evidence", "changed", "why"),
          ("round", "stop_reason", "success_evidence", "branch_from"))
    action = spec["action"]
    require(action in ("expand", "control", "pivot", "repair", "stop"), "Invalid next action")
    text(spec["changed"], "changed")
    text(spec["why"], "why")
    links = strings(spec["evidence"], "evidence")
    with transaction(db):
        row = round_by_id(db, round_id)
        outcome = review_by_id(db, round_id)
        require(row == latest_round(db) and outcome and decision_by_id(db, round_id) is None,
                "Advance only the latest reviewed round, once")
        if row["spec"].get("strategy_trial"):
            require(one(db, "SELECT round_id FROM assessments WHERE round_id=?", round_id),
                    "Assess the strategy trial before advancing")
        require(set(links) <= set(outcome["evidence"]), "Decision may only cite reviewed evidence")
        integrity_error = None
        if outcome["validity"] == "valid":
            # Citations can be selective, but a paired verdict depends on both arms.
            try:
                verify_evidence(db, root, round_id, outcome["evidence"], valid=True)
            except (LoopError, OSError) as error:
                stopping = action == "stop" and spec.get("stop_reason") != "achieved"
                if links or (action != "repair" and not stopping):
                    raise LoopError(f"{error}. Restore evidence or repair/stop without citations.") from error
                integrity_error = str(error)
            else:
                require(links, "Decision after a valid round must cite its evidence")
        branch = spec.get("branch_from")
        if branch is not None:
            integer(branch, "branch_from", 1)
            require(action != "stop" and branch < round_id and review_by_id(db, branch),
                    "Branch must point to an older reviewed round")
        following = None
        if action == "stop":
            require("round" not in spec and spec.get("stop_reason") in
                    ("achieved", "budget_exhausted", "no_information_gain", "authorization_required",
                     "user_stop"), "Stop requires a recognized reason and no successor round")
            if spec["stop_reason"] == "achieved":
                require(outcome["validity"] == "valid", "Achievement requires valid evidence")
                text(spec.get("success_evidence"), "success_evidence")
            if spec["stop_reason"] == "budget_exhausted":
                require(exhausted(budget_status(db)), "No hard project limit has been reached")
        else:
            require("stop_reason" not in spec and "success_evidence" not in spec,
                    "Stop fields are only valid when stopping")
            require(outcome["validity"] == "valid" or action in ("repair", "control", "pivot"),
                    "Invalid or insufficient evidence cannot justify expanding validation")
            following = normalize_round(db, root, spec.get("round"), round_id)
        decision = {key: value for key, value in spec.items() if key != "round"}
        if integrity_error:
            decision["integrity_error"] = integrity_error
        db.execute("INSERT INTO decisions VALUES (?,?,?)", (round_id, encode(decision), now()))
        if following is not None:
            following = insert_round(db, following, round_id)
        return {"decision": decision, "next_round": following}


def strategy_metric(spec, primary=False):
    threshold = "min_gain" if primary else "max_loss"
    shape(spec, ("name", "direction", threshold), () if primary else ("bound",))
    label(spec["name"], "metric name")
    require(spec["direction"] in ("higher", "lower"), "Metric direction must be higher or lower")
    value = number(spec[threshold], threshold)
    require(value > 0 if primary else value >= 0, f"Invalid {threshold}")
    if "bound" in spec:
        number(spec["bound"], "bound")
    return spec["name"]


def propose_strategy(db, root, spec):
    shape(spec, ("id", "change", "expected", "falsifier", "development", "holdout",
                 "holdout_reason", "tasks", "primary", "guards"), ("scope",))
    if "scope" in spec:
        for key, value in shape(spec["scope"], ("when", "except", "recheck")).items():
            text(value, key)
    candidate = label(spec.pop("id"), "strategy id")
    for key in ("change", "expected", "falsifier", "holdout_reason"):
        text(spec[key], key)
    for task in strings(spec["tasks"], "tasks", 1):
        label(task, "task id")
    metrics = [strategy_metric(spec["primary"], primary=True)]
    metrics.extend(strategy_metric(item) for item in array(spec["guards"], "guards", 1))
    require(len(metrics) == len(set(metrics)), "Metric names must be unique")
    for key in ("development", "holdout"):
        items = [artifact(root, project_path(root, p)) for p in strings(spec[key], key, 1)]
        require(len({p["path"] for p in items}) == len(items), f"Duplicate {key} file")
        spec[key] = items
    with transaction(db):
        check_reserved_holdouts(db, spec["development"])
        known = list(spec["development"])
        for old in db.execute("SELECT spec FROM strategies WHERE parent IS NOT NULL"):
            earlier = decode(old[0])
            known.extend(earlier["holdout"])
            known.extend(earlier["development"])
        for row in db.execute("SELECT spec FROM rounds"):
            for job in decode(row[0])["jobs"]:
                known.extend(job["inputs"])
        for row in db.execute("SELECT evidence FROM records"):
            known.extend(decode(row[0])["files"])
        for run in runs_for(db):
            if run["receipt"] is not None:
                known.extend(run["receipt"]["outputs"] + run["receipt"]["logs"])
        paths = {item["path"] for item in known}
        hashes = {item["sha256"] for item in known}
        require(len({p["sha256"] for p in spec["holdout"]}) == len(spec["holdout"]),
                "Holdout contains duplicate file contents")
        require(not any(p["path"] in paths or p["sha256"] in hashes for p in spec["holdout"]),
                "Holdout overlaps registered development material or a previous holdout")
        incumbent = active_strategy(db)["id"]
        db.execute("INSERT INTO strategies VALUES (?,?,?,?)",
                   (candidate, incumbent, encode(spec), now()))
    return strategy_by_id(db, candidate)


def validate_trial_jobs(root, strategy, jobs):
    pair = {job["id"]: job for job in jobs}
    require(set(pair) == {"incumbent", "candidate"}, "A strategy trial needs exactly two arms")
    a, b = pair["incumbent"], pair["candidate"]
    require(a["argv"] != b["argv"], "Trial arms must identify different strategy versions")
    require(a["timeout"] == b["timeout"] and a["cwd"] == b["cwd"] and
            sorted(a["inputs"], key=lambda item: item["path"]) ==
            sorted(b["inputs"], key=lambda item: item["path"]),
            "Trial arms must share time caps, working directory and input snapshots")
    require(all("metrics.json" in job["outputs"] for job in jobs),
            "Both trial arms must declare metrics.json")
    for item in strategy["spec"]["holdout"]:
        check_artifact(root, item)
        require(item in a["inputs"], "Both arms must freeze the registered holdout files")


def read_metrics(root, run, trial):
    output = next((item for item in run["receipt"]["outputs"]
                   if item["path"] == f"{STATE}/runs/{run['id']}/metrics.json"), None)
    require(output is not None, f"{run['job']} lacks metrics.json")
    check_artifact(root, output)
    require(output["bytes"] <= 2_000_000, f"{run['job']} metrics manifest is too large")
    data = decode(inside(root, output["path"]).read_text(encoding="utf-8"))
    shape(data, ("tasks",))
    task_ids = trial["tasks"]
    shape(data["tasks"], task_ids)
    names = [trial["primary"]["name"]] + [item["name"] for item in trial["guards"]]
    for task, values in data["tasks"].items():
        shape(values, names)
        for name in names:
            number(values[name], f"{task}.{name}")
    return data["tasks"]


def compare_strategies(trial, a, b):
    results = {}
    for spec in [trial["primary"], *trial["guards"]]:
        name = spec["name"]
        # Compare declared decimal values exactly, including guard thresholds at equality.
        left = [Fraction(str(a[task][name])) for task in trial["tasks"]]
        right = [Fraction(str(b[task][name])) for task in trial["tasks"]]
        count = len(left)
        incumbent, candidate = sum(left) / count, sum(right) / count
        direction = 1 if spec["direction"] == "higher" else -1
        gain = direction * (candidate - incumbent)
        threshold = (Fraction(str(spec["min_gain"])) if "min_gain" in spec else
                     -Fraction(str(spec["max_loss"])))
        failed_tasks = []
        if "max_loss" in spec:
            bound = Fraction(str(spec["bound"])) if "bound" in spec else None
            failed_tasks = [
                task for task, before, after in zip(trial["tasks"], left, right)
                if direction * (after - before) < threshold or
                (bound is not None and direction * (after - bound) < 0)
            ]
            passed = not failed_tasks
        else:
            passed = gain >= threshold
        results[name] = {"incumbent": float(incumbent), "candidate": float(candidate),
                         "gain": float(gain), "required_gain": float(threshold), "passed": passed,
                         "failed_tasks": failed_tasks}
    return results


def assess_strategy(db, root, round_id):
    with transaction(db):
        row = round_by_id(db, round_id)
        version = row["spec"].get("strategy_trial")
        outcome = review_by_id(db, round_id)
        require(row == latest_round(db) and version and outcome and
                decision_by_id(db, round_id) is None, "Assess the latest reviewed trial before next")
        require(one(db, "SELECT round_id FROM assessments WHERE round_id=?", round_id) is None,
                "Trial already assessed")
        strategy = strategy_by_id(db, version)
        require(active_strategy(db)["id"] == strategy["parent"], "Trial incumbent changed")
        trial = strategy["spec"]
        result = {"strategy": version, "incumbent": strategy["parent"], "status": "insufficient",
                  "reason": "Trial review does not establish conclusive, valid evidence.",
                  "metrics": {}, "tasks": trial["tasks"], "evidence": outcome["evidence"]}
        if outcome["validity"] == "valid" and outcome["finding"] != "inconclusive":
            pair = {run["job"]: run for run in runs_for(db, round_id)}
            try:
                verify_evidence(db, root, round_id, outcome["evidence"], valid=True)
                a = read_metrics(root, pair["incumbent"], trial)
                b = read_metrics(root, pair["candidate"], trial)
            except (LoopError, OSError, ValueError) as error:
                result["reason"] = str(error)
            else:
                result["metrics"] = compare_strategies(trial, a, b)
                meets = all(item["passed"] for item in result["metrics"].values())
                if meets and outcome["finding"] == "supported":
                    result["status"] = "passed"
                    result["reason"] = "Frozen improvement and guard thresholds passed."
                else:
                    result["status"] = "rejected"
                    result["reason"] = ("The frozen improvement or quality threshold was missed."
                                        if not meets else "The evidence review did not support adoption.")
        db.execute("INSERT INTO assessments VALUES (?,?,?,?)",
                   (round_id, version, encode(result), now()))
        if result["status"] == "passed":
            db.execute("INSERT INTO activations (strategy,reason,created) VALUES (?,?,?)",
                       (version, f"Passed frozen comparison in round {round_id}", now()))
        return result


def verify_strategy(db, root, version):
    if version == "base":
        return
    trial = one(db, "SELECT round_id FROM assessments WHERE strategy=?", version)
    require(trial, "Strategy has no recorded trial")
    outcome = review_by_id(db, trial["round_id"])
    try:
        verify_evidence(db, root, trial["round_id"], outcome["evidence"], valid=True)
    except (LoopError, OSError) as error:
        raise LoopError(f"{error}. Restore the trial or roll back to a verified strategy.") from error


def rollback_strategy(db, root, version, reason):
    label(version, "strategy id")
    text(reason, "rollback reason")
    with transaction(db):
        last = latest_round(db)
        require(last is None or review_by_id(db, last["id"]), "Finish the open round before rollback")
        if last and last["spec"].get("strategy_trial"):
            require(one(db, "SELECT round_id FROM assessments WHERE round_id=?", last["id"]),
                    "Finish the trial assessment before rollback")
        require(active_strategy(db)["id"] != version, "That version is already active")
        require(one(db, "SELECT id FROM activations WHERE strategy=?", version),
                "Rollback requires a previously active strategy version")
        verify_strategy(db, root, version)
        db.execute("INSERT INTO activations (strategy,reason,created) VALUES (?,?,?)",
                   (version, f"Rollback: {reason}", now()))
        return {"active_strategy": active_strategy(db)}


def round_details(db, row):
    round_id = row["id"]
    runs = [{**run, "status": run_state(run)} for run in runs_for(db, round_id)]
    notes = db.execute("SELECT * FROM records WHERE round_id=? ORDER BY rowid", (round_id,))
    trial = unpack(one(db, "SELECT * FROM assessments WHERE round_id=?", round_id), "outcome")
    started = {run["job"] for run in runs}
    return {**row, "runs": runs, "not_started": [job["id"] for job in row["spec"]["jobs"]
                                               if job["id"] not in started],
            "records": [unpack(note, "evidence") for note in notes],
            "review": review_by_id(db, round_id), "decision": decision_by_id(db, round_id),
            "assessment": trial}


def status(db, round_id=None):
    last = latest_round(db)
    budget = budget_status(db)
    state = "awaiting_plan"
    if last:
        last = round_details(db, last)
        verdict = last["decision"]
        if verdict and verdict["action"] == "stop":
            state = "stopped"
        elif any(run["receipt"] is None for run in last["runs"]):
            state = "awaiting_receipt"
        elif last["review"] is None:
            state = "ready_for_evidence_or_review"
        elif last["spec"].get("strategy_trial") and last["assessment"] is None:
            state = "awaiting_strategy_assessment"
        else:
            state = "awaiting_decision"
    data = {"status": state, "contract": contract(db), "budget": budget, "latest": last,
            "active_strategy": active_strategy(db)}
    if round_id is not None:
        data["round"] = last if last and last["id"] == round_id else round_details(
            db, round_by_id(db, round_id))
    return data


def brief(db, root, limit, topic=None):
    """Summarize the most recent matching rounds without maintaining a separate memory store."""
    integer(limit, "limit", 1)
    if topic is not None:
        label(topic, "topic")
    overview = status(db)
    last = overview["latest"]
    history = []
    for row in db.execute("""SELECT r.id, r.spec, v.review, d.decision FROM rounds r
            JOIN reviews v ON r.id=v.round_id LEFT JOIN decisions d ON r.id=d.round_id
            ORDER BY r.id DESC"""):
        review_data = decode(row["review"])
        insight = review_data.get("insight")
        if topic and (not insight or insight["topic"] != topic):
            continue
        decision = decode(row["decision"]) if row["decision"] else {}
        entry = {"round": row["id"], "goal": decode(row["spec"])["goal"],
                 "validity": review_data["validity"], "finding": review_data["finding"],
                 "evidence": review_data["evidence"], "limitations": review_data["limitations"],
                 "reason": review_data["reason"], "insight": insight,
                 "action": decision.get("action"), "changed": decision.get("changed"),
                 "integrity": "not_evaluated"}
        if insight and insight["state"] == "corroborated" and "corroboration" not in insight:
            entry["warning"] = "Legacy claim lacks explicit corroboration sources. Recheck before use."
        if decision.get("integrity_error"):
            entry.update(integrity="compromised", error=decision["integrity_error"])
        elif review_data["validity"] == "valid":
            try:
                verify_evidence(db, root, row["id"], review_data["evidence"], valid=True)
            except (LoopError, OSError) as error:
                entry.update(integrity="compromised", error=str(error))
            else:
                entry["integrity"] = "verified"
        history.append(entry)
        if len(history) == limit:
            break
    strategy = overview["active_strategy"]
    return {"status": overview["status"], "contract": overview["contract"],
            "remaining": overview["budget"]["remaining"],
            "strategy": {"id": strategy["id"], "change": strategy["spec"]["change"]},
            "current": {"round": last["id"], "goal": last["spec"]["goal"],
                        "basis": last["spec"]["basis"], "decision": last["decision"]} if last else None,
            "history": history}


def frontier(db, root):
    """Rebuild the current questions from verified reviews. Never revive an older revision."""
    history = brief(db, root, 1_000_000_000)
    strategy = active_strategy(db)
    result = {k: history[k] for k in ("status", "remaining", "current", "strategy")}
    result["strategy"]["scope"] = strategy["spec"].get("scope")
    result.update(open=[], parked=[], closed=[], flagged=[], experience=[])
    seen = set()
    for entry in history["history"]:
        n = entry["round"]
        review_data = review_by_id(db, n)
        item = review_data.get("discovery")
        insight = entry.get("insight")
        if not item and insight:
            item = {"question": insight["topic"], "ask": insight["next_check"],
                    "state": "open", "legacy": True}
        if not item or item["question"] in seen:
            continue
        seen.add(item["question"])
        if entry["integrity"] != "verified" or "warning" in entry:
            result["flagged"].append({"question": item["question"], "round": n,
                                      "reason": entry.get("error") or entry.get("warning")})
            continue
        origin = round_by_id(db, n)["spec"]
        source = {k: entry[k] for k in ("round", "evidence", "changed", "limitations", "action")}
        result[item["state"]].append({**item, **source, "from_question": origin.get("question"),
                                      "measurement": review_data.get("measurement")})
        if "experience" in item or "tool" in item:
            result["experience"].append({**source, "question": item["question"],
                                         "candidate": item.get("experience"), "tool": item.get("tool")})
    return result


def report(db):
    overview = status(db)
    goal = overview["contract"]
    lines = ["# Research loop report", "", f"**Overall goal:** {goal['goal']}",
             f"**Success:** {goal['success']}", f"**Scope:** {goal['scope']}",
             f"**Status:** {overview['status']}",
             f"**Active strategy:** {overview['active_strategy']['id']}",
             f"**Budget (limits, actual use, reservations and remainder):** `{encode(overview['budget'])}`"]
    for entry in db.execute("SELECT * FROM rounds ORDER BY id"):
        row = round_details(db, unpack(entry, "spec"))
        spec = row["spec"]
        lines.extend(["", f"## Round {row['id']}: {spec['goal']}",
                      f"- Parent: {row['parent']}; strategy: {row['strategy']}; frozen: {row['created']}",
                      f"- Alternatives: {' / '.join(spec['hypotheses'])}",
                      f"- Prediction: {spec['prediction']}", f"- Comparison: {spec['comparison']}",
                      f"- Acceptance: {spec['acceptance']}"])
        lines.append(f"- Basis: {spec['basis']}")
        for key in ("question", "forecast"):
            if key in spec:
                lines.append(f"- {key}: `{encode(spec[key])}`")
        if spec.get("repeat_reason"):
            lines.append(f"- Repeat rationale: {spec['repeat_reason']}")
        if row["not_started"]:
            lines.append(f"- Not run: {', '.join(row['not_started'])}")
        for run in row["runs"]:
            evidence = run["receipt"]
            lines.append(f"- Run `{run['id']}` ({run['job']}): {run['status']}")
            job = job_by_id(row, run["job"])
            lines.append(f"  - Frozen argv: `{encode(job['argv'])}`; cwd: `{job['cwd']}`; "
                         f"timeout: {job['timeout']} s; inputs: `{encode(job['inputs'])}`")
            if evidence is not None:
                artifacts = evidence["outputs"] + evidence["logs"]
                lines.append(f"  - Exit: {evidence['exit_code']}; elapsed: {evidence['elapsed_ms']} ms")
                for item in artifacts:
                    lines.append(f"  - `{item['path']}` ({item['bytes']} bytes; SHA-256 `{item['sha256']}`)")
                for issue in evidence["issues"]:
                    lines.append(f"  - Issue: {issue}")
        for record_item in row["records"]:
            note = record_item["evidence"]
            lines.append(f"- Evidence `{record_item['id']}`: {note['source']} ({note['locator']})")
            lines.append(f"  - Observation: {note['observation']}")
            for item in note["files"]:
                lines.append(f"  - `{item['path']}` ({item['bytes']} bytes; SHA-256 `{item['sha256']}`)")
        review_item = row["review"]
        if review_item:
            lines.append(f"- Review: {review_item['validity']} / {review_item['finding']}")
            lines.append(f"  - Evidence: `{encode(review_item['evidence'])}`")
            for observation in review_item["observations"]:
                lines.append(f"  - Observation: {observation}")
            lines.append(f"  - Interpretation: {review_item['reason']}")
            lines.append(f"  - Limitations: {review_item['limitations']}")
            for key in ("measurement", "discovery"):
                if key in review_item:
                    lines.append(f"  - {key}: `{encode(review_item[key])}`")
            if "insight" in review_item:
                insight = review_item["insight"]
                lines.append(f"  - {insight['topic']} ({insight['state']}): {insight['claim']}")
                lines.append(f"  - Challenge: {insight['challenge']}")
                lines.append(f"  - Next check: {insight['next_check']}")
                if insight["state"] == "corroborated":
                    sources = insight.get("corroboration")
                    if sources:
                        lines.append(f"  - Cross-check: {sources['primary']} / {sources['check']}"
                                     f" — {sources['independence']}")
                    else:
                        lines.append("  - Legacy claim lacks explicit corroboration sources.")
                if "revises" in insight:
                    lines.append(f"  - Revises round {insight['revises']}")
        if row["assessment"]:
            outcome = row["assessment"]["outcome"]
            lines.append(f"- Strategy trial: {outcome['status']}; {outcome['reason']}")
            lines.append(f"  - Paired comparison: `{encode(outcome['metrics'])}`")
        decision = row["decision"]
        if decision:
            lines.append(f"- Decision: {decision['action']}; evidence: `{encode(decision['evidence'])}`")
            lines.append(f"  - Changed judgment: {decision['changed']}")
            lines.append(f"  - Rationale: {decision['why']}")
            if decision.get("integrity_error"):
                lines.append(f"  - Evidence unavailable at decision: {decision['integrity_error']}")
            if decision.get("branch_from"):
                lines.append(f"  - Reopened older round: {decision['branch_from']}")
            if decision.get("stop_reason"):
                lines.append(f"  - Stop reason: {decision['stop_reason']}")
            if decision.get("success_evidence"):
                lines.append(f"  - Overall success evidence: {decision['success_evidence']}")
    lines.extend(["", "## Strategy history"])
    for item in db.execute("SELECT * FROM strategies ORDER BY rowid"):
        strategy = unpack(item, "spec")
        lines.append(f"- `{strategy['id']}` from `{strategy['parent']}`: {strategy['spec']['change']}")
    for item in db.execute("SELECT * FROM activations ORDER BY id"):
        lines.append(f"- {item['created']}: `{item['strategy']}` active ({item['reason']})")
    return "\n".join(lines) + "\n"


def cli():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, default=Path.cwd(), help="Existing project directory")
    subs = parser.add_subparsers(dest="cmd", required=True)

    def spec_command(name, help_text, round_arg=False):
        sub = subs.add_parser(name, help=help_text)
        if round_arg:
            sub.add_argument("round", type=int)
        sub.add_argument("spec", help="JSON file or - for standard input")

    spec_command("init", "Freeze the project goal, authorization and budget")
    spec_command("plan", "Freeze the first round")
    spec_command("record", "Register traceable evidence from a local file", round_arg=True)
    spec_command("review", "Record experiment validity and its scientific finding", round_arg=True)
    spec_command("next", "Record the decision and freeze a successor or stop", round_arg=True)
    subs.add_parser("report", help="Print a read-only Markdown report")
    subs.add_parser("frontier", help="Recheck open questions, parked routes and experience")
    summary = subs.add_parser("brief", help="Recheck and summarize recent reviewed rounds")
    summary.add_argument("--limit", type=int, default=5)
    summary.add_argument("--topic", help="Filter the history by insight topic")
    subs.add_parser("status", help="Show current state and optional historical round").add_argument(
        "--round", type=int)
    run_parser = subs.add_parser("run", help="Run a previously frozen job once")
    run_parser.add_argument("round", type=int)
    run_parser.add_argument("job")
    resume_parser = subs.add_parser("resume", help="Reconcile receipts without restarting jobs")
    resume_parser.add_argument("--abandon", metavar="RUN_ID")
    resume_parser.add_argument("--reason")
    strategy_parser = subs.add_parser("strategy", help="Compare versioned project strategies")
    actions = strategy_parser.add_subparsers(dest="action", required=True)
    actions.add_parser("propose").add_argument("spec", help="JSON file or -")
    actions.add_parser("assess").add_argument("round", type=int)
    rollback = actions.add_parser("rollback")
    rollback.add_argument("version")
    rollback.add_argument("--reason", required=True)
    internal = subs.add_parser("_worker")
    internal.add_argument("run_id")
    args = parser.parse_args()
    root = args.project.resolve()
    if args.cmd == "init":
        return init(root, read_spec(args.spec)), 0
    readonly = args.cmd in ("status", "report", "brief", "frontier")
    db = database(root, readonly=readonly)
    try:
        if readonly:
            # Read the budget, latest round and history from one SQLite snapshot.
            db.execute("BEGIN")
        if args.cmd == "plan":
            result = plan(db, root, read_spec(args.spec))
        elif args.cmd == "run":
            result = run_job(db, root, args.round, args.job)
            return result, 0 if result["status"] == "ok" else 1
        elif args.cmd == "_worker":
            worker(db, root, args.run_id)
            return None, 0
        elif args.cmd == "record":
            result = record(db, root, args.round, read_spec(args.spec))
        elif args.cmd == "review":
            result = review(db, root, args.round, read_spec(args.spec))
        elif args.cmd == "next":
            result = advance(db, root, args.round, read_spec(args.spec))
        elif args.cmd == "status":
            result = status(db, args.round)
        elif args.cmd == "brief":
            result = brief(db, root, args.limit, args.topic)
        elif args.cmd == "frontier":
            result = frontier(db, root)
        elif args.cmd == "resume":
            require(bool(args.abandon) == bool(args.reason), "Use --abandon and --reason together")
            result = resume(db, root, args.abandon, args.reason)
        elif args.cmd == "report":
            return report(db), 0
        elif args.action == "propose":
            result = propose_strategy(db, root, read_spec(args.spec))
        elif args.action == "assess":
            result = assess_strategy(db, root, args.round)
        else:
            result = rollback_strategy(db, root, args.version, args.reason)
        return result, 0
    finally:
        db.close()


def main():
    try:
        result, exit_code = cli()
    except (LoopError, OSError, ValueError, sqlite3.Error) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    if isinstance(result, str):
        sys.stdout.write(result)
    elif result is not None:
        print(encode(result))
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
