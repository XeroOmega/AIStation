"""M10 image job: parameters, the sd-cli call, its progress bar, "ready" only where it runs, a whole run (fake sd-cli)."""
import json
import os
import pathlib
import stat
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from aistation import jobs, roles  # noqa: E402
from tests import test_jobs  # noqa: E402

IMG = jobs.TYPES["image"]

# A stand-in for sd-cli: checks the options it is given, prints a bar the way sd-cli does (\r redraws), writes the
# images where -o says (%d = 0, 1, ...).
FAKE_SD = r'''#!/usr/bin/env python3
import sys, pathlib
a = sys.argv[1:]
opt = lambda k: a[a.index(k) + 1]
for k in ("--diffusion-model", "--llm", "--vae"):
    assert pathlib.Path(opt(k)).is_file(), k
prompt = pathlib.Path(opt("--prompt-file")).read_text()
assert "-p" not in a and "--prompt" not in a                  # never on the command line
steps, n = int(opt("--steps")), int(opt("-b"))
sys.stdout.write("[INFO ] loading weights\n")
sys.stdout.write("\r  |=| 1/1 - 2.10s/it\n")              # the bar that comes before sampling
for i in range(1, steps + 1):
    sys.stdout.write(f"\r  |{'=' * i}{' ' * (steps - i)}| {i}/{steps} - 1.20s/it - ETA 0:00:0{steps - i}")
    sys.stdout.flush()
sys.stdout.write("\n")
for k in range(n):
    pathlib.Path(opt("-o").replace("%d", str(k))).write_bytes(b"\x89PNG\r\n\x1a\n" + prompt.encode()[:20])
print(f"{n}/{n} images saved")
'''


class Params(unittest.TestCase):
    def test_defaults_and_seed(self):
        p = IMG.check({"prompt": "  a red fox in snow "})
        self.assertEqual({k: p[k] for k in ("prompt", "width", "height", "steps", "count")},
                         {"prompt": "a red fox in snow", "width": 1024, "height": 1024, "steps": 8, "count": 1})
        self.assertTrue(0 <= p["seed"] < 2 ** 31)                       # chosen once, so it can be reported
        self.assertEqual(IMG.check({"prompt": "x", "seed": 7})["seed"], 7)
        self.assertEqual(IMG.check(dict(p))["seed"], p["seed"])          # the hub's check keeps the node's seed

    def test_refused(self):
        for bad, why in [({}, "needs a prompt"), ({"prompt": "x" * 4001}, "needs a prompt"),
                         ({"prompt": "x", "width": 1000}, "steps of 64"), ({"prompt": "x", "height": 2048}, "1536"),
                         ({"prompt": "x", "steps": 0}, "steps must be"), ({"prompt": "x", "count": 9}, "1 to 4"),
                         ({"prompt": "x", "seed": -1}, "seed must be"), ({"prompt": "x", "width": True}, "steps of 64")]:
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, why):
                IMG.check(bad)

    def test_check_needs_no_model_files(self):
        """The hub and the asking machine run check() too: they don't have the model."""
        IMG.check({"prompt": "x"})

    def test_progress(self):
        self.assertEqual(IMG.progress("|=====     | 5/8 - 1.20s/it - ETA 0:00:04", {"steps": 8}), 62)
        self.assertEqual(IMG.progress("  |==========|  8/8 - 1.20s/it", {"steps": 8}), 100)
        self.assertIsNone(IMG.progress("  |=|  1/1 - 2.10s/it", {"steps": 8}))      # another pass's bar
        self.assertTrue(IMG.progress_params)
        self.assertIsNone(IMG.progress("[INFO ] loading weights"))
        self.assertIsNone(IMG.progress("Weights ready"))


class Run(unittest.TestCase):
    """Borrows test_jobs' helpers (not its tests: inheriting would run them all again)."""
    setUp_jobs, restore = test_jobs.JobsTest.setUp, test_jobs.JobsTest.restore
    make, node, done = test_jobs.JobsTest.make, test_jobs.JobsTest.node, test_jobs.JobsTest.done

    def setUp(self):
        self.setUp_jobs()
        self.models = self.d / "models"
        roles.CONFIG.write_text(json.dumps({"roles": ["image"], "image_models": str(self.models)}))

    def fake_sd(self):
        exe = self.d / "sd-cli"
        exe.write_text(FAKE_SD.replace("#!/usr/bin/env python3", f"#!{sys.executable}"))
        exe.chmod(exe.stat().st_mode | stat.S_IXUSR)
        roles.set_setting("tools", {"sd-cli": str(exe)})
        return exe

    def test_not_ready_says_what_is_missing(self):
        self.fake_sd()
        j = self.make(lambda s: [])
        with self.assertRaisesRegex(LookupError, r"the image model isn't installed on this machine \(z_image_turbo"
                                                 r"-Q8_0.gguf, Qwen3-4B-Instruct-2507-Q8_0.gguf, ae.safetensors "
                                                 r"missing in .*\): run setup/image-tools.sh there"):
            j.submit("image", {"prompt": "x"})

    def test_a_whole_run(self):
        self.fake_sd()
        self.models.mkdir()
        for n in jobs.IMAGE_FILES.values():
            (self.models / n).write_bytes(b"w")
        cl, _j = self.node()
        job = cl.submit("image", {"prompt": "a lighthouse at dusk", "count": 2, "seed": 1234, "steps": 4})
        got = self.done(cl, job["id"])
        self.assertEqual(got["state"], "done", got.get("reason"))
        self.assertEqual([o["name"] for o in got["outputs"]], ["image-1234-0.png", "image-1234-1.png"])
        self.assertEqual(got["progress"], 100)
        with tempfile.TemporaryDirectory() as t:
            path = cl.download(job["id"], got["outputs"][0], t)
            self.assertTrue(pathlib.Path(path).read_bytes().startswith(b"\x89PNG"))


if __name__ == "__main__":
    unittest.main()
