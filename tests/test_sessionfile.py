import datetime
import json
import tempfile
import unittest
from pathlib import Path

from aistation import sessionfile as sf

MSGS = [{"type": "user", "text": "list the files"},
        {"type": "assistant", "content": [
            {"type": "text", "text": "Looking."},
            {"type": "tool", "name": "shell", "state": {"input": {"command": "ls"},
                                                        "content": [{"type": "text", "text": "a.py\n```x```"}]}},
            {"type": "text", "text": "Two files."}]},
        {"type": "shell"},
        {"type": "assistant", "content": [{"type": "tool", "name": "read", "state": {"input": {"path": "a.py"}}}]},
        5]
NOW = datetime.datetime(2027, 1, 1, 12, 0, 0)


class Convert(unittest.TestCase):
    def test_from_opencode(self):
        d = sf.from_opencode(MSGS, "My session", "ses_1", now=NOW)
        self.assertIsNone(sf.check(d))
        self.assertEqual((d["format"], d["title"], d["source"], d["exported"]),
                         ("aistation-session/1", "My session", {"program": "opencode", "session": "ses_1"},
                          "2027-01-01T12:00:00"))
        self.assertEqual([m["role"] for m in d["messages"]], ["user", "assistant", "assistant"])
        self.assertEqual(d["messages"][1]["text"], "Looking.\n\nTwo files.")
        self.assertEqual(d["messages"][1]["tools"][0]["title"], "▸ shell: ls")
        self.assertIn("a.py", d["messages"][1]["tools"][0]["detail"])

    def test_markdown(self):
        md = sf.to_markdown(sf.from_opencode(MSGS, "My session", now=NOW))
        self.assertTrue(md.startswith("# My session\n"))
        self.assertIn("## You\n\nlist the files", md)
        self.assertIn("- ▸ shell: ls", md)
        self.assertIn("````\ncommand: ls", md)                     # a detail holding ``` gets a longer fence


class Check(unittest.TestCase):
    def test_reasons(self):
        self.assertIn("not a JSON object", sf.check([]))
        self.assertIn("not a session file of format", sf.check({"format": "x"}))
        self.assertIn("messages are missing", sf.check({"format": sf.FORMAT}))
        self.assertIn("message 1 is broken", sf.check({"format": sf.FORMAT, "messages": [{"role": "bot", "text": ""}]}))
        self.assertIn("tools are broken", sf.check({"format": sf.FORMAT,
                                                     "messages": [{"role": "user", "text": "", "tools": 3}]}))


class Files(unittest.TestCase):
    def test_save_never_overwrites_and_loads_back(self):
        with tempfile.TemporaryDirectory() as t:
            d = sf.from_opencode(MSGS, "Fix: the HUD / menu!", now=NOW)
            j1, m1 = sf.save(d, Path(t) / "out")
            j2, _m2 = sf.save(d, Path(t) / "out")
            self.assertEqual(Path(j1).name, "Fix-the-HUD-menu.aistation-session.json")
            self.assertEqual(Path(j2).name, "Fix-the-HUD-menu-2.aistation-session.json")
            self.assertTrue(Path(m1).read_text().startswith("# Fix: the HUD / menu!"))
            back, why = sf.load(j1)
            self.assertIsNone(why)
            self.assertEqual(back, json.loads(json.dumps(d)))
            Path(t, "bad.json").write_text("{")
            self.assertIn("couldn't be read", sf.load(Path(t, "bad.json"))[1])

    def test_file_stem(self):
        self.assertEqual(sf.file_stem(""), "session")
        self.assertEqual(sf.file_stem("***"), "session")
        self.assertEqual(len(sf.file_stem("x" * 100)), 60)


if __name__ == "__main__":
    unittest.main()
