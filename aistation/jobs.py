"""Jobs on this machine: a FIXED list of job types, one queue per slot, results as files.

Each job type is one checked program call (never a free command). States:
  queued -> running -> done | failed | cancelled | lost
"lost" = the daemon restarted while the job was queued or running (each start has a new boot ID), so a job can
never hang or report a false success. A running job holds its slot (Ollama loads there are refused) and keeps the
machine awake. A job waits while Ollama holds a model in its slot.
Files: state/jobs/<id>/ (job.json, log.txt, out/). Results are listed with size + sha256 and sent whole, no limit.
"""
import datetime
import hashlib
import json
import os
import pathlib
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time

from . import roles, team

DIR = team.STATE / "jobs"
KEEP_DAYS = 7
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,120}$")
ID_RE = re.compile(r"^job_[0-9a-f]{16}$")
FINAL = ("done", "failed", "cancelled", "lost")
# gpu / cpu: AI work (one each per machine; waits while Ollama holds a model there). light: no AI (checksums,
# measuring, ffmpeg): its own queue, never waits for Ollama and never blocks a model load.
AI_SLOTS = ("gpu", "cpu")
SLOTS = AI_SLOTS + ("light",)


# ---------- job types ----------
class JobType:
    """slot: 'gpu' | 'cpu'. tool: needed program (roles.tools() name) or None. build(params, out_dir, tools) ->
    argv. check(params) -> cleaned params or raises ValueError. progress(line) -> 0..100 or None."""

    def __init__(self, name, slot, tool, check, build, progress=None, vram_mib=0, inputs=None, stall_s=1800,
                 ready=None):
        """vram_mib: free VRAM the job needs to start (the hub checks it; a game may be using the GPU).
        inputs: {key: max bytes} of the files it takes; build() finds their paths in params["_inputs"][key].
        stall_s: a running job that prints nothing for this long is stopped and fails as "stalled".
        ready(): None, or why THIS machine can't run it (e.g. a model file missing). Only the machine that runs the
        job calls it: check() also runs on the hub and on the asking machine, which don't have the files."""
        self.name, self.slot, self.tool, self.check, self.build = name, slot, tool, check, build
        self.progress = progress or (lambda line: None)
        self.progress_params = (progress is not None and progress.__code__.co_argcount >= 2)   # (line, params)
        self.vram_mib = vram_mib
        self.inputs = inputs or {}
        self.stall_s = stall_s
        self.ready = ready


_SELFTEST = r"""
import pathlib, sys, time
secs, text = int(sys.argv[1]), sys.argv[2]
for i in range(secs):
    print(f"progress {int(100 * i / max(secs, 1))}", flush=True)
    time.sleep(1)
pathlib.Path("out/selftest.txt").write_text(text + "\n")
print("progress 100", flush=True)
"""


def _check_selftest(p):
    secs = p.get("seconds", 3)
    text = p.get("text", "AIStation selftest")
    if not isinstance(secs, int) or not 0 <= secs <= 120:
        raise ValueError("seconds must be 0 to 120")
    if not isinstance(text, str) or len(text) > 500:
        raise ValueError("text must be a string up to 500 characters")
    slot = p.get("slot", "cpu")
    if slot not in ("cpu", "gpu"):
        raise ValueError("slot must be cpu or gpu")
    return {"seconds": secs, "text": text, "slot": slot}


def _progress_pct(line):
    m = re.match(r"progress (\d+)", line)
    return int(m.group(1)) if m else None


_CHECKSUM = r"""
import hashlib, pathlib, sys
src = pathlib.Path(sys.argv[1])
h = hashlib.sha256()
with open(src, "rb") as f:
    for chunk in iter(lambda: f.read(1 << 20), b""):
        h.update(chunk)
pathlib.Path("out/checksum.txt").write_text(f"{src.name} {src.stat().st_size} bytes sha256 {h.hexdigest()}\n")
print("progress 100", flush=True)
"""


_SCRIPTS = pathlib.Path(__file__).resolve().parent / "jobscripts"


def _check_take(p):
    """{"script": optional text the actor read}: the report then lists missed / added / changed words."""
    script = p.get("script", "")
    if not isinstance(script, str) or len(script) > 200_000:
        raise ValueError("script must be text (at most 200,000 characters)")
    return {"script": script} if script.strip() else {}


def whisper_model():
    """The ggml model for whisper-cli: the "whisper_model" setting, else the best one in the usual folders."""
    given = roles.setting("whisper_model")
    if given and os.path.isfile(os.path.expanduser(given)):
        return os.path.expanduser(given)
    found = []
    for d in ("~/whisper.cpp/models", "~/Apps/whisper.cpp/models"):
        found += sorted(pathlib.Path(os.path.expanduser(d)).glob("ggml-*.bin"))
    rank = ("large-v3-turbo", "large-v3", "medium.en", "medium", "small.en", "small", "base.en", "base")
    for r in rank:
        for f in found:
            if f.name == f"ggml-{r}.bin":
                return str(f)
    return str(found[0]) if found else None


