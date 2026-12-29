"""Team tab: which model the GPU helper and the RAM helper use; swap (backed up) and Undo."""
from gi.repository import Adw, Gtk

from .. import ollama_api as api
from .. import team
from .common import bg, combo_text, esc


class TeamTab:
    key, title, icon = "team", "Team", "system-users-symbolic"

    def __init__(self, win):
        self.win = win
        page = Adw.PreferencesPage()
        g = Adw.PreferencesGroup(title="Who does the work (this machine)")
        page.add(g)
        g.set_description("Swapping changes only the model each helper uses (its agent file's model line and "
                          "description, and its entry in opencode.json). Rules and permissions stay. Every change is "
                          "backed up; Undo puts the last one back (keeping any later edits to those files).")
        self.rows = {}
        for slot, title in (("gpu", "GPU helper  (agent 'helper': fast, short tasks)"),
                            ("cpu", "RAM helper  (agent 'helper-ram': slow, long careful tasks)")):
            row = Adw.ComboRow(title=title, model=Gtk.StringList())
            apply = Gtk.Button(label="Use this", valign=Gtk.Align.CENTER)
            apply.connect("clicked", lambda _b, s=slot: self._assign(s))
            row.add_suffix(apply)
            g.add(row)
            self.rows[slot] = row
        undo_group = Adw.PreferencesGroup()
        self.undo_row = Adw.ActionRow(title="Undo the last change")
        ub = Gtk.Button(label="Undo", valign=Gtk.Align.CENTER)
        ub.connect("clicked", self._undo)
        self.undo_row.add_suffix(ub)
        undo_group.add(self.undo_row)
        page.add(undo_group)
        self.widget = page

    def fill(self, gpu, cpu, use):
        names = [m["name"] for m in self.win.models if m["name"].startswith("helper-")]
        here = team.has_workspace()
        for slot, row in self.rows.items():
            cur = team.current(slot)
            row.set_sensitive(here)
            row.set_subtitle(esc(f"now: {cur}" if here else f"no helper agents on this machine ({team.WS})"))
            row.set_model(Gtk.StringList.new(names))
            for i, n in enumerate(names):
                if n in (cur, f"{cur}:latest"):
                    row.set_selected(i)
        lb = team.last_backup()
        self.undo_row.set_subtitle(esc(lb[1]["why"] if lb else "nothing to undo"))

    def _assign(self, slot):
        name = combo_text(self.rows[slot])
        if not name:
            return
        other = "cpu" if slot == "gpu" else "gpu"
        if team.current(other) in (name, name.removesuffix(":latest")):
            self.win.toast(f"{name} is already the {other.upper()} helper: one model per slot")
            return

        def work():
            params = api.params_of(name)
            notes = []
            if "num_ctx" in params:
                ctx = int(params["num_ctx"])
            else:
                ctx = 65536
                notes.append(f"{name} has no num_ctx; assumed 64K")
            if slot == "cpu" and params.get("num_gpu") != "0":
                notes.append("this model doesn't switch the GPU off; on the CPU Ollama it runs on the CPU anyway")
            return team.assign(slot, name, ctx), notes

        def finished(r):
            (changed, old), notes = r
            for n in notes:
                self.win.toast(f"Note: {n}")
            if not changed:
                self.win.toast(f"{slot.upper()} helper already uses {name}: nothing changed")
            else:
                self.win.team_changed()
                self.win.toast(f"{slot.upper()} helper: {old} -> {name}")
            self.win.refresh()
        bg(work, finished, self.win.error)

    def _undo(self, *_):
        def finished(what):
            self.win.toast(f"Undone: {what}" if what else "Nothing to undo")
            if what:
                self.win.team_changed()
            self.win.refresh()
        bg(team.undo, finished, self.win.error)
