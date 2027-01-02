"""Offline work (2027-01-01): the overnight queue as a tab. The queue itself (cards, Claude's fixed tests, the
builder + reviewer models, every try kept) runs in its own detached process from the queue folder; this module
only READS its state and starts / stops it:
- start: the queue's script, detached (it keeps running when the app closes), sleep blocked while it runs;
- stop safely: the STOP file (the queue stops before its next model call; a cut pass is run again on resume);
- stop now: the process group is ended at once; the card it was on shows "stopped" and resumes the same way.
First version: the developer's queue folder (.work/overnight of this checkout). Later (PLAN): per project,
selectable, AIStation picking the models, testing copies of the project.
"""
import json
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / ".work" / "overnight"
SCRIPT = "overnight10.py"                       # 2027-01-01: the new aifold variants, qualified both
_STARTED = []                                  # Popen handles of queues started here: polled, so no zombie is left


def _qdir(root):
    return Path(root) / "queue"


def _pid_alive(pid, script):
    try:
        cmd = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")
    except OSError:
        return False
    return any(c.endswith(script.encode()) for c in cmd)


def running(root=ROOT, script=SCRIPT):
    """The queue process's pid, or None."""
    for h in list(_STARTED):
        if h.poll() is not None:
            _STARTED.remove(h)
    pf = _qdir(root) / "pid"
    try:
        pid = int(pf.read_text().strip())
    except (OSError, ValueError):
        return None
    return pid if _pid_alive(pid, script) else None


def status(root=ROOT, script=SCRIPT, log_lines=12):
    """{"ready": bool (the folder and script exist), "running": pid|None, "stopping": bool,
    "cards": [{"card", "state", "passes", "approved"}] in queue order (not started: "pending"),
    "models": {"coder", "reviewer", "why"} or None, "log": [last lines], "done": bool}"""
    root = Path(root)
    q = _qdir(root)
    out = {"ready": (root / script).is_file(), "running": running(root, script), "stopping": (root / "STOP").exists(),
           "cards": [], "models": None, "log": [], "done": (q / "DONE").exists()}
    try:
        order = json.loads((root / "queue.json").read_text())
    except (OSError, ValueError):
        order = []
    try:
        state = json.loads((q / "state.json").read_text())
    except (OSError, ValueError):
        state = {}
    for c in order if isinstance(order, list) else []:
        name = c.get("card") if isinstance(c, dict) else None
        if not name:
            continue
        st = state.get(name) or {}
        out["cards"].append({"card": name, "state": st.get("state", "pending"), "passes": st.get("passes", 0),
                             "approved": st.get("approved", 0)})
    try:
        m = json.loads((q / "models.json").read_text())
        aif = bool(m.get("aifold"))
        out["models"] = {"coder": "aifold-coder-python" if aif else "gpt-oss-20b-32k",
                         "reviewer": "aifold-debugger-python" if aif else "qwen3.5:9b",
                         "why": f"qualifying: {(m.get('qualifying') or {}).get('tests', '?')}"}
    except (OSError, ValueError):
        pass
    try:
        out["log"] = (q / "overnight.log").read_text(errors="replace").splitlines()[-log_lines:]
    except OSError:
        pass
    # a DONE file from an earlier run doesn't count while cards are still pending (new ones were added)
    out["done"] = out["done"] and not any(c["state"] in ("pending", "waiting") for c in out["cards"])
    return out


def start(root=ROOT, script=SCRIPT, python=sys.executable):
    """Starts the queue (detached). (True, pid) or (False, the reason in words)."""
    root = Path(root)
    if not (root / script).is_file():
        return False, f"there is no queue here ({root / script} is missing)"
    if running(root, script):
        return False, "the queue is already running"
    (root / "STOP").unlink(missing_ok=True)
    q = _qdir(root)
    q.mkdir(parents=True, exist_ok=True)
    argv = [python, "-I", script]
    inhibit = shutil.which("systemd-inhibit")
    if inhibit:
        argv = [inhibit, "--what=sleep:idle", "--who=AIStation", "--why=offline work queue"] + argv
    with open(q / "run.out", "ab") as log:
        p = subprocess.Popen(argv, cwd=str(root), stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                             start_new_session=True)
    _STARTED.append(p)
    # systemd-inhibit runs the script as its child: remember the script's pid (it carries the script name)
    pid = p.pid
    for _ in range(20):
        kids = _children(p.pid)
        hit = next((k for k in [p.pid] + kids if _pid_alive(k, script)), None)
        if hit:
            pid = hit
            break
        time.sleep(0.05)
    (q / "pid").write_text(f"{pid}\n")
    return True, pid


def _children(pid):
    try:
        return [int(x) for x in Path(f"/proc/{pid}/task/{pid}/children").read_text().split()]
    except (OSError, ValueError):
        return []


def stop(root=ROOT):
    """Stop safely: the queue ends before its next model call."""
    (Path(root) / "STOP").touch()
    return True, "stopping before the next model call (a cut pass runs again on resume)"


def stop_now(root=ROOT, script=SCRIPT):
    """Ends the queue process group at once. (True, words) or (False, reason)."""
    pid = running(root, script)
    if not pid:
        return False, "the queue isn't running"
    try:
        os.killpg(os.getpgid(pid), signal.SIGTERM)
    except (ProcessLookupError, PermissionError) as e:
        return False, f"couldn't stop it: {e}"
    q = _qdir(root)
    try:
        state = json.loads((q / "state.json").read_text())
        for st in state.values():
            if str(st.get("state", "")).startswith("running"):
                st["state"] = "stopped now (resume runs that pass again)"
        tmp = q / "state.tmp"
        tmp.write_text(json.dumps(state, indent=1))
        tmp.replace(q / "state.json")
    except (OSError, ValueError):
        pass
    return True, "stopped"