def _check_transcribe(p):
    """{"language": "en" (default), "auto" (whisper guesses), or a 2-3 letter code like "de"}."""
    lang = p.get("language", "en")
    if not isinstance(lang, str) or not re.fullmatch(r"auto|[a-z]{2,3}", lang):
        raise ValueError('language must be "auto" or a language code like "en" or "de"')
    return {"language": lang}


def _transcribe_ready():
    if not roles.tools().get("ffmpeg"):
        return "ffmpeg isn't installed on this machine (sudo apt install ffmpeg)"
    if not whisper_model():
        return "no whisper model on this machine: run setup/voice-tools.sh there (or set whisper_model)"
    return None


def _build_transcribe(p, out, tools):
    return [sys.executable, "-I", str(_SCRIPTS / "transcribe.py"), "--ffmpeg", tools["ffmpeg"],
            "--whisper", tools["whisper-cli"], "--model", whisper_model(), "--lang", p["language"],
            "--cpus", str(roles.cpus()),
            "--", p["_inputs"]["audio"]]


def _build_take(p, out, tools):
    argv = [sys.executable, "-I", str(_SCRIPTS / "take.py"), "--ffmpeg", tools["ffmpeg"]]
    if tools.get("deep-filter"):
        argv.append(f"--deep-filter={tools['deep-filter']}")
    if p.get("script"):
        f = pathlib.Path(out).parent / "script.txt"
        f.write_text(p["script"])
        argv.append(f"--script-file={f}")
        if tools.get("whisper-cli"):
            argv.append(f"--whisper={tools['whisper-cli']}")
            m = whisper_model()
            if m:
                argv.append(f"--whisper-model={m}")
    return argv + ["--", p["_inputs"]["audio"]]


# ---------- image (M10): stable-diffusion.cpp's sd-cli + Z-Image-Turbo (setup/image-tools.sh) ----------
IMAGE_FILES = {"diffusion": "z_image_turbo-Q8_0.gguf", "llm": "Qwen3-4B-Instruct-2507-Q8_0.gguf",
               "vae": "ae.safetensors"}
_SIZES = range(256, 1537, 64)
_SD_PROGRESS = re.compile(r"\|\s*(\d+)/(\d+) - ")          # "  |=====>     |  3/8 - 1.23s/it" (sd-cli's bar)


def image_models():
    """Folder of the image model files: the "image_models" setting, else ~/Apps/sd.cpp/models."""
    given = roles.setting("image_models")
    return pathlib.Path(os.path.expanduser(given if isinstance(given, str) and given else "~/Apps/sd.cpp/models"))


def _check_image(p):
    prompt = p.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 4000:
        raise ValueError("an image needs a prompt (what to draw, up to 4000 characters)")
    out = {"prompt": prompt.strip()}
    for k, default in (("width", 1024), ("height", 1024)):
        v = p.get(k, default)
        if not isinstance(v, int) or isinstance(v, bool) or v not in _SIZES:
            raise ValueError(f"{k} must be 256 to 1536 in steps of 64 (e.g. 1024)")
        out[k] = v
    steps = p.get("steps", 8)
    if not isinstance(steps, int) or isinstance(steps, bool) or not 1 <= steps <= 30:
        raise ValueError("steps must be 1 to 30 (Z-Image-Turbo: 8)")
    count = p.get("count", 1)
    if not isinstance(count, int) or isinstance(count, bool) or not 1 <= count <= 4:
        raise ValueError("count must be 1 to 4 images")
    seed = p.get("seed")
    if seed is None:
        seed = secrets.randbelow(2 ** 31)              # chosen here, so the job says which seed made the picture
    if not isinstance(seed, int) or isinstance(seed, bool) or not 0 <= seed < 2 ** 31:
        raise ValueError("seed must be a whole number from 0 to 2147483647")
    out.update(steps=steps, count=count, seed=seed)
    return out


def _image_ready():
    missing = [n for n in IMAGE_FILES.values() if not (image_models() / n).is_file()]
    if missing:
        return (f"the image model isn't installed on this machine ({', '.join(missing)} missing in "
                f"{image_models()}): run setup/image-tools.sh there")
    return None


def _build_image(p, out, tools):
    m = image_models()
    prompt = pathlib.Path(out).parent / "prompt.txt"         # the prompt never goes on a command line
    prompt.write_text(p["prompt"])
    return [tools["sd-cli"], "--diffusion-model", str(m / IMAGE_FILES["diffusion"]), "--llm", str(m / IMAGE_FILES["llm"]),
            "--vae", str(m / IMAGE_FILES["vae"]), "--prompt-file", str(prompt), "--cfg-scale", "1.0",
            "--steps", str(p["steps"]), "-W", str(p["width"]), "-H", str(p["height"]), "-s", str(p["seed"]),
            "-b", str(p["count"]), "--offload-to-cpu", "-o", str(pathlib.Path(out) / f"image-{p['seed']}-%d.png")]


def _progress_image(line, params=None):
    """sd-cli draws a bar per pass; only the SAMPLING bar (its total = the steps asked for) is the job's progress:
    another bar comes first (measured 2026-12-29: "100%" before sampling began)."""
    m = _SD_PROGRESS.search(line)
    if not m:
        return None
    i, n = int(m.group(1)), int(m.group(2))
    if not n or (params and n != params.get("steps")):
        return None
    return int(100 * i / n)


