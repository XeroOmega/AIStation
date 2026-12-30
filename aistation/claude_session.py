"""M23: who may use Claude here (only the owner's profile), and the temporary RAM-only login folder for the owner's
sign-in on another person's computer (made in /run/user/<uid>, removed at sign-out, profile switch, idle lock,
reclaim and start). Never opens or lists anything INSIDE a Claude folder. CLAUDE_CONFIG_DIR is a GUESS still to
verify in Claude Code's docs. Written by gpt-oss-20b (2 rounds), reviewed and fixed by Claude 2026-12-30."""

import os
import re
import shutil
import stat

PREFIX = "aistation-claude-"
_SESSION_ID_RE = re.compile(r"^[a-z0-9]{8,32}$")


def allowed(owner, computer_user, owner_account, active_profile):
    """Determine whether the current profile may use Claude.
    Returns a dict with keys: ok, allowed, mode, say.
    """
    for name, val in (("owner", owner), ("computer_user", computer_user),
                      ("owner_account", owner_account)):
        if not isinstance(val, str):
            return {"ok": False, "reason": f"{name} must be a string"}
    if active_profile is not None and not isinstance(active_profile, str):
        return {"ok": False, "reason": "active_profile must be a string"}

    if active_profile != owner:
        active = active_profile or "none"
        return {
            "ok": True,
            "allowed": False,
            "mode": None,
            "say": f"Claude here runs on {owner}'s subscription: only {owner} can use it "
                   f"(the active profile is {active})"
        }

    if computer_user == owner_account:
        return {
            "ok": True,
            "allowed": True,
            "mode": "own",
            "say": f"{owner} uses Claude on their own computer account (the normal login stays)"
        }

    return {
        "ok": True,
        "allowed": True,
        "mode": "temporary",
        "say": f"{owner} uses Claude on {computer_user}'s computer: the login is temporary, kept in RAM only, and removed at sign-out"
    }


def temp_dir(run_base, session_id):
    """Create a temporary folder for a Claude session.
    Returns {"ok": True, "path": path, "env": {"CLAUDE_CONFIG_DIR": path}}
    or {"ok": False, "reason": ...}."""
    if not isinstance(run_base, str) or not isinstance(session_id, str):
        return {"ok": False, "reason": "run_base and session_id must be strings"}

    if not _SESSION_ID_RE.match(session_id):
        return {"ok": False, "reason": "session_id must be 8-32 lowercase letters and digits"}

    if not os.path.isdir(run_base):
        return {"ok": False, "reason": f"{run_base} is not an existing directory"}

    target = os.path.join(run_base, PREFIX + session_id)
    if os.path.exists(target):
        return {"ok": False, "reason": f"{target} already exists"}

    try:
        os.makedirs(target, mode=0o700, exist_ok=False)
        os.chmod(target, 0o700)
    except Exception as exc:
        return {"ok": False, "reason": f"cannot create {target}: {exc}"}

    return {
        "ok": True,
        "path": target,
        "env": {"CLAUDE_CONFIG_DIR": target}
    }


def remove(run_base, session_id):
    """Remove the temporary session folder. Returns {"ok": True, "removed": bool}
    or {"ok": False, "reason": ...}."""
    if not isinstance(run_base, str) or not isinstance(session_id, str):
        return {"ok": False, "reason": "run_base and session_id must be strings"}

    # Reject unsafe session_id that could traverse directories
    if '..' in session_id or '/' in session_id or os.path.isabs(session_id):
        return {"ok": False, "reason": "session_id must be a simple identifier without path components"}

    target = os.path.join(run_base, PREFIX + session_id)
    abs_run_base = os.path.abspath(run_base)
    abs_target = os.path.abspath(target)

    # Ensure the target is a direct child of run_base
    if os.path.dirname(abs_target) != abs_run_base:
        return {"ok": False, "reason": f"{target} is not a child of run_base"}

    if os.path.islink(target):                     # even a dangling one: never followed, never "not there"
        return {"ok": False, "reason": f"{target} is a symlink, not a session folder: nothing was removed"}
    if os.path.exists(target):
        # remove directory tree
        try:
            shutil.rmtree(target)
            return {"ok": True, "removed": True}
        except Exception as exc:
            return {"ok": False, "reason": f"cannot remove {target}: {exc}"}

    # Target does not exist: always report success, regardless of session_id format
    return {"ok": True, "removed": False}


def sweep(run_base):
    """Remove all temporary Claude session folders in run_base.
    Returns {"ok": True, "removed": [folder names]}."""
    if not isinstance(run_base, str):
        return {"ok": False, "reason": "run_base must be a string"}

    removed = []
    if not os.path.isdir(run_base):
        return {"ok": True, "removed": []}

    for name in os.listdir(run_base):
        if not name.startswith(PREFIX):
            continue
        full = os.path.join(run_base, name)
        if os.path.islink(full):
            try:
                os.unlink(full)
                removed.append(name)
            except Exception:
                continue
        elif os.path.isdir(full):
            try:
                shutil.rmtree(full)
                removed.append(name)
            except Exception:
                continue
    return {"ok": True, "removed": removed}


def end_events():
    """Return the tuple of events that trigger cleanup."""
    return ("sign-out", "profile-switch", "idle-lock", "reclaim", "start")


def on_event(run_base, session_id, event):
    """Handle a system event for session cleanup.
    For any of the events calls remove (for "start": sweep).
    Unknown events return {"ok": False, "reason": ...}."""
    if event not in end_events():
        return {"ok": False, "reason": f"unknown event {event}"}

    if event == "start":
        return sweep(run_base)

    return remove(run_base, session_id)
