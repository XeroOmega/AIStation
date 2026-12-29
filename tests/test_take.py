"""M12 take job: cleanup + ACX report, run for real with ffmpeg (skipped where ffmpeg is missing)."""
import importlib.util
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from aistation import jobs  # noqa: E402

FF = shutil.which("ffmpeg")
_spec = importlib.util.spec_from_file_location("take_script", jobs._SCRIPTS / "take.py")
take = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(take)


class Compare(unittest.TestCase):
    def said(self, text, step=0.5):
        return [(w, i * step) for i, w in enumerate(text.split())]

    def test_exact_read_is_100(self):
        c = take.compare("The cat sat, on the mat!", self.said("the cat sat on the mat"))
        self.assertEqual((c["accuracy"], c["missed"], c["added"], c["changed"]), (100.0, [], [], []))

    def test_missed_added_changed_with_times(self):
        c = take.compare("the old cat sat on the mat", self.said("the cat sat um on a mat"))
        self.assertEqual([m["word"] for m in c["missed"]], ["old"])
        self.assertEqual(c["missed"][0]["time"], 0.5)                       # where the next said word starts
        self.assertEqual([a["word"] for a in c["added"]], ["um"])
        self.assertEqual([(x["script"], x["said"], x["time"]) for x in c["changed"]], [("the", "a", 2.5)])
        self.assertEqual(c["accuracy"], round(100 * 5 / 7, 1))

    def test_uneven_replace_keeps_every_word(self):
        c = take.compare("one two three four", self.said("one five four"))      # two three -> five
        self.assertEqual(len(c["changed"]) + len(c["missed"]), 2)
        c = take.compare("one four", self.said("one five six four"))
        self.assertEqual(len(c["added"]), 2)

    def test_reads_whisper_cpp_json_and_other_layout(self):
        d = pathlib.Path(self.enterContext(tempfile.TemporaryDirectory()))
        (d / "a.json").write_text(json.dumps({"transcription": [
            {"offsets": {"from": 0, "to": 400}, "text": " Hello"}, {"offsets": {"from": 1500, "to": 1900}, "text": " world."}]}))
        self.assertEqual(take._words(d / "a.json"), [("Hello", 0.0), ("world.", 1.5)])
        (d / "b.json").write_text(json.dumps({"segments": [{"start": 2, "text": "x", "words": [
            {"text": " hi", "start": 2.0}]}]}))
        self.assertEqual(take._words(d / "b.json"), [("hi", 2.0)])

    def test_report_lines_cap_at_ten(self):
        c = take.compare(" ".join(f"w{i}" for i in range(30)), self.said("w0"))
        lines = take.script_lines(c)
        self.assertEqual(sum(1 for x in lines if "Missed:" in x), 10)
        self.assertTrue(any("and 19 more missed" in x for x in lines))


def make(path, voice=2.0, hiss=0.0001):
    """6.6 s: three 1.2 s 'phrases' (a tone) with 1 s pauses, over white hiss."""
    subprocess.run([FF, "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "sine=f=180:d=1.2", "-f", "lavfi",
                    "-i", "anullsrc=r=44100:cl=mono:d=1", "-filter_complex",
                    f"[0][1][0][1][0][1]concat=n=6:v=0:a=1,volume={voice}[s];"
                    f"anoisesrc=a={hiss}:d=6.6:c=white:r=44100[n];[s][n]amix=inputs=2:normalize=0",
                    "-ar", "44100", "-y", str(path)], check=True)


