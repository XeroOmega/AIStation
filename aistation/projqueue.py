"""Offline work for the user's projects (2027-01-01, step 2 of the Offline work tab). Each selected project may
hold task cards in <project>/.ai/offline/*.md; the queue sends each card that has no result yet (or changed since)
as an AGENT job (read-only on the project; routed by the hub to the best machine) and files what comes back in
<project>/.ai/offline/results/<card>/. Nothing else in the project is touched. Test-only by design: agent jobs only
read; diffs come back as proposals, never applied (testing copies of a project are a later step).

A card may start with one settings line:  <!-- aistation: {"record_kind": "find", "review": "debugger"} -->
(any setting the agent job takes except project and card). Default: {"record_kind": "find"}.

State: state/offline/ (state.json, STOP, queue.log). Run: python3 -I aistation/jobscripts/projqueue.py
(the Offline work tab starts and stops it; STOP = stop before the next job; run again = resume).
"""
import json
import re
import time
from pathlib import Path

from . import roles

SETTINGS = re.compile(r"^\s*<!--\s*aistation:\s*(.*?)\s*-->\s*\n?", re.S)
DEFAULTS = {"record_kind": "find"}


def state_dir():
    return roles.CONFIG.parent / "offline"


def selected():
    """The project folders chosen for offline work (setting "offline_projects": a list of paths)."""
    v = roles.setting("offline_projects", [])
    return [p for p in v if isinstance(p, str)] if isinstance(v, list) else []


def set_selected(paths):
    roles.set_setting("offline_projects", sorted(set(str(p) for p in paths)))


def cards(project):
    """[Path] of the project's cards, by name."""
    d = Path(project) / ".ai" / "offline"
    return sorted(p for p in d.glob("*.md") if p.is_file()) if d.is_dir() else []


def parse(text):
    """(agent job settings, the card's text). Raises ValueError with a reason for a broken settings line."""
    m = SETTINGS.match(text)
    params = dict(DEFAULTS)
    if m:
        try:
            extra = json.loads(m.group(1))
        except ValueError as e:
            raise ValueError(f"its settings line isn't JSON: {e}")
        if not isinstance(extra, dict):
            raise ValueError("its settings line must be a JSON object")
        for k in ("project", "card"):
            extra.pop(k, None)
        params.update(extra)
        text = text[m.end():]
    if not text.strip():
        raise ValueError("the card is empty")
    return params, text


def results_dir(card):
    return card.parent / "results" / card.stem


def pending(project):
    """The cards without a result newer than the card itself."""
    out = []
    for c in cards(project):
        r = results_dir(c) / "done.json"
        if not r.exists() or r.stat().st_mtime < c.stat().st_mtime:
            out.append(c)
    return out


def status():
    """[{"path", "name", "selected", "cards", "pending"}] of every project on this machine."""
    from . import kit
    chosen = set(selected())
    rows = []
    for p in kit.projects_here():
        rows.append({"path": str(p), "name": Path(p).name, "selected": str(p) in chosen,
                     "cards": len(cards(p)), "pending": len(pending(p))})
    return rows


def run_one(project, card, ask, log):
    """Sends one card; files the result. Returns the job's state."""
    name = Path(project).name
    try:
        params, text = parse(card.read_text(encoding="utf-8", errors="replace"))
    except ValueError as e:
        log(f"{name}/{card.name}: skipped: {e}")
        _done(card, {"state": "refused", "reason": str(e)})
        return "refused"
    params.update({"project": name, "card": text})
    out = results_dir(card)
    out.mkdir(parents=True, exist_ok=True)
    log(f"{name}/{card.name}: sent")
    t0 = time.time()
    try:
        r = ask("agent", params, project=str(out), progress=lambda t: None)
    except Exception as e:                           # a refused setting, no machine ...: said, then the next card
        log(f"{name}/{card.name}: failed: {e}")
        _done(card, {"state": "failed", "reason": str(e)})
        return "failed"
    got = out / "aistation-output"
    files = []
    if got.is_dir():                                 # flatten: results/<card>/<file>
        for f in sorted(got.iterdir()):
            f.rename(out / f.name)
            files.append(f.name)
        got.rmdir()
    _done(card, {"state": r.get("state"), "reason": r.get("reason"), "files": files,
                 "seconds": round(time.time() - t0, 1)})
    log(f"{name}/{card.name}: {r.get('state')}: {r.get('reason')}")
    return r.get("state")


def _done(card, info):
    d = results_dir(card)
    d.mkdir(parents=True, exist_ok=True)
    info["at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    (d / "done.json").write_text(json.dumps(info, indent=1) + "\n")


def main(ask=None, sleep=time.sleep):
    from . import request
    ask = ask or request.ask_and_fetch
    sd = state_dir()
    sd.mkdir(parents=True, exist_ok=True)
    stop = sd / "STOP"

    def log(line):
        with (sd / "queue.log").open("a") as f:
            f.write(f"{time.strftime('%H:%M:%S')} {line}\n")
    log(f"start: {len(selected())} project(s)")
    sent = 0
    for project in selected():
        for card in pending(project):
            if stop.exists():
                log("stopped by STOP; run again to resume")
                return sent
            run_one(project, card, ask, log)
            sent += 1
    log(f"done: {sent} card(s) sent")
    (sd / "DONE").write_text(time.strftime("%Y-%m-%d %H:%M:%S") + "\n")
    return sent
