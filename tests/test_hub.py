"""M9: the hub picks a machine, wakes it, runs the job there, collects the result; the requester pulls it."""
import json
import os
import pathlib
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from aistation import daemon, hub, jobs, nodes, roles, team  # noqa: E402
from aistation.node_api import NodeClient, NodeError  # noqa: E402
from tests.fake_ollama import FakeOllama  # noqa: E402

SECRET = b"h" * 64


def wait_for(fn, secs=20):
    end = time.time() + secs
    while time.time() < end:
        v = fn()
        if v:
            return v
        time.sleep(0.05)
    raise AssertionError("timed out")


def info(**kv):
    base = {"roles": ["image"], "caps": {"gpu": 1, "cpu": 1}, "tools": ["sd-cli"], "loaded": {"gpu": {}, "cpu": {}},
            "gpu": {"used_mib": 1000, "total_mib": 12288}, "jobs": {"types": sorted(jobs.TYPES), "busy": {}}}
    base.update(kv)
    return base


class Judge(unittest.TestCase):
    def setUp(self):
        jobs.TYPES["img"] = jobs.JobType("img", "gpu", "sd-cli", lambda p: p, lambda p, o, t: [], vram_mib=9000)
        hub.JOB_ROLE["img"] = "image"
        self.addCleanup(jobs.TYPES.pop, "img")
        self.addCleanup(hub.JOB_ROLE.pop, "img")
        self.n = {"name": "pc2", "host": "192.168.1.30", "mac": "aa:bb:cc:dd:ee:ff"}

    def j(self, inf, n=None):
        return hub.judge(n or self.n, inf, "img", {})

    def test_ranks_and_reasons(self):
        self.assertEqual(self.j(info())[0], 0)
        self.assertEqual(self.j(info(loaded={"gpu": {"helper-gemma4": {}}, "cpu": {}})),
                         (1, "pc2's GPU holds helper-gemma4: the job waits until it's unloaded"))
        self.assertEqual(self.j(info(jobs={"types": ["img"], "busy": {"gpu": "job_1"}}))[0], 1)
        self.assertEqual(self.j(None), (2, "pc2 is asleep: it will be woken"))
        for inf, n, text in ((None, {"name": "x", "host": "h", "mac": ""}, "MAC isn't known"),
                             (None, dict(self.n, roles=["voice"]), "doesn't have the image role"),
                             (info(roles=["hub"]), None, "is the hub and runs no AI"),
                             (info(roles=["voice"]), None, "doesn't have the image role"),
                             (info(jobs={"types": ["selftest"]}), None, "too old"),
                             (info(caps={"gpu": 0, "cpu": 1}), None, "runs no AI on its GPU"),
                             (info(tools=[]), None, "sd-cli isn't installed on pc2"),
                             (info(gpu={"used_mib": 9000, "total_mib": 12288}), None, "only 3.2 GB VRAM free")):
            rank, why = self.j(inf, n)
            self.assertIsNone(rank, why)
            self.assertIn(text, why)


class HubTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.d = pathlib.Path(self.tmp.name)
        self.saved = (roles.CONFIG, team.LOG, nodes.FILE)
        roles.CONFIG, team.LOG, nodes.FILE = self.d / "config.json", self.d / "actions.log", self.d / "nodes.json"
        self.addCleanup(self.restore)

    def restore(self):
        roles.CONFIG, team.LOG, nodes.FILE = self.saved

    def serve(self, node):
        srv = daemon.make_server("127.0.0.1", 0, SECRET, node)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        return srv

    def worker(self, name):
        g, c = FakeOllama(), FakeOllama()
        self.addCleanup(g.close)
        self.addCleanup(c.close)
        j = jobs.Jobs(lambda s: [], base=self.d / name, poll=0.05)
        self.addCleanup(lambda: (j.close(), [w.join(5) for w in j.workers]))
        srv = self.serve(daemon.Node(g.url, c.url, jobs=j))
        return {"name": name, "host": "127.0.0.1", "port": srv.server_address[1], "mac": ""}, srv

    def router(self, node_list, **kv):
        kv.setdefault("poll", 0.05)
        kv.setdefault("floor_gb", 0)                 # the test disk may have little free space
        return hub.Router(store=self.d / "hub", secret=SECRET, nodes_fn=lambda: node_list, **kv)

    def hub_client(self, r):
        srv = self.serve(daemon.Node("http://127.0.0.1:9", "http://127.0.0.1:9", hub=r))
        return NodeClient("127.0.0.1", srv.server_address[1], SECRET)

    def done(self, get, hid):
        return wait_for(lambda: (lambda x: x if x["state"] in hub.FINAL else None)(get(hid)))

    def test_ask_runs_on_a_node_and_the_requester_pulls_it(self):
        w, _ = self.worker("pc2")
        cl = self.hub_client(self.router([w]))
        job = cl.ask("selftest", {"seconds": 0, "text": "made far away"}, dest={"node": "pc1", "folder": "/p"})
        self.assertEqual(job["node"]["name"], "pc2")
        job = self.done(cl.hub_job, job["id"])
        self.assertEqual((job["state"], job["reason"]), ("done", "made on pc2"), job)
        p = cl.download(job["id"], job["outputs"][0], self.d / "project" / "aistation-output", "selftest-1.txt",
                        endpoint="/v1/hub/file")
        self.assertEqual(p.read_text(), "made far away\n")
        self.assertEqual(cl.hub_jobs()["jobs"][0]["id"], job["id"])

    def test_no_machine_says_why_for_each(self):
        cl = self.hub_client(self.router([{"name": "ghost", "host": "127.0.0.1", "port": 9, "mac": ""}]))
        with self.assertRaises(NodeError) as e:
            cl.ask("selftest", {"seconds": 0})
        self.assertEqual(e.exception.code, 409)
        self.assertIn("ghost doesn't answer and its MAC isn't known", str(e.exception))

    def test_store_floor_refuses(self):
        w, _ = self.worker("pc2")
        cl = self.hub_client(self.router([w], floor_gb=10 ** 9))
        with self.assertRaises(NodeError) as e:
            cl.ask("selftest", {"seconds": 0})
        self.assertEqual(e.exception.code, 507)
        self.assertIn("GB spare", str(e.exception))

    def test_wake_failure_reason(self):
        asleep = {"name": "pc2", "host": "127.0.0.1", "port": 9, "mac": "aa:bb:cc:dd:ee:ff"}
        woke = []
        r = self.router([asleep], wake_fn=lambda cl, mac: woke.append(mac) or False)
        job = self.done(r.get, r.ask("selftest", {"seconds": 0})["id"])
        self.assertEqual(woke, ["aa:bb:cc:dd:ee:ff"])
        self.assertEqual(job["state"], "failed")
        self.assertIn("didn't wake in 2 minutes", job["reason"])

    def test_a_woken_machine_gets_an_ai_wake_lease(self):
        calls = []

        class Asleep:                       # down at first (so it is woken), then takes the lease, refuses the job
            def info(self):
                raise NodeError(0, "down")

            def lease(self, minutes, lease_id=None, note=""):
                calls.append((minutes, note))

            def submit(self, *a, **kv):
                raise NodeError(503, "busy")
        node = {"name": "pc2", "host": "127.0.0.1", "port": 9, "mac": "aa:bb:cc:dd:ee:ff"}
        r = self.router([node], wake_fn=lambda cl, mac: True, client_fn=lambda n: Asleep())
        job = self.done(r.get, r.ask("selftest", {"seconds": 0}, who="pc1")["id"])
        self.assertEqual(calls, [(hub.WAKE_LEASE_MIN, "ai-wake: pc1")])
        self.assertIn("couldn't send it", job["reason"])

    def test_take_jobs_need_the_voice_role(self):
        self.assertEqual((hub.JOB_ROLE["take"], hub.JOB_ROLE["checksum"]), ("voice", None))

    def test_silent_node_makes_the_job_lost(self):
        w, srv = self.worker("pc2")
        r = self.router([w], lost_after=0.3)
        hid = r.ask("selftest", {"seconds": 30})["id"]
        wait_for(lambda: r.get(hid)["state"] == "running" and r.get(hid)["node_job"])
        srv.shutdown()
        srv.server_close()
        job = self.done(r.get, hid)
        self.assertEqual(job["state"], "lost")
        self.assertIn("stopped answering", job["reason"])

    def test_hub_restart_keeps_following_sent_jobs_and_cancel(self):
        w, _ = self.worker("pc2")
        r1 = self.router([w])
        hid = r1.ask("selftest", {"seconds": 1})["id"]
        wait_for(lambda: r1.get(hid)["node_job"])
        r1.close()
        r2 = self.router([w])                                   # "the hub restarted"
        self.assertEqual(self.done(r2.get, hid)["state"], "done")
        hid2 = r2.ask("selftest", {"seconds": 30})["id"]
        wait_for(lambda: r2.get(hid2)["node_job"])
        r2.cancel(hid2)
        job = self.done(r2.get, hid2)
        self.assertEqual(job["state"], "cancelled", job)

    def test_request_via_hub_and_direct_when_hub_is_off(self):
        from aistation import request
        w, _ = self.worker("pc2")
        cl = self.hub_client(self.router([w]))
        proj = self.d / "proj"
        r = request.ask_and_fetch("selftest", {"seconds": 0, "text": "via hub"}, proj, client=cl)
        self.assertEqual((r["state"], r["notes"]), ("done", []), r)
        self.assertEqual(pathlib.Path(r["files"][0]).read_text(), "via hub\n")
        self.assertRegex(r["files"][0], r"aistation-output/selftest-\d{4}-\d\d-\d\d-\d{4}\.txt$")
        off = NodeClient("127.0.0.1", 9, SECRET)                           # nobody there: the hub is off
        r2 = request.ask_and_fetch("selftest", {"seconds": 0, "text": "direct"}, proj, client=off,
                                   router=hub.Router(store=self.d / "direct", secret=SECRET, poll=0.05, floor_gb=0,
                                                     nodes_fn=lambda: [w]))
        self.assertEqual(r2["state"], "done", r2)
        self.assertIn("working without it", r2["notes"][0])
        self.assertEqual(pathlib.Path(r2["files"][0]).read_text(), "direct\n")
        self.assertNotEqual(r["files"][0], r2["files"][0])                 # same minute: never overwritten
        self.assertEqual(len(list((proj / "aistation-output").iterdir())), 2)

    def test_not_the_hub(self):
        w, srv = self.worker("pc2")
        with self.assertRaises(NodeError) as e:
            NodeClient("127.0.0.1", w["port"], SECRET).ask("selftest")
        self.assertEqual(e.exception.code, 503)


if __name__ == "__main__":
    unittest.main()
