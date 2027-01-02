"""Spellcheck for AIStation's text boxes (2027-01-01: a checker must catch one wrong or swapped letter and give
good suggestions). Pure Python on the system's plain word lists
(/usr/share/dict), no extra packages. Written by Claude.

What makes the suggestions good for real typing:
- swapped neighbours ("teh") cost 1, like one wrong letter (Damerau-Levenshtein, not plain Levenshtein);
- a word with all the right letters in a jumbled or reversed order ("wrod", "dorw") is found through an index of
  sorted letters: a reversed word or a close jumble before one-letter slips, a far one ("creadits" ->
  "acridest") after them;
- among equally close words, the more common English one first (spell_common: "realy" -> "really", not "relay");
- ties: same first letter, then same last letter, then the closest length, then alphabetical;
- the typed word's case is kept ("Teh" -> "The", "TEH" -> "THE").
Language: detected from the text (the list that knows most of its words) or set by the user.
"""
import os
import re
import unicodedata

DICT_DIR = "/usr/share/dict"
LISTS = {"en_US": "american-english", "en_GB": "british-english", "de": "ngerman", "de_CH": "swiss",
         "fr": "french", "es": "spanish", "it": "italian", "pt": "portuguese", "pt_BR": "brazilian"}
WORD = re.compile(r"[^\W\d_]+(?:['’][^\W\d_]+)*")
MAX_SUGGEST = 5


def available(dict_dir=DICT_DIR):
    """{language code: word list path} of the lists this machine has."""
    return {code: os.path.join(dict_dir, f) for code, f in LISTS.items() if os.path.isfile(os.path.join(dict_dir, f))}


def _key(word):
    return "".join(sorted(word))


def distance(a, b, cap=3):
    """Damerau-Levenshtein (optimal string alignment): a swap of two neighbours is ONE edit. Stops early above cap."""
    if abs(len(a) - len(b)) > cap:
        return cap + 1
    prev2, prev = None, list(range(len(b) + 1))
    for i in range(1, len(a) + 1):
        cur = [i] + [0] * len(b)
        best = cur[0]
        for j in range(1, len(b) + 1):
            cost = a[i - 1] != b[j - 1]
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + cost)
            if i > 1 and j > 1 and a[i - 1] == b[j - 2] and a[i - 2] == b[j - 1]:
                cur[j] = min(cur[j], prev2[j - 2] + 1)
            best = min(best, cur[j])
        if best > cap:
            return cap + 1
        prev2, prev = prev, cur
    return prev[len(b)]


def _case_like(word, model):
    if model.isupper() and len(model) > 1:
        return word.upper()
    if model[:1].isupper():
        return word[:1].upper() + word[1:]
    return word


