#!/usr/bin/env python3
"""Read-only check of AIStation's OpenCode client against the REAL OpenCode service on this machine.

  python3 ~/dev/AIStation/tests/check_opencode.py

Prints only counts and event type names: no session titles, messages, prompts or paths. Changes nothing.
"""
import collections
import os
import sys
import threading
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from aistation import opencode_api as oc  # noqa: E402


def main():
    try:
        c = oc.OpenCode()
    except oc.OpenCodeError as e:
        print("FAIL:", e)
        return 1
    print("cli:", "found (" + ("Rune's folder" if "rune-opencode" in c.cli else "PATH") + ")")
    ok = True
    for name, fn in (("info", lambda: "version " + c.info().get("version", "?")),
                     ("sessions", lambda: f"{len(c.sessions())} listed"),
                     ("active", lambda: f"{len(c.active())} working")):
        try:
            print(f"{name}: {fn()}")
        except Exception as e:
            ok = False
            print(f"{name}: FAIL {type(e).__name__}: {e}")
    try:
        raw = c.call("get", "/api/session", params={"limit": 5, "order": "desc"})
        n = len((raw or {}).get("data", []))
        print(f"server obeys ?limit=5: {'yes' if n <= 5 else 'NO'} ({n} returned; AIStation trims and sorts anyway)")
    except Exception as e:
        print(f"limit check: FAIL {type(e).__name__}: {e}")
    try:
        ss = c.sessions(limit=1)
        if ss:
            sid = ss[0]["id"]
            msgs = c.messages(sid, limit=10)
            kinds = collections.Counter(m.get("type") for m in msgs)
            readable = sum(len(oc.message_lines(m)) for m in msgs)
            print(f"messages of the newest session: {len(msgs)} ({dict(kinds)}), {readable} readable lines")
            print(f"waiting approvals there: {len(c.pending(sid))}, questions: {len(c.forms(sid))}")
    except Exception as e:
        ok = False
        print(f"messages: FAIL {type(e).__name__}: {e}")

    seen, shown, ended = collections.Counter(), collections.Counter(), threading.Event()

    def on_event(ev):
        seen[ev.get("type", "?")] += 1
        r = oc.describe(ev)
        if r:
            shown[r[1]] += 1
    stop = c.events(on_event, lambda why: ended.set())
    time.sleep(6)
    stop()
    ended.wait(5)
    print(f"live feed, 6 s: {sum(seen.values())} events parsed; types: {dict(seen.most_common(8))}")
    print(f"  of which the feed shows: {dict(shown)}")
    if not seen:
        print("  (nothing arrived: fine if no session was working; type something in OpenCode and run again)")
    print("RESULT:", "ok" if ok else "some checks failed")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
