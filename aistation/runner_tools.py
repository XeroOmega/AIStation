"""M23: the fixed tools a local AI model may call while it works on a project (AIStation's own agent runner).

Every tool checks its arguments (a model can send anything) and returns {"ok": True, ...} or {"ok": False,
"reason": ...} with a reason the model and the user can act on; nothing here raises. Written by gpt-oss-20b from
Claude's spec and tests (2026-12-29, 2 rounds), the reasons reworded by Claude in review."""
import inspect
import os
import re
import time
from pathlib import Path

from . import citecheck, recordname, diffcheck

CITE_TRIES = 2                                 # records refused for wrong citations before one is kept as is

MAX_LINES = 150
MAX_CHARS = 8000            # 2026-12-31: one read of 400 long lines rode along in every later step: token cap hit
TOOLS = ("read", "grep", "glob", "write_record", "propose_diff")


def _name_fault(name):
    """Which part of a record name is wrong, in words (so a model can fix exactly that part)."""
    m = re.match(r"^(\d{8})(-(\d{4}|notime))?_(?:(log|bug|find)_)?(.*?)(\.md)?$", name)
    if not m:
        return "it must start with the date as 8 digits, e.g. 20261230-notime_log_<short-title>.md"
    if not m.group(2):
        return f"after the date comes '-HHMM' or '-notime', e.g. {m.group(1)}-notime_..."
    if not m.group(4):
        return "after the time comes the kind: log_, bug_ or find_"
    if not m.group(6):
        return "it must end with .md"
    title = m.group(5)
    if not title:
        return "a short title comes after the kind, e.g. ..._log_window-conflict.md"
    bad = sorted(set(re.sub(r"[a-z0-9-]", "", title)))
    return (f"the short title {title!r} may only have lowercase letters, digits and '-' (not {' '.join(map(repr, bad))}"
            f"), e.g. {title.lower().replace('_', '-').replace(' ', '-')!r}")


