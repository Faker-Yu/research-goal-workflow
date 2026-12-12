"""Offline tests. No model invocation or use of private tasks."""
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "evaluations/dev"))
from broker import Session
from score import score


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
