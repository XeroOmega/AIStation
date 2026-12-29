"""The hub learns the LAN's machines from discovery (no app on a headless hub)."""
import pathlib
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from aistation import nodes, team  # noqa: E402


class Learn(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        saved = (nodes.FILE, team.LOG)
        nodes.FILE, team.LOG = pathlib.Path(t.name) / "nodes.json", pathlib.Path(t.name) / "actions.log"
        self.addCleanup(lambda: (setattr(nodes, "FILE", saved[0]), setattr(team, "LOG", saved[1])))

    def test_adds_moves_and_skips(self):
        nodes.add("192.168.1.20", name="pc1")
        found = [{"host": "pc1", "port": 11500, "ip": "192.168.1.20", "mac": "aa:bb:cc:00:00:01", "from": "192.168.1.20"},
                 {"host": "pc2", "port": 11500, "ip": "192.168.1.30", "mac": "aa:bb:cc:00:00:02", "from": "192.168.1.30"},
                 {"host": "hub", "port": 11500, "ip": "192.168.1.250", "mac": "aa:bb:cc:00:00:09", "from": "192.168.1.250"},
                 {"host": "far", "port": 11500, "ip": "8.8.8.8", "mac": "", "from": "8.8.8.8"}]
        self.assertEqual(nodes.learn(found, me="hub"), ["pc2"])                  # not itself, not off the LAN
        by = {n["name"]: n for n in nodes.load()}
        self.assertEqual(sorted(by), ["pc1", "pc2"])
        self.assertEqual(by["pc1"]["mac"], "aa:bb:cc:00:00:01")                  # a known one gets its MAC
        self.assertEqual(nodes.learn(found, me="hub"), [])                       # nothing new: nothing written
        moved = [dict(found[1], ip="192.168.1.31", **{"from": "192.168.1.31"})]
        self.assertEqual(nodes.learn(moved, me="hub"), ["pc2"])                  # DHCP gave it a new address
        self.assertEqual([n["host"] for n in nodes.load() if n["name"] == "pc2"], ["192.168.1.31"])
        self.assertEqual(len(nodes.load()), 2)


if __name__ == "__main__":
    unittest.main()
