"""Standing in for another machine (within ITS limits), and GPU jobs measuring the VRAM they used."""
import json
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from aistation import daemon, hub, jobs, roles  # noqa: E402
from aistation.jobscripts import transcribe  # noqa: E402
from tests import test_jobs  # noqa: E402


class StandIn(unittest.TestCase):
    setUp, restore = test_jobs.JobsTest.setUp, test_jobs.JobsTest.restore
    make, node, done = test_jobs.JobsTest.make, test_jobs.JobsTest.node, test_jobs.JobsTest.done

    def test_reads_only_good_limits(self):
        self.assertIsNone(roles.stand_in())
        roles.set_setting("stand_in", {"for": "pc3", "cpus": 12, "vram_mib": 12288, "ram_gb": "lots"})
        self.assertEqual(roles.stand_in(), {"for": "pc3", "cpus": 12, "vram_mib": 12288})
        with mock.patch("os.cpu_count", lambda: 32):
            self.assertEqual(roles.cpus(), 12)
        with mock.patch("os.cpu_count", lambda: 8):
            self.assertEqual(roles.cpus(), 8)                      # never more than it really has
        roles.set_setting("stand_in", {"for": ""})
        self.assertIsNone(roles.stand_in())
        self.assertEqual(transcribe.threads(12), 10)

    def test_the_hub_judges_by_the_targets_vram(self):
        roles.set_setting("stand_in", {"for": "pc3", "vram_mib": 12288})
        seen = daemon._gpu_seen((1000, 16376))
        self.assertEqual(seen, {"used_mib": 1000, "total_mib": 12288, "real_total_mib": 16376})
        info = {"roles": ["story"], "caps": {"gpu": 1, "cpu": 1}, "tools": ["sd-cli"], "gpu": seen,
                "jobs": {"types": ["image"], "busy": {}}, "loaded": {}, "stand_in": roles.stand_in()}
        roles.set_setting("roles", ["image"])
        info["roles"] = ["image"]
        info["gpu"] = daemon._gpu_seen((5000, 16376))               # 7.3 GB "free" of the target's 12
        rank, why = hub.judge({"name": "pc1", "host": "x"}, info, "image", {"prompt": "x"})
        self.assertIsNone(rank)
        self.assertEqual(why, "pc1 has only 7.1 GB VRAM free, the job needs 7.6 GB (standing in for pc3: counted "
                              "as its 12.0 GB)")
        roles.set_setting("stand_in", None)
        self.assertEqual(daemon._gpu_seen((1000, 16376)), {"used_mib": 1000, "total_mib": 16376})

    def test_a_gpu_job_measures_its_vram_and_says_when_it_is_too_big_for_the_target(self):
        cl, j = self.node()
        readings = iter([(1000, 16376)] + [(15500, 16376)] * 1000)
        j.gpu_memory = lambda: next(readings)
        roles.set_setting("stand_in", {"for": "pc3", "vram_mib": 12288})
        job = cl.submit("selftest", {"seconds": 3, "text": "x", "slot": "gpu"})
        got = self.done(cl, job["id"])
        self.assertEqual(got["state"], "done", got)
        self.assertEqual(got["vram_peak_mib"], 14500)
        self.assertIn("it used 14.2 GB of VRAM here; pc3 has 12 GB, so there it would run partly from RAM",
                      got["fit_note"])

    def test_a_cpu_job_measures_nothing(self):
        cl, j = self.node()
        j.gpu_memory = lambda: self.fail("a CPU job asked the GPU")
        got = self.done(cl, cl.submit("selftest", {"seconds": 0, "text": "x"})["id"])
        self.assertNotIn("vram_peak_mib", got)


if __name__ == "__main__":
    unittest.main()