# ---------- story jobs: write / draft / review, with this machine's story model (setting "story_model") ----------
# The model is the host's choice (it offers only what it has set up), e.g. a gpt-oss with its context baked in.
# The job talks to this machine's own GPU Ollama (127.0.0.1) and unloads the model when done (keep_alive 0).
STORY_MODES = {
    "story-writer": ("story.md", "You are a fiction writer. Write the complete story the user asks for, about {words} words, "
                          "in Markdown, starting with its title. Reply with the story only."),
    "story-draft": ("draft.md", "You are a fiction writer planning a story. From the user's idea write, in Markdown: "
                                "a one-paragraph premise, the main characters (a line each), a scene-by-scene "
                                "outline, then a first draft of the opening scene (about {words} words)."),
    "story-review": ("review.md", "You are a story editor. Review the text the user gives: what works, what doesn't "
                                  "(quote the lines), and concrete changes, in order of importance; end with a short "
                                  "verdict. About {words} words, in Markdown. Follow the user's notes if any."),
}

_STORY = r"""
import json, pathlib, sys, time, urllib.request
host, req_path, out = sys.argv[1], sys.argv[2], sys.argv[3]
req = json.loads(pathlib.Path(req_path).read_text())
words = req.pop("_words")
body = json.dumps(req).encode()
r = urllib.request.urlopen(urllib.request.Request(host + "/api/chat", body, {"Content-Type": "application/json"}),
                           timeout=3600)
text, thought, last = [], 0, time.monotonic()
print("progress 0", flush=True)
for line in r:
    if not line.strip():
        continue
    d = json.loads(line)
    if d.get("error"):
        sys.exit("the model said: " + str(d["error"]))
    m = d.get("message") or {}
    if m.get("thinking"):
        thought += 1
        if time.monotonic() - last > 20:              # thinking first (gpt-oss): show life, never "stalled"
            print(f"thinking ({thought} pieces)", flush=True)
            last = time.monotonic()
    if m.get("content"):
        text.append(m["content"])
        n = len("".join(text).split())
        if time.monotonic() - last > 5:
            print(f"progress {min(99, int(100 * n / max(words, 1)))}", flush=True)
            last = time.monotonic()
    if d.get("done"):
        break
story = "".join(text).strip()
if not story:
    sys.exit("the model wrote nothing (only thinking?): try again, or a smaller word count")
pathlib.Path(out).write_text(story + "\n")
print(f"wrote {len(story.split())} words", flush=True)
print("progress 100", flush=True)
"""


def story_model():
    return roles.setting("story_model")


def _story_ready():
    m = story_model()
    if not m:
        return ("no story model is set on this machine: python3 aistationd.py --story-model NAME (an Ollama model "
                "installed here)")
    from . import ollama_api
    try:
        names = {x["name"] for x in ollama_api.models(ollama_api.GPU)}
    except Exception as e:
        return f"this machine's Ollama didn't answer ({e})"
    if m not in names:
        return f"the story model {m} isn't installed in this machine's Ollama (ollama list)"
    return None


def _check_story(kind):
    def check(p):
        prompt = p.get("prompt", "")
        need = kind != "story-review"
        if not isinstance(prompt, str) or len(prompt) > 8000 or (need and not prompt.strip()):
            raise ValueError("a story job needs a prompt (what to write, up to 8000 characters)" if need else
                             "notes for the review are text, up to 8000 characters")
        words = p.get("words", 600 if kind == "story-review" else 1500)
        if not isinstance(words, int) or isinstance(words, bool) or not 100 <= words <= 8000:
            raise ValueError("words must be 100 to 8000")
        return {"prompt": prompt.strip(), "words": words}
    return check


def _build_story(kind):
    def build(p, out, tools):
        from . import ollama_api
        name, system = STORY_MODES[kind]
        user = p["prompt"]
        if kind == "story-review":
            text = pathlib.Path(p["_inputs"]["text"]).read_text(errors="replace")
            user = (f"Notes: {user}\n\n" if user else "") + "The text to review:\n\n" + text
        req = {"model": story_model(), "stream": True, "keep_alive": 0, "_words": p["words"],
               "messages": [{"role": "system", "content": system.format(words=p["words"])},
                            {"role": "user", "content": user}]}
        path = pathlib.Path(out).parent / "story-request.json"   # the text never goes on a command line
        path.write_text(json.dumps(req))
        return [sys.executable, "-c", _STORY, ollama_api.GPU, str(path), str(pathlib.Path(out) / name)]
    return build


def _story_type(kind):
    # GPU slot: the model runs in this machine's GPU Ollama. vram_mib 0: not measured; Ollama fits the model itself
    # (partly in RAM if the card is small). Thinking can be quiet a while: stall after 15 min of nothing.
    return JobType(kind, "gpu", "ollama", _check_story(kind), _build_story(kind), _progress_pct, stall_s=900,
                   ready=_story_ready, inputs={"text": 2 * 10 ** 6} if kind == "story-review" else None)


def _check_checksum(p):
    return {}


