"""M20: every model on the LAN, for everyone (the commander, 2026-12-29).

A person uses any model installed on their own machine, and the models other machines already have set up: those
are only used, never downloaded, made or deleted from afar. Everything goes daemon to daemon, signed with the LAN
secret; every Ollama stays on 127.0.0.1.

- Each daemon serves an OpenAI-style address for its own machine only: http://127.0.0.1:11502/v1 (/models and
  /chat/completions). Model ids are "<machine>/<model>" (e.g. "pc2/qwen3:8b"); OpenCode gets one provider for it.
- A request for another machine's model is relayed with a signed POST /v1/chat. An asleep machine is woken first.
- The host serves it on the slot the model runs in (GPU, or the CPU Ollama for a "...-cpu" model), and keeps the
  one-AI-job-per-slot rule: while a job runs there, or another model is loaded there, the request WAITS (up to
  30 min) and says why (a streamed request gets ": waiting ..." comment lines; `--work` lists the waits).
"""
import json
import pathlib
import socket
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import lan, nodes, roles, team
from . import ollama_api as api

PROXY_PORT = 11502
WAIT_MAX_S = 1800
CATALOG_TTL_S = 30
PROVIDER = "aistation"                     # its entry in opencode.json


class ChatError(Exception):
    def __init__(self, code, text):
        super().__init__(text)
        self.code = code


class StreamReply:
    """A route's answer sent as it comes (a chat): `chunks` yields bytes. The first chunk is taken BEFORE the
    headers go out, so a refusal found up to then still becomes a normal error reply."""

    def __init__(self, chunks, content_type):
        self.chunks, self.content_type = chunks, content_type


def split_id(model_id):
    """'pc2/qwen3:8b' -> ('pc2', 'qwen3:8b'). Raises ChatError on anything else."""
    if not isinstance(model_id, str) or "/" not in model_id:
        raise ChatError(400, f"model {model_id!r}: use <machine>/<model>, as /v1/models lists them")
    host, name = model_id.split("/", 1)
    if not host or not name:
        raise ChatError(400, f"model {model_id!r}: use <machine>/<model>, as /v1/models lists them")
    return host, name


def slot_for(model, loaded):
    """Where a model runs: the slot it's loaded in now, else the CPU Ollama for a '...-cpu' model, else the GPU."""
    for t in ("gpu", "cpu"):
        if model in (loaded.get(t) or []):
            return t
    return "cpu" if model.endswith("-cpu") else "gpu"


def busy_reason(node, t, model):
    """Why the slot can't take this model now (the host's own work comes first), or None."""
    me = socket.gethostname()
    job = node.jobs.busy_slots().get(t) if node.jobs else None
    if job:
        return f"{me}'s {t.upper()} is running job {job}"
    others = [m for m in api.loaded(node.hosts[t]) if m != model]
    if others and len(others) >= roles.caps()[t]:
        return f"{me}'s {t.upper()} has {', '.join(others)} loaded (one model per slot)"
    return None


