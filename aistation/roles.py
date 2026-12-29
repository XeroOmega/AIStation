"""What this machine is for (its roles), what it has installed (its tools), and its slots (caps).

Set in state/config.json (all optional):
  {"roles": ["image", "video"], "caps": {"gpu": 1, "cpu": 1}, "tools": {"sd-cli": "/opt/sd/sd-cli"}}
Roles: code, image, video, voice, story, automation, hub. A "hub" (the server) stores jobs and files and runs no AI,
so its caps are 0 unless set. Tools are found on PATH (or the paths given) and in the usual install folders.
"""
import json
import os
import shutil

from . import team

CONFIG = team.STATE / "config.json"
ROLES = ("code", "image", "video", "voice", "story", "automation", "hub")
DEFAULT_CAPS = {"gpu": 1, "cpu": 1}          # one GPU + one CPU job per machine
HUB_CAPS = {"gpu": 0, "cpu": 0}              # the server has other tasks: no AI there

# tool -> names to look for on PATH, then extra places (~ expanded)
TOOLS = {
    "ollama": (["ollama"], []),
    "sd-cli": (["sd-cli", "sd"], ["~/stable-diffusion.cpp/build/bin/sd-cli", "~/stable-diffusion.cpp/build/bin/sd",
                                  "~/Apps/stable-diffusion.cpp/build/bin/sd-cli", "~/Apps/sd.cpp/sd-cli"]),
    "whisper-cli": (["whisper-cli"], ["~/whisper.cpp/build/bin/whisper-cli", "~/Apps/whisper.cpp/build/bin/whisper-cli"]),
    "ffmpeg": (["ffmpeg"], []),
    # DeepFilterNet voice cleanup: the Rust binary (CPU, no PyTorch) first, else the Python one in its own venv
    "deep-filter": (["deep-filter", "deepFilter"], ["~/Apps/deep-filter/deep-filter", "~/.local/bin/deep-filter",
                                                   "~/Apps/deepfilternet/bin/deepFilter"]),
    "nvidia-smi": (["nvidia-smi"], []),
}


def _config():
    try:
        data = json.loads(CONFIG.read_text())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def roles():
    """This machine's roles (unknown names are dropped, order kept)."""
    seen = []
    for r in _config().get("roles") or []:
        if r in ROLES and r not in seen:
            seen.append(r)
    return seen


def caps():
    """Jobs per slot here: config "caps" if valid, else 0 / 0 for a hub, else 1 / 1."""
    c = _config().get("caps")
    base = dict(HUB_CAPS if "hub" in roles() else DEFAULT_CAPS)
    if isinstance(c, dict):
        for k in base:
            if isinstance(c.get(k), int) and 0 <= c[k] <= 4:
                base[k] = c[k]
    return base


def tools():
    """{tool: path or None} for what this machine has installed (plus opencode-cli)."""
    given = _config().get("tools") or {}
    out = {}
    for name, (exe, places) in TOOLS.items():
        p = given.get(name) if isinstance(given, dict) else None
        if not (p and os.access(os.path.expanduser(p), os.X_OK)):
            p = next((shutil.which(e) for e in exe if shutil.which(e)), None)
        if not p:
            p = next((os.path.expanduser(x) for x in places if os.access(os.path.expanduser(x), os.X_OK)), None)
        out[name] = os.path.expanduser(p) if p else None
    try:
        from .opencode_api import find_cli
        out["opencode-cli"] = find_cli()
    except Exception:
        out["opencode-cli"] = None
    return out


def setting(key, default=None):
    """One value from state/config.json."""
    return _config().get(key, default)


def set_setting(key, value):
    """Saves one value into state/config.json, keeping the rest."""
    cfg = _config()
    cfg[key] = value
    CONFIG.parent.mkdir(parents=True, exist_ok=True)
    tmp = CONFIG.with_suffix(".tmp")
    tmp.write_text(json.dumps(cfg, indent=2) + "\n")
    os.replace(tmp, CONFIG)


def set_roles(names):
    """Saves this machine's roles into state/config.json (keeps its other settings). Returns them."""
    bad = [n for n in names if n not in ROLES]
    if bad:
        raise ValueError(f"unknown role(s): {', '.join(bad)} (choose from {', '.join(ROLES)})")
    cfg = _config()
    cfg["roles"] = list(dict.fromkeys(names))
    CONFIG.parent.mkdir(parents=True, exist_ok=True)
    tmp = CONFIG.with_suffix(".tmp")
    tmp.write_text(json.dumps(cfg, indent=2) + "\n")
    os.replace(tmp, CONFIG)
    team.log(f"roles: set to {', '.join(cfg['roles']) or 'none'}")
    return cfg["roles"]


def stand_in():
    """This machine doing another one's jobs for now, within THAT machine's limits (the commander: every first setup
    happens here, "within the constraints of the target machine"): {"for": name, "cpus": n, "vram_mib": n,
    "ram_gb": n} or None. cpus and VRAM are applied (threads, the hub's VRAM check, a measured too-big note); RAM
    is only reported (not enforced)."""
    s = _config().get("stand_in")
    if not isinstance(s, dict) or not isinstance(s.get("for"), str) or not s["for"]:
        return None
    out = {"for": s["for"]}
    for k in ("cpus", "vram_mib", "ram_gb"):
        v = s.get(k)
        if isinstance(v, int) and not isinstance(v, bool) and v > 0:
            out[k] = v
    return out


def cpus():
    """CPUs a job may count on here: the real ones, or fewer while standing in for a smaller machine."""
    n = os.cpu_count() or 1
    s = stand_in()
    return min(n, s["cpus"]) if s and s.get("cpus") else n


def summary():
    """What /v1/info reports: roles, caps, and which tools are present (names only, not paths)."""
    t = tools()
    return {"roles": roles(), "caps": caps(), "tools": sorted(k for k, v in t.items() if v), "stand_in": stand_in(),
            "story_model": setting("story_model") if "story" in roles() else None}
