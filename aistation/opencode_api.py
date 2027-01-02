"""Talks to the OpenCode background service through its own CLI (`opencode-cli api ...`).

The CLI finds the running service and logs in by itself (the service refuses requests without a login: 401), so
AIStation never sees or stores a token. One long-running `opencode-cli api get /api/event` gives the live feed;
everything else is a one-off call. On a LAN peer the same CLI runs over ssh (key login, BatchMode).

Note: /usr/bin/opencode is Rune's desktop app, not this CLI; the CLI lives in ~/.local/share/rune-opencode*/cli/.
"""
import pathlib
import glob
import json
import os
import shlex
import shutil
import subprocess
import threading
import urllib.parse

from . import lan, terminals

CLI_GLOBS = ["~/.local/share/rune-opencode.stable/cli/*/opencode-cli", "~/.local/share/rune-opencode*/cli/*/opencode-cli"]


def find_cli():
    """Path to opencode-cli on this machine, or None. $AISTATION_OPENCODE_CLI wins, then PATH, then Rune's folder."""
    env = os.environ.get("AISTATION_OPENCODE_CLI")
    if env and os.access(env, os.X_OK):
        return env
    p = shutil.which("opencode-cli")
    if p:
        return p
    for g in CLI_GLOBS:
        found = [f for f in glob.glob(os.path.expanduser(g)) if os.access(f, os.X_OK)]
        if found:
            return max(found, key=os.path.getmtime)        # the newest install
    return None


MAX_FILE = 20 * 1024 * 1024          # OpenCode's limit per attachment (PromptInput.FileAttachment.uri)


def attachment(path, inline=False, check_only=False):
    """{uri, name} for one file, or OpenCodeError with the reason (missing, a folder, too big)."""
    import base64
    import mimetypes
    p = pathlib.Path(path).expanduser()
    if p.is_dir() and not inline:        # a file: URL may name a folder on OpenCode's own machine
        return {"uri": p.resolve().as_uri(), "name": p.name}
    if not p.is_file():
        raise OpenCodeError(f"{p.name}: not a file" + (" (a LAN peer's OpenCode can't see our folders)" if p.is_dir() else ""))
    size = p.stat().st_size
    if size > MAX_FILE:
        raise OpenCodeError(f"{p.name} is {size / 1048576:.0f} MB; OpenCode takes at most 20 MB per file")
    if not inline or check_only:
        return {"uri": p.resolve().as_uri(), "name": p.name}
    mime = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
    return {"uri": f"data:{mime};base64,{base64.b64encode(p.read_bytes()).decode()}", "name": p.name}


class OpenCodeError(RuntimeError):
    pass


