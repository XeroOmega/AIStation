"""The node list and LAN discovery (UDP on localhost)."""
import json
import os
import pathlib
import socket
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from aistation import nodes, team  # noqa: E402

S = b"d" * 64
FACTS = {"host": "pc2", "port": 11500, "ip": "192.168.1.30", "mac": "02:00:00:00:00:30"}


class NodeList(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.saved = (nodes.FILE, team.LOG)
        nodes.FILE = pathlib.Path(self.tmp.name) / "nodes.json"
        team.LOG = pathlib.Path(self.tmp.name) / "actions.log"

    def tearDown(self):
        nodes.FILE, team.LOG = self.saved
        self.tmp.cleanup()

    def test_add_update_remove(self):
        self.assertEqual(nodes.load(), [])
        nodes.add("192.168.1.30", name="pc2")
        nodes.add("192.168.1.30", name="pc2", mac="aa:bb")        # same host: replaced, not doubled
        self.assertEqual(len(nodes.load()), 1)
        nodes.remember("192.168.1.30", 11500, mac="2c:f0", name="")
        n = nodes.load()[0]
        self.assertEqual((n["name"], n["mac"]), ("pc2", "2c:f0"))
        nodes.remove("192.168.1.30")
        self.assertEqual(nodes.load(), [])
        self.assertIn("nodes: added pc2", team.LOG.read_text())

    def test_public_addresses_cant_be_added(self):
        with self.assertRaisesRegex(RuntimeError, "not a private LAN address"):
            nodes.add("8.8.8.8")
        self.assertFalse(nodes.FILE.exists())

    def test_a_broken_file_reads_as_empty(self):
        nodes.FILE.write_text("{not json")
        self.assertEqual(nodes.load(), [])


class Discovery(unittest.TestCase):
    def start(self, secret=S, allow=lambda a: True):
        sock = nodes.serve_discovery(secret, lambda: dict(FACTS), port=0, bind="127.0.0.1", allow=allow)
        self.addCleanup(sock.close)
        return sock.getsockname()[1]

    def test_same_secret_answers(self):
        port = self.start()
        found = nodes.discover(S, timeout=1, port=port, targets=("127.0.0.1",))
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["host"], "pc2")
        self.assertEqual(found[0]["mac"], "02:00:00:00:00:30")
        self.assertEqual(found[0]["from"], "127.0.0.1")

    def test_other_secret_gets_no_answer(self):
        port = self.start(secret=b"o" * 64)
        self.assertEqual(nodes.discover(S, timeout=0.5, port=port, targets=("127.0.0.1",)), [])

    def test_non_lan_senders_get_no_answer(self):
        port = self.start(allow=lambda a: False)
        self.assertEqual(nodes.discover(S, timeout=0.5, port=port, targets=("127.0.0.1",)), [])

    def test_unsigned_old_or_junk_queries_get_no_answer(self):
        port = self.start()
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(0.5)
        self.addCleanup(s.close)
        old = nodes._signed(S, {"ais": "discover", "v": 1, "nonce": "n" * 12, "ts": int(time.time()) - 120})
        for pkt in (b"hello", json.dumps({"ais": "discover", "v": 1, "nonce": "x", "ts": int(time.time())}).encode(),
                    old, b"\xff" * 3000):
            s.sendto(pkt, ("127.0.0.1", port))
        with self.assertRaises(socket.timeout):
            s.recvfrom(4096)

    def test_forged_and_wrong_nonce_replies_are_ignored(self):
        # A fake "node" that answers with a bad signature, and one that replays an answer for another nonce.
        fake = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        fake.bind(("127.0.0.1", 0))
        self.addCleanup(fake.close)
        port = fake.getsockname()[1]
        import threading

        def answer():
            data, addr = fake.recvfrom(4096)
            fields = dict(FACTS, ais="here", v=1, nonce=json.loads(data)["nonce"], ts=int(time.time()))
            fake.sendto(json.dumps(dict(fields, sig="0" * 64)).encode(), addr)                  # forged
            fake.sendto(nodes._signed(S, dict(fields, nonce="someone-else")), addr)             # wrong nonce
        threading.Thread(target=answer, daemon=True).start()
        self.assertEqual(nodes.discover(S, timeout=0.7, port=port, targets=("127.0.0.1",)), [])


if __name__ == "__main__":
    unittest.main()
