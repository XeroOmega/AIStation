"""M11: plain words -> job type, settings per type, remembered settings, the OpenCode skill in the kit."""
import json
import os
import pathlib
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from aistation import jobs, kit, request, roles, team  # noqa: E402


class Request(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.d = pathlib.Path(self.tmp.name)
        saved = (roles.CONFIG, team.LOG)
        roles.CONFIG, team.LOG = self.d / "config.json", self.d / "actions.log"
        self.addCleanup(lambda: (setattr(roles, "CONFIG", saved[0]), setattr(team, "LOG", saved[1])))

    def test_guess_only_known_types(self):
        self.assertEqual(request.guess_type("please test the system"), "selftest")
        self.assertIsNone(request.guess_type("what's for dinner"))
        self.assertIsNone(request.guess_type("draw a red fox"))       # no image type on this AIStation yet
        jobs.TYPES["image"] = jobs.TYPES["selftest"]
        self.addCleanup(jobs.TYPES.pop, "image")
        self.assertEqual(request.guess_type("Draw a red fox"), "image")
        self.assertIsNone(request.guess_type("make a short video clip of a fox"))   # "short" isn't "art"; no video type
        self.assertEqual(request.guess_type("a picture, please!"), "image")

    def test_params_for(self):
        self.assertEqual(request.params_for("selftest", "hi"), {"text": "hi"})
        self.assertEqual(request.params_for("image", "a fox", {"steps": 20}), {"prompt": "a fox", "steps": 20})
        self.assertEqual(request.params_for("image", "a fox", {"prompt": "kept"}), {"prompt": "kept"})
        self.assertEqual(len(request.params_for("selftest", "x" * 900)["text"]), 500)

    def test_settings_kept_and_hub_off(self):
        roles.set_roles(["code"])
        roles.set_setting("face", "simple")
        roles.set_setting("hub", "")
        self.assertEqual(json.loads(roles.CONFIG.read_text()), {"roles": ["code"], "face": "simple", "hub": ""})
        self.assertEqual(roles.setting("face"), "simple")
        self.assertIsNone(request.hub_host())
        roles.set_setting("hub", "192.168.1.250")
        self.assertEqual(request.hub_host(), "192.168.1.250")

    def test_kit_installs_the_skill_except_on_the_hub(self):
        g = self.d / "cfg" / "AGENTS.md"
        items = dict(kit.plan(self.d / "p", "P", [], machine="pc1", machine_roles=["code"], global_agents=g))
        skill = items[self.d / "cfg" / "skills" / "aistation" / "SKILL.md"]
        self.assertIn("name: aistation", skill)
        self.assertIn(f"python3 {kit.KIT.parent}/aistationd.py --ask", skill)
        self.assertIn("selftest", skill)
        self.assertNotIn("{{", skill)
        hub = dict(kit.plan(self.d / "p", "P", [], machine="server", machine_roles=["hub"], global_agents=g))
        self.assertEqual(list(hub), [g])


if __name__ == "__main__":
    unittest.main()
