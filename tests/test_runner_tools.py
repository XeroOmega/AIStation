"""M23 step 1: the runner's fixed tools (aistation/runner_tools.py). Written by Claude BEFORE the code (the
acceptance tests of the task card): the model that writes runner_tools.py must make these pass unchanged."""
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from aistation import runner_tools as rt  # noqa: E402


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "proj"
        (self.root / "src").mkdir(parents=True)
        (self.root / "src" / "a.py").write_text("one\ntwo\nthree\nfour\n")
        (self.root / "src" / "b.txt").write_text("alpha\nbeta two\n")
        (self.root / ".git").mkdir()
        (self.root / ".git" / "config").write_text("two\n")
        (Path(self.tmp.name) / "secret.txt").write_text("outside\n")
        self.t = rt.Tools(str(self.root), "builder")

    def tearDown(self):
        self.tmp.cleanup()

    def refused(self, r, words):
        self.assertIs(r["ok"], False, r)
        self.assertIn(words, r["reason"])


class Read(Base):
    def test_numbered_lines_and_ranges(self):
        self.assertEqual(self.t.read("src/a.py"), {"ok": True, "text": "1: one\n2: two\n3: three\n4: four"})
        self.assertEqual(self.t.read("src/a.py", 2, 3)["text"], "2: two\n3: three")
        self.assertEqual(self.t.read("src/a.py", 3)["text"], "3: three\n4: four")

    def test_refusals_say_why(self):
        self.refused(self.t.read("../secret.txt"), "outside the project")
        self.refused(self.t.read(str(Path(self.tmp.name) / "secret.txt")), "outside the project")
        self.refused(self.t.read("src/nope.py"), "not found")
        self.refused(self.t.read("src"), "not a file")
        self.refused(self.t.read("src/a.py", 0), "start")
        self.refused(self.t.read("src/a.py", 3, 2), "start")
        self.refused(self.t.read(5), "path")                                 # a model can send anything

    def test_symlink_out_is_refused(self):
        os.symlink(Path(self.tmp.name) / "secret.txt", self.root / "src" / "link.txt")
        self.refused(self.t.read("src/link.txt"), "outside the project")

    def test_long_reads_are_capped(self):
        (self.root / "big.txt").write_text("".join(f"l{i}\n" for i in range(1, 1001)))
        r = self.t.read("big.txt")
        self.assertTrue(r["ok"])
        self.assertEqual(r["text"].splitlines()[-1], f"{rt.MAX_LINES}: l{rt.MAX_LINES}")
        self.assertIn("more", r["note"])                                       # says the rest wasn't sent

    def test_the_cap_follows_the_range(self):                                  # review 2026-12-29, finding 1
        (self.root / "big.txt").write_text("".join(f"l{i}\n" for i in range(1, 1001)))
        r = self.t.read("big.txt", 500)
        lines = r["text"].splitlines()
        self.assertEqual((lines[0], lines[-1], len(lines)), ("500: l500", f"{499 + rt.MAX_LINES}: l{499 + rt.MAX_LINES}",
                                                              rt.MAX_LINES))
        self.assertIn(f"start={500 + rt.MAX_LINES}", r["note"])
        self.assertEqual(self.t.read("big.txt", 2, 3), {"ok": True, "text": "2: l2\n3: l3"})   # short range: no cap
        self.assertEqual(self.t.read("big.txt", 990)["text"].splitlines()[0], "990: l990")


class Grep(Base):
    def test_hits_with_file_and_line_skipping_git(self):
        r = self.t.grep("two")
        self.assertTrue(r["ok"])
        self.assertEqual(r["hits"], ["src/a.py:2: two", "src/b.txt:2: beta two"])  # sorted; .git never searched
        self.assertEqual(self.t.grep("two", "src/b.txt")["hits"], ["src/b.txt:2: beta two"])
        self.assertEqual(self.t.grep("zzz")["hits"], [])
        r = self.t.grep("two")                                          # 2026-12-31: the count, said in words
        self.assertEqual((r["count"], r["note"]), (2, "2 matching lines in 2 files"))
        self.assertEqual(self.t.grep("zzz")["note"], "0 matching lines in 0 files")

    def test_refusals(self):
        self.refused(self.t.grep("("), "pattern")                              # a broken regex says so
        self.refused(self.t.grep("x", "../"), "outside the project")


class Glob(Base):
    def test_relative_sorted_inside_only(self):
        self.assertEqual(self.t.glob("**/*.py"), {"ok": True, "paths": ["src/a.py"]})
        self.assertEqual(self.t.glob("src/*")["paths"], ["src/a.py", "src/b.txt"])
        self.assertEqual(self.t.glob("**/config")["paths"], [])                # .git is hidden
        self.refused(self.t.glob("../*"), "outside the project")


