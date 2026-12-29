"""Make a helper tab: a downloaded model + GPU or RAM + context -> helper-<name>; and a GPU fit test."""
import os

from gi.repository import Adw, Gtk

from .. import ollama_api as api
from .. import team
from .common import bg, combo_text, gb


class MakeTab:
    key, title, icon = "make", "Make a helper", "list-add-symbolic"

    def __init__(self, win):
        self.win = win
        page = Adw.PreferencesPage()
        g = Adw.PreferencesGroup(title="Make a helper from a downloaded model")
        page.add(g)
        g.set_description("Makes helper-&lt;name&gt; with its context size fixed in (and the GPU switched off for the RAM "
                          "slot). Then test it in Bench and put it on the team in Team.")
        self.base = Adw.ComboRow(title="Base model", model=Gtk.StringList())
        self.name = Adw.EntryRow(title="New name (helper-...)")
        self.slot = Adw.ComboRow(title="For", model=Gtk.StringList.new(["GPU (fast, short tasks)",
                                                                        "RAM (slow, long careful tasks)"]))
        self.ctx = Adw.SpinRow.new_with_range(8, 256, 8)
        self.ctx.set_title("Context (K tokens)")
        self.ctx.set_value(64)
        make = Gtk.Button(label="Make helper", halign=Gtk.Align.START, margin_top=12)
        make.add_css_class("suggested-action")
        make.connect("clicked", self._make)
        fit = Gtk.Button(label="Test fit on the GPU", halign=Gtk.Align.START, margin_top=6)
        fit.connect("clicked", self._fit)
        self.out = Gtk.Label(xalign=0, wrap=True, selectable=True, margin_top=6)
        for w in (self.base, self.name, self.slot, self.ctx, make, fit, self.out):
            g.add(w)
        self.widget = page

    def fill(self, gpu, cpu, use):
        names = [m["name"] for m in self.win.models]
        keep = combo_text(self.base)
        self.base.set_model(Gtk.StringList.new(names))
        if keep in names:
            self.base.set_selected(names.index(keep))

    def _make(self, *_):
        base = combo_text(self.base)
        name = self.name.get_text().strip()
        if not base or not name:
            self.win.toast("Pick a base model and type a name")
            return
        if not name.startswith("helper-"):
            name = "helper-" + name
        ctx = int(self.ctx.get_value()) * 1024
        params = {"num_ctx": ctx}
        if self.slot.get_selected() == 1:
            params.update({"num_gpu": 0, "num_thread": max(1, (os.cpu_count() or 2) // 2)})
        self.out.set_text(f"Making {name} from {base} ...")

        def finished(_r):
            team.log(f"made {name} from {base} {params}")
            self.out.set_text(f"Made {name} ({params}). Next: Bench it, then Team.")
            self.win.refresh()
        bg(lambda: api.create(name, base, params), finished, lambda e: self.out.set_text(f"Error: {e}"))

    def _fit(self, *_):
        base = combo_text(self.base)
        if not base:
            return
        ctx = int(self.ctx.get_value()) * 1024

        def check(gpu):
            if base in gpu:
                self.out.set_text(f"{base} is loaded on the GPU now (something may be using it). Unload it in "
                                  f"Models first, then test.")
                return
            others = sorted(gpu)
            if others:
                self.win.confirm("Test anyway?",
                                 f"Loading {base} at {ctx // 1024}K may push these out of VRAM: {', '.join(others)}.",
                                 "Test", lambda: self._run_fit(base, ctx))
            else:
                self._run_fit(base, ctx)
        bg(lambda: api.loaded(api.GPU), check, self.win.error)

    def _run_fit(self, base, ctx):
        self.out.set_text(f"Loading {base} on the GPU at {ctx // 1024}K to see where it lands ...")

        def work():
            api.load(api.GPU, base, ctx)
            try:
                return api.loaded(api.GPU).get(base) or {}
            finally:
                api.unload(api.GPU, base)

        def show(m):
            size, vram = m.get("size", 0), m.get("vram", 0)
            self.out.set_text(f"{base} at {ctx // 1024}K: {gb(size)}, {vram / max(size, 1) * 100:.0f}% on the GPU "
                              + ("(fits)" if size and vram >= size else
                                 "(DOESN'T fit: part runs on the CPU, slow)") + ". Unloaded again.")
        bg(work, show, lambda e: self.out.set_text(f"Error: {e}"))
