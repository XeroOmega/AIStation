import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from aistation import ollama_api as api  # noqa: E402
from tests.fake_ollama import FakeOllama  # noqa: E402


class OllamaApi(unittest.TestCase):
    def setUp(self):
        self.f = FakeOllama()
        self.h = self.f.url

    def tearDown(self):
        self.f.close()

    def test_up_and_down(self):
        self.assertTrue(api.up(self.h))
        self.assertFalse(api.up("http://127.0.0.1:9"))

    def test_every_call_goes_to_the_given_host(self):
        api.models(self.h)
        api.pull("x:1b", lambda *a: None, host=self.h)
        api.create("helper-x", "x:1b", {"num_ctx": 8192}, host=self.h)
        self.assertEqual(api.params_of("helper-x", host=self.h), {"num_ctx": "8192"})
        api.delete("helper-x", host=self.h)
        self.assertNotIn("helper-x", self.f.models)

    def test_delete_uses_http_delete(self):
        api.delete("gemma4:12b", host=self.h)
        self.assertEqual(self.f.calls[-1][0], "DELETE")

    def test_load_unload_and_loaded(self):
        api.load(self.h, "gemma4:12b", 16384)
        self.assertEqual(api.loaded(self.h)["gemma4:12b"]["ctx"], 16384)
        api.unload(self.h, "gemma4:12b")
        self.assertEqual(api.loaded(self.h), {})

    def test_loaded_of_a_down_server_is_empty(self):
        self.assertEqual(api.loaded("http://127.0.0.1:9"), {})

    def test_pull_progress_and_error(self):
        seen = []
        api.pull("x:1b", lambda *a: seen.append(a), host=self.h)
        self.assertEqual(seen[0], ("pulling", 1, 2))
        with self.assertRaisesRegex(RuntimeError, "does not exist"):
            api.pull("bad", lambda *a: None, host=self.h)

    def test_proxy_from_environment_is_ignored(self):
        old = os.environ.get("http_proxy")
        os.environ["http_proxy"] = "http://127.0.0.1:9"
        try:
            self.assertTrue(api.up(self.h))
        finally:
            if old is None:
                os.environ.pop("http_proxy")
            else:
                os.environ["http_proxy"] = old


if __name__ == "__main__":
    unittest.main()
