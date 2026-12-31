"""Citation check (Claude, 2026-12-30): the first agent job's real mistake, and the other ways a cite goes wrong."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from aistation import citecheck as cc  # noqa: E402

TODO = """# TODO
## To test
- [ ] Core Pack 1.4.0: HUD Layout Editor moves the HUD; Smooth Fields on, then
      Softness/Quality change live.
- [ ] UI Suite menu moved and scaled: clicks land on the rows.
- [ ] Virtual Hitboxes: one click per row; nothing clicks through
      the Insert menu.
"""


class Check(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.p = Path(self.tmp.name)
        (self.p / "repo").mkdir()
        (self.p / "repo" / "TODO.md").write_text(TODO)

    def tearDown(self):
        self.tmp.cleanup()

    def test_the_first_jobs_record(self):                               # 2026-12-30: 2 of 3 numbers wrong
        text = ('TODO.md:3 "- [ ] Core Pack 1.4.0: HUD Layout Editor moves the HUD; Smooth Fields on, then '
                'Softness/Quality change live."\nTODO.md:4 "- [ ] UI Suite menu moved and scaled: clicks land on the '
                'rows."\nTODO.md:5 "- [ ] Virtual Hitboxes: one click per row; nothing clicks through the Insert menu."')
        r = cc.check(str(self.p), text)
        self.assertEqual((r["checked"], len(r["wrong"])), (3, 2))
        self.assertEqual(r["wrong"][0]["reason"], "the quote is not at TODO.md:4: it is at line 5")
        self.assertEqual(r["wrong"][1]["reason"], "the quote is not at TODO.md:5: it is at line 6")
        self.assertIn("2 WRONG", cc.summary(r))

    def test_right_cites_pass(self):
        r = cc.check(str(self.p), 'See `repo/TODO.md:5` "UI Suite menu moved" and TODO.md:6-7 "the Insert menu." '
                                  'and TODO.md:3 "Core Pack 1.4.0: HUD ... live" and TODO.md:2.')
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["checked"], 4)
        self.assertEqual(cc.summary(r), "citations: 4 checked, all right")

    def test_other_faults(self):
        (self.p / "b").mkdir()
        (self.p / "b" / "TODO.md").write_text("x\n")
        reasons = [w["reason"] for w in cc.check(str(self.p), 'TODO.md:1 and repo/TODO.md:99 and nope.cs:3 and '
                                                               'repo/TODO.md:2 "words that are nowhere"')["wrong"]]
        self.assertEqual(reasons, ["TODO.md names more than one file: give the path from the project's folder",
                                   "repo/TODO.md has 7 lines: line 99 is not in it",
                                   "nope.cs is not a file of the project",
                                   "the quote is not at repo/TODO.md:2: it is not in the file (quote the words exactly)"])

    def test_a_file_name_with_spaces(self):                              # 2026-12-30: a story file "<Name> WIP.txt"
        (self.p / "Team Project WIP.txt").write_text("Prologue\n\nIn a quiet town on the border.\n")
        r = cc.check(str(self.p), '**Team Project WIP.txt:3** ("In a quiet town on the border.") and '
                                  'Team Project WIP.txt:1 "Prologue"')
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["checked"], 2)
        r = cc.check(str(self.p), 'Team Project WIP.txt:1 "In a quiet town"')
        self.assertEqual(r["wrong"][0]["reason"], "the quote is not at Team Project WIP.txt:1: it is at line 3")
        self.assertIn("is not a file", cc.check(str(self.p), "Other WIP.txt:1")["wrong"][0]["reason"])

    def test_a_short_name_of_several_files_picks_the_one_with_the_quote(self):   # 2026-12-31 card C
        for d, first in (("a", "- Windows+ item descriptions"), ("b", "- something else")):
            (self.p / d).mkdir()
            (self.p / d / "CHANGELOG.md").write_text(f"# Log\n\n{first}\n")
        self.assertTrue(cc.check(str(self.p), 'CHANGELOG.md:3 "- Windows+ item descriptions"')["ok"])
        r = cc.check(str(self.p), 'CHANGELOG.md:3 "- nowhere at all"')
        self.assertIn("names more than one file", r["wrong"][0]["reason"])
        (self.p / "b" / "CHANGELOG.md").write_text("# Log\n\n- Windows+ item descriptions\n")   # both have it
        self.assertIn("names more than one file", cc.check(str(self.p), 'CHANGELOG.md:3 "- Windows+ item descriptions"')
                      ["wrong"][0]["reason"])
        self.assertIn("names more than one file", cc.check(str(self.p), "CHANGELOG.md:3")["wrong"][0]["reason"])

    def test_an_escaped_quote_over_two_lines(self):                  # 2026-12-31 card C
        (self.p / "c.md").write_text('# L\n- codes ("#YPhysical\n  Accuracy#W" showed as typed).\n')
        r = cc.check(str(self.p), 'c.md:2: "- codes (\\"#YPhysical\n   Accuracy#W\\" showed as typed)."')
        self.assertEqual((r["checked"], r["wrong"]), (1, []))

    def test_a_literal_backslash_n_in_a_quote(self):                    # 2026-12-30 job 5
        r = cc.check(str(self.p), 'TODO.md:3 "- [ ] Core Pack 1.4.0: HUD Layout Editor moves the HUD; Smooth Fields on, '
                                  'then\\n      Softness/Quality change live."')
        self.assertTrue(r["ok"], r)

    def test_unquoted_cites_are_listed(self):
        r = cc.check(str(self.p), 'TODO.md:5 "UI Suite menu moved" and TODO.md:3 and (TODO.md:6-7)')
        self.assertEqual((r["ok"], r["unquoted"]), (True, ["TODO.md:3", "TODO.md:6-7"]))

    def test_outside_and_odd_input(self):
        (self.p / "secret.txt").write_text("s\n")
        r = cc.check(str(self.p / "repo"), "../secret.txt:1")
        self.assertIn("is not a file of the project", r["wrong"][0]["reason"])
        self.assertEqual(cc.check(str(self.p), None), {"checked": 0, "wrong": [], "unquoted": [], "ok": True})


if __name__ == "__main__":
    unittest.main()
