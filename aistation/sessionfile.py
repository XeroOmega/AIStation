"""AIStation's portable session file (2027-01-01, the TODO "import / export sessions"): one format a session can be
exported to from any program AIStation talks to (OpenCode now, through its API) and imported from later
(AIStation's own runner, then other programs). Two files per session: <name>.aistation-session.json (the data) and
<name>.md (to read). Pure: no program is asked here; the callers hand the messages in.

Format "aistation-session/1":
  {"format", "title", "source": {"program", "session"}, "exported": ISO time,
   "messages": [{"role": "user"|"assistant", "text": str, "tools": [{"name", "title", "detail"}]}]}
"""
import datetime
import json
import re

from . import opencode_api as oc

FORMAT = "aistation-session/1"


def from_opencode(msgs, title="", session_id="", now=None):
    """OpenCode's stored messages (OpenCode.messages) -> the portable dict. Unknown message kinds are skipped."""
    out = []
    for m in msgs or []:
        if not isinstance(m, dict):
            continue
        if m.get("type") == "user":
            out.append({"role": "user", "text": m.get("text", "") or "", "tools": []})
        elif m.get("type") == "assistant":
            texts, tools = [], []
            for c in m.get("content") or []:
                if not isinstance(c, dict):
                    continue
                if c.get("type") == "text" and c.get("text"):
                    texts.append(c["text"])
                elif c.get("type") == "tool":
                    tools.append({"name": c.get("name", "tool"), "title": oc.tool_title(c),
                                  "detail": oc.tool_detail(c)})
            if texts or tools:
                out.append({"role": "assistant", "text": "\n\n".join(texts), "tools": tools})
    return {"format": FORMAT, "title": title or "session", "source": {"program": "opencode", "session": session_id},
            "exported": (now or datetime.datetime.now()).isoformat(timespec="seconds"), "messages": out}


def check(data):
    """None if data is a valid portable session, else the reason in words."""
    if not isinstance(data, dict):
        return "it is not a session file (not a JSON object)"
    if data.get("format") != FORMAT:
        return f"it is not a session file of format {FORMAT} (format: {data.get('format')!r})"
    msgs = data.get("messages")
    if not isinstance(msgs, list):
        return "its messages are missing"
    for i, m in enumerate(msgs, 1):
        if not isinstance(m, dict) or m.get("role") not in ("user", "assistant") or not isinstance(m.get("text"), str):
            return f"message {i} is broken (it needs a role user/assistant and a text)"
        if not isinstance(m.get("tools", []), list):
            return f"message {i}'s tools are broken"
    return None


def to_markdown(data):
    """The session as Markdown to read (tool calls as one line each, their details in a <details> block)."""
    lines = [f"# {data.get('title', 'session')}", "",
             f"Exported {data.get('exported', '')} from {data.get('source', {}).get('program', '?')}.", ""]
    for m in data.get("messages", []):
        lines.append("## You" if m["role"] == "user" else "## AI")
        lines.append("")
        if m["text"]:
            lines += [m["text"], ""]
        for t in m.get("tools", []):
            lines.append(f"- {t.get('title', t.get('name', 'tool'))}")
            if t.get("detail"):
                fence = "````" if "```" in t["detail"] else "```"
                lines += ["", "  <details><summary>details</summary>", "", fence, t["detail"], fence, "",
                          "  </details>", ""]
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def file_stem(title):
    """A safe file name from a title: letters, digits, '-' (at most 60), else 'session'."""
    s = re.sub(r"[^A-Za-z0-9]+", "-", title or "").strip("-")[:60].strip("-")
    return s or "session"


def save(data, folder, pathlib_mod=None):
    """Writes <stem>.aistation-session.json and <stem>.md into folder (never over an existing file: -2, -3 ...).
    Returns the two paths."""
    import pathlib
    folder = pathlib.Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    stem, n = file_stem(data.get("title")), 1
    while True:
        name = stem if n == 1 else f"{stem}-{n}"
        j, md = folder / f"{name}.aistation-session.json", folder / f"{name}.md"
        if not j.exists() and not md.exists():
            break
        n += 1
    j.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    md.write_text(to_markdown(data), encoding="utf-8")
    return str(j), str(md)


def load(path):
    """(data, None) or (None, the reason in words)."""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError) as e:
        return None, f"it couldn't be read: {e}"
    why = check(data)
    return (None, why) if why else (data, None)
