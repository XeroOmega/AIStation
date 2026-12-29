"""aistationd end to end on localhost: two fake Ollamas (GPU, CPU), a real daemon, the real client."""
import json
import os
import pathlib
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from aistation import daemon, lan, team  # noqa: E402
from aistation.node_api import NodeClient, NodeError  # noqa: E402
from tests.fake_ollama import FakeOllama  # noqa: E402

SECRET = b"s" * 64


class Daemon(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.saved_log = team.LOG
        team.LOG = pathlib.Path(self.tmp.name) / "actions.log"
        self.gpu, self.cpu = FakeOllama(), FakeOllama()
        self.gpu.models["helper-gemma4:latest"] = {"size": 1, "parameters": "num_ctx 65536"}
        self.gpu.models["helper-other:latest"] = {"size": 1, "parameters": ""}
        self.srv = daemon.make_server("127.0.0.1", 0, SECRET, daemon.Node(self.gpu.url, self.cpu.url))
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.c = NodeClient("127.0.0.1", self.port, SECRET)

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.gpu.close()
        self.cpu.close()
        team.LOG = self.saved_log
        self.tmp.cleanup()

    def test_ping_needs_no_secret(self):
        self.assertTrue(NodeClient("127.0.0.1", self.port, b"").ping())
        self.assertFalse(NodeClient("127.0.0.1", 9, b"").ping(timeout=1))

    def test_info_models_loaded(self):
        info = self.c.info()
        self.assertEqual(info["caps"], {"gpu": 1, "cpu": 1})
        self.assertEqual(info["ollama"], {"gpu": True, "cpu": True})
        self.assertEqual(set(info["ollama_on_lan"]), {"gpu", "cpu"})     # fakes listen on 127.0.0.1 only
        self.assertFalse(any(info["ollama_on_lan"].values()))
        self.assertEqual(set(daemon.Node().facts()), {"host", "port", "ip", "mac"})
        self.assertIn("helper-gemma4:latest", [m["name"] for m in self.c.models()])
        self.assertEqual(self.c.loaded(), {"gpu": {}, "cpu": {}})

    def test_wrong_secret_is_refused_and_logged(self):
        with self.assertRaises(NodeError) as e:
            NodeClient("127.0.0.1", self.port, b"w" * 64).info()
        self.assertEqual(e.exception.code, 401)
        self.assertIn("refused GET /v1/info", team.LOG.read_text())

    def test_replay_is_refused(self):
        body = json.dumps({"target": "gpu", "model": "helper-gemma4:latest"}).encode()
        h = lan.sign(SECRET, "POST", "/v1/load", body)

        def send():
            req = urllib.request.Request(f"http://127.0.0.1:{self.port}/v1/load", body,
                                         dict(h, **{"Content-Type": "application/json"}), method="POST")
            try:
                with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=5) as r:
                    return r.status
            except urllib.error.HTTPError as e:
                return e.code
        self.assertEqual(send(), 200)
        self.assertEqual(send(), 401)

    def test_load_and_unload(self):
        r = self.c.load("gpu", "helper-gemma4:latest", 32768)
        self.assertEqual(r["loaded"]["helper-gemma4:latest"]["ctx"], 32768)
        self.assertIn("helper-gemma4:latest", self.gpu.loaded)
        self.assertNotIn("helper-gemma4:latest", self.cpu.loaded)
        self.c.unload("gpu", "helper-gemma4:latest")
        self.assertEqual(self.gpu.loaded, {})
        log = team.LOG.read_text()
        self.assertIn("lan: 127.0.0.1 loaded helper-gemma4:latest on the GPU at 32K", log)
        self.assertIn("unloaded helper-gemma4:latest from the GPU", log)

    def test_one_model_per_slot(self):
        self.c.load("gpu", "helper-gemma4:latest")
        self.c.load("gpu", "helper-gemma4:latest")                 # same model again: fine (keeps it warm)
        with self.assertRaises(NodeError) as e:
            self.c.load("gpu", "helper-other:latest")
        self.assertEqual(e.exception.code, 409)
        self.assertIn("busy with helper-gemma4:latest", str(e.exception))
        self.c.load("cpu", "helper-other:latest")                  # the other slot is free
        self.assertIn("helper-other:latest", self.cpu.loaded)

    def test_concurrent_loads_cant_both_take_a_slot(self):
        errors = []

        def go(m):
            try:
                self.c.load("gpu", m)
            except NodeError as e:
                errors.append(e.code)
        ts = [threading.Thread(target=go, args=(m,)) for m in ("helper-gemma4:latest", "helper-other:latest")]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        self.assertEqual(len(self.gpu.loaded), 1)
        self.assertEqual(errors, [409])

    def test_bad_requests(self):
        for args, code in ((("tpu", "x"), 400), (("gpu", "not-downloaded"), 404), (("gpu", ""), 400)):
            with self.assertRaises(NodeError) as e:
                self.c.load(*args)
            self.assertEqual(e.exception.code, code, args)
        with self.assertRaises(NodeError) as e:
            self.c.load("gpu", "helper-gemma4:latest", ctx=10)
        self.assertEqual(e.exception.code, 400)
        with self.assertRaises(NodeError) as e:
            self.c._call("GET", "/v1/run-anything")
        self.assertEqual(e.exception.code, 404)

    def test_unloading_something_not_loaded_is_harmless(self):
        self.assertIn("wasn't loaded", self.c.unload("cpu", "helper-gemma4:latest")["note"])

    def test_ollama_down_gives_502_not_a_crash(self):
        self.gpu.close()
        with self.assertRaises(NodeError) as e:
            self.c.models()
        self.assertEqual(e.exception.code, 502)
        self.assertTrue(self.c.ping())

    def test_non_lan_callers_are_refused(self):
        # A daemon that sees every caller as a public address (we can't send from one in a test).
        srv = daemon.make_server("127.0.0.1", 0, SECRET, daemon.Node(self.gpu.url, self.cpu.url),
                                 allow=lambda a: False)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            c = NodeClient("127.0.0.1", srv.server_address[1], SECRET)
            for call in (c.info, lambda: c._call("GET", "/v1/ping", signed=False)):
                with self.assertRaises(NodeError) as e:
                    call()
                self.assertEqual(e.exception.code, 403)
        finally:
            srv.shutdown()
            srv.server_close()

    def test_client_refuses_public_targets(self):
        with self.assertRaisesRegex(RuntimeError, "not a private LAN address"):
            NodeClient("8.8.8.8", self.port, SECRET).info()


if __name__ == "__main__":
    unittest.main()
