"""Headless smoke test of the window (run under Xvfb; not part of the unit tests):

  xvfb-run -a python3 tests/smoke_ui.py      or:  Xvfb :99 & DISPLAY=:99 python3 tests/smoke_ui.py

Builds every tab, lets refreshes run, opens a local shell terminal, types into it, closes it, and fails if any
Python exception happened anywhere (also inside GTK callbacks). Writes nothing.
"""
import os
import sys
import traceback

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Vte", "3.91")
from gi.repository import Adw, GLib, Vte  # noqa: E402

import json  # noqa: E402
import pathlib  # noqa: E402
import tempfile  # noqa: E402
import threading  # noqa: E402

import functools  # noqa: E402

import socket  # noqa: E402

from aistation import daemon, hub, jobs, lan, nodes, profiles, roles, team  # noqa: E402
from aistation.ui import window  # noqa: E402
from tests.fake_ollama import FakeOllama  # noqa: E402

errors = []
sys.excepthook = lambda *e: errors.append("".join(traceback.format_exception(*e)))


def fake_lan():
    """A live node (in-process daemon + two fake Ollamas) and a sleeping one, in a temporary node list and log."""
    tmp = pathlib.Path(tempfile.mkdtemp())
    nodes.FILE, team.LOG, roles.CONFIG = tmp / "nodes.json", tmp / "actions.log", tmp / "config.json"
    roles.CONFIG.write_text(json.dumps({"hub": "", "ask_folder": str(tmp / "ask"),       # no hub: direct mode
                                        "last_profile": "tester"}))
    profiles.DIR = tmp / "profiles"
    profiles.add("Tester", "smokebox")
    profiles.add_project("tester", "smoke-project", socket.gethostname(), str(tmp))
    hub.Router = functools.partial(hub.Router, store=tmp / "hub", floor_gb=0, poll=0.2)
    gpu, cpu = FakeOllama(), FakeOllama()
    gpu.models["helper-gemma4:latest"] = {"size": 1, "parameters": "num_ctx 65536"}
    j = jobs.Jobs(lambda s: [], base=tmp / "jobs", poll=0.1)
    srv = daemon.make_server("127.0.0.1", 0, lan.load_secret(), daemon.Node(gpu.url, cpu.url, jobs=j))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    nodes.FILE.write_text(json.dumps([
        {"name": "live", "host": "127.0.0.1", "port": srv.server_address[1], "mac": ""},
        {"name": "asleep", "host": "127.0.0.2", "port": 1, "mac": "02:00:00:00:00:30",
         "models": ["helper-gemma4:latest"], "slots": ["gpu", "cpu"]}]))
    return gpu


SID = "ses_smoke"


def fake_opencode():
    """A fake opencode-cli (tests/fake_opencode_cli.py) with one session, one waiting approval and a live event."""
    tmp = pathlib.Path(tempfile.mkdtemp())
    cli = tmp / "opencode-cli"
    here = pathlib.Path(__file__).resolve().parent
    cli.write_text(f"#!/bin/sh\nexec {sys.executable} {here / 'fake_opencode_cli.py'} \"$@\"\n")
    cli.chmod(0o755)
    st = tmp / "state.json"
    perm = {"id": "per_1", "sessionID": SID, "action": "bash", "resources": ["make test"]}
    st.write_text(json.dumps({
        "replies": {
            "GET /api/session": {"data": [{"id": SID, "title": "Smoke session",
                                           "location": {"directory": "/home/x/dev/AIStation"}}]},
            "GET /api/session/active": {"data": {}},
            f"GET /api/session/{SID}/message": {"data": [
                {"type": "assistant", "content": [{"type": "text", "text": "history-answer"}]},
                {"type": "user", "text": "history-question"}]},
            f"GET /api/session/{SID}/permission": {"data": [perm]},
            f"GET /api/session/{SID}/form": {"data": []},
            f"POST /api/session/{SID}/permission/per_1/reply": None,
            f"POST /api/session/{SID}/prompt": {"data": {"id": "msg_1"}}},
        "events": [{"type": "session.text.delta", "data": {"sessionID": SID, "delta": "live-delta"}},
                   {"type": "permission.asked", "data": perm}]}))
    os.environ["AISTATION_OPENCODE_CLI"] = str(cli)
    os.environ["FAKE_OC_STATE"] = str(st)
    return st


