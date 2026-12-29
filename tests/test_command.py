"""The commander: only that profile (by its PIN) may change the helpers' rules and training setup."""
import os
import pathlib
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from aistation import command, kit, profiles, roles, team  # noqa: E402


class Commander(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        d = pathlib.Path(self.tmp.name)
        saved = (roles.CONFIG, team.LOG, profiles.DIR)
        roles.CONFIG, team.LOG, profiles.DIR = d / "config.json", d / "actions.log", d / "profiles"
        self.addCleanup(lambda: (setattr(roles, "CONFIG", saved[0]), setattr(team, "LOG", saved[1]),
                                 setattr(profiles, "DIR", saved[2])))
        profiles._fails.clear()
        self.addCleanup(profiles._fails.clear)
        self.boss = profiles.add("Alex", "pc1")
        profiles.set_pin(self.boss["id"], "1234")
        self.other = profiles.add("Sam", "pc3")
        profiles.set_pin(self.other["id"], "5678")
        self.d = d

    def test_nobody_may_change_rules_before_a_commander_is_set(self):
        with self.assertRaisesRegex(PermissionError, "no commander is set"):
            command.require("1234")

    def test_only_the_commanders_pin(self):
        command.set_commander("Alex", "1234")
        self.assertEqual(command.name(), "Alex")
        command.require("1234")                                          # fine
        for pin in ("5678", "", None):                                   # Sam's PIN, nothing
            with self.assertRaisesRegex(PermissionError, r"only the commander \(Alex\) may .*wrong PIN"):
                command.require(pin)
        self.assertIn("Alex is now the commander", team.LOG.read_text())

    def test_a_commander_needs_a_pin_and_changing_needs_both(self):
        nopin = profiles.add("Kim", "pc2")
        with self.assertRaisesRegex(PermissionError, "has no PIN yet"):
            command.set_commander("Kim", "")
        with self.assertRaisesRegex(PermissionError, "isn't on this machine"):
            command.set_commander("Nobody", "1")
        command.set_commander("Alex", "1234")
        with self.assertRaisesRegex(PermissionError, "choose a new commander"):
            command.set_commander("Sam", "5678")                         # Sam can't make himself commander
        with self.assertRaisesRegex(PermissionError, "wrong PIN for Sam"):
            command.set_commander("Sam", "0000", "1234")                 # nor be made one without his PIN
        command.set_commander("Sam", "5678", "1234")
        self.assertEqual(command.name(), "Sam")
        self.assertTrue(nopin)

    def test_app_profile_check(self):
        command.set_commander("Alex", "1234")
        self.assertTrue(command.is_commander(profiles.get(self.boss["id"])))
        self.assertFalse(command.is_commander(profiles.get(self.other["id"])))
        self.assertFalse(command.is_commander(None))

    def test_rules_name_the_commander(self):
        roles.set_setting("owner", "Alex")
        command.set_commander("Sam", "5678")
        items = dict(kit.plan(self.d / "proj", "Proj", [], machine="pc3", machine_roles=["code"],
                              global_agents=self.d / "AGENTS.md"))
        common = items[self.d / "proj" / ".ai" / "COMMON-RULES.md"]
        self.assertIn("Sam is the COMMANDER, and Claude is the AUDITOR", common)
        self.assertIn("C12. Only the commander (Sam) and the auditor (Claude)", common)
        self.assertIn("Only Sam (the commander) and Claude (the auditor)", items[self.d / "proj" / ".ai" / "RULES.md"])
        self.assertIn("- Sam: the commander; decides everything", items[self.d / "AGENTS.md"])


    def test_first_user_on_a_fresh_install(self):
        self.assertEqual(command.settle(), "Alex is the commander: the first user decides the helpers' rules and "
                                           "training setup")                     # Alex was made first
        self.assertEqual(command.name(), "Alex")
        self.assertEqual(command.settle(), "")                                    # decided once, never again
        self.assertEqual(command.name(), "Alex")

    def test_no_pin_no_commander(self):
        profiles.remove(self.boss["id"], "1234")
        profiles.remove(self.other["id"], "5678")
        profiles.add("Kim", "pc2")                                                # no PIN yet
        self.assertEqual((command.settle(), command.name()), ("", None))

    def test_joining_a_lan_takes_the_hubs_commander(self):
        class Hub:
            def __init__(self, c):
                self.c, self.told = c, []

            def info(self):
                return {"commander": self.c}

            def put_profiles(self, items, commander=None):
                self.told.append(commander)
        self.assertIn("Sam is the commander (from the hub)", command.settle(Hub("Sam")))
        self.assertEqual(command.name(), "Sam")                                   # not Alex, though older here
        fresh = Hub(None)
        roles.set_setting("commander", None)
        self.assertIn("Alex is the commander", command.settle(fresh))
        self.assertEqual(fresh.told, ["Alex"])                                    # the fresh hub is told
        self.assertIn("the hub's is Sam", command.settle(Hub("Sam")))             # a mismatch is only reported
        self.assertEqual(command.name(), "Alex")

    def test_silent_hub_decides_nothing(self):
        class Down:
            def info(self):
                raise OSError("no route")
        self.assertIn("chosen at the next sync", command.settle(Down()))
        self.assertIn("chosen at the next sync", command.settle(None, hub_set=True))
        self.assertIsNone(command.name())

    def test_a_hub_learns_once(self):
        command.hub_heard("Alex")
        command.hub_heard("Sam")                                                  # a second claim changes nothing
        self.assertEqual(command.name(), "Alex")


    def test_the_commander_chooses_the_auditor(self):
        self.assertEqual(command.auditor(), "Claude")                             # the default
        with self.assertRaisesRegex(PermissionError, "no commander is set"):
            command.set_auditor("Other AI", "1234")
        command.set_commander("Alex", "1234")
        with self.assertRaisesRegex(PermissionError, r"only the commander \(Alex\) may choose the auditor"):
            command.set_auditor("Other AI", "5678")                               # Sam can't
        with self.assertRaisesRegex(ValueError, "1-40 letters"):
            command.set_auditor("../bad\nname", "1234")
        self.assertEqual(command.set_auditor("Other AI", "1234"), "Other AI")
        items = dict(kit.plan(self.d / "proj", "Proj", [], machine="pc3", machine_roles=["code"],
                              global_agents=self.d / "AGENTS.md"))
        common = items[self.d / "proj" / ".ai" / "COMMON-RULES.md"]
        self.assertIn("Other AI is the AUDITOR", common)
        self.assertIn("Other AI reviews each record", common)
        self.assertNotIn("Claude", common + items[self.d / "AGENTS.md"] + items[self.d / "proj" / ".ai" / "RULES.md"])
        self.assertIn("## For the auditor (Other AI)", items[self.d / "AGENTS.md"])
        self.assertIn("choose their own helper models", items[self.d / "AGENTS.md"])


if __name__ == "__main__":
    unittest.main()
