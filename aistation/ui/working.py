"""The working-mode card (M19): someone sat down at this machine while it works for another one.

Full screen: "This machine is working for <who>", each job with its progress and about how long is left (live), and
two buttons: [Let it finish] (the card goes; the work goes on) and [Stop all work now] (every job here is cancelled
and its asker is told why, the models are unloaded, then the screen locks so the person can sign in as themselves:
COSMIC has no "switch user"). Started by the daemon in the person's desktop session: `aistation.py --working`.
It closes by itself when the work is done.
"""
import subprocess

from gi.repository import Adw, GLib, Gtk

from ..node_api import NodeClient
from .common import bg, esc

APP_ID = "dev.xero.AIStation.Working"


def eta_text(seconds):
    if seconds is None:
        return "time left unknown"
    if seconds < 60:
        return "under a minute left"
    return f"about {round(seconds / 60)} min left"


def job_line(j):
    if j["state"] == "queued":
        return f"{j['type']}: waiting to start"
    return f"{j['type']}: {j.get('progress') or 0}%, {eta_text(j.get('eta_s'))}"


def others(work):
    """The jobs here that another machine (or person) asked for: the card is about those only."""
    return [j for j in work.get("jobs", []) if not j.get("from_here")]


def vram_free(gpu_memory=None, wait_s=20, sleep=None):
    """After "Stop all work": waits until the GPU's memory is back to a desktop's (under 1.5 GB used), up to wait_s.
    None if it is (or there's no NVIDIA GPU), else why not."""
    import time
    from .. import ollama_api
    gm, sleep = gpu_memory or ollama_api.gpu_memory, sleep or time.sleep
    g = None
    for _ in range(max(1, wait_s // 2)):
        g = gm()
        if not g or g[0] < 1536:
            return None
        sleep(2)
    return f"the GPU still holds {g[0] / 1024:.1f} GB (check nvidia-smi)"


def lock_screen():
    """Sends the person to the lock screen (COSMIC: cosmic-greeter's locker). None, or why it couldn't."""
    try:
        r = subprocess.run(["loginctl", "lock-session"], capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.SubprocessError) as e:
        return str(e)
    return None if r.returncode == 0 else (r.stderr.strip() or f"loginctl exited {r.returncode}")


class Card(Adw.ApplicationWindow):
    def __init__(self, app, client=None, kiosk=False):
        super().__init__(application=app, title="AIStation is working")
        self.client = client or NodeClient("127.0.0.1")
        self.kiosk = kiosk           # the login screen's "AIStation" session: closing ends it (back to the login)
        self.closing = False
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18, valign=Gtk.Align.CENTER,
                      halign=Gtk.Align.CENTER, margin_start=48, margin_end=48)
        icon = Gtk.Image(icon_name="system-run-symbolic", pixel_size=96)
        self.title = Gtk.Label(wrap=True, justify=Gtk.Justification.CENTER)
        self.title.add_css_class("title-1")
        self.lines = Gtk.Label(wrap=True, justify=Gtk.Justification.CENTER)
        self.lines.add_css_class("title-3")
        self.note = Gtk.Label(wrap=True, justify=Gtk.Justification.CENTER,
                              label="You can use the machine meanwhile; it may be slower until the work is done.")
        self.note.add_css_class("dim-label")
        buttons = Gtk.Box(spacing=12, halign=Gtk.Align.CENTER, margin_top=12)
        self.finish = Gtk.Button(label="Let it finish")
        self.finish.add_css_class("suggested-action")
        self.finish.add_css_class("pill")
        self.finish.connect("clicked", lambda *_: self.close())
        self.stop = Gtk.Button(label="Stop all work now")
        self.stop.add_css_class("destructive-action")
        self.stop.add_css_class("pill")
        self.stop.connect("clicked", self._ask_stop)
        buttons.append(self.finish)
        buttons.append(self.stop)
        for w in (icon, self.title, self.lines, self.note, buttons):
            box.append(w)
        self.set_content(box)
        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", lambda _c, k, *_: (self.close(), True)[1] if k == 0xff1b else False)  # Esc
        self.add_controller(keys)
        if kiosk:
            self.finish.set_label("Let it finish (back to the login)")
            self.stop.set_label("Stop all work, then log in")
            self.note.set_text("Either way you go back to the login screen: then choose your desktop.")
        self.work = {"jobs": []}
        self.refresh()
        GLib.timeout_add_seconds(2, self._tick)

    def _tick(self):
        if self.closing:
            return False
        self.refresh()
        return True

    def refresh(self):
        bg(self.client.work, self.show, lambda e: self.lines.set_text(f"(can't ask this machine's AIStation: {e})"))

    def show(self, work):
        self.work = work
        jobs = others(work)
        if not jobs:
            self.title.set_text("Nothing is running: the machine is yours" if self.kiosk else "Done: the machine is yours")
            self.lines.set_text("")
            self.stop.set_visible(False)
            self.finish.set_label("Back to the login screen" if self.kiosk else "Close")
            if self.kiosk:                    # the login screen's session: never vanish on its own, the button ends it
                return
            if not self.closing:
                self.closing = True
                GLib.timeout_add_seconds(4, lambda: (self.close(), False)[1])
            return
        who = sorted({j["for"] for j in jobs})
        self.title.set_text(f"This machine is working for {', '.join(who)}")
        self.lines.set_markup("\n".join(esc(job_line(j)) for j in jobs))

    def _ask_stop(self, *_):
        jobs = others(self.work)
        names = ", ".join(sorted({j["for"] for j in jobs})) or "them"
        d = Adw.AlertDialog(heading="Stop all work now?",
                            body=f"{len(jobs)} job(s) for {names} stop, and they are told it was stopped here. Then "
                                 "the screen locks, so you can sign in.")
        d.add_response("cancel", "Keep working")
        d.add_response("stop", "Stop all work")
        d.set_response_appearance("stop", Adw.ResponseAppearance.DESTRUCTIVE)
        d.set_default_response("cancel")
        d.set_close_response("cancel")
        d.connect("response", lambda _d, r: r == "stop" and self._stop())
        d.present(self)

    def _stop(self):
        self.stop.set_sensitive(False)
        self.title.set_text("Stopping the work…")

        def work():
            self.client.work_stop()
            busy = vram_free()
            if self.kiosk:               # no desktop to lock: closing the card ends the session
                return busy
            return busy or lock_screen()

        def done(why):
            if why:
                self.title.set_text("The work is stopped")
                self.lines.set_text(f"(the screen didn't lock: {why})")
                self.closing = True
                GLib.timeout_add_seconds(5, lambda: (self.close(), False)[1])
            else:
                self.close()
        bg(work, done, lambda e: (self.title.set_text("Couldn't stop the work"), self.lines.set_text(str(e)),
                                  self.stop.set_sensitive(True)))


class WorkingApp(Adw.Application):
    def __init__(self, client=None, kiosk=False):
        super().__init__(application_id=APP_ID)
        self.client = client
        self.kiosk = kiosk

    def do_activate(self):
        win = self.get_active_window() or Card(self, self.client, self.kiosk)
        win.fullscreen()
        win.present()