class Speller:
    def __init__(self, lang=None, words=None, dict_dir=DICT_DIR):
        """words: an iterable of words (tests); else the system list for lang (default: en_US, or the first)."""
        if words is None:
            lists = available(dict_dir)
            if not lists:
                raise FileNotFoundError(f"no word lists in {dict_dir}")
            lang = lang if lang in lists else ("en_US" if "en_US" in lists else sorted(lists)[0])
            with open(lists[lang], encoding="utf-8", errors="replace") as f:
                words = [w.strip() for w in f]
        self.lang = lang
        self.words = set()                             # lowercase, for checking
        self.by_len = {}                               # length -> [lowercase words], for distance search
        self.anagrams = {}                             # sorted letters -> [lowercase words]
        for w in words:
            w = w.strip().replace("’", "'")
            if not w or "'s" == w[-2:]:                # the list's possessives ("dog's") are noise
                continue
            lw = w.lower()
            if lw in self.words:
                continue
            self.words.add(lw)
            self.by_len.setdefault(len(lw), []).append(lw)
            self.anagrams.setdefault(_key(lw), []).append(lw)

    def add(self, word):
        """A word of the user's own (their dictionary): known from now on."""
        lw = word.replace("’", "'").strip().lower()
        if lw and lw not in self.words:
            self.words.add(lw)
            self.by_len.setdefault(len(lw), []).append(lw)
            self.anagrams.setdefault(_key(lw), []).append(lw)

    def check(self, word):
        """True if the word is known (case ignored; curly apostrophes read as straight)."""
        w = word.replace("’", "'").lower()
        return w in self.words or (w.endswith("'s") and w[:-2] in self.words)

    def suggest(self, word, n=MAX_SUGGEST):
        """The best corrections, best first (empty when the word is known or nothing is close)."""
        if not word or self.check(word):
            return []
        w = word.replace("’", "'").lower()
        from .spell_common import rank                  # common words first among equals ("realy" -> "really")
        scored = {}
        for c in self.anagrams.get(_key(w), []):       # every letter typed, only the order slipped
            # reversed: first; a close jumble (<= 2 edits): before one-letter slips; a far one ("creadits" ->
            # "acridest", 2027-01-01): after them, still before 2-edit guesses
            sc = 0.5 if c == w[::-1] or distance(w, c, 2) <= 2 else 1.5   # 2027-01-01: "tihs" is "this", not its
            # reverse: reversed no longer wins alone; the letters still in place break the tie
            scored[c] = (sc, -sum(a == b for a, b in zip(c, w)))
        cap = 1 if len(w) <= 3 else 2
        letters = set(w)
        for ln in range(len(w) - cap, len(w) + cap + 1):
            for c in self.by_len.get(ln, ()):
                if c in scored or len(letters.symmetric_difference(c)) > 2 * cap:
                    continue                           # cheap: too many letters differ for cap edits
                d = distance(w, c, cap)
                if d <= cap:
                    scored[c] = (d, 0)
                    if d == 1 and len(w) >= 4 and rank(c, self.lang) < 10 ** 6:   # a common word one slip away competes with the
                        scored[c] = (0.5, -sum(a == b for a, b in zip(c, w)))   # jumbles ("realy": really, relay)
        ranked = sorted(scored, key=lambda c: (scored[c][0], scored[c][1], rank(c, self.lang), c[:1] != w[:1],
                                               c[-1:] != w[-1:], abs(len(c) - len(w)), c))
        out = []
        for c in ranked:
            s = _case_like(c, word)
            if s not in out:
                out.append(s)
            if len(out) == n:
                break
        return out

    def errors(self, text):
        """[(start, end, word)] of the unknown words in text. Never errors: one letter; technical words (ALLCAPS,
        CamelCase, part of a path, a name or code: touching / \\ . _ = @ # or a digit, or inside `backticks`)."""
        text = text or ""
        ticks = [m.span() for m in re.finditer(r"`[^`\n]*`", text)]
        out = []
        for m in WORD.finditer(text):
            w, a, b = m.group(), m.start(), m.end()
            if len(w) < 2 or self.check(w) or (w.isupper()) or any(c.isupper() for c in w[1:]):
                continue
            if (a and text[a - 1] in "/\\._=@#$-0123456789") or (b < len(text) and text[b] in "/\\_=@#0123456789(") \
                    or (b + 1 < len(text) and text[b] == "." and text[b + 1].isalnum()):
                continue
            if any(x <= a < y for x, y in ticks):
                continue
            out.append((a, b, w))
        return out


def user_words(path):
    """The user's own words (one per line), [] if the file is missing."""
    try:
        with open(path, encoding="utf-8") as f:
            return [w.strip() for w in f if w.strip()]
    except OSError:
        return []


def add_user_word(path, word):
    """Appends a word to the user's own list (kept across runs)."""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(word.strip() + "\n")


def _fold(s):
    return unicodedata.normalize("NFC", s)


def detect(text, spellers):
    """The language code whose speller knows the most words of text (ties: the first in the dict); None when the
    text has no words. spellers: {code: Speller}."""
    words = [_fold(m.group()) for m in WORD.finditer(text or "") if len(m.group()) > 1]
    if not words or not spellers:
        return None
    best, score = None, -1
    for code, sp in spellers.items():
        s = sum(sp.check(w) for w in words)
        if s > score:
            best, score = code, s
    return best
