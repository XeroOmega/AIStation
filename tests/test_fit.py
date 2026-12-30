import os, sys, tempfile, unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from aistation import fit


class TestOnGPU(unittest.TestCase):
    def test_on_gpu_full(self):
        info = {"size": 1000, "vram": 1000}
        self.assertTrue(fit.on_gpu(info))

    def test_on_gpu_partial(self):
        info = {"size": 1000, "vram": 500}
        self.assertFalse(fit.on_gpu(info))

    def test_on_gpu_zero(self):
        info = {"size": 0, "vram": 0}
        self.assertFalse(fit.on_gpu(info))


class TestMeasure(unittest.TestCase):
    def setUp(self):
        self.load_calls = []
        self.unload_calls = []
        self.loaded_state = {}

    def fake_load(self, name, ctx):
        self.load_calls.append((name, ctx))
        # Simulate model sizes: up to 16384 fit fully, 24576 partially
        if ctx <= 16384:
            self.loaded_state[name] = {"size": 1000, "vram": 1000, "ctx": ctx}
        else:
            self.loaded_state[name] = {"size": 2000, "vram": 1000, "ctx": ctx}

    def fake_loaded(self):
        return dict(self.loaded_state)

    def fake_unload(self, name):
        self.unload_calls.append(name)
        self.loaded_state.pop(name, None)

    def test_fits_up_to_16384(self):
        res = fit.measure(
            "model", self.fake_load, self.fake_loaded, self.fake_unload
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["best"], 16384)
        self.assertEqual(len(res["tried"]), 4)
        self.assertTrue(all(rec["on_gpu"] for rec in res["tried"][:3]))
        self.assertFalse(res["tried"][-1]["on_gpu"])
        self.assertIn("; at 24576 only 50% is on the GPU", res["say"])
        self.assertIn("fits 100% on the GPU up to 16384", res["say"])
        self.assertEqual(len(self.unload_calls), 4)

    def test_missing_after_load(self):
        def load_missing(name, ctx):
            # Do nothing, so model not loaded
            pass

        res = fit.measure(
            "model2", load_missing, self.fake_loaded, self.fake_unload
        )
        self.assertTrue(res["ok"])
        self.assertIsNone(res["best"])
        self.assertEqual(len(res["tried"]), 1)
        rec = res["tried"][0]
        self.assertEqual(rec["size"], 0)
        self.assertEqual(rec["vram"], 0)
        self.assertFalse(rec["on_gpu"])
        self.assertIn("was not loaded", rec["reason"])
        self.assertIn("doesn't fit 100% on the GPU even at 4096 tokens (0% on the GPU)",
                      res["say"])
        self.assertEqual(len(self.unload_calls), 1)

    def test_load_raises(self):
        def load_error(name, ctx):
            raise RuntimeError("boom")

        res = fit.measure(
            "badmodel", load_error, self.fake_loaded, self.fake_unload
        )
        self.assertFalse(res["ok"])
        self.assertIn("measuring badmodel failed at 4096 tokens: boom", res["reason"])
        self.assertEqual(len(self.unload_calls), 1)  # still attempted once


class TestPairFits(unittest.TestCase):
    def bytes_gib(self, gib):
        return int(gib * 1024**3)

    def test_fits_and_doesnt_fit(self):
        a = {"name": "coder", "size": self.bytes_gib(5)}
        b = {"name": "debugger", "size": self.bytes_gib(5)}
        free = self.bytes_gib(15)  # 15 GiB free
        res = fit.pair_fits(free, a, b)
        self.assertTrue(res["ok"])
        self.assertTrue(res["fits"])
        self.assertIn("coder 5.0 GiB + debugger 5.0 GiB + 0.5 GiB margin = 10.5 GiB of 15.0 GiB free: fits", res["say"])

        free2 = self.bytes_gib(9)  # too little
        res2 = fit.pair_fits(free2, a, b)
        self.assertFalse(res2["fits"])
        self.assertIn("doesn't fit", res2["say"])

    def test_exact_limit(self):
        a = {"name": "coder", "size": self.bytes_gib(5)}
        b = {"name": "debugger", "size": self.bytes_gib(5)}
        free = a["size"] + b["size"] + fit.MARGIN  # exactly enough
        res = fit.pair_fits(free, a, b)
        self.assertTrue(res["fits"])
        self.assertIn("fits", res["say"])

    def test_bad_sizes(self):
        a = {"name": "coder", "size": 0}
        b = {"name": "debugger", "size": self.bytes_gib(5)}
        res = fit.pair_fits(1000, a, b)
        self.assertFalse(res["ok"])
        self.assertIn("a size must be a positive integer", res["reason"])

        a2 = {"name": "coder", "size": -1}
        res2 = fit.pair_fits(1000, a2, b)
        self.assertFalse(res2["ok"])
        self.assertIn("a size must be a positive integer", res2["reason"])

    def test_same_name_twice(self):
        a = {"name": "coder", "size": self.bytes_gib(5)}
        b = {"name": "coder", "size": self.bytes_gib(5)}
        free = self.bytes_gib(15)
        res = fit.pair_fits(free, a, b)
        self.assertTrue(res["fits"])
        self.assertIn("(counted twice: sharing one loaded copy is not measured)", res["say"])


if __name__ == "__main__":
    unittest.main()
