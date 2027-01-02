import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from aistation import wolhere


class CheckHere(unittest.TestCase):                             # 2027-01-01: aistationd.py --wol-check
    def run_with(self, nm, eth_text):
        def fake(cmd):
            if "--active" in cmd:
                return "Wired connection 1:lo0x:802-3-ethernet\nlo:lo:loopback\n"
            return nm
        real_exists = Path.exists
        t = tempfile.mkdtemp()
        Path(t, "eth.txt").write_text(eth_text or "")
        self.addCleanup(lambda: (Path(t, "eth.txt").unlink(), Path(t).rmdir()))
        with mock.patch.object(wolhere, "_run", side_effect=fake), \
                mock.patch.object(Path, "exists", lambda p: True if "lo0x" in str(p) else real_exists(p)), \
                mock.patch.object(Path, "read_text", lambda p, *a, **k: "enabled\n" if "lo0x" in str(p)
                                  else eth_text):
            f = Path(t, "eth.txt")
            out = io.StringIO()
            with redirect_stdout(out):
                code = wolhere.check_here(str(f) if eth_text is not None else None)
        return code, out.getvalue()

    def test_ready(self):
        code, out = self.run_with("magic\n", "\tSupports Wake-on: pumbg\n\tWake-on: g\n")
        self.assertEqual(code, 0)
        self.assertIn("lo0x (Wired connection 1): READY", out)

    def test_nm_off_and_card_unknown(self):
        code, out = self.run_with("default\n", "")
        self.assertEqual(code, 2)
        self.assertIn("802-3-ethernet.wake-on-lan magic", out)
        self.assertIn("the card itself: unknown", out)
        self.assertNotIn("doesn't support", out)


if __name__ == "__main__":
    unittest.main()
