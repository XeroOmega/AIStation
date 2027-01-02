"""Offline work tab (2027-01-01): the overnight queue with Start / Stop safely / Stop now, its cards (pending,
active, complete, gave up), the models it picked and the live log. aistation/offline.py does the work; the queue
runs detached, so closing AIStation doesn't stop it."""
from pathlib import Path

from gi.repository import Adw, GLib, Gtk

from .. import offline, projqueue

PROJ_SCRIPT = str(Path(offline.__file__).resolve().parent / "jobscripts" / "projqueue.py")
from .common import bg, esc

ICONS = {"pending": "content-loading-symbolic", "complete": "emblem-ok-symbolic", "gave up": "dialog-error-symbolic",
         "running": "media-playback-start-symbolic", "stopped": "media-playback-pause-symbolic",
         "waiting": "content-loading-symbolic", "not ready": "dialog-question-symbolic"}


def _icon(state):
    return next((i for k, i in ICONS.items() if state.startswith(k)), "content-loading-symbolic")


class OfflineTab:
    key, title, icon = "offline", "Offline work", "weather-clear-night-symbolic"

    def __init__(self, win):
        self.win = win
        self.page = Adw.PreferencesPage()
        self.widget = self.page

        ctl = Adw.PreferencesGroup(title="Offline work",
                                   description="Local models build the queued cards against fixed tests while you're "
                                               "away. Every try is kept. It runs on its own: closing AIStation "
                                               "doesn't stop it.")
        self.state_row = Adw.ActionRow(title="Queue", subtitle="Loading ...")
        box = Gtk.Box(spacing=6, valign=Gtk.Align.CENTER)
        self.start_btn = Gtk.Button(label="Start", css_classes=["suggested-action"])
        self.start_btn.connect("clicked", lambda _b: self._do(offline.start, "Starting ..."))
        self.stop_btn = Gtk.Button(label="Stop safely", tooltip_text="Stops before the next model call; "
                                                                   "a cut pass runs again when you start it again")
        self.stop_btn.connect("clicked", lambda _b: self._do(offline.stop, "Stopping ..."))
        self.now_btn = Gtk.Button(label="Stop now", css_classes=["destructive-action"],
                                  tooltip_text="Ends it at once; the card it was on resumes from its last pass")
        self.now_btn.connect("clicked", lambda _b: self._do(offline.stop_now, "Stopping now ..."))
        for b in (self.start_btn, self.stop_btn, self.now_btn):
            box.append(b)
        ctl.set_header_suffix(box)                      # not in the row: on a narrow window it squeezed the text
        ctl.add(self.state_row)
        self.models_row = Adw.ActionRow(title="Models", subtitle="-")
        ctl.add(self.models_row)
        self.page.add(ctl)

        # your projects (step 2): cards in <project>/.ai/offline/*.md, sent as read-only agent jobs
        self.pg = Adw.PreferencesGroup(title="Your projects",
                                       description="Switch a project on and its task cards (.ai/offline/*.md in "
                                                   "the project) go out as read-only agent jobs; results come back "
                                                   "to .ai/offline/results/. Nothing else in the project changes.")
        self.proj_row = Adw.ActionRow(title="Project queue", subtitle="-")
        pbox = Gtk.Box(spacing=6, valign=Gtk.Align.CENTER)
        self.p_start = Gtk.Button(label="Start", css_classes=["suggested-action"])
        self.p_start.connect("clicked", lambda _b: self._pdo(lambda: offline.start(projqueue.state_dir(), PROJ_SCRIPT)))
        self.p_stop = Gtk.Button(label="Stop safely", tooltip_text="Stops before the next card")
        self.p_stop.connect("clicked", lambda _b: self._pdo(lambda: offline.stop(projqueue.state_dir())))
        self.p_now = Gtk.Button(label="Stop now", css_classes=["destructive-action"])
        self.p_now.connect("clicked", lambda _b: self._pdo(lambda: offline.stop_now(projqueue.state_dir(), PROJ_SCRIPT)))
        for b in (self.p_start, self.p_stop, self.p_now):
            pbox.append(b)
        self.pg.set_header_suffix(pbox)
        self.pg.add(self.proj_row)
        self.proj_rows = []
        self.page.add(self.pg)

        self.cards = Adw.PreferencesGroup(title="AIStation's own cards (developer queue)", description="In queue order")
        self.page.add(self.cards)
        self.card_rows = []

        logg = Adw.PreferencesGroup(title="Live log")
        self.log = Gtk.Label(xalign=0, wrap=True, selectable=True, css_classes=["monospace", "caption"])
        logg.add(self.log)
        self.page.add(logg)

        self.reload()
        GLib.timeout_add_seconds(5, self._tick)

    def fill(self, gpu, cpu, use):
        """The window's model refresh: nothing to do here (the queue is read on its own timer)."""

    def _tick(self):
        if self.win.stack.get_visible_child_name() == self.key and self.win.face == "full":
            self.reload()
        return True

    def _do(self, fn, busy):
        self.state_row.set_subtitle(busy)

        def done(r):
            ok, why = r
            if not ok:
                self.state_row.set_subtitle(esc(str(why)))
            GLib.timeout_add(800, lambda: (self.reload(), False)[1])
        bg(fn, done, lambda e: self.state_row.set_subtitle(esc(f"failed: {e}")))

    def reload(self):
        bg(offline.status, self._show, lambda e: self.state_row.set_subtitle(esc(f"couldn't read the queue: {e}")))
        sd = projqueue.state_dir()
        bg(lambda: (projqueue.status(), offline.running(sd, PROJ_SCRIPT), (sd / "STOP").exists()), self._show_projects,
           lambda e: self.proj_row.set_subtitle(esc(f"couldn't read your projects: {e}")))

    def _pdo(self, fn):
        def done(r):
            ok, why = r
            if not ok:
                self.proj_row.set_subtitle(esc(str(why)))
            GLib.timeout_add(800, lambda: (self.reload(), False)[1])
        bg(fn, done, lambda e: self.proj_row.set_subtitle(esc(f"failed: {e}")))

    def _toggle(self, path, on):
        chosen = set(projqueue.selected())
        (chosen.add if on else chosen.discard)(path)
        projqueue.set_selected(chosen)

    def _show_projects(self, r):
        rows, run, stopping = r
        waiting = sum(x["pending"] for x in rows if x["selected"])
        self.proj_row.set_subtitle(esc("Stopping before the next card ..." if run and stopping else
                                       "Running" if run else
                                       f"Stopped: {waiting} card(s) waiting in the projects switched on"))
        self.p_start.set_sensitive(not run and waiting > 0)
        self.p_stop.set_sensitive(bool(run) and not stopping)
        self.p_now.set_sensitive(bool(run))
        for w in self.proj_rows:
            self.pg.remove(w)
        self.proj_rows = []
        if not rows:
            w = Adw.ActionRow(title="No projects on this machine yet",
                              subtitle="Add one on the Simple page (Your projects, Add ...)")
            self.pg.add(w)
            self.proj_rows.append(w)
        for x in rows:
            w = Adw.SwitchRow(title=esc(x["name"]),
                              subtitle=esc(f"{x['cards']} card(s), {x['pending']} waiting · {x['path']}"))
            w.set_active(x["selected"])
            w.connect("notify::active", lambda row, _p, path=x["path"]: self._toggle(path, row.get_active()))
            self.pg.add(w)
            self.proj_rows.append(w)

    def _show(self, st):
        run, stopping = st["running"], st["stopping"]
        if not st["ready"]:
            text = "No queue on this machine yet (the developer's queue folder is missing)."
        elif run and stopping:
            text = "Stopping before the next model call ..."
        elif run:
            text = "Running"
        elif st["done"]:
            text = "Done: every card is complete, gave up or not ready"
        else:
            text = "Stopped (Start resumes where it stopped)"
        self.state_row.set_subtitle(esc(text))
        self.start_btn.set_sensitive(st["ready"] and not run)
        self.stop_btn.set_sensitive(bool(run) and not stopping)
        self.now_btn.set_sensitive(bool(run))
        m = st["models"]
        self.models_row.set_subtitle(esc(f"builds: {m['coder']}, reviews: {m['reviewer']} ({m['why']})") if m
                                     else "picked when it starts (the aifold pair if it passes its test)")
        for r in self.card_rows:
            self.cards.remove(r)
        self.card_rows = []
        for c in st["cards"]:
            r = Adw.ActionRow(title=esc(c["card"]),
                              subtitle=esc(f"{c['state']} · {c['passes']} passes · {c['approved']} approved"))
            r.add_prefix(Gtk.Image(icon_name=_icon(c["state"])))
            self.cards.add(r)
            self.card_rows.append(r)
        self.log.set_text("\n".join(st["log"]) or "(nothing yet)")
