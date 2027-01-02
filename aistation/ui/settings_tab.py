"""Settings tab: updates, sleeping after work, work files in RAM, screenshots, who decides the rules, and Uninstall."""
import getpass
import shutil
import subprocess

from gi.repository import Adw, GLib, Gtk

from .. import command, ramdisk, roles, screenshots, uninstall, update
from ..node_api import NodeClient
from .common import bg, esc



def suspend_state():
    """'on' / 'off' / 'unknown', asked from this machine's daemon: polkit answers for the daemon's own process
    (the rule's folder is readable by root only, so the app can't look)."""
    try:
        v = NodeClient("127.0.0.1").power().get("can_suspend")
    except Exception:
        return "unknown"
    return {True: "on", False: "off"}.get(v, "unknown")


class SettingsTab:
    key, title, icon = "settings", "Settings", "emblem-system-symbolic"

    def __init__(self, win):
        self.win = win
        page = Adw.PreferencesPage()

        # updates
        up = Adw.PreferencesGroup(title="Updates",
                                  description="Every machine comes to the newest release on GitHub, through the hub, "
                                              "when it has no job to do. Your settings and data are never touched.")
        self.version_row = Adw.ActionRow(title="AIStation")
        check = Gtk.Button(label="Check now", valign=Gtk.Align.CENTER)
        check.connect("clicked", self._check_now)
        self.version_row.add_suffix(check)
        up.add(self.version_row)
        self.auto = Adw.SwitchRow(title="Install updates automatically",
                                  subtitle="When off, this machine stays on its version")
        self.auto.set_active(update.auto_on())
        self.auto.connect("notify::active", lambda r, _p: roles.set_setting("auto_update", r.get_active()))
        up.add(self.auto)
        page.add(up)

        # the tabs' sidebar (2027-01-01)
        nav = Adw.PreferencesGroup(title="Tabs", description="The tabs sit in a sidebar on the left. Its button at "
                                                             "the bottom hides it; the little tab at the left "
                                                             "edge brings it back.")
        self.nav_codes = ["auto", "full", "icons"]
        self.nav_row = Adw.ComboRow(title="Show", model=Gtk.StringList.new(
            ["Auto: names on a wide window, icons on a narrow one", "Always icons and names", "Always icons only"]))
        cur = roles.setting("nav", "auto")
        self.nav_row.set_selected(self.nav_codes.index(cur) if cur in self.nav_codes else 0)
        self.nav_row.connect("notify::selected", lambda r, _p: self._nav(self.nav_codes[r.get_selected()]))
        nav.add(self.nav_row)
        page.add(nav)

        # spellcheck (2027-01-01)
        sc = Adw.PreferencesGroup(title="Spellcheck",
                                  description="Red wavy lines under unknown words in the message box; right-click "
                                              "one for suggestions. Auto picks the language from what you type.")
        from aistation import spell as _spell
        self.spell_codes = ["auto"] + sorted(_spell.available())
        names = {"auto": "Auto (detected)", "en_US": "English (US)", "en_GB": "English (UK)", "de": "German",
                 "de_CH": "German (Switzerland)", "fr": "French", "es": "Spanish", "it": "Italian",
                 "pt": "Portuguese", "pt_BR": "Portuguese (Brazil)"}
        self.spell_row = Adw.ComboRow(title="Language",
                                      model=Gtk.StringList.new([names.get(c, c) for c in self.spell_codes]))
        cur = roles.setting("spell_lang", "auto")
        self.spell_row.set_selected(self.spell_codes.index(cur) if cur in self.spell_codes else 0)
        self.spell_row.connect("notify::selected", lambda r, _p: roles.set_setting(
            "spell_lang", self.spell_codes[r.get_selected()]))
        sc.add(self.spell_row)
        page.add(sc)

        # sleep after work
        sl = Adw.PreferencesGroup(title="Sleeping after work",
                                  description="A machine woken for work goes back to sleep this long after its last "
                                              "job, unless someone is using it.")
        self.rule_row = Adw.ActionRow(title="Permission to sleep")
        self.rule_btn = Gtk.Button(label="Set up", valign=Gtk.Align.CENTER)
        self.rule_btn.connect("clicked", self._rule_setup)
        self.rule_row.add_suffix(self.rule_btn)
        sl.add(self.rule_row)
        mins = roles.setting("sleep_after_work_minutes", 30)
        self.sleep = Adw.SpinRow.new_with_range(0, 24 * 60, 5)
        self.sleep.set_title("Minutes after the last job (0 = never)")
        self.sleep.set_value(mins if isinstance(mins, (int, float)) else 30)
        self.sleep.connect("notify::value", lambda r, _p: roles.set_setting("sleep_after_work_minutes",
                                                                           int(r.get_value())))
        sl.add(self.sleep)
        page.add(sl)

        # work files in RAM (2026-12-30): the commands are shown, never run by AIStation
        rd = Adw.PreferencesGroup(title="Work files in RAM",
                                  description="With /tmp in RAM, AI work files (test boxes, job temp files) never "
                                              "touch the SSD. Setting it up needs your own sudo: AIStation only shows "
                                              "the commands.")
        self.ram_row = Adw.ActionRow(title="/tmp")
        self.ram_btn = Gtk.Button(label="Show how…", valign=Gtk.Align.CENTER)
        self.ram_btn.connect("clicked", self._ram_show)
        self.ram_row.add_suffix(self.ram_btn)
        rd.add(self.ram_row)
        self.shots_row = Adw.ActionRow(title="Screenshots kept",
                                       subtitle="per project: .work/screenshots/ (100), runs/ (300), keep/ (50); the "
                                                "oldest are removed once a day")
        rd.add(self.shots_row)
        page.add(rd)

        # who decides
        rules = Adw.PreferencesGroup(title="The helpers' rules",
                                     description="Only the commander and the auditor change them (README: Teaching "
                                                 "your local AIs). Change: aistationd.py --commander / --auditor.")
        self.cmd_row = Adw.ActionRow(title="Commander")
        self.aud_row = Adw.ActionRow(title="Auditor")
        rules.add(self.cmd_row)
        rules.add(self.aud_row)
        page.add(rules)

        # uninstall
        un = Adw.PreferencesGroup(title="Uninstall",
                                  description="Removes AIStation from THIS machine. Your projects' files, and the base "
                                              "models you downloaded, are never touched.")
        self.parts = {}
        for p in uninstall.PARTS:
            row = Adw.SwitchRow(title=uninstall.LABELS[p])
            row.set_active(True)
            un.add(row)
            self.parts[p] = row
        go = Adw.ActionRow(title="Uninstall AIStation", subtitle="Asks once more before removing anything")
        btn = Gtk.Button(label="Uninstall…", valign=Gtk.Align.CENTER)
        btn.add_css_class("destructive-action")
        btn.connect("clicked", self._uninstall_ask)
        go.add_suffix(btn)
        un.add(go)
        page.add(un)

        self.widget = page
        self.refresh()
        GLib.timeout_add_seconds(10, self._tick)

    def _tick(self):
        if self.win.stack.get_visible_child_name() == self.key:
            self.refresh()
        return True

    def fill(self, gpu, cpu, use):
        """The window's refresh (every tab has one): the page re-reads its own settings."""
        self.refresh()

    def _nav(self, code):
        roles.set_setting("nav", code)
        sb = getattr(self.win, "sidebar", None)
        if sb:
            sb.apply()

    def refresh(self):
        s = update.status()
        dev = (update.ROOT / ".git").exists()
        sub = ("a developer's copy (git): updated with git, never automatically" if dev else
               s.get("note") or "not checked yet")
        if s.get("checked") and not dev:
            sub += f" (checked {s['checked']})"
        self.version_row.set_subtitle(esc(f"version {s['version']}: {sub}"))
        self.auto.set_sensitive(not dev)
        bg(suspend_state, self._show_rule, lambda e: self._show_rule("unknown"))
        bg(self._ram_read, self._ram_fill, lambda e: self.ram_row.set_subtitle(esc(f"can't tell: {e}")))
        self.cmd_row.set_subtitle(esc(command.name() or "none yet (the first profile with a PIN)"))
        self.aud_row.set_subtitle(esc(command.auditor()))

    def _show_rule(self, st):
        self.rule_row.set_subtitle({"on": "set up: this machine can go back to sleep by itself",
                                    "off": "not set up: a machine woken for work stays awake",
                                    "unknown": "can't tell (is aistationd running?)"}[st])
        self.rule_btn.set_visible(st != "on")

    # ---------- work files in RAM, screenshots ----------
    @staticmethod
    def _ram_read():
        st = ramdisk.read_status()
        try:
            fstab = open("/etc/fstab", encoding="utf-8").read()
        except OSError:
            fstab = ""
        from .. import kit
        counts = {}
        for pr in kit.projects_here():
            c = screenshots.count(pr)
            if any(c.values()):
                counts[pr.name] = c
        return st, (None if st["in_ram"] else ramdisk.plan(st["ram_gib"], fstab)), counts

    def _ram_fill(self, got):
        st, self._ram_plan, counts = got
        self.ram_row.set_subtitle(esc(st["say"]))
        self.ram_btn.set_visible(self._ram_plan is not None)
        self.shots_row.set_subtitle(esc("; ".join(
            f"{name}: " + ", ".join(f"{k} {n}" for k, n in c.items()) for name, c in counts.items())
            or "none yet in this machine's projects"))

    def _ram_show(self, *_):
        pl = getattr(self, "_ram_plan", None)
        if not pl:
            return
        if not pl["ok"]:
            d = Adw.AlertDialog(heading="/tmp can't go into RAM this way", body=pl["reason"])
            d.add_response("ok", "OK")
            d.present(self.win)
            return
        text = "\n".join(pl["commands"])
        body = (pl["say"] + ".\n\nIn a terminal, as yourself:\n\n" + text + "\n\n" + pl["after"] +
                "\n\nTo undo:\n" + "\n".join(pl["undo"]))
        d = Adw.AlertDialog(heading="Put /tmp in RAM", body=body)
        d.add_response("close", "Close")
        d.add_response("copy", "Copy the commands")
        d.set_default_response("copy")
        d.set_close_response("close")
        d.connect("response", lambda _d, r: r == "copy" and (self.win.get_clipboard().set(text),
                                                            self.win.toast("Copied: paste them into a terminal")))
        d.present(self.win)

    # ---------- updates ----------
    def _check_now(self, *_):
        before = update.status().get("at")
        self.version_row.set_subtitle("asking the hub…")

        def work():
            NodeClient("127.0.0.1").update_now()
            import time
            for _ in range(120):
                time.sleep(1)
                if update.status().get("at") != before:
                    break
        bg(work, lambda _r: self.refresh(),
           lambda e: (self.refresh(), self.win.toast(f"This machine's aistationd didn't answer: {e}")))

    # ---------- sleep permission ----------
    def _rule_setup(self, *_):
        if not shutil.which("pkexec"):
            self.win.toast(f"Run: sudo {update.ROOT}/setup/power-polkit.sh on {getpass.getuser()}")
            return
        script = str(update.ROOT / "setup" / "power-polkit.sh")

        def work():
            r = subprocess.run(["pkexec", script, "on", getpass.getuser()], capture_output=True, text=True,
                               timeout=300)
            if r.returncode:
                raise RuntimeError((r.stderr or r.stdout).strip() or "cancelled")
            return r.stdout.strip()
        bg(work, lambda out: (self.refresh(), self.win.toast(out)),
           lambda e: self.win.toast(f"Not set up: {e}"))

    # ---------- uninstall ----------
    def _uninstall_ask(self, *_):
        chosen = [p for p, row in self.parts.items() if row.get_active()]
        if not chosen:
            self.win.toast("Choose what to remove first")
            return
        d = Adw.AlertDialog(heading="Uninstall AIStation from this machine?",
                            body="This removes:\n• " + "\n• ".join(uninstall.LABELS[p] for p in chosen) +
                                 "\n\nYour projects' files are not touched. This can't be undone.")
        d.add_response("cancel", "Cancel")
        d.add_response("go", "Uninstall")
        d.set_response_appearance("go", Adw.ResponseAppearance.DESTRUCTIVE)
        d.set_default_response("cancel")
        d.set_close_response("cancel")
        d.connect("response", lambda _d, r: r == "go" and self._uninstall(chosen))
        d.present(self.win)

    def _uninstall(self, chosen):
        lines = []
        bg(lambda: uninstall.run(chosen, lines.append), lambda note: self._uninstalled(chosen, lines),
           lambda e: self.win.toast(f"Uninstall stopped: {e}"))

    def _uninstalled(self, chosen, lines):
        d = Adw.AlertDialog(heading="AIStation uninstalled" if "daemon" in chosen else "Done",
                            body="\n".join(lines[-12:]))
        d.add_response("ok", "Close AIStation" if "state" in chosen or "daemon" in chosen else "OK")
        if "state" in chosen or "daemon" in chosen:
            d.connect("response", lambda *_: self.win.get_application().quit())
        d.present(self.win)
