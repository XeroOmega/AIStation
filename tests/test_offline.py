import json
import tempfile
import time
import unittest
from pathlib import Path

from aistation import offline

FAKE = '''import json, pathlib, time
q = pathlib.Path("queue"); q.mkdir(exist_ok=True)
(q / "state.json").write_text(json.dumps({"a": {"state": "running pass 1", "passes": 0, "approved": 0}}))
for _ in range(600):
    if pathlib.Path("STOP").exists():
        (q / "overnight.log").write_text("stopped by the STOP file\\n")
        break
    time.sleep(0.05)
'''


class Offline(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.r = Path(self.tmp.name)
        (self.r / "fakequeue.py").write_text(FAKE)
        (self.r / "queue.json").write_text(json.dumps([{"card": "a"}, {"card": "b"}]))

    def tearDown(self):
        offline.stop_now(self.r, "fakequeue.py")
        for h in list(offline._STARTED):
            h.wait(5)
            offline._STARTED.remove(h)
        self.tmp.cleanup()

    def wait(self, cond, s=5):
        t = time.time() + s
        while time.time() < t:
            if cond():
                return True
            time.sleep(0.05)
        return False

    def test_nothing_there(self):
        st = offline.status(self.r / "nope", "fakequeue.py")
        self.assertEqual((st["ready"], st["running"], st["cards"]), (False, None, []))
        ok, why = offline.start(self.r / "nope", "fakequeue.py")
        self.assertFalse(ok)
        self.assertIn("there is no queue here", why)

    def test_pending_before_a_start(self):
        st = offline.status(self.r, "fakequeue.py")
        self.assertEqual([(c["card"], c["state"]) for c in st["cards"]], [("a", "pending"), ("b", "pending")])
        self.assertFalse(offline.stop_now(self.r, "fakequeue.py")[0])

    def test_start_then_stop_safely(self):
        ok, pid = offline.start(self.r, "fakequeue.py")
        self.assertTrue(ok, pid)
        self.assertTrue(self.wait(lambda: offline.running(self.r, "fakequeue.py")))
        self.assertEqual(offline.start(self.r, "fakequeue.py"), (False, "the queue is already running"))
        self.assertTrue(self.wait(lambda: offline.status(self.r, "fakequeue.py")["cards"][0]["state"] == "running pass 1"))
        offline.stop(self.r)
        self.assertTrue(offline.status(self.r, "fakequeue.py")["stopping"])
        self.assertTrue(self.wait(lambda: not offline.running(self.r, "fakequeue.py")))
        self.assertIn("stopped by the STOP file", offline.status(self.r, "fakequeue.py")["log"][-1])

    def test_a_start_removes_an_old_stop(self):
        (self.r / "STOP").touch()
        offline.start(self.r, "fakequeue.py")
        self.assertFalse((self.r / "STOP").exists())

    def test_stop_now(self):
        offline.start(self.r, "fakequeue.py")
        self.assertTrue(self.wait(lambda: offline.status(self.r, "fakequeue.py")["cards"][0]["state"] == "running pass 1"))
        ok, why = offline.stop_now(self.r, "fakequeue.py")
        self.assertTrue(ok, why)
        self.assertTrue(self.wait(lambda: not offline.running(self.r, "fakequeue.py")))
        self.assertEqual(offline.status(self.r, "fakequeue.py")["cards"][0]["state"],
                         "stopped now (resume runs that pass again)")

    def test_an_old_done_with_new_cards_pending(self):
        (self.r / "queue").mkdir()
        (self.r / "queue" / "DONE").write_text("x")
        self.assertFalse(offline.status(self.r, "fakequeue.py")["done"])
        (self.r / "queue" / "state.json").write_text(json.dumps({"a": {"state": "complete"}, "b": {"state": "gave up"}}))
        self.assertTrue(offline.status(self.r, "fakequeue.py")["done"])

    def test_models(self):
        (self.r / "queue").mkdir()
        (self.r / "queue" / "models.json").write_text(json.dumps({"aifold": True, "qualifying": {"tests": "pass (14 tests)"}}))
        self.assertEqual(offline.status(self.r, "fakequeue.py")["models"],
                         {"coder": "aifold-coder-python", "reviewer": "aifold-debugger-python",
                          "why": "qualifying: pass (14 tests)"})


if __name__ == "__main__":
    unittest.main()
