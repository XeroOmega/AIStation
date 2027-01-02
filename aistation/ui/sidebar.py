"""The tabs as a sidebar on the left (2027-01-01: the switcher on top got too crowded). Three looks:
"full" (icon + name), "icons" (icons only, names as tooltips), "hidden" (only a thin tab at the window's left edge
brings it back). The setting "nav" picks: "auto" (full on a wide window, icons on a narrow one), "full", "icons".
Hiding is separate (the button at the bottom; remembered as "nav_hidden")."""
from gi.repository import GLib, Gtk

from .. import roles

WIDE = 1100            # auto: at least this wide -> names shown
MODES = ("auto", "full", "icons")


def look(mode, width, hidden):
    """The look for a setting, the window's width and the hidden flag (pure: tested)."""
    if hidden:
        return "hidden"
    if mode == "full":
        return "full"
    if mode == "icons":
        return "icons"
    return "full" if (width or 0) >= WIDE else "icons"


class Sidebar:
    def __init__(self, stack, tabs, window):
        self.stack, self.window = stack, window
        self.rows, self.labels, self.keys = [], [], []
        self.list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE, css_classes=["navigation-sidebar"],
                                vexpand=True)
        for t in tabs:
            box = Gtk.Box(spacing=10, margin_top=2, margin_bottom=2)
            box.append(Gtk.Image(icon_name=t.icon))
            lab = Gtk.Label(label=t.title, xalign=0)
            box.append(lab)
            row = Gtk.ListBoxRow(child=box, tooltip_text=t.title)
            self.list.append(row)
            self.rows.append(row)
            self.labels.append(lab)
            self.keys.append(t.key)
        self.list.connect("row-selected", self._picked)
        self.hide_btn = Gtk.Button(icon_name="go-previous-symbolic", tooltip_text="Hide the tabs",
                                   css_classes=["flat"], margin_bottom=6)
        self.hide_btn.connect("clicked", lambda *_: self.set_hidden(True))
        col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        col.append(Gtk.ScrolledWindow(child=self.list, vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER))
        col.append(self.hide_btn)
        self.column = col
        self.tab = Gtk.Button(icon_name="go-next-symbolic", tooltip_text="Show the tabs", css_classes=["flat"],
                              valign=Gtk.Align.CENTER, width_request=14)        # the little tab when hidden
        self.tab.connect("clicked", lambda *_: self.set_hidden(False))
        self.widget = Gtk.Box()
        self.widget.append(col)
        self.widget.append(self.tab)
        self.widget.append(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL))
        self.hidden = bool(roles.setting("nav_hidden", False))
        self._width, self.current = None, None
        stack.connect("notify::visible-child-name", lambda *_: self._follow())
        self._follow()
        self.apply()
        window.add_tick_callback(self._tick)

    def mode(self):
        m = roles.setting("nav", "auto")
        return m if m in MODES else "auto"

    def set_hidden(self, on):
        self.hidden = on
        roles.set_setting("nav_hidden", on)
        self.apply()

    def apply(self):
        self.current = look(self.mode(), self.window.get_width() or self.window.get_default_size()[0], self.hidden)
        self.column.set_visible(self.current != "hidden")
        self.tab.set_visible(self.current == "hidden")
        for lab in self.labels:
            lab.set_visible(self.current == "full")
        self.hide_btn.set_halign(Gtk.Align.END if self.current == "full" else Gtk.Align.CENTER)

    def _tick(self, widget, _clock):
        w = widget.get_width()
        if w != self._width:                       # auto follows the window's width
            self._width = w
            GLib.idle_add(lambda: (self.apply(), False)[1])
        return True

    def _picked(self, _lb, row):
        if row is not None:
            self.stack.set_visible_child_name(self.keys[self.rows.index(row)])

    def _follow(self):
        name = self.stack.get_visible_child_name()
        if name in self.keys:
            row = self.rows[self.keys.index(name)]
            if self.list.get_selected_row() is not row:
                self.list.select_row(row)
