"""M23: a diff that really applies. Applies a unified diff to the project's files IN MEMORY (never writes), says
exactly where it doesn't match, and returns a normalized diff that `git apply` / `patch -p1` accept.

Models get hunk headers wrong (wrong counts, a start a few lines off, a dropped space on empty context lines: seen
2026-12-30), so the counts are not trusted and the start may be up to OFFSET lines off; the CONTENT must match
exactly. gpt-oss writes OpenAI's apply_patch style (a bare "@@" or "@@ <anchor>", "*** End of File"): such a hunk is
found by its lines alone and must match exactly once. Line numbers copied from the read tool ("102: x") are dropped
when every line of a hunk has them. Written by Claude 2026-12-30 (gpt-oss-20b failed this card 8 times: index arithmetic).
"""
import difflib
import os
import re

OFFSET = 50
HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
NUMBERED = re.compile(r"^\d+: ?")                       # "102: text", as the read tool shows lines
MARKERS = ("*** Begin Patch", "*** End Patch", "*** End of File")


def _cut(s, n=80):
    return s if len(s) <= n else s[:n - 3] + "..."


def _path(raw):
    """The path of a ---/+++ line: cut at a tab (timestamp), strip a/ or b/."""
    p = raw.split("\t", 1)[0].strip()
    if p != "/dev/null" and p[:2] in ("a/", "b/"):
        p = p[2:]
    return p


def _parse(text):
    """[(old, new, [(n, start, [(kind, line)])])] or a reason str."""
    files, cur, hunk, lines = [], None, None, text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    i = 0
    while i < len(lines):
        line = lines[i]
        if line.startswith("--- ") and i + 1 < len(lines) and lines[i + 1].startswith("+++ "):
            cur = (_path(line[4:]), _path(lines[i + 1][4:]), [])
            files.append(cur)
            hunk = None
            i += 2
            continue
        if cur is None:
            i += 1                                        # text before the first file: ignored (like patch)
            continue
        path = cur[1] if cur[1] != "/dev/null" else cur[0]
        if line.strip() in MARKERS:
            pass                                          # apply_patch style markers
        elif line.startswith("@@"):
            m = HUNK_RE.match(line)
            hunk = (len(cur[2]) + 1, int(m.group(1)) if m else None, [])   # None: found by its lines alone
            cur[2].append(hunk)
        elif hunk is None:
            return f"the diff for {path} has a line before its first @@ hunk: {_cut(line)!r}"
        elif line.startswith("\\"):
            pass                                          # "\ No newline at end of file"
        elif line == "":
            hunk[2].append((" ", ""))                     # models drop the space of an empty context line
        elif line[0] in " -+":
            hunk[2].append((line[0], line[1:].rstrip("\r")))
        else:
            return f"hunk {hunk[0]} of {path} has a line that is not context, - or +: {_cut(line)!r}"
        i += 1
    if not files:
        return "the text is not a unified diff: it needs a --- a/<path> line, a +++ b/<path> line and @@ hunks"
    for old, new, hunks in files:
        if not hunks:
            return f"the diff for {new} has no @@ hunks: it is not a complete unified diff"
        for h in hunks:
            body = h[2]
            if body and all(k == " " and t == "" or NUMBERED.match(t) for k, t in body) and any(t for _, t in body):
                body[:] = [(k, NUMBERED.sub("", t, count=1)) for k, t in body]
    return files


def _udiff(old, new, a, b):
    """difflib's unified diff, with git's marker after a line that has no newline (else two lines run together)."""
    return "".join(x if x.endswith("\n") else x + "\n\\ No newline at end of file\n"
                   for x in difflib.unified_diff(old, new, a, b))


def _inside(base, rel):
    full = os.path.realpath(os.path.join(base, rel))
    return full if os.path.commonpath([full, base]) == base else None


