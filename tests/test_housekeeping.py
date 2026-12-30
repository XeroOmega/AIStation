"""Daily housekeeping: the C13 screenshot cull once a day (Claude, 2026-12-30)."""
import datetime
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from aistation import housekeeping as hk, screenshots  # noqa: E402

DAY = datetime.date(2026, 12, 30)


class Daily(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.p = self.root / "proj"
        shots = screenshots.folder(self.p, "keep")
        shots.mkdir(parents=True)
        for i in range(screenshots.LIMITS["keep"] + 3):
            (shots / f"20261230-{i:06d}_x.png").write_bytes(b"png")
        (shots / "mine.png").write_bytes(b"not a screenshot name")
        self.stamp = self.root / "state" / "housekeeping.json"
        self.lines = []

    def tearDown(self):
        self.tmp.cleanup()

    def go(self, day=DAY, projects=None):
        return hk.daily([self.p] if projects is None else projects, self.stamp, day, self.lines.append)

    def test_culls_once_a_day(self):
        r = self.go()
        self.assertEqual(r, {"ran": True, "day": "2026-12-30", "removed": {str(self.p): 3}})
        shots = screenshots.folder(self.p, "keep")
        self.assertEqual(len(list(shots.iterdir())), screenshots.LIMITS["keep"] + 1)       # + mine.png
        self.assertTrue((shots / "mine.png").exists())
        self.assertFalse((shots / "20261230-000000_x.png").exists())                       # the oldest went
        self.assertEqual(len(self.lines), 1)
        self.assertIn("removed 3 old screenshot(s)", self.lines[0])
        self.assertEqual(json.loads(self.stamp.read_text())["day"], "2026-12-30")
        self.assertEqual(self.go()["ran"], False)                                         # same day: nothing
        self.assertEqual(self.go(DAY + datetime.timedelta(days=1))["ran"], True)

    def test_nothing_to_do_logs_nothing_and_a_bad_project_is_skipped(self):
        self.go()
        self.lines.clear()
        r = self.go(DAY + datetime.timedelta(days=1), projects=[self.root / "missing", self.p])
        self.assertEqual(r["removed"], {str(self.root / "missing"): 0, str(self.p): 0})
        self.assertEqual(self.lines, [])

    def test_a_broken_stamp_is_a_new_day(self):
        self.stamp.parent.mkdir(parents=True)
        self.stamp.write_text("{not json")
        self.assertTrue(self.go()["ran"])


if __name__ == "__main__":
    unittest.main()
