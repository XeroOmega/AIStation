"""Citation check (Claude, 2026-12-30): a helper's `file:line "quote"` claims, checked against the real files.

The first real agent job quoted three TODO lines word for word, but gave two of them the wrong line number (the
line before had a continuation). Checkers, not models, drove every real accuracy gain (decided 2026-12-30), so a
record's citations are checked here: each `path:N "text"` (or `path:N-M "text"`) must have the text (a quote may be
cut with "..." and spread over continuation lines) starting on line N (within N..M for a range). A wrong number is
reported with the line(s) where the text really is. A bare `path:N` (no quote) is only checked to exist.
"""
import os
import re

CITE = re.compile(r"`?(?P<path>[A-Za-z0-9_./-]+\.[A-Za-z0-9]+):(?P<a>\d+)(?:-(?P<b>\d+))?`?"
                  r"(?:\s*[:\-–]?\s*[\"“](?P<q>(?:\\.|[^\"”\\]){4,600}?)[\"”])?")
# the quote may run over line breaks and hold escaped \" (2026-12-31: a model quoted a wrapped line, escaping its ")
WORD = re.compile(r"\S+")


def _norm(s):
    """Spaces normalized; a LITERAL backslash-n or -t (2026-12-30: a model wrote "\\n" inside its quotes) is a space."""
    return " ".join(WORD.findall(s.replace("\\n", " ").replace("\\t", " ")))


def _find(project, path, cache):
    """The project file a cited path means: the path itself, else the only file whose path ends with it; several:
    a list of them (up to 20; check() keeps the one whose cited line has the quote)."""
    if path in cache:
        return cache[path]
    base = os.path.realpath(project)
    full = os.path.realpath(os.path.join(base, path))
    hit = None
    if os.path.commonpath([full, base]) == base and os.path.isfile(full):
        hit = full
    else:
        tail, found = "/" + path.lstrip("./"), []
        for root, dirs, files in os.walk(base):
            dirs[:] = [d for d in dirs if not d.startswith(".") and d not in ("bin", "obj", "node_modules")]
            for f in files:
                p = os.path.join(root, f)
                if p.endswith(tail):
                    found.append(p)
            if len(found) > 20:
                break
        hit = found[0] if len(found) == 1 else (found if found else None)
    cache[path] = hit
    return hit


def _starts_at(lines, i, quote):
    """True if the quote (spaces normalized, cut at a "...") begins inside line i (it may run on over the next)."""
    q = re.split(r"\.\.\.|…", _norm(quote))[0].strip()
    head = _norm(lines[i])
    if not q or not head:
        return False
    at = _norm(" ".join(lines[i:i + 6])).find(q)
    return 0 <= at < len(head)


def _spaced(project, text, m, cache):
    """A file name with spaces ("Neutral Ground WIP.txt:3", 2026-12-30: read as "WIP.txt"): the longest run of up to
    6 words before the matched name that names a project file, or None."""
    words = re.split(r"(\s+)", text[max(0, m.start() - 200):m.start()].split("\n")[-1])
    words = [w for w in words if w and not w.isspace()]
    for k in range(min(6, len(words)), 0, -1):
        lead = " ".join(words[-k:]).lstrip("*_`\"'(“[>-# ")
        if not lead:
            continue
        name = lead + " " + m.group("path")
        f = _find(project, name, cache)
        if f is not None and not isinstance(f, list):
            return name
    return None


def _the_one(files, a, b, q):
    hits = []
    for f in files:
        try:
            with open(f, encoding="utf-8", errors="replace") as fh:
                lines = fh.read().splitlines()
        except OSError:
            continue
        if any(_starts_at(lines, i, q) for i in range(a - 1, min(b, len(lines)))):
            hits.append(f)
    return hits[0] if len(hits) == 1 else None


def check(project, text, max_cites=200):
    """{"checked": n, "wrong": [{"cite", "reason"}], "unquoted": [cites with no quoted words], "ok": bool}.
    Never raises on odd input."""
    if not isinstance(text, str):
        return {"checked": 0, "wrong": [], "unquoted": [], "ok": True}
    cache, wrong, n, unquoted = {}, [], 0, []
    for m in list(CITE.finditer(text))[:max_cites]:
        path, a, b, q = m.group("path"), int(m.group("a")), m.group("b"), m.group("q")
        q = q.replace('\\"', '"') if q else q
        b = int(b) if b else a
        f = _find(project, path, cache)
        if f is None:
            longer = _spaced(project, text, m, cache)
            if longer:
                path, f = longer, _find(project, longer, cache)
        cite = m.group(0).strip()
        if f is None:
            wrong.append({"cite": cite, "reason": f"{path} is not a file of the project"})
            n += 1
            continue
        if isinstance(f, list):
            # 2026-12-31: "CHANGELOG.md:5" in a workspace with several: right when exactly one has the quote there
            f = _the_one(f, a, b, q) if q and len(f) <= 20 else None
            if f is None:
                f = "many"
        if f == "many":
            wrong.append({"cite": cite, "reason": f"{path} names more than one file: give the path from the "
                                                  f"project's folder"})
            n += 1
            continue
        try:
            with open(f, encoding="utf-8", errors="replace") as fh:
                lines = fh.read().splitlines()
        except OSError as e:
            wrong.append({"cite": cite, "reason": f"{path} could not be read: {e}"})
            n += 1
            continue
        n += 1
        if not 1 <= a <= len(lines) or b < a or b > len(lines):
            wrong.append({"cite": cite, "reason": f"{path} has {len(lines)} lines: line {a if b == a else f'{a}-{b}'} "
                                                  f"is not in it"})
            continue
        if not q:
            unquoted.append(cite)
            continue
        if any(_starts_at(lines, i, q) for i in range(a - 1, b)):
            continue
        where = [str(i + 1) for i in range(len(lines)) if _starts_at(lines, i, q)][:5]
        wrong.append({"cite": cite, "reason": (f"the quote is not at {path}:{a if b == a else f'{a}-{b}'}" +
                                               (f": it is at line {', '.join(where)}" if where else
                                                ": it is not in the file (quote the words exactly)"))})
    return {"checked": n, "wrong": wrong, "unquoted": unquoted, "ok": not wrong}


def summary(result):
    """One readable block for a report / a nudge."""
    if result["ok"]:
        return f"citations: {result['checked']} checked, all right"
    return (f"citations: {result['checked']} checked, {len(result['wrong'])} WRONG:\n" +
            "\n".join(f"- {w['cite'][:120]}: {w['reason']}" for w in result["wrong"]))
