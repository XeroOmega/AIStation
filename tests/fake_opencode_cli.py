#!/usr/bin/env python3
"""A stand-in for `opencode-cli api ...` in the tests. State lives in $FAKE_OC_STATE (JSON); calls are appended to it.

  opencode-cli api get /api/event      prints $FAKE_OC_STATE's "events" as SSE (data: lines), then exits
  opencode-cli api <method> <path> [--param k=v]... [--data JSON]
"""
import fcntl
import json
import os
import sys
import urllib.parse


def main():
    a = sys.argv[1:]
    if a[:1] != ["api"] or len(a) < 3:
        print("usage: opencode-cli api <method> <path>", file=sys.stderr)
        return 2
    method, path = a[1].upper(), a[2]
    params, body, i = {}, None, 3
    while i < len(a):
        if a[i] == "--param":
            k, v = a[i + 1].split("=", 1)
            params[k] = v
            i += 2
        elif a[i] == "--data":
            body = json.loads(a[i + 1])
            i += 2
        else:
            i += 1
    if "?" in path:                                   # options in the URL, as the real CLI needs them
        path, query = path.split("?", 1)
        params.update({k: v[-1] for k, v in urllib.parse.parse_qs(query).items()})
    sp = os.environ["FAKE_OC_STATE"]
    with open(sp + ".lock", "w") as lock:            # several fakes run at once (feed + calls): one at a time
        fcntl.flock(lock, fcntl.LOCK_EX)
        with open(sp) as f:
            st = json.load(f)
        st.setdefault("calls", []).append([method, path, params, body])
        tmp = sp + ".tmp"
        with open(tmp, "w") as f:
            json.dump(st, f)
        os.replace(tmp, sp)

    if st.get("login_fails"):
        print("Error: 401 Unauthorized", file=sys.stderr)
        return 1
    if method == "GET" and path == "/api/event":
        for ev in st.get("events", []):
            print("id: 1")
            print("event: message")
            print("data: " + json.dumps(ev))
            print()
            sys.stdout.flush()
        return 0
    key = f"{method} {path}"
    if key in st.get("replies", {}):
        out = st["replies"][key]
        if out is not None:
            print(json.dumps(out))
        return 0
    print(f"Error: 404 {key}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
