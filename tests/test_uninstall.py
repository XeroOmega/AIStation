"""Uninstall: order, what each part removes, what is never touched (temp folders, fake programs)."""
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from aistation import ollama_api, power, team, uninstall  # noqa: E402


class Uninstall(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        d = pathlib.Path(t.name)
        self.root, self.home = d / "AIStation", d / "home"
        (self.root / "state").mkdir(parents=True)
        (self.root / "state" / "secret").write_text("s")
        (self.root / "aistationd.py").write_text("code")
        self.project = d / "proj" / ".ai"
        self.project.mkdir(parents=True)
        (self.project / "RULES.md").write_text("rules")
        unit = self.home / ".config/systemd/user/aistationd.service"
        app = self.home / ".local/share/applications/aistation.desktop"
        for p in (unit, app):
            p.parent.mkdir(parents=True)
            p.write_text("x")
        patches = [mock.patch.object(uninstall, "ROOT", self.root), mock.patch.object(uninstall, "UNIT", unit),
                   mock.patch.object(uninstall, "LAUNCHERS", [app]), mock.patch.object(uninstall, "HOME", self.home),
                   mock.patch.object(team, "STATE", self.root / "state"),
                   mock.patch.object(team, "CONFIG", self.home / ".config/opencode/opencode.json"),
                   mock.patch.object(team, "LOG", d / "actions.log")]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.unit, self.app = unit, app
        self.store = {"helper-gemma4": 1, "helper-qwen36-cpu": 1, "gemma4:26b": 1, "qwen3.6:35b": 1}
        self.deleted, self.cmds = [], []

    def models(self, host=ollama_api.GPU):
        return [{"name": n} for n in self.store]

    def delete(self, name, host=ollama_api.GPU):
        if name not in self.store:
            raise RuntimeError("not found")             # the second Ollama, same store
        del self.store[name]
        self.deleted.append(name)

    def runner(self, cmd, timeout=600):
        self.cmds.append(cmd)
        return (0, "On: removed\nSystem changes undone.") if "uninstall-system.sh" in cmd[-1] else (0, "")

    def test_everything(self):
        lines = []
        with mock.patch.object(ollama_api, "models", self.models), mock.patch.object(ollama_api, "delete",
                                                                                      self.delete):
            note = uninstall.run(["state", "daemon", "system", "models"], lines.append, self.runner)
        self.assertEqual(sorted(self.deleted), ["helper-gemma4", "helper-qwen36-cpu"])     # base models stay
        self.assertNotIn("couldn't remove", "\n".join(lines))                          # shared store: no error
        self.assertTrue(self.cmds[0][-1].endswith("setup/uninstall-system.sh"))       # system first ...
        self.assertEqual(self.cmds[1], ["systemctl", "--user", "disable", "--now", "aistationd"])   # ... then daemon
        self.assertFalse(self.unit.exists() or self.app.exists())
        self.assertFalse((self.root / "state").exists())                              # state last
        self.assertTrue((self.root / "aistationd.py").exists())                       # the code stays
        self.assertEqual((self.project / "RULES.md").read_text(), "rules")             # projects untouched
        self.assertIn(f"The code is still in {self.root}", note)

    def test_only_some_parts(self):
        import json
        oc = team.CONFIG
        oc.parent.mkdir(parents=True)
        oc.write_text(json.dumps({"$schema": "x", "provider": {"ollama": {"models": {"helper-gemma4": {}}}},
                                  "providers": {"other": {}, "aistation": {"package": "x"}}}))
        note = uninstall.run(["daemon"], lambda s: None, self.runner)
        self.assertEqual(json.loads(oc.read_text()), {"$schema": "x", "provider": {"ollama": {"models": {
            "helper-gemma4": {}}}}, "providers": {"other": {}}})        # exactly the "aistation" entry went
        self.assertTrue((self.root / "state" / "secret").exists())
        self.assertIn("Kept: the helper models AIStation made (helper-...); system changes; settings and data", note)
        self.assertEqual(uninstall.run([], print, self.runner), "nothing chosen: nothing removed")

    def test_cancelled_password_is_said(self):
        lines = []
        uninstall.undo_system(lines.append, lambda cmd, timeout=600: (126, "Not authorized"))
        self.assertIn("NOT undone (exit 126; wrong password or cancelled?)", lines[-1])

    def test_never_removes_a_strange_state_folder(self):
        with mock.patch.object(team, "STATE", self.home):
            lines = []
            uninstall.remove_state(lines.append)
        self.assertTrue(self.home.exists())
        self.assertIn("isn't AIStation's own state folder", lines[0])


class CanSuspend(unittest.TestCase):
    def test_asks_polkit_for_this_process(self):
        seen = []

        def run(cmd, **kw):
            seen.append(cmd)
            return mock.Mock(returncode=0)
        self.assertTrue(power.can_suspend(run))
        self.assertEqual(seen[0][:4], ["pkcheck", "--action-id", "org.freedesktop.login1.suspend", "--process"])
        pid, start, uid = seen[0][4].split(",")
        self.assertEqual(int(start), power._start_time())
        self.assertFalse(power.can_suspend(lambda cmd, **kw: mock.Mock(returncode=2)))    # needs a password
        self.assertIsNone(power.can_suspend(mock.Mock(side_effect=FileNotFoundError)))


if __name__ == "__main__":
    unittest.main()
