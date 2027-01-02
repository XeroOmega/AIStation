"""Updates (M16): every machine comes to the newest TAGGED release (vX.Y.Z) on GitHub, installed when it's idle.

- Only the hub talks to GitHub (the project's rule): every `HUB_EVERY` it asks for the repo's tags, downloads the
  newest release's archive (public repo: no token), checks it (one top folder, plain files only, no path tricks,
  its aistation/__init__.py says that version) and offers it to the LAN: /v1/update/info + /v1/update/file (signed).
- Every machine (the hub too) asks the hub every `NODE_EVERY`; a newer version is downloaded (size + sha256
  checked), unpacked to state/updates/new/, compiled, and only then copied over the code. The replaced files are
  backed up to state/backups/update-<old version>-<time>/. The daemon then restarts itself (systemd).
- Never updated automatically: a git checkout (a developer's copy: `.git` here), a machine whose setting
  "auto_update" is false (Settings), and a machine with a job running or queued (it's tried again later).
- Local builds (2027-01-01): the commander's git checkout can send its code straight to the hub
  (`aistationd.py --push-local`, after the full test suite passes; only from a checkout; the hub takes them only from
  machines in its setting "local_builds_from"). A build is "<version> build N": newer than <version> itself, older
  than the next version, so a GitHub release takes over again. The hub offers it like a release.
- Never touched: KEEP (state/, .ai/, .work/, dist/, ... : each machine's own data and notes).
The repo: setting "update_repo" ("owner/name"), else the UPDATE_REPO file shipped next to aistationd.py.
"""
import hashlib
import json
import os
import pathlib
import re
import shutil
import subprocess
import tarfile
import threading
import time
import urllib.error
import urllib.request

from . import __version__, roles, team

ROOT = pathlib.Path(__file__).resolve().parent.parent
HUB_DIR = team.STATE / "hub" / "updates"
MINE = team.STATE / "updates"
BACKUPS = team.STATE / "backups"
KEEP = {"state", ".work", "dist", ".ai", ".git", ".claude", ".opencode", "gpu-unlock", "__pycache__",
        "aistation-output", "handoff.md", "VISION.md", "AGENTS.md", "PLAN-multi-pc.md", "PROJECT_CONTEXT.md", "opencode.json",
        "opencode.jsonc", ".mcp.json"}
TAG_RE = re.compile(r"^v(\d+)\.(\d+)\.(\d+)$")
REPO_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})/[A-Za-z0-9._-]{1,100}$")
VERSION_RE = re.compile(r'^__version__\s*=\s*"([0-9]+\.[0-9]+\.[0-9]+)"', re.M)
MAX_ARCHIVE = 50 << 20            # bytes downloaded
MAX_UNPACKED = 200 << 20          # bytes after unpacking
HUB_EVERY = 6 * 3600
NODE_EVERY = 30 * 60
AGENT = "AIStation-updater"


class UpdateError(Exception):
    pass


def version_tuple(v):
    m = re.match(r"^v?(\d+)\.(\d+)\.(\d+)$", str(v or "").strip())
    return tuple(int(x) for x in m.groups()) if m else None


def newer(v, than=None):
    a, b = version_tuple(v), version_tuple(than or __version__)
    return bool(a and b and a > b)


def repo(root=ROOT):
    r = roles.setting("update_repo")
    if not r:
        try:
            r = (root / "UPDATE_REPO").read_text().strip()
        except OSError:
            r = None
    return r if isinstance(r, str) and REPO_RE.match(r) else None


def auto_on():
    return roles.setting("auto_update") is not False


def installed_version(root=ROOT):
    """The version of the code on disk now (a running app may still be the one before an update), or None."""
    try:
        m = re.search(r'^__version__ = "([^"]+)"', (root / "aistation" / "__init__.py").read_text(), re.M)
    except OSError:
        return None
    return m.group(1) if m else None


def status():
    """What the app's Settings page shows (state/updates/status.json)."""
    try:
        s = json.loads((MINE / "status.json").read_text())
        s = s if isinstance(s, dict) else {}
    except (OSError, ValueError):
        s = {}
    s["version"] = __version__
    return s


