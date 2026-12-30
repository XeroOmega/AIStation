"""M23: role files (kit/roles/<name>.md): a "---" header the runner enforces (slot, tools, caps) + the system
prompt. Written by gpt-oss-20b against Claude's fixed tests (2026-12-30, round 3), reviewed by Claude."""

import os
import re
from typing import Dict, Any

ALLOWED_TOOLS = (
    "read",
    "grep",
    "glob",
    "write_record",
    "propose_diff",
    "build",
)

DEFAULTS = {"max_steps": 20, "max_seconds": 600, "max_tokens": 60000}


def parse(text: str) -> Dict[str, Any]:
    """
    Parse a role definition Markdown file content.
    Returns {"ok": True, "role": {...}} or {"ok": False, "reason": "..."}.
    """
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {"ok": False, "reason": "the header is missing"}
    try:
        end_idx = lines[1:].index("---") + 1
    except ValueError:
        return {"ok": False, "reason": "the header is missing"}

    header_lines = lines[1:end_idx]
    body = "\n".join(lines[end_idx + 1 :]).strip()
    if not body:
        return {"ok": False, "reason": "the role has no instructions"}

    header: Dict[str, str] = {}
    allowed_keys = {"name", "slot", "tools", "requires", "max_steps", "max_seconds", "max_tokens"}
    for line in header_lines:
        if not line.strip():
            continue
        if ":" not in line:
            return {"ok": False, "reason": f"header line '{line}' has no ':'"}
        key, value = line.split(":", 1)
        key = key.strip()
        value = value.strip()
        if key not in allowed_keys:
            return {
                "ok": False,
                "reason": f"unknown key '{key}', allowed: name, slot, tools, requires, max_steps, "
                f"max_seconds, max_tokens",
            }
        header[key] = value

    # Validate name
    if "name" not in header:
        return {"ok": False, "reason": "the role has no name"}
    name = header["name"]
    if not re.fullmatch(r"[a-z][a-z0-9-]{0,39}", name):
        return {"ok": False, "reason": f"name '{name}' is invalid: use lowercase letters, digits and '-', "
                                       f"starting with a letter (at most 40)"}

    # Validate slot
    if "slot" not in header:
        return {"ok": False, "reason": "the slot is missing"}
    slot = header["slot"]
    if slot not in ("gpu", "cpu"):
        return {"ok": False, "reason": f"slot '{slot}' must be gpu or cpu"}

    # Validate tools
    if "tools" not in header:
        return {"ok": False, "reason": "no tool was provided"}
    tools_str = header["tools"]
    tools = [t.strip() for t in tools_str.split(",") if t.strip()]
    if not tools:
        return {"ok": False, "reason": "no tool was provided"}
    seen = set()
    for t in tools:
        if t not in ALLOWED_TOOLS:
            return {
                "ok": False,
                "reason": f"tool '{t}' is not allowed, allowed: {', '.join(ALLOWED_TOOLS)}",
            }
        if t in seen:
            return {"ok": False, "reason": f"duplicate tool '{t}' detected"}
        seen.add(t)

    # requires (2026-12-30): tools the role must have used (successfully) before it may finish, e.g. write_record
    requires = [t.strip() for t in header.get("requires", "").split(",") if t.strip()]
    for t in requires:
        if t not in tools:
            return {"ok": False, "reason": f"requires '{t}', but '{t}' is not one of the role's tools"}

    # Validate caps
    limits = {"max_steps": 200, "max_seconds": 21600, "max_tokens": 1000000}
    caps: Dict[str, int] = {}
    for cap_name, limit in limits.items():
        val_str = header.get(cap_name)
        if val_str is not None:
            if not val_str.isdigit():
                return {"ok": False, "reason": f"{cap_name} '{val_str}' is not a positive integer"}
            val = int(val_str)
            if val <= 0:
                return {"ok": False, "reason": f"{cap_name} must be a positive integer, got {val}"}
            if val > limit:
                return {
                    "ok": False,
                    "reason": f"{cap_name} is {val}, above the limit {limit}",
                }
            caps[cap_name] = val

    # Apply defaults
    caps.setdefault("max_steps", DEFAULTS["max_steps"])
    caps.setdefault("max_seconds", DEFAULTS["max_seconds"])
    caps.setdefault("max_tokens", DEFAULTS["max_tokens"])

    role = {
        "name": name,
        "slot": slot,
        "tools": tools,
        "requires": requires,
        "max_steps": caps["max_steps"],
        "max_seconds": caps["max_seconds"],
        "max_tokens": caps["max_tokens"],
        "prompt": body,
    }
    return {"ok": True, "role": role}


def load(path: str) -> Dict[str, Any]:
    """Load a role file from disk and parse it."""
    if not os.path.isfile(path):
        return {"ok": False, "reason": f"{path} was not found"}
    try:
        with open(path, "r", encoding="utf-8") as f:
            text = f.read()
    except Exception as exc:
        return {"ok": False, "reason": f"could not read {path}: {exc}"}

    res = parse(text)
    if not res["ok"]:
        return res

    role = res["role"]
    base_name = os.path.splitext(os.path.basename(path))[0]
    if role.get("name") != base_name:
        return {
            "ok": False,
            "reason": f"role name '{role.get('name')}' does not match file name '{base_name}'",
        }
    return {"ok": True, "role": role}


def load_all(folder: str) -> Dict[str, Any]:
    """Load all *.md files in a folder."""
    if not os.path.isdir(folder):
        return {"ok": False, "reason": f"{folder} does not exist"}
    roles: Dict[str, Any] = {}
    errors: Dict[str, str] = {}
    for fname in sorted(os.listdir(folder)):
        if not fname.endswith(".md"):
            continue
        path = os.path.join(folder, fname)
        res = load(path)
        if res["ok"]:
            role = res["role"]
            roles[role["name"]] = role
        else:
            errors[fname] = res["reason"]
    return {"ok": True, "roles": roles, "errors": errors}
