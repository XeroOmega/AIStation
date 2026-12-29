"""Power: keep this machine awake while it's working, let it sleep when it's done; wake other machines (WoL).

Awake rule (checked every POLL seconds by the daemon): "busy" while any model is loaded on either Ollama, a load is
running, or a stay-awake lease is held. While busy, a systemd-inhibit block on sleep + idle is held; once nothing has
been busy for idle_minutes (state/config.json, default 10), it's released and normal power saving comes back.
The block is a child process that dies with the daemon (PR_SET_PDEATHSIG, and systemd stops the whole service group),
so a crash can't leave the machine unable to sleep.

After work (M18): a machine the hub WOKE for work (it took an "ai-wake" lease) goes back to sleep once no job has
run and no lease has been held for sleep_after_work_minutes (default 30; 0 = never): its models are unloaded, the
block is released, and it suspends. The "woken for work" mark ends when it suspends, when someone uses the machine
(user_active), and when the daemon restarts; so a machine its user woke or is using is never put to sleep.
Loaded models don't count as work here (Ollama keeps them a while after a job); they are unloaded before sleeping.
"""
import ctypes
import json
import pathlib
import re
import secrets
import signal
import socket
import subprocess
import threading
import time

from . import lan, team

CONFIG = team.STATE / "config.json"
POLL = 15
DEFAULTS = {"idle_minutes": 10, "block_sleep": True, "sleep_after_work_minutes": 30}
MAX_LEASE_MIN = 240
MAC_RE = re.compile(r"^[0-9a-fA-F]{2}([:-][0-9a-fA-F]{2}){5}$")


def settings():
    try:
        data = json.loads(CONFIG.read_text())
        if not isinstance(data, dict):
            data = {}
    except (OSError, ValueError):
        data = {}
    out = dict(DEFAULTS)
    if isinstance(data.get("idle_minutes"), (int, float)) and 0 <= data["idle_minutes"] <= 24 * 60:
        out["idle_minutes"] = data["idle_minutes"]
    v = data.get("sleep_after_work_minutes")
    if isinstance(v, (int, float)) and not isinstance(v, bool) and 0 <= v <= 24 * 60:
        out["sleep_after_work_minutes"] = v
    if isinstance(data.get("block_sleep"), bool):
        out["block_sleep"] = data["block_sleep"]
    return out


# ---------- Wake-on-LAN ----------
def magic_packet(mac):
    if not MAC_RE.match(mac or ""):
        raise ValueError(f"not a MAC address: {mac!r}")
    raw = bytes.fromhex(re.sub(r"[:-]", "", mac))
    return b"\xff" * 6 + raw * 16


def broadcasts():
    """Where to send a magic packet: the LAN's own broadcast address (from `ip`) and 255.255.255.255."""
    out = []
    iface = lan.default_iface()
    if iface:
        try:
            text = subprocess.run(["ip", "-4", "-o", "addr", "show", "dev", iface], capture_output=True, text=True,
                                  timeout=3).stdout
            m = re.search(r"\bbrd (\d+\.\d+\.\d+\.\d+)", text)
            if m and lan.is_lan(m.group(1)):          # e.g. 192.168.1.255 (private, so LAN only)
                out.append(m.group(1))
        except (OSError, subprocess.SubprocessError):
            pass
    out.append("255.255.255.255")
    return out


def send_wol(mac, targets=None, ports=(9, 7)):
    """Sends the magic packet for `mac` (broadcast on the LAN only). Returns where it went."""
    pkt = magic_packet(mac)
    sent = []
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    try:
        for t in targets or broadcasts():
            for p in ports:
                try:
                    s.sendto(pkt, (t, p))
                    sent.append(f"{t}:{p}")
                except OSError:
                    pass
    finally:
        s.close()
    if not sent:
        raise RuntimeError("couldn't send the wake packet")
    return sent


