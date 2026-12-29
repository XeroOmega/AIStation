"""Models tab: everything downloaded, where each is loaded, download / load / unload / remove."""
from gi.repository import Adw, GLib, Gtk

from .. import ollama_api as api
from .. import team
from .common import bg, esc, gb


class ModelsTab:
    key, title, icon = "models", "Models", "drive-harddisk-symbolic"

    def __init__(self, win):
        self.win = win
        page = Adw.PreferencesPage()
        dl = Adw.PreferencesGroup(title="Download a model",
                                  description="An Ollama name such as gemma4:12b or hf.co/user/repo:QUANT.")
        self.entry = Adw.EntryRow(title="Model name")
        go = Gtk.Button(label="Download", valign=Gtk.Align.CENTER)
        go.add_css_class("suggested-action")
        go.connect("clicked", self._download)
        self.entry.add_suffix(go)
        self.bar = Gtk.ProgressBar(show_text=True, margin_top=6, visible=False)
        dl.add(self.entry)
        dl.add(self.bar)
        self.group = Adw.PreferencesGroup(title="Downloaded models",
                                          description="Both Ollamas share these files; 'on GPU' / 'on CPU' is "
                                                      "where one is loaded now.")
        page.add(dl)
        page.add(self.group)
        self.rows = []
        self.widget = page

    def fill(self, gpu, cpu, use):
        for r in self.rows:
            self.group.remove(r)
        self.rows = []
        for m in self.win.models:
            name = m["name"]
            tags = [gb(m["size"]), m["params"], m["quant"]]
            if name in gpu:
                tags.append(f"on GPU ({gb(gpu[name]['vram'])} VRAM, {gpu[name]['ctx'] // 1024}K)")
            if name in cpu:
                tags.append(f"on CPU ({cpu[name]['ctx'] // 1024}K)")
            if name in use:
                tags.append(f"USED by the {use[name].upper()} helper")
            row = Adw.ActionRow(title=esc(name), subtitle=esc("  ·  ".join(t for t in tags if t)))
            for label, fn in (("Load GPU", lambda n=name: self._load(api.GPU, n)),
                              ("Load CPU", lambda n=name: self._load(api.CPU, n)),
                              ("Unload", lambda n=name, g=name in gpu, c=name in cpu: self._unload(n, g, c))):
                b = Gtk.Button(label=label, valign=Gtk.Align.CENTER)
                b.connect("clicked", lambda _b, f=fn: f())
                row.add_suffix(b)
            rm = Gtk.Button(icon_name="user-trash-symbolic", valign=Gtk.Align.CENTER,
                            tooltip_text="Remove (not allowed for a model a helper uses)")
            rm.add_css_class("destructive-action")
            rm.set_sensitive(name not in use)
            rm.connect("clicked", lambda _b, n=name: self._remove(n))
            row.add_suffix(rm)
            self.group.add(row)
            self.rows.append(row)

    def _download(self, *_):
        name = self.entry.get_text().strip()
        if not name:
            return
        self.bar.set_visible(True)
        self.bar.set_fraction(0)

        def show(status, done, total):
            self.bar.set_fraction(done / total if total else 0)
            self.bar.set_text(f"{status} {done / 1e9:.2f} / {total / 1e9:.2f} GB" if total else status)
            return False

        def finished(_r):
            team.log(f"downloaded {name}")
            self.win.toast(f"Downloaded {name}")
            self.bar.set_visible(False)
            self.win.refresh()

        def failed(e):
            self.bar.set_visible(False)
            self.win.error(e)
        bg(lambda: api.pull(name, lambda s, d, t: GLib.idle_add(show, s, d, t)), finished, failed)

    def _load(self, host, name):
        where = "GPU" if host == api.GPU else "CPU"
        self.win.toast(f"Loading {name} on the {where}...")

        def finished(_r):
            self.win.toast(f"{name} loaded on the {where}")
            self.win.refresh()
        bg(lambda: api.load(host, name), finished, self.win.error)

    def _unload(self, name, on_gpu, on_cpu):
        def work():
            if on_gpu:
                api.unload(api.GPU, name)
            if on_cpu:
                api.unload(api.CPU, name)

        def finished(_r):
            self.win.toast(f"Unloaded {name}")
            self.win.refresh()
        bg(work, finished, self.win.error)

    def _remove(self, name):
        if name in team.in_use():
            self.win.toast(f"{name} is used by a helper: swap the helper first")
            return

        def finished(_r):
            team.log(f"removed {name}")
            self.win.toast(f"Removed {name}")
            self.win.refresh()
        self.win.confirm(f"Remove {name}?", "Its files are deleted from Ollama. It can be downloaded again later.",
                         "Remove", lambda: bg(lambda: api.delete(name), finished, self.win.error), destructive=True)
