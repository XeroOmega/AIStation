"""Input files sent to this machine for a job (M12: e.g. a voice take). No size limit of their own (a job type caps
what it accepts), but this machine keeps a free-space reserve.

Signing: a whole stream can't be signed the usual way (the signature covers the body's hash within a 30 s window).
So the client signs a small upload header {name, size, sha256} (sent as X-AIS-Upload); the daemon checks that
signature first, then streams the body to a .part file while hashing, and keeps it only if size and sha256 match.
Files: state/uploads/<upload id>/<name>. A job takes its upload (moved into the job); unused ones go after a day.
"""
import hashlib
import json
import os
import re
import secrets
import shutil
import time

from . import roles, team

DIR = team.STATE / "uploads"
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,120}$")
ID_RE = re.compile(r"^up_[0-9a-f]{16}$")
HEX_RE = re.compile(r"^[0-9a-f]{64}$")
CHUNK = 1 << 20


class UploadError(Exception):
    def __init__(self, code, text):
        super().__init__(text)
        self.code = code


def reserve_gb():
    return 50 if "hub" in roles.roles() else 5


def parse_meta(raw):
    """{name, size, sha256} from the X-AIS-Upload header, or UploadError 400."""
    try:
        m = json.loads(raw)
        name, size, sha = m["name"], m["size"], m["sha256"]
    except (ValueError, KeyError, TypeError):
        raise UploadError(400, "bad upload header (needs name, size, sha256)") from None
    if not (isinstance(name, str) and NAME_RE.match(name)):
        raise UploadError(400, "bad file name (letters, digits, . _ - only)")
    if not (isinstance(size, int) and size >= 0):
        raise UploadError(400, "bad size")
    if not (isinstance(sha, str) and HEX_RE.match(sha)):
        raise UploadError(400, "bad sha256")
    return {"name": name, "size": size, "sha256": sha}


def room_for(size, base=None):
    """Raises UploadError 507 (with the reason) if `size` bytes don't fit next to the reserve."""
    base = base or DIR
    base.mkdir(parents=True, exist_ok=True)
    free = shutil.disk_usage(base).free
    if free < size + reserve_gb() * 1e9:
        raise UploadError(507, f"not enough space here for {size / 1e9:.1f} GB (only {free / 1e9:.0f} GB "
                               f"free, {reserve_gb()} GB is kept spare)")


def receive(stream, meta, base=None):
    """Reads exactly meta["size"] bytes from `stream` into a new upload. Returns {upload, name, size, sha256}."""
    base = base or DIR
    room_for(meta["size"], base)
    uid = "up_" + secrets.token_hex(8)
    d = base / uid
    d.mkdir()
    part = d / (meta["name"] + ".part")
    h, left = hashlib.sha256(), meta["size"]
    try:
        with open(part, "xb") as f:
            while left > 0:
                chunk = stream.read(min(CHUNK, left))
                if not chunk:
                    raise UploadError(400, f"the upload broke off ({meta['size'] - left} of {meta['size']} bytes)")
                h.update(chunk)
                f.write(chunk)
                left -= len(chunk)
        if h.hexdigest() != meta["sha256"]:
            raise UploadError(400, "the file arrived damaged (wrong checksum); nothing was kept")
        os.replace(part, d / meta["name"])
    except BaseException:
        shutil.rmtree(d, ignore_errors=True)
        raise
    team.log(f"uploads: {uid} {meta['name']} ({meta['size']} bytes) received")
    return {"upload": uid, **meta}


def path(uid, base=None):
    """The file of an upload, or KeyError."""
    base = base or DIR
    if not ID_RE.match(uid or ""):
        raise KeyError(uid)
    files = [p for p in (base / uid).glob("*") if p.is_file() and not p.name.endswith(".part")]
    if len(files) != 1:
        raise KeyError(uid)
    return files[0]


def discard(uid, base=None):
    base = base or DIR
    if ID_RE.match(uid or ""):
        shutil.rmtree(base / uid, ignore_errors=True)


def cleanup(hours=24, base=None):
    """Deletes uploads no job took within `hours`."""
    base = base or DIR
    cut, n = time.time() - hours * 3600, 0
    for d in base.glob("up_*") if base.is_dir() else []:
        if d.stat().st_mtime < cut:
            shutil.rmtree(d, ignore_errors=True)
            n += 1
    return n
