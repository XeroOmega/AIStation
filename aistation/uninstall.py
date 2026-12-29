"""Uninstall AIStation from this machine (Settings > Uninstall, or `aistationd.py --uninstall`).

Parts (each chosen on its own; run in this order):
- "models":  the helper models AIStation made (named helper-..., on both Ollamas); the downloaded base models stay.
- "system":  the root changes, in ONE password prompt (pkexec / sudo): setup/uninstall-system.sh (the suspend rule,
             the Ollama LAN setup, AIStation's CPU Ollama service).
- "daemon":  stop + remove the aistationd user service and the app-menu launcher.
- "state":   state/ (settings, secret, profiles on this machine, jobs, results, logs). Last, since the others read it.
Never touched: any project's files (the kit's .ai/ rules, VISION.md, agents), the downloaded base models, and the
AIStation folder itself (the code): delete that by hand afterwards; the result says where it is.
"""
import os
import pathlib
import shutil
import subprocess

from . import ollama_api, team

ROOT = pathlib.Path(__file__).resolve().parent.parent
PARTS = ("models", "system", "daemon", "state")
LABELS = {"models": "the helper models AIStation made (helper-...)",
          "system": "system changes: the suspend rule, the Ollama LAN setup, the CPU Ollama service (asks for "
                    "your password)",
          "daemon": "the background service (aistationd), the app-menu launcher, and OpenCode's \"aistation\" "
                    "provider and job tools (they need the service)",
          "state": "settings and data: config, secret, profiles on this machine, job results, logs"}
HOME = pathlib.Path.home()
UNIT = HOME / ".config/systemd/user/aistationd.service"
LAUNCHERS = [HOME / ".local/share/applications/aistation.desktop",
             HOME / ".local/share/applications/helper-manager.desktop"]


def _run(cmd, timeout=600):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError) as e:
        return 1, str(e)
    return r.returncode, (r.stdout + r.stderr).strip()


def helper_models():
    """[(host, name)] of the models AIStation made, on each Ollama that answers."""
    out = []
    for host in (ollama_api.GPU, ollama_api.CPU):
        try:
            names = [m["name"] for m in ollama_api.models(host)]
        except Exception:
            continue
        out += [(host, n) for n in names if n.split("/")[-1].startswith("helper-")]
    return out


def remove_models(say):
    found = helper_models()
    if not found:
        say("models: none made by AIStation (or Ollama isn't running)")
    for host, name in found:
        try:
            ollama_api.delete(name, host)
            say(f"models: removed {name}")
        except Exception as e:
            try:
                gone = name not in [m["name"] for m in ollama_api.models(host)]
            except Exception:
                gone = False
            if not gone:                                   # (both Ollamas may share one model store)
                say(f"models: couldn't remove {name} ({e})")


def undo_system(say, runner=_run):
    script = str(ROOT / "setup" / "uninstall-system.sh")
    if shutil.which("pkexec") and os.environ.get("DISPLAY", os.environ.get("WAYLAND_DISPLAY")):
        cmd = ["pkexec", script]                  # a password window
    else:
        cmd = ["sudo", script]                    # a terminal
    code, text = runner(cmd)
    for line in text.splitlines():
        say(f"system: {line}")
    if code:
        say(f"system: NOT undone (exit {code}; wrong password or cancelled?): run `sudo {script}` yourself")
    return code == 0


def remove_daemon(say, runner=_run):
    runner(["systemctl", "--user", "disable", "--now", "aistationd"], 60)
    for p in [UNIT] + LAUNCHERS:
        if p.exists():
            p.unlink()
            say(f"daemon: removed {p}")
    runner(["systemctl", "--user", "daemon-reload"], 60)
    runner(["update-desktop-database", str(HOME / ".local/share/applications")], 60)
    from . import lanmodels
    if lanmodels.remove_opencode():
        say(f"daemon: removed AIStation's \"aistation\" provider and job tools from {team.CONFIG}")
    say("daemon: aistationd stopped and removed")


def remove_state(say):
    st = team.STATE
    if st.resolve().parent != ROOT.resolve() or st.name != "state":
        say(f"state: not removed ({st} isn't AIStation's own state folder)")       # never a wrong rmtree
        return
    shutil.rmtree(st, ignore_errors=True)
    say(f"state: removed {st}")


def run(parts, say=print, runner=_run):
    """Removes the chosen parts, in PARTS order. say(text) gets one line per step. Returns the closing note."""
    parts = [p for p in PARTS if p in set(parts)]
    if not parts:
        return "nothing chosen: nothing removed"
    team.log(f"uninstall: removing {', '.join(parts)}")
    if "models" in parts:
        remove_models(say)
    if "system" in parts:
        undo_system(say, runner)
    if "daemon" in parts:
        remove_daemon(say, runner)
    if "state" in parts:
        remove_state(say)
    left = [LABELS[p].split(":")[0] for p in PARTS if p not in parts]
    note = "Uninstalled: " + ", ".join(parts) + "."
    if left:
        note += " Kept: " + "; ".join(left) + "."
    note += (f" Your projects' files were not touched. Left as they are (yours, maybe used elsewhere): your SSH key,"
             f" the helper entries in OpenCode's config, linger, the apt packages. The code is still in {ROOT}:"
             f" delete that folder to finish.")
    say(note)
    return note
