import os
import pathlib
import stat
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from aistation import lan  # noqa: E402


class LanOnly(unittest.TestCase):
    def test_private_addresses_pass(self):
        for a in ("127.0.0.1", "10.0.0.5", "172.16.3.4", "192.168.1.20", "169.254.1.1", "::1", "fe80::1%eth0",
                  "fd00::1", "::ffff:192.168.1.2"):
            self.assertTrue(lan.is_lan(a), a)

    def test_public_and_odd_addresses_fail(self):
        for a in ("8.8.8.8", "1.1.1.1", "100.64.0.1", "2606:4700::1111", "0.0.0.0", "::", "::ffff:8.8.8.8",
                  "240.0.0.1", "not-an-ip", ""):
            self.assertFalse(lan.is_lan(a), a)

    def test_resolve_refuses_public_before_sending(self):
        self.assertEqual(lan.resolve_lan("127.0.0.1"), "127.0.0.1")
        with self.assertRaisesRegex(RuntimeError, "not a private LAN address"):
            lan.resolve_lan("8.8.8.8")


class Signing(unittest.TestCase):
    S = b"k" * 64

    def test_good_request_passes_once(self):
        v = lan.Verifier(self.S)
        h = lan.sign(self.S, "POST", "/v1/load", b'{"a":1}')
        self.assertIsNone(v.check("POST", "/v1/load", h, b'{"a":1}'))
        self.assertEqual(v.check("POST", "/v1/load", h, b'{"a":1}'), "replayed")

    def test_tampering_is_caught(self):
        v = lan.Verifier(self.S)
        h = lan.sign(self.S, "POST", "/v1/load", b'{"a":1}')
        self.assertIn("bad signature", v.check("POST", "/v1/load", h, b'{"a":2}'))
        self.assertIn("bad signature", v.check("POST", "/v1/unload", h, b'{"a":1}'))
        self.assertIn("bad signature", v.check("GET", "/v1/load", h, b'{"a":1}'))
        self.assertIn("bad signature", lan.Verifier(b"x" * 64).check("POST", "/v1/load", h, b'{"a":1}'))

    def test_old_and_unsigned(self):
        now = [1_000_000]
        v = lan.Verifier(self.S, clock=lambda: now[0])
        h = lan.sign(self.S, "GET", "/v1/info", ts=now[0] - 31)
        self.assertIn("too old", v.check("GET", "/v1/info", h, b""))
        self.assertEqual(v.check("GET", "/v1/info", {}, b""), "not signed")
        self.assertEqual(v.check("GET", "/v1/info", dict(h, **{"X-AIS-Time": "x"}), b""), "not signed")

    def test_nonces_are_forgotten_after_a_while(self):
        now = [1_000_000]
        v = lan.Verifier(self.S, clock=lambda: now[0])
        v.check("GET", "/v1/info", lan.sign(self.S, "GET", "/v1/info", ts=now[0]), b"")
        now[0] += 61
        v.check("GET", "/v1/info", lan.sign(self.S, "GET", "/v1/info", ts=now[0]), b"")
        self.assertEqual(len(v.seen), 1)


class Secret(unittest.TestCase):
    def test_made_once_mode_600_and_settable(self):
        with tempfile.TemporaryDirectory() as d:
            p = pathlib.Path(d) / "state" / "secret"
            s = lan.load_secret(p)
            self.assertEqual(len(s), 64)
            self.assertEqual(stat.S_IMODE(p.stat().st_mode), 0o600)
            self.assertEqual(lan.load_secret(p), s)
            lan.set_secret("z" * 40, p)
            self.assertEqual(lan.load_secret(p), b"z" * 40)
            self.assertEqual(stat.S_IMODE(p.stat().st_mode), 0o600)
            with self.assertRaises(RuntimeError):
                lan.set_secret("short", p)


if __name__ == "__main__":
    unittest.main()