ROLES_DIR = pathlib.Path(__file__).resolve().parents[1] / "kit" / "roles"
AGENT_CARD_MAX = 20000
AGENT_PARAMS = {"project", "role", "card", "model", "review", "review_model", "rounds", "record_kind"}
AGENT_CTX = 32768                       # the context an agent job asks Ollama for (setting "agent_ctx"; 2026-12-30)
PROJECT_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9 ._-]{0,62}[A-Za-z0-9._-])?$")   # spaces inside: "Team Project"


def agent_roles():
    """{name: tools} of the roles an agent job may use: READ-ONLY ones (a role with "build" would write build output
    into the project, which an agent job never changes)."""
    from . import runner_roles
    out = {}
    for f in sorted(ROLES_DIR.glob("*.md")):
        r = runner_roles.load(str(f))
        if r.get("ok") and "build" not in r["role"]["tools"]:
            out[r["role"]["name"]] = r["role"]["tools"]
    return out


def _check_agent(p):
    """{"project": a project folder's name on the machine that has it, "role": a read-only role of kit/roles,
    "card": the task, "model": optional (else the machine's "agent_model" setting), "review": optional, a second
    read-only role (e.g. "debugger") that reviews each diff, the two as a pair (agent_pair) for up to "rounds"
    (1-5, default 3), with "review_model" (else the setting "agent_review_model", else the same model)}."""
    extra = sorted(set(p) - AGENT_PARAMS)
    if extra:                                    # never dropped silently (2026-12-30): an older machine says so
        raise ValueError(f"agent jobs take no setting {', '.join(map(repr, extra))} (they take: "
                         f"{', '.join(sorted(AGENT_PARAMS))}; is this machine's AIStation older?)")
    project, role, card, model = p.get("project"), p.get("role", "builder"), p.get("card"), p.get("model")
    if not isinstance(project, str) or not PROJECT_RE.match(project):
        raise ValueError("project must be a project folder's name (letters, digits, spaces, . _ -), not a path")
    ok = agent_roles()
    if role not in ok:
        raise ValueError(f"role must be one of: {', '.join(ok) or 'none (no read-only roles in kit/roles)'}; "
                         f"not {role!r}")
    if not isinstance(card, str) or not card.strip() or len(card) > AGENT_CARD_MAX:
        raise ValueError(f"card must be the task, as text of 1 to {AGENT_CARD_MAX} characters")
    out = {"project": project, "role": role, "card": card}
    if model is not None:
        if not isinstance(model, str) or not re.fullmatch(r"[A-Za-z0-9._:/-]{1,200}", model):
            raise ValueError("model must be an Ollama model name, e.g. gpt-oss-20b-32k:latest")
        out["model"] = model
    review, rmodel, rounds = p.get("review"), p.get("review_model"), p.get("rounds", 3)
    if review is not None:
        if review not in ok:
            raise ValueError(f"review must be one of: {', '.join(ok)}; not {review!r}")
        if not isinstance(rounds, int) or isinstance(rounds, bool) or not 1 <= rounds <= 5:
            raise ValueError(f"rounds must be a whole number from 1 to 5, not {rounds!r}")
        out.update(review=review, rounds=rounds)
        if rmodel is not None:
            if not isinstance(rmodel, str) or not re.fullmatch(r"[A-Za-z0-9._:/-]{1,200}", rmodel):
                raise ValueError("review_model must be an Ollama model name, e.g. qwen3.5:9b")
            out["review_model"] = rmodel
    elif rmodel is not None or "rounds" in p:
        raise ValueError("review_model and rounds go with review (the reviewing role)")
    kind = p.get("record_kind")
    if kind is not None:
        if kind not in ("log", "bug", "find"):
            raise ValueError(f"record_kind must be log, bug or find, not {kind!r}")
        out["record_kind"] = kind
    return out


def project_dir(name):
    """The folder of the project `name` on this machine (kit.projects_here), or None."""
    from . import kit
    for d in kit.projects_here():
        if d.name == name:
            return d
    return None


def _agent_ctx():
    v = roles.setting("agent_ctx")
    return v if isinstance(v, int) and not isinstance(v, bool) and 2048 <= v <= 262144 else AGENT_CTX


def _fail_argv(reason):
    return [sys.executable, "-I", "-c", "import sys; print(sys.argv[1]); sys.exit(2)", reason]


def _build_agent(p, out, tools):
    d = project_dir(p["project"])
    if d is None:
        return _fail_argv(f"this machine has no project named {p['project']} (the projects AIStation knows here)")
    model = p.get("model") or roles.setting("agent_model")
    if not model:
        return _fail_argv("no model given, and no agent model is set on this machine: python3 aistationd.py "
                          "--agent-model NAME (an Ollama model installed here), or send \"model\"")
    card = pathlib.Path(out).parent / "card.md"
    card.write_text(p["card"])
    argv = [sys.executable, "-I", str(_SCRIPTS / "agent.py"), "--project-dir", str(d),
            "--role", str(ROLES_DIR / f"{p['role']}.md"), "--model", model, "--card-file", str(card),
            "--num-ctx", str(_agent_ctx())]
    if p.get("record_kind"):
        argv += ["--record-kind", p["record_kind"]]
    if p.get("review"):
        argv += ["--review-role", str(ROLES_DIR / f"{p['review']}.md"), "--rounds", str(p["rounds"]),
                 "--review-model", p.get("review_model") or roles.setting("agent_review_model") or model]
    return argv


