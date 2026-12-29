"""M15: the rules + teaching kit: filled per machine / role, new files only, existing files never changed."""
import os
import pathlib
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from aistation import kit, roles, team  # noqa: E402


def front(text):
    """The YAML front matter of an agent file (between the first two ---)."""
    return text.split("---\n", 2)[1]


class Kit(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.d = pathlib.Path(self.tmp.name)
        self.proj = self.d / "proj"
        self.proj.mkdir()
        self.glob = self.d / "config" / "AGENTS.md"
        saved = (team.LOG, roles.CONFIG)
        team.LOG, roles.CONFIG = self.d / "actions.log", self.d / "config.json"
        self.addCleanup(lambda: (setattr(team, "LOG", saved[0]), setattr(roles, "CONFIG", saved[1])))

    def plan(self, rl, **kv):
        kv.setdefault("story_model", "")                 # never looks for the story machine on the real LAN
        return kit.plan(self.proj, "Proj", ["src"], machine="pc3", machine_roles=rl,
                        global_agents=self.glob, **kv)

    def names(self, items):
        return sorted(str(p.relative_to(self.d)) for p, _t in items)

    def test_what_each_machine_gets(self):
        hub = self.names(self.plan(["hub"]))
        self.assertEqual(hub, ["config/AGENTS.md"])                             # no AI: no helpers
        coder = self.names(self.plan(["code"]))
        self.assertIn("proj/.opencode/agents/helper.md", coder)
        self.assertIn("proj/.opencode/agents/helper-ram.md", coder)
        self.assertIn("proj/.ai/records/helper-ram/.keep", coder)
        self.assertIn("proj/.ai/COMMON-RULES.md", coder)
        self.assertIn("proj/VISION.md", coder)
        self.assertNotIn("proj/.opencode/agents/novice.md", coder)
        self.assertIn("proj/.opencode/agents/novice.md", self.names(self.plan(["voice", "automation"])))

    def test_filled_in_and_valid(self):
        items = dict(self.plan(["voice", "story", "automation"], gpu_model="ollama/g", cpu_model="ollama-cpu/c"))
        for p, t in items.items():
            self.assertNotIn("{{", t, p)
        g = items[self.glob]
        self.assertIn("pc3, roles: voice, story, automation", g)
        rules = items[self.proj / ".ai" / "RULES.md"]
        self.assertIn("You may change: `src`", rules)
        common = items[self.proj / ".ai" / "COMMON-RULES.md"]
        self.assertIn(f"kit version {kit.kit_version()}", common)
        self.assertIn("L9. A state flag needs an end", common)
        self.assertNotIn("Disassembly", common + rules)                           # game rules stay in their project
        self.assertIn("Out of scope", items[self.proj / "VISION.md"])
        self.assertIn("VISION.md", items[self.proj / ".opencode" / "agents" / "helper.md"])
        h = items[self.proj / ".opencode" / "agents" / "helper-ram.md"]
        self.assertIn("model: ollama-cpu/c", h)
        self.assertIn(f'resource: "{self.proj}/.ai/records/helper-ram/*"', h)
        self.assertIn('resource: "src/*"', h)
        self.assertNotIn("records/helper/*", h)                                   # only its own records
        n = items[self.proj / ".opencode" / "agents" / "novice.md"]
        self.assertIn('"*": ask', n)
        self.assertIn("edit: ask", n)
        try:
            import yaml
        except ImportError:
            return
        for p, t in items.items():
            if p.suffix == ".md" and "agents" in p.parts:
                meta = yaml.safe_load(front(t))
                self.assertIn("model", meta, p)
        self.assertEqual(yaml.safe_load(front(n))["permission"]["bash"], {"*": "ask"})
        perms = yaml.safe_load(front(h))["permissions"]
        self.assertEqual(perms[0], {"action": "*", "resource": "*", "effect": "deny"})

    def test_skills_tools_and_the_story_worker(self):
        items = dict(self.plan(["code"], story_model="aistation/pc2/gpt-oss:20b"))
        skills = sorted(p.parent.name for p in items if p.name == "SKILL.md")
        self.assertEqual(skills, ["aistation", "aistation-image", "aistation-story", "aistation-transcribe",
                                  "aistation-voice"])
        for p, t in items.items():
            if p.name == "SKILL.md":
                self.assertIn("aistation_ask_job", t, p)                       # the tools, not a shell
                self.assertIn(f"name: {p.parent.name}\n", t, p)
        h = items[self.proj / ".opencode" / "agents" / "helper.md"]
        self.assertIn('  - action: "aistation_*"\n    resource: "*"\n    effect: allow', h)
        self.assertIn('  - action: skill\n    resource: "aistation*"\n    effect: allow', h)
        self.assertIn("Your roles: code (GPU of pc3)", h)
        self.assertNotIn("bash", h)                                           # still no shell
        sw = items[self.proj / ".opencode" / "agents" / "story-writer.md"]
        self.assertIn("model: aistation/pc2/gpt-oss:20b", sw)
        self.assertIn('resource: "stories/*"', sw)
        self.assertIn('resource: ".ai/records/story-writer/*"', sw)
        self.assertNotIn('resource: "src/*"', sw)                             # never the code
        self.assertIn(self.proj / ".ai" / "records" / "story-writer" / ".keep", items)
        self.assertNotIn(self.proj / ".opencode" / "agents" / "story-writer.md", dict(self.plan(["code"])))
        n = dict(self.plan(["automation"]))[self.proj / ".opencode" / "agents" / "novice.md"]
        self.assertIn('"aistation_*": allow', n)

    def test_finds_the_story_machine(self):
        roles.set_setting("story_model", "gpt-oss-20b-32k:latest")
        self.assertEqual(kit.find_story_model(["code", "story"], "pc1"), "aistation/pc1/gpt-oss-20b-32k:latest")
        peers = [{"name": "off", "host": "a"}, {"name": "pc4", "host": "b"}]

        def info(n):
            if n["name"] == "off":
                raise OSError("down")
            return {"roles": ["voice", "story"], "story_model": "qwen3:14b"}
        self.assertEqual(kit.find_story_model(["code"], "pc1", peers, info), "aistation/pc4/qwen3:14b")
        self.assertIsNone(kit.find_story_model(["code"], "pc1", peers[:1], info))

    def test_existing_files_are_never_changed(self):
        rules = self.proj / ".ai" / "RULES.md"
        rules.parent.mkdir(parents=True)
        rules.write_text("my own rules\n")
        checked = {p: (st, diff) for p, _t, st, diff in kit.check(self.plan(["code"]))}
        self.assertEqual(checked[rules][0], "differs")
        self.assertIn("-my own rules", checked[rules][1])
        wrote = kit.install(kit.check(self.plan(["code"])))
        self.assertEqual(rules.read_text(), "my own rules\n")                     # untouched
        self.assertIn(rules.with_name("RULES.md.aistation-new"), wrote)
        again = {p: st for p, _t, st, _d in kit.check(self.plan(["code"]))}
        self.assertEqual(again[rules], "blocked")                                 # never a second copy
        self.assertTrue(all(st in ("same", "blocked") for st in again.values()), again)
        self.assertEqual(kit.install(kit.check(self.plan(["code"]))), [])
        self.assertIn("kit: wrote", team.LOG.read_text())


    def test_common_rules_update_unless_edited_vision_written_once(self):
        kit.install(kit.check(self.plan(["code"])))
        common, vision = self.proj / ".ai" / "COMMON-RULES.md", self.proj / "VISION.md"
        vision.write_text("# Proj\nOur purpose: ...\n")                         # the owner filled it in
        newer = [(p, t.replace("L1. Copy", "L0. A new lesson.\n- L1. Copy")) if p == common else (p, t)
                 for p, t in self.plan(["code"])]
        newer = [(p, kit._managed(t.rsplit("\n<!-- aistation-kit", 1)[0])) if p == common else (p, t)
                 for p, t in newer]
        st = {p: x for p, _t, x, _d in kit.check(newer)}
        self.assertEqual((st[common], st[vision]), ("update", "differs"))
        kit.install(kit.check(newer))
        self.assertIn("L0. A new lesson.", common.read_text())                    # the lesson arrived
        self.assertEqual(vision.read_text(), "# Proj\nOur purpose: ...\n")       # the owner's text is kept
        common.write_text(common.read_text().replace("L0. A new lesson.", "L0. Mine."))     # someone edits it
        st = {p: x for p, _t, x, _d in kit.check(self.plan(["code"]))}
        self.assertEqual(st[common], "differs")                                   # then it's theirs: never replaced
        kit.install(kit.check(self.plan(["code"])))
        self.assertIn("L0. Mine.", common.read_text())

    def test_projects_here(self):
        from aistation import profiles
        other = self.d / "other"
        other.mkdir()
        roles.set_setting("workspace", str(self.proj))
        saved = profiles.DIR
        profiles.DIR = self.d / "profiles"
        self.addCleanup(lambda: setattr(profiles, "DIR", saved))
        p = profiles.add("Sam", "pc3")
        profiles.add_project(p["id"], "Other", "pc3", str(other))
        profiles.add_project(p["id"], "Gone", "pc3", str(self.d / "missing"))
        profiles.add_project(p["id"], "Elsewhere", "pc9", str(self.d))
        profiles.add_project(p["id"], "Again", "pc3", str(self.proj))
        self.assertEqual(kit.projects_here("pc3"), [self.proj.resolve(), other.resolve()])


if __name__ == "__main__":
    unittest.main()
