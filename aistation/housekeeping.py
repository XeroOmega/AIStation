"""Daily housekeeping on this machine (Claude, 2026-12-30): rule C13's screenshot cull for every project AIStation
knows here (kit.projects_here), once per calendar day. The day of the last run is kept in state/housekeeping.json so a
restart doesn't cull twice; every run that removed something is logged (verbose by design). Only screenshots.cull
removes files, and it only removes files named like a screenshot in the three screenshot folders.
"""
import datetime
import json
import threading

from . import screenshots, team

STAMP = team.STATE / "housekeeping.json"
EVERY = 3600                                   # look once an hour; work once a day


def _last(stamp):
    try:
        return json.loads(stamp.read_text()).get("day")
    except (OSError, ValueError, AttributeError):
        return None


def daily(projects=None, stamp=None, today=None, log=team.log):
    """Runs the day's work unless it already ran today. {"ran": bool, "day", "removed": {project: n}}."""
    stamp = stamp or STAMP
    day = (today or datetime.date.today()).isoformat()
    if _last(stamp) == day:
        return {"ran": False, "day": day, "removed": {}}
    if projects is None:
        from . import kit
        projects = kit.projects_here()
    removed = {}
    for p in projects:
        try:
            r = screenshots.cull_project(p)
            n = sum(len(v) for v in r.get("removed", {}).values())
        except Exception as e:                  # one bad project never stops the others
            log(f"housekeeping: screenshot cull of {p} failed: {e}")
            continue
        removed[str(p)] = n
        if n:
            log(f"housekeeping: removed {n} old screenshot(s) in {p} (rule C13: " +
                ", ".join(f"{k} {len(v)}" for k, v in r["removed"].items() if v) + ")")
    try:
        stamp.parent.mkdir(parents=True, exist_ok=True)
        stamp.write_text(json.dumps({"day": day, "removed": removed}, indent=1))
    except OSError as e:
        log(f"housekeeping: couldn't save {stamp}: {e}")
    return {"ran": True, "day": day, "removed": removed}


def run_forever(every=EVERY, stop=None):
    stop = stop or threading.Event()
    while True:
        try:
            daily()
        except Exception as e:                  # never let the thread die
            team.log(f"housekeeping: failed: {e}")
        if stop.wait(every):
            return
