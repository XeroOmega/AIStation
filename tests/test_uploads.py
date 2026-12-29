"""Job INPUT files: signed upload header, streamed body checked against it, hub store-and-forward, direct mode."""
import hashlib
import json
import os
import pathlib
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from aistation import daemon, hub, jobs, lan, nodes, request, roles, team, uploads  # noqa: E402
from aistation.node_api import NodeClient, NodeError  # noqa: E402

SECRET = b"u" * 64


def wait_for(fn, secs=20):
    end = time.time() + secs
    while time.time() < end:
        v = fn()
        if v:
            return v
        time.sleep(0.05)
    raise AssertionError("timed out")


class Uploads(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.d = pathlib.Path(self.tmp.name)
        saved = (uploads.DIR, roles.CONFIG, team.LOG, nodes.FILE)
        uploads.DIR, roles.CONFIG, team.LOG, nodes.FILE = (self.d / "uploads", self.d / "config.json",
                                                           self.d / "actions.log", self.d / "nodes.json")
        self.addCleanup(lambda: [setattr(m, a, v) for (m, a), v in zip(
            ((uploads, "DIR"), (roles, "CONFIG"), (team, "LOG"), (nodes, "FILE")), saved)])
        mock.patch.object(uploads, "reserve_gb", return_value=0).start()      # the test disk may be small
        self.addCleanup(mock.patch.stopall)
        self.take = self.d / "my take 1.wav"
        self.take.write_bytes(os.urandom(3 * 1024 * 1024 + 7))               # several chunks
        self.sha = hashlib.sha256(self.take.read_bytes()).hexdigest()

    def serve(self, node):
        srv = daemon.make_server("127.0.0.1", 0, SECRET, node)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        return srv.server_address[1]

    def worker(self, name="pc3"):
        j = jobs.Jobs(lambda s: [], base=self.d / f"jobs-{name}", poll=0.05)
        self.addCleanup(lambda: (j.close(), [w.join(5) for w in j.workers]))
        port = self.serve(daemon.Node("http://127.0.0.1:9", "http://127.0.0.1:9", jobs=j))
        return {"name": name, "host": "127.0.0.1", "port": port, "mac": ""}

    def done(self, get, jid):
        return wait_for(lambda: (lambda x: x if x["state"] in jobs.FINAL else None)(get(jid)))

    def test_upload_then_job_reads_it(self):
        w = self.worker()
        cl = NodeClient("127.0.0.1", w["port"], SECRET)
        up = cl.upload(self.take)
        self.assertEqual((up["name"], up["size"], up["sha256"]), ("my_take_1.wav", self.take.stat().st_size,
                                                                   self.sha))
        job = self.done(cl.job, cl.submit("checksum", {}, inputs={"file": up["upload"]})["id"])
        self.assertEqual(job["state"], "done", job)
        p = cl.download(job["id"], job["outputs"][0], self.d / "got")
        self.assertIn(f"sha256 {self.sha}", p.read_text())
        self.assertFalse((uploads.DIR / up["upload"]).exists())               # moved into the job
        with self.assertRaises(NodeError) as e:                               # an upload is used once
            cl.submit("checksum", {}, inputs={"file": up["upload"]})
        self.assertEqual(e.exception.code, 404)

    def raw_upload(self, port, meta, body, secret=SECRET):
        m = json.dumps(meta)
        h = {"Content-Length": str(len(body)), "X-AIS-Upload": m, **lan.sign(secret, "POST", "/v1/upload", m.encode())}
        req = urllib.request.Request(f"http://127.0.0.1:{port}/v1/upload", body, h, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.load(r)
        except urllib.error.HTTPError as e:
            return e.code, json.load(e)

    def test_damaged_unsigned_or_odd_uploads_keep_nothing(self):
        w = self.worker()
        body = b"x" * 1000
        good = {"name": "a.wav", "size": 1000, "sha256": hashlib.sha256(body).hexdigest()}
        self.assertEqual(self.raw_upload(w["port"], good, body)[0], 200)
        code, r = self.raw_upload(w["port"], dict(good, sha256="0" * 64), body)
        self.assertEqual((code, "damaged" in r["error"]), (400, True))
        code, r = self.raw_upload(w["port"], good, body, secret=b"z" * 64)
        self.assertEqual(code, 401)
        code, r = self.raw_upload(w["port"], dict(good, name="../../secret"), body)
        self.assertEqual(code, 400)
        code, r = self.raw_upload(w["port"], dict(good, size=999), body)
        self.assertEqual((code, "differs" in r["error"]), (400, True))
        self.assertEqual(len(list(uploads.DIR.glob("up_*"))), 1)              # only the good one
        self.assertEqual(list(uploads.DIR.glob("up_*/*.part")), [])

    def test_space_reserve(self):
        w = self.worker()
        with mock.patch.object(uploads, "reserve_gb", return_value=10 ** 9):
            with self.assertRaises(NodeError) as e:
                NodeClient("127.0.0.1", w["port"], SECRET).upload(self.take)
        self.assertEqual(e.exception.code, 507)
        self.assertIn("kept spare", str(e.exception))

    def test_inputs_are_checked(self):
        jt = jobs.TYPES["checksum"]
        with self.assertRaisesRegex(ValueError, "needs the file"):
            jobs.check_inputs(jt, {})
        with self.assertRaisesRegex(ValueError, "takes no file named"):
            jobs.check_inputs(jt, {"file": str(self.take), "other": str(self.take)})
        with mock.patch.dict(jt.inputs, {"file": 10}):
            with self.assertRaisesRegex(ValueError, "at most"):
                jobs.check_inputs(jt, {"file": str(self.take)})
        self.assertEqual(jobs.safe_name("my take 1.wav"), "my_take_1.wav")
        self.assertEqual(jobs.safe_name("../..", "file"), "file")

    def test_through_the_hub_and_direct(self):
        w = self.worker()
        r = hub.Router(store=self.d / "hub", secret=SECRET, nodes_fn=lambda: [w], poll=0.05, floor_gb=0)
        cl = NodeClient("127.0.0.1", self.serve(daemon.Node("http://127.0.0.1:9", "http://127.0.0.1:9", hub=r)),
                        SECRET)
        got = request.ask_and_fetch("checksum", {}, self.d / "proj", client=cl, inputs={"file": str(self.take)})
        self.assertEqual(got["state"], "done", got)
        self.assertIn(self.sha, pathlib.Path(got["files"][0]).read_text())
        self.assertEqual(list(uploads.DIR.glob("up_*")), [])                  # nothing left behind
        direct = request.ask_and_fetch("checksum", {}, self.d / "proj", client=NodeClient("127.0.0.1", 9, SECRET),
                                       router=hub.Router(store=self.d / "direct", secret=SECRET, poll=0.05,
                                                         floor_gb=0, nodes_fn=lambda: [w]),
                                       inputs={"file": str(self.take)})
        self.assertEqual(direct["state"], "done", direct)
        self.assertIn(self.sha, pathlib.Path(direct["files"][0]).read_text())
        self.assertEqual(hashlib.sha256(self.take.read_bytes()).hexdigest(), self.sha)   # the original stays
        with self.assertRaisesRegex(ValueError, "needs the file"):
            request.ask_and_fetch("checksum", {}, self.d / "proj", client=cl)


if __name__ == "__main__":
    unittest.main()
