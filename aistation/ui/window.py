"""AIStation's main window: a status line, a banner for team changes, and one tab per job."""
import pathlib

from gi.repository import Adw, GLib, Gtk

from .. import command, ollama_api as api
from .. import profiles, request, roles, team
from ..node_api import NodeClient
from .bench_tab import BenchTab
from .common import bg, esc
from .jobs_tab import JobsTab
from .make_tab import MakeTab
from .models_tab import ModelsTab
from .nodes_tab import NodesTab
from .offline_tab import OfflineTab
from .sidebar import Sidebar
from .opencode_tab import OpenCodeTab
from .settings_tab import SettingsTab
from .simple_page import SimplePage
from .team_tab import TeamTab
from .terminal_tab import TerminalTab

APP_ID = "dev.xero.AIStation"


class Window(Adw.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title="AIStation", default_width=960, default_height=700)
        self.toasts = Adw.ToastOverlay()
        self.banner = Adw.Banner(title="Team changed. OpenCode reloads its config on save; if a helper still uses "
                                       "the old model, run /reload in OpenCode.")
        self.updated = Adw.Banner(button_label="Restart AIStation")   # a newer release was installed meanwhile
        self.updated.connect("button-clicked", lambda *_: self.restart_app())
        self.stack = Adw.ViewStack()
        header = Adw.HeaderBar()
        self.full_title = Adw.WindowTitle(title="AIStation")     # 2027-01-01: the tabs moved to the sidebar
        self.simple_title = Adw.WindowTitle(title="AIStation", subtitle="Simple")
        refresh = Gtk.Button(icon_name="view-refresh-symbolic", tooltip_text="Refresh")
        refresh.connect("clicked", lambda *_: self.refresh())
        header.pack_end(refresh)
        gear = Gtk.Button(icon_name="emblem-system-symbolic", tooltip_text="Settings (updates, sleep, uninstall)")
        gear.connect("clicked", lambda *_: self.show_settings())
        header.pack_end(gear)
        self.face_button = Gtk.Button()
        self.face_button.connect("clicked", lambda *_: self.set_face("simple" if self.face == "full" else "full"))
        header.pack_start(self.face_button)
        self.who = Gtk.Button(label="Who?", tooltip_text="Who's using AIStation? (switch profile)")
        self.who.connect("clicked", lambda *_: self.pick_profile())
        header.pack_start(self.who)
        self.header = header
        self.profile = None
        self.status = Gtk.Label(xalign=0, margin_start=12, margin_end=12, margin_top=6, margin_bottom=6)
        self.status.add_css_class("dim-label")

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.append(self.updated)
        box.append(self.banner)
        box.append(self.status)
        box.append(self.stack)
        self.stack.set_vexpand(True)
        self.faces = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE, vexpand=True)
        self.body = Gtk.Box()                          # the sidebar (added once the tabs exist) + the tab
        box.set_hexpand(True)
        self.body.append(box)
        self.faces.add_named(self.body, "full")
        view = Adw.ToolbarView(content=self.faces)
        view.add_top_bar(header)
        self.toasts.set_child(view)
        self.set_content(self.toasts)

        self.models = []
        self._last_err = None
        self.face = "full"
        self.tabs = [ModelsTab(self), MakeTab(self), BenchTab(self), TeamTab(self), NodesTab(self), JobsTab(self),
                     OfflineTab(self), TerminalTab(self), OpenCodeTab(self), SettingsTab(self)]
        for t in self.tabs:
            self.stack.add_titled_with_icon(t.widget, t.key, t.title, t.icon)
        self.sidebar = Sidebar(self.stack, self.tabs, self)
        self.body.prepend(self.sidebar.widget)
        self.stack.connect("notify::visible-child-name", lambda *_: self._title_follows())
        self._title_follows()
        self.simple = SimplePage(self)
        self.faces.add_named(self.simple.widget, "simple")
        default = "simple" if "automation" in roles.roles() else "full"     # a novice's machine starts Simple
        self.set_face(roles.setting("face", default), save=False)
        try:                                       # the last profile on this machine, no PIN needed to resume
            self.use_profile(profiles.get(roles.setting("last_profile") or ""), quiet=True)
        except KeyError:
            pass
        self.sync_profiles()
        self.connect("close-request", self._closing)
        self.refresh()
        GLib.timeout_add_seconds(5, self._tick)

    def _closing(self, *_):
        for t in self.tabs:
            if hasattr(t, "shutdown"):
                t.shutdown()
        return False                      # let it close

    def show_settings(self):
        if self.face != "full":
            self.set_face("full")
        self.stack.set_visible_child_name("settings")

    def _title_follows(self):
        name = self.stack.get_visible_child_name()
        t = next((t for t in self.tabs if t.key == name), None)
        self.full_title.set_subtitle(t.title if t else "")

    def tabs_by_key(self, key):
        return next(t for t in self.tabs if t.key == key)

    # ---------- the two faces ----------
    def set_face(self, face, save=True):
        """'simple' (Ask, results, recipes) or 'full' (every tab). Remembered per machine in state/config.json."""
        self.face = face if face in ("simple", "full") else "full"
        self.faces.set_visible_child_name(self.face)
        self.header.set_title_widget(self.full_title if self.face == "full" else self.simple_title)
        self.face_button.set_label("Simple" if self.face == "full" else "Full AIStation")
        self.face_button.set_tooltip_text("Swap to the " + ("simple page" if self.face == "full" else
                                                            "full AIStation with every tab"))
        self.status.set_visible(self.face == "full")
        if save:
            roles.set_setting("face", self.face)
            self._pref("face", self.face)
        if self.face == "simple":
            self.simple.fill_lists()

    def ask_folder(self):
        f = ((self.profile or {}).get("prefs") or {}).get("ask_folder") or roles.setting("ask_folder")
        return f if isinstance(f, str) and f else str(pathlib.Path.home() / "AIStation-results")

    def set_ask_folder(self, path):
        roles.set_setting("ask_folder", path)
        self._pref("ask_folder", path)

    # ---------- profiles ----------
    def _pref(self, key, value):
        if self.profile:
            try:
                self.profile = profiles.set_pref(self.profile["id"], key, value)
                self.sync_profiles()
            except KeyError:
                pass

    def sync_profiles(self):
        """Two-way sync with the hub, in the background (silent; the hub may be off)."""
        host = request.hub_host()
        if not host:
            note = command.settle()                       # no hub: the first user here is the commander
            if note:
                self.toast(note)
            return

        def done(note):
            if "commander" in (note or ""):
                self.toast(note.split("; ")[-1])
            if self.profile:
                try:
                    self.profile = profiles.get(self.profile["id"])
                except KeyError:
                    self.profile = None
            self.who.set_label(self.profile["name"] if self.profile else "Who?")
            self.simple.fill_lists()
        bg(lambda: profiles.sync(NodeClient(host)), done)

    def use_profile(self, p, quiet=False):
        self.profile = p
        roles.set_setting("last_profile", p["id"])
        self.who.set_label(p["name"])
        face = (p.get("prefs") or {}).get("face")
        if face:
            self.set_face(face, save=False)
        self.simple.fill_lists()
        if not quiet:
            self.toast(f"Hello, {p['name']}")

    def note_session(self, machine, sid, title, project):
        if self.profile:
            try:
                self.profile = profiles.note_session(self.profile["id"], machine, sid, title, project)
                self.sync_profiles()
            except KeyError:
                pass

    def pick_profile(self, why=""):
        """The 'Who's using AIStation?' dialog: pick a profile, type its PIN (or choose one the first time)."""
        ps = profiles.all_profiles()
        if not ps:
            return self.add_person()
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        names = Gtk.DropDown(model=Gtk.StringList.new([p["name"] for p in ps]))
        pin = Gtk.PasswordEntry(show_peek_icon=True, placeholder_text="PIN")
        hint = Gtk.Label(xalign=0, wrap=True)
        hint.add_css_class("dim-label")

        def changed(*_):
            p = ps[names.get_selected()]
            hint.set_text(why or ("" if p.get("pin") else f"{p['name']} has no PIN yet: type a new one (4-8 digits)"))
        names.connect("notify::selected", changed)
        changed()
        pin.connect("activate", lambda *_: d.response("ok"))
        for w in (names, pin, hint):
            box.append(w)
        d = Adw.AlertDialog(heading="Who's using AIStation?", extra_child=box)
        d.add_response("cancel", "Cancel")
        d.add_response("add", "Add a person…")
        d.add_response("ok", "Use this profile")
        d.set_default_response("ok")
        d.set_close_response("cancel")

        def answer(_d, r):
            if r == "add":
                return GLib.idle_add(lambda: self.add_person() and False)
            if r != "ok":
                return
            p, typed = ps[names.get_selected()], pin.get_text()
            try:
                if not p.get("pin"):
                    profiles.set_pin(p["id"], typed)
                elif not profiles.check_pin(p["id"], typed):
                    return GLib.idle_add(lambda: self.pick_profile("Wrong PIN, try again") and False)
            except (ValueError, PermissionError) as e:
                return GLib.idle_add(lambda: self.pick_profile(str(e)) and False)
            self.use_profile(profiles.get(p["id"]))
            self.sync_profiles()
        d.connect("response", answer)
        d.present(self)

    def add_person(self, why="", name_text=""):
        """A new profile for someone using AIStation on this machine: a name and their own PIN (typed twice).
        Its home is this machine (where their projects live). Profiles sync to every machine through the hub."""
        import socket
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        name = Gtk.Entry(placeholder_text="Name (e.g. Sam)", text=name_text)
        pin = Gtk.PasswordEntry(show_peek_icon=True, placeholder_text="Their PIN (4-8 digits)")
        again = Gtk.PasswordEntry(show_peek_icon=True, placeholder_text="The PIN again")
        home = socket.gethostname()
        hint = Gtk.Label(xalign=0, wrap=True, label=why or f"Home machine: {home} (where their projects live). "
                                                            "The person types their own PIN.")
        hint.add_css_class("dim-label")
        for w in (name, pin, again, hint):
            box.append(w)
        again.connect("activate", lambda *_: d.response("ok"))
        d = Adw.AlertDialog(heading="Add a person", extra_child=box)
        d.add_response("cancel", "Cancel")
        d.add_response("ok", "Add")
        d.set_default_response("ok")
        d.set_close_response("cancel")

        def answer(_d, r):
            if r != "ok":
                return
            n, a, b = name.get_text().strip(), pin.get_text(), again.get_text()
            if a != b:
                return GLib.idle_add(lambda: self.add_person("The two PINs differ: type them again", n) and False)
            if not profiles.PIN_RE.match(a):          # checked BEFORE the profile exists (no half-made one)
                return GLib.idle_add(lambda: self.add_person("A PIN is 4 to 8 digits", n) and False)
            try:
                p = profiles.add(n, home)
                profiles.set_pin(p["id"], a)
            except (ValueError, PermissionError) as e:
                return GLib.idle_add(lambda: self.add_person(str(e), n) and False)
            self.use_profile(profiles.get(p["id"]))
            self.toast(f"Added {p['name']} (home {home})")
            self.sync_profiles()                       # spreads it; settles the commander on a fresh install
        d.connect("response", answer)
        d.present(self)

    # ---------- shared by the tabs ----------
    def toast(self, text):
        self.toasts.add_toast(Adw.Toast(title=esc(text), timeout=5))

    def error(self, e):
        self.toast(f"Error: {e}")

    def confirm(self, heading, body, action, on_yes, destructive=False):
        """A yes / cancel dialog; on_yes() runs only on yes."""
        d = Adw.AlertDialog(heading=heading, body=body)
        d.add_response("cancel", "Cancel")
        d.add_response("yes", action)
        d.set_default_response("cancel")
        d.set_close_response("cancel")
        if destructive:
            d.set_response_appearance("yes", Adw.ResponseAppearance.DESTRUCTIVE)
        d.connect("response", lambda _d, r: on_yes() if r == "yes" else None)
        d.present(self)

    def team_changed(self):
        self.banner.set_revealed(True)

    def _tick(self):
        self._status()
        self._check_updated()
        return True

    def _check_updated(self):
        """The daemon installs releases by itself; this window still runs the code it started with: offer a restart
        (never automatic: it would close the Terminal and OpenCode tabs' sessions)."""
        from .. import __version__, update
        new = update.installed_version()
        if new and new != __version__ and not self.updated.get_revealed():
            self.updated.set_title(f"AIStation {new} is installed (this window is still {__version__}). Restarting "
                                   "closes the Terminal and OpenCode tabs' sessions.")
            self.updated.set_revealed(True)

    def restart_app(self):
        import os
        import sys
        script = str(pathlib.Path(__file__).resolve().parent.parent.parent / "aistation.py")
        os.execv(sys.executable, [sys.executable, script])

    def _status(self):
        """Checked off the UI thread: a down Ollama takes up to 3 s to answer."""
        def work():
            parts = []
            g = api.gpu_memory()
            if g:
                parts.append(f"GPU {g[0] / 1024:.1f} / {g[1] / 1024:.1f} GB used")
            r = api.ram_available_gib()
            if r is not None:
                parts.append(f"RAM {r:.0f} GB free")
            parts.append("GPU Ollama " + ("up" if api.up(api.GPU) else "DOWN"))
            parts.append("CPU Ollama " + ("up" if api.up(api.CPU) else "DOWN (sudo systemctl start ollama-cpu)"))
            if NodeClient("127.0.0.1", secret=b"").ping(timeout=1):
                try:
                    pw = NodeClient("127.0.0.1").power()
                    parts.append("LAN node up, " + ("sleep blocked" if pw.get("blocking") else
                                                     "sleep allowed" if not pw.get("error") or
                                                     pw["error"] == "power control is off" else
                                                     f"can't block sleep ({pw['error']})"))
                except Exception:
                    parts.append("LAN node up")
            else:
                parts.append("LAN node off (systemctl --user start aistationd)")
            return "   ·   ".join(parts)
        bg(work, self.status.set_text)

    def refresh(self):
        self._status()

        def work():
            try:
                models, err = api.models(), None
            except Exception as e:             # Ollama down: the other tabs (Nodes, Terminal) still fill
                models, err = [], e
            return models, api.loaded(api.GPU), api.loaded(api.CPU), team.in_use(), err
        bg(work, self._fill, self.error)

    def _fill(self, r):
        self.models, gpu, cpu, use, err = r
        msg = ollama_down_text(err) if err else None
        if msg and msg != self._last_err:
            self.toast(msg)
        self._last_err = msg
        for t in self.tabs:
            try:
                t.fill(gpu, cpu, use)
            except Exception as e:             # one tab failing mustn't leave the others empty
                self.error(f"{t.title}: {e}")


def ollama_down_text(err):
    """Why this machine's models can't be listed, and what to do (image / voice jobs don't need Ollama)."""
    import shutil
    if not shutil.which("ollama"):
        return ("Ollama isn't installed here, so this machine has no helper models (image and voice jobs don't "
                "need it)")
    return (f"This machine's Ollama isn't answering ({err}): start it with  sudo systemctl start ollama  "
            "(image and voice jobs don't need it)")


class App(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID)
        self.connect("activate", self._activate)

    def _activate(self, app):
        win = self.get_active_window() or Window(app)
        win.present()
