"""
Helper maker for AIStation. Implements planning, applying, and undoing helper creation steps.
"""

import json
import os
import re

_NAME_RE = re.compile(r"^[a-z][a-z0-9-]{1,30}$")
_PLACEHOLDER_RE = re.compile(r"\{\{.*?\}\}")


def _check_inside_workspace(rel: str, workspace: str) -> bool:
    """Return True if rel is inside workspace."""
    full = os.path.realpath(os.path.join(workspace, rel))
    common = os.path.commonpath([full, os.path.realpath(workspace)])
    return common == os.path.realpath(workspace)


def plan(name, base, ctx, role, template, workspace) -> dict:
    """Plan creation of a helper."""
    # Validate inputs
    if not isinstance(name, str) or not _NAME_RE.fullmatch(name):
        return {"ok": False,
                "reason": f"the name '{name}' must be lowercase letters, digits and '-', 2-31 characters, starting with a letter"}
    if not isinstance(base, str) or not base:
        return {"ok": False,
                "reason": f"the base '{base}' must be a non-empty string"}
    if not isinstance(ctx, int) or not (2048 <= ctx <= 262144):
        return {"ok": False,
                "reason": f"the ctx '{ctx}' must be an integer between 2048 and 262144"}
    if role not in ("gpu", "cpu"):
        return {"ok": False,
                "reason": f"the role '{role}' must be 'gpu' or 'cpu'"}
    if not isinstance(template, str):
        return {"ok": False,
                "reason": f"the template must be a string"}
    if not isinstance(workspace, str) or not os.path.isdir(workspace):
        return {"ok": False,
                "reason": f"the workspace '{workspace}' must be an existing directory"}

    workspace_real = os.path.realpath(workspace)
    agent = name
    model = f"helper-{name}"
    ollama = {
        "name": model,
        "from": base,
        "parameters": {"num_ctx": ctx},
    }
    if role == "cpu":
        ollama["parameters"]["num_gpu"] = 0

    slot_word = "GPU" if role == "gpu" else "system RAM"
    content = template.replace("{{agent}}", agent)
    content = content.replace("{{model}}", f"ollama/{model}")
    content = content.replace("{{slot_word}}", slot_word)

    leftovers = _PLACEHOLDER_RE.findall(content)
    if leftovers:
        return {"ok": False,
                "reason": f"unrecognized placeholder: {leftovers[0]}"}

    agent_file_rel = os.path.join(".opencode", "agents", f"{agent}.md")
    agent_file_abs = os.path.realpath(os.path.join(workspace, agent_file_rel))
    if os.path.commonpath([agent_file_abs, workspace_real]) != workspace_real:
        return {"ok": False,
                "reason": f"{agent_file_rel} is outside the workspace"}

    if os.path.exists(agent_file_abs):
        return {"ok": False,
                "reason": f"{agent_file_rel} already exists: pick another name"}

    files = {agent_file_rel: content}
    dirs = [os.path.join(".ai", "records", agent)]
    opencode_entry = {
        "model": model,
        "entry": {
            "name": model,
            "limit": {"context": ctx, "output": min(ctx // 4, 16384)},
        },
    }

    return {
        "ok": True,
        "model": model,
        "ollama": ollama,
        "files": files,
        "dirs": dirs,
        "opencode_entry": opencode_entry,
    }


def apply(workspace, p) -> dict:
    """Apply the plan to the workspace."""
    if not p.get("ok"):
        return {"ok": False, "reason": "invalid plan"}
    workspace_real = os.path.realpath(workspace)

    # Validate that files and dirs are relative strings
    if not isinstance(p.get("files"), dict):
        return {"ok": False, "reason": "files must be a dict"}
    for rel in p["files"].keys():
        if not isinstance(rel, str) or os.path.isabs(rel):
            return {"ok": False, "reason": f"invalid file path '{rel}'"}
        if not _check_inside_workspace(rel, workspace):
            return {"ok": False, "reason": f"file path '{rel}' is outside workspace"}
    if not isinstance(p.get("dirs"), list):
        return {"ok": False, "reason": "dirs must be a list"}
    for rel in p["dirs"]:
        if not isinstance(rel, str) or os.path.isabs(rel):
            return {"ok": False, "reason": f"invalid dir path '{rel}'"}
        if not _check_inside_workspace(rel, workspace):
            return {"ok": False, "reason": f"dir path '{rel}' is outside workspace"}

    # Check for existing files
    for rel in p["files"]:
        abs_path = os.path.realpath(os.path.join(workspace, rel))
        if os.path.exists(abs_path):
            return {"ok": False,
                    "reason": f"{rel} already exists: pick another name"}

    # Create dirs (track newly created)
    new_dirs = []
    for rel in p["dirs"]:
        abs_dir = os.path.realpath(os.path.join(workspace, rel))
        if not os.path.isdir(abs_dir):
            os.makedirs(abs_dir, exist_ok=True)
            new_dirs.append(rel)

    # Write files
    for rel, content in p["files"].items():
        abs_path = os.path.realpath(os.path.join(workspace, rel))
        os.makedirs(os.path.dirname(abs_path), exist_ok=True)
        with open(abs_path, "w", encoding="utf-8") as f:
            f.write(content)

    # Write manifest
    agent = p["model"].split("-", 1)[1]
    manifest_rel = os.path.join(".ai", "helper-maker", f"{agent}.json")
    manifest_abs = os.path.realpath(os.path.join(workspace, manifest_rel))
    manifest_dir = os.path.dirname(manifest_abs)
    os.makedirs(manifest_dir, exist_ok=True)
    manifest_data = {
        "model": p["model"],
        "files": list(p["files"].keys()),
        "dirs": new_dirs,
        "opencode_entry": p["opencode_entry"],
    }
    with open(manifest_abs, "w", encoding="utf-8") as f:
        json.dump(manifest_data, f, indent=2)

    return {"ok": True, "manifest": manifest_rel}


def undo(workspace, agent) -> dict:
    """Undo helper creation."""
    if not isinstance(agent, str) or not _NAME_RE.fullmatch(agent):
        return {"ok": False,
                "reason": f"the agent '{agent}' must be lowercase letters, digits and '-', 2-31 characters, starting with a letter"}
    workspace_real = os.path.realpath(workspace)

    manifest_rel = os.path.join(".ai", "helper-maker", f"{agent}.json")
    manifest_abs = os.path.realpath(os.path.join(workspace, manifest_rel))
    if not os.path.exists(manifest_abs):
        return {"ok": False,
                "reason": f"no helper named {agent} was made here"}
    if os.path.commonpath([manifest_abs, workspace_real]) != workspace_real:
        return {"ok": False,
                "reason": "manifest points outside workspace"}

    try:
        with open(manifest_abs, "r", encoding="utf-8") as f:
            manifest = json.load(f)
    except Exception:
        return {"ok": False,
                "reason": "invalid manifest"}

    removed = []
    kept = []

    # Verify all listed paths are inside workspace
    for rel in manifest.get("files", []) + manifest.get("dirs", []):
        abs_path = os.path.realpath(os.path.join(workspace, rel))
        if os.path.commonpath([abs_path, workspace_real]) != workspace_real:
            return {"ok": False,
                    "reason": f"outside path {rel} in manifest"}

    # Remove files
    for rel in manifest.get("files", []):
        abs_path = os.path.realpath(os.path.join(workspace, rel))
        if os.path.exists(abs_path) and os.path.isfile(abs_path):
            os.remove(abs_path)
            removed.append(rel)

    # Remove dirs if empty
    for rel in manifest.get("dirs", []):
        abs_path = os.path.realpath(os.path.join(workspace, rel))
        if os.path.isdir(abs_path) and not os.listdir(abs_path):
            os.rmdir(abs_path)
            removed.append(rel)
        elif os.path.isdir(abs_path):
            kept.append(rel)

    # Remove manifest itself
    if os.path.exists(manifest_abs):
        os.remove(manifest_abs)

    return {
        "ok": True,
        "removed": removed,
        "kept": kept,
        "model": f"helper-{agent}",
        "opencode_entry": manifest.get("opencode_entry"),
    }

