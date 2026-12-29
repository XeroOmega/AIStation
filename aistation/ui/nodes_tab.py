"""Nodes tab: this machine and the LAN peers: what each has loaded per slot, load / unload, add / find / remove."""
import threading

from gi.repository import Adw, GLib, Gtk

from .. import lan, nodes, power, terminals
from ..node_api import NodeClient, NodeError
from .common import bg, esc

LOCAL = {"name": "this machine", "host": "127.0.0.1", "port": lan.PORT, "local": True}


def _secret():
    return lan.load_secret()


def _fetch(node, secret):
    """{node, ok, info, models, error} for one node (never raises)."""
    c = NodeClient(node["host"], node.get("port", lan.PORT), secret)
    out = {"node": node, "ok": False}
    try:
        out["info"] = c.info()
        out["models"] = [m["name"] for m in c.models()] if any(out["info"]["ollama"].values()) else []
        out["ok"] = True
    except (NodeError, RuntimeError) as e:
        out["error"] = str(e)
        out["awake"] = bool(getattr(e, "code", 0))      # it answered with an HTTP error: up, but refused us
    return out


class NodesTab:
    key, title, icon = "nodes", "Nodes", "network-workgroup-symbolic"

    def __init__(self, win):
        self.win = win
        self.page = Adw.PreferencesPage()
        add = Adw.PreferencesGroup(title="Machines on the LAN",
                                   description="Each runs aistationd (README: The LAN node) with the same secret. "
                                               "Private LAN addresses only.")
        self.entry = Adw.EntryRow(title="Add by IP or name")
        ab = Gtk.Button(label="Add", valign=Gtk.Align.CENTER)
        ab.add_css_class("suggested-action")
        ab.connect("clicked", self._add)
        self.entry.add_suffix(ab)
        self.entry.connect("entry-activated", self._add)
        add.add(self.entry)
        self.find_row = Adw.ActionRow(title="Find AIStation nodes", subtitle="Asks the LAN; only nodes with our "
                                                                              "secret answer")
        fb = Gtk.Button(label="Find", valign=Gtk.Align.CENTER)
        fb.connect("clicked", self._find)
        self.find_row.add_suffix(fb)
        add.add(self.find_row)
        self.found_rows = []
        self.add_group = add
        self.page.add(add)
        self.groups = []
        self.busy = threading.Lock()
        self.widget = self.page
        GLib.timeout_add_seconds(20, self._tick)

    def _tick(self):
        self.reload()
        return True

    def fill(self, gpu, cpu, use):
        self.reload()

    # ---------- refresh ----------
    def reload(self):
        if not self.busy.acquire(blocking=False):
            return                                   # one refresh at a time

        def work():
            try:
                secret = _secret()
                todo = [LOCAL] + nodes.load()
                results = [None] * len(todo)

                def one(i, n):
                    results[i] = _fetch(n, secret)
                ts = [threading.Thread(target=one, args=(i, n), daemon=True) for i, n in enumerate(todo)]
                for t in ts:
                    t.start()
                for t in ts:
                    t.join(20)
                for r in results:
                    if r and r["ok"] and not r["node"].get("local"):
                        inf = r["info"]
                        # Remembered so a sleeping machine can still be woken and given a model.
                        nodes.remember(r["node"]["host"], r["node"].get("port", lan.PORT),
                                       mac=(inf.get("iface") or {}).get("mac"), models=r["models"],
                                       slots=[s for s, up in inf["ollama"].items() if up],
                                       roles=inf.get("roles"))
                return [r for r in results if r]
            finally:
                self.busy.release()
        bg(work, self._show, self.win.error)

    def _show(self, results):
        for g in self.groups:
            self.page.remove(g)
        self.groups = [self._group(r) for r in results]
        for g in self.groups:
            self.page.add(g)

    def _group(self, r):
        n = r["node"]
        title = n["name"] if n.get("local") else f"{n['name']}  ({n['host']})"
        g = Adw.PreferencesGroup(title=esc(title))
        if not n.get("local"):
            rm = Gtk.Button(icon_name="user-trash-symbolic", valign=Gtk.Align.CENTER, tooltip_text="Forget this machine")
            rm.add_css_class("flat")
            rm.connect("clicked", lambda _b: self._remove(n))
            g.set_header_suffix(rm)
        if not r["ok"]:
            if r.get("awake"):
                why = f"its node answers but refused us: {r['error']}"
            elif n.get("local"):
                why = "aistationd isn't running here: systemctl --user start aistationd"
            elif n.get("mac"):
                why = (f"off or asleep" + (f" (roles: {', '.join(n['roles'])})" if n.get("roles") else "") +
                       f". Wake it, or pick a model to wake it and load it ({r['error']})")
            else:
                why = f"off or asleep, and its MAC isn't known yet, so it can't be woken ({r['error']})"
            g.set_description(esc(why))
            if not n.get("local") and n.get("mac") and not r.get("awake"):
                wake = Adw.ActionRow(title="Wake-on-LAN", subtitle=esc(f"mac {n['mac']}"))
                wb = Gtk.Button(label="Wake", valign=Gtk.Align.CENTER)
                wb.add_css_class("suggested-action")
                wb.connect("clicked", lambda _b: self._wake(n))
                wake.add_suffix(wb)
                g.add(wake)
                if n.get("models"):
                    combo = Adw.ComboRow(title="Wake and load", model=Gtk.StringList.new(n["models"]))
                    helpers = [i for i, m in enumerate(n["models"]) if m.startswith("helper-")]
                    if helpers:
                        combo.set_selected(helpers[0])
                    for slot in n.get("slots") or ["gpu"]:
                        b = Gtk.Button(label=f"on {slot.upper()}", valign=Gtk.Align.CENTER)
                        b.connect("clicked", lambda _b, s=slot, c=combo: self._load(n, s, c, wake=True))
                        combo.add_suffix(b)
                    g.add(combo)
            return g
        inf = r["info"]
        from .. import __version__
        ver = inf.get("version")
        parts = [inf.get("host", ""),
                 f"AIStation {ver}" + ("" if ver == __version__ else f" (this machine has {__version__})")
                 if ver else "AIStation older than 0.12.3 (update it)"]
        if inf.get("gpu"):
            parts.append(f"GPU {inf['gpu']['used_mib'] / 1024:.1f} / {inf['gpu']['total_mib'] / 1024:.0f} GB")
        ram = inf.get("ram") or {}
        if ram.get("total_gib"):
            parts.append(f"RAM {ram['free_gib']:.0f} free of {ram['total_gib']:.0f} GB")
        parts.append(f"{inf.get('cpus')} threads")
        if inf.get("roles"):
            parts.append("roles: " + ", ".join(inf["roles"]))
        if "hub" in (inf.get("roles") or []):
            parts.append("runs no AI")
        if inf.get("tools"):
            parts.append("has: " + ", ".join(inf["tools"]))
        pw = inf.get("power") or {}
        if pw.get("blocking"):
            parts.append("awake: " + ("; ".join(pw.get("reasons") or []) or
                                      f"idle, may sleep in {(pw.get('idle_left_s') or 0) // 60 + 1} min"))
        elif pw.get("error") and pw.get("error") != "power control is off":
            parts.append(f"can't block sleep: {pw['error']}")
        else:
            parts.append("may sleep")
        g.set_description(esc("  ·  ".join(p for p in parts if p)))

        lan_ok = inf.get("ollama_on_lan") or {}
        for slot in ("gpu", "cpu"):
            up = inf["ollama"].get(slot)
            loaded = inf["loaded"].get(slot) or {}
            if not up:
                sub = "Ollama not running" + (" (ollama.service)" if slot == "gpu" else
                                              " (optional: setup/ollama-cpu.service)")
            elif loaded:
                sub = ", ".join(f"{m} ({v['ctx'] // 1024}K)" for m, v in loaded.items())
            else:
                sub = "empty"
            if up and not n.get("local"):
                sub += "  ·  " + ("reachable on the LAN" if lan_ok.get(slot) else
                                   "local only (setup/ollama-lan.sh to use it from here)")
            row = Adw.ActionRow(title=f"{slot.upper()} slot", subtitle=esc(sub))
            for m in loaded:
                b = Gtk.Button(label=f"Unload {m}", valign=Gtk.Align.CENTER)
                b.connect("clicked", lambda _b, s=slot, m=m: self._unload(n, s, m))
                row.add_suffix(b)
            g.add(row)

        g.add(self._ssh_row(n, inf))

        if r.get("models"):
            combo = Adw.ComboRow(title="Load a model", model=Gtk.StringList.new(r["models"]))
            helpers = [i for i, m in enumerate(r["models"]) if m.startswith("helper-")]
            if helpers:
                combo.set_selected(helpers[0])
            for slot in ("gpu", "cpu"):
                if not inf["ollama"].get(slot):
                    continue
                b = Gtk.Button(label=f"on {slot.upper()}", valign=Gtk.Align.CENTER)
                b.connect("clicked", lambda _b, s=slot, c=combo: self._load(n, s, c))
                combo.add_suffix(b)
            g.add(combo)
        return g

    # ---------- SSH (sessions and shells on other machines) ----------
    def _ssh_row(self, n, inf):
        ssh = inf.get("ssh") or {}
        if n.get("local"):
            up = ssh.get("server")
            row = Adw.ActionRow(title="SSH from my other PCs",
                                subtitle="allowed (the SSH server runs)" if up else
                                "not allowed yet: other PCs can't open sessions or shells here")
            if not up:
                b = Gtk.Button(label="Allow SSH", valign=Gtk.Align.CENTER,
                               tooltip_text="Installs and starts the SSH server (asks for this computer's password)")
                b.connect("clicked", lambda _b: self.win.tabs_by_key("terminal").run(
                    terminals.ALLOW_SSH, "allow SSH", lambda st: self.reload(),
                    "Installing the SSH server so your other PCs can reach this one. Type your password "
                    "when asked."))
                row.add_suffix(b)
            return row
        user = n.get("ssh_user") or ssh.get("user") or terminals.local_user()
        if n.get("ssh_ok"):
            sub, label = f"ready: AIStation logs in as {user} with a key", "Test"
        elif ssh.get("server") is False:
            sub, label = f"{n['name']} has no SSH server yet", "Set up SSH"
        else:
            sub, label = "not set up yet (needed for its OpenCode sessions and shells)", "Set up SSH"
        row = Adw.ActionRow(title="SSH", subtitle=esc(sub))
        b = Gtk.Button(label=label, valign=Gtk.Align.CENTER)
        if not n.get("ssh_ok"):
            b.add_css_class("suggested-action")
        b.connect("clicked", lambda _b: self._setup_ssh(n, user, ssh.get("server")))
        row.add_suffix(b)
        return row

    def _setup_ssh(self, n, user, server_up):
        name, port = n["name"], n.get("port", lan.PORT)
        if server_up is False:
            d = Adw.AlertDialog(heading=f"{name} needs its SSH server first",
                                body=f"On {name}: open AIStation, Nodes tab, \"this machine\", and press Allow SSH "
                                     f"(it asks {name}'s password). Then press Set up SSH here again.")
            d.add_response("ok", "OK")
            d.present(self.win)
            return

        def saved():
            nodes.remember(n["host"], port, ssh_user=user, ssh_ok=True)
            self.win.toast(f"SSH to {name} is ready (as {user})")
            self.win.refresh()

        def first_try():
            made = terminals.public_key() is None
            terminals.make_key()
            return made, terminals.ssh_works(n["host"], user)

        def after_try(r):
            made, ok = r
            if ok:
                return saved()
            try:
                argv = terminals.copy_key_command(n["host"], user)
            except (RuntimeError, ValueError) as e:
                return self.win.error(e)

            def copied(status):
                bg(lambda: terminals.ssh_works(n["host"], user),
                   lambda ok2: saved() if ok2 else self.win.toast(
                       f"SSH to {name} still needs a password (wrong user? it should be {name}'s login name)"))
            self.win.tabs_by_key("terminal").run(
                argv, f"SSH key to {name}", copied,
                ("Made an SSH key for this computer. " if made else "") +
                f"Copying it to {name}: type the password of {user} on {name} once (if it asks \"Are you sure "
                f"you want to continue connecting\", type yes). After this AIStation logs in by itself.")
        bg(first_try, after_try, self.win.error)

    # ---------- actions ----------
    def _client(self, n):
        return NodeClient(n["host"], n.get("port", lan.PORT), _secret())

    def _load(self, n, slot, combo, wake=False):
        item = combo.get_selected_item()
        if not item:
            return
        m = item.get_string()
        self.win.toast(f"Waking {n['name']}, then loading {m} ..." if wake else
                       f"Loading {m} on {n['name']}'s {slot.upper()} ...")

        def work():
            c = self._client(n)
            if wake and not power.wake_and_wait(c, n.get("mac")):
                raise RuntimeError(f"{n['name']} didn't wake within 2 minutes (Wake-on-LAN on in its BIOS and "
                                   f"network card? README: Power)")
            return c.load(slot, m)

        def done(_r):
            self.win.toast(f"{m} loaded on {n['name']}'s {slot.upper()}")
            self.reload()
            self.win.refresh()
        bg(work, done, self.win.error)

    def _wake(self, n):
        self.win.toast(f"Waking {n['name']} (up to 2 minutes) ...")

        def done(ok):
            self.win.toast(f"{n['name']} is awake" if ok else
                           f"{n['name']} didn't answer within 2 minutes (README: Power)")
            self.reload()
        bg(lambda: power.wake_and_wait(self._client(n), n.get("mac")), done, self.win.error)

    def _unload(self, n, slot, m):
        def done(_r):
            self.win.toast(f"Unloaded {m} from {n['name']}")
            self.reload()
            self.win.refresh()
        bg(lambda: self._client(n).unload(slot, m), done, self.win.error)

    def _add(self, *_):
        host = self.entry.get_text().strip()
        if not host:
            return

        def work():
            try:
                inf = NodeClient(host, lan.PORT, _secret()).info()
            except NodeError as e:
                inf = {"error": str(e)}
            entry = nodes.add(host, name=inf.get("host"), mac=(inf.get("iface") or {}).get("mac"))
            return entry, inf

        def done(r):
            entry, inf = r
            self.entry.set_text("")
            self.win.toast(f"Added {entry['name']}" + (f" (not answering yet: {inf['error']})"
                                                       if "error" in inf else ""))
            self.reload()
        bg(work, done, self.win.error)

    def _remove(self, n):
        self.win.confirm(f"Forget {n['name']}?", "It's only removed from this list; nothing changes on that machine.",
                         "Forget", lambda: (nodes.remove(n["host"], n.get("port", lan.PORT)), self.reload()),
                         destructive=True)

    def _find(self, *_):
        for r in self.found_rows:
            self.add_group.remove(r)
        self.found_rows = []
        self.find_row.set_subtitle("Asking ...")
        mine = lan.lan_ip()
        known = {(n["host"], n.get("port", lan.PORT)) for n in nodes.load()}

        def done(found):
            new = [f for f in found if (f["ip"] or f["from"]) != mine and f["from"] != "127.0.0.1"]
            self.find_row.set_subtitle(f"{len(new)} other node(s) answered" if new else
                                       "No other node answered (daemon off, another secret, or a firewall on udp "
                                       f"{nodes.DISCOVERY_PORT})")
            for f in new:
                ip = f["ip"] or f["from"]
                row = Adw.ActionRow(title=esc(f["host"] or ip), subtitle=esc(f"{ip}  ·  mac {f['mac'] or '?'}"))
                if (ip, f["port"]) in known:
                    row.add_suffix(Gtk.Label(label="already added", css_classes=["dim-label"]))
                else:
                    b = Gtk.Button(label="Add", valign=Gtk.Align.CENTER)
                    b.connect("clicked", lambda _b, f=f, ip=ip: self._add_found(f, ip))
                    row.add_suffix(b)
                self.add_group.add(row)
                self.found_rows.append(row)
        bg(lambda: nodes.discover(_secret()), done, self.win.error)

    def _add_found(self, f, ip):
        nodes.add(ip, f["port"], name=f["host"] or ip, mac=f["mac"])
        self.win.toast(f"Added {f['host'] or ip}")
        self._find()
        self.reload()