def _status(**kw):
    s = status()
    s.pop("installed", None)                       # only the round that installed says so
    s.update(kw, checked=time.strftime("%Y-%m-%d %H:%M"), at=time.time())
    MINE.mkdir(parents=True, exist_ok=True)
    tmp = MINE / "status.json.tmp"
    tmp.write_text(json.dumps(s, indent=2))
    os.replace(tmp, MINE / "status.json")
    return s


# --- the archive -------------------------------------------------------------------------------------------------
def build_of(o):
    b = (o or {}).get("build", 0)
    return b if isinstance(b, int) and not isinstance(b, bool) and b >= 0 else 0


def installed_build():
    """This machine's local-build number for its version (0: a release)."""
    try:
        b = json.loads((MINE / "build.json").read_text())
        return build_of(b) if b.get("version") == __version__ else 0
    except (OSError, ValueError, AttributeError):
        return 0


def newer_offer(o, version=None, build=None):
    """Is the hub's offer newer than what runs here? (version, build), a release being build 0."""
    have = version_tuple(version or __version__)
    got = version_tuple((o or {}).get("version"))
    mine = installed_build() if build is None else build
    return bool(got and have and (got, build_of(o)) > (have, mine))


def label(o):
    return f"{o.get('version')} build {build_of(o)}" if build_of(o) else str(o.get("version"))


def check_archive(path, want_version):
    """A release archive must: be a .tar.gz with ONE top folder, hold only folders and plain files (no links,
    devices, absolute paths or ..), stay under MAX_UNPACKED, have aistationd.py, and say `want_version` in
    aistation/__init__.py. Returns [(relative path, member)] of its files. Raises UpdateError."""
    try:
        tf = tarfile.open(path, "r:gz")
    except (tarfile.TarError, OSError) as e:
        raise UpdateError(f"the release archive is unreadable ({e})")
    with tf:
        files, tops, total = [], set(), 0
        for m in tf.getmembers():
            if m.type == tarfile.XGLTYPE or m.name == "pax_global_header":
                continue                               # GitHub's archive comment, not a file
            parts = pathlib.PurePosixPath(m.name).parts
            if not parts or m.name.startswith("/") or ".." in parts:
                raise UpdateError(f"the release archive has an unsafe path: {m.name!r}")
            if not (m.isfile() or m.isdir()):
                raise UpdateError(f"the release archive has a link or special file: {m.name!r}")
            tops.add(parts[0])
            if m.isfile() and len(parts) > 1:
                total += m.size
                files.append(("/".join(parts[1:]), m))
        if len(tops) != 1:
            raise UpdateError("the release archive must hold exactly one top folder")
        if total > MAX_UNPACKED:
            raise UpdateError(f"the release unpacks to {total >> 20} MB (more than {MAX_UNPACKED >> 20})")
        names = {n for n, _m in files}
        if "aistationd.py" not in names or "aistation/__init__.py" not in names:
            raise UpdateError("the release archive isn't AIStation (no aistationd.py / aistation/__init__.py)")
        init = tf.extractfile(dict(files)["aistation/__init__.py"]).read().decode(errors="replace")
        got = VERSION_RE.search(init)
        if not got or got.group(1) != str(want_version).lstrip("v"):
            raise UpdateError(f"the release says version {got.group(1) if got else '?'}, its tag says "
                              f"{want_version}: not installed")
        return files


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# --- the hub: GitHub -> the LAN ----------------------------------------------------------------------------------
def _open(url, timeout=30):
    req = urllib.request.Request(url, headers={"User-Agent": AGENT, "Accept": "application/vnd.github+json"})
    return urllib.request.urlopen(req, timeout=timeout)


def newest_tag(repo_name, opener=_open):
    """The highest vX.Y.Z tag of the repo, or None."""
    try:
        with opener(f"https://api.github.com/repos/{repo_name}/tags?per_page=100") as r:
            tags = json.load(r)
    except urllib.error.HTTPError as e:
        raise UpdateError(f"GitHub said {e.code} for {repo_name}" + (" (no such public repo?)" if e.code == 404
                                                                      else ""))
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise UpdateError(f"GitHub didn't answer ({getattr(e, 'reason', e)})")
    best = None
    for t in tags if isinstance(tags, list) else []:
        name = t.get("name") if isinstance(t, dict) else None
        if isinstance(name, str) and TAG_RE.match(name) and (best is None or
                                                              version_tuple(name) > version_tuple(best)):
            best = name
    return best


