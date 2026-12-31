"""M21 coder + debugger pair loop (tests by Claude, 2026-12-30; the module is the model's)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from aistation import pair_loop as pl  # noqa: E402


def _pr(text):                                                    # the verdict key is checked on its own
    r = pl.parse_review(text)
    return {"approve": r["approve"], "findings": r["findings"]}


class Coder:
    """Returns v1, v2, ... (or always `same`); keeps every call's arguments."""
    def __init__(self, same=None):
        self.calls, self.same = [], same

    def __call__(self, task, code, findings, check_output):
        self.calls.append({"task": task, "code": code, "findings": list(findings), "check_output": check_output})
        return self.same if self.same is not None else f"v{len(self.calls)}"


def passing(code):
    return {"passed": True, "output": f"ok {code}"}


class Debugger:
    def __init__(self, approve_at=None, reply=None):
        self.calls, self.approve_at, self.reply = [], approve_at, reply

    def __call__(self, task, code, check_output):
        self.calls.append((code, check_output))
        if self.reply is not None:
            return self.reply
        if code == self.approve_at:
            return {"approve": True, "findings": []}
        return {"approve": False, "findings": [f"bug in {code}"]}


class Pair(unittest.TestCase):
    def test_approved_in_round_one(self):
        c, d = Coder(), Debugger("v1")
        r = pl.run_pair("T", c, d, passing)
        self.assertEqual((r["ok"], r["code"], r["rounds"], r["stopped"]), (True, "v1", 1, "approved"))
        self.assertEqual(c.calls, [{"task": "T", "code": "", "findings": [], "check_output": ""}])
        self.assertEqual(d.calls, [("v1", "ok v1")])
        self.assertEqual(r["history"], [{"round": 1, "passed": True, "approve": True, "findings": []}])

    def test_findings_go_back_to_the_coder(self):
        c, d = Coder(), Debugger("v3")
        r = pl.run_pair("T", c, d, passing)
        self.assertEqual((r["ok"], r["code"], r["rounds"], r["stopped"]), (True, "v3", 3, "approved"))
        self.assertEqual(c.calls[2], {"task": "T", "code": "v2", "findings": ["bug in v2"], "check_output": "ok v2"})
        self.assertEqual([h["round"] for h in r["history"]], [1, 2, 3])
        self.assertEqual(r["history"][1], {"round": 2, "passed": True, "approve": False, "findings": ["bug in v2"]})

    def test_a_failing_check_skips_the_debugger(self):
        def check(code):
            return {"passed": code != "v1", "output": f"E for {code}"}
        c, d = Coder(), Debugger("v2")
        r = pl.run_pair("T", c, d, check)
        self.assertEqual((r["ok"], r["rounds"]), (True, 2))
        self.assertEqual(d.calls, [("v2", "E for v2")])                   # never asked about v1
        self.assertEqual(c.calls[1]["findings"], ["the check failed:\nE for v1"])
        self.assertEqual(c.calls[1]["check_output"], "E for v1")
        self.assertEqual((r["history"][0]["passed"], r["history"][0]["approve"]), (False, False))

    def test_round_cap(self):
        c = Coder()
        r = pl.run_pair("T", c, Debugger(), passing, max_rounds=2)
        self.assertEqual((r["ok"], r["rounds"], r["stopped"], r["code"]), (False, 2, "round cap reached (2 rounds)",
                                                                           "v2"))
        self.assertEqual(len(c.calls), 2)

    def test_no_change_after_findings(self):
        r = pl.run_pair("T", Coder(same="x"), Debugger(), passing)
        self.assertEqual((r["ok"], r["rounds"], r["stopped"], r["code"]),
                         (False, 2, "the coder made no change after the findings", "x"))

    def test_each_part_failing(self):
        def boom(*a):
            raise ValueError("x")
        for who, args in (("coder", (boom, Debugger("v1"), passing)), ("debugger", (Coder(), boom, passing)),
                          ("check", (Coder(), Debugger("v1"), boom))):
            r = pl.run_pair("T", *args)
            self.assertEqual((r["ok"], r["stopped"]), (False, f"{who} failed: x"), who)

    def test_an_unreadable_review(self):
        c = Coder()
        r = pl.run_pair("T", c, Debugger(reply="nope"), passing, max_rounds=2)
        self.assertEqual(c.calls[1]["findings"], ["the debugger's answer could not be read: 'nope'"])
        self.assertIs(r["ok"], False)
        long = pl.run_pair("T", Coder(), Debugger(reply="y" * 500), passing, max_rounds=1)
        f = long["history"][0]["findings"][0]
        self.assertTrue(f.startswith("the debugger's answer could not be read: "))
        self.assertLessEqual(len(f), len("the debugger's answer could not be read: ") + 200)
        for bad in ({"approve": "yes", "findings": []}, {"approve": True, "findings": "none"}, {"findings": []}):
            r = pl.run_pair("T", Coder(), Debugger(reply=bad), passing, max_rounds=1)
            self.assertIs(r["ok"], False, bad)

    def test_approve_with_findings_is_not_approval(self):
        c = Coder()
        r = pl.run_pair("T", c, Debugger(reply={"approve": True, "findings": ["f"]}), passing, max_rounds=2)
        self.assertIs(r["ok"], False)
        self.assertEqual(c.calls[1]["findings"], ["f"])

    def test_the_log(self):
        lines = []
        pl.run_pair("T", Coder(), Debugger("v2"), passing, log=lines.append)
        self.assertTrue(lines and all(isinstance(x, str) for x in lines))
        self.assertTrue(any(x.startswith("round 1") for x in lines) and any(x.startswith("round 2") for x in lines))


class ParseReview(unittest.TestCase):
    def test_approve(self):
        self.assertEqual(_pr("Looks fine.\nVERDICT: APPROVE\n"), {"approve": True, "findings": []})
        self.assertEqual(_pr("  verdict:   approve  \n"), {"approve": True, "findings": []})

    def test_changes(self):
        self.assertEqual(_pr("VERDICT: CHANGES\n- a.py:3 wrong\n-  b.py:9 also \n- \n"),
                         {"approve": False, "findings": ["a.py:3 wrong", "b.py:9 also"]})

    def test_approve_with_finding_lines_is_not_approval(self):
        self.assertEqual(_pr("VERDICT: APPROVE\n- one thing\n"),
                         {"approve": False, "findings": ["one thing"]})

    def test_analysis_before_the_verdict_is_not_findings(self):         # 2026-12-30 pair run
        text = "Analysis:\n- old: counts parts\n- new: counts plugins \u2713\n\nVERDICT: APPROVE\n"
        self.assertEqual(_pr(text), {"approve": True, "findings": []})
        text = "- looked at a.py\nVERDICT: CHANGES\n- a.py:3 inverted\n"
        self.assertEqual(_pr(text), {"approve": False, "findings": ["a.py:3 inverted"]})

    def test_no_verdict(self):
        self.assertEqual(_pr("hmm\n- x\n"), {"approve": False, "findings": ["x"]})
        self.assertIs(pl.parse_review("")["approve"], False)

    def test_two_verdicts(self):
        r = pl.parse_review("VERDICT: APPROVE\nVERDICT: CHANGES\n")
        self.assertIs(r["approve"], False)
        self.assertIn("the review gave two verdicts", r["findings"])


if __name__ == "__main__":
    unittest.main()
