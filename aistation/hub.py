"""The hub (M9): takes a request, picks the best machine, wakes it, runs the job there, collects the result.

Runs in the daemon of the machine with the "hub" role (the server, which runs no AI itself). The same Router also
runs inside a requester's AIStation when the hub is off ("direct mode"). The hub never writes into another
machine's folders: the requester PULLS the result into its own project (NodeClient.download from /v1/hub/file).

Ledger: <store>/hub_<id>/job.json (+ out/). States: queued -> waking -> running -> collecting ->
  done | failed | cancelled | lost. Always a plain-word reason. Results are deleted after 7 days; new requests are
refused while the store's disk has less than FLOOR_GB free.
"""
import datetime
import json
import os
import re
import secrets
import shutil
import socket
import threading
import time

from . import jobs as jobs_mod
from . import lan, nodes, power, team
from .node_api import NodeClient, NodeError

FLOOR_GB = 50
KEEP_DAYS = 7
LOST_AFTER = 300                 # seconds a running job's machine may stay silent before the job counts as lost
ID_RE = re.compile(r"^hub_[0-9a-f]{16}$")
FINAL = ("done", "failed", "cancelled", "lost")
# which role a machine needs for each job type (None: any machine that runs AI)
JOB_ROLE = {"selftest": None, "checksum": None, "image": "image", "video": "video", "transcribe": "voice",
            "take": "voice", "story-writer": "story", "story-draft": "story",
            "story-review": "story", "agent": None}
WAKE_LEASE_MIN = 10              # after a wake: holds the machine up until its job starts (M18 "ai-wake")


def _now():
    return datetime.datetime.now().isoformat(timespec="seconds")


def _gib(mib):
    return f"{mib / 1024:.1f} GB"


def local_node():
    return {"name": socket.gethostname(), "host": "127.0.0.1", "port": lan.PORT, "mac": ""}


def _slot_word(slot):
    return "slot for light (no-AI) jobs" if slot == "light" else slot.upper()


def judge(node, info, jtype, params):
    """(rank, why) for one machine. rank: 0 awake + free slot, 1 awake + queue, 2 asleep (wake it), None: can't.
    info: its /v1/info, or None if it didn't answer."""
    name = node.get("name") or node["host"]
    jt = jobs_mod.TYPES[jtype]
    if info is None:
        if not node.get("mac"):
            return None, f"{name} doesn't answer and its MAC isn't known, so it can't be woken"
        known = node.get("roles")
        need = JOB_ROLE.get(jtype)
        if known is not None and need and need not in known:
            return None, f"{name} doesn't have the {need} role"
        if jtype == "agent" and params.get("project") not in (node.get("projects") or []):
            return None, f"{name} is asleep and isn't known to have the project {params.get('project')}"
        return 2, f"{name} is asleep: it will be woken"
    rl = info.get("roles") or []
    if "hub" in rl:
        return None, f"{name} is the hub and runs no AI"
    if jtype == "agent" and params.get("project") not in (info.get("projects") or []):
        return None, f"{name} has no project named {params.get('project')}"
    need = JOB_ROLE.get(jtype)
    if need and need not in rl:
        return None, f"{name} doesn't have the {need} role"
    jf = info.get("jobs") or {}
    if jtype not in (jf.get("types") or []):
        return None, (f"{name}'s AIStation daemon is too old for {jtype} jobs (update it, then restart its daemon: "
                      f"systemctl --user restart aistationd)")
    slot = jobs_mod.slot_of(jt, params)
    if slot in jobs_mod.AI_SLOTS and not (info.get("caps") or {}).get(slot):
        return None, f"{name} runs no AI on its {slot.upper()}"
    if jt.tool and jt.tool not in (info.get("tools") or []):
        return None, f"{jt.tool} isn't installed on {name}"
    need_mib = getattr(jt, "vram_mib", 0)
    g = info.get("gpu")
    if slot == "gpu" and need_mib and g and g.get("total_mib"):
        free = g["total_mib"] - g["used_mib"]
        if free < need_mib:
            si = info.get("stand_in") or {}
            why = (f"standing in for {si['for']}: counted as its {_gib(si['vram_mib'])}" if si.get("vram_mib")
                   else "a game or model?")
            return None, f"{name} has only {_gib(free)} VRAM free, the job needs {_gib(need_mib)} ({why})"
    busy = jf.get("busy") or {}
    held = (info.get("loaded") or {}).get(slot) or {}
    if busy.get(slot):
        return 1, f"{name}'s {_slot_word(slot)} is busy with another job: it will queue"
    if held:
        return 1, f"{name}'s {slot.upper()} holds {', '.join(held)}: the job waits until it's unloaded"
    return 0, f"{name} is awake with a free {_slot_word(slot)}"


