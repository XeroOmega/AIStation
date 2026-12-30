"""
Module for storing and validating simple recipe files (M13 beginner helper).
"""

import json
import os
import re
from datetime import datetime

NAME_RE = re.compile(r'^[a-z0-9][a-z0-9-]{0,39}$')
SECRET_RE = re.compile(
    r'(password|passwd|token|secret|api[_-]?key)\s*[=:]|'
    r'mysql\s+-p\S|'
    r'sudo\s+-S\b',
    re.IGNORECASE
)

def _validate_recipe(recipe):
    """Return None if recipe is valid, else a string with the reason."""
    name = recipe.get('name')
    about = recipe.get('about')
    steps = recipe.get('steps')
    made = recipe.get('made')

    if not isinstance(name, str) or not NAME_RE.match(name):
        return f"recipe name '{name}' must be lowercase letters, digits and '-' (1-40)"
    if not isinstance(about, str):
        return "about must be a string"
    if len(about) > 200:
        return "about must be at most 200 chars"
    if not isinstance(steps, list) or not steps:
        return "steps must be a non-empty list"
    if len(steps) > 50:
        return "steps list may contain at most 50 items"
    for i, step in enumerate(steps, start=1):
        if not isinstance(step, dict):
            return f"step {i} is not a dict"
        keys = set(step.keys())
        if keys != {"say", "command"}:
            return f"step {i} must contain exactly 'say' and 'command' keys"
        say = step.get("say")
        cmd = step.get("command")
        if not isinstance(say, str) or not say:
            return f"step {i} say must be a non-empty string"
        if not isinstance(cmd, str) or not cmd:
            return f"step {i} command must be a non-empty string"
        if len(cmd) > 1000:
            return f"step {i} command must be at most 1000 chars"
        if "\n" in cmd:
            return f"step {i} command must not contain newlines"
        if SECRET_RE.search(cmd):
            return f"step {i} command must not contain secrets"
    if not isinstance(made, str):
        return "made must be a string"
    try:
        datetime.fromisoformat(made)
    except Exception:
        return "made must be an ISO date string"
    return None

def save(folder, name, about, steps, today, *, overwrite=False):
    """Store a recipe in the given folder."""
    recipe = {"name": name, "about": about, "steps": steps, "made": today}
    reason = _validate_recipe(recipe)
    if reason:
        return {"ok": False, "reason": reason}
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, f"{name}.json")
    if os.path.exists(path) and not overwrite:
        return {"ok": False, "reason": f"a recipe named {name} already exists"}
    tmp_path = path + ".tmp"
    try:
        with open(tmp_path, "w", encoding="utf-8") as fp:
            json.dump(recipe, fp, ensure_ascii=False, indent=2)
        os.replace(tmp_path, path)
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
    return {"ok": True, "path": path}

def load(folder, name):
    """Load a recipe from the given folder."""
    if not isinstance(name, str) or not NAME_RE.match(name):
        return {"ok": False, "reason": f"recipe name '{name}' must be lowercase letters, digits and '-' (1-40)"}
    path = os.path.join(folder, f"{name}.json")
    if not os.path.exists(path):
        return {"ok": False, "reason": f"no recipe named {name}"}
    try:
        with open(path, "r", encoding="utf-8") as fp:
            data = json.load(fp)
    except Exception as e:
        return {"ok": False, "reason": f"bad JSON: {e}"}
    reason = _validate_recipe(data)
    if reason:
        return {"ok": False, "reason": reason}
    return {"ok": True, "recipe": data}

def names(folder):
    """Return sorted list of recipe names in the folder."""
    if not os.path.isdir(folder):
        return []
    files = []
    for f in os.listdir(folder):
        if f.endswith(".json") and not f.endswith(".tmp.json") and not f.endswith(".tmp"):
            files.append(f[:-5])
    return sorted(files)

def delete(folder, name):
    """Delete a recipe."""
    if not isinstance(name, str) or not NAME_RE.match(name):
        return {"ok": False, "reason": f"recipe name '{name}' must be lowercase letters, digits and '-' (1-40)"}
    path = os.path.join(folder, f"{name}.json")
    if not os.path.exists(path):
        return {"ok": False, "reason": f"no recipe named {name}"}
    os.remove(path)
    return {"ok": True}

def replay_plan(recipe):
    """Return the list of strings to show before approval."""
    steps = recipe.get("steps", [])
    total = len(steps)
    result = []
    for i, step in enumerate(steps, start=1):
        result.append(
            f"Step {i} of {total}: {step['say']}\n  runs: {step['command']}"
        )
    return result
