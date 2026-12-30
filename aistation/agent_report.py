"""M23: a readable Markdown report of one runner run (its step log + result), for the Jobs tab, agent jobs
(report.md) and review. Written by gpt-oss-20b (round 6, best-of-3, round 2), reviewed by Claude: a broken log never
crashes it (a non-number "t", non-text content or task), "Role: ?" when the role is None, "\r" kept out of cells, the refusal reason escaped too (a "|" or newline in it
broke the table).
"""

import json
import os
from collections import OrderedDict
from typing import Any, Dict, List, Optional

__all__ = ["read_log", "summary", "report", "report_file"]


def read_log(text: str) -> Dict[str, Any]:
    """
    Parse a multiline string of JSON objects. Returns a dict with
    "events" (list of parsed objects) and "bad" (number of lines that
    are not valid JSON objects or lack an "event" key).
    Blank lines are ignored.
    """
    events: List[Dict[str, Any]] = []
    bad = 0
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except Exception:
            bad += 1
            continue
        if not isinstance(obj, dict) or "event" not in obj:
            bad += 1
            continue
        events.append(obj)
    return {"events": events, "bad": bad}


def summary(events: List[Dict[str, Any]]) -> Dict[str, Any]:
    """
    Compute summary statistics from a list of event dicts.
    """
    calls = refused = replies = 0
    by_tool: OrderedDict[str, int] = OrderedDict()
    stopped: Optional[str] = None
    last_time = 0.0

    for ev in events:
        t = ev.get("t", 0.0)
        if isinstance(t, (int, float)) and not isinstance(t, bool) and t > last_time:
            last_time = t
        ev_type = ev.get("event")
        if ev_type == "tool":
            calls += 1
            name = ev.get("name")
            if name:
                by_tool.setdefault(name, 0)
                by_tool[name] += 1
            if not ev.get("ok", False):
                refused += 1
        elif ev_type == "reply":
            replies += 1
        elif ev_type == "stop":
            stopped = ev.get("stopped")

    return {
        "calls": calls,
        "refused": refused,
        "by_tool": dict(by_tool),
        "replies": replies,
        "seconds": last_time,
        "stopped": stopped,
    }


def _escape(text: Any) -> str:
    text = text if isinstance(text, str) else str(text)
    return text.replace("|", r"\|").replace("\r\n", " ").replace("\n", " ").replace("\r", " ")


def _cut(text: str, max_len: int = 120) -> str:
    if len(text) <= max_len:
        return text
    return text[: max_len - 3] + "..."


def report(events: List[Dict[str, Any]], result: Optional[Dict[str, Any]] = None,
           bad: int = 0) -> str:
    """
    Build a Markdown report string from events and an optional result dict.
    """
    lines: List[str] = ["# Run report"]
    if result is not None:
        role = result.get("role") or "?"
        status = "done" if result.get("ok", False) else "stopped"
        stopped = result.get("stopped", "?")
        steps = result.get("steps", "?")
        tokens = result.get("tokens", "?")
        seconds = result.get("seconds", "?")
        lines.append(
            f"Role: {role} | {status}: {stopped} | steps {steps} | tokens {tokens} | {seconds} s"
        )
    lines.append("")  # blank line

    # Task
    lines.append("## Task")
    start_ev = next((e for e in events if e.get("event") == "start"), None)
    if start_ev and "task" in start_ev:
        for part in str(start_ev["task"]).splitlines() or [""]:
            lines.append(f"> {part}")
    else:
        lines.append("> (no start event)")

    # Steps table
    lines.append("")
    lines.append("## Steps")
    lines.append("| t | step | what | detail |")
    lines.append("|---|---|---|---|")
    for ev in events:
        ev_type = ev.get("event")
        if ev_type == "reply":
            t = str(ev.get("t", 0.0))
            step = str(ev.get("step", ""))
            content = ev.get("content")
            if not content:
                detail = "(only tool calls)"
            else:
                detail = _escape(content)
            detail = _cut(detail)
            lines.append(f"| {t} | {step} | says | {detail} |")
        elif ev_type == "tool":
            t = str(ev.get("t", 0.0))
            name = ev.get("name", "")
            args = json.dumps(ev.get("args", {}), ensure_ascii=False)
            args = _escape(args)
            if ev.get("ok", False):
                what = name
                detail = args
            else:
                reason = ev.get("reason", "")
                what = f"{name} REFUSED"
                detail = f"{args}: {_escape(reason)}"
            detail = _cut(detail)
            lines.append(f"| {t} |  | {what} | {detail} |")

    # Summary
    lines.append("")
    lines.append("## Summary")
    s = summary(events)
    lines.append(f"- tool calls: {s['calls']} ({s['refused']} refused)")
    if s["by_tool"]:
        by = ", ".join(f"{k} {v}" for k, v in s["by_tool"].items())
        lines.append(f"- by tool: {by}")
    else:
        lines.append("- by tool: none")
    lines.append(f"- replies: {s['replies']}")
    if bad:
        lines.append(f"- unreadable log lines: {bad}")

    # Answer
    if result is not None:
        answer = result.get("answer", "")
        if isinstance(answer, str) and answer.strip():
            lines.append("")
            lines.append("## Answer")
            for part in answer.splitlines():
                lines.append(f"> {part}")

    return "\n".join(lines) + "\n"


def report_file(log_path: str, result: Optional[Dict[str, Any]] = None) -> str:
    """
    Read a log file and produce a report. If the file does not exist,
    return a minimal message.
    """
    if not os.path.exists(log_path):
        return f"# Run report\n\n(no log at {log_path})\n"
    try:
        with open(log_path, encoding="utf-8", errors="replace") as f:
            text = f.read()
    except Exception:
        return f"# Run report\n\n(no log at {log_path})\n"
    parsed = read_log(text)
    return report(parsed["events"], result=result, bad=parsed["bad"])
