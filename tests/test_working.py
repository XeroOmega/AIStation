"""M19 working mode: what the card is told, "stop all work now", and the card's words."""
import os
import socket
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from aistation import daemon, jobs  # noqa: E402
from tests import test_jobs  # noqa: E402
from tests.test_jobs import wait_for  # noqa: E402


class Work(unittest.TestCase):
    setUp, restore = test_jobs.JobsTest.setUp, test_jobs.JobsTest.restore
    make, node, done = test_jobs.JobsTest.make, test_jobs.JobsTest.node, test_jobs.JobsTest.done

    def test_lists_and_stops_the_work(self):
        cl, j = self.node()
        theirs = cl.submit("selftest", {"seconds": 30, "text": "x"}, dest={"node": "pc1", "profile": "Sam"})
        mine = cl.submit("selftest", {"seconds": 30, "text": "y"}, dest={"node": socket.gethostname()})
        wait_for(lambda: cl.job(theirs["id"])["state"] == "running")
        w = cl.work()
        by = {x["id"]: x for x in w["jobs"]}
        self.assertEqual((by[theirs["id"]]["for"], by[theirs["id"]]["from_here"]), ("Sam", False))
        self.assertTrue(by[mine["id"]]["from_here"])                    # asked here: no card for that one
        with mock.patch("aistation.power.unload_all") as unload:
            got = cl.work_stop()
        self.assertEqual(sorted(got["stopped"]), sorted([theirs["id"], mine["id"]]))
        unload.assert_called_once()
        a, b = self.done(cl, theirs["id"]), self.done(cl, mine["id"])
        me = socket.gethostname()
        self.assertEqual((a["state"], a["reason"]), ("cancelled", f"stopped by {me}'s user (they needed the machine)"))
        self.assertEqual((b["state"], b["reason"]), ("cancelled", f"stopped by {me}'s user (they needed the machine)"))
        self.assertEqual(cl.work()["jobs"], [])

    def test_only_this_machine_may_stop_it(self):
        n = daemon.Node(jobs=self.make(lambda s: []))
        with self.assertRaisesRegex(daemon.ApiError, "only this machine itself"):
            n.work_stop({}, "192.168.1.30")

    def test_a_plain_cancel_keeps_its_old_reason(self):
        cl, j = self.node()
        job = cl.submit("selftest", {"seconds": 30, "text": "x"})
        wait_for(lambda: cl.job(job["id"])["state"] == "running")
        cl.cancel(job["id"])
        self.assertEqual(self.done(cl, job["id"])["reason"], "cancelled while running")


class Durations(unittest.TestCase):
    def setUp(self):
        import tempfile, pathlib
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.f = pathlib.Path(t.name) / "sub" / "durations.json"     # its folder doesn't exist yet

    def test_keeps_the_last_ten_and_the_median(self):
        for s in range(1, 16):
            jobs.record_duration("image", s, self.f)
        jobs.record_duration("image", 0, self.f)                         # ignored
        self.assertEqual(jobs.typical_duration("image", self.f), 10.5)   # 6..15, even count
        jobs.record_duration("image", 100, self.f)                       # 7..15 and 100
        self.assertEqual(jobs.typical_duration("image", self.f), 11.5)
        jobs.record_duration("voice", 3, self.f)
        self.assertEqual(jobs.typical_duration("voice", self.f), 3.0)    # one value
        self.assertIsNone(jobs.typical_duration("take", self.f))

    def test_a_broken_file(self):
        self.f.parent.mkdir(parents=True)
        for bad in ("{not json", "[1, 2]", '{"image": ["x", -1, null]}', '{"image": 5}'):
            self.f.write_text(bad)
            self.assertIsNone(jobs.typical_duration("image", self.f), bad)
            jobs.record_duration("image", 42, self.f)                    # starts fresh
            self.assertEqual(jobs.typical_duration("image", self.f), 42.0, bad)

    def test_eta(self):
        self.assertEqual(jobs.eta_seconds(50, 10, None), 10)
        self.assertEqual(jobs.eta_seconds(20, 10, 999), 40)              # progress wins
        self.assertEqual(jobs.eta_seconds(0, 15, 60), 45)               # before progress: the typical time
        self.assertEqual(jobs.eta_seconds(0, 90, 60), 0)
        self.assertIsNone(jobs.eta_seconds(0, 5, None))


class Spell(unittest.TestCase):
    def test_only_someone_coming_back_during_the_work(self):
        from aistation.idlewatch import CardSpell
        c = CardSpell()
        self.assertFalse(c.step(True, True))       # at the machine when the work came: not interrupted
        self.assertFalse(c.step(True, True))
        self.assertFalse(c.step(True, False))      # stepped away during the work ...
        self.assertTrue(c.step(True, True))        # ... and came back: the card
        self.assertFalse(c.step(True, False))
        self.assertFalse(c.step(True, True))       # once per busy spell
        self.assertFalse(c.step(False, True))      # the work ended
        self.assertFalse(c.step(True, True))       # new work while they're there: still not interrupted
        c2 = CardSpell()
        self.assertFalse(c2.step(True, False))     # woken for work: idle from the start
        self.assertFalse(c2.step(True, None))      # no compositor answer: nothing changes
        self.assertTrue(c2.step(True, True))


class WatchState(unittest.TestCase):
    def test_says_what_it_knows(self):
        from aistation.idlewatch import IdleWatch
        now = [100.0]
        w = IdleWatch(timeout_s=120, clock=lambda: now[0])
        self.assertEqual(w.state()["error"], "not started")
        w.error = None
        w._on("resumed")
        now[0] = 130.0
        s = w.state()
        self.assertEqual((s["seen_idle_yet"], s["last_input_s_ago"], s["idle_after_s"]), (False, 30, 120))
        w._on("idled")
        self.assertEqual((w.state()["seen_idle_yet"], w.state()["idle"]), (True, True))

    def test_the_work_report_says_why_no_card(self):
        n = daemon.Node(jobs=False)
        self.assertEqual(n.card_note, "no card yet")


class VramFree(unittest.TestCase):
    def test_waits_for_the_gpu_to_empty(self):
        from aistation.ui import working
        reads = iter([(9000, 12288), (4000, 12288), (700, 12288)])
        self.assertIsNone(working.vram_free(lambda: next(reads), sleep=lambda s: None))
        self.assertIsNone(working.vram_free(lambda: None, sleep=lambda s: None))            # no NVIDIA GPU
        self.assertEqual(working.vram_free(lambda: (9216, 12288), wait_s=4, sleep=lambda s: None),
                         "the GPU still holds 9.0 GB (check nvidia-smi)")


class Words(unittest.TestCase):
    def test_card_lines(self):
        from aistation.ui import working   # needs gi; the app's machines have it
        self.assertEqual(working.eta_text(None), "time left unknown")
        self.assertEqual(working.eta_text(20), "under a minute left")
        self.assertEqual(working.eta_text(150), "about 2 min left")
        self.assertEqual(working.job_line({"type": "image", "state": "running", "progress": 62, "eta_s": 300}),
                         "image: 62%, about 5 min left")
        self.assertEqual(working.job_line({"type": "image", "state": "queued"}), "image: waiting to start")
        self.assertEqual(working.others({"jobs": [{"from_here": True}, {"from_here": False, "for": "Sam"}]}),
                         [{"from_here": False, "for": "Sam"}])


if __name__ == "__main__":
    unittest.main()
