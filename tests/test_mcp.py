"""AIStation's job tools for models (MCP on stdio) and the hub's "who could run it now" survey."""
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from aistation import hub, lanmodels, mcp_server, team  # noqa: E402
from aistation.node_api import NodeError  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parent.parent


def rpc(method, params=None, mid=1):
    return {"jsonrpc": "2.0", "id": mid, "method": method, "params": params or {}}


class Server(unittest.TestCase):
    def call(self, name, args=None, **kw):
        r = mcp_server.handle(rpc("tools/call", {"name": name, "arguments": args or {}}), **kw)
        return r["result"]["content"][0]["text"], r["result"]["isError"]

    def test_handshake_and_tools(self):
        r = mcp_server.handle(rpc("initialize", {"protocolVersion": "2025-03-26", "capabilities": {}}))
        self.assertEqual(r["result"]["protocolVersion"], "2025-03-26")
        self.assertEqual(r["result"]["serverInfo"]["name"], "aistation")
        self.assertIsNone(mcp_server.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}))
        names = [t["name"] for t in mcp_server.handle(rpc("tools/list"))["result"]["tools"]]
        self.assertEqual(names, ["job_types", "ask_job"])
        self.assertEqual(mcp_server.handle(rpc("nope"))["error"]["code"], -32601)
        self.assertIn("no tool", mcp_server.handle(rpc("tools/call", {"name": "rm"}))["error"]["message"])

    def test_job_types_says_who_can_run_what(self):
        can = {"image": {"ok": True, "best": "pc2 is awake with a free GPU", "why_not": []},
               "transcribe": {"ok": False, "best": None, "why_not": ["pc1 doesn't have the voice role"]}}
        text, err = self.call("job_types", availability=lambda: (can, ["the hub doesn't answer"]))
        self.assertFalse(err)
        self.assertTrue(text.startswith("the hub doesn't answer"))
        self.assertIn("- image (role image, GPU slot): a picture from a prompt.", text)
        self.assertIn("can run now: pc2 is awake with a free GPU.", text)
        self.assertIn("- transcribe (role voice, CPU slot)", text)
        self.assertIn("no machine can run it now: pc1 doesn't have the voice role.", text)
        text, _ = self.call("job_types", availability=lambda: (_ for _ in ()).throw(OSError("down")))
        self.assertIn("couldn't ask which machines are free (down)", text)
        self.assertIn("- story-writer", text)                       # the list still comes

    def test_ask_job_runs_one_and_says_why_not(self):
        seen = []

        def ask(jtype, params, project, progress, inputs, timeout):
            seen.append((jtype, params, project, inputs))
            return {"state": "done", "reason": "", "files": [project + "/aistation-output/x.png"], "notes": [],
                    "job": {"id": "hub_1"}}
        text, err = self.call("ask_job", {"type": "image", "params": {"prompt": "a fox"},
                                          "inputs": {"audio": "takes/t1.wav"}}, ask=ask, cwd="/work/proj")
        self.assertFalse(err)
        self.assertEqual(json.loads(text), {"state": "done", "reason": "", "files": ["/work/proj/aistation-output/x.png"],
                                            "notes": []})
        self.assertEqual(seen[0][2:], ("/work/proj", {"audio": "/work/proj/takes/t1.wav"}))   # relative to the project

        def refuse(*a, **k):
            raise LookupError("no machine can do this now: pc2 is asleep and its MAC isn't known")
        text, err = self.call("ask_job", {"type": "image"}, ask=refuse, cwd="/w")
        self.assertTrue(err)
        self.assertEqual(json.loads(text)["reason"], "no machine can do this now: pc2 is asleep and its MAC isn't known")
        text, err = self.call("ask_job", {"type": "image", "params": "x"}, cwd="/w")
        self.assertEqual(json.loads(text)["reason"], "params and inputs must be objects")
        for bad in ("/etc/passwd", "../other/secret.txt", "~/.ssh/id_ed25519"):
            text, err = self.call("ask_job", {"type": "checksum", "inputs": {"file": bad}}, ask=ask, cwd="/work/proj")
            self.assertTrue(err, bad)
            self.assertIn("is outside the project folder /work/proj: only the project's own files", json.loads(text)["reason"])
        self.assertEqual(len(seen), 1)                               # none of them was asked for

    def test_over_stdio(self):
        """The real command OpenCode starts: newline-delimited JSON-RPC, nothing else on stdout."""
        msgs = [rpc("initialize", {"protocolVersion": "2025-06-18"}, 1),
                {"jsonrpc": "2.0", "method": "notifications/initialized"}, rpc("tools/list", mid=2), "garbage"]
        data = "\n".join(m if isinstance(m, str) else json.dumps(m) for m in msgs) + "\n"
        r = subprocess.run([sys.executable, str(ROOT / "aistationd.py"), "--mcp"], input=data, capture_output=True,
                           text=True, timeout=30)
        out = [json.loads(x) for x in r.stdout.splitlines()]
        self.assertEqual([o.get("id") for o in out], [1, 2, None])
        self.assertEqual(out[2]["error"]["code"], -32700)


class Survey(unittest.TestCase):
    def test_judges_every_type_asking_each_machine_once(self):
        asked = []

        class C:
            def __init__(self, n):
                self.n = n

            def info(self):
                asked.append(self.n["name"])
                if self.n["name"] == "asleep":
                    raise NodeError(0, "down")
                return {"roles": ["image"], "caps": {"gpu": 1, "cpu": 1}, "tools": ["sd-cli"],
                        "jobs": {"types": ["image", "transcribe"], "busy": {}}, "loaded": {}}
        with tempfile.TemporaryDirectory() as t:
            r = hub.Router(store=pathlib.Path(t), secret=b"x" * 32, client_fn=C,
                           nodes_fn=lambda: [{"name": "pc2", "host": "a"}, {"name": "asleep", "host": "b"}])
            got = r.survey(["image", "transcribe"])
        self.assertEqual(asked, ["pc2", "asleep"])                   # once each, for every type
        self.assertEqual(got["image"], {"ok": True, "best": "pc2 is awake with a free GPU",
                                        "why_not": ["asleep doesn't answer and its MAC isn't known, so it can't be woken"]})
        self.assertFalse(got["transcribe"]["ok"])
        self.assertIn("pc2 doesn't have the voice role", got["transcribe"]["why_not"])


class Config(unittest.TestCase):
    def test_the_tools_entry_goes_in_and_out_with_the_provider(self):
        with tempfile.TemporaryDirectory() as t, mock.patch.object(team, "LOG", pathlib.Path(t) / "log"):
            oc = pathlib.Path(t) / "opencode.json"
            oc.write_text(json.dumps({"mcp": {"servers": {"blobterm": {"type": "local", "command": ["x"]}}}}))
            self.assertTrue(lanmodels.write_opencode(oc))
            cfg = json.loads(oc.read_text())
            e = cfg["mcp"]["servers"]["aistation"]
            self.assertEqual((e["type"], e["command"][1:], e["protocol"], e["codemode"]),
                             ("local", [str(ROOT / "aistationd.py"), "--mcp"], "legacy", False))
            self.assertIn("blobterm", cfg["mcp"]["servers"])
            self.assertTrue(lanmodels.remove_opencode(oc))
            self.assertEqual(json.loads(oc.read_text()), {"mcp": {"servers": {"blobterm": {"type": "local",
                                                                                          "command": ["x"]}}},
                                                          "providers": {}})


if __name__ == "__main__":
    unittest.main()
