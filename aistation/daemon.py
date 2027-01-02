"""aistationd: this machine's AIStation node on the LAN (runs without the window, as a systemd user service).

API v1 (JSON). Everything but /v1/ping needs a signed request (lan.sign); only LAN addresses are answered.
  GET  /v1/ping                 {"aistation": 1}          (no secret needed; for "is it awake yet")
  GET  /v1/info                 host name, network card, GPU / RAM, Ollamas up, caps, what's loaded
  GET  /v1/models               everything downloaded
  GET  /v1/loaded               {"gpu": {...}, "cpu": {...}}
  POST /v1/load   {target: gpu|cpu, model, ctx?}   409 if that slot already holds another model (per-machine caps)
  POST /v1/unload {target: gpu|cpu, model}
  GET  /v1/power                is sleep blocked now, why, idle time left, leases (aistation/power.py)
  POST /v1/lease  {minutes, id?, note?}            stay awake for N minutes (renew with the id; 0 ends it)
  POST /v1/jobs/submit {type, params?, dest?}      queue a job of a FIXED type (aistation/jobs.py TYPES)
  POST /v1/jobs/list   {limit?}                    newest first, with the daemon's boot id
  POST /v1/jobs/get    {id}                        state, progress, reason, outputs (name, size, sha256)
  POST /v1/jobs/cancel {id}
  POST /v1/jobs/file   {id, name}                  the result file itself, streamed (no size limit)
  POST /v1/hub/ask|list|get|cancel|file            the same, on the hub: it picks the machine (aistation/hub.py)
It can't run commands, edit files or swap the team: that stays on each machine, done by its user in the app.
"""
import json
import os
import shutil
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import lan
from . import ollama_api as api
from . import roles
from . import team
from . import terminals
from . import uploads

VERSION = 1
MAX_BODY = 64 * 1024
CAPS = roles.DEFAULT_CAPS           # default models per slot; the live value is roles.caps() (state/config.json)



def _project_names():
    try:
        from . import kit
        return sorted({d.name for d in kit.projects_here()})
    except Exception:                            # never let info fail for this
        return []

class FileReply:
    """A route's answer that is a file, sent as a stream (application/octet-stream), not JSON."""

    def __init__(self, path):
        self.path = path


class ApiError(Exception):
    def __init__(self, code, text):
        super().__init__(text)
        self.code = code


def _gpu_seen(g):
    """{used_mib, total_mib} as the hub should judge it: while standing in for a smaller machine, its VRAM total
    (so a job that wouldn't fit there isn't sent here either)."""
    if not g:
        return None
    s = roles.stand_in()
    total = min(g[1], s["vram_mib"]) if s and s.get("vram_mib") else g[1]
    return {"used_mib": g[0], "total_mib": total, **({"real_total_mib": g[1]} if total != g[1] else {})}


def _ram():
    out = {}
    try:
        with open("/proc/meminfo") as f:
            lines = f.readlines()
        for line in lines:
            k, v = line.split(":", 1)
            if k in ("MemTotal", "MemAvailable"):
                out[k] = round(int(v.split()[0]) / 1048576, 1)
    except OSError:
        pass
    return {"total_gib": out.get("MemTotal"), "free_gib": out.get("MemAvailable")}


class _NoPower:
    """Stand-in when the daemon runs without power control (tests, or --no-power)."""

    def working(self):
        import contextlib
        return contextlib.nullcontext()

    def check(self):
        return {"blocking": False, "reasons": [], "error": "power control is off", "leases": {}}

    def lease(self, minutes, lease_id=None, note=""):
        raise ValueError("power control is off on this node")


