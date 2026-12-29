"""Which model each helper slot uses, and the backed-up, undoable edits that swap it.

Only these are ever changed:
- the `model:` line and the model words in the description / first line of .opencode/agents/helper.md (GPU) and
  helper-ram.md (RAM);
- the model's entry under the slot's provider in ~/.config/opencode/opencode.json (added if missing).
Rules, permissions, prompts, RULES.md, CLAUDE.md, AGENTS.md and the logs are never touched.

Undo: if a file is still exactly what the swap wrote, it is put back byte for byte from the backup. If something else
changed it since (an edit to a prompt, another provider in opencode.json), only the swap's own lines / model entry are
put back, so the later edit stays. If the swap's lines are gone, undo refuses and names the backup to restore by hand.
"""
import copy
import datetime
import hashlib
import json
import pathlib
import re
import shutil

ROOT = pathlib.Path(__file__).resolve().parent.parent      # ~/dev/AIStation
STATE = ROOT / "state"
BACKUPS = STATE / "backups"
LOG = STATE / "actions.log"
CONFIG = pathlib.Path.home() / ".config/opencode/opencode.json"


def _workspace():
    """The project whose helpers the Team tab manages: state/config.json "workspace" (set with
    `aistationd.py --workspace DIR`), else AIStation's own folder (give it helpers with --kit)."""
    try:
        w = json.loads((STATE / "config.json").read_text()).get("workspace")
    except (OSError, ValueError, AttributeError):
        w = None
    return pathlib.Path(w).expanduser() if isinstance(w, str) and w else ROOT


WS = _workspace()

SLOTS = {
    "gpu": {"file": WS / ".opencode/agents/helper.md", "provider": "ollama", "where": "the GPU"},
    "cpu": {"file": WS / ".opencode/agents/helper-ram.md", "provider": "ollama-cpu", "where": "system RAM"},
}


def log(text):
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open("a") as f:
        f.write(f"{datetime.datetime.now():%Y-%m-%d %H:%M:%S} {text}\n")


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def has_workspace():
    """False on a machine without the workspace's helper agents (e.g. a LAN worker): then there's no team to swap."""
    return all(s["file"].exists() for s in SLOTS.values())


def current(slot):
    """The model name the slot's agent uses now (without the provider), or None (also if there's no agent file)."""
    f = SLOTS[slot]["file"]
    if not f.exists():
        return None
    m = re.search(r"^model:\s*([^/\s]+)/(\S+)", f.read_text(), re.M)
    return m.group(2) if m else None


def in_use():
    """{model_name: slot} for both slots (names as Ollama lists them, with and without ':latest')."""
    out = {}
    for s in SLOTS:
        name = current(s)
        if name:
            out[name] = s
            out[name if ":" in name else name + ":latest"] = s
    return out


def _backup(paths, manifest):
    """Copies `paths` into a new backups/<time>/ (never shared: microseconds, and a suffix if it still exists)."""
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    d, n = BACKUPS / stamp, 1
    while d.exists():
        d, n = BACKUPS / f"{stamp}-{n}", n + 1
    d.mkdir(parents=True)
    manifest["files"] = {}
    for i, p in enumerate(paths):
        shutil.copy2(p, d / f"{i}_{p.name}")
        manifest["files"][f"{i}_{p.name}"] = str(p)
    (d / "manifest.json").write_text(json.dumps(manifest, indent=2))
    return d


def last_backup():
    sets = sorted(BACKUPS.glob("*/manifest.json")) if BACKUPS.exists() else []
    if not sets:
        return None
    return sets[-1].parent, json.loads(sets[-1].read_text())


def _changed_lines(old, new):
    a, b = old.splitlines(True), new.splitlines(True)
    if len(a) != len(b):
        raise RuntimeError("internal: a swap must only change lines, not add or remove them")
    return [[x, y] for x, y in zip(a, b) if x != y]


