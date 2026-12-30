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

    def test_outside_and_odd_input(self):
        (self.p / "secret.txt").write_text("s\n")
        r = cc.check(str(self.p / "repo"), "../secret.txt:1")
        self.assertIn("is not a file of the project", r["wrong"][0]["reason"])
        self.assertEqual(cc.check(str(self.p), None), {"checked": 0, "wrong": [], "ok": True})


if __name__ == "__main__":
    unittest.main()
