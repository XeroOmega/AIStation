import unittest

from aistation import pair_loop as pl
from aistation import reviewcheck as rc

CODE = "def save(kind):\n    if kind not in LIMITS:\n        return False, f\"{kind} (allowed: x)\"\n"
DIFF = "--- a/m.py\n+++ b/m.py\n@@ -1,2 +1,2 @@\n def save(kind):\n-    if kind in LIMITS:\n+    if kind not in LIMITS:\n"


class Check(unittest.TestCase):
    def test_a_quote_in_the_code_is_kept(self):
        r = rc.check(["m.py:2 `if kind not in   LIMITS:` should be >="], CODE)
        self.assertEqual(len(r["kept"]), 1)
        self.assertEqual(r["dropped"], [])

    def test_double_quotes_count_too(self):
        self.assertEqual(len(rc.check(['m.py:1 "def save(kind)" takes no project'], CODE)["kept"]), 1)

    def test_no_quote_is_dropped(self):                  # round 7: "does not list the kinds" (it does)
        r = rc.check(["save does not list the allowed kinds"], CODE)
        self.assertEqual(r["kept"], [])
        self.assertIn("quotes no code", r["dropped"][0]["reason"])

    def test_short_quotes_dont_count(self):
        self.assertIn("quotes no code", rc.check(["`kind` is wrong"], CODE)["dropped"][0]["reason"])

    def test_an_invented_quote_is_dropped(self):
        r = rc.check(["`if kind in ALLOWED_KINDS:` is inverted"], CODE)
        self.assertIn("is not in the code under review", r["dropped"][0]["reason"])

    def test_a_diff_is_read_without_its_prefixes(self):
        self.assertEqual(len(rc.check(["`def save(kind):\n    if kind not in LIMITS` x"], DIFF, diff=True)["kept"]), 0)  # newline in a quote: no match
        self.assertEqual(len(rc.check(["`if kind not in LIMITS:` x"], DIFF, diff=True)["kept"]), 1)
        self.assertEqual(len(rc.check(["`+++ b/m.py` x"], DIFF, diff=True)["kept"]), 0)


class Apply(unittest.TestCase):
    def test_changes_without_grounded_findings_is_no_rejection(self):
        r = rc.apply(pl.parse_review("VERDICT: CHANGES\n- it is probably wrong somewhere\n"), CODE)
        self.assertIs(r["approve"], True)
        self.assertIs(r["unproven"], True)
        self.assertEqual(len(r["dropped"]), 1)

    def test_a_grounded_finding_still_rejects(self):
        r = rc.apply(pl.parse_review("VERDICT: CHANGES\n- `if kind not in LIMITS:` vague\n- noise\n"), CODE)
        self.assertIs(r["approve"], False)
        self.assertEqual(r["findings"], ["`if kind not in LIMITS:` vague"])
        self.assertNotIn("unproven", r)

    def test_empty_or_double_verdicts_stay_refused(self):
        for text in ("", "VERDICT:\n", "VERDICT: APPROVE\nVERDICT: CHANGES\n"):
            self.assertIs(rc.apply(pl.parse_review(text), CODE)["approve"], False, text)

    def test_approve_stays_approve(self):
        self.assertIs(rc.apply(pl.parse_review("VERDICT: APPROVE\n"), CODE)["approve"], True)


if __name__ == "__main__":
    unittest.main()
