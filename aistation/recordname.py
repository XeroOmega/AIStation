"""
Record name fixer for AIStation logs.
"""

import re
from typing import Dict, List, Optional


def fix(name: Optional[str], kind: Optional[str] = None, today: str = "00000000") -> Dict[str, object]:
    """
    Fix a record file name to the expected format.
    Returns a dict with keys: name, changed, reason.
    """
    changed: List[str] = []

    # Validate input
    if not isinstance(name, str) or not name.strip():
        return {"name": None, "changed": [], "reason": "the name is empty"}

    # Strip surrounding whitespace
    name = name.strip()

    # Handle .md extension
    has_md = name.lower().endswith(".md")
    if not has_md:
        changed.append("added .md")
    base = name[:-3] if has_md else name

    # Date
    date_added = False
    if len(base) >= 8 and base[:8].isdigit():
        date = base[:8]
        rest = base[8:]
    else:
        date = today
        rest = base
        changed.append("added the date")
        date_added = True

    # Time
    time_added = False
    if rest.startswith("-"):
        if len(rest) >= 5 and rest[1:5].isdigit():
            time = rest[1:5]
            rest = rest[5:]
        elif len(rest) >= 7 and rest[1:7] == "notime":
            time = "notime"
            rest = rest[7:]
        else:
            # Missing time
            rest = rest[1:]  # consume separator
            time = "notime"
            if not date_added:
                changed.append("added the time 'notime'")
                time_added = True
    elif rest.startswith("_"):
        rest = rest[1:]
        time = "notime"
        if not date_added:
            changed.append("added the time 'notime'")
            time_added = True
    else:
        # Missing time
        time = "notime"
        if not date_added:
            changed.append("added the time 'notime'")
            time_added = True

    # Consume underscore separator after time if present
    if rest.startswith("_"):
        rest = rest[1:]

    # Kind
    kind_present: Optional[str] = None
    for pref, k in [("log_", "log"), ("bug_", "bug"), ("find_", "find")]:
        if rest.startswith(pref):
            kind_present = k
            rest = rest[len(pref):]
            break

    if kind_present:
        if kind is not None and kind != kind_present:
            changed.append(f"the kind is {kind}, not {kind_present}")
            kind_present = kind
    else:
        chosen_kind = kind if kind is not None else "log"
        changed.append(f"added the kind '{chosen_kind}'")
        kind_present = chosen_kind

    # Title
    title_raw = rest
    if not title_raw:
        return {"name": None, "changed": changed, "reason": "there is no short title after the kind"}

    title_lower = title_raw.lower()
    cleaned = re.sub(r"[^a-z0-9]+", "-", title_lower).strip("-")
    if cleaned != title_lower:
        changed.append("the title may only have a-z, 0-9 and '-'")
    if not cleaned:
        return {"name": None, "changed": changed, "reason": "there is no short title after the kind"}

    final_name = f"{date}-{time}_{kind_present}_{cleaned}.md"
    return {"name": final_name, "changed": changed, "reason": ""}
