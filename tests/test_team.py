"""Team swaps and undo, on temporary copies (never the real agent files or opencode.json)."""
import json
import os
import pathlib
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from aistation import team  # noqa: E402

AGENT = """---
description: Local helper on the GPU (Gemma 4 12B, 64K context, chosen by the 2026-12-27 bench): the fast one.
mode: all
model: ollama/helper-gemma4
permissions:
  - action: read
    effect: allow
---
You are the local helper (GPU, Gemma 4 12B; agent `helper`). Follow .ai/RULES.md.
Rules text that must never change.
"""
RAM = AGENT.replace("on the GPU", "on system RAM").replace("ollama/helper-gemma4", "ollama-cpu/helper-qwen36-cpu")
CONFIG = {"$schema": "https://opencode.ai/config.json",
          "provider": {"ollama": {"models": {"helper-gemma4": {"name": "old"}}},
                       "ollama-cpu": {"models": {}}, "other": {"x": 1}}}


class Team(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = pathlib.Path(self.tmp.name)
        self.saved = (team.SLOTS, team.CONFIG, team.BACKUPS, team.LOG)
        self.gpu, self.cpu, self.cfg = d / "helper.md", d / "helper-ram.md", d / "opencode.json"
        self.gpu.write_text(AGENT)
        self.cpu.write_text(RAM)
        self.cfg.write_text(json.dumps(CONFIG, indent=4))      # not team's own formatting, on purpose
        team.SLOTS = {"gpu": dict(team.SLOTS["gpu"], file=self.gpu), "cpu": dict(team.SLOTS["cpu"], file=self.cpu)}
        team.CONFIG, team.BACKUPS, team.LOG = self.cfg, d / "backups", d / "actions.log"

    def tearDown(self):
        team.SLOTS, team.CONFIG, team.BACKUPS, team.LOG = self.saved
        self.tmp.cleanup()

    def test_current_and_in_use(self):
        self.assertEqual(team.current("gpu"), "helper-gemma4")
        self.assertEqual(team.in_use()["helper-qwen36-cpu:latest"], "cpu")

    def test_assign_changes_only_the_model_lines_and_entry(self):
        changed, old = team.assign("gpu", "helper-new:latest", 32768, label="New 9B")
        self.assertEqual((changed, old), (True, "helper-gemma4"))
        text = self.gpu.read_text()
        self.assertIn("model: ollama/helper-new\n", text)
        self.assertIn("(New 9B, 32K context, set by AIStation", text)
        self.assertIn("You are the local helper (GPU, New 9B; agent `helper`)", text)
        self.assertIn("Rules text that must never change.", text)
        self.assertEqual(len(text.splitlines()), len(AGENT.splitlines()))
        cfg = json.loads(self.cfg.read_text())
        self.assertEqual(cfg["provider"]["ollama"]["models"]["helper-new"]["limit"]["context"], 32768)
        self.assertEqual(cfg["provider"]["other"], {"x": 1})
        self.assertIn("assign: gpu helper helper-gemma4 -> helper-new", team.LOG.read_text())

    def test_same_model_twice_changes_nothing_the_second_time(self):
        team.assign("gpu", "helper-gemma4", 65536)
        before = (self.gpu.read_bytes(), self.cfg.read_bytes(), len(list(team.BACKUPS.iterdir())))
        self.assertEqual(team.assign("gpu", "helper-gemma4", 65536), (False, "helper-gemma4"))
        self.assertEqual(before, (self.gpu.read_bytes(), self.cfg.read_bytes(), len(list(team.BACKUPS.iterdir()))))

    def test_undo_is_byte_for_byte_when_nothing_else_changed(self):
        a, c = self.gpu.read_bytes(), self.cfg.read_bytes()
        team.assign("gpu", "helper-new", 32768)
        self.assertEqual(team.undo(), "gpu helper helper-gemma4 -> helper-new (32K)")
        self.assertEqual((self.gpu.read_bytes(), self.cfg.read_bytes()), (a, c))
        self.assertIsNone(team.undo())

    def test_undo_keeps_later_edits(self):
        team.assign("gpu", "helper-new", 32768)
        # Someone edits the prompt and adds a provider after the swap.
        self.gpu.write_text(self.gpu.read_text().replace("Rules text", "Edited rules text"))
        cfg = json.loads(self.cfg.read_text())
        cfg["provider"]["added-later"] = {"y": 2}
        self.cfg.write_text(json.dumps(cfg))
        team.undo()
        text = self.gpu.read_text()
        self.assertIn("Edited rules text", text)
        self.assertIn("model: ollama/helper-gemma4\n", text)
        self.assertEqual(text, AGENT.replace("Rules text", "Edited rules text"))
        cfg = json.loads(self.cfg.read_text())
        self.assertEqual(cfg["provider"]["added-later"], {"y": 2})
        self.assertNotIn("helper-new", cfg["provider"]["ollama"]["models"])
        self.assertEqual(cfg["provider"]["ollama"]["models"]["helper-gemma4"], {"name": "old"})

    def test_undo_restores_a_replaced_entry(self):
        team.assign("gpu", "helper-new", 32768)
        team.assign("gpu", "helper-gemma4", 65536)          # replaces the old {"name": "old"} entry
        cfg = json.loads(self.cfg.read_text())
        cfg["note"] = "later"
        self.cfg.write_text(json.dumps(cfg))
        team.undo()
        cfg = json.loads(self.cfg.read_text())
        self.assertEqual(cfg["provider"]["ollama"]["models"]["helper-gemma4"], {"name": "old"})
        self.assertEqual(cfg["note"], "later")
        self.assertEqual(team.current("gpu"), "helper-new")

    def test_undo_refuses_when_the_swap_lines_are_gone(self):
        team.assign("gpu", "helper-new", 32768)
        self.gpu.write_text(self.gpu.read_text().replace("model: ollama/helper-new", "model: ollama/hand-edit"))
        cfg_before = self.cfg.read_bytes()
        with self.assertRaisesRegex(RuntimeError, "restore it by hand"):
            team.undo()
        self.assertEqual(self.cfg.read_bytes(), cfg_before)          # nothing half-written
        self.assertIsNotNone(team.last_backup())                     # backup kept

    def test_backups_in_the_same_second_never_share_a_folder(self):
        team.assign("gpu", "helper-a", 8192)
        team.assign("gpu", "helper-b", 8192)
        team.assign("gpu", "helper-c", 8192)
        self.assertEqual(len(list(team.BACKUPS.glob("*/manifest.json"))), 3)
        for expect in ("helper-b", "helper-a", "helper-gemma4"):
            team.undo()
            self.assertEqual(team.current("gpu"), expect)

    def test_old_style_backup_still_undoes(self):
        d = team.BACKUPS / "20261227-170149"
        d.mkdir(parents=True)
        (d / "0_helper.md").write_text(AGENT)
        (d / "manifest.json").write_text(json.dumps({"why": "old", "files": {"0_helper.md": str(self.gpu)}}))
        time.sleep(0.01)
        self.gpu.write_text("changed")
        self.assertEqual(team.undo(), "old")
        self.assertEqual(self.gpu.read_text(), AGENT)

    def test_machine_without_the_workspace(self):
        self.gpu.unlink()
        self.cpu.unlink()
        self.assertFalse(team.has_workspace())
        self.assertIsNone(team.current("gpu"))
        self.assertEqual(team.in_use(), {})

    def test_missing_provider_is_an_error_and_writes_nothing(self):
        self.cfg.write_text(json.dumps({"provider": {"ollama": {}}}))
        before = self.cpu.read_bytes()
        with self.assertRaisesRegex(RuntimeError, "ollama-cpu"):
            team.assign("cpu", "helper-x", 8192)
        self.assertEqual(self.cpu.read_bytes(), before)
        self.assertFalse(team.BACKUPS.exists())


if __name__ == "__main__":
    unittest.main()
