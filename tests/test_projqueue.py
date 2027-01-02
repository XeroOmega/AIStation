import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from aistation import kit, projqueue as pq, roles


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.t = Path(self.tmp.name)
        self.cfg = mock.patch.object(roles, "CONFIG", self.t / "state" / "config.json")
        self.cfg.start()
        self.proj = self.t / "MyGame"
        (self.proj / ".ai" / "offline").mkdir(parents=True)
        self.kit = mock.patch.object(kit, "projects_here", return_value=[self.proj])
        self.kit.start()

    def tearDown(self):
        self.kit.stop()
        self.cfg.stop()
        self.tmp.cleanup()

    def card(self, name, text):
        p = self.proj / ".ai" / "offline" / name
        p.write_text(text)
        return p


class Parse(Base):
    def test_defaults_and_a_settings_line(self):
        self.assertEqual(pq.parse("find the bug"), ({"record_kind": "find"}, "find the bug"))
        p, text = pq.parse('<!-- aistation: {"review": "debugger", "project": "x", "card": "y"} -->\nthe card')
        self.assertEqual((p, text), ({"record_kind": "find", "review": "debugger"}, "the card"))

    def test_broken(self):
        with self.assertRaises(ValueError) as e:
            pq.parse("<!-- aistation: {nope} -->\nx")
        self.assertIn("isn't JSON", str(e.exception))
        with self.assertRaises(ValueError):
            pq.parse("<!-- aistation: [1] -->\nx")
        with self.assertRaises(ValueError) as e:
            pq.parse("   \n")
        self.assertIn("empty", str(e.exception))


class Queue(Base):
    def fake_ask(self, calls, state="done"):
        def ask(jtype, params, project, progress):
            calls.append((jtype, params))
            out = Path(project) / "aistation-output"
            out.mkdir(parents=True)
            (out / "agent-x_result.json").write_text("{}")
            return {"state": state, "reason": "made on pc1", "files": [str(out / "agent-x_result.json")]}
        return ask

    def test_selection_and_status(self):
        self.card("a.md", "one")
        self.assertEqual(pq.status(), [{"path": str(self.proj), "name": "MyGame", "selected": False, "cards": 1,
                                        "pending": 1}])
        pq.set_selected([self.proj])
        self.assertTrue(pq.status()[0]["selected"])

    def test_runs_pending_cards_and_files_results(self):
        self.card("a.md", "find one")
        self.card("b.md", '<!-- aistation: {"review": "debugger"} -->\nreview two')
        pq.set_selected([self.proj])
        calls = []
        self.assertEqual(pq.main(ask=self.fake_ask(calls)), 2)
        self.assertEqual([c[1]["card"] for c in calls], ["find one", "review two"])
        self.assertEqual(calls[0], ("agent", {"record_kind": "find", "project": "MyGame", "card": "find one"}))
        self.assertEqual(calls[1][1]["review"], "debugger")
        res = self.proj / ".ai" / "offline" / "results" / "a"
        self.assertTrue((res / "agent-x_result.json").exists())
        self.assertFalse((res / "aistation-output").exists())
        self.assertEqual(json.loads((res / "done.json").read_text())["state"], "done")
        self.assertEqual(pq.status()[0]["pending"], 0)
        self.assertEqual(pq.main(ask=self.fake_ask(calls)), 0)             # nothing left: nothing sent again
        self.assertTrue((pq.state_dir() / "DONE").exists())

    def test_a_changed_card_runs_again(self):
        c = self.card("a.md", "one")
        pq.set_selected([self.proj])
        pq.main(ask=self.fake_ask([]))
        later = time.time() + 5
        c.write_text("one, changed")
        os.utime(c, (later, later))
        self.assertEqual([p.name for p in pq.pending(self.proj)], ["a.md"])

    def test_stop_and_failures(self):
        self.card("a.md", "one")
        self.card("b.md", "<!-- aistation: {bad} -->\nx")
        pq.set_selected([self.proj])
        pq.state_dir().mkdir(parents=True)
        (pq.state_dir() / "STOP").touch()
        self.assertEqual(pq.main(ask=self.fake_ask([])), 0)
        (pq.state_dir() / "STOP").unlink()

        def boom(*a, **k):
            raise ValueError("agent jobs take no setting 'x'")
        self.assertEqual(pq.main(ask=boom), 2)
        a = json.loads((self.proj / ".ai/offline/results/a/done.json").read_text())
        b = json.loads((self.proj / ".ai/offline/results/b/done.json").read_text())
        self.assertEqual((a["state"], b["state"]), ("failed", "refused"))
        log = (pq.state_dir() / "queue.log").read_text()
        self.assertIn("stopped by STOP", log)
        self.assertIn("a.md: failed: agent jobs take no setting 'x'", log)

    def test_unselected_projects_are_left_alone(self):
        self.card("a.md", "one")
        self.assertEqual(pq.main(ask=self.fake_ask([])), 0)


if __name__ == "__main__":
    unittest.main()
