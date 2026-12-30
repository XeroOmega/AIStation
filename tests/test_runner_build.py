import os
import sys
import tempfile
import unittest
from unittest.mock import patch
import subprocess

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from aistation.runner_build import build, KINDS, MAX_OUTPUT


class DummyCompletedProcess:
    def __init__(self, returncode, stdout, stderr):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


class FakeRun:
    def __init__(self, retcode=0, stdout="", stderr=""):
        self.calls = []
        self.retcode = retcode
        self.stdout = stdout
        self.stderr = stderr

    def __call__(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        return DummyCompletedProcess(self.retcode, self.stdout, self.stderr)


class TestRunnerBuild(unittest.TestCase):
    def test_fake_run_called_correctly(self):
        with tempfile.TemporaryDirectory() as proj:
            fake = FakeRun(retcode=0, stdout="ok", stderr="")
            original_env = os.environ.copy()
            result = build(proj, "python-compile", run=fake)
            self.assertEqual(len(fake.calls), 1)
            args, kwargs = fake.calls[0]
            self.assertEqual(args[0], KINDS["python-compile"])
            self.assertEqual(kwargs["cwd"], os.path.realpath(proj))
            self.assertTrue(kwargs["capture_output"])
            self.assertTrue(kwargs["text"])
            self.assertEqual(kwargs["timeout"], 600)
            self.assertIn("PYTHONDONTWRITEBYTECODE", kwargs["env"])
            self.assertEqual(kwargs["env"]["PYTHONDONTWRITEBYTECODE"], "1")
            # env should be a copy
            self.assertIsNot(kwargs["env"], os.environ)
            self.assertEqual(os.environ, original_env)
            self.assertTrue(result["ok"])

    def test_unknown_kind_and_missing_project(self):
        with tempfile.TemporaryDirectory() as proj:
            # Unknown kind
            r = build(proj, "badkind")
            self.assertFalse(r["ok"])
            self.assertIn("unknown build kind 'badkind'", r["reason"])
            # Missing project
            r2 = build("/tmp/nonexistent", "python-tests")
            self.assertFalse(r2["ok"])
            self.assertIn("project folder '/tmp/nonexistent' does not exist", r2["reason"])

    def test_missing_program(self):
        with tempfile.TemporaryDirectory() as proj:
            with patch("shutil.which", return_value=None):
                r = build(proj, "python-compile")
                self.assertFalse(r["ok"])
                self.assertIn("python3 is not installed on this machine", r["reason"])

    def test_output_capping(self):
        long_out = "a" * (MAX_OUTPUT + 100)
        fake = FakeRun(retcode=0, stdout=long_out, stderr="")
        with tempfile.TemporaryDirectory() as proj:
            r = build(proj, "python-compile", run=fake)
            self.assertTrue(r["ok"])
            self.assertEqual(r["output"], long_out[-MAX_OUTPUT:])
            self.assertIn("note", r)
            self.assertEqual(r["note"], "100 earlier characters cut")

    def test_timeout_and_other_exception(self):
        class FakeTimeout:
            def __call__(self, *args, **kwargs):
                raise subprocess.TimeoutExpired("cmd", 600)

        fake_timeout = FakeTimeout()
        with tempfile.TemporaryDirectory() as proj:
            r = build(proj, "python-compile", run=fake_timeout)
            self.assertTrue(r["ok"])
            self.assertFalse(r["passed"])
            self.assertIsNone(r["code"])
            self.assertEqual(r["output"], "")
            self.assertIn("stopped after 600 s", r["note"])

        class FakeError:
            def __call__(self, *args, **kwargs):
                raise ValueError("oops")

        fake_error = FakeError()
        with tempfile.TemporaryDirectory() as proj:
            r2 = build(proj, "python-compile", run=fake_error)
            self.assertFalse(r2["ok"])
            self.assertIn("could not run: oops", r2["reason"])

    def test_shell_syntax_good_and_bad(self):
        with tempfile.TemporaryDirectory() as proj:
            good = os.path.join(proj, "good.sh")
            bad = os.path.join(proj, "bad.sh")
            hidden_dir = os.path.join(proj, ".hidden")
            os.makedirs(hidden_dir, exist_ok=True)
            hidden_file = os.path.join(hidden_dir, "hidden.sh")

            with open(good, "w") as f:
                f.write('echo "good"\n')
            with open(bad, "w") as f:
                f.write('echo "bad\n')  # syntax error
            with open(hidden_file, "w") as f:
                f.write('echo "hidden"\n')

            # Should fail on bad.sh first
            r = build(proj, "shell-syntax")
            self.assertTrue(r["ok"])
            self.assertFalse(r["passed"])
            self.assertIn("bad.sh", r["output"])

            # Only good script
            with tempfile.TemporaryDirectory() as proj2:
                good2 = os.path.join(proj2, "good.sh")
                with open(good2, "w") as f:
                    f.write('echo "good"\n')
                r2 = build(proj2, "shell-syntax")
                self.assertTrue(r2["ok"])
                self.assertTrue(r2["passed"])
                self.assertEqual(r2["code"], 0)

    def test_python_tests(self):
        with tempfile.TemporaryDirectory() as proj:
            tests_dir = os.path.join(proj, "tests")
            os.makedirs(tests_dir, exist_ok=True)
            open(os.path.join(tests_dir, "__init__.py"), "w").close()   # discover -t . needs a package
            test_file = os.path.join(tests_dir, "test_pass.py")
            with open(test_file, "w") as f:
                f.write(
                    'import unittest\n'
                    'class TestPass(unittest.TestCase):\n'
                    '    def test_true(self):\n'
                    '        self.assertTrue(True)\n'
                )
            r = build(proj, "python-tests")
            self.assertTrue(r["ok"])
            self.assertTrue(r["passed"])
            self.assertEqual(r["code"], 0)
            self.assertEqual(sorted(os.listdir(tests_dir)), ["__init__.py", "test_pass.py"])  # wrote nothing


if __name__ == "__main__":
    unittest.main()