class HiddenParent(unittest.TestCase):                                         # review 2026-12-29, finding 2
    def test_a_project_inside_a_dot_folder_still_works(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / ".local" / "proj"
            (root / "src").mkdir(parents=True)
            (root / "src" / "a.py").write_text("x = 1\n")
            (root / ".git").mkdir()
            (root / ".git" / "a.py").write_text("x = 1\n")
            t = rt.Tools(str(root), "builder")
            self.assertEqual(t.glob("**/*.py")["paths"], ["src/a.py"])          # only the project's own dots hide
            self.assertEqual(t.grep("x = 1")["hits"], ["src/a.py:1: x = 1"])


class Reasons(Base):                                                            # review 2026-12-29, findings 3 and 4
    def test_reasons_are_plain_words(self):
        for r in (self.t.grep("("), self.t.glob(3), self.t.propose_diff("x"), self.t.write_record("", "x"),
                  self.t.write_record("20261229-notime_log_a.md", 5),
                  self.t.call("read", ["x"]), self.t.call("read", {"file": "x"}), self.t.read(5)):
            self.assertIs(r["ok"], False)
            self.assertGreaterEqual(len(r["reason"].split()), 4, r["reason"])  # a sentence, not a keyword

    def test_a_bug_inside_a_tool_is_not_called_wrong_arguments(self):
        def broken(**_):
            raise TypeError("boom")
        self.t.read = broken
        r = self.t.call("read", {"path": "src/a.py"})
        self.assertEqual(r, {"ok": False, "reason": "read failed: boom"})


class WriteRecord(Base):
    NAME = "20261229-notime_log_first-try.md"

    def test_new_file_in_own_folder_only(self):
        r = self.t.write_record(self.NAME, "hello\n")
        self.assertEqual(r, {"ok": True, "path": f".ai/records/builder/{self.NAME}"})
        self.assertEqual((self.root / ".ai" / "records" / "builder" / self.NAME).read_text(), "hello\n")
        self.refused(self.t.write_record(self.NAME, "again"), "already exists")   # never overwrites

    def test_names_are_checked(self):
        for bad in ("../x.md", "20261229-notime_log_x.md/..", "a\\b.md", "x..md", ""):   # paths: never fixed
            self.refused(self.t.write_record(bad, "x"), "name")
        r = self.t.write_record("20261229-notime_log_A B.md", "x")          # 2027-01-01: fixable -> fixed
        self.assertEqual(r["path"], ".ai/records/builder/20261229-notime_log_a-b.md")
        self.assertTrue(self.t.write_record("20261229-2015_bug_ok-2.md", "x")["ok"])
        self.refused(self.t.write_record(self.NAME, 7), "text")


class Citations(Base):                                         # 2026-12-30: the first agent job's record
    def test_wrong_citations_are_refused_twice_then_kept_with_the_check(self):
        good = 'src/a.py:3 "three"'
        bad = 'src/a.py:2 "three"'
        self.assertTrue(self.t.write_record("20261230-1200_find_a.md", good)["ok"])
        for n in (1, 2):
            r = self.t.write_record(f"20261230-1200_find_b{n}.md", bad)
            self.refused(r, "the quote is not at src/a.py:2: it is at line 3")
            self.assertIn("Nothing was saved", r["reason"])
        r = self.t.write_record("20261230-1200_find_b3.md", bad)
        self.assertTrue(r["ok"])
        self.assertIn("still wrong", r["note"])
        saved = (self.root / ".ai" / "records" / "builder" / "20261230-1200_find_b3.md").read_text()
        self.assertIn("> - src/a.py:2", saved)
        self.assertFalse((self.root / ".ai" / "records" / "builder" / "20261230-1200_find_b1.md").exists())


class DroppedCitations(Base):                                  # 2026-12-30: job 3 dropped the cite it was told to fix
    def test_dropping_a_cite_after_a_refusal_is_refused(self):
        two_bad = 'src/a.py:3 "three" and src/a.py:3 "four"'
        self.refused(self.t.write_record("20261230-1200_find_a.md", two_bad), "it is at line 4")
        r = self.t.write_record("20261230-1200_find_b.md", 'src/a.py:3 "three"')
        self.refused(r, "your refused version had 2 citations, this one has 1")
        self.assertTrue(self.t.write_record("20261230-1200_find_c.md", 'src/a.py:3 "three" and src/a.py:4 "four"')["ok"])

    def test_no_refusal_before_means_fewer_is_fine(self):
        self.assertTrue(self.t.write_record("20261230-1200_find_a.md", 'src/a.py:3 "three"')["ok"])


class Uncited(Base):                                           # 2026-12-30: a find record with 0 citations
    def test_a_find_record_without_citations_is_asked_once(self):
        self.t.call("read", {"path": "src/a.py"})
        r = self.t.write_record("20261230-1200_find_a.md", "It is a story.")
        self.refused(r, 'in exactly this form: src/a.py:12 "the words on line 12, exactly"')
        self.refused(self.t.write_record("20261230-1200_find_b.md", "line:1-3 in src/a.py"), "a find record cites")
        self.assertTrue(self.t.write_record("20261230-1200_find_c.md", "It is a story.")["ok"])   # 2 asks, then kept
        self.assertTrue(self.t.write_record("20261230-1200_log_c.md", "Did the work.")["ok"])     # logs: no rule


class Unquoted(Base):                                          # 2026-12-30: "file:42" with no words, in a find
    def test_a_find_record_needs_quotes(self):
        self.t.call("read", {"path": "src/a.py"})
        r = self.t.write_record("20261230-1200_find_a.md", "It counts (src/a.py:3).")
        self.refused(r, "these citations have no quoted words: src/a.py:3")
        self.assertIn('src/a.py:12 "the words on line 12, exactly"', r["reason"])
        self.assertTrue(self.t.write_record("20261230-1200_find_b.md", 'It counts (src/a.py:3 "three").')["ok"])
        self.assertTrue(self.t.write_record("20261230-1200_log_c.md", "Changed src/a.py:3.")["ok"])     # logs: free


class ReadChunks(Base):                                         # 2026-12-31: token cap after one big read
    def test_long_lines_are_cut_by_characters(self):
        (self.root / "long.txt").write_text("".join(f"{'x' * 200}\n" for _ in range(100)))
        r = self.t.read("long.txt")
        n = len(r["text"].splitlines())
        self.assertLess(n, 100)
        self.assertLessEqual(len(r["text"]), rt.MAX_CHARS)
        self.assertIn(f"read again with start={n + 1}", r["note"])

    def test_one_huge_line_is_still_sent(self):
        (self.root / "huge.txt").write_text("y" * (rt.MAX_CHARS * 2) + "\nz\n")
        r = self.t.read("huge.txt")
        self.assertEqual(len(r["text"].splitlines()), 1)
        self.assertIn("start=2", r["note"])


class RecordKind(Base):                                        # 2026-12-30: a find card's record came as "log"
    def test_the_kind_is_set_from_outside(self):
        t = rt.Tools(str(self.root), "builder", record_kind="find")
        r = t.write_record("20261230-notime_log_open-todos.md", 'src/a.py:3 "three"')
        self.assertTrue(r["ok"])                               # 2027-01-01 (card 19): fixed, not refused
        self.assertEqual(r["path"], ".ai/records/builder/20261230-notime_find_open-todos.md")
        self.assertIn("the kind is find, not log", r["note"])
        self.assertTrue(t.write_record("20261230-notime_find_open-todos-2.md", 'src/a.py:3 "three"')["ok"])
        self.assertTrue(self.t.write_record("20261230-notime_log_x.md", "free")["ok"])           # unset: any kind


class ProposeDiff(Base):
    DIFF = "--- a/src/a.py\n+++ b/src/a.py\n@@ -1 +1 @@\n-one\n+uno\n"

    def test_saved_never_applied(self):
        r = self.t.propose_diff(self.DIFF)
        self.assertEqual(r, {"ok": True, "path": ".ai/proposals/builder/1.diff", "files": ["src/a.py"]})
        saved = (self.root / ".ai" / "proposals" / "builder" / "1.diff").read_text()
        self.assertEqual(saved, "--- a/src/a.py\n+++ b/src/a.py\n@@ -1,4 +1,4 @@\n-one\n+uno\n two\n three\n four\n")
        self.assertEqual((self.root / "src" / "a.py").read_text(), "one\ntwo\nthree\nfour\n")   # never applied
        other = "--- a/src/a.py\n+++ b/src/a.py\n@@ -2 +2 @@\n-two\n+dos\n"
        self.assertEqual(self.t.propose_diff(other)["path"], ".ai/proposals/builder/2.diff")
        self.assertEqual((self.root / "src" / "a.py").read_text(), "one\ntwo\nthree\nfour\n")   # untouched

    def test_a_bad_record_name_says_which_part(self):                  # 2026-12-30: 6 tries, never told why
        # 2027-01-01 (card 19): fixable names are fixed and saved; the note says how
        today = time.strftime("%Y%m%d")
        cases = {"20261230-notime_log_window_control.md": ("20261230-notime_log_window-control.md", "a-z, 0-9"),
                 "20261230_log_x.md": ("20261230-notime_log_x.md", "added the time"),
                 "20261230-1200_note_x.md": ("20261230-1200_log_note-x.md", "added the kind"),
                 "20261230-1200_log_y.txt": ("20261230-1200_log_y-txt.md", "added .md"),
                 "notes.md": (f"{today}-notime_log_notes.md", "added the date")}
        for name, (want, words) in cases.items():
            r = self.t.write_record(name, "x")
            self.assertTrue(r["ok"], (name, r))
            self.assertEqual(r["path"], f".ai/records/builder/{want}")
            self.assertIn(words, r["note"])
        for name in ("", "20261230-notime_log_.md", "   "):                        # unfixable: refused with why
            r = self.t.write_record(name, "x")
            self.assertIs(r["ok"], False)
            self.assertIn("can't be fixed", r["reason"]) if name.strip() else None

    def test_the_same_diff_twice_is_saved_once(self):                  # 2026-12-30: 3 copies of one diff
        first = self.t.propose_diff(self.DIFF)
        again = self.t.propose_diff(self.DIFF.replace("@@ -1 +1 @@", "@@"))      # same change, other header
        self.assertEqual((again["ok"], again["path"]), (True, first["path"]))
        self.assertIn("already saved", again["note"])
        self.assertEqual(len(list((self.root / ".ai" / "proposals" / "builder").iterdir())), 1)

    def test_a_diff_that_does_not_apply_is_not_saved(self):            # 2026-12-30: the first real run's diff
        r = self.t.propose_diff("--- a/src/a.py\n+++ b/src/a.py\n@@\n-uno\n+one\n")
        self.refused(r, "is not in the file")
        self.assertIn("nothing was saved", r["reason"])
        r = self.t.propose_diff("--- a/src/a.py\n+++ b/src/a.py\n@@ -1 +1 @@\n-ONE\n+uno\n")
        self.assertIn("at line 1 the file has 'one' but the diff expects 'ONE'", r["reason"])
        self.assertFalse((self.root / ".ai" / "proposals").exists())

    def test_not_a_diff(self):
        self.refused(self.t.propose_diff("just words"), "diff")
        self.refused(self.t.propose_diff(None), "diff")


class WritesElsewhere(Base):                                   # 2026-12-30: an agent job only READS the project
    def test_records_and_diffs_go_to_out(self):
        out = self.root.parent / "job-out"
        t = rt.Tools(str(self.root), "builder", out=str(out))
        before = sorted(str(p) for p in self.root.rglob("*"))
        self.assertTrue(t.write_record("20261230-1200_log_x.md", "hello")["ok"])
        r = t.propose_diff(ProposeDiff.DIFF)
        self.assertEqual((r["ok"], r["path"]), (True, ".ai/proposals/builder/1.diff"))
        self.assertTrue((out / ".ai" / "proposals" / "builder" / "1.diff").is_file())
        self.assertTrue((out / ".ai" / "records" / "builder" / "20261230-1200_log_x.md").is_file())
        self.assertEqual(sorted(str(p) for p in self.root.rglob("*")), before)          # the project: untouched
        self.assertIn("already saved", t.propose_diff(ProposeDiff.DIFF)["note"])
        self.assertIn("the file has 'one' but the diff expects 'nope'", t.propose_diff(ProposeDiff.DIFF.replace("-one", "-nope"))["reason"])


class Dispatch(Base):
    def test_calls_by_name_and_logs_every_call(self):
        self.assertEqual(self.t.call("read", {"path": "src/a.py", "start": 4})["text"], "4: four")
        self.refused(self.t.call("shell", {"cmd": "ls"}), "unknown tool")
        self.refused(self.t.call("read", ["src/a.py"]), "arguments")
        self.refused(self.t.call("read", {"file": "src/a.py"}), "arguments")   # a wrong argument name
        self.assertEqual([(e["tool"], e["ok"]) for e in self.t.log],
                         [("read", True), ("shell", False), ("read", False), ("read", False)])

    def test_step_cap(self):
        t = rt.Tools(str(self.root), "builder", max_calls=2)
        t.call("glob", {"pattern": "*"})
        t.call("glob", {"pattern": "*"})
        self.refused(t.call("glob", {"pattern": "*"}), "step cap")
        self.assertEqual(len(t.log), 3)

    def test_never_raises(self):
        for name, args in (("grep", {"pattern": None}), ("glob", {"pattern": 3}), ("read", {"path": None}),
                           ("write_record", {"name": None, "text": None}), ("propose_diff", {"text": 1})):
            self.assertIs(self.t.call(name, args)["ok"], False, name)


if __name__ == "__main__":
    unittest.main()
