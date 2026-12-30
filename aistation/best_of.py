"""Best-of-N (decided 2026-12-30): run a maker and a checker up to N times; the first candidate that passes wins, else
the one with the lowest score. Written by gpt-oss-20b (round 6, best-of-3, 1st try), reviewed by Claude: scores must be
finite (a NaN never wins), a failed try without a score logs "failed (score None)", not its whole output.
"""
import math

def pick(make, check, n=3, log=None):
    """
    Run up to `n` attempts of `make(i)` followed by `check(candidate)`.
    Return a dictionary describing the result.
    """
    # Validate n
    if not isinstance(n, int) or isinstance(n, bool) or not (1 <= n <= 10):
        return {
            "ok": False,
            "reason": f"n must be a whole number from 1 to 10, not {n!r}",
            "tries": []
        }

    tries = []
    best_candidate = None
    best_score = None
    best_i = None

    for i in range(1, n + 1):
        # Make candidate
        try:
            candidate = make(i)
        except Exception as e:
            output = f"make failed: {e}"
            output = output[:2000]
            if log:
                log(f"try {i}: {output}")
            tries.append({"i": i, "passed": False, "score": None, "output": output})
            continue

        # Check candidate
        try:
            result = check(candidate)
        except Exception as e:
            output = f"check failed: {e}"
            output = output[:2000]
            if log:
                log(f"try {i}: {output}")
            tries.append({"i": i, "passed": False, "score": None, "output": output})
            continue

        # Validate result format
        if (
            not isinstance(result, dict) or
            "passed" not in result or
            not isinstance(result.get("passed"), bool)
        ):
            repr_str = repr(result)
            if len(repr_str) > 100:
                repr_str = repr_str[:100]
            output = f"check failed: the check gave {repr_str}"
            output = output[:2000]
            if log:
                log(f"try {i}: {output}")
            tries.append({"i": i, "passed": False, "score": None, "output": output})
            continue

        passed = result["passed"]

        raw_score = result.get("score")
        if isinstance(raw_score, (int, float)) and not isinstance(raw_score, bool) and math.isfinite(raw_score):
            score = raw_score
        else:
            score = None

        output = result.get("output", "")
        output = str(output) if output is not None else ""
        output = output[:2000]

        if log:
            if passed:
                log(f"try {i}: passed")
            else:
                log(f"try {i}: failed (score {score})")

        tries.append({"i": i, "passed": passed, "score": score, "output": output})

        if passed:
            return {
                "ok": True,
                "best": candidate,
                "picked": i,
                "tries": tries
            }

        if score is not None:
            if best_score is None or score < best_score:
                best_score = score
                best_candidate = candidate
                best_i = i

    if best_score is not None:
        return {
            "ok": False,
            "best": best_candidate,
            "picked": best_i,
            "tries": tries,
            "reason": f"none of the {n} tries passed; try {best_i} came closest (score {best_score})"
        }

    return {
        "ok": False,
        "best": None,
        "picked": None,
        "tries": tries,
        "reason": f"none of the {n} tries passed, and none could be scored"
    }
