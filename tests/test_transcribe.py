"""M12 transcribe job: params, readiness, and a real run (real ffmpeg, a fake whisper-cli; skipped without ffmpeg)."""
import json
import os
import pathlib
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from aistation import hub, jobs, roles  # noqa: E402

FF = shutil.which("ffmpeg")
TR = jobs.TYPES["transcribe"]

# Stands in for whisper-cli: checks what it's given (a 16 kHz mono WAV, the options), prints progress the way
# whisper-cli -pp does, writes <-of>.txt/.srt/.vtt.
FAKE_WHISPER = r'''#!/usr/bin/env python3
import sys, wave
a = sys.argv[1:]
def opt(k):
    return a[a.index(k) + 1]
for need in ("-m", "-l", "-t", "-of"):
    assert need in a, need
for flag in ("-pp", "-otxt", "-osrt", "-ovtt"):
    assert flag in a, flag
with wave.open(a[-1]) as w:
    assert (w.getframerate(), w.getnchannels()) == (16000, 1), (w.getframerate(), w.getnchannels())
if opt("-l") == "xx":
    print("error: unknown language 'xx'", file=sys.stderr)
    sys.exit(3)
for p in (0, 50, 100):
    print(f"whisper_print_progress_callback: progress = {p:3d}%", file=sys.stderr, flush=True)
of = opt("-of")
open(of + ".txt", "w").write(" Hello there, lighthouse keeper.\n")
open(of + ".srt", "w").write("1\n00:00:00,000 --> 00:00:02,000\n Hello there, lighthouse keeper.\n")
open(of + ".vtt", "w").write("WEBVTT\n\n00:00:00.000 --> 00:00:02.000\n Hello there, lighthouse keeper.\n")
'''


class Params(unittest.TestCase):
    def test_language_and_shape(self):
        self.assertEqual(TR.check({}), {"language": "en"})
        self.assertEqual(TR.check({"language": "auto"}), {"language": "auto"})
        for bad in ("English", "EN", "", 5, "de;rm"):
            with self.assertRaisesRegex(ValueError, 'language must be "auto" or a language code'):
                TR.check({"language": bad})
        self.assertEqual((TR.slot, TR.tool, list(TR.inputs)), ("cpu", "whisper-cli", ["audio"]))
        self.assertEqual(hub.JOB_ROLE["transcribe"], "voice")

    def test_not_ready_says_why(self):
        with mock.patch.object(roles, "tools", lambda: {"ffmpeg": None}):
            self.assertIn("ffmpeg isn't installed", TR.ready())
        with mock.patch.object(roles, "tools", lambda: {"ffmpeg": "/usr/bin/ffmpeg"}), \
                mock.patch.object(jobs, "whisper_model", lambda: None):
            self.assertIn("no whisper model on this machine: run setup/voice-tools.sh", TR.ready())


@unittest.skipUnless(FF, "ffmpeg isn't installed")
class Run(unittest.TestCase):
    def run_job(self, model="ggml-small.en.bin", language="en"):
        d = pathlib.Path(self.enterContext(tempfile.TemporaryDirectory()))
        (d / "out").mkdir()
        exe = d / "whisper-cli"
        exe.write_text(FAKE_WHISPER.replace("#!/usr/bin/env python3", f"#!{sys.executable}"))
        exe.chmod(exe.stat().st_mode | stat.S_IXUSR)
        (d / model).write_bytes(b"m")
        src = d / "talk 1.mp3"                                   # not a WAV: it's converted first
        subprocess.run([FF, "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "sine=f=200:d=2",
                        "-ar", "44100", "-ac", "2", "-y", str(src)], check=True)
        before = src.read_bytes()
        with mock.patch.object(jobs, "whisper_model", lambda: str(d / model)):
            argv = TR.build({"language": language, "_inputs": {"audio": str(src)}}, d / "out",
                            {"ffmpeg": FF, "whisper-cli": str(exe)})
        r = subprocess.run(argv, cwd=d, capture_output=True, text=True, timeout=120)
        self.assertEqual(src.read_bytes(), before)               # the input is never changed
        return d / "out", r

    def test_a_whole_run(self):
        out, r = self.run_job()
        self.assertEqual(r.returncode, 0, r.stderr)
        steps = [int(x) for x in __import__("re").findall(r"progress (\d+)", r.stdout)]
        self.assertEqual(steps, sorted(steps))
        self.assertEqual((steps[0], steps[-1]), (5, 100))
        self.assertIn(50, steps)                                 # whisper's 50% -> 5 + 45
        self.assertEqual(sorted(p.name for p in out.iterdir()), ["transcript.srt", "transcript.txt", "transcript.vtt"])
        self.assertIn("transcribed: 4 words", r.stdout)
        self.assertFalse((out.parent / "work").exists())        # the 16 kHz copy is cleaned up

    def test_english_only_model_refuses_another_language(self):
        _out, r = self.run_job(language="de")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("only knows English; language 'de' needs a multilingual one", r.stderr)

    def test_whisper_failing_says_why(self):
        _out, r = self.run_job(model="ggml-small.bin", language="xx")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("whisper exit 3, no txt, srt, vtt file: error: unknown language 'xx'", r.stderr)


if __name__ == "__main__":
    unittest.main()
