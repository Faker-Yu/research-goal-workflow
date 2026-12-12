import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest


SCOREBOARD = Path(__file__).resolve().parents[1] / "scripts" / "scoreboard.py"


class ScoreboardTest(unittest.TestCase):
    def test_pairwise_coverage_independent_of_sparse_arm(self):
        runs = ("method,seed,error,status\nA,1,8,ok\nA,2,12,ok\nB,1,10,ok\n"
                "B,2,10,ok\nC,1,9,ok\nC,2,,failed\nD,3,5,ok\n")
        text = self.render("csv", runs, "--baseline", "A", "--status", "status", "--direction", "lower")
        self.assertIn("B | 2/2 | 0 | 2/2 | 1: +2, 2: -2 | 0 | 2.8284271 | 1/2", text)
        self.assertIn("C | 1/2 | — | 1/2 | 1: +1 | 1 | — | 0/1 | 2", text)
        self.assertIn("D | 1/1 | — | 0/3 | — | — | — | — | 1, 2 | 3", text)
        self.assertIn("baseline", self.render("csv", runs, "--baseline", "unknown", "--status", "status",
                                              "--direction", "higher", code=2))

    def render(self, suffix, content, *options, code=0):
        with TemporaryDirectory() as folder:
            path = Path(folder) / ("scores." + suffix)
            path.write_text(content, encoding="utf-8")
            result = subprocess.run([sys.executable, str(SCOREBOARD), str(path),
                                     "--metric", "error", *options], capture_output=True, text=True)
            self.assertEqual(result.returncode, code, result.stderr)
            self.assertEqual(path.read_text(encoding="utf-8"), content)
            return result.stderr if code else result.stdout

    def test_unequal_coverage_and_failed_attempts(self):
        runs = ("method,seed,error,status\nA,7,8,ok\nA,8,10,ok\nA,9,12,ok\nA,10,,failed\n"
                "B,7,7,ok\nB,8,11,ok\nB,9,12,ok\nB,10,5,ok\n")
        report = self.render("csv", runs, "--direction", "lower", "--status", "status")
        self.assertIn("| A | 8 | 10 | 12 | — | 3 | 8 | 10 | 10 |", report)
        self.assertIn("| B | 7 | 11 | 12 | 5 | 4 | 5 | 8.75 | 10 |", report)
        self.assertIn("Common seeds: 7, 8, 9. Excluded runs: 1", report)
        self.assertIn("--status", self.render("csv", runs, "--direction", "lower", code=2))

    def test_json_custom_columns_no_common_seed(self):
        raw = json.dumps([{"algo": "A|B", "fold": "test", "rng": 1, "error": 0},
                          {"algo": "B", "fold": "test", "rng": 2, "error": 1}])
        report = self.render("json", raw, "--group", "algo", "fold", "--seed", "rng",
                             "--direction", "higher")
        self.assertIn(r"| A\|B | test | 0 | — | 1 | 0 | 0 | — |", report)
        self.assertIn("Common seeds: none", report)

    def test_ambiguous_and_invalid_results_fail_before_render(self):
        for data, reason in (("A,1,2\nA,1,3", "duplicate"), ("A,1,NaN", "non-finite"),
                             ("A,1,", "missing"), ("A,1,unknown", "invalid number")):
            with self.subTest(data=data):
                error = self.render("csv", "method,seed,error\n" + data, "--direction", "lower", code=2)
                self.assertIn(reason, error)
