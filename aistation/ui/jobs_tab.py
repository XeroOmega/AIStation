"""Jobs tab (M11): every request on the hub (or this machine's own jobs when the hub is off): state, machine,
progress, the reason in plain words; Cancel; Get (save a finished result into the Ask folder)."""
import pathlib

from gi.repository import Adw, GLib, Gtk

from .. import lan, request
from ..node_api import NodeClient, NodeError
from .common import bg, esc

FINAL = ("done", "failed", "cancelled", "lost")


def fetch():
    """(source text, client, jobs, file endpoint) from the hub, else from this machine's daemon."""
    host = request.hub_host()
    if host:
        cl = NodeClient(host, lan.PORT)
        if cl.ping(timeout=2):
            return f"the hub ({host})", cl, cl.hub_jobs(30)["jobs"], "/v1/hub/file"
    cl = NodeClient("127.0.0.1", lan.PORT)
    return "this machine (the hub doesn't answer)", cl, cl.jobs(30)["jobs"], "/v1/jobs/file"


class JobsTab:
    key, title, icon = "jobs", "Jobs", "view-list-bullet-symbolic"

    def __init__(self, win):
        self.win = win
        self.page = Adw.PreferencesPage()
        self.group = Adw.PreferencesGroup(title="Jobs", description="Loading ...")
        self.page.add(self.group)
        self.rows = []
        self.client = None
        self.widget = self.page
        GLib.timeout_add_seconds(5, self._tick)

    def _tick(self):
        if self.win.stack.get_visible_child_name() == self.key and self.win.face == "full":
            self.reload()
        return True

    def fill(self, gpu, cpu, use):
        self.reload()

    def reload(self):
        bg(fetch, self._show, lambda e: self.group.set_description(esc(f"Jobs can't be listed: {e}")))

    def _show(self, r):
        src, self.client, jobs, self.endpoint = r
        for row in self.rows:
            self.group.remove(row)
        self.rows = []
        self.group.set_description(esc(f"From {src}. Newest first; results are kept 7 days."))
        if not jobs:
            row = Adw.ActionRow(title="No jobs yet", subtitle="Ask for one on the Simple page or with --ask")
            self.group.add(row)
            self.rows.append(row)
        for j in jobs:
            where = (j.get("node") or {}).get("name") if isinstance(j.get("node"), dict) else None
            title = f"{j['type']}  ·  {j['state']}" + (f" {j.get('progress', 0)}%" if j["state"] == "running" else "")
            who = (j.get("dest") or {}).get("profile")
            sub = " · ".join(x for x in (who and f"for {who}", where and f"on {where}", j.get("reason"),
                                         j.get("created")) if x)
            row = Adw.ActionRow(title=esc(title), subtitle=esc(sub))
            if j["state"] not in FINAL:
                b = Gtk.Button(label="Cancel", valign=Gtk.Align.CENTER)
                b.connect("clicked", self._cancel, j["id"])
                row.add_suffix(b)
            elif j["state"] == "done" and j.get("outputs"):
                b = Gtk.Button(label="Get", valign=Gtk.Align.CENTER, tooltip_text="Save into the Ask folder")
                b.connect("clicked", self._get, j)
                row.add_suffix(b)
            self.group.add(row)
            self.rows.append(row)

    def _cancel(self, _b, jid):
        cl, hubbed = self.client, self.endpoint == "/v1/hub/file"
        bg(lambda: cl.hub_cancel(jid) if hubbed else cl.cancel(jid),
           lambda _r: (self.win.toast("Cancelled"), self.reload()), self.win.error)

    def _get(self, _b, job):
        folder = pathlib.Path(self.win.ask_folder()) / request.OUT_DIR
        cl, ep = self.client, self.endpoint

        def work():
            return [str(cl.download(job["id"], o, folder, endpoint=ep)) for o in job["outputs"]]
        bg(work, lambda paths: self.win.toast("Saved " + ", ".join(paths)),
           lambda e: self.win.error(e if isinstance(e, NodeError) else f"couldn't save: {e}"))
