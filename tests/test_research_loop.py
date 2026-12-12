"""Run with python3 -m unittest discover -s <skill>/tests -v."""

import csv
import json
import os
from pathlib import Path
import signal
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import unittest


CLI = Path(__file__).resolve().parents[1] / "scripts" / "research_loop.py"
POSIX = unittest.skipUnless(os.name == "posix", "Managed execution requires POSIX")

PROBE = """\
import json
import os
from pathlib import Path
import sys
import time
import zlib

out = Path(os.environ["RESEARCH_RUN_DIR"])
mode = sys.argv[1]

def save(name, value):
    (out / name).write_text(json.dumps(value), encoding="utf-8")

if mode == "compress":
    raw = b"".join(Path(name).read_bytes() for name in sys.argv[2:])
    packed = zlib.compress(raw)
    (out / "payload.zlib").write_bytes(packed)
    save("result.json", {
        "original": len(raw), "compressed": len(packed),
        "lossless": zlib.decompress(packed) == raw,
    })
elif mode == "diagnose":
    cases = json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
    arm = sys.argv[3]
    order = ("encoding", "source", "format") if arm == "incumbent" else (
        "format", "source", "encoding")
    trace, metrics = {}, {}
    for key, case in cases.items():
        checks = []
        for kind in order:
            checks.append(kind)
            if kind in case["flags"]:
                break
        trace[key] = {"checked": checks, "selected": checks[-1]}
        metrics[key] = {"checks": len(checks), "correct": int(checks[-1] == case["truth"])}
    save("trace.json", trace)
    if arm != "partial":
        save("metrics.json", {"tasks": metrics})
elif mode == "wait":
    (out / "started").write_text("started", encoding="utf-8")
    while not Path("release").exists():
        time.sleep(0.02)
    save("result.json", {"finished": True})
elif mode == "failed":
    save("result.json", {"partial": True})
    sys.exit(7)
elif mode == "timeout":
    time.sleep(30)
elif mode == "write":
    save("result.json", {"finished": True})
"""


