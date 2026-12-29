"""Bench tab: runs the workspace's helper-bench.py on a model and shows every answer as it comes."""
import os
import subprocess
import sys

from gi.repository import GLib, Gtk

from .. import ollama_api as api
from .. import team
from .common import bg

BENCH = team.WS / ".work/research/scripts/helper-bench.py"


class BenchTab:
    key, title, icon = "bench", "Bench", "emblem-ok-symbolic"

    def __init__(self, win):
        self.win = win
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_start=12, margin_end=12,
                      margin_top=12, margin_bottom=12)
        row = Gtk.Box(spacing=6)
        self.model = Gtk.DropDown(model=Gtk.StringList(), hexpand=True)
        self.cpu = Gtk.CheckButton(label="On the CPU Ollama")
        self.run = Gtk.Button(label="Run bench")
        self.run.add_css_class("suggested-action")
        self.run.connect("clicked", self._bench)
        for w in (self.model, self.cpu, self.run):
            row.append(w)
        note = Gtk.Label(xalign=0, wrap=True, label="Five checks on our own code (citations, a 'not found' trap, a "
                         "planted bug, a tool call), plus fit and speed. READ THE ANSWERS: the auto score can be "
                         "wrong both ways. Results also go to .work/research/helper-bench.md.")
        note.add_css_class("dim-label")
        self.text = Gtk.TextView(editable=False, monospace=True, wrap_mode=Gtk.WrapMode.WORD_CHAR)
        scroll = Gtk.ScrolledWindow(child=self.text, vexpand=True)
        for w in (row, note, scroll):
            box.append(w)
        self.widget = box

    def fill(self, gpu, cpu, use):
        names = [m["name"] for m in self.win.models]
        item = self.model.get_selected_item()
        keep = item.get_string() if item else None
        self.model.set_model(Gtk.StringList.new(names))
        if keep in names:
            self.model.set_selected(names.index(keep))

    def _bench(self, *_):
        item = self.model.get_selected_item()
        if not item:
            return
        name = item.get_string()
        cpu = self.cpu.get_active()
        where = "CPU" if cpu else "GPU"
        buf = self.text.get_buffer()
        if not BENCH.exists():
            buf.set_text(f"No bench script on this machine ({BENCH}): bench from the machine with the workspace.\n")
            return
        buf.set_text(f"Benching {name} on the {where} (a few minutes) ...\n")
        env = dict(os.environ, OLLAMA_HOST=(api.CPU if cpu else api.GPU).removeprefix("http://"))
        cmd = [sys.executable, str(BENCH), name] + (["--cpu"] if cpu else [])
        self.run.set_sensitive(False)

        def add(text):
            buf.insert(buf.get_end_iter(), text)
            return False

        def work():
            p = subprocess.Popen(cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            for line in p.stdout:
                GLib.idle_add(add, line)
            return p.wait()

        def finished(rc):
            team.log(f"benched {name} ({where}), exit {rc}")
            add(f"\n(done, exit {rc})\n")
            self.run.set_sensitive(True)

        def failed(e):
            self.run.set_sensitive(True)
            self.win.error(e)
        bg(work, finished, failed)