@unittest.skipUnless(FF, "ffmpeg isn't installed")
class Take(unittest.TestCase):
    def run_take(self, tools=None, params=None, **kw):
        d = pathlib.Path(self.enterContext(tempfile.TemporaryDirectory()))
        (d / "out").mkdir()
        self.job_dir = d
        src = d / "raw take.wav"
        make(src, **kw)
        before = src.read_bytes()
        argv = jobs.TYPES["take"].build({**(params or {}), "_inputs": {"audio": str(src)}}, d / "out", {"ffmpeg": FF, **(tools or {})})
        r = subprocess.run(argv, cwd=d, capture_output=True, text=True, timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("progress 100", r.stdout)
        self.assertEqual(src.read_bytes(), before)                     # the raw take is never changed
        return d / "out", json.loads((d / "out" / "report.json").read_text())

    def test_quiet_room_passes_and_file_is_48k_mono_24bit(self):
        out, rep = self.run_take()
        self.assertTrue(rep["acx_ok"], rep)
        self.assertAlmostEqual(rep["clean"]["rms"], -20.0, delta=0.5)
        self.assertIn("PASS", (out / "report.txt").read_text())
        probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=sample_rate,channels,codec_name",
                                "-of", "json", str(out / "take-clean.wav")], capture_output=True, text=True)
        if probe.returncode == 0:
            s = json.loads(probe.stdout)["streams"][0]
            self.assertEqual((s["codec_name"], s["sample_rate"], s["channels"]), ("pcm_s24le", "48000", 1))

    def test_noisy_room_is_reported_with_a_tip(self):
        out, rep = self.run_take(hiss=0.01)
        self.assertFalse(rep["acx"]["noise_floor"]["ok"])
        self.assertLess(rep["clean"]["noise"], rep["raw"]["noise"])     # cleanup still helped
        self.assertIn("Tip:", (out / "report.txt").read_text())

    def test_hot_take_peaks_are_limited(self):
        out, rep = self.run_take(voice=7.9)                             # raw peaks near 0 dB
        self.assertLessEqual(rep["clean"]["peak"], -3.0, rep)
        self.assertTrue(rep["acx"]["peak"]["ok"])
        self.assertIn("nearly clips", (out / "report.txt").read_text())

    def fake_df(self, code):
        """A stand-in deep-filter: `-o DIR FILE`; code 0 copies FILE to DIR/<stem>_DeepFilterNet3.wav."""
        d = pathlib.Path(self.enterContext(tempfile.TemporaryDirectory()))
        f = d / "deep-filter"
        f.write_text(f"#!{sys.executable}\nimport os, shutil, sys\nassert os.environ.get('CUDA_VISIBLE_DEVICES') == ''\n"
                     f"if {code}: sys.exit('model failed to load')\n"
                     "o, src = sys.argv[2], sys.argv[3]\n"
                     "shutil.copy(src, os.path.join(o, os.path.basename(src)[:-4] + '_DeepFilterNet3.wav'))\n")
        f.chmod(0o755)
        return str(f)

    def test_deep_filter_is_used_when_installed(self):
        out, rep = self.run_take(tools={"deep-filter": self.fake_df(0)})
        self.assertEqual((rep["cleanup"], rep["cleanup_note"]), ("DeepFilterNet", ""))
        self.assertIn("Cleanup: DeepFilterNet", (out / "report.txt").read_text())
        self.assertAlmostEqual(rep["clean"]["rms"], -20.0, delta=0.5)

    def test_deep_filter_failing_falls_back_to_ffmpeg(self):
        out, rep = self.run_take(tools={"deep-filter": self.fake_df(1)})
        self.assertEqual(rep["cleanup"], "ffmpeg afftdn")
        self.assertIn("model failed to load", rep["cleanup_note"])
        self.assertTrue(rep["acx_ok"], rep)
        self.assertFalse((out.parent / "work").exists())

    def fake_whisper(self, text):
        """A stand-in whisper-cli: writes <-of>.json like whisper.cpp -oj -ml 1 (one word per entry)."""
        d = pathlib.Path(self.enterContext(tempfile.TemporaryDirectory()))
        entries = [{"offsets": {"from": i * 1000, "to": i * 1000 + 500}, "text": " " + w}
                   for i, w in enumerate(text.split())]
        f = d / "whisper-cli"
        f.write_text(f"#!{sys.executable}\nimport json, sys\na = sys.argv\n"
                     "assert a[a.index('-ml') + 1] == '1' and '-sow' in a and '-oj' in a\n"
                     f"open(a[a.index('-of') + 1] + '.json', 'w').write(json.dumps({{'transcription': {entries!r}}}))\n")
        f.chmod(0o755)
        (d / "ggml-base.en.bin").write_bytes(b"x")
        return str(f), str(d / "ggml-base.en.bin")

    def test_script_check_in_the_report(self):
        exe, model = self.fake_whisper("once upon a time there lived a cat")
        with mock.patch.object(jobs, "whisper_model", return_value=model):
            out, rep = self.run_take(tools={"whisper-cli": exe},
                                     params={"script": "Once upon a time, there lived an old cat."})
        c = rep["script_check"]
        self.assertEqual(([m["word"] for m in c["missed"]], [(x["script"], x["said"]) for x in c["changed"]]),
                         (["old"], [("an", "a")]))
        txt = (out / "report.txt").read_text()
        self.assertIn("Missed: 'old' at 0:06", txt)
        self.assertIn("speech recognition", txt)

    def test_script_without_whisper_says_why(self):
        out, rep = self.run_take(params={"script": "hello there"})
        self.assertIsNone(rep["script_check"])
        self.assertIn("whisper.cpp", (out / "report.txt").read_text())

    def test_type_is_light_and_needs_ffmpeg(self):
        jt = jobs.TYPES["take"]
        self.assertEqual((jt.slot, jt.tool, list(jt.inputs)), ("light", "ffmpeg", ["audio"]))


if __name__ == "__main__":
    unittest.main()