def main():
    app = Adw.Application(application_id="dev.xero.AIStation.Smoke")
    state = {"gpu": fake_lan(), "oc": fake_opencode()}

    def step(n):
        w = state["win"]
        try:
            if n == 1:
                w.error = lambda e: errors.append(f"the window reported an error: {e}")   # toasts were unseen
                w._fill(([], [], [], {}, None))               # every tab's fill(), as the window's refresh does
                for t in w.tabs:                                  # show every tab once
                    w.stack.set_visible_child_name(t.key)
                from aistation import update as _upd
                real_iv, _upd.installed_version = _upd.installed_version, lambda: "99.0.0"
                w._check_updated()                                # a release installed while the app ran
                _upd.installed_version = real_iv
                if not (w.updated.get_revealed() and "99.0.0" in w.updated.get_title()):
                    errors.append("the 'restart to use the update' banner didn't show")
                w.updated.set_revealed(False)
                for opener, title in ((w.pick_profile, "Who's using AIStation?"), (w.add_person, "Add a person")):
                    opener()                                      # the profile dialogs build and open
                    dlg = w.get_visible_dialog()
                    if dlg is None or dlg.get_heading() != title:
                        errors.append(f"the {title!r} dialog didn't open")
                    if dlg is not None:
                        dlg.force_close()
            elif n == 2:
                term = next(t for t in w.tabs if t.key == "terminal")
                w.stack.set_visible_child_name("terminal")      # as when typing in it (a hidden VTE is put off)
                if hasattr(term, "view"):
                    term.new_shell()
                    state["term"] = term
            elif n == 3 and "term" in state:
                page = state["term"].view.get_selected_page()
                state["vte"] = vte = page.get_child().get_child()
                vte.feed_child(b"echo smoke-$((40+2)); exit\r")       # \r: what the Enter key sends
            elif n == 5 and "term" in state:
                vte = state["vte"]
                text = vte.get_text_format(Vte.Format.TEXT) or ""
                tries = state.setdefault("tries5", 0)
                if ("smoke-42" not in text or not vte._done) and tries < 10:   # a slow shell: wait up to 5 s
                    state["tries5"] = tries + 1
                    GLib.timeout_add(500, step, n)
                    return False
                if "smoke-42" not in text:
                    errors.append(f"the shell didn't run the command; terminal shows: {text[-300:]!r}")
                if not vte._done:
                    errors.append("the shell didn't exit")
                view = state["term"].view
                if view.get_n_pages():
                    view.close_page(view.get_selected_page())
            elif n == 6:
                nt = next(t for t in w.tabs if t.key == "nodes")
                titles = [g.get_title() for g in nt.groups]
                state["titles"] = titles
                for want in ("this machine", "live", "asleep"):
                    if not any(t.startswith(want) for t in titles):
                        errors.append(f"Nodes tab has no group for {want!r}: {titles}")
                live = next(g for g in nt.groups if g.get_title().startswith("live"))
                combo = _find(live, Adw.ComboRow)
                if combo is None:
                    errors.append("the live node has no 'Load a model' row")
                else:
                    nt._load(nodes.load()[0], "gpu", combo)          # the same call the 'on GPU' button makes
                rows = _titles(live, Adw.ActionRow)
                if "SSH" not in rows:
                    errors.append(f"the live node has no SSH row: {rows}")
                here = next(g for g in nt.groups if g.get_title().startswith("this machine"))
                if not any(t == "SSH from my other PCs" for t in _titles(here, Adw.ActionRow)) and \
                        "aistationd isn't running" not in (here.get_description() or ""):
                    errors.append("this machine has no 'SSH from my other PCs' row")
                asleep = next(g for g in nt.groups if g.get_title().startswith("asleep"))
                if "Wake" not in asleep.get_description() and "wake" not in asleep.get_description():
                    errors.append(f"the asleep node doesn't offer waking: {asleep.get_description()!r}")
            elif n == 8:
                if "helper-gemma4:latest" not in state["gpu"].loaded:
                    errors.append("Load from the Nodes tab didn't reach the node's Ollama")
                w.stack.set_visible_child_name("opencode")          # starts the OpenCode tab
            elif n == 12:
                ot = next(t for t in w.tabs if t.key == "opencode")
                state["ot"] = ot
                buf = ot.feed.get_buffer()
                text = buf.get_text(buf.get_start_iter(), buf.get_end_iter(), False)
                state["feed"] = text
                for want in ("history-question", "history-answer"):
                    if want not in text:
                        errors.append(f"OpenCode feed lacks {want!r}: {text[:300]!r}")
                if ot.sid != SID:
                    errors.append(f"OpenCode tab didn't pick the session (sid={ot.sid}, state={ot.state.get_text()!r})")
                if "per_1" not in ot.asks or not ot.asks_group.get_visible():
                    errors.append(f"the waiting approval isn't shown: {list(ot.asks)}")
                else:
                    ot._answer_permission(ot.asks["per_1"][1], "once")
                ot.prompt.get_buffer().set_text("smoke prompt")
                ot._add_files([__file__])                                   # as a drop does
                if not ot.files_row.get_visible():
                    errors.append("the attached file isn't shown")
                ot._send()
            elif n == 15:
                calls = json.loads(state["oc"].read_text()).get("calls", [])
                posts = {(c[1], json.dumps(c[3], sort_keys=True)) for c in calls if c[0] == "POST"}
                want = {(f"/api/session/{SID}/permission/per_1/reply", '{"decision": "once"}'),
                        (f"/api/session/{SID}/prompt", json.dumps({"files": [{"name": pathlib.Path(__file__).name,
                         "uri": pathlib.Path(__file__).resolve().as_uri()}], "text": "smoke prompt"}, sort_keys=True))}
                done = want <= posts and any(c[1] == "/api/event" for c in calls) and "live-delta" in _feed(state["ot"])
                tries = state.setdefault("tries15", 0)
                if not done and tries < 16:          # replies are async; the fake feed reconnects every 5 s
                    state["tries15"] = tries + 1
                    GLib.timeout_add(500, step, n)
                    return False
                for w_ in want - posts:
                    errors.append(f"not sent: {w_}")
                if not any(c[1] == "/api/event" for c in calls):
                    errors.append("the live feed never started")
                if "live-delta" not in _feed(state["ot"]):
                    errors.append("the live event didn't reach the feed")
                ot = state["ot"]                          # mdview (2027-01-01): a streamed reply is formatted at its end
                ot.in_text = False
                buf = ot.feed.get_buffer()
                ot._append("\n", "ai"); buf.move_mark(ot.text_mark, buf.get_end_iter()); ot.in_text = True
                ot._append("The release:\n```sh\ngit push\n```\n**Stop:** `touch STOP`", "ai")
                ot._end_text()
                tail = _feed(ot)[-60:]
                if "```" in tail or "**" in tail:
                    errors.append(f"markdown left raw in the feed: {tail!r}")
                it = buf.get_end_iter(); it.backward_chars(3)
                if "icode" not in [t.props.name for t in it.get_tags()]:
                    errors.append("the inline code has no icode tag")
                table = ot.feed.get_buffer().get_tag_table()        # the view switches change the styles
                ot.view_checks["feed_tools"].set_active(False)
                ot.view_checks["feed_compact"].set_active(True)
                if not table.lookup("tool").props.invisible or table.lookup("ai").props.pixels_above_lines != 1:
                    errors.append("the view switches don't change the feed")
                ot.view_checks["feed_tools"].set_active(True)
                ot.view_checks["feed_compact"].set_active(False)
                if table.lookup("tool").props.invisible:
                    errors.append("tool calls don't come back")
                ot._append_md("Lists and a table:\n- a long bullet " + "that wraps onto the next line " * 6 +
                              "\n  - a nested one\n1. first\n\n| Card | Tests |\n|---|---|\n| cardcheck | 10 |\n"
                              "| mdlines | 13 |\nafter the table\n")
                buf_ = ot.feed.get_buffer()
                txt_ = buf_.get_text(buf_.get_start_iter(), buf_.get_end_iter(), False)
                if "cardcheck  │  10" not in txt_ or "|---|" in txt_:
                    errors.append("the table isn't shown in columns")
                if not ot.hangs:
                    errors.append("the list lines got no hanging indent")
                sb = w.sidebar                                      # the tabs' sidebar
                sb.rows[w.tabs.index(w.tabs_by_key("jobs"))].activate()
                if len(sb.rows) != len(w.tabs):
                    errors.append("the sidebar doesn't list every tab")
                sb.set_hidden(True)
                if sb.column.get_visible() or not sb.tab.get_visible():
                    errors.append("hiding the sidebar doesn't leave only the little tab")
                sb.set_hidden(False)
                if not sb.column.get_visible():
                    errors.append("the little tab doesn't bring the sidebar back")
                w.stack.set_visible_child_name("opencode")
                if sb.list.get_selected_row() is not sb.rows[w.tabs.index(w.tabs_by_key("opencode"))]:
                    errors.append("the sidebar doesn't follow the shown tab")
                shot = os.environ.get("SMOKE_SHOT")             # a picture of the feed, for a look by eye
                if shot:
                    ot._append_md("- a long bullet " + "that wraps onto the next line " * 8 + "\n  - nested\n"
                                  "| Card | Tests |\n|---|---|\n| cardcheck | 10 |\n| mdlines | 13 |\n")
                    ot._append_md("\nSome text with a **bold** word and `inline code`. Run this:\n"
                                  "```sh\ncd ~/dev/AIStation\ngit status --short\n```\nAnd then the rest.\n")
                    import time as _t
                    ctx, until = GLib.MainContext.default(), _t.time() + 1.5
                    while _t.time() < until:                   # let it lay out and draw
                        ctx.iteration(False)
                    ot.col_width, ot._last_w = 500, None            # a narrow column: margins show
                    for i in range(60):                              # a long conversation to scroll
                        ot._append_you(f"question {i}")
                        ot._append("\n", "ai")
                        ot._append_md(f"Answer {i} with `code` and a list:\n- one\n- two\n```py\nx = {i}\n```\n")
                        ot._append_tool(f"▸ shell: ls {i}", f"command: ls {i}\n──\nout")
                    for n_ in range(1, ot.tool_n + 1, 7):            # some tool details open
                        tb = ot.feed.get_buffer().get_tag_table().lookup(f"tb{n_}")
                        if tb is not None:
                            tb.props.invisible = False
                    adj = ot.feed.get_parent().get_vadjustment() if hasattr(ot.feed.get_parent(), "get_vadjustment") else None
                    for k, frac in enumerate((0.0, 0.35, 0.7, 1.0)):
                        until = _t.time() + 0.8
                        while _t.time() < until:
                            ctx.iteration(False)
                        if adj:
                            adj.set_value(adj.get_lower() + frac * (adj.get_upper() - adj.get_page_size() - adj.get_lower()))
                        until = _t.time() + 0.8
                        while _t.time() < until:
                            ctx.iteration(False)
                        _snap(ot.feed.get_parent(), shot.replace(".png", f"-{k}.png"))
                    for look_ in ("full", "icons", "hidden"):                   # the sidebar's three looks
                        roles.set_setting("nav", "icons" if look_ == "icons" else "full")
                        w.sidebar.set_hidden(look_ == "hidden")
                        until = _t.time() + 0.8
                        while _t.time() < until:
                            ctx.iteration(False)
                        _snap(w.faces, shot.replace(".png", f"-nav-{look_}.png"))
                    w.sidebar.set_hidden(False)
                if not ot.feed.get_buffer().get_char_count() or not any(
                        type(c).__name__ == "Button" and c.get_label() == "Copy" for c in _children(ot.feed)):
                    errors.append("no Copy button on the code block")
                from aistation import spell as _sp                 # spellcheck (2027-01-01)
                from aistation.ui import spellbox as _sb
                if _sp.available().get("en_US"):
                    _sb._spellers["en_US"] = _sp.Speller("en_US")
                    pb = ot.prompt.get_buffer()
                    pb.set_text("teh wrod is here")
                    ot.spell.recheck()
                    it0 = pb.get_start_iter()
                    if not it0.has_tag(ot.spell.tag):
                        errors.append("spellcheck: 'teh' isn't underlined")
                    it1 = pb.get_iter_at_offset(10)
                    if it1.has_tag(ot.spell.tag):
                        errors.append("spellcheck: 'is' is underlined")
                    pb.set_text("")
                from aistation.ui import opencode_tab as _ot         # the centred column (2027-01-01)
                for w_, c_, want in ((1400, 900, 250), (800, 900, 8), (3000, _ot.COL_MAX, 8), (920, 900, 10)):
                    if _ot.side_margin(w_, c_) != want:
                        errors.append(f"side_margin({w_}, {c_}) = {_ot.side_margin(w_, c_)}, not {want}")
                ot._append_tool("▸ shell: ls", "command: ls\n──\nout")
                body = buf.get_tag_table().lookup(f"tb{ot.tool_n}")
                if body is None or not body.props.invisible:
                    errors.append("the tool details aren't hidden at first")
            elif n == 16:
                w.set_face("simple")
                sp = w.simple
                for where in ("left", "off", "right"):            # the session pane (2027-01-01)
                    sp.place(where)
                    kids = [sp.paned.get_start_child(), sp.paned.get_end_child()]
                    want = {"left": [sp.pane.widget, sp.page], "off": [sp.page, None],
                            "right": [sp.page, sp.pane.widget]}[where]
                    if kids != want:
                        errors.append(f"session pane '{where}': wrong layout")
                sp.pane.reload()
                sp.entry.set_text("clean my audiobook take")
                if [r.get_title() for r in sp.input_rows] != ["Audio file"]:
                    errors.append(f"a take didn't ask for its audio file: {[r.get_title() for r in sp.input_rows]}")
                sp.entry.set_text("test the system please")
                if sp.input_rows:
                    errors.append("the file row stayed for a selftest")
                if "selftest" not in (sp.send_row.get_subtitle() or ""):
                    errors.append(f"the Ask box didn't guess selftest: {sp.send_row.get_subtitle()!r}")
                sp._send()
            elif n == 17:
                sp = w.simple
                tries = state.setdefault("tries17", 0)
                if sp.busy and tries < 40:
                    state["tries17"] = tries + 1
                    GLib.timeout_add(500, step, n)
                    return False
                if sp.send_row.get_title() != "Done":
                    errors.append(f"Ask didn't finish: {sp.send_row.get_title()!r} {sp.send_row.get_subtitle()!r}")
                got = [r.get_title() for g, r in sp.listed if g is sp.results]
                if not any(t.startswith("selftest-") for t in got):
                    errors.append(f"the result isn't under Recent results: {got}")
                state["asked"] = got
                if w.who.get_label() != "Tester":
                    errors.append(f"the last profile wasn't loaded: {w.who.get_label()!r}")
                projs = [r.get_title() for g, r in sp.listed if g is sp.projects]
                if "smoke-project" not in projs:
                    errors.append(f"the profile's project isn't listed: {projs}")
                done_jobs = hub.Router().list()
                if not done_jobs or (done_jobs[0].get("dest") or {}).get("profile") != "Tester":
                    errors.append(f"the request doesn't say who it's for: {done_jobs[:1]}")
            elif n == 18:
                w.set_face("full")
                if roles.setting("face") != "full":
                    errors.append(f"the face wasn't remembered: {roles.setting('face')!r}")
                w.stack.set_visible_child_name("jobs")
            elif n == 19:
                w.close()
                app.quit()
                return False
        except Exception:
            errors.append(traceback.format_exc())
            app.quit()
            return False
        GLib.timeout_add(700, step, n + 1)
        return False

    def activate(a):
        state["win"] = window.Window(a)
        if os.environ.get("SMOKE_SHOT"):                       # pictures: as wide as a real screen
            state["win"].set_default_size(1900, 900)
        state["win"].present()
        GLib.timeout_add(1500, step, 1)
    app.connect("activate", activate)
    app.run([])
    if errors:
        print("SMOKE FAILED:\n" + "\n".join(errors))
        return 1
    tabs = ", ".join(t.title for t in state["win"].tabs)
    print(f"smoke ok: built {tabs}; shell ran a command, exited, closed; Nodes showed {state.get('titles')}; "
          f"Load reached the node; OpenCode showed history + live feed, answered an approval, sent a prompt; "
          f"Simple page asked a selftest (direct mode) and listed {state.get('asked')}; face swap remembered; "
          f"no exceptions")
    return 0


