"""Story jobs (write / draft / review) with this machine's story model, through a fake Ollama."""
import json
import os
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from aistation import hub, jobs, ollama_api, roles  # noqa: E402
from tests import test_jobs  # noqa: E402
from tests.fake_ollama import FakeOllama  # noqa: E402

MODEL = "gpt-oss-20b-32k:latest"


class Story(unittest.TestCase):
    setUp_jobs, restore = test_jobs.JobsTest.setUp, test_jobs.JobsTest.restore
    make, node, done = test_jobs.JobsTest.make, test_jobs.JobsTest.node, test_jobs.JobsTest.done

    def setUp(self):
        self.setUp_jobs()
        self.ol = FakeOllama()
        self.addCleanup(self.ol.close)
        self.ol.models[MODEL] = {"size": 1, "parameters": "num_ctx 32768"}
        p = mock.patch.object(ollama_api, "GPU", self.ol.url)        # the job's own machine's GPU Ollama
        p.start()
        self.addCleanup(p.stop)
        roles.CONFIG.write_text(json.dumps({"roles": ["story"], "story_model": MODEL,
                                            "tools": {"ollama": sys.executable}}))

    def test_params(self):
        w = jobs.TYPES["story-writer"].check
        self.assertEqual(w({"prompt": " a fox "}), {"prompt": "a fox", "words": 1500})
        self.assertEqual(jobs.TYPES["story-review"].check({}), {"prompt": "", "words": 600})   # notes optional
        for bad, words in (({}, "needs a prompt"), ({"prompt": "x", "words": 50}, "100 to 8000"),
                           ({"prompt": 5}, "needs a prompt"), ({"prompt": "x", "words": True}, "100 to 8000")):
            with self.assertRaisesRegex(ValueError, words):
                w(bad)
        self.assertEqual({hub.JOB_ROLE[k] for k in ("story-writer", "story-draft", "story-review")}, {"story"})
        self.assertEqual(jobs.TYPES["story-review"].inputs, {"text": 2_000_000})
        self.assertEqual(jobs.TYPES["story-writer"].slot, "gpu")

    def test_not_ready_says_why(self):
        j = self.make(lambda s: [])
        roles.set_setting("story_model", None)
        with self.assertRaisesRegex(LookupError, "no story model is set on this machine: python3 aistationd.py "
                                                 "--story-model NAME"):
            j.submit("story-writer", {"prompt": "x"})
        roles.set_setting("story_model", "nope:1b")
        with self.assertRaisesRegex(LookupError, r"the story model nope:1b isn't installed"):
            j.submit("story-writer", {"prompt": "x"})

    def test_a_whole_story(self):
        cl, _j = self.node()
        job = cl.submit("story-writer", {"prompt": "a fox who keeps a lighthouse", "words": 200})
        got = self.done(cl, job["id"])
        self.assertEqual(got["state"], "done", got.get("reason"))
        self.assertEqual([o["name"] for o in got["outputs"]], ["story.md"])
        with tempfile.TemporaryDirectory() as t:
            text = pathlib.Path(cl.download(job["id"], got["outputs"][0], t)).read_text()
        self.assertEqual(text, "Once upon a time a fox who keeps a lighthouse\n")   # content only, no thinking
        sent = [c[2] for c in self.ol.calls if c[1] == "/api/chat"][-1]
        self.assertEqual((sent["model"], sent["keep_alive"], sent["stream"]), (MODEL, 0, True))   # unloads after
        self.assertIn("about 200 words", sent["messages"][0]["content"])
        self.assertNotIn("_words", sent)

    def test_a_review_reads_the_text(self):
        cl, _j = self.node()
        f = self.d / "chapter.md"
        f.write_text("The fox climbed the stairs.")
        up = cl.upload(str(f))
        job = cl.submit("story-review", {"prompt": "is the pacing right?"}, inputs={"text": up["upload"]})
        got = self.done(cl, job["id"])
        self.assertEqual((got["state"], got["outputs"][0]["name"]), ("done", "review.md"), got.get("reason"))
        user = [c[2] for c in self.ol.calls if c[1] == "/api/chat"][-1]["messages"][1]["content"]
        self.assertEqual(user, "Notes: is the pacing right?\n\nThe text to review:\n\nThe fox climbed the stairs.")


if __name__ == "__main__":
    unittest.main()
