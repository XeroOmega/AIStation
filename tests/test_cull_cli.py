import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import aistationd  # noqa: E402
from aistation import kit  # noqa: E402


class CullCli(unittest.TestCase):                                # 2027-01-01: aistationd.py --cull-screenshots
    def test_the_oldest_over_the_limit_go(self):
        with tempfile.TemporaryDirectory() as d:
            shots = Path(d) / ".work" / "screenshots"
            shots.mkdir(parents=True)
            for i in range(103):
                (shots / f"20270101-{i:06d}_x.png").write_bytes(b"png")
            out = io.StringIO()
            with mock.patch.object(kit, "projects_here", return_value=[d]), \
                    mock.patch.object(sys, "argv", ["aistationd.py", "--cull-screenshots"]), \
                    contextlib.redirect_stdout(out):
                self.assertEqual(aistationd.main(), 0)
            left = sorted(p.name for p in shots.iterdir())
            self.assertEqual(len(left), 100)
            self.assertEqual(left[0], "20270101-000003_x.png")
            self.assertIn("done: 3 removed", out.getvalue())


if __name__ == "__main__":
    unittest.main()
