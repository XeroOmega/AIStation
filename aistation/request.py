"""Asking for a job from this machine (what the Ask box and the OpenCode tool use).

ask_and_fetch(type, params, project): sends the request to this installation's hub (state/config.json "hub",
set with --hub; nothing machine-specific is built in); if there is none or it doesn't answer, routes it from here ("direct mode", said in the notes). Waits, then saves
each result into <project>/aistation-output/<type>-<date-time>.<ext>, never overwriting. Returns
{"state", "reason", "files": [paths], "notes": [...], "job"}.
"""
import datetime
import pathlib
import re
import shutil
import socket
import time

from . import hub as hub_mod
from . import lan, roles
from .node_api import NodeClient, NodeError

OUT_DIR = "aistation-output"


# plain words -> job type (the Ask box shows its guess and lets you change it before sending)
KEYWORDS = (("video", ("video", "clip", "animation", "animate", "movie")),
            ("image", ("image", "picture", "photo", "drawing", "draw", "paint", "art", "icon", "sprite", "logo")),
            ("take", ("take", "takes", "narration", "audiobook", "acx", "voice-over", "voiceover")),
            ("transcribe", ("transcribe", "transcript", "subtitles", "speech to text", "recording")),
            ("story-review", ("review", "critique", "feedback on", "proofread")),
            ("story-draft", ("draft", "outline", "plan a story", "plot")),
            ("story-writer", ("story", "chapter", "write a", "poem")),
            ("selftest", ("selftest", "self-test", "test the system", "test aistation")))
# which setting carries the words for each type
TEXT_PARAM = {"selftest": "text", "image": "prompt", "video": "prompt", "story-writer": "prompt", "story-draft": "prompt",
              "story-review": "prompt"}


def guess_type(text):
    """The job type the words most likely mean, or None. Only types this AIStation knows are returned."""
    from .jobs import TYPES
    low = " " + re.sub(r"[^a-z0-9-]+", " ", (text or "").lower()) + " "
    for jtype, words in KEYWORDS:
        if jtype in TYPES and any(f" {w} " in low for w in words):      # whole words: "short" isn't "art"
            return jtype
    return None


def params_for(jtype, text, extra=None):
    p = dict(extra or {})
    key = TEXT_PARAM.get(jtype)
    if key and text and key not in p:
        p[key] = text[:500] if jtype == "selftest" else text
    return p


def eta_text(secs):
    """90 -> "2 min", 30 -> "30 s", 5400 -> "1 h 30 min"."""
    secs = int(secs)
    if secs < 60:
        return f"{secs} s"
    m = round(secs / 60)
    return f"{m} min" if m < 60 else f"{m // 60} h" + (f" {m % 60} min" if m % 60 else "")


def hub_host():
    """This installation's hub (state/config.json "hub", set with `aistationd.py --hub HOST`), or None."""
    h = roles._config().get("hub")
    return h if isinstance(h, str) and h else None


def _name(jtype, src, when, many=False):
    """image-2026-12-30-1405.png for a job's one output; with several, each keeps its own name after the type and
    time (2026-12-30: an agent job's record, report and log came back as agent-...-1405.md / -1405-1.md, which
    said nothing about which was which)."""
    if many:
        return f"{jtype}-{when}_{src}"
    ext = pathlib.Path(src).suffix
    return f"{jtype}-{when}{ext}"


def availability(types=None, client=None, router=None):
    """{type: {ok, best, why_not}} from the hub (or, with the hub off, judged from this machine) and the notes."""
    from . import hub as hub_mod
    from .node_api import NodeClient
    host, notes = hub_host(), []
    cl = client or (NodeClient(host, lan.PORT) if host else None)
    if cl is not None and cl.ping():
        return cl.hub_can(types), notes
    notes.append(f"the hub ({host or 'not set'}) doesn't answer: judged from this machine")
    return (router or hub_mod.Router()).survey(types), notes


def ask_and_fetch(jtype, params=None, project=".", timeout=3600, progress=lambda text: None, router=None,
                  client=None, profile=None, inputs=None):
    """inputs: {key: path of a file on this machine} (e.g. a voice take).
    router / client: for tests (a hub.Router for direct mode, a NodeClient for the hub)."""
    from .jobs import TYPES, check_inputs
    if jtype not in TYPES:                       # before contacting anything
        raise ValueError(f"no job type {jtype!r} (types: {', '.join(sorted(TYPES))})")
    TYPES[jtype].check(dict(params or {}))
    for k, v in (inputs or {}).items():
        if not pathlib.Path(v).expanduser().is_file():
            raise ValueError(f"there's no file {v!r} here (the job's {k!r} input needs the path of a real file)")
    inputs = check_inputs(TYPES[jtype], {k: str(pathlib.Path(v).expanduser()) for k, v in (inputs or {}).items()})
    out = pathlib.Path(project).expanduser() / OUT_DIR
    dest = {"node": socket.gethostname(), "folder": str(pathlib.Path(project).expanduser().resolve())}
    if profile:
        dest["profile"] = profile                # who it's for (Jobs tab, working-mode screen)
    notes = []
    host = hub_host()
    cl = client or (NodeClient(host, lan.PORT) if host else None)
    if cl is not None and cl.ping():
        ups = {}
        for k, p in inputs.items():
            progress(f"sending {pathlib.Path(p).name} to the hub")
            ups[k] = cl.upload(p)["upload"]
        job = cl.ask(jtype, params, dest, inputs=ups)
        get = cl.hub_job
        def fetch(o, name):
            return cl.download(job["id"], o, out, name, endpoint="/v1/hub/file")
    else:
        notes.append(f"the hub ({host or 'not set: aistationd.py --hub IP'}) doesn't answer: working without it, "
                     f"from this machine")
        progress("note: " + notes[-1])                # at once, not only when the job ends
        router = router or hub_mod.Router()
        job = router.ask(jtype, params, dest, who="here", inputs=inputs)       # copies: the take stays yours
        get = router.get
        def fetch(o, name):
            out.mkdir(parents=True, exist_ok=True)
            from .node_api import _free_name
            p = _free_name(out / name)
            shutil.copyfile(router.file_path(job["id"], o["name"]), p)
            return p
    progress(f"{job['id']}: {job['reason']}")
    end, last = time.monotonic() + timeout, None
    while job["state"] not in hub_mod.FINAL:
        if time.monotonic() > end:
            notes.append(f"stopped waiting after {timeout // 60} min; the job goes on ({job['id']})")
            return {"state": job["state"], "reason": job["reason"], "files": [], "notes": notes, "job": job}
        time.sleep(1)
        job = get(job["id"])
        now = (job["state"], job["reason"], job.get("progress"))
        if now != last:
            last = now
            eta = job.get("eta_s")
            left = f" (about {eta_text(eta)} left)" if eta and job["state"] == "running" else ""
            progress(f"{job['state']} {job.get('progress', 0)}%{left}: {job['reason']}")
    files = []
    if job["state"] == "done":
        when = datetime.datetime.now().strftime("%Y-%m-%d-%H%M")
        for o in job["outputs"]:
            files.append(str(fetch(o, _name(jtype, o["name"], when, many=len(job["outputs"]) > 1))))
    return {"state": job["state"], "reason": job["reason"], "files": files, "notes": notes, "job": job}
