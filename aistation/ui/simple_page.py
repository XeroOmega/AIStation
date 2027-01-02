"""The Simple page (M11): the main face for everyday use. Ask in plain words, pick where results go, see recent
results and saved recipes. One header button swaps to the full AIStation and back (remembered per machine)."""
import pathlib
import socket
import time

from gi.repository import Adw, Gio, GLib, Gtk

from .. import jobs, profiles, request, roles
from .common import bg, esc
from .session_pane import SessionPane

RECIPES = pathlib.Path.home() / "AIStation-recipes"
AUTO = "Let AIStation guess"


def _open(path):
    Gtk.FileLauncher.new(Gio.File.new_for_path(str(path))).launch(None, None, None, None)


class SimplePage:
    def __init__(self, win):
        self.win = win
        self.page = Adw.PreferencesPage()
        self.widget = self.page
        self.busy = False

        ask = Adw.PreferencesGroup(title="Ask", description="Say what you want made. AIStation picks the best "
                                                            "machine, wakes it if needed, and saves the result here.")
        self.entry = Adw.EntryRow(title="What do you want?")
        self.entry.connect("changed", self._guess)
        self.entry.connect("entry-activated", self._send)
        ask.add(self.entry)
        self.types = [AUTO] + sorted(jobs.TYPES)
        self.kind = Adw.ComboRow(title="Kind of job", model=Gtk.StringList.new(self.types))
        ask.add(self.kind)
        self.kind.connect("notify::selected", self._guess)
        self.ask_group = ask
        self.input_rows, self.inputs = [], {}            # rows for the files the chosen type takes; {key: path}
        self.folder_row = Adw.ActionRow(title="Save results in", subtitle=esc(win.ask_folder()))
        fb = Gtk.Button(label="Choose ...", valign=Gtk.Align.CENTER)
        fb.connect("clicked", self._choose)
        self.folder_row.add_suffix(fb)
        ask.add(self.folder_row)
        self.send_row = Adw.ActionRow(title="Ready")
        self.send = Gtk.Button(label="Send", valign=Gtk.Align.CENTER)
        self.send.add_css_class("suggested-action")
        self.send.connect("clicked", self._send)
        self.send_row.add_suffix(self.send)
        ask.add(self.send_row)
        self.page.add(ask)
        self._inputs_for(None)

        self.results = Adw.PreferencesGroup(title="Recent results")
        self.page.add(self.results)
        self.projects = Adw.PreferencesGroup(title="Your projects")
        add = Gtk.Button(label="Add ...", valign=Gtk.Align.CENTER, tooltip_text="Add a folder on this machine")
        add.connect("clicked", self._add_project)
        self.projects.set_header_suffix(add)
        self.page.add(self.projects)
        self.sessions = Adw.PreferencesGroup(title="Your recent OpenCode sessions")
        self.page.add(self.sessions)
        self.recipes = Adw.PreferencesGroup(title="Recipes", description=esc(
            f"Saved step lists from the helper, in {RECIPES}. Each step still asks before it runs."))
        self.page.add(self.recipes)
        self.listed = []
        self.fill_lists()

        # the session pane (2027-01-01): left or right of the page, or off; remembered per machine
        self.pane = SessionPane(win)
        self.paned = Gtk.Paned(orientation=Gtk.Orientation.HORIZONTAL, wide_handle=True,
                               shrink_start_child=False, shrink_end_child=False)
        self.widget = self.paned
        self.pane_toggle = Gtk.ToggleButton(icon_name="view-dual-symbolic", valign=Gtk.Align.CENTER,
                                            tooltip_text="Show the session pane (answers and questions only)")
        ask.set_header_suffix(self.pane_toggle)
        self.pane.flip.connect("clicked", lambda _b: self.place("left" if self.side == "right" else "right"))
        side = roles.setting("simple_pane", "right")
        self.side = side if side in ("left", "right") else "right"
        self.place(side if side in ("left", "right", "off") else "right")
        self.pane_toggle.connect("toggled", lambda b: self.place(self.side if b.get_active() else "off"))

    def place(self, where):
        """'left', 'right' or 'off': where the session pane sits (saved)."""
        self.paned.set_start_child(None)
        self.paned.set_end_child(None)
        if where == "off":
            self.paned.set_start_child(self.page)
        else:
            self.side = where
            first, second = (self.page, self.pane.widget) if where == "right" else (self.pane.widget, self.page)
            self.paned.set_start_child(first)
            self.paned.set_end_child(second)
            self.pane.reload()
        self.pane_toggle.set_active(where != "off")
        roles.set_setting("simple_pane", where)

    # ---------- asking ----------
    def _guess(self, *_):
        self._inputs_for(self.chosen_type())
        if self.kind.get_selected() == 0:
            g = request.guess_type(self.entry.get_text())
            self.send_row.set_subtitle(esc(f"Looks like: {g}" if g else "Pick the kind of job, or add a word "
                                                                         "like picture, video, transcribe"))

    def chosen_type(self):
        i = self.kind.get_selected()
        return request.guess_type(self.entry.get_text()) if i == 0 else self.types[i]

    def _send(self, *_):
        if self.busy:
            return
        text = self.entry.get_text().strip()
        jtype = self.chosen_type()
        if not jtype:
            self.win.toast("Which kind of job is it? Pick one under Kind of job.")
            return
        missing = [k for k in jobs.TYPES[jtype].inputs if k not in self.inputs]
        if missing:
            self.win.toast(f"Choose the {missing[0]} file first.")
            return
        ins = {k: self.inputs[k] for k in jobs.TYPES[jtype].inputs}
        self.busy = True
        self.send.set_sensitive(False)
        self.send_row.set_title(esc(f"Sending: {jtype}"))
        folder = self.win.ask_folder()

        def progress(t):
            GLib.idle_add(lambda: (self.send_row.set_subtitle(esc(t)), False)[1])
        who = (self.win.profile or {}).get("name")
        bg(lambda: request.ask_and_fetch(jtype, request.params_for(jtype, text), folder, progress=progress,
                                         profile=who, inputs=ins), self._done, self._failed)

    def _done(self, r):
        self.busy = False
        self.send.set_sensitive(True)
        self.send_row.set_title(esc("Done" if r["state"] == "done" else f"Not done: {r['state']}"))
        self.send_row.set_subtitle(esc("; ".join(r["notes"] + ([r["reason"]] if r["reason"] else []))))
        if r["files"]:
            self.win.toast("Saved " + ", ".join(pathlib.Path(f).name for f in r["files"]))
        self.fill_lists()

    def _failed(self, e):
        self.busy = False
        self.send.set_sensitive(True)
        self.send_row.set_title("Couldn't send it")
        self.send_row.set_subtitle(esc(str(e)))

    # ---------- input files ----------
    def _inputs_for(self, jtype):
        """One "Choose ..." row per file the job type takes (e.g. a take's audio); none for other types."""
        keys = list(jobs.TYPES[jtype].inputs) if jtype in jobs.TYPES else []
        if [r.key for r in self.input_rows] == keys:
            return
        for r in self.input_rows:
            self.ask_group.remove(r)
        self.input_rows = []
        for k in keys:
            row = Adw.ActionRow(title=esc(f"{k.capitalize()} file"),
                                subtitle=esc(self.inputs.get(k) or "not chosen yet"))
            row.key = k
            b = Gtk.Button(label="Choose ...", valign=Gtk.Align.CENTER)
            b.connect("clicked", lambda _b, r=row: self._pick_input(r))
            row.add_suffix(b)
            self.ask_group.remove(self.send_row)          # keep Send last
            self.ask_group.add(row)
            self.ask_group.add(self.send_row)
            self.input_rows.append(row)

    def _pick_input(self, row):
        d = Gtk.FileDialog(title=f"Choose the {row.key} file")

        def picked(dlg, res):
            try:
                f = dlg.open_finish(res)
            except GLib.Error:
                return                                   # cancelled
            self.inputs[row.key] = f.get_path()
            row.set_subtitle(esc(f.get_path()))
        d.open(self.win, None, picked)

    def _choose(self, _b):
        d = Gtk.FileDialog(title="Save results in", initial_folder=Gio.File.new_for_path(self.win.ask_folder()))

        def picked(dlg, res):
            try:
                f = dlg.select_folder_finish(res)
            except GLib.Error:
                return                                   # cancelled
            self.win.set_ask_folder(f.get_path())
            self.folder_row.set_subtitle(esc(f.get_path()))
            self.fill_lists()
        d.select_folder(self.win, None, picked)

    # ---------- lists ----------
    def fill_lists(self):
        for g, row in self.listed:
            g.remove(row)
        self.listed = []
        out = pathlib.Path(self.win.ask_folder()) / request.OUT_DIR
        files = sorted((p for p in out.glob("*") if p.is_file() and not p.name.endswith(".part")),
                       key=lambda p: p.stat().st_mtime, reverse=True)[:10] if out.is_dir() else []
        self._rows(self.results, files, "Nothing yet: results you ask for appear here",
                   lambda p: time.strftime("%Y-%m-%d %H:%M", time.localtime(p.stat().st_mtime)))
        recs = sorted(RECIPES.glob("*.md")) if RECIPES.is_dir() else []
        self._rows(self.recipes, recs, "No recipes yet: the helper offers to save one after a job you repeat",
                   lambda p: "recipe")
        prof = self.win.profile
        here = socket.gethostname()
        if not prof:
            for g in (self.projects, self.sessions):
                self._row(g, "Pick who you are with the Who? button (top left)", "")
            return
        self.projects.set_title(esc(f"{prof['name']}'s projects (they live on {prof['home']})"))
        if not prof["projects"]:
            self._row(self.projects, "No projects yet: Add one", "")
        for pr in prof["projects"]:
            if pr["machine"] == here:
                self._row(self.projects, pr["name"], pr["path"], "Open", lambda p=pr: _open(p["path"]))
            else:
                self._row(self.projects, pr["name"], f"on {pr['machine']}: {pr['path']}", "OpenCode",
                          lambda p=pr: self._remote_project(p))
        if not prof["sessions"]:
            self._row(self.sessions, "None yet: sessions you open in the OpenCode tab appear here", "")
        for s in prof["sessions"][:8]:
            where = s["project"].rsplit("/", 1)[-1] if s.get("project") else ""
            self._row(self.sessions, s.get("title") or s["id"],
                      " · ".join(x for x in (f"on {s['machine']}", where, s["time"].replace("T", " ")) if x),
                      "Open", lambda s=s: self._open_session(s))

    def _row(self, group, title, sub, button=None, action=None):
        row = Adw.ActionRow(title=esc(title), subtitle=esc(sub))
        if button:
            b = Gtk.Button(label=button, valign=Gtk.Align.CENTER)
            b.connect("clicked", lambda _b: action())
            row.add_suffix(b)
        group.add(row)
        self.listed.append((group, row))

    def _open_session(self, s):
        oc = next(t for t in self.win.tabs if t.key == "opencode")
        if not oc.open_session(s["machine"], s["id"]):
            self.win.toast(f"{s['machine']} isn't set up for SSH from here: Nodes tab, {s['machine']}, Set up SSH")
            return
        self.win.set_face("full")
        self.win.stack.set_visible_child_name("opencode")

    def _remote_project(self, pr):
        self.win.toast(f"{pr['name']} lives on {pr['machine']}: pick {pr['machine']} in the OpenCode tab "
                       f"(it wakes it) and open a session in {pr['path']}")
        self.win.set_face("full")
        self.win.stack.set_visible_child_name("opencode")

    def _add_project(self, _b):
        prof = self.win.profile
        if not prof:
            self.win.toast("Pick who you are first (Who? button)")
            return
        d = Gtk.FileDialog(title="Add a project folder")

        def picked(dlg, res):
            try:
                f = dlg.select_folder_finish(res)
            except GLib.Error:
                return
            self.win.profile = profiles.add_project(prof["id"], pathlib.Path(f.get_path()).name,
                                                    socket.gethostname(), f.get_path())
            self.win.sync_profiles()
            self.fill_lists()
        d.select_folder(self.win, None, picked)

    def _rows(self, group, paths, empty, sub):
        if not paths:
            row = Adw.ActionRow(title=esc(empty))
            group.add(row)
            self.listed.append((group, row))
        for p in paths:
            row = Adw.ActionRow(title=esc(p.name), subtitle=esc(sub(p)))
            b = Gtk.Button(label="Open", valign=Gtk.Align.CENTER)
            b.connect("clicked", lambda _b, p=p: _open(p))
            row.add_suffix(b)
            group.add(row)
            self.listed.append((group, row))