class Node:
    """What the daemon does; kept apart from HTTP so it can be tested and reused."""

    def __init__(self, gpu=api.GPU, cpu=api.CPU, port=lan.PORT, power=None, jobs=None, hub=None):
        """jobs: a jobs.Jobs, or True to make one here (state/jobs), or None for no job API (tests).
        hub: a hub.Router when this machine is the hub (the "hub" role), else None."""
        self.hub = hub
        self.hosts = {"gpu": gpu, "cpu": cpu}
        self.port = port
        self.power = power or _NoPower()
        self.update_check = None             # set by aistationd (update round), for /v1/update/now
        self.watch = None                    # set by aistationd: the desktop's idle watch (working-mode card)
        self.card_note = "no card yet"       # set by aistationd's card watch: what it last decided
        self.chat_waits = {}                 # M20: other machines' model requests waiting for a slot here (why)
        self.slot_locks = {"gpu": threading.Lock(), "cpu": threading.Lock()}
        if jobs is True:
            from . import jobs as jobs_mod
            jobs = jobs_mod.Jobs(self._ollama_busy, self.power)
        self.jobs = jobs

    def _ollama_busy(self, slot):
        """Models Ollama holds in a slot (a job waits for them); Ollama down = nothing held."""
        try:
            return list(api.loaded(self.hosts[slot]))
        except Exception:
            return []

    # ---------- jobs ----------
    def _jobs(self):
        if self.jobs is None:
            raise ApiError(503, "jobs are off on this node")
        return self.jobs

    def job_submit(self, body, who):
        dest = body.get("dest")
        if dest is not None and not (isinstance(dest, dict) and all(isinstance(v, str) and len(v) < 1000
                                                                    for v in dest.values())):
            raise ApiError(400, "dest must be an object of short strings")
        ups = self._upload_paths(body)
        try:
            job = self._jobs().submit(body.get("type"), body.get("params"), who, dest, ups, move=True)
            for uid in (body.get("inputs") or {}).values():
                uploads.discard(uid)                    # its file now lives in the job
            return job
        except ValueError as e:
            raise ApiError(400, str(e))
        except PermissionError as e:
            raise ApiError(409, str(e))
        except LookupError as e:
            raise ApiError(424, str(e))

    def upload_check(self, body, who):
        """Before a big upload: is there room? (A refusal mid-stream would only look like a broken connection.)"""
        size = body.get("size")
        if not isinstance(size, int) or size < 0:
            raise ApiError(400, "size must be a whole number of bytes")
        try:
            uploads.room_for(size)
        except uploads.UploadError as e:
            raise ApiError(e.code, str(e))
        return {"ok": True}

    def _upload_paths(self, body):
        """{key: file path} for the body's "inputs": {key: upload id} (uploads made with POST /v1/upload)."""
        ins = body.get("inputs") or {}
        if not isinstance(ins, dict) or len(ins) > 8:
            raise ApiError(400, "inputs must be an object of upload ids")
        try:
            return {str(k): uploads.path(v) for k, v in ins.items()}
        except KeyError as e:
            raise ApiError(404, f"no such upload here: {e} (send the file first; unused uploads go after a day)")

    def job_list(self, body, who):
        lim = body.get("limit", 50)
        if not isinstance(lim, int) or not 1 <= lim <= 500:
            raise ApiError(400, "limit must be 1 to 500")
        j = self._jobs()
        return {"boot": j.boot, "busy": j.busy_slots(), "jobs": j.list(lim)}

    def _jid(self, body):
        jid = body.get("id")
        if not isinstance(jid, str):
            raise ApiError(400, "id is missing")
        return jid

    def job_get(self, body, who):
        try:
            return self._jobs().get(self._jid(body))
        except KeyError:
            raise ApiError(404, "no such job here (finished jobs are kept 7 days)")

    def job_cancel(self, body, who):
        try:
            job = self._jobs().cancel(self._jid(body))
        except KeyError:
            raise ApiError(404, "no such job here")
        team.log(f"lan: {who} cancelled {job['id']}")
        return job

    # ---------- the hub ----------
    def _hub(self):
        if self.hub is None:
            raise ApiError(503, "this machine isn't the hub (give the server the hub role)")
        return self.hub

    def hub_ask(self, body, who):
        dest = body.get("dest")
        if dest is not None and not (isinstance(dest, dict) and all(isinstance(v, str) and len(v) < 1000
                                                                    for v in dest.values())):
            raise ApiError(400, "dest must be an object of short strings")
        ups = self._upload_paths(body)
        try:
            job = self._hub().ask(body.get("type"), body.get("params"), dest, who, inputs=ups, move=True)
            for uid in (body.get("inputs") or {}).values():
                uploads.discard(uid)
            return job
        except ValueError as e:
            raise ApiError(400, str(e))
        except LookupError as e:
            raise ApiError(409, str(e))
        except OSError as e:
            raise ApiError(507, str(e))

    def hub_can(self, body, who):
        types = body.get("types")
        if types is not None and not (isinstance(types, list) and all(isinstance(t, str) for t in types)):
            raise ApiError(400, "types must be a list of job type names")
        return {"types": self._hub().survey(types)}

    def hub_list(self, body, who):
        lim = body.get("limit", 50)
        if not isinstance(lim, int) or not 1 <= lim <= 500:
            raise ApiError(400, "limit must be 1 to 500")
        return {"jobs": self._hub().list(lim)}

    def hub_get(self, body, who):
        try:
            return self._hub().get(self._jid(body))
        except KeyError:
            raise ApiError(404, "no such request on the hub (results are kept 7 days)")

    def hub_cancel(self, body, who):
        try:
            job = self._hub().cancel(self._jid(body))
        except KeyError:
            raise ApiError(404, "no such request on the hub")
        team.log(f"lan: {who} cancelled {job['id']} on the hub")
        return job

    def hub_file(self, body, who):
        name = body.get("name")
        try:
            return FileReply(self._hub().file_path(self._jid(body), name if isinstance(name, str) else ""))
        except KeyError:
            raise ApiError(404, "no such result file for that request")

    def profiles_list(self, body, who):
        self._hub()
        from . import profiles
        return {"profiles": profiles.records()}          # deletion markers too, so deletes spread

    def profiles_put(self, body, who):
        self._hub()
        from . import profiles
        got = body.get("profiles")
        if not isinstance(got, list) or len(got) > 100:
            raise ApiError(400, "profiles must be a list")
        changed = profiles.merge(got)
        if changed:
            team.log(f"lan: {who} updated profile(s) {', '.join(changed)}")
        if body.get("commander"):
            from . import command
            command.hub_heard(body["commander"])
        return {"changed": changed}

    # ---------- working mode (M19): someone at this machine while it works for another one ----------
    def work(self, body, who):
        """What runs here, and for whom: the working-mode card shows it."""
        me = socket.gethostname()
        out = []
        for j in self._jobs().active():
            dest = j.get("dest") or {}
            out.append({"id": j["id"], "type": j["type"], "state": j["state"], "progress": j.get("progress", 0),
                        "eta_s": j.get("eta_s"), "started": j.get("started"),
                        "for": dest.get("profile") or dest.get("node") or j.get("from") or "someone",
                        "from_here": dest.get("node") == me})
        return {"host": me, "jobs": out, "card": self.card_note, "model_waits": sorted(self.chat_waits.values()),
                "desktop": self.watch.state() if self.watch is not None else {"error": "no idle watch (power off?)"}}

    def work_stop(self, body, who):
        """This machine only (the card's "Stop all work now"): every job here is cancelled (its asker is told why),
        the models are unloaded, and the machine stops being "woken for work"."""
        if who not in ("127.0.0.1", "::1"):
            raise ApiError(403, "only this machine itself can stop its work")
        me = socket.gethostname()
        stopped = []
        for j in self._jobs().active():
            self._jobs().cancel(j["id"], reason=f"stopped by {me}'s user (they needed the machine)")
            stopped.append(j["id"])
        try:
            from .power import unload_all
            unload_all()
        except Exception as e:
            team.log(f"work: unloading the models failed: {e}")
        if hasattr(self.power, "woken_for_work"):
            self.power.woken_for_work = False
        team.log(f"work: the user here stopped all work ({len(stopped)} job(s))")
        return {"stopped": stopped}

    # ---------- M20: this machine's models, used from another one ----------
    def chat(self, body, who):
        """POST /v1/chat: an OpenAI-style chat with a model installed here (never downloads one)."""
        from . import lanmodels
        try:
            return lanmodels.host_chat(self, body, who)
        except lanmodels.ChatError as e:
            raise ApiError(e.code, str(e)) from None

    def chat_local(self, body, who):
        """The same as chat(), for this machine's own model address (lanmodels raises ChatError itself)."""
        from . import lanmodels
        return lanmodels.host_chat(self, body, who)

    def update_info(self, body, who):
        """Hub: the newest release it has from GitHub, for the LAN ({} if none)."""
        self._hub()
        from . import update
        return update.offer()

    def update_file(self, body, who):
        self._hub()
        from . import update
        name = body.get("name")
        try:
            return FileReply(update.offered_file(name if isinstance(name, str) else ""))
        except KeyError:
            raise ApiError(404, "the hub doesn't offer that release")

    def update_push(self, body, who):
        """Hub: a local build from the commander's checkout (2027-01-01): {upload, version, build}. Only from machines
        in the hub's setting "local_builds_from" (set there with `aistationd.py --allow-push NAME`)."""
        self._hub()
        from . import nodes as _nodes, update
        from .node_api import NodeClient
        allowed = roles.setting("local_builds_from", [])
        ips = set()
        for h in allowed if isinstance(allowed, list) else []:
            try:
                ips.add(lan.resolve_lan(h))
            except RuntimeError:
                pass
        if who not in ips:
            raise ApiError(403, "this hub takes local builds only from the machines in its setting "
                                "local_builds_from (on the hub: aistationd.py --allow-push <this machine>)")
        try:
            path = uploads.path(body.get("upload") if isinstance(body.get("upload"), str) else "")
        except KeyError:
            raise ApiError(400, "no such upload: send the build first")
        try:
            o = update.hub_take_local(path, body.get("version"), body.get("build"))
        except update.UpdateError as e:
            raise ApiError(400, str(e))
        finally:
            uploads.discard(path.parent.name)
        import threading as _t
        _t.Thread(target=update.poke_nodes, args=(_nodes.load(), lambda n: NodeClient(n["host"], n.get("port", lan.PORT))),
                  daemon=True, name="aistation-update-pushpoke").start()
        return o

    def update_now(self, body, who):
        """This machine only (the app's "Check now"): check the hub for an update in the background."""
        if who not in ("127.0.0.1", "::1"):
            raise ApiError(403, "only this machine itself can start its update check")
        if self.update_check is None:
            raise ApiError(503, "this daemon doesn't run update checks")
        import threading as _t
        _t.Thread(target=self.update_check, kwargs={"now": True}, daemon=True, name="aistation-update-now").start()
        return {"started": True}

    def update_poke(self, body, who):
        """The hub, just after it fetched a new release: check now instead of in up to 30 min. Only this machine's own
        hub may poke (state/config.json "hub"); the check itself is the usual one (verified, installs when idle)."""
        from .request import hub_host
        host = hub_host()
        try:
            ok = host is not None and who == lan.resolve_lan(host)
        except RuntimeError:
            ok = False
        if not ok:
            raise ApiError(403, "only this machine's hub can say an update is ready")
        if self.update_check is None:
            raise ApiError(503, "this daemon doesn't run update checks")
        import threading as _t
        _t.Thread(target=self.update_check, daemon=True, name="aistation-update-poke").start()
        return {"started": True}

    def job_file(self, body, who):
        name = body.get("name")
        try:
            return FileReply(self._jobs().file_path(self._jid(body), name if isinstance(name, str) else ""))
        except KeyError:
            raise ApiError(404, "no such result file for that job")

    def power_state(self):
        st = dict(self.power.check())
        from .power import can_suspend
        st["can_suspend"] = can_suspend()                # may this daemon put the machine to sleep? (polkit)
        return st

    def lease(self, body, who):
        try:
            lid = self.power.lease(body.get("minutes", 30), body.get("id"), body.get("note") or who)
        except ValueError as e:
            raise ApiError(400, str(e))
        return {"id": lid, "power": self.power.check()}

    def _target(self, body):
        t = body.get("target")
        if t not in self.hosts:
            raise ApiError(400, "target must be 'gpu' or 'cpu'")
        return t

    def facts(self):
        """Who this node is (also what discovery answers)."""
        iface = lan.default_iface()
        i = lan.iface_info(iface) if iface else {}
        return {"host": socket.gethostname(), "port": self.port, "ip": lan.lan_ip() or "", "mac": i.get("mac", "")}

    def info(self):
        """This machine's facts for the LAN (signed answers only). "projects": the NAMES of the project folders
        AIStation knows here (agent jobs go to the machine that has the project; paths never leave the machine)."""
        iface = lan.default_iface()
        g = api.gpu_memory()
        ip = lan.lan_ip()
        up = {t: api.up(h) for t, h in self.hosts.items()}
        # Can the LAN reach this machine's Ollamas (needed to use its models from another machine)?
        on_lan = {t: bool(ip and up[t] and api.up(f"http://{ip}:{h.rsplit(':', 1)[1]}"))
                  for t, h in self.hosts.items()}
        from . import __version__
        return {"aistation": VERSION, "version": __version__, "host": socket.gethostname(), "ip": ip,
                "iface": lan.iface_info(iface) if iface else None,
                "gpu": _gpu_seen(g), "ram": _ram(),
                "cpus": os.cpu_count(), **roles.summary(), "ollama": up, "ollama_on_lan": on_lan,
                "ollama_ports": {t: int(h.rsplit(":", 1)[1]) for t, h in self.hosts.items()},
                "loaded": self.loaded(), "power": self.power.check(),
                "ssh": {"user": terminals.local_user(), "server": terminals.ssh_server_up()},
                "commander": roles.setting("commander"),
                "projects": _project_names(),
                "jobs": self._job_facts()}

    def _job_facts(self):
        if self.jobs is None:
            return None
        from .jobs import TYPES
        return {"boot": self.jobs.boot, "busy": self.jobs.busy_slots(), "types": sorted(TYPES)}

    def models(self):
        if not any(roles.caps().values()):            # the hub (caps 0) runs no AI: it offers no models
            return []
        return api.models(self.hosts["gpu"])

    def loaded(self):
        return {t: api.loaded(h) for t, h in self.hosts.items()}

    def load(self, body, who):
        t = self._target(body)
        model = body.get("model")
        if not isinstance(model, str) or not model:
            raise ApiError(400, "model is missing")
        ctx = body.get("ctx")
        if ctx is not None and (not isinstance(ctx, int) or not 2048 <= ctx <= 1048576):
            raise ApiError(400, "ctx must be a whole number from 2048 to 1048576")
        if model not in {m["name"] for m in api.models(self.hosts["gpu"])}:
            raise ApiError(404, f"{model} isn't downloaded on this machine")
        with self.slot_locks[t], self.power.working():   # one load per slot at a time; awake while it loads
            now = api.loaded(self.hosts[t])
            others = [n for n in now if n != model]
            job = self.jobs.busy_slots().get(t) if self.jobs else None
            if job:
                raise ApiError(409, f"the {t.upper()} slot is running job {job}; wait for it or cancel it")
            cap = roles.caps()[t]
            if cap == 0:
                raise ApiError(409, f"this machine runs no AI on its {t.upper()} (its caps are 0"
                                    f"{', it is the hub' if 'hub' in roles.roles() else ''})")
            if len(others) >= cap:
                raise ApiError(409, f"the {t.upper()} slot is busy with {', '.join(others)} (one per slot); "
                                    f"unload it first")
            api.load(self.hosts[t], model, ctx)
        team.log(f"lan: {who} loaded {model} on the {t.upper()}" + (f" at {ctx // 1024}K" if ctx else ""))
        return {"ok": True, "loaded": self.loaded()[t]}

    def unload(self, body, who):
        t = self._target(body)
        model = body.get("model")
        if not isinstance(model, str) or not model:
            raise ApiError(400, "model is missing")
        if model not in api.loaded(self.hosts[t]):
            return {"ok": True, "note": f"{model} wasn't loaded on the {t.upper()}"}
        api.unload(self.hosts[t], model)
        team.log(f"lan: {who} unloaded {model} from the {t.upper()}")
        return {"ok": True}


