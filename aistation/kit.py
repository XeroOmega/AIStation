"""The rules + teaching kit (M15): the same helper rules, records and review flow as the owner's main workspace, set up
on any machine and project, filled in for that machine's name and roles.

plan(...) says what would be written; install(plan) writes it. Safety: only NEW files are written. A file that
already exists is never changed: if the kit's version differs, it goes next to it as <file>.aistation-new for the owner
to compare (and is skipped if that exists too). Templates are in kit/ (the auditor edits them, never a local AI).
One exception, so a lesson learnt in one project reaches all of them: `.ai/COMMON-RULES.md` is MANAGED by the kit.
It ends with a fingerprint of its own text; while that still matches (nobody edited it), a newer kit version replaces
it ("update"). An edited copy is treated like any other file (kept; the new one goes to .aistation-new).
Every project also gets VISION.md (purpose, scope, non-negotiables), written once for the commander and the auditor to fill.
"""
import hashlib
import os
import datetime
import difflib
import pathlib
import socket

from . import roles, team

KIT = pathlib.Path(__file__).resolve().parent.parent / "kit"
GLOBAL_AGENTS = pathlib.Path.home() / ".config" / "opencode" / "AGENTS.md"
GPU_MODEL = "ollama/helper"           # generic names: the Team tab swaps in the real model per machine
CPU_MODEL = "ollama-cpu/helper-ram"

_CONTEXT = """# {project_name}: project facts (for the local helpers)

Set up by AIStation on {machine} ({date}). {auditor} and {commander} fill this in; local AIs only read it.

## What this project is
(one paragraph: what it is for, who uses it)

## Where things are
- (folder): (what's in it)

## How it is built / run / tested
(the commands, or "not set up yet")
"""
MANAGED = ("COMMON-RULES.md",)
_MARK = "<!-- aistation-kit: managed file, do not edit (sha256 {}) -->"
_MARK_RE = __import__("re").compile(r"\n<!-- aistation-kit: managed file, do not edit \(sha256 ([0-9a-f]{64})\) -->\n$")
_HEADS = {"history.md": "# Review history\n\nThe auditor's verdict on each helper record, newest last.\n",
          "lessons.md": "# Lessons\n\nMistakes found in reviews, each turned into a standing rule in RULES.md.\n",
          "CHANGELOG.md": "# Changes made through helper work\n\nFile changes that passed review, newest last.\n"}


def kit_version():
    """A short id of the common rules' template: changes whenever the auditor adds a lesson."""
    return hashlib.sha256((KIT / "COMMON-RULES.md").read_bytes()).hexdigest()[:10]


def _managed(text):
    """The text with its fingerprint line added."""
    return text + "\n" + _MARK.format(hashlib.sha256(text.encode()).hexdigest()) + "\n"


def _untouched(have):
    """True if a managed file still matches its own fingerprint (nobody edited it)."""
    m = _MARK_RE.search(have)
    return bool(m) and hashlib.sha256(have[:m.start()].encode()).hexdigest() == m.group(1)


def _fill(text, values):
    for k, v in values.items():
        text = text.replace("{{" + k + "}}", v)
    if "{{" in text:
        raise ValueError(f"kit template has an unfilled field: {text[text.index('{{'):][:40]}")
    return text


def _edit_perms(project, dirs, agent):
    out = []
    for d in list(dirs) + [f".ai/records/{agent}"]:
        d = d.strip("/")
        for res in (f"{d}/*", f"{project}/{d}/*"):
            out.append(f"  - action: edit\n    resource: \"{res}\"\n    effect: allow")
    return "\n".join(out)


SKILLS = ("aistation", "aistation-image", "aistation-story", "aistation-transcribe", "aistation-voice")


def find_story_model(machine_roles, machine, peers=None, info_fn=None):
    """The model the story-writer agent uses, as OpenCode names it through AIStation's model address (M20):
    "aistation/<machine>/<model>" of the machine with the story role (this one first, else a peer that answers),
    or None (then no story-writer agent: nothing could run it)."""
    if "story" in machine_roles and roles.setting("story_model"):
        return f"aistation/{machine}/{roles.setting('story_model')}"
    from . import nodes
    from .node_api import NodeClient
    info_fn = info_fn or (lambda n: NodeClient(n["host"], n.get("port", 11500)).info())
    for n in (nodes.load() if peers is None else peers):
        try:
            info = info_fn(n)
        except Exception:
            continue
        if "story" in (info.get("roles") or []) and info.get("story_model"):
            return f"aistation/{n.get('name') or info.get('host')}/{info['story_model']}"
    return None


