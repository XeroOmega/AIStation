"""M20: every model on the LAN, through the signed daemons (fake Ollamas, localhost only, temp files)."""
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
from aistation import daemon, lanmodels, nodes, roles, team  # noqa: E402
from aistation.node_api import NodeClient  # noqa: E402
from tests.fake_ollama import FakeOllama  # noqa: E402

SECRET = b"cd" * 32


def post(url, body):
    req = urllib.request.Request(url, json.dumps(body).encode(), {"Content-Type": "application/json"},
                                 method="POST")
    return urllib.request.urlopen(req, timeout=30)


class Base(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        d = pathlib.Path(t.name)
        for obj, attr, val in ((team, "LOG", d / "actions.log"), (roles, "CONFIG", d / "config.json"),
                               (nodes, "FILE", d / "nodes.json"), (team, "CONFIG", d / "opencode.json")):
            p = mock.patch.object(obj, attr, val)
            p.start()
            self.addCleanup(p.stop)
        self.d = d

    def host(self):
        """A machine with a model ("gemma4:12b"), its signed daemon, and a client for it."""
        gpu, cpu = FakeOllama(), FakeOllama()
        self.addCleanup(gpu.close)
        self.addCleanup(cpu.close)
        node = daemon.Node(gpu.url, cpu.url)
        srv = daemon.make_server("127.0.0.1", 0, SECRET, node, allow=lambda ip: True)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        port = srv.server_address[1]
        return gpu, node, port, NodeClient("127.0.0.1", port, SECRET)


class Host(Base):
    def ask(self, cl, model="gemma4:12b", stream=False, text="hi"):
        return cl.chat_stream({"request": {"model": model, "stream": stream,
                                           "messages": [{"role": "user", "content": text}]}})

    def test_answers_with_an_installed_model(self):
        _gpu, _node, _port, cl = self.host()
        with self.ask(cl) as r:
            self.assertEqual(json.load(r)["choices"][0]["message"]["content"], "echo: hi")
        with self.ask(cl, stream=True, text="a b") as r:
            body = r.read().decode()
        self.assertTrue(body.startswith(": aistation"))
        self.assertIn('"content": "a "', body)
        self.assertTrue(body.rstrip().endswith("data: [DONE]"))

    def test_only_what_is_installed_there(self):
        gpu, _node, _port, cl = self.host()
        with self.assertRaises(lanmodels.ChatError) as e:
            self.ask(cl, model="qwen3:8b")
        self.assertEqual(e.exception.code, 404)
        self.assertIn("isn't installed on", str(e.exception))
        self.assertIn("only use what's already set up there", str(e.exception))
        self.assertFalse([c for c in gpu.calls if c[1] in ("/api/pull", "/api/create")])    # never downloads

    def test_the_hub_offers_none(self):
        _gpu, node, _port, cl = self.host()
        roles.set_setting("caps", {"gpu": 0, "cpu": 0})
        self.assertEqual(cl.models(), [])
        with self.assertRaisesRegex(lanmodels.ChatError, "runs no AI on its GPU"):
            self.ask(cl)

    def test_waits_while_the_slot_is_busy_and_says_why(self):
        gpu, node, _port, cl = self.host()
        gpu.models["helper-gemma4"] = {"size": 1, "parameters": ""}
        gpu.loaded["helper-gemma4"] = 4096                      # the host's own helper holds the GPU
        threading.Timer(1.0, lambda: gpu.loaded.pop("helper-gemma4")).start()
        seen = []

        def watch():
            for _ in range(20):
                seen.extend(node.chat_waits.values())
                time.sleep(0.1)
        w = threading.Thread(target=watch)
        w.start()
        with self.ask(cl, stream=True) as r:
            body = r.read().decode()
        w.join()
        self.assertIn(": waiting: ", body)
        self.assertIn("has helper-gemma4 loaded (one model per slot)", body)
        self.assertTrue(body.rstrip().endswith("data: [DONE]"))
        self.assertTrue(any("wants gemma4:12b: waiting" in s for s in seen))   # --work showed it meanwhile
        self.assertEqual(node.chat_waits, {})

    def test_a_cpu_model_runs_on_the_cpu_ollama(self):
        self.assertEqual(lanmodels.slot_for("helper-qwen36-cpu", {"gpu": [], "cpu": []}), "cpu")
        self.assertEqual(lanmodels.slot_for("qwen3:8b", {"gpu": [], "cpu": ["qwen3:8b"]}), "cpu")
        self.assertEqual(lanmodels.slot_for("qwen3:8b", {"gpu": [], "cpu": []}), "gpu")


class Asker(Base):
    def proxy(self, peers, local=("mine:1b",), node=None):
        cat = lanmodels.Catalog(lambda: list(local), peers=lambda: peers, me="pc1",
                                client_fn=lambda n: NodeClient(n["host"], n.get("port", 11500), SECRET))
        srv = lanmodels.make_proxy(cat, (node.chat_local if node else None), port=0)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        return f"http://127.0.0.1:{srv.server_address[1]}/v1", cat

    def test_lists_every_machine_and_relays_signed(self):
        gpu, _node, port, _cl = self.host()
        nodes.add("127.0.0.1", port, name="pc2")
        peers = [dict(nodes.load()[0]), {"name": "asleep", "host": "127.0.0.1", "port": 9, "models": ["old:7b"]},
                 {"name": "hub", "host": "127.0.0.1", "port": 9, "roles": ["hub"], "models": ["x"]}]
        url, _cat = self.proxy(peers)
        with urllib.request.urlopen(url + "/models", timeout=10) as r:
            ids = [m["id"] for m in json.load(r)["data"]]
        self.assertEqual(ids, ["pc1/mine:1b", "pc2/gemma4:12b", "asleep/old:7b"])     # no hub; asleep: last list
        self.assertEqual(nodes.load()[0]["models"], ["gemma4:12b"])                   # remembered for later
        with post(url + "/chat/completions", {"model": "pc2/gemma4:12b", "stream": True,
                                               "messages": [{"role": "user", "content": "over the lan"}]}) as r:
            body = r.read().decode()
        self.assertIn('"content": "lan "', body)
        self.assertTrue(body.rstrip().endswith("data: [DONE]"))
        sent = [c[2] for c in gpu.calls if c[1] == "/v1/chat/completions"][-1]
        self.assertEqual(sent["model"], "gemma4:12b")                                 # the host's own name

    def test_this_machines_own_models_too(self):
        gpu, node, _port, _cl = self.host()
        url, _cat = self.proxy([], local=("gemma4:12b",), node=node)
        with post(url + "/chat/completions", {"model": "pc1/gemma4:12b",
                                               "messages": [{"role": "user", "content": "here"}]}) as r:
            self.assertEqual(json.load(r)["choices"][0]["message"]["content"], "echo: here")

    def test_refusals_say_why(self):
        url, _cat = self.proxy([])
        for model, code, words in (("nope", 400, "use <machine>/<model>"),
                                   ("pc9/x", 404, "no model 'pc9/x' on the LAN")):
            with self.assertRaises(urllib.error.HTTPError) as e:
                post(url + "/chat/completions", {"model": model, "messages": []})
            self.assertEqual(e.exception.code, code)
            self.assertIn(words, json.load(e.exception)["error"]["message"])

    def test_an_asleep_machine_is_woken_first(self):
        n = {"name": "pc3", "host": "127.0.0.1", "port": 9, "mac": ""}
        woke = []
        reply = lanmodels.ask_chat({"node": n, "model": "m", "machine": "pc3"}, {"messages": []}, None,
                                   client_fn=lambda n: NodeClient("127.0.0.1", 9, SECRET),
                                   wake=lambda cl, mac: woke.append(mac) or False)
        with self.assertRaisesRegex(lanmodels.ChatError, "didn't wake .*its MAC is unknown here"):
            next(iter(reply.chunks))
        self.assertEqual(woke, [""])


class OpenCode(Base):
    def test_writes_and_removes_only_its_own_entry(self):
        oc = team.CONFIG
        self.assertFalse(lanmodels.write_opencode())                       # no opencode.json: left alone
        old = {"provider": {"ollama": {"models": {"a": {}}}}, "agent": {"x": 1}}   # V1 helper entries
        oc.write_text(json.dumps(old))
        self.assertTrue(lanmodels.write_opencode())
        cfg = json.loads(oc.read_text())
        self.assertEqual(cfg["providers"]["aistation"], {
            "name": "AIStation (every machine's models)", "package": "@opencode/ai/providers/openai-compatible",
            "settings": {"baseURL": "http://127.0.0.1:11502/v1"}, "discovery": {"format": "openai"}})
        self.assertEqual((cfg["provider"], cfg["agent"]), (old["provider"], old["agent"]))    # the rest as it was
        self.assertFalse(lanmodels.write_opencode())                       # already there: not rewritten
        self.assertTrue(lanmodels.remove_opencode())
        self.assertEqual(json.loads(oc.read_text()), dict(old, providers={}, mcp={"servers": {}}))   # exactly ours
        self.assertFalse(lanmodels.remove_opencode())
        oc.write_text("{ // a comment: not plain JSON\n}")
        self.assertFalse(lanmodels.write_opencode())                       # never rewrites what it can't read
        self.assertEqual(oc.read_text(), "{ // a comment: not plain JSON\n}")

if __name__ == "__main__":
    unittest.main()
