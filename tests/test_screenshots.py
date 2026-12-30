"""C13 screenshots tool (tests by Claude, 2026-12-30; the module is the model's)."""
import datetime
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from aistation import screenshots as ss  # noqa: E402

T = datetime.datetime(2026, 12, 30, 10, 11, 12)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.p = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def fill(self, folder, n, start=0):
        folder.mkdir(parents=True, exist_ok=True)
        for i in range(start, start + n):
            (folder / f"20261230-{i:06d}_shot.png").write_bytes(b"x")


class Folders(Base):
    def test_the_three_folders(self):
        base = Path(self.p) / ".work" / "screenshots"
        self.assertEqual((ss.folder(self.p, "work"), ss.folder(self.p, "runs"), ss.folder(self.p, "keep")),
                         (base, base / "runs", base / "keep"))
        self.assertEqual(ss.LIMITS, {"work": 100, "runs": 300, "keep": 50})
        with self.assertRaises(ValueError):
            ss.folder(self.p, "other")


class Save(Base):
    def test_save_names_and_writes(self):
        r = ss.save(self.p, b"PNG", "title-screen", now=T)
        want = Path(self.p) / ".work" / "screenshots" / "20261230-101112_title-screen.png"
        self.assertEqual(r, {"ok": True, "path": str(want), "culled": []})
        self.assertEqual(want.read_bytes(), b"PNG")
        self.assertEqual(sorted(os.listdir(want.parent)), [want.name])            # no .tmp left behind

    def test_same_second_gets_a_number(self):
        a = ss.save(self.p, b"1", "x", now=T)["path"]
        b = ss.save(self.p, b"2", "x", now=T)["path"]
        c = ss.save(self.p, b"3", "x", now=T, kind="runs", ext="jpg")["path"]
        self.assertEqual((Path(a).name, Path(b).name, Path(c).name),
                         ("20261230-101112_x.png", "20261230-101112_x-2.png", "20261230-101112_x.jpg"))
        self.assertEqual(Path(c).parent.name, "runs")

    def test_refusals_name_the_value(self):
        cases = [((os.path.join(self.p, "nope"), b"x", "a"), {}, "nope"),
                 ((self.p, b"x", "a"), {"kind": "later"}, "later"),
                 ((self.p, b"x", "Bad Name"), {}, "Bad Name"),
                 ((self.p, b"", "a"), {}, "empty"),
                 ((self.p, "text", "a"), {}, "bytes"),
                 ((self.p, b"x", "a"), {"ext": "gif"}, "gif")]
        for args, kw, word in cases:
            r = ss.save(*args, now=T, **kw)
            self.assertIs(r["ok"], False, (args, kw))
            self.assertIn(word, r["reason"])
        self.assertFalse((Path(self.p) / ".work").exists())                       # nothing made when refused

    def test_save_culls_its_own_folder(self):
        work = ss.folder(self.p, "work")
        self.fill(work, 100)
        r = ss.save(self.p, b"x", "new", now=T)
        self.assertEqual(r["culled"], ["20261230-000000_shot.png"])
        self.assertEqual(ss.count(self.p)["work"], 100)


class ReviewFindings(Base):                                            # Claude's review, round 4
    def test_a_folder_that_cant_be_made(self):
        (Path(self.p) / ".work").write_text("a file where the folder should be")
        r = ss.save(self.p, b"x", "a", now=T)
        self.assertIs(r["ok"], False)
        self.assertIn("could not be written", r["reason"])

    def test_cull_takes_a_str_path_and_readable_reasons(self):
        f = Path(self.p) / "f"
        self.fill(f, 3)
        self.assertEqual(len(ss.cull(str(f), 1)["removed"]), 2)
        self.assertIn("-1", ss.cull(f, -1)["reason"])
        self.assertIs(ss.cull(f, True)["ok"], False)
        self.assertIn("does not exist", ss.save(os.path.join(self.p, "nope"), b"x", "a", now=T)["reason"])


class Cull(Base):
    def test_keeps_the_newest(self):
        f = Path(self.p) / "f"
        self.fill(f, 5)
        r = ss.cull(f, 2)
        self.assertEqual(r, {"ok": True, "removed": [f"20261230-{i:06d}_shot.png" for i in range(3)]})
        self.assertEqual(sorted(os.listdir(f)), ["20261230-000003_shot.png", "20261230-000004_shot.png"])

    def test_only_its_own_kind_of_file(self):
        f = Path(self.p) / "f"
        self.fill(f, 3)
        (f / "notes.png").write_bytes(b"x")                 # wrong name: never counted or removed
        (f / "20261230-000000_shot.txt").write_bytes(b"x")
        (f / "20261230-999999_dir.png").mkdir()             # a folder with a matching name
        outside = Path(self.p) / "outside.png"
        outside.write_bytes(b"keep me")
        os.symlink(outside, f / "20261230-000001_link.png")  # a symlink with a matching name
        self.fill(f / "runs", 3)                            # a subfolder: not this folder's files
        r = ss.cull(f, 1)
        self.assertEqual(r["removed"], ["20261230-000000_shot.png", "20261230-000001_shot.png"])
        for name in ("notes.png", "20261230-000000_shot.txt", "20261230-999999_dir.png", "20261230-000001_link.png",
                     "20261230-000002_shot.png"):
            self.assertTrue(os.path.lexists(f / name), name)
        self.assertEqual(outside.read_bytes(), b"keep me")
        self.assertEqual(len(os.listdir(f / "runs")), 3)

    def test_missing_folder_and_bad_keep(self):
        self.assertEqual(ss.cull(Path(self.p) / "none", 5), {"ok": True, "removed": []})
        for bad in (-1, "5", 2.5, None):
            r = ss.cull(Path(self.p), bad)
            self.assertIs(r["ok"], False, bad)

    def test_cull_project_and_count(self):
        self.fill(ss.folder(self.p, "work"), 102)
        self.fill(ss.folder(self.p, "runs"), 301)
        self.fill(ss.folder(self.p, "keep"), 3)
        self.assertEqual(ss.count(self.p), {"work": 102, "runs": 301, "keep": 3})
        r = ss.cull_project(self.p)
        self.assertIs(r["ok"], True)
        self.assertEqual({k: len(v) for k, v in r["removed"].items()}, {"work": 2, "runs": 1, "keep": 0})
        self.assertEqual(ss.count(self.p), {"work": 100, "runs": 300, "keep": 3})
        self.assertEqual(ss.count(os.path.join(self.p, "empty")), {"work": 0, "runs": 0, "keep": 0})


if __name__ == "__main__":
    unittest.main()
