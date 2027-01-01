"""OpenCode tab: watch a session live, send it a prompt, answer its approvals and questions; this machine or a peer.

Everything goes through `opencode-cli api` (aistation/opencode_api.py), so OpenCode does its own login. The live
feed starts the first time the tab is opened, and reconnects by itself if it drops.
"""
import pathlib
import socket

from gi.repository import Adw, Gdk, Gio, GLib, Gtk, Pango

from .. import lan, mdview, nodes
from .. import opencode_api as oc
from .common import bg, esc

RECONNECT_S = 5


class OpenCodeTab:
    key, title, icon = "opencode", "OpenCode", "user-available-symbolic"

    def __init__(self, win):
        self.win = win
        self.client = None
        self.stop_feed = None
        self.feed_gen = 0                 # bumps on every (re)connect / machine switch; stale events are dropped
        self.sessions = []
        self.sid = None
        self.wanted_sid = None            # set by open_session(): select it once the sessions are listed
        self.titles = {}
        self.asks = {}                    # id -> ("permission" | "form", request / form dict)
        self.in_text = False
        self.started = False
        self.machines = []
        self.busy = set()                 # session ids that are working now
        self._listing = False             # True while the session list is being rebuilt

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_start=12, margin_end=12,
                      margin_top=8, margin_bottom=8)
        self.widget = box
        bar = Gtk.Box(spacing=6)
        self.machine = Gtk.DropDown(model=Gtk.StringList.new(["this machine"]), tooltip_text="Whose OpenCode")
        self.machine.connect("notify::selected", lambda *_: self._switch_machine() if self.started else None)
        self.session = Gtk.DropDown(model=Gtk.StringList(), hexpand=True, tooltip_text="Session (● = working)")
        self.session.connect("notify::selected", lambda *_: self._pick_session())
        refresh = Gtk.Button(icon_name="view-refresh-symbolic", tooltip_text="Reload sessions")
        refresh.connect("clicked", lambda *_: self._load_sessions())
        self.stop_btn = Gtk.Button(label="Stop", tooltip_text="Interrupt what this session is doing")
        self.stop_btn.add_css_class("destructive-action")
        self.stop_btn.connect("clicked", lambda *_: self._interrupt())
        for w in (self.machine, self.session, refresh, self.stop_btn):
            bar.append(w)
        self.state = Gtk.Label(xalign=0, wrap=True)
        self.state.add_css_class("dim-label")

        self.asks_group = Adw.PreferencesGroup(title="Waiting for you", visible=False)
        self.ask_rows = []

        self.feed = Gtk.TextView(editable=False, cursor_visible=False, wrap_mode=Gtk.WrapMode.WORD_CHAR,
                                 left_margin=8, right_margin=8, top_margin=6, bottom_margin=6)
        buf = self.feed.get_buffer()
        buf.create_tag("you", weight=700, pixels_above_lines=10)
        buf.create_tag("ai", pixels_above_lines=6)
        # Markdown from mdview (2027-01-01: the raw ```sh / ** were shown as characters)
        buf.create_tag("code", family="monospace", paragraph_background="rgba(127,127,127,0.16)",
                       left_margin=18, right_margin=8)
        buf.create_tag("codelang", foreground="#8a8a8a", scale=0.8, left_margin=18,
                       paragraph_background="rgba(127,127,127,0.16)")
        buf.create_tag("icode", family="monospace", background="rgba(127,127,127,0.22)")
        buf.create_tag("bold", weight=700)
        buf.create_tag("italic", style=Pango.Style.ITALIC)
        buf.create_tag("h1", weight=700, scale=1.4, pixels_above_lines=10)
        buf.create_tag("h2", weight=700, scale=1.2, pixels_above_lines=8)
        buf.create_tag("h3", weight=700, scale=1.05, pixels_above_lines=6)
        buf.create_tag("link", foreground="#3584e4", underline=Pango.Underline.SINGLE)
        self.text_mark = buf.create_mark("text", buf.get_end_iter(), True)   # where the streaming AI text begins
        buf.create_tag("tool", foreground="#8a8a8a", pixels_above_lines=2)
        buf.create_tag("ask", foreground="#c97a00", weight=700, pixels_above_lines=6)
        buf.create_tag("note", foreground="#8a8a8a", style=Pango.Style.ITALIC)
        self.end_mark = buf.create_mark("end", buf.get_end_iter(), False)
        scroll = Gtk.ScrolledWindow(child=self.feed, vexpand=True)
        scroll.add_css_class("card")

        prow = Gtk.Box(spacing=6)
        self.prompt = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR, hexpand=True, top_margin=6, bottom_margin=6,
                                   left_margin=6, right_margin=6, accepts_tab=False)
        pscroll = Gtk.ScrolledWindow(child=self.prompt, hexpand=True, min_content_height=64, max_content_height=160,
                                     propagate_natural_height=True)
        pscroll.add_css_class("card")
        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self._prompt_key)
        self.prompt.add_controller(keys)
        self.send_btn = Gtk.Button(label="Send", valign=Gtk.Align.END, tooltip_text="Send to this session (Ctrl+Enter)")
        self.send_btn.add_css_class("suggested-action")
        self.send_btn.connect("clicked", lambda *_: self._send())
        attach = Gtk.Button(icon_name="mail-attachment-symbolic", valign=Gtk.Align.END,
                            tooltip_text="Attach files (or drop them anywhere on this tab)")
        attach.connect("clicked", lambda *_: self._pick_files())
        prow.append(attach)
        prow.append(pscroll)
        prow.append(self.send_btn)

        self.files = []                  # paths attached to the next message
        frow = Gtk.Box(spacing=6, visible=False)
        self.files_label = Gtk.Label(xalign=0, hexpand=True, wrap=True)
        self.files_label.add_css_class("dim-label")
        clear = Gtk.Button(label="Clear", tooltip_text="Don't attach these")
        clear.add_css_class("flat")
        clear.connect("clicked", lambda *_: self._set_files([]))
        frow.append(self.files_label)
        frow.append(clear)
        self.files_row = frow
        drop = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.COPY)
        drop.connect("drop", lambda _t, value, *_: self._add_files(f.get_path() for f in value.get_files()))
        box.add_controller(drop)

        for w in (bar, self.state, self.asks_group, scroll, frow, prow):
            box.append(w)
        box.connect("map", lambda *_: self._start())

    # ---------- machines ----------
    def fill(self, gpu, cpu, use):
        peers = [n for n in nodes.load() if n.get("ssh_user")]
        names = ["this machine"] + [f"{n['name']} (ssh {n['ssh_user']})" for n in peers]
        if [m.get("host") for m in self.machines] != [n["host"] for n in peers]:
            keep = self.machine.get_selected()
            self.machines = peers
            self.machine.set_model(Gtk.StringList.new(names))
            self.machine.set_selected(keep if keep < len(names) else 0)

    def _start(self):
        if not self.started:
            self.started = True
            self._switch_machine()

    def _switch_machine(self):
        self._stop()
        self.client = None
        i = self.machine.get_selected()
        peer = self.machines[i - 1] if 0 < i <= len(self.machines) else None
        self._set_state("Connecting to " + (peer["name"] if peer else "this machine's OpenCode") + " ...")

        def work():
            return oc.OpenCode.on_peer(peer["host"], peer["ssh_user"]) if peer else oc.OpenCode()

        def ok(client):
            self.client = client
            self._connect_feed()
            self._load_sessions()
        bg(work, ok, lambda e: self._set_state(f"Can't reach OpenCode: {e}"))

    # ---------- the live feed ----------
    def _connect_feed(self):
        self.feed_gen += 1
        gen = self.feed_gen
        try:
            self.stop_feed = self.client.events(lambda ev: GLib.idle_add(self._event, ev, gen),
                                                lambda why: GLib.idle_add(self._feed_ended, why, gen))
        except (OSError, oc.OpenCodeError) as e:
            self._feed_ended(str(e), gen)

    def _feed_ended(self, why, gen):
        if gen != self.feed_gen or self.client is None:
            return False                                   # an old stream we stopped on purpose
        self._note(f"live feed dropped ({why}); reconnecting in {RECONNECT_S}s")
        GLib.timeout_add_seconds(RECONNECT_S, lambda: (gen == self.feed_gen and self.client and
                                                        self._connect_feed()) and False)
        return False

    def shutdown(self):
        """The window is closing: stop the event stream's child process."""
        self.client = None
        self._stop()

    def _stop(self):
        self.feed_gen += 1
        if self.stop_feed:
            self.stop_feed()
            self.stop_feed = None

    def _event(self, ev, gen):
        if gen != self.feed_gen:
            return False
        r = oc.describe(ev)
        if not r:
            return False
        sid, kind, text = r
        if kind == "ask":
            self._add_ask_from_event(ev)
        elif kind == "answered":
            self._refresh_asks()
        if sid != self.sid:
            if kind in ("status",) and sid:
                self._mark_busy(sid, text == "working")
            return False
        if kind == "delta":
            if not self.in_text:
                self._append("\n", "ai")
                buf = self.feed.get_buffer()
                buf.move_mark(self.text_mark, buf.get_end_iter())
                self.in_text = True
            self._append(text, "ai")
        elif kind == "end":
            self._end_text()
        elif kind == "line":
            self._end_text()
            self._append("\n" + text, "tool")
        elif kind == "ask":
            self._end_text()
            self._append("\n" + text, "ask")
        elif kind == "status":
            self._mark_busy(sid, text == "working")
            self._set_state(f"{self.titles.get(sid, sid)}: {text}")
        elif kind == "user":
            self._reload_history()                         # a prompt arrived (ours or typed in OpenCode)
        return False

    # ---------- sessions ----------
    def _load_sessions(self):
        if not self.client:
            return
        c = self.client

        def work():
            return c.sessions(), c.active()

        def ok(r):
            self.sessions, active = r
            self.titles = {s["id"]: s.get("title") or s["id"] for s in self.sessions}
            self.busy = set(active)
            keep, self.wanted_sid = (self.wanted_sid or self.sid), None    # a session asked for by the Simple page
            self._set_session_list()
            ids = [s["id"] for s in self.sessions]
            self._listing = True                   # select quietly, then pick explicitly: selecting the row that
            if keep in ids:                        # is already selected sends no signal, and the first session
                self.session.set_selected(ids.index(keep))    # would never load
            elif ids:
                self.session.set_selected(0)
            self._listing = False
            self._pick_session()
            self._set_state(f"{len(ids)} sessions, {len(active)} working" if ids else "No sessions yet")
        bg(work, ok, lambda e: self._set_state(f"Couldn't list sessions: {e}"))

    def _set_session_list(self):
        def label(s):
            where = ((s.get("location") or {}).get("directory") or "").rsplit("/", 1)[-1]
            dot = "● " if s["id"] in self.busy else ""
            return f"{dot}{s.get('title') or s['id']}" + (f"  ({where})" if where else "")
        self._listing = True
        self.session.set_model(Gtk.StringList.new([label(s) for s in self.sessions]))
        self._listing = False

    def _mark_busy(self, sid, working):
        if (sid in self.busy) == working:
            return
        (self.busy.add if working else self.busy.discard)(sid)
        i = self.session.get_selected()
        self._set_session_list()
        self.session.set_selected(i)

    def _pick_session(self):
        if self._listing:
            return
        i = self.session.get_selected()
        if not (0 <= i < len(self.sessions)):
            return
        sid = self.sessions[i]["id"]
        if sid == self.sid:
            return
        self.sid = sid
        self._reload_history()
        self._refresh_asks()
        s = self.sessions[i]
        self.win.note_session(self.machine_name(), sid, s.get("title") or "",
                              (s.get("location") or {}).get("directory") or "")

    def machine_name(self):
        i = self.machine.get_selected()
        return self.machines[i - 1]["name"] if 0 < i <= len(self.machines) else socket.gethostname()

    def open_session(self, machine, sid):
        """Shows session `sid` of `machine` (a profile's recent session). Returns False if that machine isn't
        reachable from here (no ssh user set for it in the Nodes tab)."""
        names = [socket.gethostname()] + [m["name"] for m in self.machines]
        if machine not in names:
            return False
        self.wanted_sid = sid
        idx = names.index(machine)
        if self.started and self.machine.get_selected() == idx:
            self._load_sessions()
        else:
            self.machine.set_selected(idx)
            self._start()
        return True

    def _reload_history(self):
        sid, c = self.sid, self.client
        if not (sid and c):
            return

        def ok(msgs):
            if sid != self.sid:
                return
            buf = self.feed.get_buffer()
            buf.set_text("")
            self._end_text()
            for m in msgs:
                for who, text in oc.message_lines(m):
                    if who == "you":
                        self._append("\n\nYou: ", "you")
                        self._append(text, "you")
                    elif who == "ai":
                        self._append("\n", "ai")
                        self._append_md(text)
                    else:
                        self._append("\n" + text, "tool")
            self._note("(live from here)")
        bg(lambda: c.messages(sid), ok, lambda e: self._note(f"couldn't read the messages: {e}"))

    # ---------- approvals and questions ----------
    def _add_ask_from_event(self, ev):
        d = ev.get("data") or {}
        if ev.get("type") == "permission.asked" and d.get("id"):
            self.asks[d["id"]] = ("permission", d)
        elif ev.get("type") == "form.created" and (d.get("form") or {}).get("id"):
            self.asks[d["form"]["id"]] = ("form", d["form"])
        self._show_asks()

    def _refresh_asks(self):
        """Re-reads what's waiting: for the picked session from the server, others as their events said."""
        sid, c = self.sid, self.client
        if not c:
            return
        sids = {a[1].get("sessionID") for a in self.asks.values()} | ({sid} if sid else set())

        def work():
            out = {}
            for s in sids:
                if not s:
                    continue
                for p in c.pending(s):
                    out[p["id"]] = ("permission", p)
                for f in c.forms(s):
                    out[f["id"]] = ("form", f)
            return out

        def ok(found):
            self.asks = found
            self._show_asks()
        bg(work, ok, lambda e: self._note(f"couldn't check what's waiting: {e}"))

    def _show_asks(self):
        for r in self.ask_rows:
            self.asks_group.remove(r)
        self.ask_rows = []
        for aid, (kind, a) in self.asks.items():
            who = self.titles.get(a.get("sessionID"), a.get("sessionID", ""))
            if kind == "permission":
                what = f"{a.get('action', '')} {', '.join(a.get('resources') or [])}".strip()
                row = Adw.ActionRow(title=esc(what or "permission"),
                                    subtitle=esc(f"{who}" + (f": {a['message']}" if a.get("message") else "")))
                for label, decision, style in (("Once", "once", "suggested-action"), ("Always", "always", None),
                                               ("Reject", "reject", "destructive-action")):
                    b = Gtk.Button(label=label, valign=Gtk.Align.CENTER)
                    if style:
                        b.add_css_class(style)
                    b.connect("clicked", lambda _b, a=a, d=decision: self._answer_permission(a, d))
                    row.add_suffix(b)
            else:
                row = Adw.ActionRow(title=esc(a.get("title") or "A question"), subtitle=esc(who))
                b = Gtk.Button(label="Answer", valign=Gtk.Align.CENTER)
                b.add_css_class("suggested-action")
                b.connect("clicked", lambda _b, f=a: self._answer_form(f))
                row.add_suffix(b)
            self.asks_group.add(row)
            self.ask_rows.append(row)
        self.asks_group.set_visible(bool(self.ask_rows))

    def _answer_permission(self, a, decision):
        def send():
            bg(lambda: self.client.reply_permission(a["sessionID"], a["id"], decision),
               lambda _r: (self.asks.pop(a["id"], None), self._show_asks(),
                           self.win.toast(f"Answered: {decision}")), self.win.error)
        if decision == "always":
            self.win.confirm("Allow this always?", f"OpenCode will save this and stop asking for: "
                             f"{a.get('action', '')} {', '.join(a.get('resources') or [])}", "Always allow", send)
        else:
            send()

    def _answer_form(self, form):
        fields = [f for f in (form.get("fields") or []) if not f.get("hidden")]
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        getters = {}
        for f in fields:
            key, kind = f.get("key"), f.get("type")
            title = f.get("title") or key
            box.append(Gtk.Label(label=title + (" *" if f.get("required") else ""), xalign=0,
                                 css_classes=["heading"]))
            if f.get("description"):
                box.append(Gtk.Label(label=f["description"], xalign=0, wrap=True, css_classes=["dim-label"]))
            opts = f.get("options") or []
            if kind == "external":
                box.append(Gtk.Label(label=f"Answer this one in OpenCode ({f.get('url', '')})", xalign=0, wrap=True))
            elif kind == "boolean":
                sw = Gtk.CheckButton(label="Yes", active=bool(f.get("default")))
                box.append(sw)
                getters[key] = sw.get_active
            elif kind == "multiselect":
                checks = [(o["value"], Gtk.CheckButton(label=o.get("label") or o["value"],
                                                       active=o["value"] in (f.get("default") or [])))
                          for o in opts]
                for _v, cb in checks:
                    box.append(cb)
                getters[key] = lambda checks=checks: [v for v, cb in checks if cb.get_active()]
            elif opts and not f.get("custom"):
                dd = Gtk.DropDown(model=Gtk.StringList.new([o.get("label") or o["value"] for o in opts]))
                if f.get("default") in [o["value"] for o in opts]:
                    dd.set_selected([o["value"] for o in opts].index(f["default"]))
                box.append(dd)
                getters[key] = lambda dd=dd, opts=opts: opts[dd.get_selected()]["value"]
            else:
                e = Gtk.Entry(placeholder_text=f.get("placeholder") or ("" if not opts else
                              "or one of: " + ", ".join(o["value"] for o in opts)))
                if f.get("default") is not None:
                    e.set_text(str(f["default"]))
                box.append(e)
                getters[key] = e.get_text
        d = Adw.AlertDialog(heading=form.get("title") or "OpenCode asks",
                            body=self.titles.get(form.get("sessionID"), ""))
        d.set_extra_child(Gtk.ScrolledWindow(child=box, min_content_height=min(420, 90 * max(1, len(fields))),
                                             propagate_natural_height=True))
        d.add_response("cancel", "Later")
        d.add_response("send", "Send")
        d.set_response_appearance("send", Adw.ResponseAppearance.SUGGESTED)
        d.set_close_response("cancel")

        def response(_d, r):
            if r != "send":
                return
            answer, problems = oc.form_answer(form.get("fields"), {k: g() for k, g in getters.items()})
            if problems:
                self.win.toast("Not sent: " + "; ".join(problems))
                return
            bg(lambda: self.client.reply_form(form["sessionID"], form["id"], answer),
               lambda _r: (self.asks.pop(form["id"], None), self._show_asks(), self.win.toast("Answer sent")),
               self.win.error)
        d.connect("response", response)
        d.present(self.win)

    # ---------- sending ----------
    def _prompt_key(self, _ctl, keyval, _code, state):
        if keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter) and state & Gdk.ModifierType.CONTROL_MASK:
            self._send()
            return True
        return False

    # ---------- attachments ----------
    def _add_files(self, paths):
        """Dropped or picked files: checked now (missing, too big, a folder for a LAN peer), so a bad one is said
        at once with its reason instead of failing the send. True = the drop was taken."""
        good = list(self.files)
        for p in paths:
            if not p:
                self.win.toast("That item isn't a local file")
                continue
            try:
                oc.attachment(p, inline=bool(self.client and self.client.via), check_only=True)
            except oc.OpenCodeError as e:
                self.win.toast(str(e))
                continue
            if p not in good:
                good.append(p)
        self._set_files(good)
        return True

    def _set_files(self, paths):
        self.files = list(paths)
        names = ", ".join(pathlib.Path(p).name for p in self.files)
        self.files_label.set_text(f"Attached ({len(self.files)}): {names}")
        self.files_row.set_visible(bool(self.files))

    def _pick_files(self):
        d = Gtk.FileDialog(title="Attach files to the next message")

        def picked(dlg, res):
            try:
                fl = dlg.open_multiple_finish(res)
            except GLib.Error:
                return                                   # cancelled
            self._add_files(fl.get_item(i).get_path() for i in range(fl.get_n_items()))
        d.open_multiple(self.win, None, picked)

    def _send(self):
        if not (self.client and self.sid):
            self.win.toast("Pick a session first")
            return
        buf = self.prompt.get_buffer()
        text = buf.get_text(buf.get_start_iter(), buf.get_end_iter(), False)
        if not text.strip():
            return
        sid, files = self.sid, list(self.files)
        self.send_btn.set_sensitive(False)

        def ok(_r):
            buf.set_text("")
            self._set_files([])
            self.send_btn.set_sensitive(True)
            self.win.toast(f"Sent to {self.titles.get(sid, sid)}")

        def fail(e):
            self.send_btn.set_sensitive(True)
            self.win.error(e)                                   # the text stays in the box
        bg(lambda: self.client.prompt(sid, text, files), ok, fail)

    def _interrupt(self):
        if not (self.client and self.sid):
            return
        sid = self.sid
        self.win.confirm("Stop this session?", f"Interrupts what {self.titles.get(sid, sid)} is doing now.", "Stop",
                         lambda: bg(lambda: self.client.interrupt(sid),
                                    lambda _r: self.win.toast("Interrupted"), self.win.error), destructive=True)

    # ---------- the feed text ----------
    def _append_md(self, text):
        """An AI text, formatted (mdview): each piece with "ai" + its own tags."""
        buf = self.feed.get_buffer()
        for piece, tags in mdview.spans(text):
            buf.insert_with_tags_by_name(buf.get_end_iter(), piece, "ai", *tags)
        buf.move_mark(self.end_mark, buf.get_end_iter())
        self.feed.scroll_mark_onscreen(self.end_mark)

    def _end_text(self):
        """The streamed AI text is complete: replace its plain text with the formatted one."""
        if not self.in_text:
            return
        self.in_text = False
        buf = self.feed.get_buffer()
        start, end = buf.get_iter_at_mark(self.text_mark), buf.get_end_iter()
        text = buf.get_text(start, end, False)
        if not any(c in text for c in "`*#["):
            return                                      # nothing to format
        buf.delete(start, end)
        self._append_md(text)

    def _append(self, text, tag):
        buf = self.feed.get_buffer()
        buf.insert_with_tags_by_name(buf.get_end_iter(), text, tag)
        buf.move_mark(self.end_mark, buf.get_end_iter())
        self.feed.scroll_mark_onscreen(self.end_mark)

    def _note(self, text):
        self._end_text()
        self._append("\n" + text, "note")

    def _set_state(self, text):
        self.state.set_text(text)
