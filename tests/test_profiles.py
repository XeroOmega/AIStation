"""M17: user profiles: per installation, PIN (checked locally, wait after 5 wrong), projects, sessions, hub sync."""
import datetime
import json
import os
import pathlib
import sys
import tempfile
import threading
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from aistation import roles, daemon, hub, profiles, team  # noqa: E402
from aistation.node_api import NodeClient, NodeError  # noqa: E402

SECRET = b"p" * 64


class Profiles(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.d = pathlib.Path(self.tmp.name)
        saved = (profiles.DIR, team.LOG, roles.CONFIG)
        profiles.DIR, team.LOG = self.d / "profiles", self.d / "actions.log"
        roles.CONFIG = self.d / "config.json"     # a sync settles the commander: never in the real settings
        self.addCleanup(lambda: (setattr(profiles, "DIR", saved[0]), setattr(team, "LOG", saved[1]),
                                 setattr(roles, "CONFIG", saved[2])))
        profiles._fails.clear()

    def test_add_and_names(self):
        p = profiles.add("Alex Smith", "pc1")
        self.assertEqual((p["id"], p["name"], p["home"], p["pin"]), ("alex-smith", "Alex Smith", "pc1", None))
        with self.assertRaisesRegex(ValueError, "already"):
            profiles.add("alex smith", "pc2")
        with self.assertRaises(ValueError):
            profiles.add("!!!", "pc1")
        with self.assertRaises(KeyError):
            profiles.get("../secret")
        self.assertEqual([x["id"] for x in profiles.all_profiles()], ["alex-smith"])

    def test_pin(self):
        profiles.add("Sam", "pc2")
        self.assertTrue(profiles.check_pin("sam", ""))              # no PIN yet: the first use sets one
        with self.assertRaisesRegex(ValueError, "4 to 8 digits"):
            profiles.set_pin("sam", "12a4")
        profiles.set_pin("sam", "2468")
        stored = json.loads((profiles.DIR / "sam.json").read_text())["pin"]
        self.assertNotIn("2468", json.dumps(stored))                   # only a salted hash is kept
        self.assertTrue(profiles.check_pin("sam", "2468"))
        with self.assertRaisesRegex(PermissionError, "old PIN"):
            profiles.set_pin("sam", "1111", old="0000")
        for _ in range(profiles.TRIES - 1):                        # the wrong old PIN above was try 1
            self.assertFalse(profiles.check_pin("sam", "0000"))
        with self.assertRaisesRegex(PermissionError, "wait"):
            profiles.check_pin("sam", "2468")                         # even the right PIN waits
        with mock.patch.object(profiles.time, "monotonic", return_value=profiles.time.monotonic() + 61):
            self.assertTrue(profiles.check_pin("sam", "2468"))
        profiles.set_pin("sam", "1357", old="2468")
        self.assertTrue(profiles.check_pin("sam", "1357"))

    def test_projects_sessions_prefs(self):
        profiles.add("Sam", "pc2")
        profiles.add_project("sam", "game", "pc2", "/home/s/game")
        p = profiles.add_project("sam", "game2", "pc2", "/home/s/game")    # same place: replaced, not doubled
        self.assertEqual([x["name"] for x in p["projects"]], ["game2"])
        for i in range(25):
            p = profiles.note_session("sam", "pc2", f"ses_{i}", f"t{i}")
        p = profiles.note_session("sam", "pc2", "ses_10", "again")
        self.assertEqual(len(p["sessions"]), profiles.MAX_SESSIONS)
        self.assertEqual((p["sessions"][0]["id"], p["sessions"][0]["title"]), ("ses_10", "again"))
        self.assertEqual(len({s["id"] for s in p["sessions"]}), profiles.MAX_SESSIONS)
        p = profiles.set_pref("sam", "face", "simple")
        self.assertEqual(p["prefs"], {"face": "simple"})

    def test_sync_through_the_hub_newer_wins(self):
        hub_dir, here = self.d / "hub-profiles", self.d / "profiles"
        r = hub.Router(store=self.d / "store", secret=SECRET, nodes_fn=lambda: [], floor_gb=0)
        node = daemon.Node("http://127.0.0.1:9", "http://127.0.0.1:9", hub=r)
        # the hub runs in this same process: point profiles.DIR at the hub's folder while it answers
        real_list, real_put = node.profiles_list, node.profiles_put

        def as_hub(fn):
            def call(body, who):
                prev, profiles.DIR = profiles.DIR, hub_dir
                try:
                    return fn(body, who)
                finally:
                    profiles.DIR = prev
            return call
        node.profiles_list, node.profiles_put = as_hub(real_list), as_hub(real_put)   # before make_server binds them
        srv = daemon.make_server("127.0.0.1", 0, SECRET, node)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        cl = NodeClient("127.0.0.1", srv.server_address[1], SECRET)

        profiles.add("Sam", "pc2")
        profiles.set_pin("sam", "2468")
        self.assertIn("0 in, 1 out", profiles.sync(cl))
        self.assertEqual(json.loads((hub_dir / "sam.json").read_text())["name"], "Sam")
        # another machine changed it on the hub later: it comes back here
        theirs = json.loads((hub_dir / "sam.json").read_text())
        theirs.update(home="pc9", updated=datetime.datetime.now().isoformat(timespec="microseconds"))
        (hub_dir / "sam.json").write_text(json.dumps(theirs))
        self.assertIn("1 in, 0 out", profiles.sync(cl))
        self.assertEqual(profiles.get("sam")["home"], "pc9")
        self.assertTrue(profiles.check_pin("sam", "2468"))               # the PIN hash travelled, not the PIN
        self.assertIn("not synced", profiles.sync(NodeClient("127.0.0.1", 9, SECRET)))
        # deleting spreads: the hub's (older) copy doesn't bring it back, and other copies learn it
        proj = self.d / "sams-game"
        proj.mkdir()
        (proj / "level1.txt").write_text("keep me")
        profiles.add_project("sam", "game", "pc2", str(proj))
        with self.assertRaisesRegex(PermissionError, "wrong PIN"):
            profiles.remove("sam", "0000")
        profiles.remove("sam", "2468")
        self.assertEqual(profiles.all_profiles(), [])
        self.assertIn("0 in, 1 out", profiles.sync(cl))
        self.assertTrue(json.loads((hub_dir / "sam.json").read_text())["deleted"])
        self.assertEqual((proj / "level1.txt").read_text(), "keep me")           # project files untouched
        other = self.d / "other-machine"
        profiles.DIR = other
        other.mkdir()
        (other / "sam.json").write_text(json.dumps(theirs))                      # an old copy elsewhere
        self.assertIn("1 in", profiles.sync(cl))
        self.assertEqual(profiles.all_profiles(), [])                            # deleted there too
        profiles.DIR = here
        p = profiles.add("Sam", "pc3")                                           # the name can be used again
        self.assertEqual((p["home"], p["pin"]), ("pc3", None))

    def test_only_the_hub_serves_profiles(self):
        node = daemon.Node("http://127.0.0.1:9", "http://127.0.0.1:9")
        srv = daemon.make_server("127.0.0.1", 0, SECRET, node)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        with self.assertRaises(NodeError) as e:
            NodeClient("127.0.0.1", srv.server_address[1], SECRET).profiles()
        self.assertEqual(e.exception.code, 503)


if __name__ == "__main__":
    unittest.main()