class ResearchLoopTest(unittest.TestCase):
    def setUp(self):
        workspace = TemporaryDirectory(prefix="research-loop-test-")
        self.addCleanup(workspace.cleanup)
        self.root = Path(workspace.name).resolve()

    @property
    def command(self):
        return [sys.executable, str(CLI), "--project", str(self.root)]

    def call(self, *args, spec=None, code=0, error=None):
        argv = self.command + list(map(str, args))
        payload = json.dumps(spec) if spec is not None else None
        if payload is not None:
            argv.append("-")
        p = subprocess.run(argv, input=payload, text=True, capture_output=True, timeout=25)
        self.assertEqual(p.returncode, code, (argv, p.stdout, p.stderr))
        if error:
            self.assertIn(error, p.stderr)
        if p.stdout:
            return p.stdout if args[0] == "report" else json.loads(p.stdout)

    def project(self, name, rounds=4, runs=6, seconds=60):
        self.root = self.root.parent / self.root.name / name
        self.root.mkdir(parents=True)
        self.config = {
            "goal": "Resolve which explanation is supported in the synthetic fixture.",
            "success": "Answer the question with an intact, interpretable comparison.",
            "scope": "Only local synthetic inputs and artifacts; no network.",
            "budget": {"rounds": rounds, "runs": runs, "seconds": seconds},
        }
        self.call("init", spec=self.config)
        if runs:
            (self.root / "probe.py").write_text(PROBE, encoding="utf-8")

    def job(self, mode, *args, job_id="probe", timeout=5, inputs=(), outputs=("result.json",)):
        return {
            "id": job_id, "argv": [sys.executable, "probe.py", mode, *args],
            "inputs": ["probe.py", *inputs], "timeout": timeout, "outputs": list(outputs),
        }

    def round(self, *jobs, basis="Fixture has not been checked.", **fields):
        return {
            "goal": "Separate the two candidate explanations.", "basis": basis,
            "hypotheses": ["Condition A explains the observation.", "Condition B explains it."],
            "prediction": "A and B imply different outcomes under the frozen check.",
            "comparison": "Compare the same case under both conditions.",
            "acceptance": "Use the observed difference only if all required comparisons are valid.",
            "budget": {"runs": len(jobs), "seconds": sum(job["timeout"] for job in jobs)},
            "jobs": list(jobs), **fields,
        }

    def verdict(self, *ids, observations=("Observed the frozen check.",), validity="valid",
                finding="supported"):
        return {
            "validity": validity, "finding": finding, "evidence": list(ids),
            "observations": list(observations), "reason": "Compared observations with the protocol.",
            "limitations": "These local synthetic cases do not generalize to real data.",
        }

    def decision(self, action, *ids, changed="The evidence narrowed the alternatives.", **fields):
        return {"action": action, "evidence": list(ids), "changed": changed,
                "why": "Stop or choose the check that can resolve the remaining question.", **fields}

    def output(self, receipt, name="result.json"):
        item = next(item for item in receipt["outputs"] if Path(item["path"]).name == name)
        return json.loads((self.root / item["path"]).read_text(encoding="utf-8"))

    def test_forecast_measured_from_raw_evidence_and_frontier(self):
        self.project("frontier", runs=0, seconds=0)
        plan = self.round(question="lag", forecast=dict(condition="shift", metric="rate", low=3, high=5))
        self.call("plan", spec=plan)
        self.call("plan", spec=plan, code=2)
        data = self.root / "point.json"
        data.write_text('{"condition":"shift","rate":6}', encoding="utf-8")
        key = self.call("record", 1, spec=dict(id="m", files=[data.name], source="run",
                                               locator="row1", observation="point"))["id"]
        review = self.verdict(key, finding="refuted")
        self.call("review", 1, spec=review, code=2, error="Missing measurement")
        review["measurement"] = dict(evidence=key, file=data.name, key="wrong")
        self.call("review", 1, spec=review, code=2, error="frozen metric")
        review["measurement"]["key"] = "rate"
        review["discovery"] = dict(question="delayed", ask="Clock drift?", impact="timing",
                                   next_check="new sensor", state="parked")
        self.call("review", 1, spec=review, code=2, error="reopen")
        review["discovery"].update(reopen="sensor ready", experience={
            "when": "two clocks", "action": "sync", "except": "one clock", "recheck": "device change"})
        measurement = self.call("review", 1, spec=review)["review"]["measurement"]
        self.assertEqual((measurement["value"], measurement["hit"]), (6, False))
        front = self.call("frontier")
        self.assertEqual(front["parked"][0]["from_question"], "lag")
        self.assertEqual(front["experience"][0]["candidate"]["action"], "sync")
        self.assertIn("sensor ready", self.call("report"))
        data.write_text('{"condition":"shift","rate":3}', encoding="utf-8")
        front = self.call("frontier")
        self.assertEqual((front["parked"], front["experience"]), ([], []))
        self.assertEqual(front["flagged"][0]["question"], "delayed")

    def test_invalid_forecast_and_unverified_discovery(self):
        self.project("invalid", runs=0, seconds=0)
        self.call("plan", spec=self.round(forecast={"condition":"a", "metric":"rate", "low":9, "high":1}),
                  code=2, error="Invalid forecast")
        self.call("plan", spec=self.round())
        verdict = self.verdict(validity="invalid", finding="not_evaluated")
        self.call("review", 1, spec=dict(verdict, discovery={}), code=2, error="valid evidence")
        self.call("review", 1, spec=verdict)
        self.assertEqual(self.call("frontier")["open"], [])

    def test_simple_round_accepts_one_working_hypothesis(self):
        self.project("single-hypothesis", runs=0, seconds=0)
        plan = self.round(hypotheses=["The parser uses the wrong delimiter."])
        result = self.call("plan", spec=plan)
        self.assertEqual(result["spec"]["hypotheses"],
                         ["The parser uses the wrong delimiter."])

    @POSIX
    def test_opposite_quantitative_results_lead_to_different_second_rounds(self):
        outcomes = []
        fixtures = (("repetitive", b"temperature=20\n" * 256), ("short", bytes(range(32))))
        for name, sample in fixtures:
            self.project(name, rounds=2, runs=2)
            (self.root / "sample.bin").write_bytes(sample)
            (self.root / "second.bin").write_bytes(sample[::-1])
            first = self.round(
                self.job("compress", "sample.bin", inputs=("sample.bin",),
                         outputs=("result.json", "payload.zlib")),
                goal="Does zlib save at least 10% without changing the bytes?",
                hypotheses=["Repetition pays for the zlib envelope.", "The zlib envelope dominates."],
                comparison="Same source compared as raw bytes and complete zlib bytes.",
                acceptance="Lossless and compressed length no more than 90% of original.",
            )
            self.call("plan", spec=first)
            r1 = self.call("run", 1, "probe")
            observed = self.output(r1)
            self.assertTrue(observed["lossless"])
            delta = (observed["original"] - observed["compressed"]) / observed["original"]
            positive = delta >= 0.1
            first_id = r1["run_id"]
            statement = f"{observed['original']} -> {observed['compressed']} bytes; lossless."
            self.call("review", 1, spec=self.verdict(first_id, observations=(statement,),
                                                     finding="supported" if positive else "refuted"))
            action = "expand" if positive else "control"
            goal = ("Verify the gain on a second sample." if positive else
                    "Check whether packing two short samples amortizes the envelope.")
            args = ("second.bin",) if positive else ("sample.bin", "second.bin")
            second = self.round(
                self.job("compress", *args, inputs=args, outputs=("result.json", "payload.zlib")),
                basis=f"{first_id}: {statement}", goal=goal,
                comparison=goal, acceptance=first["acceptance"],
            )
            next_round = self.call("next", 1, spec=self.decision(
                action, first_id, changed=statement, round=second))
            self.assertEqual(next_round["next_round"]["parent"], 1)
            r2 = self.call("run", 2, "probe")
            result = self.output(r2)
            self.assertTrue(result["lossless"])
            meets = result["compressed"] * 10 <= result["original"] * 9
            self.call("review", 2, spec=self.verdict(
                r2["run_id"], observations=(f"{result['original']} -> {result['compressed']} bytes.",),
                finding="supported" if meets else "refuted"))
            self.call("next", 2, spec=self.decision(
                "stop", r2["run_id"], stop_reason="achieved",
                success_evidence=f"Measured lossless paired lengths in both cases: {statement} {result}"))
            state = self.call("status", "--round", 1)
            self.assertEqual(state["status"], "stopped")
            self.assertEqual(state["budget"]["remaining"]["runs"], 0)
            self.assertIn(first_id, self.call("report"))
            outcomes.append((state["round"]["spec"]["goal"], delta, state["round"]["decision"]["action"]))
        self.assertEqual(outcomes[0][0], outcomes[1][0])
        self.assertGreater(outcomes[0][1], 0.1)
        self.assertLess(outcomes[1][1], 0)
        self.assertEqual([outcome[2] for outcome in outcomes], ["expand", "control"])

    def test_non_model_diagnostic_can_use_only_traceable_records(self):
        self.call("status", code=2, error="No research ledger")
        self.assertFalse((self.root / ".research-loop").exists())
        self.project("csv-diagnosis", rounds=2, runs=0, seconds=0)
        settings = self.root / "import.ini"
        data = self.root / "source.csv"
        settings.write_text("delimiter=,\n", encoding="utf-8")
        data.write_text("site;reading\nnorth;12\n", encoding="utf-8")

        def record(round_id, key, file, observation):
            return self.call("record", round_id, spec={
                "id": key, "source": "Local synthetic import", "locator": f"{file.name}:1",
                "observation": observation, "files": [file.name],
            })["id"]

        self.call("plan", spec=self.round(
            goal="Check whether delimiter mismatch or encoding explains a one-column import.",
            hypotheses=["Wrong delimiter", "Invalid UTF-8"],
            comparison="Compare importer settings with the raw source header.",
            acceptance="Identify a discrepancy to test against the actual sample.",
        ))
        sep = settings.read_text(encoding="utf-8").strip().split("=")[1]
        header = data.read_text(encoding="utf-8").splitlines()[0]
        self.assertNotIn(sep, header)
        config_id = record(1, "config", settings, "Importer is configured for a comma.")
        file_id = record(1, "header", data, f"UTF-8 decoded header: {header}")
        self.call("review", 1, spec=self.verdict(config_id, file_id, finding="inconclusive"))
        following = self.round(
            basis=f"{config_id} and {file_id} show different separators.",
            goal="Change only the delimiter and inspect the decoded columns.",
            comparison="Parse the same decoded text using comma and semicolon.",
            acceptance="Semicolon alone recovers the expected header and typed field.",
        )
        self.call("next", 1, spec=self.decision("control", config_id, file_id, round=following))
        raw = data.read_text(encoding="utf-8").splitlines()
        old, fixed = [list(csv.reader(raw, delimiter=d)) for d in (sep, ";")]
        self.assertEqual(old[0], ["site;reading"])
        self.assertEqual(fixed, [["site", "reading"], ["north", "12"]])
        replay = self.root / "comparison.json"
        replay.write_text(json.dumps({"comma": old, "semicolon": fixed}), encoding="utf-8")
        replay_id = record(2, "comparison", replay, "Same UTF-8 text; semicolon alone restores columns.")
        self.call("review", 2, spec=self.verdict(replay_id))
        self.call("next", 2, spec=self.decision(
            "stop", replay_id, stop_reason="achieved",
            success_evidence="Fixing only the delimiter restores the expected header and reading."))
        state = self.call("status")
        self.assertEqual(state["status"], "stopped")
        self.assertEqual(state["budget"]["used"]["rounds"], 2)
        self.assertEqual(state["budget"]["used"]["runs"], 0)
        self.assertIn("comparison.json", self.call("report"))
        summary = self.call("brief")
        self.assertEqual(summary["current"]["decision"]["stop_reason"], "achieved")
        self.assertIsNone(summary["history"][0]["insight"])
        self.assertEqual(summary["history"][1]["evidence"], [config_id, file_id])

    def test_subset_citation_requires_intact_controls_and_is_retryable(self):
        self.project("sources", runs=0, seconds=0)
        self.call("plan", spec=self.round())
        ids = []
        for name in ("control", "sample"):
            (self.root / name).write_text(name, encoding="utf-8")
            entry = self.call("record", 1, spec={
                "id": name, "source": "fixture", "locator": name,
                "observation": name, "files": [name],
            })
            ids.append(entry["id"])
        self.call("review", 1, spec=self.verdict(*ids))
        control = self.root / "control"
        control.unlink()
        stop = self.decision("stop", ids[1], stop_reason="achieved", success_evidence="Compared both.")
        self.call("next", 1, spec=stop, code=2, error="Restore evidence")
        self.call("next", 1, spec={**stop, "evidence": []}, code=2, error="Restore evidence")
        control.write_text("control", encoding="utf-8")
        self.call("next", 1, spec=stop)
        self.assertEqual(self.call("brief")["history"][0]["integrity"], "verified")

    @POSIX
    def test_invalid_runs_and_changed_artifacts_cannot_yield_a_valid_review(self):
        cases = (
            ("missing", "missing_output", 5), ("failed", "failed", 5),
            ("timeout", "timeout", 1), ("write", "ok", 5),
        )
        for mode, expected, seconds in cases:
            with self.subTest(mode=mode):
                self.project(mode)
                self.call("plan", spec=self.round(self.job(mode, timeout=seconds)))
                result = self.call("run", 1, "probe", code=int(expected != "ok"))
                self.assertEqual(result["status"], expected)
                rid = result["run_id"]
                if mode == "failed":
                    self.assertEqual(result["exit_code"], 7)
                if mode == "write":
                    path = self.root / result["outputs"][0]["path"]
                    path.write_text("changed after the registered hash", encoding="utf-8")
                    error = "Evidence changed"
                else:
                    error = "successful raw outputs"
                self.call("review", 1, spec=self.verdict(rid), code=2, error=error)
                self.call("review", 1, spec=self.verdict(
                    rid, validity="invalid", finding="not_evaluated"))
                self.call("next", 1, spec=self.decision("expand", rid, round=self.round()), code=2,
                          error="cannot justify expanding")

    @POSIX
    def test_next_rechecks_uncited_arm_and_allows_explicit_repair(self):
        self.project("paired")
        self.call("plan", spec=self.round(self.job("write", job_id="baseline"),
                                          self.job("write", job_id="candidate")))
        baseline = self.call("run", 1, "baseline")
        candidate = self.call("run", 1, "candidate")
        candidate_id = candidate["run_id"]
        self.call("review", 1, spec=self.verdict(baseline["run_id"], candidate_id))
        path = self.root / baseline["outputs"][0]["path"]
        path.write_text("overwritten", encoding="utf-8")
        stop = self.decision("stop", candidate_id, stop_reason="achieved",
                             success_evidence="Paired comparison completed.")
        self.call("next", 1, spec=stop, code=2, error="Evidence changed")
        self.call("next", 1, spec=self.decision("expand", candidate_id, round=self.round()),
                  code=2, error="Evidence changed")
        self.assertEqual(self.call("status")["status"], "awaiting_decision")
        artifact = candidate["outputs"][0]["path"]
        use_candidate = self.round(self.job("write", artifact, inputs=(artifact,)))
        self.call("next", 1, spec=self.decision("repair", round=use_candidate),
                  code=2, error="Evidence changed")
        repaired = self.call("next", 1, spec=self.decision(
            "repair", changed="Lost the baseline.", round=self.round(basis="Rebuild comparison.")))
        self.assertIn("integrity_error", repaired["decision"])
        self.assertEqual(self.call("brief")["history"][0]["integrity"], "compromised")
        self.assertIn("Evidence unavailable", self.call("report"))

    def test_corroboration_needs_two_cited_sources_and_explanation(self):
        self.project("replication", runs=0, seconds=0)
        self.call("plan", spec=self.round())
        ids = []
        for key, name in (("first", "a"), ("duplicate", "a"), ("replica", "b")):
            (self.root / name).write_text(name, encoding="utf-8")
            entry = self.call("record", 1, spec={
                "id": key, "source": "fixture", "locator": name,
                "observation": name, "files": [name],
            })
            ids.append(entry["id"])
        first, duplicate, replica = ids
        verdict = self.verdict(*ids)
        insight = verdict["insight"] = {
            "state": "corroborated", "topic": "gain", "claim": "Gain on both sets.",
            "challenge": "Shared implementation.", "next_check": "Independent implementation.",
        }
        self.call("review", 1, spec=verdict, code=2, error="requires corroboration")
        for check, error in ((first, "different evidence"), ("unknown", "different evidence"),
                             (duplicate, "distinct file")):
            insight["corroboration"] = {"primary": first, "check": check,
                                        "independence": "Disjoint test cases."}
            self.call("review", 1, spec=verdict, code=2, error=error)
        insight["corroboration"].update(check=replica, independence=" ")
        self.call("review", 1, spec=verdict, code=2, error="independence")
        insight["corroboration"]["independence"] = "Disjoint test cases."
        self.call("review", 1, spec=verdict)
        self.assertIn("Disjoint test cases.", self.call("report"))
        self.assertEqual(self.call("brief")["history"][0]["insight"], insight)
        (self.root / "b").unlink()
        self.assertEqual(self.call("brief")["history"][0]["integrity"], "compromised")

    def test_legacy_corroboration_is_visible_with_a_warning(self):
        self.project("legacy", runs=0, seconds=0)
        self.call("plan", spec=self.round())
        (self.root / "source").write_text("original")
        key = self.call("record", 1, spec={
            "id": "past", "source": "fixture", "locator": "source",
            "observation": "original", "files": ["source"],
        })["id"]
        old = self.verdict(key)
        old["insight"] = {"topic": "legacy", "state": "corroborated", "claim": "Old claim",
                          "challenge": "Unknown provenance", "next_check": "Check sources"}
        with sqlite3.connect(self.root / ".research-loop" / "ledger.sqlite3") as db:
            db.execute("INSERT INTO reviews VALUES (1, ?, ?)", (json.dumps(old), "2026-12-12"))
        entry = self.call("brief")["history"][0]
        self.assertEqual(entry["insight"], old["insight"])
        self.assertIn("Legacy claim", entry["warning"])
        self.assertIn("Legacy claim", self.call("report"))

    def test_brief_preserves_revisions_and_flags_lost_source(self):
        self.project("memory", rounds=2, runs=0, seconds=0)
        self.assertEqual(self.call("brief")["history"], [])
        self.call("plan", spec=self.round())
        evidence_ids = []
        for n in (1, 2):
            source = self.root / f"result-{n}.txt"
            source.write_text("pass" if n == 1 else "fail", encoding="utf-8")
            key = self.call("record", n, spec={
                "id": "obs", "source": "synthetic", "locator": source.name,
                "observation": source.read_text(), "files": [source.name],
            })["id"]
            evidence_ids.append(key)
            insight = {"topic": "transfer", "claim": "The improvement transfers.",
                       "state": "tentative", "challenge": "Short examples may fail.",
                       "next_check": "Measure short examples."}
            verdict = self.verdict(key, finding="supported" if n == 1 else "refuted")
            if n == 2:
                self.call("review", n, spec={**verdict, "insight": insight}, code=2,
                          error="Insight state")
                insight.update(state="refuted", revises=1, next_check="Check length effects.")
                self.call("review", n, spec={**verdict, "insight": {**insight, "topic": "other"}},
                          code=2, error="same topic")
            self.call("review", n, spec={**verdict, "insight": insight})
            if n == 1:
                self.call("next", 1, spec=self.decision("control", key, round=self.round()))
        history = self.call("brief", "--topic", "transfer")["history"]
        self.assertEqual([row["round"] for row in history], [2, 1])
        self.assertEqual(history[0]["insight"]["revises"], 1)
        self.assertEqual(history[1]["evidence"], evidence_ids[:1])
        self.assertEqual(self.call("brief", "--topic", "other")["history"], [])
        self.assertEqual(len(self.call("brief", "--limit", 1)["history"]), 1)
        self.call("brief", "--limit", 0, code=2, error="limit")
        self.assertIn("Revises round 1", self.call("report"))
        source.unlink()
        self.assertEqual(self.call("brief")["history"][0]["integrity"], "compromised")
        self.call("next", 2, spec=self.decision("stop", stop_reason="budget_exhausted"))
        self.assertEqual(self.call("brief")["status"], "stopped")

    @POSIX
    def test_resume_does_not_restart_and_recovers_original_durable_receipt(self):
        self.project("resume")
        self.call("plan", spec=self.round(self.job("wait", timeout=15)))
        with subprocess.Popen(self.command + ["run", "1", "probe"], stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, text=True) as invocation:
            try:
                def wait_for(predicate):
                    limit = time.monotonic() + 8
                    while time.monotonic() < limit:
                        result = predicate()
                        if result:
                            return result
                        time.sleep(0.03)
                    self.fail("Timed out waiting for the test process")

                path = wait_for(lambda: next(iter(self.root.glob(".research-loop/runs/*/started")), None))
                rid = path.parent.name
                invocation.send_signal(signal.SIGINT)
                stdout, stderr = invocation.communicate(timeout=5)
                self.assertEqual(invocation.returncode, 1, stderr)
                self.assertEqual(json.loads(stdout)["run_id"], rid)
                self.assertEqual(self.call("resume")["status"], "awaiting_receipt")
                self.call("run", 1, "probe", code=2, error="Job already registered")
            finally:
                (self.root / "release").touch()
        finished = wait_for(lambda: self.call("status")["latest"]["runs"][0]["receipt"])
        self.assertEqual(finished["status"], "ok")
        self.assertEqual(self.output(finished), {"finished": True})
        # Simulate the crash window after the atomic receipt write and before its SQL update.
        with sqlite3.connect(self.root / ".research-loop" / "ledger.sqlite3") as db:
            db.execute("UPDATE runs SET receipt=NULL WHERE id=?", (rid,))
        self.assertEqual(self.call("resume")["recovered"], [rid])
        self.assertEqual(self.call("resume")["recovered"], [])
        runs = self.call("status")["latest"]["runs"]
        self.assertEqual([run["id"] for run in runs], [rid])
        self.assertEqual(runs[0]["receipt"], finished)
        self.call("review", 1, spec=self.verdict(rid))

    @POSIX
    def test_budget_freeze_repeat_gate_and_reuse(self):
        self.project("budget", rounds=3, runs=2, seconds=12)
        job = self.job("write", timeout=5)
        self.call("plan", spec=self.round(job))
        first = self.call("run", 1, "probe")
        self.call("review", 1, spec=self.verdict(first["run_id"]))
        self.call("next", 1, spec=self.decision("control", first["run_id"], round=self.round(job)),
                  code=2, error="repeats earlier conditions")
        self.assertIsNone(self.call("status")["latest"]["decision"])
        artifact = first["outputs"][0]["path"]
        followup = self.job("write", artifact, inputs=(artifact,), timeout=5)
        self.call("next", 1, spec=self.decision(
            "control", first["run_id"], round=self.round(followup, basis=f"Reuse {artifact}.")))
        second = self.call("run", 2, "probe")
        self.call("review", 2, spec=self.verdict(second["run_id"], finding="refuted"))
        self.call("next", 2, spec=self.decision("control", second["run_id"], round=self.round()),
                  code=2, error="budget exhausted")
        self.call("next", 2, spec=self.decision("stop", second["run_id"], stop_reason="budget_exhausted"))
        self.assertEqual(self.call("status")["status"], "stopped")

    @POSIX
    def test_strategy_promotion_rejection_insufficient_evidence_and_rollback(self):
        for expected in ("passed", "rejected", "insufficient"):
            with self.subTest(outcome=expected):
                self.project(expected)
                holdout = {str(i): {"flags": ["format"], "truth": "format"} for i in range(4)}
                if expected == "rejected":
                    holdout.update({
                        "0": {"flags": ["format", "encoding"], "truth": "format"},
                        "1": {"flags": ["format", "encoding"], "truth": "encoding"},
                    })
                (self.root / "development.json").write_text('{"source":"training example"}',
                                                            encoding="utf-8")
                (self.root / "holdout.json").write_text(json.dumps(holdout), encoding="utf-8")
                candidate = {
                    "id": "format-first", "change": "Check likely format problems earlier.",
                    "expected": "Fewer checks at the same diagnostic accuracy.",
                    "falsifier": "Lost accuracy on any case or insufficient average gain.",
                    "development": ["development.json"], "holdout": ["holdout.json"],
                    "holdout_reason": "Separate synthetic scenarios, not used to choose the order.",
                    "tasks": list(holdout), "primary": {"name": "checks", "direction": "lower",
                                                       "min_gain": 1},
                    "guards": [{"name": "correct", "direction": "higher", "max_loss": 0}],
                }
                self.call("strategy", "propose", spec={**candidate, "holdout": ["development.json"]},
                          code=2, error="Holdout overlaps")
                self.call("strategy", "propose", spec=candidate)
                arm = "partial" if expected == "insufficient" else "candidate"
                shared = {"inputs": ("holdout.json",), "outputs": ("metrics.json", "trace.json")}
                a = self.job("diagnose", "holdout.json", "incumbent", job_id="incumbent", **shared)
                b = self.job("diagnose", "holdout.json", arm, job_id="candidate", **shared)
                self.call("plan", spec=self.round(a), code=2, error="reserved")
                self.call("plan", spec=self.round(a, {**b, "timeout": 4}, strategy_trial="format-first"),
                          code=2, error="share time caps")
                self.call("plan", spec=self.round(a, b, strategy_trial="format-first"))
                before = self.call("run", 1, "incumbent")
                after = self.call("run", 1, "candidate", code=int(arm == "partial"))
                ids = (before["run_id"], after["run_id"])
                self.assertEqual(set(self.output(before, "trace.json")), set(holdout))
                self.assertEqual(set(self.output(after, "trace.json")), set(holdout))
                opts = {"observations": ("Compared both arms on identical local cases.",)}
                if arm == "partial":
                    opts.update(validity="insufficient", finding="not_evaluated")
                else:
                    a_metrics = self.output(before, "metrics.json")["tasks"]
                    b_metrics = self.output(after, "metrics.json")["tasks"]
                    self.assertGreaterEqual(sum(a_metrics[k]["checks"] - b_metrics[k]["checks"]
                                                for k in holdout) / len(holdout), 1)
                    opts["finding"] = "supported" if expected == "passed" else "refuted"
                self.call("review", 1, spec=self.verdict(*ids, **opts))
                verdict = self.call("strategy", "assess", 1)
                self.assertEqual(verdict["status"], expected)
                active = self.call("status")["active_strategy"]["id"]
                self.assertEqual(active, "format-first" if expected == "passed" else "base")
                if expected == "rejected":
                    guard = verdict["metrics"]["correct"]
                    self.assertEqual(guard["gain"], 0)
                    self.assertEqual(guard["failed_tasks"], ["1"])
                if expected == "passed":
                    self.call("strategy", "rollback", "base", "--reason", "Change of scope.")
                    self.call("strategy", "rollback", "format-first", "--reason", "Scope restored.")
                    path = self.root / before["outputs"][0]["path"]
                    path.write_text("changed")
                    self.call("next", 1, spec=self.decision("repair", round=self.round()),
                              code=2, error="roll back")
                    self.call("strategy", "rollback", "base", "--reason", "The scope changed.")
                    self.assertEqual(self.call("status")["active_strategy"]["id"], "base")
                    self.assertIn("Rollback:", self.call("report"))
                    self.call("strategy", "rollback", "format-first", "--reason", "Retry",
                              code=2, error="Evidence changed")
                    self.assertEqual(self.call("status")["active_strategy"]["id"], "base")
                    self.call("next", 1, spec=self.decision("repair", round=self.round()))
                    self.assertEqual(self.call("status")["latest"]["strategy"], "base")
                self.assertEqual(self.call("status")["contract"], self.config)


if __name__ == "__main__":
    unittest.main()