# ---------- the host: serves its own models ----------
def host_chat(node, body, who, sleep=time.sleep, clock=time.monotonic):
    """POST /v1/chat {"request": <an OpenAI chat body, model = this machine's name for it>}."""
    req = body.get("request")
    if not isinstance(req, dict):
        raise ChatError(400, "request must be an OpenAI-style chat body")
    model = req.get("model")
    me = socket.gethostname()
    if not isinstance(model, str) or not model:
        raise ChatError(400, "the request has no model")
    if model not in {m["name"] for m in api.models(node.hosts["gpu"])}:
        raise ChatError(404, f"{model} isn't installed on {me} (other machines can only use what's already set "
                             f"up there)")
    t = slot_for(model, node.loaded())
    if roles.caps()[t] == 0:
        raise ChatError(409, f"{me} runs no AI on its {t.upper()}"
                             f"{' (it is the hub)' if 'hub' in roles.roles() else ''}")
    stream = bool(req.get("stream"))
    data = json.dumps(req).encode()

    def chunks():
        with node.power.working():                      # awake while it waits and answers
            if stream:
                yield b": aistation\n\n"                  # headers out now; SSE comments are ignored by clients
            start, said, key = clock(), None, f"{who} {model} {id(req)}"
            try:
                while True:
                    why = busy_reason(node, t, model)
                    if why is None:
                        break
                    node.chat_waits[key] = f"{who} wants {model}: waiting ({why})"
                    if clock() - start > WAIT_MAX_S:
                        raise ChatError(503, f"waited {WAIT_MAX_S // 60} min: {why}")
                    if why != said:
                        team.log(f"models: {who} waits for {model} ({why})")
                        said = why
                    if stream:                           # the reason reaches the asker (and keeps the line up)
                        yield f": waiting: {why}\n\n".encode()
                    sleep(3)
            finally:
                node.chat_waits.pop(key, None)
            r = urllib.request.Request(node.hosts[t] + "/v1/chat/completions", data,
                                       {"Content-Type": "application/json"}, method="POST")
            try:
                with urllib.request.urlopen(r, timeout=WAIT_MAX_S) as resp:
                    if stream:
                        for line in resp:
                            yield line
                    else:
                        yield resp.read()
            except urllib.error.HTTPError as e:
                raise ChatError(e.code, f"{me}'s Ollama: {_err_text(e)}") from None
            except (urllib.error.URLError, OSError) as e:
                raise ChatError(502, f"{me}'s Ollama didn't answer ({getattr(e, 'reason', e)})") from None
    return StreamReply(chunks(), "text/event-stream" if stream else "application/json")


def _err_text(e):
    try:
        d = json.load(e)
        err = d.get("error")
        return err.get("message") if isinstance(err, dict) else str(err or e.reason)
    except Exception:
        return str(e.reason)


def send_stream(handler, reply):
    """Writes a StreamReply on a BaseHTTPRequestHandler. A ChatError before the first chunk is an error reply;
    after it (a stream already started) it becomes one OpenAI-style error event."""
    it = iter(reply.chunks)
    try:
        first = next(it, b"")
    except ChatError as e:
        return _send_json(handler, e.code, {"error": {"message": str(e)}})
    handler.send_response(200)
    handler.send_header("Content-Type", reply.content_type)
    handler.send_header("Cache-Control", "no-cache")
    handler.end_headers()
    handler.close_connection = True                     # the end of the body = the connection closes
    try:
        handler.wfile.write(first)
        handler.wfile.flush()
        for c in it:
            handler.wfile.write(c)
            handler.wfile.flush()
    except ChatError as e:
        if reply.content_type == "text/event-stream":
            handler.wfile.write(b"data: " + json.dumps({"error": {"message": str(e)}}).encode() + b"\n\n")
    except (BrokenPipeError, ConnectionResetError):     # the asker went away: stop (closing the generator)
        pass
    finally:
        close = getattr(it, "close", None)
        if close:
            close()


def _send_json(handler, code, obj):
    data = json.dumps(obj).encode()
    handler.send_response(code)
    handler.send_header("Content-Type", "application/json")
    handler.send_header("Content-Length", str(len(data)))
    handler.end_headers()
    handler.wfile.write(data)


