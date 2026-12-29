"""Roles, caps and tools per machine (state/config.json), and the hub refusing AI work."""
import json
import os
import pathlib
import stat
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from aistation import daemon, roles, team  # noqa: E402
from aistation.node_api import NodeClient, NodeError  # noqa: E402
from tests.fake_ollama import FakeOllama  # noqa: E402


class Roles(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = pathlib.Path(self.tmp.name)
        self.saved = (roles.CONFIG, team.LOG)
        roles.CONFIG, team.LOG = d / "config.json", d / "actions.log"

    def tearDown(self):
        roles.CONFIG, team.LOG = self.saved
        self.tmp.cleanup()

    def write(self, cfg):
        roles.CONFIG.write_text(json.dumps(cfg))

    def test_defaults(self):
        self.assertEqual(roles.roles(), [])
        self.assertEqual(roles.caps(), {"gpu": 1, "cpu": 1})

    def test_roles_from_config_unknown_dropped(self):
        self.write({"roles": ["image", "video", "teleport", "image"]})
        self.assertEqual(roles.roles(), ["image", "video"])

    def test_hub_runs_no_ai_unless_set(self):
        self.write({"roles": ["hub"]})
        self.assertEqual(roles.caps(), {"gpu": 0, "cpu": 0})
        self.write({"roles": ["hub"], "caps": {"cpu": 1}})
        self.assertEqual(roles.caps(), {"gpu": 0, "cpu": 1})
        self.write({"caps": {"gpu": 99, "cpu": "x"}})              # bad values ignored
        self.assertEqual(roles.caps(), {"gpu": 1, "cpu": 1})

    def test_set_roles_keeps_other_settings(self):
        self.write({"idle_minutes": 5})
        self.assertEqual(roles.set_roles(["voice", "story", "voice"]), ["voice", "story"])
        cfg = json.loads(roles.CONFIG.read_text())
        self.assertEqual(cfg, {"idle_minutes": 5, "roles": ["voice", "story"]})
        with self.assertRaisesRegex(ValueError, "unknown role"):
            roles.set_roles(["painter"])
        self.assertIn("roles: set to voice, story", team.LOG.read_text())

    def test_tools_found_by_given_path(self):
        exe = pathlib.Path(self.tmp.name) / "my-sd-cli"
        exe.write_text("#!/bin/sh\n")
        exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
        self.write({"tools": {"sd-cli": str(exe)}})
        self.assertEqual(roles.tools()["sd-cli"], str(exe))
        self.assertIn("sd-cli", roles.summary()["tools"])

    def test_hub_daemon_refuses_loads_and_reports_roles(self):
        self.write({"roles": ["hub"]})
        g, c = FakeOllama(), FakeOllama()
        self.addCleanup(g.close)
        self.addCleanup(c.close)
        g.models["helper-x:latest"] = {"size": 1, "parameters": ""}
        srv = daemon.make_server("127.0.0.1", 0, b"r" * 64, daemon.Node(g.url, c.url))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        cl = NodeClient("127.0.0.1", srv.server_address[1], b"r" * 64)
        info = cl.info()
        self.assertEqual((info["roles"], info["caps"]), (["hub"], {"gpu": 0, "cpu": 0}))
        with self.assertRaises(NodeError) as e:
            cl.load("gpu", "helper-x:latest")
        self.assertEqual(e.exception.code, 409)
        self.assertIn("runs no AI", str(e.exception))
        self.assertEqual(g.loaded, {})


if __name__ == "__main__":
    unittest.main()
