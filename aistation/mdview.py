"""Markdown -> tagged pieces for the session view (card 17): spans(text) -> [(piece, [tags])]; the tab inserts each
piece with its Gtk.TextTag. Pure, no GTK. Written by aifold-coder-python (2026-12-31 overnight queue, passed Claude's
fixed tests); Claude's fix: an unclosed fence keeps the formatting BEFORE it (it made the whole text plain)."""

import re
from typing import List, Tuple

# Regular expressions
_FENCE_OPEN_RE = re.compile(r'^```(\w*)\s*$')
_FENCE_CLOSE_RE = re.compile(r'^```\s*$')
_HEADING_RE = re.compile(r'^(#{1,3}) (.+)$')
_INLINE_RE = re.compile(
    r'`([^`\n]+)`|'          # icode
    r'\*\*(.+?)\*\*|'        # bold
    r'\*([^*\s][^*\n]*?)\*|'  # italic
    r'\[([^\]\n]+)\]\(([^)\s]+)\)'  # link
)

def spans(text: str) -> List[Tuple[str, List[str]]]:
    """
    Split Markdown text into pieces with tags.
    Returns a list of (piece, tags) tuples.
    """
    if not isinstance(text, str):
        return []

    if text == "":
        return []

    lines = text.splitlines(True)  # keep newline characters
    pieces: List[Tuple[str, List[str]]] = []

    inside_fence = False
    fence_lang = ""
    fence_start_index = 0
    fence_lines: List[str] = []

    for idx, line in enumerate(lines):
        # Handle fenced code blocks
        if inside_fence:
            if _FENCE_CLOSE_RE.match(line):
                # End of block
                inside_fence = False
                # Output language if present
                if fence_lang:
                    pieces.append((fence_lang + "\n", ["codelang"]))
                # Output code block content if any
                if fence_lines:
                    code_text = "".join(fence_lines)
                    pieces.append((code_text, ["code"]))
                # Reset for next block
                fence_lang = ""
                fence_lines = []
                continue
            else:
                fence_lines.append(line)
                continue

        # Not inside a fence
        m_open = _FENCE_OPEN_RE.match(line)
        if m_open:
            # Start of a fenced block
            inside_fence = True
            fence_lang = m_open.group(1)
            fence_start_index = idx
            fence_lines = []
            continue

        # Heading
        m_head = _HEADING_RE.match(line.rstrip("\n"))
        if m_head:
            level = len(m_head.group(1))
            title = m_head.group(2)
            tag = f"h{level}"
            piece = title + ("\n" if line.endswith("\n") else "")
            pieces.append((piece, [tag]))
            continue

        # Regular line: inline parsing
        content = line.rstrip("\n")
        pos = 0
        for m in _INLINE_RE.finditer(content):
            start, end = m.span()
            if start > pos:
                # Plain text before match
                pieces.append((content[pos:start], []))
            # Determine which group matched
            if m.group(1) is not None:  # icode
                inner = m.group(1)
                tags = ["icode"]
            elif m.group(2) is not None:  # bold
                inner = m.group(2)
                tags = ["bold"]
            elif m.group(3) is not None:  # italic
                inner = m.group(3)
                tags = ["italic"]
            else:  # link
                inner = m.group(4)
                tags = ["link"]
            pieces.append((inner, tags))
            pos = end
        if pos < len(content):
            pieces.append((content[pos:], []))
        if line.endswith("\n"):
            pieces.append(("\n", []))

    # A fence that never closed: from its opening line on, plain text exactly as written
    if inside_fence:
        pieces.append(("".join(lines[fence_start_index:]), []))

    # Merge adjacent pieces with equal tags and drop empty pieces
    merged: List[Tuple[str, List[str]]] = []
    for piece, tags in pieces:
        if not piece:
            continue
        if merged and merged[-1][1] == tags:
            merged[-1] = (merged[-1][0] + piece, tags)
        else:
            merged.append((piece, tags))
    return merged
