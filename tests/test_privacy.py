"""Nothing about the owner's own machines or people may be published (people who download AIStation set up their
own). Scans EVERY file git would publish (all files, minus .gitignore's), for the patterns in private-words.txt:
a local, git-ignored file (one regex per line), so the list of private words is never published itself.
Without that file (anyone else's copy) the test is skipped."""
import fnmatch
import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
WORDS = ROOT / "private-words.txt"
ALLOWED = {"UPDATE_REPO"}          # the public repo's own "owner/name": public by nature


def ignored_rules():
    rules = []
    for line in (ROOT / ".gitignore").read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            rules.append(line)
    return rules


def published(root=ROOT):
    """The files git would publish, by .gitignore's rules (names, dir/ names, globs) as this repo uses them."""
    rules = ignored_rules()

    def skip(rel, is_dir):
        for r in rules:
            name = r.rstrip("/")
            if r.endswith("/") and not is_dir:
                continue
            if fnmatch.fnmatch(rel.name, name) or fnmatch.fnmatch(str(rel), name.lstrip("/")):
                return True
        return False

    out, todo = [], [root]
    while todo:
        d = todo.pop()
        for p in sorted(d.iterdir()):
            rel = p.relative_to(root)
            if rel.parts[0] == ".git" or skip(rel, p.is_dir()):
                continue
            if p.is_dir():
                todo.append(p)
            elif p.is_file():
                out.append(p)
    return out


class Privacy(unittest.TestCase):
    def test_the_word_list_itself_is_never_published(self):
        self.assertIn("private-words.txt", ignored_rules())
        self.assertNotIn(WORDS, published())

    @unittest.skipUnless(WORDS.is_file(), "no private-words.txt here (only the original setup has one)")
    def test_no_private_details_in_published_files(self):
        banned = [re.compile(w) for w in WORDS.read_text().splitlines() if w.strip() and not w.startswith("#")]
        hits = []
        for f in published():
            if f.name in ALLOWED:
                continue
            for i, line in enumerate(f.read_text(errors="replace").splitlines(), 1):
                if any(b.search(line) for b in banned):
                    hits.append(f"{f.relative_to(ROOT)}:{i}: {line.strip()[:90]}")
        self.assertEqual(hits, [], "private details would be published:\n" + "\n".join(hits))


if __name__ == "__main__":
    unittest.main()
