"""Best-of-N (tests by Claude, 2026-12-30; the module is the model's)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from aistation import best_of as bo  # noqa: E402


def scores(table):
    """check() from {candidate: (passed, score)}."""
    return lambda c: {"passed": table[c][0], "score": table[c][1], "output": f"out {c}"}


class Pick(unittest.TestCase):
    def test_the_first_pass_wins_at_once(self):
        made = []
        r = bo.pick(lambda i: made.append(i) or f"c{i}", scores({"c1": (False, 3), "c2": (True, 0), "c3": (True, 0)}))
        self.assertEqual((r["ok"], r["best"], r["picked"]), (True, "c2", 2))
        self.assertEqual(made, [1, 2])                                             # no third try
        self.assertEqual(r["tries"], [{"i": 1, "passed": False, "score": 3, "output": "out c1"},
                                      {"i": 2, "passed": True, "score": 0, "output": "out c2"}])

    def test_none_passed_the_lowest_score_wins(self):
        r = bo.pick(lambda i: f"c{i}", scores({"c1": (False, 4), "c2": (False, 1), "c3": (False, 1)}), n=3)
        self.assertEqual((r["ok"], r["best"], r["picked"]), (False, "c2", 2))      # ties: the earliest
        self.assertEqual(r["reason"], "none of the 3 tries passed; try 2 came closest (score 1)")
        self.assertEqual(len(r["tries"]), 3)

    def test_failures_are_tries_too(self):
        def make(i):
            if i == 1:
                raise RuntimeError("model down")
            return f"c{i}"

        def check(c):
            if c == "c2":
                raise ValueError("bad tests")
            if c == "c3":
                return "not a dict"
            return {"passed": False, "score": True, "output": "x"}              # a bool is not a score
        r = bo.pick(make, check, n=4)
        self.assertEqual([t["output"] for t in r["tries"][:3]],
                         ["make failed: model down", "check failed: bad tests", "check failed: the check gave 'not a dict'"])
        self.assertEqual([t["score"] for t in r["tries"]], [None, None, None, None])
        self.assertEqual((r["ok"], r["best"], r["picked"]), (False, None, None))
        self.assertEqual(r["reason"], "none of the 4 tries passed, and none could be scored")

    def test_a_nan_score_never_wins(self):                              # Claude's review probe
        r = bo.pick(lambda i: f"c{i}", scores({"c1": (False, float("nan")), "c2": (False, 7), "c3": (False, float("inf"))}))
        self.assertEqual((r["picked"], [t["score"] for t in r["tries"]]), (2, [None, 7, None]))
        lines = []
        bo.pick(lambda i: "c", lambda c: {"passed": False, "output": "x" * 50}, n=1, log=lines.append)
        self.assertEqual(lines, ["try 1: failed (score None)"])

    def test_n(self):
        for bad in (0, 11, "3", 2.0, True, None):
            r = bo.pick(lambda i: i, scores({}), n=bad)
            self.assertEqual((r["ok"], r["tries"]), (False, []), bad)
            self.assertIn(repr(bad), r["reason"])
        r = bo.pick(lambda i: "c", scores({"c": (False, 2)}), n=1)
        self.assertEqual((r["picked"], len(r["tries"])), (1, 1))

    def test_the_log_and_long_output(self):
        lines = []
        bo.pick(lambda i: f"c{i}", lambda c: {"passed": c == "c3", "score": 5, "output": "y" * 5000}, n=5,
                log=lines.append)
        self.assertEqual(lines, ["try 1: failed (score 5)", "try 2: failed (score 5)", "try 3: passed"])
        r = bo.pick(lambda i: "c", lambda c: {"passed": False, "score": 1, "output": "y" * 5000}, n=1)
        self.assertEqual(len(r["tries"][0]["output"]), 2000)
        lines = []
        bo.pick(lambda i: (_ for _ in ()).throw(OSError("gone")), scores({}), n=1, log=lines.append)
        self.assertEqual(lines, ["try 1: make failed: gone"])


if __name__ == "__main__":
    unittest.main()
