"""The simple screen's session pane (2027-01-01, from the owner's note: "a session on the left or right
(swappable), only the simplest: only the results or questions for the user"). It follows the session picked in
the OpenCode tab: the answer at the end of each turn (formatted, mdview), and what waits for the user (approvals
and questions, answered right here through the OpenCode tab's own buttons). Read every 5 s while it is shown."""
from gi.repository import Adw, GLib, Gtk, Pango

from .. import mdview
from .. import opencode_api as oc
from .common import bg, esc

TAGS = {"code": dict(family="monospace", paragraph_background="rgba(127,127,127,0.16)", left_margin=12),
        "codelang": dict(foreground="#8a8a8a", scale=0.8, left_margin=12),
        "icode": dict(family="monospace", background="rgba(127,127,127,0.22)"),
        "bold": dict(weight=700), "italic": dict(style=Pango.Style.ITALIC),
        "h1": dict(weight=700, scale=1.3), "h2": dict(weight=700, scale=1.15), "h3": dict(weight=700),
        "link": dict(foreground="#3584e4", underline=Pango.Underline.SINGLE), "sep": dict(foreground="#8a8a8a")}


class SessionPane:
    def __init__(self, win):
        self.win = win
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_top=12, margin_bottom=12,
                      margin_start=12, margin_end=12, width_request=320)
        head = Gtk.Box(spacing=6)
        self.title = Gtk.Label(xalign=0, hexpand=True, ellipsize=Pango.EllipsizeMode.END, css_classes=["heading"])
        self.title.set_text("Session")
        self.flip = Gtk.Button(icon_name="object-flip-horizontal-symbolic", css_classes=["flat"],
                               tooltip_text="Move this pane to the other side")
        self.full = Gtk.Button(icon_name="view-fullscreen-symbolic", css_classes=["flat"],
                               tooltip_text="Open this session in the full view")
        self.full.connect("clicked", lambda _b: (win.set_face("full"), win.stack.set_visible_child_name("opencode")))
        head.append(self.title)
        head.append(self.flip)
        head.append(self.full)
        box.append(head)

        self.asks = Adw.PreferencesGroup()
        self.ask_rows = []
        box.append(self.asks)

        self.view = Gtk.TextView(editable=False, cursor_visible=False, wrap_mode=Gtk.WrapMode.WORD_CHAR,
                                 left_margin=6, right_margin=6, top_margin=6, bottom_margin=6)
        buf = self.view.get_buffer()
        for name, props in TAGS.items():
            buf.create_tag(name, **props)
        scroll = Gtk.ScrolledWindow(child=self.view, vexpand=True)
        scroll.add_css_class("card")
        box.append(scroll)
        self.widget = box
        self.shown = ""                                  # what's in the view (not rebuilt when unchanged)
        GLib.timeout_add_seconds(5, self._tick)

    def _tab(self):
        return next((t for t in self.win.tabs if t.key == "opencode"), None)

    def _tick(self):
        if self.win.face == "simple" and self.widget.get_mapped():
            self.reload()
        return True

    def reload(self):
        tab = self._tab()
        if not tab or not tab.client or not tab.sid:
            self._show_text("Pick a session in the OpenCode tab (full view) and it shows here: only the answers "
                            "and what waits for you.")
            self.title.set_text("Session")
            return
        sid, c = tab.sid, tab.client
        self.title.set_text(tab.titles.get(sid, "Session"))
        bg(lambda: oc.results(c.messages(sid)), lambda res: self._show_results(res),
           lambda e: self._show_text(f"couldn't read the session: {e}"))
        self._show_asks(tab)

    def _show_text(self, text):
        if text != self.shown:
            self.shown = text
            self.view.get_buffer().set_text(text)

    def _show_results(self, res):
        joined = "\n\x00\n".join(res)
        if joined == self.shown:
            return
        self.shown = joined
        buf = self.view.get_buffer()
        buf.set_text("")
        if not res:
            buf.set_text("No answers yet.")
            return
        for i, text in enumerate(res):
            if i:
                buf.insert_with_tags_by_name(buf.get_end_iter(), "\n──────\n", "sep")
            for piece, tags in mdview.spans(text):
                if tags:
                    buf.insert_with_tags_by_name(buf.get_end_iter(), piece, *tags)
                else:
                    buf.insert(buf.get_end_iter(), piece)
        end = buf.get_end_iter()
        self.view.scroll_to_iter(end, 0, False, 0, 1)

    def _show_asks(self, tab):
        for r in self.ask_rows:
            self.asks.remove(r)
        self.ask_rows = []
        for aid, (kind, a) in list(tab.asks.items()):
            if a.get("sessionID") not in (None, tab.sid):
                continue
            if kind == "permission":
                what = f"{a.get('action', '')} {', '.join(a.get('resources') or [])}".strip() or "permission"
                row = Adw.ActionRow(title=esc(what), subtitle="waits for your answer")
                for label, d, style in (("Once", "once", "suggested-action"), ("Reject", "reject", "destructive-action")):
                    b = Gtk.Button(label=label, valign=Gtk.Align.CENTER, css_classes=[style])
                    b.connect("clicked", lambda _b, a=a, d=d: tab._answer_permission(a, d))
                    row.add_suffix(b)
            else:
                row = Adw.ActionRow(title=esc(a.get("title") or "A question"), subtitle="waits for your answer")
                b = Gtk.Button(label="Answer", valign=Gtk.Align.CENTER, css_classes=["suggested-action"])
                b.connect("clicked", lambda _b, f=a: tab._answer_form(f))
                row.add_suffix(b)
            self.asks.add(row)
            self.ask_rows.append(row)
        self.asks.set_visible(bool(self.ask_rows))
