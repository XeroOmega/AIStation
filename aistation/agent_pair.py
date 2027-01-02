"""M21 + M23: the builder and the debugger roles as a pair on one task card (builder proposes a diff, diffcheck checks
it applies, the debugger reviews it, findings go back; pair_loop.run_pair runs the rounds). Written by gpt-oss-20b
(round 6, 1st try), reviewed by Claude: out= (the read-only decision of 2026-12-30: diffs and records may go to a
folder outside the project, as in an agent job); the debugger must answer ok True exactly.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Callable, List, Dict, Any

from . import agent, cardcheck, pair_loop, diffcheck, reviewcheck


def latest_diff(project: str, agent_name: str) -> str:
    """
    Return the text of the highest‑numbered `<n>.diff` for *agent_name* in
    `<project>/.ai/proposals/<agent_name>/`.  Empty string if none exist.
    """
    proposals = Path(project) / ".ai" / "proposals" / agent_name
    if not proposals.is_dir():
        return ""
    best = None
    best_num = -1
    for file in proposals.iterdir():
        if not file.is_file() or not file.name.endswith(".diff"):
            continue
        stem = file.stem
        try:
            num = int(stem)
        except ValueError:
            continue
        if num > best_num:
            best_num = num
            best = file
    return best.read_text() if best else ""


def builder_task(card: str, findings: List[str], last_diff: str) -> str:
    """
    Produce the task string for the builder role.
    """
    if not findings:
        return card
    lines: List[str] = [
        card,
        "",
        "A REVIEW OF YOUR LAST DIFF FOUND THESE (fix each, or say in your record why it is wrong):",
    ]
    for f in findings:
        lines.append(f"- {f}")
    lines.extend(
        [
            "",
            "YOUR LAST DIFF:",
            last_diff,
        ]
    )
    return "\n".join(lines)


def debugger_task(card: str, diff: str, check_output: str) -> str:
    """
    Produce the task string for the debugger role.
    """
    return "\n".join(
        [
            card,
            "",
            "THE PROPOSED DIFF:",
            diff,
            "",
            "THE CHECK SAID:",
            check_output,
        ]
    )


def run(
    project: str,
    card: str,
    builder_role: str,
    debugger_role: str,
    builder_chat: str,
    debugger_chat: str,
    max_rounds: int = 3,
    log: Callable[[str], None] | None = None,
    run: Callable[..., Dict[str, Any]] = agent.run_role,
    out: str | None = None,
) -> Dict[str, Any]:
    """
    Run a builder + debugger pair loop on *project* for *card*. out: where both roles write (default: the project).
    """
    builder_agent = Path(builder_role).stem
    where = out or project
    kw = {"out": out} if out else {}

    def coder(task: str, code: str, findings: List[str], check_output: str) -> str:
        run(project, builder_role, builder_task(card, findings, code), builder_chat, **kw)
        return latest_diff(where, builder_agent)

    def check(code: str) -> Dict[str, Any]:
        if code == "":
            return {"passed": False, "output": "the builder proposed no diff"}
        d = diffcheck.check(project, code)
        if d["ok"]:
            return {
                "passed": True,
                "output": "the diff applies to: " + ", ".join(sorted(d["files"].keys())),
            }
        return {"passed": False, "output": d["reason"]}

    def debugger(task: str, code: str, check_output: str) -> Dict[str, Any]:
        r = run(
            project,
            debugger_role,
            debugger_task(card, code, check_output),
            debugger_chat,
            **kw,
        )
        if r.get("ok") is not True:
            return {
                "approve": False,
                "findings": [f"the debugger's run stopped: {r.get('stopped')}"],
            }
        return grounded(pair_loop.parse_review(r.get("answer") or ""), code, card)

    res = pair_loop.run_pair(card, coder, debugger, check, max_rounds, log)
    res["diff"] = res["code"]
    return res


def grounded(review, code, card):
    """A review with its ungrounded findings dropped: each must quote the code (reviewcheck), and one that says what
    the card requires must also quote the card (cardcheck, 2027-01-01, card 18). A CHANGES with nothing left standing
    is no rejection (approve, "unproven"), as in reviewcheck.apply."""
    out = reviewcheck.apply(review, code, diff=True)
    c = cardcheck.check(out["findings"], card)
    out["findings"], out["dropped"] = c["kept"], out["dropped"] + c["dropped"]
    if review.get("verdict") == "CHANGES" and not c["kept"]:
        out["approve"], out["unproven"] = True, True
    return out