class Router:
    def __init__(self, store=None, secret=None, nodes_fn=None, client_fn=None, wake_fn=None, poll=2.0,
                 floor_gb=FLOOR_GB, lost_after=LOST_AFTER):
        self.store = store or team.STATE / "hub"
        self.store.mkdir(parents=True, exist_ok=True)
        self.secret = secret if secret is not None else lan.load_secret()
        self.nodes_fn = nodes_fn or (lambda: [local_node()] + nodes.load())
        self.client_fn = client_fn or (lambda n: NodeClient(n["host"], n.get("port", lan.PORT), self.secret))
        self.wake_fn = wake_fn or (lambda cl, mac: power.wake_and_wait(cl, mac))
        self.poll, self.floor_gb, self.lost_after = poll, floor_gb, lost_after
        self.lock = threading.Lock()
        self.cancel_wanted = set()
        self.stopped = False
        self._resume()

    def close(self):
        """Stops following jobs (they continue on their machines; a new Router picks them up again)."""
        self.stopped = True

    # ---------- ledger ----------
    def _dir(self, hid):
        if not ID_RE.match(hid or ""):
            raise KeyError(hid)
        return self.store / hid

    def get(self, hid):
        try:
            return json.loads((self._dir(hid) / "job.json").read_text())
        except (OSError, ValueError):
            raise KeyError(hid) from None

    def _write(self, job):
        d = self._dir(job["id"])
        tmp = d / "job.json.tmp"
        tmp.write_text(json.dumps(job, indent=2))
        os.replace(tmp, d / "job.json")

    def _update(self, hid, **kv):
        with self.lock:
            job = self.get(hid)
            if job["state"] in FINAL and kv.get("state") not in (None, *FINAL):
                return job                     # never revive a finished job
            job.update(kv)
            self._write(job)
            return job

    def list(self, limit=50):
        out = []
        for d in sorted(self.store.glob("hub_*"), key=lambda p: p.stat().st_mtime, reverse=True)[:limit]:
            try:
                out.append(json.loads((d / "job.json").read_text()))
            except (OSError, ValueError):
                pass
        return out

    def _resume(self):
        """After a restart: keep following jobs already sent to a machine; earlier ones are lost."""
        for d in self.store.glob("hub_*"):
            try:
                job = json.loads((d / "job.json").read_text())
            except (OSError, ValueError):
                continue
            if job.get("state") in FINAL:
                continue
            if job.get("node_job") and job.get("node"):
                threading.Thread(target=self._follow, args=(job["id"],), daemon=True).start()
            else:
                job.update(state="lost", ended=_now(), reason="the hub restarted before the job was sent")
                self._write(job)

    # ---------- asking ----------
    def choose(self, jtype, params):
        """(best node, its info, why) or raises LookupError with every machine's reason."""
        best, why_not = None, []
        for n in self.nodes_fn():
            try:
                info = self.client_fn(n).info()
                if n.get("host") != "127.0.0.1":
                    nodes.remember(n["host"], n.get("port", lan.PORT), roles=info.get("roles"),
                                   mac=(info.get("iface") or {}).get("mac"), projects=info.get("projects"))
            except NodeError:
                info = None
            rank, why = judge(n, info, jtype, params)
            if rank is None:
                why_not.append(why)
            elif best is None or rank < best[0]:
                best = (rank, n, info, why)
        if best is None:
            raise LookupError("no machine can do this now: " + "; ".join(why_not or ["no machines known"]))
        return best[1], best[2], best[3]

    def survey(self, types=None):
        """Which machine could take each job type right now, asking every machine once (nothing is sent or woken):
        {type: {"ok": bool, "best": why for the best machine | None, "why_not": [every other reason]}}."""
        infos = []
        for n in self.nodes_fn():
            try:
                infos.append((n, self.client_fn(n).info()))
            except NodeError:
                infos.append((n, None))
        out = {}
        for jtype in types or sorted(jobs_mod.TYPES):
            best, why_not = None, []
            for n, info in infos:
                if jtype == "agent":              # judged per machine with its own projects: they're named
                    have = (info or {}).get("projects") or n.get("projects") or []
                    rank, why = judge(n, info, jtype, {"project": have[0] if have else None})
                    if rank is not None:
                        why += f" (its projects: {', '.join(have)})"
                        if best is not None:      # every machine that can is listed, not just the best
                            best = (min(best[0], rank), best[1] + "; " + why)
                            continue
                    elif not have:
                        why = f"{n.get('name') or n['host']} has no projects AIStation knows"
                else:
                    rank, why = judge(n, info, jtype, {})
                if rank is None:
                    why_not.append(why)
                elif best is None or rank < best[0]:
                    best = (rank, why)
            out[jtype] = {"ok": best is not None, "best": best[1] if best else None, "why_not": why_not}
        return out

    def ask(self, jtype, params=None, dest=None, who="", inputs=None, move=False):
        """Records a request and starts it in the background. Returns the hub job (or raises ValueError /
        LookupError / OSError with the reason). inputs: {key: file path}, copied (or moved) into the request and
        sent on to the machine that runs it once it is awake."""
        jt = jobs_mod.TYPES.get(jtype)
        if jt is None:
            raise ValueError(f"no job type {jtype!r} (types: {', '.join(sorted(jobs_mod.TYPES))})")
        params = jt.check(dict(params or {}))
        inputs = jobs_mod.check_inputs(jt, inputs)
        free_gb = shutil.disk_usage(self.store).free / 1e9
        if free_gb < self.floor_gb:
            raise OSError(f"the hub's store has only {free_gb:.0f} GB free (it keeps {self.floor_gb} GB spare); "
                          f"clean up or add a disk")
        node, info, why = self.choose(jtype, params)
        hid = "hub_" + secrets.token_hex(8)
        (self.store / hid / "out").mkdir(parents=True)
        names = {}
        try:
            for k, src in inputs.items():
                (self.store / hid / "in").mkdir(exist_ok=True)
                names[k] = jobs_mod.safe_name(os.path.basename(src), k)
                (shutil.move if move else shutil.copyfile)(src, self.store / hid / "in" / names[k])
        except OSError:
            shutil.rmtree(self.store / hid, ignore_errors=True)
            raise
        job = {"id": hid, "type": jtype, "params": params, "dest": dest, "from": who, "state": "queued",
               "reason": why, "progress": 0, "node": node, "node_job": None, "node_boot": None,
               "created": _now(), "ended": None, "outputs": [], "inputs": names}
        with self.lock:
            self._write(job)
        team.log(f"hub: {hid} {jtype} from {who or 'here'} -> {node.get('name')} ({why})")
        threading.Thread(target=self._run, args=(hid, info), daemon=True).start()
        return job

    def cancel(self, hid):
        job = self.get(hid)
        if job["state"] in FINAL:
            return job
        self.cancel_wanted.add(hid)
        if job.get("node_job"):
            try:
                self.client_fn(job["node"]).cancel(job["node_job"])
            except NodeError:
                pass
        if not job.get("node_job"):
            return self._update(hid, state="cancelled", ended=_now(), reason="cancelled before it was sent")
        return self.get(hid)

    def file_path(self, hid, name):
        job = self.get(hid)
        if name not in {o["name"] for o in job.get("outputs", [])} or not jobs_mod.NAME_RE.match(name or ""):
            raise KeyError(name)
        p = self._dir(hid) / "out" / name
        if not p.is_file():
            raise KeyError(name)
        return p

    def cleanup(self, days=KEEP_DAYS):
        cut, n = time.time() - days * 86400, 0
        for d in self.store.glob("hub_*"):
            try:
                job = json.loads((d / "job.json").read_text())
            except (OSError, ValueError):
                continue
            if job.get("state") in FINAL and (d / "job.json").stat().st_mtime < cut:
                shutil.rmtree(d, ignore_errors=True)
                n += 1
        if n:
            team.log(f"hub: cleaned up {n} result(s) older than {days} days")
        return n

    # ---------- the work ----------
    def _fail(self, hid, state, why):
        self._update(hid, state=state, ended=_now(), reason=why)
        team.log(f"hub: {hid} {state}: {why}")

    def _run(self, hid, info):
        job = self.get(hid)
        node, name = job["node"], job["node"].get("name") or job["node"]["host"]
        cl = self.client_fn(node)
        try:
            if info is None:
                self._update(hid, state="waking", reason=f"waking {name}")
                if not self.wake_fn(cl, node.get("mac")):
                    return self._fail(hid, "failed", f"{name} didn't wake in 2 minutes (check its Wake-on-LAN)")
                try:            # M18: marks the machine as woken for work, so it may sleep again after the work
                    cl.lease(WAKE_LEASE_MIN, note=f"ai-wake: {job.get('from') or 'hub'}"[:80])
                except NodeError as e:
                    team.log(f"hub: {name} woke but took no ai-wake lease ({e}); it won't sleep on its own")
            if hid in self.cancel_wanted:
                return self._fail(hid, "cancelled", "cancelled before it was sent")
            ups = {}
            for k, n in (job.get("inputs") or {}).items():
                self._update(hid, reason=f"sending {n} to {name}")
                ups[k] = cl.upload(self._dir(hid) / "in" / n)["upload"]
            nj = cl.submit(job["type"], job["params"], dest=job.get("dest"), inputs=ups)
        except (NodeError, RuntimeError) as e:
            return self._fail(hid, "failed", f"couldn't send it to {name}: {e}")
        self._update(hid, state="running", node_job=nj["id"], node_boot=nj.get("boot"),
                     reason=f"sent to {name}")
        if hid in self.cancel_wanted:                       # cancel came while sending
            try:
                cl.cancel(nj["id"])
            except NodeError:
                pass
        self._follow(hid)

    def _follow(self, hid):
        job = self.get(hid)
        node, name = job["node"], job["node"].get("name") or job["node"]["host"]
        cl = self.client_fn(node)
        silent_since = None
        while not self.stopped:
            try:
                nj = cl.job(job["node_job"])
                silent_since = None
            except NodeError as e:
                if e.code == 404:
                    return self._fail(hid, "lost", f"{name} no longer has the job")
                silent_since = silent_since or time.monotonic()
                if time.monotonic() - silent_since > self.lost_after:
                    return self._fail(hid, "lost", f"{name} stopped answering for {self.lost_after // 60} min")
                time.sleep(self.poll)
                continue
            st = nj["state"]
            if st in ("queued", "running"):
                why = nj.get("reason") or (f"running on {name}" if st == "running" else f"queued on {name}")
                cur = self.get(hid)
                if cur["state"] in FINAL:
                    return
                if (cur.get("reason"), cur.get("progress")) != (why, nj.get("progress", 0)):
                    self._update(hid, reason=why, progress=nj.get("progress", 0), eta_s=nj.get("eta_s"))
                time.sleep(self.poll)
                continue
            if st != "done":
                return self._fail(hid, st if st in FINAL else "failed", f"on {name}: {nj.get('reason') or st}")
            with self.lock:                                 # only one follower copies the result
                cur = self.get(hid)
                if cur["state"] in FINAL or cur["state"] == "collecting":
                    return
                cur.update(state="collecting", reason=f"copying the result from {name}")
                self._write(cur)
            got = []
            try:
                for o in nj["outputs"]:
                    p = cl.download(nj["id"], o, self._dir(hid) / "out")
                    got.append({"name": p.name, "size": o["size"], "sha256": o["sha256"]})
            except NodeError as e:
                return self._fail(hid, "failed", f"the result from {name} couldn't be copied: {e}")
            self._update(hid, state="done", ended=_now(), progress=100, outputs=got,
                         reason=f"made on {name}")
            team.log(f"hub: {hid} done on {name} ({len(got)} file(s))")
            return