# ---------- the asker: one address for every model ----------
class Catalog:
    """Every model this person can use: this machine's own, and each other machine's installed ones (an asleep
    machine: the list it gave last time). The hub isn't listed: it runs no AI."""

    def __init__(self, local_models, peers=nodes.load, client_fn=None, me=None, clock=time.monotonic):
        self.local_models, self.peers, self.clock = local_models, peers, clock
        self.client_fn = client_fn or (lambda n: _client(n))
        self.me = me or socket.gethostname()
        self.cache, self.at, self.lock = None, None, threading.Lock()

    def entries(self):
        """[{id, machine, model, node}] (node: the peer's nodes.json entry, None for this machine)."""
        with self.lock:
            if self.cache is not None and self.clock() - self.at < CATALOG_TTL_S:
                return self.cache
        out = [{"id": f"{self.me}/{m}", "machine": self.me, "model": m, "node": None} for m in self.local_models()]
        peers = [n for n in self.peers() if "hub" not in (n.get("roles") or [])]
        got = {}

        def ask(n):
            try:
                got[id(n)] = [m["name"] for m in self.client_fn(n).models()]
            except Exception:
                got[id(n)] = None                         # asleep / off: what it said last time
        threads = [threading.Thread(target=ask, args=(n,), daemon=True) for n in peers]
        for th in threads:
            th.start()
        for th in threads:
            th.join(4)
        for n in peers:
            names = got.get(id(n))
            if names is not None and names != n.get("models"):
                try:
                    nodes.remember(n["host"], n.get("port", lan.PORT), models=names)
                except OSError:
                    pass
            name = n.get("name") or n["host"]
            for m in (names if names is not None else n.get("models") or []):
                out.append({"id": f"{name}/{m}", "machine": name, "model": m, "node": n})
        with self.lock:
            self.cache, self.at = out, self.clock()
        return out

    def find(self, model_id):
        host, name = split_id(model_id)
        for e in self.entries():
            if e["machine"] == host and e["model"] == name:
                return e
        raise ChatError(404, f"no model {model_id!r} on the LAN (the list: /v1/models)")


def _client(n):
    from .node_api import NodeClient
    return NodeClient(n["host"], n.get("port", lan.PORT))


def ask_chat(entry, req, local_chat, client_fn=_client, wake=None):
    """Sends one OpenAI chat body to the machine that has the model. Returns a StreamReply."""
    req = dict(req, model=entry["model"])
    if entry["node"] is None:                              # this machine: its own daemon serves it
        return local_chat({"request": req}, "127.0.0.1")
    n = entry["node"]
    stream = bool(req.get("stream"))
    name = n.get("name") or n["host"]

    def chunks():
        cl = client_fn(n)
        if stream:
            yield b": aistation\n\n"
        if not cl.ping(timeout=2):
            if stream:
                yield f": waking {name}\n\n".encode()
            from . import power
            if not (wake or power.wake_and_wait)(cl, n.get("mac")):
                raise ChatError(503, f"{name} is off or asleep and didn't wake (Wake-on-LAN"
                                     f"{'' if n.get('mac') else ': its MAC is unknown here'})")
        try:
            with cl.chat_stream({"request": req}) as resp:
                if stream:
                    for line in resp:
                        yield line
                else:
                    yield resp.read()
        except ChatError:
            raise
        except Exception as e:
            code = getattr(e, "code", 0) or 502
            raise ChatError(code, f"{name}: {e}") from None
    return StreamReply(chunks(), "text/event-stream" if stream else "application/json")


def make_proxy(catalog, local_chat, port=PROXY_PORT, bind="127.0.0.1"):
    """The local, unsigned OpenAI-style address (this machine only: it listens on 127.0.0.1)."""

    class Handler(BaseHTTPRequestHandler):
        server_version = "aistation-models/1"
        sys_version = ""

        def log_message(self, *a):
            pass

        def do_GET(self):
            if self.path.rstrip("/") != "/v1/models":
                return _send_json(self, 404, {"error": {"message": "no such endpoint"}})
            data = [{"id": e["id"], "object": "model", "owned_by": e["machine"], "created": 0}
                    for e in catalog.entries()]
            return _send_json(self, 200, {"object": "list", "data": data})

        def do_POST(self):
            if self.path.rstrip("/") != "/v1/chat/completions":
                return _send_json(self, 404, {"error": {"message": "no such endpoint"}})
            try:
                n = int(self.headers.get("Content-Length") or 0)
                req = json.loads(self.rfile.read(n)) if n else None
                if not isinstance(req, dict):
                    raise ValueError
            except ValueError:
                return _send_json(self, 400, {"error": {"message": "the body must be a JSON object"}})
            try:
                reply = ask_chat(catalog.find(req.get("model")), req, local_chat, client_fn=catalog.client_fn)
            except ChatError as e:
                return _send_json(self, e.code, {"error": {"message": str(e)}})
            send_stream(self, reply)

    class Server(ThreadingHTTPServer):
        daemon_threads = True
        allow_reuse_address = True

    return Server((bind, port), Handler)