def offer():
    """The hub's offer to the LAN: {version, tag, name, size, sha256} or {}."""
    try:
        o = json.loads((HUB_DIR / "latest.json").read_text())
        return o if isinstance(o, dict) and (HUB_DIR / o.get("name", "-")).is_file() else {}
    except (OSError, ValueError):
        return {}


def offered_file(name):
    o = offer()
    if not o or name != o.get("name"):
        raise KeyError(name)
    return HUB_DIR / o["name"]


def poke_nodes(peers, client_fn):
    """Hub, after fetching a new release: tells every known machine that's awake to check now (asleep ones don't
    answer and get it at their next check). Never wakes a machine for it. Returns the names that took the poke."""
    took, threads, lock = [], [], threading.Lock()

    def one(n):
        try:
            client_fn(n).update_poke()
            with lock:
                took.append(n.get("name") or n["host"])
        except Exception as e:                     # asleep, an old version without the poke, or refused
            team.log(f"update: couldn't tell {n.get('name') or n['host']} ({e})")
    for n in peers:
        t = threading.Thread(target=one, args=(n,), daemon=True)
        t.start()
        threads.append(t)
    for t in threads:
        t.join(10)
    return sorted(took)


def hub_fetch(repo_name=None, opener=_open):
    """Hub only: brings the newest tagged release from GitHub (if it's not here yet). Returns a short note."""
    repo_name = repo_name or repo()
    if not repo_name:
        return "no update repo set (UPDATE_REPO / setting update_repo): updates are off"
    tag = newest_tag(repo_name, opener)
    if not tag:
        return f"{repo_name} has no vX.Y.Z tag yet"
    have = offer()
    if have.get("tag") == tag or (version_tuple(have.get("version")) or ()) > (version_tuple(tag) or ()) or (
            build_of(have) and version_tuple(have.get("version")) == version_tuple(tag)):
        return f"the hub already has {tag} (or a newer local build: {label(have)})" if have.get("tag") != tag \
            else f"the hub already has {tag}"
    HUB_DIR.mkdir(parents=True, exist_ok=True)
    name = f"AIStation-{tag}.tar.gz"
    part = HUB_DIR / (name + ".part")
    try:
        with opener(f"https://codeload.github.com/{repo_name}/tar.gz/refs/tags/{tag}", timeout=120) as r, \
                open(part, "wb") as f:
            got = 0
            for chunk in iter(lambda: r.read(1 << 20), b""):
                got += len(chunk)
                if got > MAX_ARCHIVE:
                    raise UpdateError(f"the {tag} archive is bigger than {MAX_ARCHIVE >> 20} MB")
                f.write(chunk)
        check_archive(part, tag)
    except (urllib.error.URLError, OSError) as e:
        part.unlink(missing_ok=True)
        raise UpdateError(f"downloading {tag} from GitHub broke off ({getattr(e, 'reason', e)})")
    except UpdateError:
        part.unlink(missing_ok=True)
        raise
    os.replace(part, HUB_DIR / name)
    o = {"version": tag.lstrip("v"), "tag": tag, "name": name, "size": (HUB_DIR / name).stat().st_size,
         "sha256": _sha256(HUB_DIR / name), "fetched": time.strftime("%Y-%m-%d %H:%M")}
    (HUB_DIR / "latest.json.tmp").write_text(json.dumps(o, indent=2))
    os.replace(HUB_DIR / "latest.json.tmp", HUB_DIR / "latest.json")
    for old in HUB_DIR.glob("AIStation-v*.tar.gz"):
        if old.name != name:
            old.unlink(missing_ok=True)
    team.log(f"update: the hub fetched {tag} from GitHub ({o['size']} bytes)")
    return f"the hub fetched {tag}"


