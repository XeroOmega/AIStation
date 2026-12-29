"""Terminal tab: shells in tabs (VTE): a local shell, or SSH to a node from the Nodes list.

Keys inside a terminal: Ctrl+Shift+C copy, Ctrl+Shift+V paste, Ctrl+Shift+T new shell, Ctrl+Shift+W close,
Ctrl+plus / Ctrl+minus / Ctrl+0 text size.
"""
import os

import gi
from gi.repository import Adw, Gdk, GLib, Gtk

from .. import lan, nodes, power, terminals
from ..node_api import NodeClient
from .common import bg, esc

try:
    gi.require_version("Vte", "3.91")
    from gi.repository import Vte
except (ValueError, ImportError):
    Vte = None


class TerminalTab:
    key, title, icon = "terminal", "Terminal", "utilities-terminal-symbolic"

    def __init__(self, win):
        self.win = win
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.widget = box
        if Vte is None:
            s = Adw.StatusPage(icon_name="utilities-terminal-symbolic", title="Terminals need VTE",
                               description="sudo apt install gir1.2-vte-3.91, then restart AIStation.")
            s.set_vexpand(True)
            box.append(s)
            return

        bar = Gtk.Box(spacing=6, margin_start=6, margin_end=6, margin_top=6, margin_bottom=6)
        new = Gtk.Button(label="New shell", tooltip_text="A shell on this machine (Ctrl+Shift+T)")
        new.connect("clicked", lambda *_: self.new_shell())
        self.node_pick = Gtk.DropDown(model=Gtk.StringList(), tooltip_text="A machine from the Nodes list")
        self.user = Gtk.Entry(placeholder_text="user", width_chars=10, tooltip_text="User name on that machine")
        ssh = Gtk.Button(label="SSH", tooltip_text="Open ssh to that machine (wakes it first if it's asleep)")
        ssh.add_css_class("suggested-action")
        ssh.connect("clicked", lambda *_: self._ssh())
        self.user.connect("activate", lambda *_: self._ssh())
        self.node_pick.connect("notify::selected", lambda *_: self._pick_user())
        for w in (new, Gtk.Separator(orientation=Gtk.Orientation.VERTICAL), self.node_pick, self.user, ssh):
            bar.append(w)

        self.nodes = []
        self._user_for = object()          # nothing picked yet
        self.view = Adw.TabView(vexpand=True)
        self.view.connect("close-page", self._close_page)
        tabs = Adw.TabBar(view=self.view, autohide=False)
        self.empty = Adw.StatusPage(icon_name="utilities-terminal-symbolic", title="No terminals open",
                                    description="New shell, or pick a machine and SSH.", vexpand=True)
        box.append(bar)
        box.append(tabs)
        box.append(self.view)
        box.append(self.empty)
        self.view.connect("notify::n-pages", lambda *_: self._empty())
        self._empty()

    # ---------- the list of machines ----------
    def fill(self, gpu, cpu, use):
        if Vte is None:
            return
        self.nodes = nodes.load()
        keep = self._picked()
        self.node_pick.set_model(Gtk.StringList.new([f"{n['name']} ({n['host']})" for n in self.nodes]))
        if keep in self.nodes:
            self.node_pick.set_selected(self.nodes.index(keep))
        self._pick_user()

    def _picked(self):
        i = self.node_pick.get_selected() if Vte is not None else None
        return self.nodes[i] if i is not None and 0 <= i < len(self.nodes) else None

    def _pick_user(self):
        """Fills in the user name for the picked machine, only when the pick changes (not on every refresh)."""
        n = self._picked()
        key = (n or {}).get("host")
        if key == self._user_for:
            return
        self._user_for = key
        self.user.set_text((n or {}).get("ssh_user") or terminals.local_user())

    def _empty(self):
        has = self.view.get_n_pages() > 0
        self.view.set_visible(has)
        self.empty.set_visible(not has)

    # ---------- opening ----------
    def new_shell(self):
        self._open(terminals.shell_command(), "shell", os.path.expanduser("~"))

    def _ssh(self):
        n = self._picked()
        if not n:
            self.win.toast("Add a machine in the Nodes tab first")
            return
        user = self.user.get_text().strip()
        try:
            argv = terminals.ssh_command(n["host"], user)
        except (RuntimeError, ValueError) as e:
            self.win.error(e)
            return
        if user != n.get("ssh_user"):
            nodes.remember(n["host"], n.get("port", lan.PORT), ssh_user=user)
            n["ssh_user"] = user

        def wake():
            c = NodeClient(n["host"], n.get("port", lan.PORT), secret=b"")
            if c.ping(timeout=2) or not n.get("mac"):
                return True                      # awake (or can't tell / can't wake): just try ssh
            GLib.idle_add(lambda: self.win.toast(f"Waking {n['name']} first ...") and False)
            return power.wake_and_wait(c, n["mac"])
        bg(wake, lambda ok: self._open(argv, f"{user}@{n['name']}") if ok else
           self.win.toast(f"{n['name']} didn't wake within 2 minutes"), self.win.error)

    def _open(self, argv, title, cwd=None):
        term = Vte.Terminal(hexpand=True, vexpand=True, scrollback_lines=10000, scroll_on_output=False,
                            scroll_on_keystroke=True, pointer_autohide=True)
        term.set_font_scale(1.0)
        scroll = Gtk.ScrolledWindow(child=term, hexpand=True, vexpand=True)
        page = self.view.append(scroll)
        page.set_title(title)
        page.set_tooltip(esc(" ".join(argv)))
        self.view.set_selected_page(page)
        term._page, term._title, term._done = page, title, False

        keys = Gtk.EventControllerKey()
        keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)     # before VTE sends the keys to the shell
        keys.connect("key-pressed", self._key, term)
        term.add_controller(keys)
        term.connect("window-title-changed", self._title)
        term.connect("child-exited", self._exited)

        def spawned(t, pid, err, *_):
            if err:
                page.set_title(f"{title} (failed)")
                t.feed(f"\r\nCouldn't start {argv[0]}: {err.message}\r\n".encode())
                t._done = True
        # pty flags, cwd, argv, env, spawn flags, child_setup, child_setup_data, timeout, cancellable, callback, data
        term.spawn_async(Vte.PtyFlags.DEFAULT, cwd, argv, terminals.environment(), GLib.SpawnFlags.SEARCH_PATH,
                         None, None, -1, None, spawned, None)
        term.grab_focus()

    # ---------- inside a terminal ----------
    def _key(self, _ctl, keyval, _code, state, term):
        ctrl = bool(state & Gdk.ModifierType.CONTROL_MASK)
        shift = bool(state & Gdk.ModifierType.SHIFT_MASK)
        k = Gdk.keyval_to_lower(keyval)
        if ctrl and shift and k == Gdk.KEY_c:
            term.copy_clipboard_format(Vte.Format.TEXT)
        elif ctrl and shift and k == Gdk.KEY_v:
            term.paste_clipboard()
        elif ctrl and shift and k == Gdk.KEY_t:
            self.new_shell()
        elif ctrl and shift and k == Gdk.KEY_w:
            self.view.close_page(term._page)
        elif ctrl and k in (Gdk.KEY_plus, Gdk.KEY_equal, Gdk.KEY_KP_Add):
            term.set_font_scale(min(term.get_font_scale() + 0.1, 3.0))
        elif ctrl and k in (Gdk.KEY_minus, Gdk.KEY_KP_Subtract):
            term.set_font_scale(max(term.get_font_scale() - 0.1, 0.5))
        elif ctrl and k == Gdk.KEY_0:
            term.set_font_scale(1.0)
        else:
            return False
        return True

    def _title(self, term):
        t = term.get_window_title()
        if t and not term._done:
            term._page.set_title(t)

    def _exited(self, term, status):
        term._done = True
        term._page.set_title(f"{term._title} (ended)")
        term.feed(f"\r\n[ended with status {status}; Ctrl+Shift+W closes this tab]\r\n".encode())
        cb = getattr(term, "_on_exit", None)
        if cb:
            cb(status)

    def run(self, argv, title, on_exit=None, note=""):
        """Runs one command in a new terminal tab (shown), e.g. ssh-copy-id; on_exit(status) when it ends."""
        self._open(argv, title)
        term = self.view.get_selected_page().get_child().get_child()
        term._on_exit = on_exit
        if note:
            term.feed(f"\x1b[1m{note}\x1b[0m\r\n\r\n".encode())
        self.win.set_face("full")
        self.win.stack.set_visible_child_name(self.key)

    def _close_page(self, view, page):
        term = page.get_child().get_child()
        if term is not None and not getattr(term, "_done", True):
            dialog = Adw.AlertDialog(heading="Close this terminal?",
                                     body="What's running in it is stopped.")
            dialog.add_response("cancel", "Cancel")
            dialog.add_response("close", "Close")
            dialog.set_response_appearance("close", Adw.ResponseAppearance.DESTRUCTIVE)
            dialog.set_close_response("cancel")
            dialog.connect("response", lambda _d, r: view.close_page_finish(page, r == "close"))
            dialog.present(self.win)
            return True
        view.close_page_finish(page, True)
        return True
