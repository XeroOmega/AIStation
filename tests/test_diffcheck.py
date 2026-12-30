"""M23: a diff that really applies (tests by Claude, 2026-12-30; the module is the model's)."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from aistation import diffcheck as dc  # noqa: E402

CODE = "".join(f"line {i}\n" for i in range(1, 121))      # line 1 .. line 120


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.p = Path(self.tmp.name) / "proj"
        (self.p / "src").mkdir(parents=True)
        (self.p / "src" / "a.cs").write_text(CODE)
        (self.p / "src" / "b.txt").write_text("alpha\nbeta\ngamma\n")
        (Path(self.tmp.name) / "outside.txt").write_text("x\n")

    def tearDown(self):
        self.tmp.cleanup()

    def ok(self, text):
        r = dc.check(str(self.p), text)
        self.assertIs(r["ok"], True, r.get("reason"))
        return r

    def refused(self, text):
        r = dc.check(str(self.p), text)
        self.assertIs(r["ok"], False, r)
        return r["reason"]


class Applies(Base):
    def test_a_clean_hunk(self):
        r = self.ok("--- a/src/a.cs\n+++ b/src/a.cs\n@@ -9,3 +9,3 @@\n line 9\n-line 10\n+line TEN\n line 11\n")
        self.assertEqual(r["files"], {"src/a.cs": CODE.replace("line 10\n", "line TEN\n")})
        self.assertEqual(r["hunks"], 1)
        self.assertEqual((self.p / "src" / "a.cs").read_text(), CODE)                # never writes

    def test_wrong_counts_and_an_offset_start(self):
        r = self.ok("--- a/src/a.cs\n+++ b/src/a.cs\n@@ -5,9 +5,1 @@\n line 9\n-line 10\n+line TEN\n line 11\n")
        self.assertIn("line TEN\n", r["files"]["src/a.cs"])
        self.assertIn("@@ -7,7 +7,7 @@", r["diff"])                                  # normalized, real numbers

    def test_too_far_away_is_not_found(self):
        reason = self.refused("--- a/src/a.cs\n+++ b/src/a.cs\n@@ -70,3 +70,3 @@\n line 9\n-line 10\n+line X\n line 11\n")
        self.assertEqual(reason, "hunk 1 of src/a.cs doesn't match the file: at line 70 the file has 'line 70' "
                                 "but the diff expects 'line 9'")

    def test_dropped_space_on_an_empty_context_line(self):
        (self.p / "src" / "c.py").write_text("def f():\n\n    return 1\n")
        r = self.ok("--- a/src/c.py\n+++ b/src/c.py\n@@ -1,3 +1,3 @@\n def f():\n\n-    return 1\n+    return 2\n")
        self.assertEqual(r["files"]["src/c.py"], "def f():\n\n    return 2\n")

    def test_two_hunks_two_files_and_a_timestamp(self):
        r = self.ok("--- a/src/a.cs\t2026-12-30 10:00\n+++ b/src/a.cs\t2026-12-30 10:01\n"
                    "@@ -2,1 +2,1 @@\n-line 2\n+line two\n@@ -100,1 +100,2 @@\n line 100\n+line 100b\n"
                    "--- a/src/b.txt\n+++ b/src/b.txt\n@@ -1,2 +1,2 @@\n-alpha\n+ALPHA\n beta\n")
        self.assertEqual(r["hunks"], 3)
        self.assertEqual(sorted(r["files"]), ["src/a.cs", "src/b.txt"])
        self.assertIn("line two\n", r["files"]["src/a.cs"])
        self.assertIn("line 100\nline 100b\nline 101\n", r["files"]["src/a.cs"])
        self.assertEqual(r["files"]["src/b.txt"], "ALPHA\nbeta\ngamma\n")

    def test_crlf_and_no_final_newline(self):
        (self.p / "src" / "w.cs").write_bytes(b"one\r\ntwo\r\nthree")
        r = self.ok("--- a/src/w.cs\n+++ b/src/w.cs\n@@ -2,2 +2,2 @@\n two\n-three\n+THREE\n\\ No newline at end of file\n")
        self.assertEqual(r["files"]["src/w.cs"], "one\r\ntwo\r\nTHREE")             # its own line endings kept
        self.assertEqual(r["diff"].count("\n-"), 1)                                   # only the real change
        if shutil.which("git"):                                                      # and git takes it
            p = subprocess.run(["git", "apply", "--check", "-"], cwd=self.p, input=r["diff"].encode(),
                               capture_output=True)
            self.assertEqual(p.returncode, 0, p.stderr)

    def test_a_new_file(self):
        r = self.ok("--- /dev/null\n+++ b/docs/new.md\n@@ -0,0 +1,2 @@\n+# New\n+text\n")
        self.assertEqual(r["files"], {"docs/new.md": "# New\ntext\n"})
        self.assertIn("--- /dev/null", r["diff"])
        self.assertFalse((self.p / "docs").exists())

    def test_the_normalized_diff_applies_with_git(self):
        if not shutil.which("git"):
            self.skipTest("git is not installed")
        r = self.ok("--- a/src/a.cs\n+++ b/src/a.cs\n@@\n line 9\n-line 10\n+line TEN\n line 11\n"
                    .replace("@@\n", "@@ -12,3 +12,3 @@\n"))
        p = subprocess.run(["git", "apply", "--check", "-"], cwd=self.p, input=r["diff"], text=True,
                           capture_output=True)
        self.assertEqual(p.returncode, 0, p.stderr)


class Refused(Base):
    def test_apply_patch_style_is_found_by_its_lines(self):      # gpt-oss's own format (2026-12-30 run)
        r = self.ok("--- a/src/a.cs\n+++ b/src/a.cs\n@@\n line 9\n-line 10\n+line TEN\n line 11\n*** End of File\n")
        self.assertIn("line 9\nline TEN\nline 11\n", r["files"]["src/a.cs"])
        self.assertIn("@@ -7,7 +7,7 @@", r["diff"])
        r = self.ok("*** Begin Patch\n--- a/src/b.txt\n+++ b/src/b.txt\n@@ beta\n-gamma\n+GAMMA\n*** End Patch\n")
        self.assertEqual(r["files"]["src/b.txt"], "alpha\nbeta\nGAMMA\n")

    def test_apply_patch_style_must_match_once(self):
        (self.p / "src" / "d.txt").write_text("x\nsame\ny\nsame\n")
        self.assertEqual(self.refused("--- a/src/d.txt\n+++ b/src/d.txt\n@@\n-same\n+other\n"),
                         "hunk 1 of src/d.txt matches 2 places in the file (lines 2, 4): add context lines so it "
                         "matches one")
        self.assertIn("is not in the file", self.refused("--- a/src/d.txt\n+++ b/src/d.txt\n@@\n-nothing\n+z\n"))
        self.assertIn("no context lines", self.refused("--- a/src/d.txt\n+++ b/src/d.txt\n@@\n+z\n"))
        self.assertIn("hunk 2 of src/d.txt matches 2", self.refused(
            "--- a/src/d.txt\n+++ b/src/d.txt\n@@ -1 +1 @@\n-x\n+X\n@@ here\n-same\n+y\n"))

    def test_line_numbers_copied_from_read_are_dropped(self):
        r = self.ok("--- a/src/a.cs\n+++ b/src/a.cs\n@@\n-10: line 10\n+10: line TEN\n 11: line 11\n")
        self.assertIn("line TEN\nline 11\n", r["files"]["src/a.cs"])
        (self.p / "src" / "n.txt").write_text("7: seven\neight\n")                  # a file that really has them
        r = self.ok("--- a/src/n.txt\n+++ b/src/n.txt\n@@ -1,2 +1,2 @@\n 7: seven\n-eight\n+EIGHT\n")
        self.assertEqual(r["files"]["src/n.txt"], "7: seven\nEIGHT\n")

    def test_paths(self):
        self.assertIn("outside the project", self.refused("--- a/../outside.txt\n+++ b/../outside.txt\n@@ -1 +1 @@\n-x\n+y\n"))
        self.assertEqual(self.refused("--- a/src/nope.cs\n+++ b/src/nope.cs\n@@ -1 +1 @@\n-x\n+y\n"),
                         "src/nope.cs was not found in the project")
        self.assertIn("already exists", self.refused("--- /dev/null\n+++ b/src/b.txt\n@@ -0,0 +1 @@\n+x\n"))
        self.assertIn("deleting", self.refused("--- a/src/b.txt\n+++ /dev/null\n@@ -1,3 +0,0 @@\n-alpha\n-beta\n-gamma\n"))

    def test_not_a_diff(self):
        for bad in ("just words", "--- a/src/b.txt\n+++ b/src/b.txt\n", "", None, 5):
            r = dc.check(str(self.p), bad)
            self.assertIs(r["ok"], False, bad)
        self.assertIn("unified diff", self.refused("just words"))

    def test_a_strange_line_in_a_hunk(self):
        reason = self.refused("--- a/src/b.txt\n+++ b/src/b.txt\n@@ -1,2 +1,2 @@\n-alpha\n*beta\n")
        self.assertIn("hunk 1", reason)
        self.assertIn("*beta", reason)

    def test_hunks_out_of_order_dont_match_backwards(self):
        reason = self.refused("--- a/src/a.cs\n+++ b/src/a.cs\n@@ -50 +50 @@\n-line 50\n+L\n@@ -10 +10 @@\n-line 10\n+M\n")
        self.assertEqual(reason, "hunk 2 of src/a.cs comes before the end of hunk 1: hunks must be in file order")

    def test_long_lines_are_cut_in_the_reason(self):
        reason = self.refused("--- a/src/b.txt\n+++ b/src/b.txt\n@@ -1 +1 @@\n-" + "z" * 300 + "\n+y\n")
        self.assertLess(len(reason), 260)


if __name__ == "__main__":
    unittest.main()