def hub_take_local(path, version, build):
    """Hub: takes a local build (an uploaded archive) as its offer. Checked like a release; it must be newer than
    what the hub offers now. Returns the new offer. Raises UpdateError with the reason."""
    if not version_tuple(version) or not isinstance(build, int) or isinstance(build, bool) or build < 1:
        raise UpdateError("a local build needs a version X.Y.Z and a build number of 1 or more")
    have = offer()
    if have and not newer_offer({"version": version, "build": build}, have.get("version"), build_of(have)):
        raise UpdateError(f"the hub already offers {label(have)}: {version} build {build} isn't newer")
    if pathlib.Path(path).stat().st_size > MAX_ARCHIVE:
        raise UpdateError(f"the build is bigger than {MAX_ARCHIVE >> 20} MB")
    check_archive(path, version)
    HUB_DIR.mkdir(parents=True, exist_ok=True)
    name = f"AIStation-v{version}-b{build}.tar.gz"
    shutil.copyfile(path, HUB_DIR / (name + ".part"))
    os.replace(HUB_DIR / (name + ".part"), HUB_DIR / name)
    o = {"version": version, "build": build, "tag": f"v{version}+b{build}", "name": name, "local": True,
         "size": (HUB_DIR / name).stat().st_size, "sha256": _sha256(HUB_DIR / name),
         "fetched": time.strftime("%Y-%m-%d %H:%M")}
    (HUB_DIR / "latest.json.tmp").write_text(json.dumps(o, indent=2))
    os.replace(HUB_DIR / "latest.json.tmp", HUB_DIR / "latest.json")
    for old in HUB_DIR.glob("AIStation-v*.tar.gz"):
        if old.name != name:
            old.unlink(missing_ok=True)
    team.log(f"update: the hub took local build {version} build {build} ({o['size']} bytes)")
    return o


PACK_DIRS = ("aistation", "tests", "kit", "setup")     # untracked files are packed only from these


def pack_local(dest, root=ROOT, run=subprocess.run):
    """The commander's checkout -> a release-shaped archive at dest (one top folder; the tracked files plus new,
    not-ignored ones in PACK_DIRS; never KEEP). Raises UpdateError."""
    root = pathlib.Path(root)
    if not (root / ".git").exists():
        raise UpdateError("only a git checkout (the commander's working copy) sends local builds")

    def git(*args):
        r = run(["git", "-C", str(root), *args], capture_output=True, text=True, timeout=60)
        if r.returncode != 0:
            raise UpdateError(f"git {' '.join(args)} failed: {r.stderr.strip()[-200:]}")
        return [x for x in r.stdout.split("\0") if x]
    names = set(git("ls-files", "-z"))
    names |= {n for n in git("ls-files", "-z", "-o", "--exclude-standard")
              if pathlib.PurePosixPath(n).parts[0] in PACK_DIRS}
    names = sorted(n for n in names if pathlib.PurePosixPath(n).parts[0] not in KEEP
                   and "__pycache__" not in n and (root / n).is_file() and not (root / n).is_symlink())
    with tarfile.open(dest, "w:gz") as tf:
        for n in names:
            tf.add(root / n, arcname=f"AIStation-local/{n}", recursive=False)
    return names


# --- every machine: install ---------------------------------------------------------------------------------------
def why_not(root=ROOT, busy=lambda: None):
    """None if this machine may install an update now, else the exact reason."""
    if (root / ".git").exists():
        return "this folder is a git checkout (a developer's copy): update it with git, never automatically"
    if not auto_on():
        return "automatic updates are off (Settings)"
    try:
        b = busy()
    except Exception as e:
        b = f"can't tell if it's busy ({e})"
    return f"busy: {b}; tried again later" if b else None