def plan(project, project_name=None, edit_dirs=(), machine=None, machine_roles=None, gpu_model=None,
         cpu_model=None, global_agents=GLOBAL_AGENTS, story_model=None):
    """[(path, text)] the kit would write for this project on this machine.
    No helpers on a hub (it runs no AI); the beginner agent where the machine has the automation role.
    Models: given, else this machine's settings "gpu_model" / "cpu_model", else generic names."""
    gpu_model = gpu_model or roles.setting("gpu_model") or GPU_MODEL
    cpu_model = cpu_model or roles.setting("cpu_model") or CPU_MODEL
    project = pathlib.Path(project).expanduser().resolve()
    rl = roles.roles() if machine_roles is None else list(machine_roles)
    base = {"machine": machine or socket.gethostname(), "roles": ", ".join(rl) or "none set",
            "project": str(project), "project_name": project_name or project.name,
            "edit_dirs": ", ".join(f"`{d}`" for d in edit_dirs) or "nowhere (read-only helpers)",
            "date": datetime.date.today().isoformat(),
            "owner": roles.setting("owner") or "the owner"}       # state/config.json "owner": a name, never in code
    base["commander"] = roles.setting("commander") or base["owner"]   # the one who decides rules + training
    from .command import auditor
    base["auditor"] = auditor()                                       # who reviews the helpers (default Claude)
    out = [(pathlib.Path(global_agents), _fill((KIT / "global-AGENTS.md").read_text(), base))]
    if "hub" in rl:
        return out
    from .jobs import TYPES
    for sk in SKILLS:                         # every model may use AIStation's jobs when it needs them
        skill = pathlib.Path(global_agents).parent / "skills" / sk / "SKILL.md"
        out.append((skill, _fill((KIT / f"skill-{sk}.md").read_text(),
                                 dict(base, aistation_dir=str(KIT.parent), types=", ".join(sorted(TYPES))))))
    v = dict(base, machine=base["machine"])
    out.append((project / ".ai" / "COMMON-RULES.md",
                _managed(_fill((KIT / "COMMON-RULES.md").read_text(), dict(v, kit_version=kit_version())))))
    out.append((project / ".ai" / "RULES.md", _fill((KIT / "RULES.md").read_text(), v)))
    out.append((project / "VISION.md", _fill((KIT / "VISION.md").read_text(), v)))
    out.append((project / "PROJECT_CONTEXT.md", _CONTEXT.format(**base)))
    for name, head in _HEADS.items():
        out.append((project / ".ai" / name, head))
    helper = (KIT / "helper.md").read_text()
    for agent, slot_word, model, speed in (
            ("helper", "GPU", gpu_model, "the fast one, for short, high-priority tasks."),
            ("helper-ram", "system RAM", cpu_model, "slower, for long careful tasks; leaves the GPU free.")):
        out.append((project / ".opencode" / "agents" / f"{agent}.md",
                    _fill(helper, dict(v, agent=agent, slot_word=slot_word, model=model, speed=speed,
                                       worker_roles=f"code ({slot_word} of {v['machine']})",
                                       edit_permissions=_edit_perms(project, edit_dirs, agent)))))
        out.append((project / ".ai" / "records" / agent / ".keep", ""))
    sm = story_model if story_model is not None else find_story_model(rl, base["machine"])
    if sm:                                    # the story role's worker, on the story machine's model
        out.append((project / ".opencode" / "agents" / "story-writer.md",
                    _fill((KIT / "story-writer.md").read_text(),
                          dict(v, agent="story-writer", story_model=sm,
                               edit_permissions=_edit_perms(project, ["stories"], "story-writer")))))
        out.append((project / ".ai" / "records" / "story-writer" / ".keep", ""))
    if "automation" in rl:
        out.append((project / ".opencode" / "agents" / "novice.md",
                    _fill((KIT / "novice.md").read_text(), dict(v, gpu_model=gpu_model))))
    return out


def check(items):
    """[(path, text, status, diff)]: status new | same | update (a managed file nobody edited: replaced) |
    differs (-> .aistation-new) | blocked (both exist)."""
    out = []
    for path, text in items:
        if not path.exists():
            out.append((path, text, "new", ""))
            continue
        have = path.read_text(errors="replace")
        if have == text:
            out.append((path, text, "same", ""))
            continue
        side = path.with_name(path.name + ".aistation-new")
        if path.name in MANAGED and _untouched(have):
            diff = "".join(difflib.unified_diff(have.splitlines(True), text.splitlines(True), str(path), str(path), n=0))
            out.append((path, text, "update", diff))
            continue
        diff = "".join(difflib.unified_diff(have.splitlines(True), text.splitlines(True), str(path),
                                            str(side), n=1))
        out.append((path, text, "blocked" if side.exists() else "differs", diff))
    return out


def install(checked):
    """Writes the new files and the .aistation-new copies. Never changes an existing file. Returns written paths."""
    done = []
    for path, text, status, _diff in checked:
        if status == "update":
            tmp = path.with_name(path.name + ".aistation-tmp")
            tmp.write_text(text)
            os.replace(tmp, path)                     # all at once: a reader never sees half a file
            done.append(path)
            continue
        if status == "new":
            target = path
        elif status == "differs":
            target = path.with_name(path.name + ".aistation-new")
        else:
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        with open(target, "x") as f:                  # "x": fails rather than overwrite, even in a race
            f.write(text)
        done.append(target)
    if done:
        team.log(f"kit: wrote {len(done)} file(s): " + ", ".join(str(p) for p in done))
    return done


def projects_here(host=None):
    """Every project folder on this machine that AIStation knows: the profiles' projects whose machine is this one,
    and the "workspace" setting. Only folders that exist; each once."""
    from . import profiles
    host = host or socket.gethostname()
    found = []
    ws = roles.setting("workspace")
    if ws:
        found.append(ws)
    for p in profiles.all_profiles():
        for pr in p.get("projects") or []:
            if pr.get("machine") == host and pr.get("path"):
                found.append(pr["path"])
    out = []
    for f in found:
        d = pathlib.Path(f).expanduser().resolve()
        if d.is_dir() and d not in out:
            out.append(d)
    return out
