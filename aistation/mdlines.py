"""
Module for classifying Markdown lines and parsing simple tables.
"""

import re
from typing import List, Optional, Sequence

__all__ = ["classify", "table", "widths"]


def classify(line: object) -> dict:
    """
    Classify a Markdown line into kind, level, marker, and body.
    Non-string input is treated as an empty string.
    """
    if not isinstance(line, str):
        line = ""
    line = line.rstrip("\r\n")

    # Count leading spaces (tabs count as 4)
    spaces = 0
    idx = 0
    while idx < len(line):
        ch = line[idx]
        if ch == " ":
            spaces += 1
        elif ch == "\t":
            spaces += 4
        else:
            break
        idx += 1
    level = spaces // 2

    stripped = line.strip()

    # Rule: 3 or more of only '-', '*', or '_' with no internal spaces
    if len(stripped) >= 3 and all(ch == stripped[0] for ch in stripped) and stripped[0] in "-*_":
        return {"kind": "rule", "level": 0, "marker": "", "body": ""}

    # Task: bullet whose body starts with a checkbox
    if idx + 2 <= len(line):
        marker_candidate = line[idx : idx + 2]
        if marker_candidate in ("- ", "* ", "+ "):
            body_candidate = line[idx + 2 :]
            if body_candidate.startswith("[ ] ") or body_candidate.startswith("[x] ") or body_candidate.startswith("[X] "):
                marker = marker_candidate + body_candidate[:4]
                body = body_candidate[4:]
                return {"kind": "task", "level": level, "marker": marker, "body": body}

    # Bullet: '- ', '* ', '+ '
    if idx + 2 <= len(line):
        marker_candidate = line[idx : idx + 2]
        if marker_candidate in ("- ", "* ", "+ "):
            body = line[idx + 2 :]
            return {"kind": "bullet", "level": level, "marker": marker_candidate, "body": body}

    # Number: digits followed by '.' or ')' and a space
    number_match = re.match(r"\d+(?:\.|\))\ ", line[idx:])
    if number_match:
        marker = number_match.group(0)
        body = line[idx + len(marker) :]
        return {"kind": "number", "level": level, "marker": marker, "body": body}

    # Quote: '>' optionally followed by a space
    if idx < len(line) and line[idx] == ">":
        if idx + 1 < len(line) and line[idx + 1] == " ":
            marker = "> "
            body = line[idx + 2 :]
        else:
            marker = ">"
            body = line[idx + 1 :]
        return {"kind": "quote", "level": level, "marker": marker, "body": body}

    # Table: stripped line starts and ends with '|' and is at least 2 chars long
    if stripped.startswith("|") and stripped.endswith("|") and len(stripped) >= 2:
        return {"kind": "table", "level": level, "marker": "", "body": stripped}

    # Default: text
    body = line.lstrip()
    return {"kind": "text", "level": level, "marker": "", "body": body}


def table(lines: Sequence[object]) -> Optional[List[List[str]]]:
    """
    Parse a list of lines into a table representation.
    Returns a list of rows (each row is a list of cell strings) or None if not a table.
    """
    if not isinstance(lines, list):
        return None
    if len(lines) < 2:
        return None

    for line in lines:
        if not isinstance(line, str):
            return None
        cls = classify(line)
        if cls["kind"] != "table":
            return None

    separator_re = re.compile(r":?-{3,}:?$")
    rows: List[List[str]] = []

    for line in lines:
        body = classify(line)["body"]
        inner = body[1:-1]
        cells = [c.strip() for c in inner.split("|")]
        if all(separator_re.fullmatch(c) for c in cells):
            continue
        rows.append(cells)

    return rows


def widths(rows: List[List[str]]) -> List[int]:
    """
    Compute the maximum width of each column in a table.
    Missing cells are treated as empty strings.
    """
    if not rows:
        return []
    max_cols = max(len(r) for r in rows)
    max_len = [0] * max_cols
    for row in rows:
        for i, cell in enumerate(row):
            l = len(cell)
            if l > max_len[i]:
                max_len[i] = l
    return max_len