TYPES = {
    # A harmless job to check the whole path on real machines (writes one small text file).
    "selftest": JobType("selftest", "cpu", None, _check_selftest,
                        lambda p, out, tools: [sys.executable, "-c", _SELFTEST, str(p["seconds"]), p["text"]],
                        _progress_pct),
    # Checks the INPUT path: the file arrives, and its size + sha256 come back as a small text file.
    "checksum": JobType("checksum", "light", None, _check_checksum,
                        lambda p, out, tools: [sys.executable, "-c", _CHECKSUM, p["_inputs"]["file"]],
                        _progress_pct, inputs={"file": 20 * 10 ** 9}),
    # M12: a voice take -> cleaned take-clean.wav + an ACX report (ffmpeg only, no AI). The raw take is kept.
    "take": JobType("take", "light", "ffmpeg", _check_take, _build_take, _progress_pct, inputs={"audio": 8 * 10 ** 9}),
    # M10: a picture from a prompt (Z-Image-Turbo, 8 steps). vram_mib: MEASURED on an RTX 3060 12 GB (1344x768,
    # --offload-to-cpu, 2026-12-29): peak 7971 MiB with the desktop's 741 -> 7230 for the job, + 600 margin.
    # Loading 11 GB of weights can be quiet a while.
    "image": JobType("image", "gpu", "sd-cli", _check_image, _build_image, _progress_image, vram_mib=7800,
                     stall_s=900, ready=_image_ready),
    # M12: speech to text (whisper.cpp on the CPU): transcript.txt / .srt / .vtt from any audio or video file.
    "transcribe": JobType("transcribe", "cpu", "whisper-cli", _check_transcribe, _build_transcribe, _progress_pct,
                          inputs={"audio": 8 * 10 ** 9}, ready=_transcribe_ready),
    # Stories: write, plan + opening draft, review a text (the "story" role; the model: setting "story_model").
    # M23: a helper role on a task card in a project ON the machine that runs it, read-only (its diffs and record
    # come back to the asker). The role's own caps (max_seconds) end it long before stall_s.
    "agent": JobType("agent", "gpu", None, _check_agent, _build_agent, stall_s=3600),
    "story-writer": _story_type("story-writer"),
    "story-draft": _story_type("story-draft"),
    "story-review": _story_type("story-review"),
}


def safe_name(name, fallback="input"):
    """A file name that matches NAME_RE: "my take 1.wav" -> "my_take_1.wav"; nothing usable -> fallback."""
    s = re.sub(r"[^A-Za-z0-9._-]+", "_", name or "").lstrip("._-")[:120]
    return s if NAME_RE.match(s) else fallback


def check_inputs(jt, inputs):
    """{key: path} for a job of type jt: every declared input given, nothing else, each within its size cap."""
    inputs = dict(inputs or {})
    missing = [k for k in jt.inputs if k not in inputs]
    extra = [k for k in inputs if k not in jt.inputs]
    if missing:
        raise ValueError(f"{jt.name} needs the file(s): {', '.join(missing)}")
    if extra:
        raise ValueError(f"{jt.name} takes no file named {', '.join(extra)}")
    for k, p in inputs.items():
        size = os.path.getsize(p)
        if size > jt.inputs[k]:
            raise ValueError(f"{k} is {size / 1e9:.1f} GB; {jt.name} takes at most {jt.inputs[k] / 1e9:.1f} GB")
    return inputs


def slot_of(jt, params):
    return params.get("slot", jt.slot) if jt.name == "selftest" else jt.slot


# ---------- the store and the queues ----------
DURATIONS = DIR / "durations.json"     # the last 10 run times of each job type (ETA before progress shows)


def _durations(path):
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _times(data, jtype):
    t = data.get(jtype)
    return [float(x) for x in t if isinstance(x, (int, float)) and x > 0] if isinstance(t, list) else []


def record_duration(jtype, seconds, path=None):
    """Keeps the last 10 run times (seconds) of a job type; a broken file starts fresh."""
    path = path or DURATIONS
    if not isinstance(seconds, (int, float)) or seconds <= 0:
        return
    data = _durations(path)
    data[jtype] = (_times(data, jtype) + [round(float(seconds), 1)])[-10:]
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2))
    os.replace(tmp, path)


def typical_duration(jtype, path=None):
    """The median of the kept run times of a job type, or None if there are none."""
    t = sorted(_times(_durations(path or DURATIONS), jtype))
    if not t:
        return None
    m = len(t) // 2
    return t[m] if len(t) % 2 else (t[m - 1] + t[m]) / 2


def eta_seconds(progress, elapsed, typical):
    """Seconds left: from the progress so far, else from the typical run time; None if neither is known."""
    if progress and 0 < progress < 100:
        return round(elapsed * (100 - progress) / progress)
    if isinstance(typical, (int, float)):
        return max(0, round(typical - elapsed))
    return None


