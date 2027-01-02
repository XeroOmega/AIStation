"""
Card 18: a reviewer's claim about the CARD must quote the card.
"""

import re

# Regular expression to detect a claim about the card
CLAIM = re.compile(
    r"\b(card|spec|specification)\b[^.\n]{0,40}\b(says|said|requires|required|wants|asks|demands|forbids|specifies)\b",
    re.I,
)

# Minimum number of non-space characters in a quote
QUOTE_MIN = 8


def quotes(finding: str) -> list[str]:
    """
    Extract all quotes from *finding* that are at least QUOTE_MIN non-space characters long.
    Supports double quotes ("), backticks (`), and curly quotes (“ ”).
    Spaces inside quotes are collapsed to a single space and leading/trailing whitespace is removed.
    """
    if not isinstance(finding, str):
        return []

    # Find all quoted substrings
    pattern = r'"([^"]*)"|`([^`]*)`|“([^”]*)”'
    matches = re.findall(pattern, finding)

    result = []
    for m in matches:
        # m is a tuple with one non-empty element
        quote = next(filter(None, m))
        # Normalize spaces
        quote = re.sub(r"\s+", " ", quote).strip()
        # Count non-space characters
        if sum(1 for c in quote if not c.isspace()) >= QUOTE_MIN:
            result.append(quote)
    return result


def check(findings, card) -> dict:
    """
    Evaluate *findings* against *card*.
    Returns a dict with keys "kept" and "dropped".
    """
    if not isinstance(findings, list):
        findings = []

    if not isinstance(card, str):
        card_text = ""
    else:
        card_text = card

    # Normalize card text for substring matching
    card_norm = re.sub(r"\s+", " ", card_text).strip().lower()

    kept = []
    dropped = []

    for f in findings:
        if not isinstance(f, str):
            dropped.append({"finding": f, "reason": "not text"})
            continue

        if CLAIM.search(f) is None:
            kept.append(f)
            continue

        found_quotes = quotes(f)
        if not found_quotes:
            dropped.append(
                {
                    "finding": f,
                    "reason": (
                        "it says what the card requires but quotes none of the card's words "
                        '(quote them in \"double quotes\")'
                    ),
                }
            )
            continue

        # Check if any quote appears in the card text
        kept_flag = False
        for q in found_quotes:
            if q.lower() in card_norm:
                kept_flag = True
                break

        if kept_flag:
            kept.append(f)
        else:
            # Use first quote for the reason, truncate to 80 chars if needed
            first_q = found_quotes[0]
            truncated = first_q[:80] if len(first_q) > 80 else first_q
            reason = f"its quote {truncated!r} is not in the card"
            dropped.append({"finding": f, "reason": reason})

    return {"kept": kept, "dropped": dropped}