class OpenCode:
    """A client for one machine's OpenCode. `via` is None (this machine) or (user, host) for a LAN peer over ssh."""

    def __init__(self, cli=None, via=None):
        self.via = via
        if via:
            user, host = via
            base = terminals.ssh_command(host, user)          # [..., "--", "user@host"]; options go before "--"
            i = base.index("--")
            self.prefix = base[:i] + ["-o", "BatchMode=yes"] + base[i:]
            self.cli = cli or "opencode-cli"
        else:
            self.prefix = []
            self.cli = cli or find_cli()
            if not self.cli:
                raise OpenCodeError("opencode-cli not found (Rune's CLI, in ~/.local/share/rune-opencode.stable/cli/)")

    @classmethod
    def on_peer(cls, host, user):
        """A client for a LAN peer: finds its opencode-cli over ssh (needs SSH key login to that machine)."""
        lan.resolve_lan(host)
        probe = cls(cli="true", via=(user, host))
        find = ("for f in $(ls -dt ~/.local/share/rune-opencode*/cli/*/opencode-cli 2>/dev/null) "
                "$(command -v opencode-cli); do [ -x \"$f\" ] && echo \"$f\" && break; done")
        r = subprocess.run(probe.prefix + [find], capture_output=True, text=True, timeout=20)
        path = r.stdout.strip().splitlines()[0] if r.returncode == 0 and r.stdout.strip() else ""
        if not path:
            raise OpenCodeError(f"no opencode-cli on {host} (or ssh needs a key: ssh-copy-id {user}@{host}); "
                                f"{r.stderr.strip()[-200:]}")
        return cls(cli=path, via=(user, host))

    def _argv(self, args):
        argv = [self.cli] + args
        if self.via:                                   # ssh joins words for the remote shell: quote each
            return self.prefix + [" ".join(shlex.quote(a) for a in argv)]
        return argv

    def call(self, method, path, body=None, params=None, timeout=30):
        # Query options go in the URL: the CLI ignored `--param` with a method + path (asked 10, got 50).
        if params:
            path += ("&" if "?" in path else "?") + urllib.parse.urlencode(params)
        args = ["api", method.lower(), path]
        if body is not None:
            args += ["--data", json.dumps(body)]
        try:
            r = subprocess.run(self._argv(args), capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            raise OpenCodeError(f"OpenCode didn't answer {method.upper()} {path} within {timeout}s") from None
        except OSError as e:
            raise OpenCodeError(f"couldn't run opencode-cli: {e}") from None
        if r.returncode != 0:
            err = (r.stderr or r.stdout).strip().splitlines()
            raise OpenCodeError(f"{method.upper()} {path}: {err[-1] if err else f'exit {r.returncode}'}")
        out = r.stdout.strip()
        if not out:
            return None
        try:
            return json.loads(out)
        except ValueError:
            return out

    # ---------- what the tab uses ----------
    def info(self):
        return self.call("get", "/api/info", timeout=15)

    def sessions(self, limit=40):
        """Newest first (sorted here too, whatever order the server used), at most `limit`."""
        r = self.call("get", "/api/session", params={"limit": limit, "order": "desc"})
        data = (r or {}).get("data", []) if isinstance(r, dict) else []
        data.sort(key=lambda s: -(_time(s, "updated") or _time(s, "created")))
        return data[:limit]

    def active(self):
        r = self.call("get", "/api/session/active")
        data = (r or {}).get("data", r) if isinstance(r, dict) else r
        return {s["id"] if isinstance(s, dict) else s for s in (data or [])}

    def messages(self, sid, limit=40):
        """The newest `limit` messages, oldest first for reading (sorted by their own times, so the server's
        order doesn't matter)."""
        r = self.call("get", f"/api/session/{sid}/message", params={"limit": limit, "order": "desc"})
        data = (r or {}).get("data", []) if isinstance(r, dict) else []
        if any(_time(m, "created") for m in data):
            data = sorted(data, key=lambda m: _time(m, "created"))
        else:
            data = list(reversed(data))                # no times: trust order=desc
        return data[-limit:]

    PAGE = 200                                          # the server refuses a larger limit (checked 2027-01-01)

    def all_messages(self, sid, max_pages=100):
        """EVERY message of the session, oldest first (paged: the server's cursor with the limit, no order: the
        cursor carries it). For export."""
        seen, data, params = set(), [], {"limit": self.PAGE, "order": "desc"}
        for _ in range(max_pages):
            r = self.call("get", f"/api/session/{sid}/message", params=params)
            page = (r or {}).get("data", []) if isinstance(r, dict) else []
            new = [m for m in page if m.get("id") not in seen]
            if not new:
                break
            seen.update(m.get("id") for m in new)
            data += new
            nxt = ((r or {}).get("cursor") or {}).get("next")
            if not nxt or len(page) < self.PAGE:
                break
            params = {"cursor": nxt, "limit": self.PAGE}
        if any(_time(m, "created") for m in data):
            return sorted(data, key=lambda m: _time(m, "created"))
        return list(reversed(data))

    def pending(self, sid):
        """The session's approval requests waiting for an answer (per session: the server-wide list is per folder)."""
        r = self.call("get", f"/api/session/{sid}/permission")
        return (r or {}).get("data", []) if isinstance(r, dict) else []

    def forms(self, sid):
        r = self.call("get", f"/api/session/{sid}/form")
        data = (r or {}).get("data", r) if isinstance(r, dict) else r
        return data or []

    def prompt(self, sid, text, files=()):
        """files: local paths to attach (OpenCode's PromptInput.FileAttachment: a file: URL on the machine running
        OpenCode, or a data: URL; at most 20 MB each, openapi.json). This machine: file: URLs; a LAN peer over ssh
        can't see our files, so they go inline as data: URLs."""
        if not text.strip():
            raise OpenCodeError("nothing to send")
        body = {"text": text}
        if files:
            body["files"] = [attachment(p, inline=bool(self.via)) for p in files]
        return self.call("post", f"/api/session/{sid}/prompt", body, timeout=120)

    def reply_permission(self, sid, rid, decision, message=None):
        if decision not in ("once", "always", "reject"):
            raise OpenCodeError(f"bad decision {decision!r}")
        body = {"decision": decision}
        if message:
            body["message"] = message
        return self.call("post", f"/api/session/{sid}/permission/{rid}/reply", body)

    def reply_form(self, sid, fid, answer):
        return self.call("post", f"/api/session/{sid}/form/{fid}/reply", {"answer": answer})

    def interrupt(self, sid):
        return self.call("post", f"/api/session/{sid}/interrupt", {})

    # ---------- the live feed ----------
    def events(self, on_event, on_end):
        """Starts the event stream in a thread: on_event(dict) per event, on_end(reason) when it stops.
        Returns a stop() function."""
        proc = subprocess.Popen(self._argv(["api", "get", "/api/event"]), stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True, bufsize=1)

        def run():
            try:
                for ev in parse_sse(proc.stdout):
                    on_event(ev)
            finally:
                proc.wait()
                err = (proc.stderr.read() or "").strip().splitlines()
                proc.stdout.close()
                proc.stderr.close()
                on_end(err[-1] if err else f"stream ended (exit {proc.returncode})")
        threading.Thread(target=run, daemon=True, name="opencode-events").start()

        def stop():
            if proc.poll() is None:
                proc.terminate()
        return stop


def _time(obj, key):
    t = (obj or {}).get("time") or {}
    v = t.get(key) if isinstance(t, dict) else None
    return v if isinstance(v, (int, float)) else 0


def parse_sse(lines):
    """Yields OpenCode events from server-sent-event text (data: lines + blank line), or from one JSON per line."""
    data = []

    def flush():
        if not data:
            return None
        text = "\n".join(data)
        data.clear()
        return _event(text)

    for line in lines:
        line = line.rstrip("\r\n")
        if line == "":
            ev = flush()
            if ev:
                yield ev
        elif line.startswith("data:"):
            data.append(line[5:][1:] if line[5:6] == " " else line[5:])
        elif line.startswith(("id:", "event:", "retry:", ":")):
            continue
        elif line.startswith("{") and not data:
            ev = _event(line)
            if ev:
                yield ev
    ev = flush()
    if ev:
        yield ev


def _event(text):
    try:
        obj = json.loads(text)
    except ValueError:
        return None
    if not isinstance(obj, dict):
        return None
    if "type" in obj:
        return obj
    inner = obj.get("data")
    if isinstance(inner, str):                         # {id, event, data: "<json>"} as the CLI may print it
        return _event(inner)
    if isinstance(inner, dict) and "type" in inner:
        return inner
    return None


# ---------- turning events and messages into readable lines ----------
def describe(ev):
    """(session_id, kind, text) for the feed, or None for events it doesn't show.
    kind: 'delta' (append to the current text), 'line' (its own line), 'status', 'ask' (needs the user)."""
    t, d = ev.get("type", ""), ev.get("data") or {}
    sid = d.get("sessionID") or (d.get("form") or {}).get("sessionID")
    if t == "session.text.delta":
        return sid, "delta", d.get("delta", "")
    if t == "session.text.ended":
        return sid, "end", ""
    if t == "session.tool.input.started":
        return sid, "line", f"▸ {d.get('name', 'tool')}"
    if t == "session.tool.failed":
        return sid, "line", f"✗ tool failed: {(d.get('error') or {}).get('message', '')}"
    if t == "session.execution.started":
        return sid, "status", "working"
    if t == "session.execution.succeeded":
        return sid, "status", "done"
    if t == "session.execution.failed":
        return sid, "line", f"✗ failed: {(d.get('error') or {}).get('message', '')}"
    if t == "session.execution.interrupted":
        return sid, "status", "interrupted"
    if t == "session.idle":
        return sid, "status", "idle"
    if t == "permission.asked":
        res = ", ".join(d.get("resources") or [])
        return sid, "ask", f"needs approval: {d.get('action', '')} {res}".strip()
    if t == "form.created":
        return sid, "ask", f"asks: {(d.get('form') or {}).get('title', 'a question')}"
    if t in ("permission.replied", "form.replied", "form.cancelled"):
        return sid, "answered", ""
    if t == "session.inbox.delivered":
        return sid, "user", ""
    return None


def form_answer(fields, values):
    """Turns what was entered ({key: str | bool | [str]}) into a form answer. Returns (answer, problems).
    Hidden fields, external ones (answered on a web page) and empty optional ones are left out."""
    answer, problems = {}, []
    for f in fields or []:
        key, kind, title = f.get("key"), f.get("type"), f.get("title") or f.get("key")
        if not key or f.get("hidden") or kind == "external":
            continue
        v = values.get(key)
        empty = v is None or v == "" or v == []
        if empty:
            if f.get("required"):
                problems.append(f"{title} is required")
            continue
        try:
            if kind in ("number", "integer"):
                n = int(v) if kind == "integer" else float(v)
                if f.get("minimum") is not None and n < f["minimum"] or f.get("maximum") is not None and n > f["maximum"]:
                    problems.append(f"{title} must be from {f.get('minimum', '…')} to {f.get('maximum', '…')}")
                    continue
                answer[key] = n
            elif kind == "boolean":
                answer[key] = bool(v)
            elif kind == "multiselect":
                items = list(v)
                lo, hi = f.get("minItems"), f.get("maxItems")
                if lo is not None and len(items) < lo or hi is not None and len(items) > hi:
                    problems.append(f"{title}: pick {lo or 0} to {hi or 'any'}")
                    continue
                answer[key] = items
            else:
                s = str(v)
                if f.get("maxLength") is not None and len(s) > f["maxLength"]:
                    problems.append(f"{title} is too long (max {f['maxLength']})")
                    continue
                answer[key] = s
        except (TypeError, ValueError):
            problems.append(f"{title} must be a {'whole ' if kind == 'integer' else ''}number")
    return answer, problems


TOOL_DETAIL_MAX = 4000


def tool_title(part):
    """"▸ shell: <first line of its command>" for a stored tool part (the first text argument)."""
    name = part.get("name", "tool")
    inp = (part.get("state") or {}).get("input") or {}
    first = next((v for k, v in inp.items() if isinstance(v, str) and v.strip() and k != "description"), "")
    first = first.strip().split("\n", 1)[0]
    return f"▸ {name}: {first[:100]}{'…' if len(first) > 100 else ''}" if first else f"▸ {name}"


def tool_detail(part):
    """The tool's input and output as text (cut at TOOL_DETAIL_MAX), for the collapsible line."""
    st = part.get("state") or {}
    inp = st.get("input") or {}
    lines = [f"{k}: {v}" for k, v in inp.items() if isinstance(v, (str, int, float, bool))]
    out = "".join(c.get("text", "") for c in (st.get("content") or []) if isinstance(c, dict))
    text = "\n".join(lines) + ("\n──\n" + out if out else "")
    return text if len(text) <= TOOL_DETAIL_MAX else text[:TOOL_DETAIL_MAX] + f"\n… ({len(text) - TOOL_DETAIL_MAX} more characters)"


def message_items(msg):
    """Like message_lines, with a third item: a tool's details (None for other lines)."""
    if msg.get("type") == "assistant":
        out = []
        for c in msg.get("content") or []:
            if c.get("type") == "text" and c.get("text"):
                out.append(("ai", c["text"], None))
            elif c.get("type") == "tool":
                out.append(("tool", tool_title(c), tool_detail(c) or None))
        if msg.get("error"):
            out.append(("tool", f"✗ {(msg['error'] or {}).get('message', '')}", None))
        return out
    return [(w, t, None) for w, t in message_lines(msg)]


def results(msgs, n=8):
    """The simple view's "results": for every assistant message, its LAST text part (the answer at the end of the
    turn, no tool calls); the last n of them, oldest first."""
    out = []
    for m in msgs or []:
        if not isinstance(m, dict) or m.get("type") != "assistant":
            continue
        texts = [c.get("text") for c in m.get("content") or [] if isinstance(c, dict) and c.get("type") == "text"
                 and (c.get("text") or "").strip()]
        if texts:
            out.append(texts[-1])
    return out[-n:] if n else out


def message_lines(msg):
    """Readable lines for one stored message (history when a session is picked)."""
    kind = msg.get("type")
    if kind == "user":
        return [("you", msg.get("text", ""))]
    if kind == "assistant":
        out = []
        for c in msg.get("content") or []:
            if c.get("type") == "text" and c.get("text"):
                out.append(("ai", c["text"]))
            elif c.get("type") == "tool":
                out.append(("tool", f"▸ {c.get('name', 'tool')}"))
        if msg.get("error"):
            out.append(("tool", f"✗ {(msg['error'] or {}).get('message', '')}"))
        return out
    if kind == "shell":
        return [("tool", "▸ shell")]
    return []