class Tools:
    """Fixed tools a local AI model may call while working on a project."""

    def __init__(self, project: str, agent: str, max_calls: int = 50, out: str | None = None,
                 record_kind: str | None = None):
        """out: where records and diff proposals are written (default: the project). A job on another user's
        machine READS the project and writes only into its own output folder (decided 2026-12-30: the asker's
        writes happen on the asker's side)."""
        self.base = os.path.realpath(os.path.expanduser(project))
        self.out = os.path.realpath(os.path.expanduser(out)) if out else self.base
        self.agent = agent
        self.record_kind = record_kind                 # the task's kind of record (log|bug|find), set from outside
        self.max_calls = max_calls
        self.log: list[dict] = []

    # --------------------------------------------------------------------
    # Helper utilities

    def _resolve(self, path: str):
        """Resolve a relative or absolute path against the project base.

        {"ok": True, "path": <real absolute path>}, or {"ok": False, "reason": ...} if it isn't a str or is outside.
        """
        if not isinstance(path, str):
            return {"ok": False, "reason": "the path must be a string"}
        full = os.path.realpath(os.path.join(self.base, os.path.expanduser(path)))
        if os.path.commonpath([full, self.base]) != self.base:
            return {"ok": False, "reason": f"{path} is outside the project folder: only the project's own files "
                                           f"can be used"}
        return {"ok": True, "path": full}

    def _is_hidden(self, p: Path):
        """Return True if any component of the path starts with a dot."""
        return any(part.startswith(".") for part in p.parts)

    # --------------------------------------------------------------------
    # Tool implementations

    def read(self, path, start=1, end=None):
        """Read numbered lines from a file."""
        if not isinstance(path, str):
            return {"ok": False, "reason": "the path must be a string"}
        res = self._resolve(path)
        if not res["ok"]:
            return res
        full = res["path"]
        if not os.path.exists(full):
            return {"ok": False, "reason": f"{path} was not found in the project"}
        if not os.path.isfile(full):
            return {"ok": False, "reason": f"{path} is not a file (a folder: use glob or grep on it)"}
        if not isinstance(start, int) or start < 1:
            return {"ok": False, "reason": "the start index must be a positive integer"}
        if end is not None and (not isinstance(end, int) or end < start):
            return {
                "ok": False,
                "reason": f"the start index {start} must be less than or equal to the end index {end}",
            }
        try:
            with open(full, encoding="utf-8", errors="replace") as f:
                all_lines = f.read().splitlines()
            total = len(all_lines)
            end_index = end if end is not None else total
            sliced = all_lines[start - 1 : end_index]
            numbered = [f"{i}: {line}" for i, line in enumerate(sliced, start=start)]
            result_text = "\n".join(numbered)
            keep, size = 0, 0
            for line in numbered[:MAX_LINES]:
                if keep and size + len(line) + 1 > MAX_CHARS:
                    break                               # always at least one line
                keep, size = keep + 1, size + len(line) + 1
            if keep < len(sliced):
                note_start = start + keep
                return {
                    "ok": True,
                    "text": "\n".join(numbered[:keep]),
                    "note": f"{len(sliced) - keep} more lines not sent: read again with start={note_start}",
                }
            return {"ok": True, "text": result_text}
        except Exception as e:
            return {"ok": False, "reason": f"read failed: {e}"}

    def grep(self, pattern, path="."):
        """Search for a regex pattern in files."""
        if not isinstance(pattern, str):
            return {"ok": False, "reason": "the pattern must be a string"}
        try:
            regex = re.compile(pattern)
        except Exception:
            return {"ok": False, "reason": f"the pattern {pattern!r} is not a valid regular expression"}
        res = self._resolve(path)
        if not res["ok"]:
            return res
        full = res["path"]
        if not os.path.exists(full):
            return {"ok": False, "reason": f"{path} was not found in the project"}
        files = []
        if os.path.isfile(full):
            files.append(full)
        elif os.path.isdir(full):
            for root, dirs, files_ in os.walk(full):
                dirs[:] = [d for d in dirs if not d.startswith(".")]
                for f in files_:
                    if f.startswith("."):
                        continue
                    files.append(os.path.join(root, f))
        else:
            return {"ok": False, "reason": f"{path} is neither a file nor a folder"}
        hits = []
        for fpath in files:
            rel = Path(fpath).relative_to(self.base).as_posix()
            try:
                with open(fpath, encoding="utf-8", errors="replace") as f:
                    for idx, line in enumerate(f, start=1):
                        if regex.search(line):
                            hits.append((rel, idx, line.rstrip("\n")))
            except Exception:
                continue
        hits.sort(key=lambda t: (t[0], t[1]))
        hits_str = [f"{rel}:{ln}: {txt}" for rel, ln, txt in hits[:200]]
        # 2026-12-31 (M23 card B): the model miscounted 59 hits as 42; OpenCode's grep says "Found 59 matches"
        out = {"ok": True, "count": len(hits), "hits": hits_str,
               "note": f"{len(hits)} matching line{'' if len(hits) == 1 else 's'} in "
                       f"{len({h[0] for h in hits})} file{'' if len({h[0] for h in hits}) == 1 else 's'}"}
        if len(hits) > 200:
            out["note"] += ": only the first 200 are listed"
        return out

    def glob(self, pattern):
        """Glob for files inside the project, skipping hidden parts."""
        if not isinstance(pattern, str):
            return {"ok": False, "reason": "the pattern must be a string"}
        if ".." in pattern or pattern.startswith("/"):
            return {"ok": False, "reason": f"the pattern {pattern!r} reaches outside the project: give one inside it"}
        base_path = Path(self.base)
        try:
            results = []
            for p in base_path.glob(pattern):
                if not p.is_file():
                    continue
                full = p.resolve()
                if os.path.commonpath([full, self.base]) != self.base:
                    continue
                rel = p.relative_to(self.base)
                if self._is_hidden(rel):
                    continue
                results.append(rel.as_posix())
            results.sort()
            return {"ok": True, "paths": results[:500]}
        except Exception as e:
            return {"ok": False, "reason": f"glob failed: {e}"}

    def write_record(self, name, text):
        """Create a new record file inside .ai/records/<agent>/."""
        if not isinstance(name, str):
            return {"ok": False, "reason": "the name must be a string"}
        if not isinstance(text, str):
            return {"ok": False, "reason": "the text must be a string"}
        name_re = re.compile(r"^\d{8}-(?:\d{4}|notime)_(log|bug|find)_[a-z0-9-]+\.md$")
        renamed = None
        if "/" in name or "\\" in name or ".." in name:    # a path, not a name: refused, never "fixed"
            return {"ok": False, "reason": f"the name {name!r} is a path: a record name is one file name inside "
                                           f"your records folder, e.g. 20261230-notime_log_<short-title>.md"}
        kind_ok = name_re.fullmatch(name) and (not self.record_kind or name.split("_", 2)[1] == self.record_kind)
        if not kind_ok:
            # 2027-01-01 (card 19, recordname): a wrong name is FIXED, not refused, and the model is told how; the
            # kind follows the task (2026-12-30: a find card's "log" record skipped the find rules: the fixed
            # name is a find, so they apply). Only an unfixable name (empty, no title) is refused.
            fx = recordname.fix(name, kind=self.record_kind or None, today=time.strftime("%Y%m%d"))
            if not fx["name"] or not name_re.fullmatch(fx["name"]):
                why = fx["reason"] or _name_fault(name)
                return {"ok": False, "reason": f"the name {name!r} does not match the record format "
                                               f"YYYYMMDD-HHMM_<log|bug|find>_<short-title>.md (time may be "
                                               f"'notime') and can't be fixed: {why}"}
            renamed = (fx["name"], fx["changed"])
            name = fx["name"]
        target = Path(self.out) / ".ai" / "records" / self.agent / name
        if target.exists():
            return {"ok": False, "reason": f"the record {name} already exists: records are new files only, "
                                           f"pick another name (add -2, -3)"}
        cites = citecheck.check(self.base, text)       # 2026-12-30: right quotes, wrong line numbers
        note = None
        before = getattr(self, "cite_count", 0)        # citations in the last REFUSED version
        if cites["ok"] and cites["checked"] < before and getattr(self, "cite_refusals", 0) < CITE_TRIES:
            # 2026-12-30: told "it is at line 17", the model DROPPED the item and still wrote "three items"
            self.cite_refusals += 1
            return {"ok": False, "reason": f"your refused version had {before} citations, this one has "
                                           f"{cites['checked']}: fix a wrong citation (the reason gave its right "
                                           f"line), never drop it. Nothing was saved: write the record again with "
                                           f"all of them."}
        bare = cites["unquoted"] if "_find_" in name else []
        if cites["ok"] and (cites["checked"] == 0 or bare) and "_find_" in name and getattr(self, "uncited", 0) < CITE_TRIES:
            # 2026-12-30: a "find" record with no citation at all, then one in its own form ("line:1-3 in <file>")
            self.uncited = getattr(self, "uncited", 0) + 1
            read = [e["args"].get("path") for e in self.log if e.get("tool") == "read" and e.get("ok")
                    and isinstance(e.get("args"), dict) and isinstance(e["args"].get("path"), str)]
            example = f'{read[-1] if read else "src/file.txt"}:12 "the words on line 12, exactly"'
            if cites["checked"]:                       # 2026-12-30: "file:42" alone only proves the line exists
                return {"ok": False, "reason": f"these citations have no quoted words: {', '.join(bare[:5])}. In a "
                                               f"find record each one carries the words, in exactly this form: "
                                               f"{example}. Nothing was saved: write the record again."}
            return {"ok": False, "reason": "a find record cites what it found, in exactly this form: " + example +
                                           " (the file's path, a colon, the line number, then the words in double "
                                           "quotes). Nothing was saved: write the record again with citations in "
                                           "that form."}
        if not cites["ok"]:
            self.cite_count = cites["checked"]
            self.cite_refusals = getattr(self, "cite_refusals", 0) + 1
            if self.cite_refusals <= CITE_TRIES:
                return {"ok": False, "reason": citecheck.summary(cites) + "\nNothing was saved: fix these "
                                                                        "citations (read the lines again) and write the record again."}
            text = text.rstrip("\n") + "\n\n> AIStation's citation check (still wrong after "  \
                f"{CITE_TRIES} tries; the reviewer decides):\n" + "".join(
                    f"> - {w['cite'][:120]}: {w['reason']}\n" for w in cites["wrong"])
            note = f"saved, but {len(cites['wrong'])} citation(s) are still wrong: the check's result is in the record"
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            target.write_text(text, encoding="utf-8")
        except Exception as e:
            return {"ok": False, "reason": f"write_record failed: {e}"}
        rel = target.relative_to(self.out).as_posix()
        if renamed:
            fixed = f"saved as {renamed[0]} (the name was fixed: {'; '.join(renamed[1])})"
            note = f"{fixed}; {note}" if note else fixed
        return {"ok": True, "path": rel, **({"note": note} if note else {})}

    def propose_diff(self, text):
        """Store a unified diff proposal, never applied: only one that applies to the project's files (checked in
        memory by diffcheck), saved in its normalized form so `git apply` takes it."""
        if not isinstance(text, str):
            return {"ok": False, "reason": "the diff must be a string"}
        if not re.search(r"^--- .+", text, re.M) or not re.search(r"^\+\+\+ .+", text, re.M):
            return {"ok": False, "reason": "the text is not a valid unified diff"}
        checked = diffcheck.check(self.base, text)
        if not checked["ok"]:
            return {"ok": False, "reason": checked["reason"] + " (nothing was saved: fix the diff and send it again)"}
        text = checked["diff"]
        prop = Path(self.out) / ".ai" / "proposals" / self.agent
        for old in sorted(prop.glob("*.diff")) if prop.is_dir() else []:
            if old.is_file() and old.read_text(encoding="utf-8", errors="replace") == text:
                rel = old.relative_to(self.out).as_posix()
                return {"ok": True, "path": rel, "files": sorted(checked["files"]),
                        "note": f"this exact diff is already saved as {rel}: nothing new was saved"}
        prop_dir = Path(self.out) / ".ai" / "proposals" / self.agent
        prop_dir.mkdir(parents=True, exist_ok=True)
        existing = [f.name for f in prop_dir.glob("*.diff") if f.is_file()]
        nums = []
        for name in existing:
            m = re.match(r"^(\d+)\.diff$", name)
            if m:
                nums.append(int(m.group(1)))
        next_num = max(nums) + 1 if nums else 1
        target = prop_dir / f"{next_num}.diff"
        try:
            target.write_text(text, encoding="utf-8")
        except Exception as e:
            return {"ok": False, "reason": f"propose_diff failed: {e}"}
        rel = target.relative_to(self.out).as_posix()
        return {"ok": True, "path": rel, "files": sorted(checked["files"])}

    # --------------------------------------------------------------------
    # Dispatcher

    def call(self, name, args):
        """Dispatch a tool call with argument validation and logging."""
        if len(self.log) >= self.max_calls:
            result = {"ok": False, "reason": f"step cap reached ({self.max_calls} tool calls)"}
            self.log.append({"tool": name, "args": args, "ok": result["ok"]})
            return result

        if name not in TOOLS:
            result = {"ok": False, "reason": f"unknown tool {name!r}: the tools are {', '.join(TOOLS)}"}
            self.log.append({"tool": name, "args": args, "ok": result["ok"]})
            return result

        if not isinstance(args, dict):
            result = {"ok": False, "reason": "the arguments must be an object (names to values)"}
            self.log.append({"tool": name, "args": args, "ok": result["ok"]})
            return result

        method = getattr(self, name)
        try:
            inspect.signature(method).bind(**args)
        except TypeError:
            takes = ", ".join(inspect.signature(method).parameters)
            result = {"ok": False, "reason": f"wrong arguments for {name}: it takes {takes}"}
        else:
            try:
                result = method(**args)
            except Exception as e:
                result = {"ok": False, "reason": f"{name} failed: {e}"}

        self.log.append({"tool": name, "args": args, "ok": result["ok"]})
        return result
