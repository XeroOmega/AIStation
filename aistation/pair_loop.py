"""M21: the coder + debugger pair loop (the coder writes, a check runs, the debugger reviews, up to a round cap).
Written by gpt-oss-20b against Claude's fixed tests (2026-12-30, round 3), reviewed by Claude."""
from typing import Any, Callable, Dict, List, Optional

def run_pair(task: str,
             coder: Callable[[str, str, List[str], str], str],
             debugger: Callable[[str, str, str], Any],
             check: Callable[[str], Dict[str, Any]],
             max_rounds: int = 4,
             log: Optional[Callable[[str], None]] = None) -> Dict[str, Any]:
    """
    Run a coder + debugger pair loop until approval, cap, or no code change.
    Never raises; returns a dict with keys:
      ok, code, rounds, stopped, history.
    """
    code = ""
    findings: List[str] = []
    check_output = ""
    history: List[Dict[str, Any]] = []

    prev_code = None
    prev_findings: List[str] = []

    for round_no in range(1, max_rounds + 1):
        # Coder step
        try:
            new_code = coder(task, code, findings, check_output)
        except Exception as exc:
            stopped = f"coder failed: {exc}"
            if log:
                log(f"round {round_no}: {stopped}")
            return {"ok": False, "code": code, "rounds": round_no,
                    "stopped": stopped, "history": history}

        if log:
            log(f"round {round_no}: coder returned code length {len(new_code)}")

        # Detect unchanged code after findings
        if round_no > 1 and new_code == prev_code and prev_findings:
            stopped = "the coder made no change after the findings"
            if log:
                log(f"round {round_no}: {stopped}")
            return {"ok": False, "code": new_code, "rounds": round_no,
                    "stopped": stopped, "history": history}

        code = new_code

        # Check step
        try:
            c = check(code)
        except Exception as exc:
            stopped = f"check failed: {exc}"
            if log:
                log(f"round {round_no}: {stopped}")
            return {"ok": False, "code": code, "rounds": round_no,
                    "stopped": stopped, "history": history}

        passed = bool(c.get("passed", False))
        output = str(c.get("output", ""))
        if log:
            log(f"round {round_no}: check {'passed' if passed else 'failed'}")

        if not passed:
            findings = [f"the check failed:\n{output}"]
            check_output = output
            history.append({"round": round_no, "passed": False,
                            "approve": False, "findings": findings})
            prev_code = code
            prev_findings = findings
            continue

        # Debugger step
        try:
            d = debugger(task, code, output)
        except Exception as exc:
            stopped = f"debugger failed: {exc}"
            if log:
                log(f"round {round_no}: {stopped}")
            return {"ok": False, "code": code, "rounds": round_no,
                    "stopped": stopped, "history": history}

        # Validate debugger response
        if isinstance(d, dict) and isinstance(d.get("approve"), bool) and isinstance(d.get("findings"), list):
            approve = d["approve"]
            dbg_findings = d["findings"]
        else:
            approve = False
            dbg_findings = [f"the debugger's answer could not be read: {repr(d)[:200]}"]

        if log:
            if approve and not dbg_findings:
                log(f"round {round_no}: debugger approved")
            else:
                log(f"round {round_no}: debugger: {len(dbg_findings)} findings")

        history.append({"round": round_no, "passed": True,
                        "approve": approve, "findings": dbg_findings})

        if approve and not dbg_findings:
            stopped = "approved"
            if log:
                log(f"round {round_no}: {stopped}")
            return {"ok": True, "code": code, "rounds": round_no,
                    "stopped": stopped, "history": history}

        findings = dbg_findings
        check_output = output
        prev_code = code
        prev_findings = dbg_findings

    # Round cap reached
    stopped = f"round cap reached ({max_rounds} rounds)"
    if log:
        log(stopped)
    return {"ok": False, "code": code, "rounds": max_rounds,
            "stopped": stopped, "history": history}


def parse_review(text: str) -> Dict[str, Any]:
    """
    Parse a debugger review text into {"approve", "findings"}. With a VERDICT line, only "- " lines AFTER the first
    one are findings: lines before it are the reviewer's analysis (2026-12-30: qwen3.5's bulleted reasoning before
    "VERDICT: APPROVE" was read as 8 findings and a correct diff was sent back).
    """
    lines = text.splitlines()
    first = next((i for i, l in enumerate(lines) if l.strip().upper().startswith("VERDICT:")), None)
    if first is not None:
        lines = lines[first:]
    verdicts: List[str] = []
    findings: List[str] = []

    for line in lines:
        stripped = line.strip()
        if stripped.upper().startswith("VERDICT:"):
            verdict_val = stripped[len("VERDICT:"):].strip().upper()
            if verdict_val in {"APPROVE", "CHANGES"}:
                verdicts.append(verdict_val)
        elif stripped.startswith("- "):
            finding = stripped[2:].strip()
            if finding:
                findings.append(finding)

    if len(verdicts) > 1:
        approve = False
        findings.append("the review gave two verdicts")
    elif len(verdicts) == 1:
        approve = verdicts[0] == "APPROVE"
    else:
        approve = False

    if findings:
        approve = False

    verdict = verdicts[0] if len(verdicts) == 1 else None      # for reviewcheck: only a plain CHANGES can be unproven
    return {"approve": approve, "findings": findings, "verdict": verdict}