def _snap(widget, path):
    from gi.repository import Gtk as _G
    pt = _G.WidgetPaintable.new(widget)
    w, h = widget.get_width(), widget.get_height()
    snap = _G.Snapshot()
    pt.snapshot(snap, w, h)
    node = snap.to_node()
    if node is None:
        print("snap: nothing drawn")
        return False
    tex = widget.get_native().get_renderer().render_texture(node, None)
    tex.save_to_png(path)
    print(f"snap: {path} {w}x{h}")
    return True


def _children(w):
    c = w.get_first_child()
    while c is not None:
        yield c
        yield from _children(c)
        c = c.get_next_sibling()


def _feed(tab):
    buf = tab.feed.get_buffer()
    return buf.get_text(buf.get_start_iter(), buf.get_end_iter(), False)


def _titles(widget, cls, out=None):
    """Titles of every `cls` descendant of `widget`."""
    out = [] if out is None else out
    child = widget.get_first_child()
    while child is not None:
        if isinstance(child, cls):
            out.append(child.get_title())
        _titles(child, cls, out)
        child = child.get_next_sibling()
    return out


def _find(widget, cls):
    """The first descendant of `widget` that is a `cls`."""
    child = widget.get_first_child()
    while child is not None:
        if isinstance(child, cls):
            return child
        found = _find(child, cls)
        if found is not None:
            return found
        child = child.get_next_sibling()
    return None


if __name__ == "__main__":
    sys.exit(main())