def _apply(path, lines, hunks):
    """The new lines, or a reason. `lines` are the file's lines without endings."""
    out, pos = [], 0                                       # pos: first line of the file not yet copied
    for n, start, body in hunks:
        old = [t for k, t in body if k != "+"]
        new = [t for k, t in body if k != "-"]
        if start is None:                                 # apply_patch style: by its lines alone, exactly once
            if not old:
                return f"hunk {n} of {path} has no line numbers and no context lines: there is no way to know where it goes"
            found = [i for i in range(len(lines) - len(old) + 1) if lines[i:i + len(old)] == old]
            if not found:
                return (f"hunk {n} of {path} doesn't match the file: its first line {_cut(old[0])!r} with the lines "
                        f"after it is not in the file (copy the context lines exactly, without line numbers)")
            if len(found) > 1:
                return (f"hunk {n} of {path} matches {len(found)} places in the file (lines "
                        f"{', '.join(str(i + 1) for i in found[:5])}): add context lines so it matches one")
            if found[0] < pos:
                return f"hunk {n} of {path} comes before the end of hunk {n - 1}: hunks must be in file order"
            out += lines[pos:found[0]] + new
            pos = found[0] + len(old)
            continue
        want = max(start - 1, 0)
        if not old:                                       # a pure insertion: at the header's start
            at = max(want, pos)
        else:
            at = None
            for d in range(OFFSET + 1):
                for cand in ((want,) if d == 0 else (want - d, want + d)):
                    if cand >= pos and lines[cand:cand + len(old)] == old:
                        at = cand
                        break
                if at is not None:
                    break
            if at is None:
                for j, exp in enumerate(old):
                    have = lines[want + j] if want + j < len(lines) else ""
                    if want + j >= len(lines) or have != exp:
                        return (f"hunk {n} of {path} doesn't match the file: at line {want + j + 1} the file has "
                                f"{_cut(have)!r} but the diff expects {_cut(exp)!r}")
                return f"hunk {n} of {path} comes before the end of hunk {n - 1}: hunks must be in file order"
        out += lines[pos:at] + new
        pos = at + len(old)
    return out + lines[pos:]


def check(project, text):
    """{"ok": True, "files": {relpath: new text}, "diff": normalized diff, "hunks": n} or {"ok": False, "reason"}."""
    if not isinstance(text, str) or not isinstance(project, str):
        return {"ok": False, "reason": "the diff must be text: a unified diff with ---, +++ and @@ lines"}
    parsed = _parse(text)
    if isinstance(parsed, str):
        return {"ok": False, "reason": parsed}
    base = os.path.realpath(project)
    files, diff, count = {}, "", 0
    for old_p, new_p, hunks in parsed:
        if new_p == "/dev/null":
            return {"ok": False, "reason": f"deleting files ({old_p}) is not something a diff proposal may do: "
                                           f"say so in your record instead"}
        full = _inside(base, new_p)
        if full is None:
            return {"ok": False, "reason": f"{new_p} is outside the project: only the project's own files can "
                                           f"be changed"}
        count += len(hunks)
        if old_p == "/dev/null":
            if os.path.exists(full):
                return {"ok": False, "reason": f"{new_p} already exists: change it with --- a/{new_p}, not "
                                               f"--- /dev/null"}
            if any(k != "+" for _, _, body in hunks for k, _t in body):
                return {"ok": False, "reason": f"the new file {new_p} may only have + lines"}
            new_lines = [t for _, _, body in hunks for _k, t in body]
            files[new_p] = "\n".join(new_lines) + "\n"
            diff += _udiff([], [t + "\n" for t in new_lines], "/dev/null", f"b/{new_p}")
            continue
        if not os.path.isfile(full):
            return {"ok": False, "reason": f"{new_p} was not found in the project"}
        with open(full, encoding="utf-8", errors="replace", newline="") as f:
            raw = f.read()
        nl = "\r\n" if raw.split("\n", 1)[0].endswith("\r") else "\n"
        final = raw.endswith("\n")
        lines = raw.split("\n")
        if final:
            lines.pop()
        lines = [x[:-1] if x.endswith("\r") else x for x in lines]
        got = _apply(new_p, lines, hunks)
        if isinstance(got, str):
            return {"ok": False, "reason": got}
        new_text = nl.join(got) + (nl if final and got else "")
        files[new_p] = new_text
        diff += _udiff(raw.splitlines(True), new_text.splitlines(True), f"a/{new_p}", f"b/{new_p}")
    return {"ok": True, "files": files, "diff": diff, "hunks": count}
