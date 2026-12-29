"""Power: the awake rule (fake clock, fake inhibitor), Wake-on-LAN packets, wake-and-wait, and the lease API."""
import os
import json
import pathlib
import shutil
import socket
import sys
import tempfile
import threading
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from aistation import daemon, power, team  # noqa: E402
from aistation.node_api import NodeClient, NodeError  # noqa: E402
from tests.fake_ollama import FakeOllama  # noqa: E402

MAC = "02:00:00:00:00:30"


class FakeInhibitor:
    def __init__(self, works=True):
        self.held, self.works, self.error, self.count = False, works, None, 0

    def acquire(self):
        if not self.works:
            self.error = "Failed to inhibit: Access denied"
            return False
        self.held, self.count = True, self.count + 1
        return True

    def release(self):
        self.held = False


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class LogToTemp(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.saved_log = team.LOG
        team.LOG = pathlib.Path(self.tmp.name) / "actions.log"

    def tearDown(self):
        team.LOG = self.saved_log
        self.tmp.cleanup()


class AwakeRule(LogToTemp):
    def make(self, works=True, block=True, idle=10):
        self.loaded = {"gpu": {}, "cpu": {}}
        self.clock, self.inh = Clock(), FakeInhibitor(works)
        return power.Power(lambda: self.loaded, self.inh, self.clock,
                           config=lambda: {"idle_minutes": idle, "block_sleep": block})

    def woken(self, after=30, using=None):
        self.slept, self.unloaded = [], []
        self.loaded = {"gpu": {}, "cpu": {}}
        self.clock, self.inh = Clock(), FakeInhibitor()
        self.using = using or [False]
        return power.Power(lambda: self.loaded, self.inh, self.clock,
                           config=lambda: {"idle_minutes": 10, "block_sleep": True, "sleep_after_work_minutes": after},
                           unload=lambda: self.unloaded.append(1), sleep_now=lambda: self.slept.append(1),
                           user_active=lambda: self.using[0])

    def test_after_work_a_woken_machine_unloads_and_sleeps_once(self):
        p = self.woken()
        lid = p.lease(10, note="ai-wake: pc1")
        self.assertTrue(p.check()["woken_for_work"])
        with p.working():                                    # a job runs; its model stays loaded afterwards
            self.loaded["gpu"] = {"helper-gemma4:latest": {}}
            self.clock.t += 600
        p.lease(0, lid)
        self.clock.t += 29 * 60
        s = p.check()
        self.assertEqual((s["sleep_after_work_left_s"], self.slept), (60, []))
        self.assertTrue(s["blocking"])                       # the loaded model still holds the block
        self.clock.t += 61
        s = p.check()
        self.assertEqual((self.unloaded, self.slept, s["slept"]), ([1], [1], True))
        self.assertFalse(self.inh.held)                      # released, or the suspend would be refused
        self.clock.t += 3600                                 # resumed later (e.g. its user woke it): never again
        self.loaded["gpu"] = {}
        self.assertFalse(p.check()["woken_for_work"])
        self.clock.t += 3600
        p.check()
        self.assertEqual(self.slept, [1])

    def test_never_sleeps_unless_woken_for_work(self):
        p = self.woken()
        p.lease(5, note="stay awake please")
        with p.working():
            self.clock.t += 60
        self.clock.t += 5 * 3600
        s = p.check()
        self.assertEqual((s["woken_for_work"], s["sleep_after_work_left_s"], self.slept), (False, None, []))

    def test_queued_jobs_keep_it_up(self):
        p = self.woken()
        p.lease(1, note="ai-wake: pc1")
        p.pending = lambda: 1                                # a job waits (e.g. behind a loaded model)
        self.clock.t += 5 * 3600
        self.assertEqual((p.check()["sleep_after_work_left_s"], self.slept), (30 * 60, []))
        p.pending = lambda: 0
        self.clock.t += 30 * 60 + 1
        p.check()
        self.assertEqual(self.slept, [1])

    def test_a_person_using_it_ends_the_mark(self):
        p = self.woken()
        p.lease(10, note="ai-wake: pc1")
        self.using[0] = True
        self.assertFalse(p.check()["woken_for_work"])
        self.using[0] = False
        self.clock.t += 5 * 3600
        p.check()
        self.assertEqual(self.slept, [])

    def test_new_work_restarts_the_clock_and_zero_turns_it_off(self):
        p = self.woken()
        p.lease(1, note="ai-wake: pc1")
        self.clock.t += 60 + 25 * 60
        p.check()
        with p.working():
            self.clock.t += 60
        self.clock.t += 25 * 60
        self.assertEqual(p.check()["sleep_after_work_left_s"], 5 * 60)
        off = self.woken(after=0)
        off.lease(1, note="ai-wake: pc1")
        self.clock.t += 5 * 3600
        off.check()
        self.assertEqual(self.slept, [])

    def test_sleep_setting_is_read_and_checked(self):
        saved = power.CONFIG
        power.CONFIG = pathlib.Path(self.tmp.name) / "config.json"
        try:
            for v, want in ((45, 45), (0, 0), (-1, 30), (True, 30), ("x", 30)):
                power.CONFIG.write_text(json.dumps({"sleep_after_work_minutes": v}))
                self.assertEqual(power.settings()["sleep_after_work_minutes"], want, v)
        finally:
            power.CONFIG = saved

    def test_idle_machine_may_sleep(self):
        p = self.make()
        self.assertFalse(p.check()["blocking"])
        self.assertFalse(self.inh.held)

    def test_loaded_model_blocks_then_grace_then_sleep(self):
        p = self.make(idle=10)
        self.loaded["gpu"] = {"helper-gemma4:latest": {}}
        s = p.check()
        self.assertTrue(s["blocking"])
        self.assertEqual(s["reasons"], ["helper-gemma4:latest loaded on the GPU"])
        self.loaded["gpu"] = {}
        self.clock.t += 60
        s = p.check()
        self.assertTrue(s["blocking"])                      # still in the 10 minute grace (from when last seen busy)
        self.assertEqual(s["idle_left_s"], 540)
        self.clock.t += 539
        self.assertTrue(p.check()["blocking"])
        self.clock.t += 2
        self.assertFalse(p.check()["blocking"])
        self.assertFalse(self.inh.held)
        log = team.LOG.read_text()
        self.assertIn("power: blocking sleep (helper-gemma4:latest loaded on the GPU)", log)
        self.assertIn("power: sleep allowed again (idle)", log)

    def test_block_is_taken_once_not_every_check(self):
        p = self.make()
        self.loaded["cpu"] = {"helper-qwen36-cpu:latest": {}}
        for _ in range(5):
            p.check()
        self.assertEqual(self.inh.count, 1)

    def test_lease_holds_and_expires(self):
        p = self.make(idle=0)
        lid = p.lease(5, note="bench")
        s = p.check()
        self.assertTrue(s["blocking"])
        self.assertIn(f"lease {lid} (bench)", s["reasons"])
        self.clock.t += 5 * 60 + 1
        self.assertFalse(p.check()["blocking"])

    def test_lease_renew_and_end(self):
        p = self.make(idle=0)
        lid = p.lease(1)
        self.clock.t += 50
        self.assertEqual(p.lease(10, lid), lid)            # renewed
        self.clock.t += 120
        self.assertTrue(p.check()["blocking"])
        p.lease(0, lid)                                    # ended early
        self.assertFalse(p.check()["blocking"])
        with self.assertRaises(ValueError):
            p.lease(10_000)

    def test_work_in_progress_blocks(self):
        p = self.make(idle=0)
        with p.working():
            self.assertTrue(p.check()["blocking"])
            self.assertIn("1 load(s) in progress", p.check()["reasons"])
        self.assertFalse(p.check()["blocking"])

    def test_switched_off_never_blocks(self):
        p = self.make(block=False)
        self.loaded["gpu"] = {"m": {}}
        self.assertFalse(p.check()["blocking"])

    def test_refused_block_is_reported_not_hidden(self):
        p = self.make(works=False)
        self.loaded["gpu"] = {"m": {}}
        s = p.check()
        self.assertFalse(s["blocking"])
        self.assertIn("Access denied", s["error"])

    def test_ollama_down_counts_as_nothing_loaded(self):
        p = power.Power(lambda: 1 / 0, FakeInhibitor(), Clock(), config=lambda: power.DEFAULTS)
        self.assertFalse(p.check()["blocking"])


class RealInhibitor(unittest.TestCase):
    @unittest.skipUnless(shutil.which("systemd-inhibit"), "no systemd-inhibit")
    def test_acquire_and_release_cleanly_either_way(self):
        i = power.Inhibitor("AIStation test (released at once)")
        ok = i.acquire()
        try:
            self.assertEqual(ok, i.held)
            if not ok:
                self.assertTrue(i.error)                   # e.g. no system bus in a sandbox: said, not hidden
        finally:
            i.release()
        self.assertFalse(i.held)


class Sessions(unittest.TestCase):
    """user_active() from logind: who counts as using this machine."""
    SHOW = ("Id=2\nName=ann\nClass=user\nType=wayland\nRemote=no\nActive=yes\nState=active\nLockedHint=no\n"
            "IdleHint=no\n\nId=c1\nName=cosmic-greeter\nClass=greeter\nType=wayland\nRemote=no\nActive=no\n"
            "State=online\nLockedHint=no\nIdleHint=no\n")

    def s(self, **kw):
        base = {"Name": "ann", "Class": "user", "Type": "wayland", "Remote": "no", "Active": "yes", "State": "active",
                "LockedHint": "no", "IdleHint": "no"}
        base.update(kw)
        return base

    def test_parse_blocks(self):
        got = power.parse_sessions(self.SHOW)
        self.assertEqual([g["Id"] for g in got], ["2", "c1"])
        self.assertEqual(got[1]["Class"], "greeter")

    def test_who_counts(self):
        self.assertEqual(power.in_use([self.s()]), ["ann (wayland)"])
        self.assertEqual(power.in_use([self.s(LockedHint="yes")]), [])            # locked: away
        self.assertEqual(power.in_use([self.s(IdleHint="yes")]), [])              # idle: away
        self.assertEqual(power.in_use([self.s(Active="no", State="online")]), [])  # another seat user in front
        self.assertEqual(power.in_use([self.s(Class="greeter")]), [])             # the login screen
        self.assertEqual(power.in_use([self.s(Class="background")]), [])          # services, cron
        self.assertEqual(power.in_use([self.s(State="closing")]), [])             # logging out
        self.assertEqual(power.in_use([self.s(Remote="yes", Active="no", Type="tty")]), ["ann (remote)"])  # SSH
        self.assertEqual(power.in_use([self.s(Remote="yes", Type="tty", IdleHint="yes")]), [])

    def test_user_active_runs_loginctl(self):
        calls = []

        def fake(*args):
            calls.append(args)
            return "2 1000 ann seat0 tty2\nc1 990 cosmic-greeter seat0 tty1\n" if args[0] == "list-sessions" \
                else self.SHOW
        with mock.patch.object(power, "_loginctl", fake):
            self.assertTrue(power.user_active())
        self.assertEqual(calls[1][:3], ("show-session", "2", "c1"))
        with mock.patch.object(power, "_loginctl", lambda *a: ""):
            self.assertFalse(power.user_active())                                 # nobody logged in

    def test_cant_tell_means_in_use(self):
        """loginctl failing -> raises -> the after-work sleep treats the machine as in use (never sleeps)."""
        with mock.patch.object(power, "_loginctl", side_effect=OSError("no bus")):
            self.assertRaises(OSError, power.user_active)

    def test_power_has_its_thread_methods(self):
        """2026-12-29: run_forever / close had slid under suspend(); the daemon's start would have crashed."""
        self.assertTrue(callable(getattr(power.Power, "run_forever", None)))
        self.assertTrue(callable(getattr(power.Power, "close", None)))
        p = power.Power(lambda: {}, FakeInhibitor(), Clock(), config=lambda: power.DEFAULTS)
        stop = threading.Event()
        stop.set()
        p.run_forever(every=0, stop=stop)
        p.close()


class WakeOnLan(LogToTemp):
    def test_magic_packet(self):
        p = power.magic_packet(MAC)
        self.assertEqual(len(p), 102)
        self.assertEqual(p[:6], b"\xff" * 6)
        self.assertEqual(p[6:12], bytes.fromhex("020000000030"))
        self.assertEqual(p[6:], p[6:12] * 16)
        self.assertEqual(power.magic_packet(MAC.replace(":", "-").upper()), p)
        for bad in ("", "02:00:00:00:00", "zz:00:00:00:00:30", None):
            with self.assertRaises(ValueError):
                power.magic_packet(bad)

    def test_send_reaches_a_listener(self):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.bind(("127.0.0.1", 0))
        s.settimeout(2)
        self.addCleanup(s.close)
        port = s.getsockname()[1]
        sent = power.send_wol(MAC, targets=("127.0.0.1",), ports=(port,))
        self.assertEqual(sent, [f"127.0.0.1:{port}"])
        self.assertEqual(s.recvfrom(200)[0], power.magic_packet(MAC))

    def _client(self, answers):
        class C:
            host = "192.168.1.30"

            def ping(self, timeout=3):
                return answers.pop(0) if answers else False
        return C()

    def _patch_send(self):
        sent = []
        real = power.send_wol
        power.send_wol = lambda mac, *a, **k: sent.append(mac) or ["x"]
        self.addCleanup(setattr, power, "send_wol", real)
        return sent

    def test_already_awake_sends_nothing(self):
        sent = self._patch_send()
        self.assertTrue(power.wake_and_wait(self._client([True]), MAC, sleep=lambda s: None))
        self.assertEqual(sent, [])

    def test_wakes_and_waits_until_it_answers(self):
        sent = self._patch_send()
        seen = []
        ok = power.wake_and_wait(self._client([False, False, False, True]), MAC, sleep=lambda s: None,
                                 progress=seen.append)
        self.assertTrue(ok)
        self.assertEqual(sent, [MAC])
        self.assertEqual(len(seen), 3)
        self.assertIn("sent wake-on-LAN to 192.168.1.30", team.LOG.read_text())

    def test_resends_and_gives_up(self):
        sent = self._patch_send()
        self.assertFalse(power.wake_and_wait(self._client([]), MAC, timeout=30, every=3, sleep=lambda s: None))
        self.assertEqual(len(sent), 3)                     # at 0 s, 15 s and 30 s

    def test_unknown_mac_is_a_clear_error(self):
        with self.assertRaisesRegex(RuntimeError, "MAC isn't known"):
            power.wake_and_wait(self._client([False]), "", sleep=lambda s: None)


class LeaseApi(LogToTemp):
    def test_power_and_lease_over_the_api(self):
        g, c = FakeOllama(), FakeOllama()
        self.addCleanup(g.close)
        self.addCleanup(c.close)
        pw = power.Power(lambda: {"gpu": {}, "cpu": {}}, FakeInhibitor(), Clock(),
                         config=lambda: {"idle_minutes": 0, "block_sleep": True})
        srv = daemon.make_server("127.0.0.1", 0, b"p" * 64, daemon.Node(g.url, c.url, power=pw))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        cl = NodeClient("127.0.0.1", srv.server_address[1], b"p" * 64)
        self.assertFalse(cl.power()["blocking"])
        r = cl.lease(30, note="task")
        self.assertTrue(r["power"]["blocking"])
        self.assertIn(r["id"], cl.power()["leases"])
        self.assertTrue(cl.info()["power"]["blocking"])
        cl.lease(0, r["id"])
        self.assertFalse(cl.power()["blocking"])
        with self.assertRaises(NodeError) as e:
            cl.lease(99999)
        self.assertEqual(e.exception.code, 400)


if __name__ == "__main__":
    unittest.main()
