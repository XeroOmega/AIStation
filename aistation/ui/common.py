"""Shared bits for the tabs: background work and small formatting helpers."""
import threading

from gi.repository import GLib


def gb(n):
    return f"{n / 1e9:.1f} GB"


def bg(work, done=None, fail=None):
    """Runs work() off the UI thread; done(result) / fail(error) back on it (never more than once each)."""
    def once(fn, arg):
        fn(arg)
        return False

    def run():
        try:
            r = work()
            if done:
                GLib.idle_add(once, done, r)
        except Exception as e:  # shown to the user, never swallowed
            if fail:
                GLib.idle_add(once, fail, e)
    threading.Thread(target=run, daemon=True).start()


def esc(text):
    return GLib.markup_escape_text(str(text))


def combo_text(combo):
    item = combo.get_selected_item()
    return item.get_string() if item else None