def make_server(bind, port, secret, node=None, allow=lan.is_lan):
    """`allow(ip)` decides which callers are answered at all (the LAN-only rule; a parameter only for the tests)."""
    node = node or Node()
    verifier = lan.Verifier(secret)
    routes = {("GET", "/v1/info"): lambda b, w: node.info(),
              ("GET", "/v1/models"): lambda b, w: node.models(),
              ("GET", "/v1/loaded"): lambda b, w: node.loaded(),
              ("POST", "/v1/load"): node.load,
              ("POST", "/v1/unload"): node.unload,
              ("GET", "/v1/power"): lambda b, w: node.power_state(),
              ("POST", "/v1/lease"): node.lease,
              ("POST", "/v1/jobs/submit"): node.job_submit,
              ("POST", "/v1/jobs/list"): node.job_list,
              ("POST", "/v1/jobs/get"): node.job_get,
              ("POST", "/v1/jobs/cancel"): node.job_cancel,
              ("POST", "/v1/jobs/file"): node.job_file,
              ("POST", "/v1/hub/ask"): node.hub_ask,
              ("POST", "/v1/hub/list"): node.hub_list,
              ("POST", "/v1/hub/can"): node.hub_can,
              ("POST", "/v1/hub/get"): node.hub_get,
              ("POST", "/v1/hub/cancel"): node.hub_cancel,
              ("POST", "/v1/hub/file"): node.hub_file,
              ("POST", "/v1/upload/check"): node.upload_check,
              ("POST", "/v1/profiles/list"): node.profiles_list,
              ("POST", "/v1/profiles/put"): node.profiles_put,
              ("POST", "/v1/update/info"): node.update_info,
              ("POST", "/v1/update/file"): node.update_file,
              ("POST", "/v1/update/now"): node.update_now,
              ("POST", "/v1/update/push"): node.update_push,
              ("POST", "/v1/update/poke"): node.update_poke,
              ("POST", "/v1/work"): node.work,
              ("POST", "/v1/work/stop"): node.work_stop,
              ("POST", "/v1/chat"): node.chat}

    class Handler(BaseHTTPRequestHandler):
        server_version = "aistationd/1"
        sys_version = ""

        def log_message(self, *a):
            pass

        def _send(self, code, obj):
            data = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _send_file(self, path):
            with open(path, "rb") as f:
                size = os.fstat(f.fileno()).st_size
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(size))
                self.end_headers()
                shutil.copyfileobj(f, self.wfile, 1 << 20)

        def _upload(self, who, n):
            """POST /v1/upload: the signed X-AIS-Upload header {name, size, sha256} first, then the stream."""
            raw = self.headers.get("X-AIS-Upload") or ""
            why = verifier.check("POST", self.path, self.headers, raw.encode())
            self.close_connection = True                 # never read an unchecked / leftover body as a request
            if why:
                team.log(f"lan: refused an upload from {who}: {why}")
                return self._send(401, {"error": why})
            try:
                meta = uploads.parse_meta(raw)
                if n != meta["size"]:
                    raise uploads.UploadError(400, "Content-Length differs from the signed size")
                with node.power.working():           # a long upload is work: no after-work sleep meanwhile
                    got = uploads.receive(self.rfile, meta)
                return self._send(200, got)
            except uploads.UploadError as e:
                return self._send(e.code, {"error": str(e)})
            except OSError as e:
                return self._send(500, {"error": f"couldn't store the upload: {e}"})

        def _handle(self, method):
            who = self.client_address[0]
            if not allow(who):
                self.close_connection = True
                return self._send(403, {"error": "LAN only"})
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                return self._send(400, {"error": "bad Content-Length"})
            if method == "POST" and self.path == "/v1/upload":
                return self._upload(who, n)
            if n > MAX_BODY:
                self.close_connection = True
                return self._send(413, {"error": "too big"})
            raw = self.rfile.read(n) if n else b""
            if method == "GET" and self.path == "/v1/ping":
                return self._send(200, {"aistation": VERSION})
            route = routes.get((method, self.path))
            if route is None:
                return self._send(404, {"error": "no such endpoint"})
            why = verifier.check(method, self.path, self.headers, raw)
            if why:
                team.log(f"lan: refused {method} {self.path} from {who}: {why}")
                return self._send(401, {"error": why})
            try:
                body = json.loads(raw) if raw else {}
                if not isinstance(body, dict):
                    raise ValueError
            except ValueError:
                return self._send(400, {"error": "body must be a JSON object"})
            try:
                out = route(body, who)
                if isinstance(out, FileReply):
                    return self._send_file(out.path)
                from .lanmodels import StreamReply, send_stream
                if isinstance(out, StreamReply):
                    return send_stream(self, out)
                return self._send(200, out)
            except ApiError as e:
                return self._send(e.code, {"error": str(e)})
            except Exception as e:                  # e.g. Ollama down: say so, don't crash the thread
                return self._send(502, {"error": f"{type(e).__name__}: {e}"})

        def do_GET(self):
            self._handle("GET")

        def do_POST(self):
            self._handle("POST")

    class Server(ThreadingHTTPServer):
        daemon_threads = True
        allow_reuse_address = True

    return Server((bind, port), Handler)
