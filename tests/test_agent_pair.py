"""M21 + M23: builder + debugger as a pair (tests by Claude, 2026-12-30; the module is the model's)."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from aistation import agent_pair as ap  # noqa: E402

GOOD = "--- a/src/a.py\n+++ b/src/a.py\n@@ -1 +1 @@\n-value = 1\n+value = 2\n"
BETTER = "--- a/src/a.py\n+++ b/src/a.py\n@@ -1 +1 @@\n-value = 1\n+value = 3\n"
BROKEN = "--- a/src/a.py\n+++ b/src/a.py\n@@ -1 +1 @@\n-y = 9\n+y = 0\n"


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.p = Path(self.tmp.name) / "proj"
        (self.p / "src").mkdir(parents=True)
        (self.p / "src" / "a.py").write_text("value = 1\n")
        self.roles = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def save(self, agent, n, text):
        d = self.p / ".ai" / "proposals" / agent
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{n}.diff").write_text(text)


class Pieces(Base):
    def test_latest_diff_by_number(self):
        self.assertEqual(ap.latest_diff(str(self.p), "builder"), "")
        self.save("builder", 9, "nine")
        self.save("builder", 10, "ten")
        self.save("builder", 2, "two")
        (self.p / ".ai" / "proposals" / "builder" / "notes.txt").write_text("not a diff")
        self.assertEqual(ap.latest_diff(str(self.p), "builder"), "ten")
        self.assertEqual(ap.latest_diff(str(self.p), "other"), "")

    def test_builder_task(self):
        self.assertEqual(ap.builder_task("CARD", [], ""), "CARD")
        self.assertEqual(ap.builder_task("CARD", ["f1", "f2"], "DIFF"),
                         "CARD\n\nA REVIEW OF YOUR LAST DIFF FOUND THESE (fix each, or say in your record why it is "
                         "wrong):\n- f1\n- f2\n\nYOUR LAST DIFF:\nDIFF")

    def test_debugger_task(self):
        self.assertEqual(ap.debugger_task("CARD", "DIFF", "OUT"),
                         "CARD\n\nTHE PROPOSED DIFF:\nDIFF\n\nTHE CHECK SAID:\nOUT")


class FakeRuns:
    """Stands in for agent.run_role: a builder 'run' saves the next scripted diff; a debugger 'run' answers."""
    def __init__(self, test, diffs, reviews):
        self.t, self.diffs, self.reviews, self.calls = test, list(diffs), list(reviews), []

    def __call__(self, project, role_path, task, chat, **kw):
        name = Path(role_path).stem
        self.calls.append((name, task, chat))
        if name == "builder":
            text = self.diffs.pop(0)
            if text is not None:
                d = Path(project) / ".ai" / "proposals" / "builder"
                d.mkdir(parents=True, exist_ok=True)
                n = len(list(d.glob("*.diff"))) + 1
                (d / f"{n}.diff").write_text(text)
            return {"ok": True, "answer": "proposed", "stopped": "done", "steps": 3, "role": "builder", "calls": 2}
        r = self.reviews.pop(0)
        return r if isinstance(r, dict) else {"ok": True, "answer": r, "stopped": "done", "steps": 2,
                                               "role": "debugger", "calls": 1}


class Run(Base):
    def go(self, runs, **kw):
        return ap.run(str(self.p), "CARD", str(self.roles / "builder.md"), str(self.roles / "debugger.md"),
                      "BCHAT", "DCHAT", run=runs, **kw)

    def test_approved_at_once(self):
        runs = FakeRuns(self, [GOOD], ["VERDICT: APPROVE\n"])
        r = self.go(runs)
        self.assertEqual((r["ok"], r["stopped"], r["rounds"], r["diff"]), (True, "approved", 1, GOOD))
        self.assertEqual([c[0] for c in runs.calls], ["builder", "debugger"])
        self.assertEqual(runs.calls[0][1:], ("CARD", "BCHAT"))
        self.assertEqual(runs.calls[1][1], "CARD\n\nTHE PROPOSED DIFF:\n" + GOOD + "\n\nTHE CHECK SAID:\n"
                                           "the diff applies to: src/a.py")
        self.assertEqual(runs.calls[1][2], "DCHAT")
        self.assertEqual((self.p / "src" / "a.py").read_text(), "value = 1\n")          # never applied

    def test_findings_go_back_then_approved(self):
        runs = FakeRuns(self, [GOOD, BETTER], ["VERDICT: CHANGES\n- a.py:1 `value = 2` should be 3\n", "VERDICT: APPROVE\n"])
        r = self.go(runs)
        self.assertEqual((r["ok"], r["rounds"], r["diff"]), (True, 2, BETTER))
        second = runs.calls[2][1]
        self.assertEqual(second, ap.builder_task("CARD", ["a.py:1 `value = 2` should be 3"], GOOD))

    def test_a_diff_that_does_not_apply_skips_the_debugger(self):
        runs = FakeRuns(self, [BROKEN, GOOD], ["VERDICT: APPROVE\n"])
        r = self.go(runs)
        self.assertEqual((r["ok"], r["rounds"]), (True, 2))
        self.assertEqual([c[0] for c in runs.calls], ["builder", "builder", "debugger"])
        self.assertIn("the check failed:", runs.calls[1][1])
        self.assertIn("doesn't match the file", runs.calls[1][1])

    def test_no_diff_at_all(self):
        runs = FakeRuns(self, [None, None], [])
        r = self.go(runs, max_rounds=2)
        self.assertIs(r["ok"], False)
        self.assertIn("the builder proposed no diff", runs.calls[1][1])

    def test_no_new_diff_after_findings(self):
        runs = FakeRuns(self, [GOOD, None], ["VERDICT: CHANGES\n- `value = 2` wrong\n"])
        r = self.go(runs)
        self.assertEqual((r["ok"], r["stopped"], r["diff"]), (False, "the coder made no change after the findings",
                                                              GOOD))

    def test_a_debugger_run_that_stops(self):
        runs = FakeRuns(self, [GOOD, BETTER], [{"ok": False, "stopped": "token cap reached (10 tokens)"},
                                                "VERDICT: APPROVE\n"])
        r = self.go(runs)
        self.assertEqual((r["ok"], r["rounds"]), (True, 2))
        self.assertIn("the debugger's run stopped: token cap reached (10 tokens)", runs.calls[2][1])

    def test_out_keeps_the_project_untouched(self):                     # Claude's review: the read-only decision
        out = Path(self.tmp.name) / "out"

        def runs(project, role_path, task, chat, out=None):
            name = Path(role_path).stem
            if name == "builder":
                d = Path(out) / ".ai" / "proposals" / "builder"
                d.mkdir(parents=True, exist_ok=True)
                (d / "1.diff").write_text(GOOD)
                return {"ok": True, "answer": "x", "stopped": "done"}
            return {"ok": True, "answer": "VERDICT: APPROVE\n", "stopped": "done"}
        r = ap.run(str(self.p), "CARD", str(self.roles / "builder.md"), str(self.roles / "debugger.md"), "B", "D",
                   run=runs, out=str(out))
        self.assertEqual((r["ok"], r["diff"]), (True, GOOD))
        self.assertFalse((self.p / ".ai").exists())

    def test_the_round_cap(self):
        runs = FakeRuns(self, [GOOD, BETTER, GOOD.replace("value = 2", "x = 4")],
                        ["VERDICT: CHANGES\n- `value =` a\n", "VERDICT: CHANGES\n- `value =` b\n", "VERDICT: CHANGES\n- `value =` c\n"])
        r = self.go(runs, max_rounds=3)
        self.assertEqual((r["ok"], r["stopped"], r["rounds"]), (False, "round cap reached (3 rounds)", 3))


if __name__ == "__main__":
    unittest.main()


class Grounded(unittest.TestCase):                              # 2027-01-01: card 18 wired next to reviewcheck
    DIFF = "--- a/x.py\n+++ b/x.py\n@@ -1 +1 @@\n-a = 1\n+total = count + 1\n"
    CARD = "The function must return the count plus one and never print anything."

    def test_card_claims_must_quote_the_card(self):
        from aistation import agent_pair
        rv = {"verdict": "CHANGES", "approve": False, "findings": [
            'the card says "must log every call" but `total = count + 1` logs nothing',
            'the card requires "never print anything" and `total = count + 1` is fine, but rename it',
            "`total = count + 1` should be `total = count - 1`"]}
        out = agent_pair.grounded(rv, self.DIFF, self.CARD)
        self.assertEqual(len(out["findings"]), 2)
        self.assertIn("is not in the card", out["dropped"][0]["reason"])
        self.assertFalse(out["approve"])

    def test_nothing_left_means_no_rejection(self):
        from aistation import agent_pair
        rv = {"verdict": "CHANGES", "approve": False,
              "findings": ['the spec wants "a progress bar" while `total = count + 1` has none']}
        out = agent_pair.grounded(rv, self.DIFF, self.CARD)
        self.assertEqual((out["approve"], out.get("unproven"), out["findings"]), (True, True, []))