def wake_and_wait(client, mac, timeout=120, every=3, sleep=time.sleep, progress=lambda text: None):
    """Wakes the node behind `client` (a NodeClient) if it doesn't answer, and waits until its daemon does.

    Returns True once it answers (at once if it was already awake); False after `timeout` seconds."""
    if client.ping(timeout=2):
        return True
    if not mac:
        raise RuntimeError(f"{client.host} doesn't answer and its MAC isn't known, so it can't be woken")
    send_wol(mac)
    team.log(f"power: sent wake-on-LAN to {client.host} ({mac})")
    waited = 0
    while waited < timeout:
        sleep(every)
        waited += every
        progress(f"waiting for {client.host} to wake ... {waited}s")
        if waited % 15 == 0:
            send_wol(mac)                          # some cards miss the first packet while going down
        if client.ping(timeout=2):
            return True
    return False


# ---------- keeping this machine awake ----------
def _die_with_parent():
    try:
        ctypes.CDLL("libc.so.6", use_errno=True).prctl(1, signal.SIGTERM)    # PR_SET_PDEATHSIG
    except OSError:
        pass


class Inhibitor:
    """A systemd-inhibit block on sleep + idle, held by a child process."""

    def __init__(self, why="AIStation: models loaded or work in progress"):
        self.why, self.proc, self.error = why, None, None

    @property
    def held(self):
        return self.proc is not None and self.proc.poll() is None

    def acquire(self):
        if self.held:
            return True
        try:
            self.proc = subprocess.Popen(
                ["systemd-inhibit", "--what=sleep:idle", "--who=AIStation", f"--why={self.why}", "--mode=block",
                 "sleep", "infinity"], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
                preexec_fn=_die_with_parent)
            try:
                _, err = self.proc.communicate(timeout=1)       # still running after 1 s = the block is held
                self.error = (err or "").strip() or f"systemd-inhibit exited ({self.proc.returncode})"
                self.proc = None
                return False
            except subprocess.TimeoutExpired:
                self.error = None
                return True
        except OSError as e:
            self.proc, self.error = None, str(e)
            return False

    def release(self):
        if self.proc is not None:
            self.proc.terminate()
            try:
                self.proc.wait(5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
            self.proc = None


class Power:
    """The awake rule. `loaded()` -> {"gpu": {...}, "cpu": {...}}; clock and inhibitor are swappable for tests."""

    def __init__(self, loaded, inhibitor=None, clock=time.monotonic, config=settings, unload=None, sleep_now=None,
                 user_active=None):
        """unload(): unloads every model; sleep_now(): suspends (returns None or the reason it couldn't);
        user_active(): True while a person is using this machine. All three are for the after-work sleep."""
        self.loaded, self.clock, self.config = loaded, clock, config
        self.unload = unload or (lambda: None)
        self.sleep_now = sleep_now
        self.user_active = user_active or (lambda: False)
        self.woken_for_work = False      # set by an "ai-wake" lease; cleared on sleep / a user / a restart
        self.last_work = None            # last time a job ran or a lease was held
        self.pending = lambda: 0         # jobs queued / running here (set by the daemon once its jobs exist)
        self.inhibitor = inhibitor or Inhibitor()
        self.lock = threading.Lock()
        self.leases = {}                 # id -> (expires_at, note)
        self.running = 0                 # loads / tasks in progress
        self.last_busy = None
        self.reasons = []
        self.since = None

    # work in progress (a `with power.working():` around a load)
    def working(self):
        power = self

        class _W:
            def __enter__(self):
                with power.lock:
                    power.running += 1
                power.check()

            def __exit__(self, *a):
                with power.lock:
                    power.running -= 1
                    power.last_busy = power.last_work = power.clock()
        return _W()

    def lease(self, minutes, lease_id=None, note=""):
        """Holds the machine awake for `minutes` (renews an existing id; 0 ends it). Returns the id."""
        if not isinstance(minutes, (int, float)) or not 0 <= minutes <= MAX_LEASE_MIN:
            raise ValueError(f"minutes must be 0 to {MAX_LEASE_MIN}")
        with self.lock:
            lease_id = lease_id or secrets.token_hex(6)
            if minutes == 0:
                self.leases.pop(lease_id, None)
                self.last_busy = self.clock()
            else:
                self.leases[lease_id] = (self.clock() + minutes * 60, str(note)[:80])
                if str(note).startswith("ai-wake") and not self.woken_for_work:
                    self.woken_for_work = True
                    team.log("power: woken for work; will sleep again after the work")
        self.check()
        return lease_id

    def check(self):
        """Applies the rule now. Returns the state (also what /v1/power shows)."""
        now = self.clock()
        cfg = self.config()
        try:
            loaded = self.loaded()
        except Exception:
            loaded = {}
        with self.lock:
            for k, (end, _n) in list(self.leases.items()):
                if end <= now:
                    del self.leases[k]
                    self.last_busy = now
            reasons = [f"{m} loaded on the {slot.upper()}" for slot, ms in loaded.items() for m in ms]
            if self.running:
                reasons.append(f"{self.running} load(s) in progress")
            reasons += [f"lease {k}" + (f" ({n})" if n else "") for k, (_e, n) in self.leases.items()]
            if reasons:
                self.last_busy = now
            if self.running or self.leases:
                self.last_work = now
            grace = cfg["idle_minutes"] * 60
            idle_left = None
            if not reasons and self.last_busy is not None:
                idle_left = max(0, grace - (now - self.last_busy))
            want = cfg["block_sleep"] and (bool(reasons) or (idle_left is not None and idle_left > 0))
            self.reasons = reasons
        after = self._after_work(now, cfg)
        if after == "sleep":
            return self._sleep(now, cfg)
        if want and not self.inhibitor.held:
            if self.inhibitor.acquire():
                self.since = now
                team.log("power: blocking sleep (" + "; ".join(reasons or ["idle grace"]) + ")")
        elif not want and self.inhibitor.held:
            self.inhibitor.release()
            self.since = None
            team.log("power: sleep allowed again (idle)")
        return {"blocking": self.inhibitor.held, "reasons": reasons,
                "idle_left_s": None if idle_left is None else int(idle_left),
                "leases": {k: int(e - now) for k, (e, _n) in self.leases.items()},
                "error": self.inhibitor.error, "block_sleep": cfg["block_sleep"],
                "idle_minutes": cfg["idle_minutes"], "woken_for_work": self.woken_for_work,
                "sleep_after_work_left_s": after if isinstance(after, int) else None}

    def _after_work(self, now, cfg):
        """None (not woken for work / off), seconds left, or "sleep"."""
        if not self.woken_for_work:
            return None
        try:
            using = self.user_active()
        except Exception:
            using = True                         # unsure: never sleep under someone
        if using:
            with self.lock:
                self.woken_for_work = False
            team.log("power: someone is using this machine: it won't be put to sleep after the work")
            return None
        mins = cfg.get("sleep_after_work_minutes", DEFAULTS["sleep_after_work_minutes"])
        if not mins or self.sleep_now is None:
            return None
        try:
            queued = self.pending()
        except Exception:
            queued = 1                           # unsure: stay up
        with self.lock:
            if self.running or self.leases or queued:
                self.last_work = now
                return int(mins * 60)
            left = mins * 60 - (now - (self.last_work if self.last_work is not None else now))
        return "sleep" if left <= 0 else int(left)

    def _sleep(self, now, cfg):
        """The one-shot after-work sleep: unload, release the block, suspend. The mark ends first, so this runs
        once, and a machine woken later by its user isn't put back to sleep."""
        with self.lock:
            self.woken_for_work = False
            self.last_work = self.last_busy = None
        team.log("power: work done; unloading models and going to sleep")
        try:
            self.unload()
        except Exception as e:
            team.log(f"power: unloading before sleep failed: {e}")
        self.inhibitor.release()
        self.since = None
        why = None
        try:
            why = self.sleep_now()
        except Exception as e:
            why = str(e)
        if why:
            team.log(f"power: couldn't go to sleep: {why}")
        return {"blocking": False, "reasons": [], "idle_left_s": None, "leases": {}, "error": why,
                "block_sleep": cfg["block_sleep"], "idle_minutes": cfg["idle_minutes"], "woken_for_work": False,
                "sleep_after_work_left_s": None, "slept": not why}

    def run_forever(self, every=POLL, stop=None):
        stop = stop or threading.Event()
        while not stop.wait(every):
            try:
                self.check()
            except Exception as e:                    # never let the power thread die
                team.log(f"power: check failed: {e}")

    def close(self):
        self.inhibitor.release()


def unload_all():
    """Unloads every model from both Ollamas (before the after-work sleep)."""
    from . import ollama_api
    for host in (ollama_api.GPU, ollama_api.CPU):
        for name in ollama_api.loaded(host):
            ollama_api.unload(host, name)


def suspend():
    """Suspends this machine through logind (needs polkit to allow it; see setup/). None, or why it couldn't."""
    try:
        r = subprocess.run(["systemctl", "suspend"], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError) as e:
        return str(e)
    return None if r.returncode == 0 else (r.stderr.strip() or f"systemctl suspend exited {r.returncode}")



SESSION_PROPS = ("Id", "Name", "Class", "Type", "Remote", "Active", "State", "LockedHint", "IdleHint")


def parse_sessions(text):
    """`loginctl show-session ID... -p ...` output (Key=value lines, a blank line between sessions) -> dicts."""
    out, cur = [], {}
    for line in text.splitlines():
        if not line.strip():
            if cur:
                out.append(cur)
            cur = {}
        elif "=" in line:
            k, v = line.split("=", 1)
            cur[k.strip()] = v.strip()
    if cur:
        out.append(cur)
    return out


def in_use(sessions, at_keyboard=None):
    """Who is using this machine, from logind's sessions: [] = nobody. A person's session counts while it is
    unlocked and not idle: a local one only while it is the seat's active session; a remote one (SSH) while
    logind doesn't see it idle. Greeters, the lock screen's own session and services don't count.
    at_keyboard: what the compositor says (idlewatch: True / False), or None if it can't be asked. Some desktops
    (COSMIC) never tell logind they are locked or idle, so where the compositor answers, a local session also
    needs input since it went idle."""
    who = []
    for s in sessions:
        if s.get("Class") != "user" or s.get("State") == "closing":
            continue
        if s.get("LockedHint") == "yes" or s.get("IdleHint") == "yes":
            continue
        if s.get("Remote") != "yes" and (s.get("Active") != "yes" or at_keyboard is False):
            continue
        who.append(f"{s.get('Name', '?')} ({'remote' if s.get('Remote') == 'yes' else s.get('Type', 'local')})")
    return who


def _loginctl(*args):
    r = subprocess.run(["loginctl", "--no-pager", *args], capture_output=True, text=True, timeout=10)
    if r.returncode:
        raise OSError(r.stderr.strip() or f"loginctl exited {r.returncode}")
    return r.stdout


def user_active(watch=None):
    """True while a person is using this machine (logind + the compositor's idle info; M18 / M19). watch: an
    idlewatch.IdleWatch, or None. Raises when it can't tell: the after-work sleep then treats the machine as in
    use, so it never sleeps under someone."""
    ids = [line.split()[0] for line in _loginctl("list-sessions", "--no-legend").splitlines() if line.split()]
    if not ids:
        return False
    args = ["show-session", *ids]
    for p in SESSION_PROPS:
        args += ["-p", p]
    return bool(in_use(parse_sessions(_loginctl(*args)), watch.present() if watch else None))


def _start_time(pid="self"):
    """Field 22 of /proc/PID/stat (start time in clock ticks), as pkcheck's --process wants it."""
    text = pathlib.Path(f"/proc/{pid}/stat").read_text()
    return int(text[text.rindex(")") + 2:].split()[19])      # fields after "(comm)" start at field 3


def can_suspend(runner=subprocess.run):
    """Asks polkit whether THIS process (the daemon, outside any desktop session) may suspend without a password:
    True / False, or None if pkcheck isn't there. `man pkcheck`: exit 0 = authorized; the pid,start-time,uid form
    is the race-free one. Measured here because the rule's folder is readable by root only."""
    import os
    try:
        r = runner(["pkcheck", "--action-id", "org.freedesktop.login1.suspend", "--process",
                    f"{os.getpid()},{_start_time()},{os.getuid()}"], capture_output=True, text=True, timeout=10)
    except FileNotFoundError:
        return None
    except (OSError, subprocess.SubprocessError, ValueError):
        return False
    return r.returncode == 0