def install(archive, version, root=ROOT):
    """Unpacks + compiles the release in state/updates/new/, backs up what it replaces, copies it over the code,
    removes files the PREVIOUS release had and this one dropped. Returns a short note. The caller restarts the
    daemon AFTER recording the result (a restart first would kill this process before it could say so)."""
    files = check_archive(archive, version)
    new = MINE / "new"
    shutil.rmtree(new, ignore_errors=True)
    new.mkdir(parents=True)
    with tarfile.open(archive, "r:gz") as tf:
        for rel, m in files:
            if pathlib.PurePosixPath(rel).parts[0] in KEEP:
                continue                               # never a machine's own data, even if a release had it
            dest = new / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            with tf.extractfile(m) as src, open(dest, "wb") as out:
                shutil.copyfileobj(src, out)
            os.chmod(dest, 0o755 if m.mode & 0o111 else 0o644)
    rels = sorted(str(p.relative_to(new)) for p in new.rglob("*") if p.is_file())
    for rel in rels:
        if rel.endswith(".py"):
            try:
                compile((new / rel).read_bytes(), rel, "exec")       # checks only; writes nothing
            except (SyntaxError, ValueError) as e:
                raise UpdateError(f"the release doesn't compile ({rel}: {e}); nothing was changed")
    try:
        before = json.loads((MINE / "manifest.json").read_text())
        before = before if isinstance(before, list) else []
    except (OSError, ValueError):
        before = []
    gone = [r for r in before if r not in rels and pathlib.PurePosixPath(r).parts[0] not in KEEP]
    backup = BACKUPS / f"update-{__version__}-{time.strftime('%Y%m%d-%H%M%S')}"
    for rel in rels + gone:
        cur = root / rel
        if cur.is_file():
            (backup / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(cur, backup / rel)
    for rel in rels:
        dest = root / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(dest.name + ".aistation-update")
        shutil.copy2(new / rel, tmp)
        os.replace(tmp, dest)                          # each file swaps at once
    for rel in gone:
        (root / rel).unlink(missing_ok=True)
    (MINE / "manifest.json").write_text(json.dumps(rels))
    shutil.rmtree(new, ignore_errors=True)
    team.log(f"update: installed {version} over {__version__} ({len(rels)} files, {len(gone)} removed; "
             f"backup {backup.name})")
    return f"installed {version} (was {__version__}); the old files are in state/backups/{backup.name}"


def restart_daemon():
    """Under systemd the daemon restarts itself (--no-block: this process is the one being restarted)."""
    if os.environ.get("INVOCATION_ID"):
        subprocess.run(["systemctl", "--user", "--no-block", "restart", "aistationd"], timeout=30, check=False)


def node_check(client, root=ROOT, busy=lambda: None, restart=None):
    """Every machine: asks the hub (a NodeClient) for its offer; installs a newer one when allowed. Note back."""
    try:
        o = client.update_info()
    except Exception as e:
        _status(note=f"the hub didn't answer ({e})")
        return f"the hub didn't answer ({e})"
    if not o or not newer_offer(o):
        note = f"up to date ({__version__})" if o else "the hub has no release yet"
        _status(latest=o.get("version") if o else None, note=note)
        return note
    why = why_not(root, busy)
    if why:
        _status(latest=o["version"], note=f"{o['version']} is out; not installed: {why}")
        return f"{o['version']} is out; not installed: {why}"
    try:
        MINE.mkdir(parents=True, exist_ok=True)
        for old in MINE.glob("AIStation-v*.tar.gz*"):
            old.unlink(missing_ok=True)
        path = client.update_download(o, MINE)
        note = install(path, o["version"], root)
        path.unlink(missing_ok=True)
        (MINE / "build.json").write_text(json.dumps({"version": o["version"], "build": build_of(o)}))
    except Exception as e:
        _status(latest=o["version"], note=f"installing {o['version']} failed: {e}")
        team.log(f"update: installing {o['version']} failed: {e}")
        return f"installing {o['version']} failed: {e}"
    _status(latest=o["version"], note=note, installed=o["version"])     # recorded first ...
    (restart or restart_daemon)()                                       # ... then the restart
    return note


class LocalHub:
    """The hub asking itself (no HTTP): same calls as a NodeClient."""

    def update_info(self):
        return offer()

    def update_download(self, o, folder):
        dest = pathlib.Path(folder) / o["name"]
        shutil.copyfile(offered_file(o["name"]), dest)
        if _sha256(dest) != o["sha256"]:
            dest.unlink(missing_ok=True)
            raise UpdateError("the hub's copy is damaged")
        return dest
