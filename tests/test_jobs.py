"""M8: jobs on a node (fixed types, queue per slot, states incl. lost, streamed + checked results)."""
import json
import os
import pathlib
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from aistation import daemon, jobs, roles, team, uploads  # noqa: E402
from aistation.node_api import NodeClient, NodeError  # noqa: E402
from tests.fake_ollama import FakeOllama  # noqa: E402

SECRET = b"j" * 64


def wait_for(fn, secs=20):
    end = time.time() + secs
    while time.time() < end:
        v = fn()
        if v:
            return v
        time.sleep(0.05)
    raise AssertionError("timed out")


class JobsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)                 # registered first, so it runs after every close()
        self.d = pathlib.Path(self.tmp.name)
        self.saved = (roles.CONFIG, team.LOG, uploads.DIR)
        roles.CONFIG, team.LOG, uploads.DIR = self.d / "config.json", self.d / "actions.log", self.d / "uploads"
        self.addCleanup(self.restore)
        self.held = {"gpu": [], "cpu": []}

    def restore(self):
        roles.CONFIG, team.LOG, uploads.DIR = self.saved

    def make(self, busy, base=None):
        j = jobs.Jobs(busy, base=base or self.d / "jobs", poll=0.05)
        self.addCleanup(lambda: (j.close(), [w.join(5) for w in j.workers]))
        return j

    def node(self, base=None):
        g, c = FakeOllama(), FakeOllama()
        self.addCleanup(g.close)
        self.addCleanup(c.close)
        g.models["helper-x:latest"] = {"size": 1, "parameters": ""}
        j = self.make(lambda s: self.held[s], base)
        srv = daemon.make_server("127.0.0.1", 0, SECRET, daemon.Node(g.url, c.url, jobs=j))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        return NodeClient("127.0.0.1", srv.server_address[1], SECRET), j

    def done(self, cl, jid):
        return wait_for(lambda: (lambda x: x if x["state"] in jobs.FINAL else None)(cl.job(jid)))

    def test_selftest_runs_and_downloads_checked_never_overwriting(self):
        cl, j = self.node()
        job = cl.submit("selftest", {"seconds": 0, "text": "hello"}, dest={"node": "pc1", "folder": "/x"})
        self.assertEqual((job["state"], job["slot"], job["dest"]["node"]), ("queued", "cpu", "pc1"))
        job = self.done(cl, job["id"])
        self.assertEqual((job["state"], job["progress"]), ("done", 100), job)
        out = job["outputs"][0]
        self.assertEqual(out["name"], "selftest.txt")
        dest = self.d / "project" / "aistation-output"
        p1 = cl.download(job["id"], out, dest, "selftest-1412.txt")
        p2 = cl.download(job["id"], out, dest, "selftest-1412.txt")
        self.assertEqual((p1.name, p2.name), ("selftest-1412.txt", "selftest-1412-1.txt"))
        self.assertEqual(p1.read_text(), "hello\n")
        self.assertEqual(sorted(x.name for x in dest.iterdir()), ["selftest-1412-1.txt", "selftest-1412.txt"])
        listed = cl.jobs()
        self.assertEqual((listed["boot"], listed["jobs"][0]["id"]), (j.boot, job["id"]))
        self.assertEqual(cl.info()["jobs"]["boot"], j.boot)

    def test_damaged_download_saves_nothing(self):
        cl, _ = self.node()
        job = self.done(cl, cl.submit("selftest", {"seconds": 0})["id"])
        bad = dict(job["outputs"][0], sha256="0" * 64)
        dest = self.d / "out"
        with self.assertRaisesRegex(NodeError, "damaged"):
            cl.download(job["id"], bad, dest)
        self.assertEqual(list(dest.iterdir()), [])
        with self.assertRaises(NodeError) as e:                    # only listed outputs can be fetched
            cl.download(job["id"], {"name": "job.json", "size": 1, "sha256": ""}, dest)
        self.assertEqual(e.exception.code, 404)

    def test_bad_requests_say_why(self):
        cl, _ = self.node()
        for args, code, text in ((("rm -rf",), 400, "no job type"), (("selftest", {"seconds": 999}), 400, "0 to 120"),
                                 (("selftest", {"slot": "tpu"}), 400, "cpu or gpu")):
            with self.assertRaises(NodeError) as e:
                cl.submit(*args)
            self.assertEqual(e.exception.code, code)
            self.assertIn(text, str(e.exception))
        with self.assertRaises(NodeError) as e:
            cl.job("job_0000000000000000")
        self.assertEqual(e.exception.code, 404)
        with self.assertRaises(NodeError) as e:
            cl.job("../../secret")
        self.assertEqual(e.exception.code, 404)

    def test_hub_refuses_jobs(self):
        roles.CONFIG.write_text(json.dumps({"roles": ["hub"]}))
        cl, _ = self.node()
        with self.assertRaises(NodeError) as e:
            cl.submit("selftest", {"seconds": 0})
        self.assertEqual(e.exception.code, 409)
        self.assertIn("is the hub", str(e.exception))

    def test_running_job_holds_slot_cancel_and_queue(self):
        cl, j = self.node()
        a = cl.submit("selftest", {"seconds": 30, "slot": "gpu"})
        b = cl.submit("selftest", {"seconds": 0, "slot": "gpu"})
        wait_for(lambda: cl.job(a["id"])["state"] == "running")
        self.assertEqual(cl.job(b["id"])["state"], "queued")           # one job per slot: b waits
        self.assertEqual(j.busy_slots(), {"gpu": a["id"]})
        with self.assertRaises(NodeError) as e:                          # no Ollama load into a busy slot
            cl.load("gpu", "helper-x:latest")
        self.assertEqual(e.exception.code, 409)
        self.assertIn("running job", str(e.exception))
        cl.cancel(a["id"])
        self.assertEqual(self.done(cl, a["id"])["state"], "cancelled")
        self.assertEqual(self.done(cl, b["id"])["state"], "done")       # then the queue moves on

    def test_waits_while_ollama_holds_the_slot(self):
        self.held["cpu"] = ["helper-qwen:latest"]
        cl, _ = self.node()
        jid = cl.submit("selftest", {"seconds": 0})["id"]
        wait_for(lambda: "helper-qwen" in cl.job(jid)["reason"])
        self.assertEqual(cl.job(jid)["state"], "queued")
        cancelled = cl.cancel(jid)
        self.assertEqual((cancelled["state"], cancelled["reason"]), ("cancelled", "cancelled before it started"))

    def test_silent_job_is_stopped_as_stalled_and_frees_the_slot(self):
        quiet = jobs.JobType("quiet", "light", None, lambda p: {},
                             lambda p, out, tools: [sys.executable, "-c", "import time; time.sleep(60)"],
                             stall_s=1)
        talks = jobs.JobType("talks", "light", None, lambda p: {},
                             lambda p, out, tools: [sys.executable, "-c",
                                                    "import time\nfor i in range(6):\n print(i, flush=True); "
                                                    "time.sleep(0.4)\nopen('out/ok.txt','w').write('ok')"],
                             stall_s=1)
        saved = dict(jobs.TYPES)
        jobs.TYPES.update(quiet=quiet, talks=talks)
        self.addCleanup(lambda: (jobs.TYPES.clear(), jobs.TYPES.update(saved)))
        cl, j = self.node()
        t0 = time.time()
        job = self.done(cl, cl.submit("quiet", {})["id"])
        self.assertEqual(job["state"], "failed", job)
        self.assertIn("stalled", job["reason"])
        self.assertLess(time.time() - t0, 30)
        ok = self.done(cl, cl.submit("talks", {})["id"])                 # 2.4 s, but never quiet for 1 s
        self.assertEqual((ok["state"], ok["eta_s"]), ("done", None), ok)

    def test_running_job_has_an_eta(self):
        cl, j = self.node()
        jid = cl.submit("selftest", {"seconds": 4})["id"]
        job = wait_for(lambda: (lambda x: x if x.get("eta_s") else None)(cl.job(jid)))
        self.assertEqual(job["state"], "running")
        self.assertLess(job["eta_s"], 30)
        from aistation import request
        self.assertEqual([request.eta_text(s) for s in (30, 90, 3600, 5400)], ["30 s", "2 min", "1 h", "1 h 30 min"])

    def test_light_jobs_never_wait_for_ollama(self):
        self.held = {"gpu": ["helper-gemma4"], "cpu": ["helper-qwen36-cpu"]}            # both AI slots taken
        cl, j = self.node()
        f = self.d / "x.bin"
        f.write_bytes(b"abc")
        up = cl.upload(f)
        job = self.done(cl, cl.submit("checksum", {}, inputs={"file": up["upload"]})["id"])
        self.assertEqual((job["state"], job["slot"]), ("done", "light"), job)
        ai = cl.submit("selftest", {"seconds": 0})                                      # an AI-slot job still waits
        wait_for(lambda: "holds helper-qwen36-cpu" in cl.job(ai["id"])["reason"])

    def test_restart_marks_unfinished_jobs_lost(self):
        base = self.d / "jobs"
        self.held["cpu"] = ["busy"]                                       # keeps the job queued
        j1 = self.make(lambda s: self.held[s], base)
        jid = j1.submit("selftest", {"seconds": 0})["id"]
        j1.close()
        [w.join(5) for w in j1.workers]
        j2 = self.make(lambda s: [], base)                # "the daemon restarted"
        job = j2.get(jid)
        self.assertEqual(job["state"], "lost")
        self.assertIn("restarted", job["reason"])
        self.assertNotEqual(j1.boot, j2.boot)

    def test_broken_job_never_sticks_and_frees_the_slot(self):
        j = self.make(lambda s: [])
        def bad_build(p, out, t):
            raise RuntimeError("bad settings file")
        jobs.TYPES["broken"] = jobs.JobType("broken", "cpu", None, lambda p: p, bad_build)
        self.addCleanup(jobs.TYPES.pop, "broken")
        jid = j.submit("broken", {})["id"]
        job = wait_for(lambda: (lambda x: x if x["state"] in jobs.FINAL else None)(j.get(jid)))
        self.assertEqual(job["state"], "failed")
        self.assertIn("bad settings file", job["reason"])
        ok = j.submit("selftest", {"seconds": 0})["id"]                    # the CPU queue still works
        self.assertEqual(wait_for(lambda: j.get(ok)["state"] == "done" and j.get(ok))["state"], "done")
        self.assertEqual(j.busy_slots(), {})

    def test_failed_job_reason_and_cleanup(self):
        base = self.d / "jobs"
        j = self.make(lambda s: [], base)
        jobs.TYPES["boom"] = jobs.JobType("boom", "cpu", None, lambda p: p,
                                          lambda p, out, t: [sys.executable, "-c", "print('bad model'); exit(3)"])
        self.addCleanup(jobs.TYPES.pop, "boom")
        jid = j.submit("boom", {})["id"]
        job = wait_for(lambda: (lambda x: x if x["state"] in jobs.FINAL else None)(j.get(jid)))
        self.assertEqual(job["state"], "failed")
        self.assertIn("exit 3", job["reason"])
        self.assertIn("bad model", job["reason"])
        self.assertEqual(j.cleanup(days=1), 0)                            # too new
        old = time.time() - 8 * 86400
        os.utime(base / jid / "job.json", (old, old))
        self.assertEqual(j.cleanup(), 1)
        self.assertFalse((base / jid).exists())


if __name__ == "__main__":
    unittest.main()