def _gpu_memory():
    from . import ollama_api
    return ollama_api.gpu_memory()


def _now():
    return datetime.datetime.now().isoformat(timespec="seconds")


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


class Jobs:
    """All jobs of this machine. ollama_busy(slot) -> model names loaded in that slot's Ollama (job waits)."""

    def __init__(self, ollama_busy=lambda slot: [], power=None, base=None, poll=2.0):
        self.base = base or DIR
        self.base.mkdir(parents=True, exist_ok=True)
        self.boot = secrets.token_hex(8)
        self.ollama_busy, self.power, self.poll = ollama_busy, power, poll
        self.lock = threading.Lock()
        self.wake = threading.Condition(self.lock)
        self.running = {}                  # slot -> (job id, Popen)
        self.cancel_wanted = set()
        self.cancel_why = {}             # job id -> the reason given with the cancel
        self.gpu_memory = _gpu_memory     # (used, total) MiB or None; a parameter for the tests
        self.stopped = False
        self._mark_lost()
        self.workers = [threading.Thread(target=self._worker, args=(s,), daemon=True, name=f"jobs-{s}")
                        for s in SLOTS]
        for w in self.workers:
            w.start()

    # job.json
    def _path(self, jid):
        if not ID_RE.match(jid or ""):
            raise KeyError(jid)
        return self.base / jid

    def _read(self, jid):
        try:
            return json.loads((self._path(jid) / "job.json").read_text())
        except (OSError, ValueError):
            raise KeyError(jid) from None

    def _write(self, job):
        d = self._path(job["id"])
        tmp = d / "job.json.tmp"
        tmp.write_text(json.dumps(job, indent=2))
        os.replace(tmp, d / "job.json")

    def _update(self, jid, **kv):
        job = self._read(jid)
        if job["state"] in FINAL and "state" not in kv:
            return job                             # a late progress / reason note never changes a finished job
        job.update(kv)
        self._write(job)
        return job

    def _mark_lost(self):
        for d in self.base.glob("job_*"):
            try:
                job = json.loads((d / "job.json").read_text())
            except (OSError, ValueError):
                continue
            if job.get("state") in ("queued", "running"):
                job.update(state="lost", ended=_now(),
                           reason="the AIStation daemon on this machine restarted while the job was "
                                  + job["state"])
                self._write(job)
                team.log(f"jobs: {job['id']} ({job.get('type')}) lost: daemon restarted")

    # the API side
    def submit(self, jtype, params, who="", dest=None, inputs=None, move=False):
        """inputs: {key: path of a file here}; the files are copied (or moved, for uploads) into the job."""
        jt = TYPES.get(jtype)
        if jt is None:
            raise ValueError(f"no job type {jtype!r} here (types: {', '.join(sorted(TYPES))})")
        params = jt.check(dict(params or {}))
        inputs = check_inputs(jt, inputs)
        slot = slot_of(jt, params)
        if "hub" in roles.roles():
            raise PermissionError("this machine is the hub: it stores and routes jobs but runs none")
        if slot in AI_SLOTS and roles.caps()[slot] == 0:
            raise PermissionError(f"this machine runs no AI on its {slot.upper()} (caps 0)")
        if jt.tool and not roles.tools().get(jt.tool):
            raise LookupError(f"{jt.tool} isn't installed on this machine")
        why = jt.ready() if jt.ready else None             # what only the machine doing it can check
        if why:
            raise LookupError(why)
        jid = "job_" + secrets.token_hex(8)
        d = self.base / jid
        (d / "out").mkdir(parents=True)
        names = {}
        try:
            for k, src in inputs.items():
                (d / "in").mkdir(exist_ok=True)
                name = safe_name(os.path.basename(src), k)
                (shutil.move if move else shutil.copyfile)(src, d / "in" / name)
                names[k] = name
        except OSError:
            shutil.rmtree(d, ignore_errors=True)
            raise
        job = {"id": jid, "type": jtype, "params": params, "slot": slot, "state": "queued", "reason": "",
               "progress": 0, "created": _now(), "started": None, "ended": None, "boot": self.boot,
               "from": who, "dest": dest, "outputs": [], "inputs": names}
        with self.lock:
            self._write(job)
            self.wake.notify_all()
        team.log(f"jobs: {jid} {jtype} queued on the {slot.upper()} (from {who or 'here'})")
        return job

    def get(self, jid):
        return self._read(jid)

    def list(self, limit=50):
        out = []
        for d in sorted(self.base.glob("job_*"), key=lambda p: p.stat().st_mtime, reverse=True)[:limit]:
            try:
                out.append(json.loads((d / "job.json").read_text()))
            except (OSError, ValueError):
                pass
        return out

    def cancel(self, jid, reason=None):
        """reason: what the asker is told (e.g. "stopped by pc2's user"); default: when it was cancelled."""
        with self.lock:
            job = self._read(jid)
            if job["state"] in FINAL:
                return job
            if job["state"] == "queued":
                job.update(state="cancelled", ended=_now(), reason=reason or "cancelled before it started")
                self._write(job)
                return job
            self.cancel_wanted.add(jid)
            if reason:
                self.cancel_why[jid] = reason
            run = next((p for s, (i, p) in self.running.items() if i == jid), None)
        if run and run.poll() is None:
            run.terminate()
        return self._read(jid)

    def active(self):
        """The jobs here that are queued or running (newest last), for the working-mode card."""
        out = []
        for d in sorted(self.base.glob("job_*")):
            try:
                j = json.loads((d / "job.json").read_text())
            except (OSError, ValueError):
                continue
            if j.get("state") in ("queued", "running"):
                out.append(j)
        return sorted(out, key=lambda j: j.get("created", ""))

    def waiting(self):
        """How many jobs here are queued or running (the after-work sleep waits for them)."""
        n = 0
        for d in self.base.glob("job_*"):
            try:
                n += json.loads((d / "job.json").read_text()).get("state") in ("queued", "running")
            except (OSError, ValueError):
                pass
        return n

    def busy_slots(self):
        """{slot: job id} of what runs now (the daemon refuses Ollama loads there)."""
        with self.lock:
            return {s: i for s, (i, _p) in self.running.items()}

    def file_path(self, jid, name):
        """Path of a result file, or KeyError. Only names listed in the job's outputs."""
        job = self._read(jid)
        if not NAME_RE.match(name or "") or name not in {o["name"] for o in job.get("outputs", [])}:
            raise KeyError(name)
        p = self._path(jid) / "out" / name
        if not p.is_file():
            raise KeyError(name)
        return p

    def cleanup(self, days=KEEP_DAYS):
        """Deletes finished jobs older than `days`. Returns how many."""
        cut = time.time() - days * 86400
        n = 0
        for d in self.base.glob("job_*"):
            try:
                job = json.loads((d / "job.json").read_text())
            except (OSError, ValueError):
                continue
            if job.get("state") in FINAL and (d / "job.json").stat().st_mtime < cut:
                shutil.rmtree(d, ignore_errors=True)
                n += 1
        if n:
            team.log(f"jobs: cleaned up {n} job(s) older than {days} days")
        return n

    # the worker side
    def _next(self, slot):
        """The oldest queued job for this slot (FIFO), or None."""
        best = None
        for d in self.base.glob("job_*"):
            try:
                job = json.loads((d / "job.json").read_text())
            except (OSError, ValueError):
                continue
            if job.get("state") == "queued" and job.get("slot") == slot and (best is None or
                                                                             job["created"] < best["created"]):
                best = job
        return best

    def close(self):
        """Stops the workers and any running job (it ends as lost; for tests and daemon shutdown)."""
        with self.lock:
            self.stopped = True
            self.wake.notify_all()
            procs = [p for _i, p in self.running.values()]
        for p in procs:
            if p.poll() is None:
                p.terminate()

    def _worker(self, slot):
        while not self.stopped:
            try:
                self._step(slot)
            except Exception as e:                 # a bad job must never kill the slot's queue
                team.log(f"jobs: {slot} worker error: {type(e).__name__}: {e}")
                time.sleep(self.poll)

    def _step(self, slot):
        """One turn of a slot's worker: run the oldest queued job, or wait."""
        with self.lock:
            if self.stopped:
                return
            job = self._next(slot)
            if job is None:
                self.wake.wait(self.poll)
                return
        held = self.ollama_busy(slot) if slot in AI_SLOTS else []
        if held:
            why = f"waiting: the {slot.upper()} holds {', '.join(held)}"
            with self.lock:
                cur = self._read(job["id"])
                if cur["state"] == "queued" and cur.get("reason") != why:
                    self._update(job["id"], reason=why)
            time.sleep(self.poll)
            return
        self._run(slot, job)

    def _run(self, slot, job):
        """Runs one job. Whatever goes wrong, the process is stopped, files closed, the slot freed, and the job
        ends in a final state (never stuck at "running")."""
        jid = job["id"]
        log = p = None
        try:
            with (self.power.working() if self.power else _Null()):
                log, p = self._start(slot, job)
                if p is not None:
                    self._finish(slot, job, log, p)
        except Exception as e:
            team.log(f"jobs: {jid} broke: {type(e).__name__}: {e}")
            try:
                if self._read(jid)["state"] not in FINAL:
                    self._update(jid, state="failed", ended=_now(), reason=f"AIStation error: {e}")
            except (KeyError, OSError):
                pass
        finally:
            if p is not None and p.poll() is None:
                p.kill()
                p.wait()
            if p is not None and p.stdout:
                p.stdout.close()
            if log:
                log.close()
            with self.lock:
                if self.running.get(slot, (None,))[0] == jid:
                    self.running.pop(slot)
                self.cancel_wanted.discard(jid)

    def _start(self, slot, job):
        """(log file, Popen) of a started job, or (None, None) if it was cancelled or couldn't start."""
        jt = TYPES[job["type"]]
        jid, d = job["id"], self._path(job["id"])
        ins = {k: str(d / "in" / n) for k, n in (job.get("inputs") or {}).items()}
        argv = jt.build(dict(job["params"], _inputs=ins), d / "out", roles.tools())
        with self.lock:
            if self.stopped or self._read(jid)["state"] != "queued":
                return None, None                  # cancelled meanwhile
            self._update(jid, state="running", started=_now(), reason="")
            log = open(d / "log.txt", "w")
            try:
                p = subprocess.Popen(argv, cwd=d, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                     bufsize=1)
            except OSError as e:
                log.close()
                self._update(jid, state="failed", ended=_now(), reason=f"couldn't start: {e}")
                return None, None
            self.running[slot] = (jid, p)
        team.log(f"jobs: {jid} {job['type']} running on the {slot.upper()}")
        return log, p

    def _finish(self, slot, job, log, p):
        jt = TYPES[job["type"]]
        jid, d = job["id"], self._path(job["id"])
        last = 0
        seen = [time.monotonic()]                  # when the job last printed anything
        t_start = seen[0]
        stalled = threading.Event()
        quit_dog = threading.Event()
        typical = typical_duration(job["type"], self.base / "durations.json")
        first = None                               # (time, %) of the first progress line: loading isn't sampling
        if typical:                                # an ETA before the first progress line (model loading)
            self._update(jid, eta_s=eta_seconds(0, 0, typical))

        def watchdog():
            while not quit_dog.wait(min(5.0, jt.stall_s / 4)):
                if time.monotonic() - seen[0] > jt.stall_s and p.poll() is None:
                    stalled.set()
                    team.log(f"jobs: {jid} {job['type']} stalled (no output for {jt.stall_s // 60 or 1} min): "
                             f"stopping it")
                    p.terminate()
                    if not quit_dog.wait(10) and p.poll() is None:
                        p.kill()
                    return

        dog = threading.Thread(target=watchdog, daemon=True)
        dog.start()
        vram = {"base": None, "peak": None}            # GPU jobs: what the job itself used (measured, every 2 s)

        def sampler():
            while not quit_dog.wait(2.0):
                g = self.gpu_memory()
                if g:
                    vram["peak"] = max(vram["peak"] or 0, g[0])
        if slot == "gpu":
            g0 = self.gpu_memory()
            if g0:
                vram["base"] = vram["peak"] = g0[0]
                threading.Thread(target=sampler, daemon=True).start()
        try:
            for line in p.stdout:
                seen[0] = time.monotonic()
                log.write(line)
                pct = jt.progress(line.strip(), job["params"]) if jt.progress_params else jt.progress(line.strip())
                if pct is not None and pct != last and 0 <= pct <= 100:
                    last = pct
                    now = time.monotonic()
                    if first is None or pct < first[1]:      # first line, or a new pass started over
                        first = (now, pct)
                    done, took = pct - first[1], now - first[0]
                    if done > 0:                             # the rate since sampling began (not the model load)
                        eta = round(took * (100 - pct) / done)
                    elif typical:
                        eta = eta_seconds(0, now - t_start, typical)
                    else:
                        eta = None
                    self._update(jid, progress=pct, eta_s=eta)
            rc = p.wait()
        finally:
            quit_dog.set()
            dog.join(15)
        log.flush()
        with self.lock:
            cancelled = jid in self.cancel_wanted
            stopping = self.stopped
        outs = [{"name": f.name, "size": f.stat().st_size, "sha256": _sha256(f)}
                for f in sorted((d / "out").iterdir()) if f.is_file() and NAME_RE.match(f.name)]
        if cancelled:
            with self.lock:
                why = self.cancel_why.pop(jid, None) or "cancelled while running"
            st = "cancelled"
        elif stalled.is_set():
            mins = jt.stall_s / 60
            st, why = "failed", (f"stalled: it printed nothing for {mins:.0f} min, so it was stopped" if mins >= 1
                                 else f"stalled: it printed nothing for {jt.stall_s:.0f} s, so it was stopped")
        elif stopping and rc != 0:
            st, why = "lost", "the AIStation daemon on this machine stopped while the job was running"
        elif rc == 0 and outs:
            st, why = "done", ""
        elif rc == 0:
            st, why = "failed", "it finished but made no result file"
        else:
            tail = (d / "log.txt").read_text(errors="replace").strip().splitlines()[-3:]
            st, why = "failed", f"exit {rc}: " + " | ".join(tail)[-300:]
        if st == "done":
            try:
                record_duration(job["type"], time.monotonic() - t_start, self.base / "durations.json")
            except OSError as e:
                team.log(f"jobs: couldn't record {job['type']}'s run time: {e}")
        fit = {}
        if vram["base"] is not None:
            used = max(0, vram["peak"] - vram["base"])
            fit["vram_peak_mib"] = used
            s = roles.stand_in()
            if s and s.get("vram_mib") and used > s["vram_mib"]:
                fit["fit_note"] = (f"it used {used / 1024:.1f} GB of VRAM here; {s['for']} has "
                                   f"{s['vram_mib'] / 1024:.0f} GB, so there it would run partly from RAM (slower) "
                                   f"or not fit")
                team.log(f"jobs: {jid} {job['type']}: {fit['fit_note']}")
        self._update(jid, state=st, ended=_now(), reason=why, outputs=outs, eta_s=None, **fit,
                     progress=100 if st == "done" else last)
        team.log(f"jobs: {jid} {job['type']} {st}" + (f" ({why})" if why else ""))


class _Null:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False
