"""Runs last (by name): the tests must never change this machine's real settings or state/ (2026-12-29: a profile
sync test wrote a test profile as the commander into the real config). The snapshot is taken when the tests are
loaded, before any of them runs."""
import hashlib
import os
import pathlib
import unittest

STATE = pathlib.Path(__file__).resolve().parent.parent / "state"
WATCH = ("config.json", "secret", "nodes.json")


def _snap():
    out = {n: hashlib.sha256((STATE / n).read_bytes()).hexdigest() for n in WATCH if (STATE / n).is_file()}
    out["entries"] = sorted(os.listdir(STATE)) if STATE.is_dir() else []
    prof = STATE / "profiles"
    out["profiles"] = sorted((p.name, p.stat().st_size) for p in prof.glob("*")) if prof.is_dir() else []
    return out


BEFORE = _snap()


class RealStateUntouched(unittest.TestCase):
    def test_real_state_unchanged(self):
        now = _snap()
        changed = sorted(k for k in set(now) | set(BEFORE) if now.get(k) != BEFORE.get(k))   # names only, no hashes
        self.assertEqual(changed, [], "a test changed the real state/ (or the app / daemon did meanwhile: rerun)")


if __name__ == "__main__":
    unittest.main()