def undo():
    """Undoes the newest swap and removes its backup. Returns what it undid, or None if there's nothing."""
    lb = last_backup()
    if not lb:
        return None
    d, manifest = lb
    written = manifest.get("written", {})
    plan, how = {}, "exact"   # path -> bytes to write

    for copy_name, original in manifest["files"].items():
        p = pathlib.Path(original)
        now = p.read_bytes()
        if not written or _sha(now) == written.get(original):
            plan[p] = (d / copy_name).read_bytes()          # untouched since the swap (or an old backup): exact copy
            continue
        how = "only the swap's own lines"
        if original == manifest.get("agent"):
            text = now.decode()
            for old_line, new_line in manifest["lines"]:
                if text.count(new_line) != 1:
                    raise RuntimeError(f"{p.name} was changed since the swap and its model lines are gone; "
                                       f"restore it by hand from {d}")
                text = text.replace(new_line, old_line, 1)
            plan[p] = text.encode()
        elif original == manifest.get("config"):
            cfg = json.loads(now)
            prov = cfg.get("provider", {}).get(manifest["provider"])
            if prov is None:
                raise RuntimeError(f"provider '{manifest['provider']}' is gone from {p}; restore by hand from {d}")
            models = prov.setdefault("models", {})
            if manifest["old_entry"] is None:
                models.pop(manifest["name"], None)
            else:
                models[manifest["name"]] = manifest["old_entry"]
            text = json.dumps(cfg, indent=2) + "\n"
            json.loads(text)
            plan[p] = text.encode()
        else:
            raise RuntimeError(f"{p} changed since the swap; restore it by hand from {d}")

    for p, data in plan.items():   # every check passed: now write
        p.write_bytes(data)
    shutil.rmtree(d)
    log(f"undo ({how}): {manifest['why']}")
    return manifest["why"]


def assign(slot, model, ctx, label=None):
    """Makes the slot's helper use `model` (an Ollama model name). Backs up both files first; checks the JSON.

    Returns (changed, old_model_name). If nothing would change, nothing is written, backed up or logged."""
    s = SLOTS[slot]
    label = label or model
    name = model[:-7] if model.endswith(":latest") else model
    agent = s["file"].read_text()
    cfg = json.loads(CONFIG.read_text())

    new_agent, n = re.subn(r"^model:\s*\S+", f"model: {s['provider']}/{name}", agent, count=1, flags=re.M)
    if n != 1:
        raise RuntimeError(f"no 'model:' line in {s['file']}")
    where = s["where"]
    old = current(slot)
    stamp = datetime.date.today().isoformat()
    new_agent = re.sub(r"^(description: Local helper on " + re.escape(where) + r" )\([^)]*\)",
                       lambda m: f"{m.group(1)}({label}, {ctx // 1024}K context, set by AIStation {stamp})",
                       new_agent, count=1, flags=re.M)
    new_agent = re.sub(r"^(You are the local helper) \([^)]*\)",
                       lambda m: f"{m.group(1)} ({'GPU' if slot == 'gpu' else 'RAM'}, {label}; agent "
                                 f"`{'helper' if slot == 'gpu' else 'helper-ram'}`)",
                       new_agent, count=1, flags=re.M)

    prov = cfg.setdefault("provider", {}).get(s["provider"])
    if prov is None:
        raise RuntimeError(f"provider '{s['provider']}' isn't in {CONFIG}")
    models = prov.setdefault("models", {})
    old_entry = copy.deepcopy(models.get(name))
    new_entry = {"name": f"{label} (helper, {where}, {ctx // 1024}K)", "tool_call": True, "reasoning": True,
                 "limit": {"context": ctx, "output": 12288}}

    # Same model, same context: the only difference would be the date in the description. Change nothing.
    if old == name and old_entry == new_entry:
        return False, old

    models[name] = new_entry
    new_cfg = json.dumps(cfg, indent=2) + "\n"
    json.loads(new_cfg)

    manifest = {"why": f"{slot} helper {old} -> {name} ({ctx // 1024}K)",
                "agent": str(s["file"]), "lines": _changed_lines(agent, new_agent),
                "config": str(CONFIG), "provider": s["provider"], "name": name, "old_entry": old_entry,
                "written": {str(s["file"]): _sha(new_agent.encode()), str(CONFIG): _sha(new_cfg.encode())}}
    _backup([s["file"], CONFIG], manifest)
    s["file"].write_text(new_agent)
    CONFIG.write_text(new_cfg)
    log(f"assign: {slot} helper {old} -> {name} ({ctx // 1024}K); Claude: review CLAUDE.md's team notes")
    return True, old