# ---------- OpenCode: one provider for all of it ----------
# OpenCode V2's native form (https://opencode.ai/docs/providers, "Custom" + "Gateway model discovery", read
# 2026-12-29): `providers`, `package`, `settings.baseURL`; `discovery` makes OpenCode read our /v1/models itself
# (every 10 minutes), so no model list is written here. The V1 `provider` map is deprecated (config.json schema);
# both may sit in one file (docs/migrate-v1: "a valid native V2 value takes precedence").
def opencode_entry(port=PROXY_PORT):
    return {"name": "AIStation (every machine's models)", "package": "@opencode/ai/providers/openai-compatible",
            "settings": {"baseURL": f"http://127.0.0.1:{port}/v1"}, "discovery": {"format": "openai"}}


def mcp_entry():
    """OpenCode starts AIStation's tools (mcp_server.py) itself: docs/mcp-servers "Local" (type, command, codemode,
    protocol). No cwd: it runs in the session's project folder, where results belong. codemode false: the tools sit
    on the model's own tool list (small local models use those best). Execution timeout: the default 12 hours."""
    import sys
    root = pathlib.Path(__file__).resolve().parent.parent
    return {"type": "local", "command": [sys.executable, str(root / "aistationd.py"), "--mcp"],
            "protocol": "legacy", "codemode": False}


def _rewrite(path, change):
    try:
        cfg = json.loads(path.read_text())
    except (OSError, ValueError):                       # missing, or JSONC with comments: never rewritten
        return False
    if not isinstance(cfg, dict) or not change(cfg):
        return False
    tmp = path.with_suffix(".aistation.tmp")
    tmp.write_text(json.dumps(cfg, indent=2) + "\n")
    tmp.replace(path)
    return True


def write_opencode(path=None):
    """Puts the "aistation" entry under `providers` in opencode.json (if that file exists and is plain JSON);
    everything else stays as it is. True if the file changed."""
    path = path or team.CONFIG

    def change(cfg):
        provs, mcp = cfg.setdefault("providers", {}), cfg.setdefault("mcp", {})
        if not isinstance(provs, dict) or not isinstance(mcp, dict):
            return False
        servers = mcp.setdefault("servers", {})
        if not isinstance(servers, dict):
            return False
        if provs.get(PROVIDER) == opencode_entry() and servers.get(PROVIDER) == mcp_entry():
            return False
        provs[PROVIDER], servers[PROVIDER] = opencode_entry(), mcp_entry()
        return True
    done = _rewrite(path, change)
    if done:
        team.log(f"models: OpenCode now has AIStation's \"{PROVIDER}\" provider (every model on the LAN) and its "
                 f"job tools (MCP server \"{PROVIDER}\")")
    return done


def remove_opencode(path=None):
    """The uninstall's undo: removes exactly the "aistation" entry (L19). True if it was there."""
    def change(cfg):
        gone = False
        provs = cfg.get("providers")
        if isinstance(provs, dict) and PROVIDER in provs:
            del provs[PROVIDER]                          # only the entries: the maps may have been there before
            gone = True
        servers = (cfg.get("mcp") or {}).get("servers") if isinstance(cfg.get("mcp"), dict) else None
        if isinstance(servers, dict) and PROVIDER in servers:
            del servers[PROVIDER]
            gone = True
        return gone
    return _rewrite(path or team.CONFIG, change)
