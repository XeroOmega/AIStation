"""User profiles (M17): made per installation, never in the code. Each has a home machine (its projects live there),
a PIN, its projects, its recent OpenCode sessions and its preferences (face, Ask folder).

Files: state/profiles/<id>.json on every machine; the hub's copy is the shared one (sync() merges: the newer
"updated" wins per profile). The PIN is a salted scrypt hash, checked on the machine where it's typed: the PIN
itself never crosses the LAN. 5 wrong tries -> 60 s wait. A lock against mix-ups, not strong security.
"""
import datetime
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time

from . import team

DIR = team.STATE / "profiles"
ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,30}$")
PIN_RE = re.compile(r"^\d{4,8}$")
MAX_SESSIONS = 20
TRIES, WAIT = 5, 60
_fails = {}                          # id -> (count, since)
_lock = threading.Lock()


def _now():
    return datetime.datetime.now().isoformat(timespec="seconds")


def slug(name):
    s = re.sub(r"[^a-z0-9_-]+", "-", name.strip().lower()).strip("-")[:31]
    if not ID_RE.match(s):
        raise ValueError(f"{name!r} can't be a profile name (use letters and numbers)")
    return s


def _path(pid):
    if not ID_RE.match(pid or ""):
        raise KeyError(pid)
    return DIR / f"{pid}.json"


def _valid(p):
    return isinstance(p, dict) and ID_RE.match(str(p.get("id", ""))) and isinstance(p.get("name"), str)


def _record(pid):
    """The stored record, a live profile or a deletion marker, or KeyError."""
    try:
        p = json.loads(_path(pid).read_text())
    except (OSError, ValueError):
        raise KeyError(pid) from None
    if not _valid(p):
        raise KeyError(pid)
    return p


def get(pid):
    p = _record(pid)
    if p.get("deleted"):
        raise KeyError(pid)
    return p


def records():
    """Every stored record, deletion markers included (what sync sends)."""
    out = []
    for f in sorted(DIR.glob("*.json")) if DIR.is_dir() else []:
        try:
            p = json.loads(f.read_text())
            if _valid(p) and f.stem == p["id"]:
                out.append(p)
        except (OSError, ValueError):
            pass
    return out


def all_profiles():
    return [p for p in records() if not p.get("deleted")]


def _save(p, touch=True):
    if touch:
        p["updated"] = datetime.datetime.now().isoformat(timespec="microseconds")   # orders quick changes
    DIR.mkdir(parents=True, exist_ok=True)
    path = _path(p["id"])
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(p, indent=2) + "\n")
    os.replace(tmp, path)
    return p


def add(name, home):
    pid = slug(name)
    try:
        get(pid)
        raise ValueError(f"there is already a profile {name!r}")
    except KeyError:
        pass                                     # free, or deleted earlier (re-adding makes a new one)
    if not isinstance(home, str) or not home.strip():
        raise ValueError("a profile needs a home machine (where its projects live)")
    p = {"id": pid, "name": name.strip(), "home": home.strip(), "pin": None, "projects": [], "sessions": [],
         "prefs": {}, "created": _now()}
    team.log(f"profiles: added {p['name']} (home {p['home']})")
    return _save(p)


def remove(pid, pin=None):
    """Deletes a profile everywhere (a deletion marker syncs like a change). Needs its PIN if it has one.
    Only the profile is deleted: the person's project folders and files are never touched."""
    p = get(pid)
    if p.get("pin") and not check_pin(pid, pin or ""):
        raise PermissionError("wrong PIN")
    _save({"id": p["id"], "name": p["name"], "deleted": True})
    team.log(f"profiles: deleted {p['name']} (its {len(p['projects'])} project folder(s) were not touched)")


# ---------- PIN ----------
def _hash(pin, salt):
    return hashlib.scrypt(pin.encode(), salt=bytes.fromhex(salt), n=2 ** 14, r=8, p=1, dklen=32).hex()


def set_pin(pid, pin, old=None):
    """Sets the PIN (first time: no old one needed; later: the old PIN must be given)."""
    p = get(pid)
    if p.get("pin") and not check_pin(pid, old or ""):
        raise PermissionError("the old PIN is wrong")
    if not PIN_RE.match(pin or ""):
        raise ValueError("a PIN is 4 to 8 digits")
    salt = secrets.token_hex(16)
    p["pin"] = {"salt": salt, "hash": _hash(pin, salt)}
    _save(p)
    team.log(f"profiles: PIN set for {p['name']}")


def wait_left(pid):
    with _lock:
        n, since = _fails.get(pid, (0, 0))
        return max(0, int(since + WAIT - time.monotonic())) if n >= TRIES else 0


def check_pin(pid, pin):
    """True if right. Raises PermissionError while waiting after too many wrong tries."""
    left = wait_left(pid)
    if left:
        raise PermissionError(f"too many wrong PINs: wait {left} s")
    p = get(pid)
    if not p.get("pin"):
        return True                      # no PIN yet: the first use sets one
    ok = hmac.compare_digest(_hash(pin or "", p["pin"]["salt"]), p["pin"]["hash"])
    with _lock:
        if ok:
            _fails.pop(pid, None)
        else:
            n, _ = _fails.get(pid, (0, 0))
            _fails[pid] = (n + 1, time.monotonic())
    return ok


# ---------- what a profile holds ----------
def add_project(pid, name, machine, path):
    p = get(pid)
    p["projects"] = [x for x in p["projects"] if not (x["machine"] == machine and x["path"] == path)]
    p["projects"].append({"name": name, "machine": machine, "path": path, "added": _now()})
    return _save(p)


def remove_project(pid, machine, path):
    p = get(pid)
    p["projects"] = [x for x in p["projects"] if not (x["machine"] == machine and x["path"] == path)]
    return _save(p)


def note_session(pid, machine, sid, title="", project=""):
    """Puts an OpenCode session at the top of the profile's recent list (newest MAX_SESSIONS kept)."""
    p = get(pid)
    rest = [s for s in p["sessions"] if not (s["machine"] == machine and s["id"] == sid)]
    p["sessions"] = ([{"machine": machine, "id": sid, "title": title, "project": project, "time": _now()}]
                     + rest)[:MAX_SESSIONS]
    return _save(p)


def set_pref(pid, key, value):
    p = get(pid)
    p.setdefault("prefs", {})[key] = value
    return _save(p)


# ---------- sync with the hub ----------
def merge(theirs):
    """Takes the profiles another copy has; a newer "updated" wins. Returns the ids changed here."""
    changed = []
    for p in theirs or []:
        if not _valid(p):
            continue
        try:
            mine = _record(p["id"])
        except KeyError:
            mine = None
        if mine is None or str(p.get("updated", "")) > str(mine.get("updated", "")):
            _save(p, touch=False)
            changed.append(p["id"])
    return changed


def sync(client):
    """Two-way with the hub (a NodeClient). Returns a short note; never raises for a missing hub."""
    try:
        theirs = client.profiles()
        got = merge(theirs)
        known = {p["id"]: p.get("updated", "") for p in theirs}
        sent = [p for p in records() if str(p.get("updated", "")) > str(known.get(p["id"], ""))]
        if sent:
            client.put_profiles(sent)
        from . import command
        note = command.settle(client)
        return f"profiles synced ({len(got)} in, {len(sent)} out)" + (f"; {note}" if note else "")
    except Exception as e:
        return f"profiles not synced: {e}"
