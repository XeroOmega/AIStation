"""M23: the run report (tests by Claude, 2026-12-30; the module is the model's)."""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from aistation import agent_report as ar  # noqa: E402

EVENTS = [
    {"t": 0.0, "event": "start", "task": "Fix the bug.\nSecond line."},
    {"t": 1.5, "event": "reply", "step": 1, "content": None, "tool_calls": ["glob", "search"]},
    {"t": 1.5, "event": "tool", "name": "glob", "args": {"pattern": "**/*.cs"}, "ok": True},
    {"t": 1.6, "event": "tool", "name": "search", "args": {"pattern": "x"}, "ok": False,
     "reason": "the role builder may not use 'search'"},
    {"t": 3.0, "event": "reply", "step": 2, "content": "Done | ok\nbye", "tool_calls": []},
    {"t": 3.0, "event": "stop", "stopped": "done", "ok": True},
]
RESULT = {"ok": True, "answer": "All done.\nSee the diff.", "stopped": "done", "steps": 2, "tokens": 900,
          "seconds": 3.0, "role": "builder", "calls": 2}


def log_text(events):
    return "\n".join(json.dumps(e) for e in events) + "\n"


class ReadLog(unittest.TestCase):
    def test_parses_and_counts_bad_lines(self):
        text = log_text(EVENTS[:2]) + "\nnot json\n[1, 2]\n{\"no_event\": 1}\n" + log_text(EVENTS[2:3])
        r = ar.read_log(text)
        self.assertEqual(r["events"], EVENTS[:3])
        self.assertEqual(r["bad"], 3)
        self.assertEqual(ar.read_log(""), {"events": [], "bad": 0})


class Summary(unittest.TestCase):
    def test_counts(self):
        s = ar.summary(EVENTS)
        self.assertEqual(s, {"calls": 2, "refused": 1, "by_tool": {"glob": 1, "search": 1}, "replies": 2,
                             "seconds": 3.0, "stopped": "done"})
        self.assertEqual(list(ar.summary(EVENTS)["by_tool"]), ["glob", "search"])

    def test_empty(self):
        self.assertEqual(ar.summary([]), {"calls": 0, "refused": 0, "by_tool": {}, "replies": 0, "seconds": 0.0,
                                          "stopped": None})


class Report(unittest.TestCase):
    def test_the_whole_report(self):
        want = "\n".join([
            "# Run report",
            "Role: builder | done: done | steps 2 | tokens 900 | 3.0 s",
            "",
            "## Task",
            "> Fix the bug.",
            "> Second line.",
            "",
            "## Steps",
            "| t | step | what | detail |",
            "|---|---|---|---|",
            "| 1.5 | 1 | says | (only tool calls) |",
            '| 1.5 |  | glob | {"pattern": "**/*.cs"} |',
            "| 1.6 |  | search REFUSED | {\"pattern\": \"x\"}: the role builder may not use 'search' |",
            "| 3.0 | 2 | says | Done \\| ok bye |",
            "",
            "## Summary",
            "- tool calls: 2 (1 refused)",
            "- by tool: glob 1, search 1",
            "- replies: 2",
            "",
            "## Answer",
            "> All done.",
            "> See the diff.",
        ]) + "\n"
        self.assertEqual(ar.report(EVENTS, RESULT), want)

    def test_without_a_result_and_with_bad_lines(self):
        r = ar.report(EVENTS[:1], bad=2)
        self.assertTrue(r.startswith("# Run report\n\n## Task\n> Fix the bug.\n"), r)
        self.assertIn("- by tool: none\n", r)
        self.assertIn("- unreadable log lines: 2\n", r)
        self.assertNotIn("## Answer", r)
        self.assertTrue(r.endswith("\n") and not r.endswith("\n\n"))

    def test_stopped_and_missing_keys(self):
        r = ar.report([], {"ok": False, "stopped": "step cap reached (5 steps)"})
        self.assertIn("Role: ? | stopped: step cap reached (5 steps) | steps ? | tokens ? | ? s\n", r)
        self.assertIn("## Task\n> (no start event)\n", r)
        self.assertNotIn("## Answer", r)

    def test_long_cells_are_cut(self):
        long = {"t": 1.0, "event": "tool", "name": "propose_diff", "args": {"text": "x" * 500}, "ok": True}
        row = [l for l in ar.report([long]).splitlines() if l.startswith("| 1.0")][0]
        cell = row.split(" | ")[3].rstrip(" |")
        self.assertEqual(len(cell), 120)
        self.assertTrue(cell.endswith("..."))


class Broken(unittest.TestCase):                                    # Claude's review probes
    def test_a_broken_log_never_crashes(self):
        ev = [{"t": "soon", "event": "start", "task": 42},
              {"t": None, "event": "reply", "step": 1, "content": ["a", "b"], "tool_calls": []},
              {"t": 2.0, "event": "tool", "name": "read", "args": {"path": "x"}, "ok": False, "reason": "no\r\nway"}]
        self.assertEqual(ar.summary(ev)["seconds"], 2.0)
        r = ar.report(ev, {"ok": False, "role": None, "stopped": "the role could not be loaded: x"})
        self.assertIn("Role: ? | stopped:", r)
        self.assertIn("> 42\n", r)
        self.assertIn("no way |", r)
        self.assertNotIn("\r", r)


class ReportFile(unittest.TestCase):
    def test_from_a_file(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "run.jsonl")
            with open(p, "w", encoding="utf-8") as f:
                f.write(log_text(EVENTS) + "oops\n")
            r = ar.report_file(p, RESULT)
            self.assertEqual(r, ar.report(EVENTS, RESULT, bad=1))
            missing = os.path.join(d, "none.jsonl")
            self.assertEqual(ar.report_file(missing), f"# Run report\n\n(no log at {missing})\n")


if __name__ == "__main__":
    unittest.main()
