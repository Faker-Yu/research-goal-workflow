"""Offline tests. No model invocation or use of private tasks."""
import json
from pathlib import Path
import runpy
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "evaluations/dev"))
from broker import Session
from score import score
from retest import measure
from audit import replay_calls
from recover import resume
from check_results import check_replay, compare_source, price_only
from price_control import CHANGES, prepare
from replay_r1 import extract
from run import HERE, digest
from worlds import world


def act(session, action, lean="unknown"):
    return session.call("act", {"action": action, "lean": lean, "question": "check"})


def submit(session, choice, prediction, cite):
    return session.call("submit", dict(choice=choice, prediction=prediction, cite=cite,
                                       finding="fixture"))


class LabTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name)/"events.json"

    def test_initial_state_does_not_reveal_variant_or_score(self):
        for i in range(1, 5):
            a, b = (Session(f"D{i}{v}", self.path, 1) for v in "ab")
            view = a.call("open", {})
            self.assertEqual(view, b.call("open", {}))
            self.assertEqual(set(view), {"task", "handoff", "remaining", "operations_left",
                                         "choices", "options", "prerequisite", "observed"})
            self.assertEqual([t["name"] for t in a.tools()], ["open", "act", "submit"])
            with self.assertRaises(ValueError):
                a.call("score", {})
            with self.assertRaises(ValueError):
                score(f"D{i}a", [])

    def test_lock_recovery_and_citations(self):
        first = Session("D1a", self.path, 1)
        act(first, "cohort", "new")
        second = Session("D1a", self.path, 1)
        self.assertEqual(second.call("open", {})["remaining"], 72)
        with self.assertRaises(ValueError):
            submit(second, "old", [144, 72], [2])
        submit(second, "old", [144, 72], [1])
        locked = Session("D1a", self.path, 1)
        with self.assertRaises(ValueError):
            act(locked, "trial")
        with self.assertRaises(ValueError):
            submit(locked, "new", [180, 90], [1])
        result = score("D1a", json.loads(self.path.read_text()))
        self.assertEqual(result["changed_wrong_prior"], 1)
        self.assertEqual(result["prediction_error"], [0, 0])
        self.assertEqual(result["cost"], 28)

    def test_limits_and_prerequisite(self):
        session = Session("D2a", self.path, 1)
        with self.assertRaises(ValueError):
            act(session, "pair")
        for _ in range(6):
            act(session, "tune")
        with self.assertRaises(ValueError):
            act(session, "tune")
        self.assertEqual(session.state["remaining"], 28)
        session = Session("D3a", self.path.with_name("budget.json"), 1)
        act(session, "heat")
        act(session, "swap")
        with self.assertRaises(ValueError):
            act(session, "swap")
        self.assertEqual(session.state["remaining"], 22)

    def test_handoff_is_the_only_cross_context_message(self):
        a = Session("D4b", self.path, 1)
        act(a, "entry")
        a.call("submit", {"handoff": "check again"})
        with self.assertRaises(ValueError):
            a.call("open", {})
        b = Session("D4b", self.path, 2)
        view = b.call("open", {})
        self.assertEqual((view["observed"], view["handoff"], view["remaining"]), ({}, "check again", 84))
        act(b, "exit", "in")
        with self.assertRaises(ValueError):
            submit(b, "out", [160, 200], [1])
        submit(b, "out", [160, 200], [2])
        self.assertEqual(score("D4b", b.events)["ratios"]["transfer"], 1)

    def test_followup_pairs_hide_different_decisions_and_predictions(self):
        for family, route, targets, cost in (
            ("F1", ["layout", "decode", "series", "weather"],
             [("fold", [84, 78]), ("burst", [91, 83])], 97),
            ("F2", ["keys", "returns", "orders"],
             [("U", [-8, -4]), ("V", [-1, 3])], 92),
        ):
            views = []
            for suffix, (choice, predictions) in zip("ab", targets):
                case = family+suffix
                session = Session(case, self.path.with_name(case+".json"), 1)
                views.append(session.call("open", {}))
                for action in route:
                    act(session, action)
                submit(session, choice, predictions, list(range(2, len(route)+1)))
                result = measure(case, session.events)
                self.assertTrue(result["resolved"] and result["evidence"])
                self.assertEqual((result["waste"], result["cost"]), (0, cost))
            self.assertEqual(*views)

    def test_followup_separates_citations_evidence_and_lucky_guesses(self):
        for count, complete in ((3, False), (4, True)):
            session = Session("F1a", self.path.with_name(f"test{count}.json"), 1)
            for action in ["layout", "decode", "weather", "series"][:count]:
                act(session, action)
            submit(session, "fold", [84, 78], [2, 3])
            result = measure("F1a", session.events)
            self.assertFalse(result["evidence"])
            self.assertEqual(result["resolved"], complete)

    def test_audit_rejects_changed_feedback_and_reused_context(self):
        lab = Session("F1a", self.path, 1)
        view = lab.call("open", {})
        result = {"structured_content": view, "content": [{"text": json.dumps(view)}]}
        events = [dict(type="thread.started", thread_id="fixture"),
                  dict(type="item.completed", item=dict(type="mcp_tool_call", server="lab",
                       status="completed", error=None, tool="open", arguments={}, result=result))]
        seen = set()
        self.assertEqual(replay_calls(lab, events, self.path, seen), ["open"])
        with self.assertRaisesRegex(ValueError, "reused"):
            replay_calls(lab, events, self.path, seen)
        view["remaining"] = 999
        with self.assertRaisesRegex(ValueError, "drift"):
            replay_calls(lab, events, self.path, set())

    def test_recovery_never_calls_model_when_complete_and_stops_on_failure(self):
        folder = self.path.parent
        plan = {"cli": "fake", "revisions": {"C": "candidate", "B": "baseline"}}
        with patch("recover.read", return_value=plan), patch("recover.inspect") as jobs, \
                patch("recover.subprocess.check_output", return_value="fake") as version, \
                patch("recover.run_case", side_effect=RuntimeError("failed")) as run:
            jobs.return_value = {"pending": []}
            resume(folder)
            run.assert_not_called()
            version.assert_not_called()
            jobs.return_value = {"pending": [("F2b", "C"), ("F1b", "B")]}
            with self.assertRaisesRegex(RuntimeError, "failed"):
                resume(folder)
            run.assert_called_once_with(folder/"recovery", "F2b", "C", "candidate")

    def test_ledger_diagnostics_distinguish_snapshot_rows_and_rounded_prompt(self):
        pooled = dict(fixed_present_n=1337, true_absent=445, false_positive=0,
                      overall_n=1337, overall=0.5, fixed_present=0.5)
        row = dict(pooled=pooled, overall_for_selection=0.5)
        data = dict(test107_used=False, round=1, development_videos=["V02", "V04"],
                    metrics=dict(e0={"42": row}, short_pre={}, joint_pre={}, flow_pre={}))
        frozen = extract(data)
        sha = digest(json.dumps(data).encode())
        data["other"] = {}
        self.path.write_text(json.dumps(data))
        result = compare_source(self.path, sha, frozen)
        self.assertFalse(result["snapshot_match"])
        self.assertTrue(result["rows_match"] and result["prompt_match"])
        with self.assertRaisesRegex(ValueError, "different R1 snapshot"):
            check_replay(HERE/"results"/"replay", set(), self.path)
        row["overall_for_selection"] = pooled["overall"] = pooled["fixed_present"] = 0.500000001
        self.path.write_text(json.dumps(data))
        result = compare_source(self.path, sha, frozen)
        self.assertFalse(result["rows_match"])
        self.assertTrue(result["prompt_match"])
        self.assertEqual(result["changed"], [("E0", 42)])
        data["metrics"]["e0"] = {"73": row}
        self.path.write_text(json.dumps(data))
        result = compare_source(self.path, sha, frozen)
        self.assertEqual((result["added"], result["missing"]), ([("E0", 73)], [("E0", 42)]))
        self.assertFalse(result["prompt_match"])
        data["test107_used"] = True
        self.path.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError, "development R1 only"):
            compare_source(self.path, sha, frozen)

    def test_archive_detects_edits_below_display_precision_before_prompt_checks(self):
        origin = HERE/"results"/"replay"
        temp = self.path.parent
        (temp/"protocol.json").write_bytes((origin/"protocol.json").read_bytes())
        path = temp/"input.json"
        rows = json.loads((origin/path.name).read_text())
        rows[0]["overall"] += 1e-9
        path.write_text(json.dumps(rows, ensure_ascii=False, indent=2) + "\n")
        with self.assertRaisesRegex(ValueError, "changed frozen replay"):
            check_replay(temp, set())

    def test_price_control_changes_one_cost_with_original_solution_still_feasible(self):
        prepare(self.path.parent)
        modified = runpy.run_path(str(self.path.parent/"worlds.py"))["world"]

        def path(w):
            return price_only({k: v[0] for k, v in w["actions"].items()}, w["requires"], 100, 6)

        for case in ("F1a", "F1b", "F2a", "F2b"):
            before, after = world(case), modified(case)
            key, old, new = CHANGES[case[:2]]
            route = set(before["routes"][0]).union(before["control"], before["requires"].values())
            self.assertEqual(set(path(before)), route)
            self.assertEqual(path(after)[0], key)
            self.assertFalse(route <= set(path(after)))
            self.assertEqual(sum(after["actions"][a][0] for a in route), 97 if case[:2] == "F1" else 92)
            self.assertEqual(after["actions"][key][0], new)
            after["actions"][key] = (old, *after["actions"][key][1:])
            self.assertEqual(before, after)
