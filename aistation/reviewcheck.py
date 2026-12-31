"""A reviewer's finding must quote the code it means (2026-12-31, round 7: of 6 rejections by qwen3.5:9b of modules
that passed the fixed tests, 1 was real; the others claimed spec misses the code did meet, confused themselves, or
were empty). A finding counts only when it quotes, in `backticks` or "double quotes", at least QUOTE_MIN characters
that really are in the code under review (spaces normalized; a diff's +/-/space line prefixes ignored). A finding
without such a quote can't block: it is dropped, with the reason. Written by Claude.
"""
import re

QUOTE_MIN = 6
QUOTE = re.compile(r"`([^`\n]+)`|\"([^\"\n]+)\"")
SPACE = re.compile(r"\s+")


def _norm(s):
    return SPACE.sub(" ", s).strip()


def _source(text, diff):
    if not diff:
        return _norm(text)
    keep = []
    for line in text.splitlines():
        if line.startswith(("--- ", "+++ ", "@@")):
            continue
        keep.append(line[1:] if line[:1] in " +-" else line)
    return _norm("\n".join(keep))


def quotes(finding):
    """The quoted pieces of a finding that are long enough to mean something."""
    out = []
    for m in QUOTE.finditer(finding):
        q = _norm(m.group(1) or m.group(2))
        if len(q.replace(" ", "")) >= QUOTE_MIN:
            out.append(q)
    return out


def check(findings, code, diff=False):
    """{"kept": [findings that quote the code], "dropped": [{"finding", "reason"}]}. diff: code is a unified diff."""
    src = _source(code or "", diff)
    kept, dropped = [], []
    for f in findings:
        qs = quotes(f)
        if not qs:
            dropped.append({"finding": f, "reason": "it quotes no code: a finding must quote, in `backticks`, the "
                                                    "code it means (at least 6 characters, exactly)"})
        elif any(q in src for q in qs):
            kept.append(f)
        else:
            dropped.append({"finding": f, "reason": f"its quote {qs[0][:80]!r} is not in the code under review"})
    return {"kept": kept, "dropped": dropped}


def apply(review, code, diff=False):
    """A parsed review ({"approve", "findings"}) with ungrounded findings dropped. A CHANGES left with no grounded
    finding (and a verdict of exactly one CHANGES; an empty or double verdict stays refused) is no rejection: approve becomes True, "unproven" lists what was dropped (kept for the record)."""
    r = check(review.get("findings") or [], code, diff)
    out = dict(review, findings=r["kept"], dropped=r["dropped"])
    if review.get("verdict") == "CHANGES" and not r["kept"]:
        out["approve"] = True
        out["unproven"] = True
    return out
