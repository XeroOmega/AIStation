"""M23 step 2: the runner's real model call (tests by Claude, 2026-12-30; the module is the model's)."""
import io
import json
import os
import sys
import unittest
import urllib.error

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from aistation import runner_chat as rc  # noqa: E402


class Reply:
    def __init__(self, body):
        self.body = body if isinstance(body, bytes) else json.dumps(body).encode()

    def read(self, *a):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class Opener:
    def __init__(self, answer):
        self.answer, self.requests = answer, []

    def __call__(self, req, timeout=None):
        self.requests.append((req, timeout))
        if isinstance(self.answer, Exception):
            raise self.answer
        return Reply(self.answer)


MSG = [{"role": "user", "content": "hi"}]
SPECS = [{"type": "function", "function": {"name": "read", "parameters": {"type": "object"}}}]


class Request(unittest.TestCase):
    def test_the_request(self):
        o = Opener({"choices": [{"message": {"role": "assistant", "content": "yo"}}]})
        chat = rc.make_chat("pc1/gpt-oss", base_url="http://h:1/v1/", timeout=42, opener=o)
        chat(MSG, SPECS)
        req, timeout = o.requests[0]
        self.assertEqual((req.full_url, req.get_method(), timeout), ("http://h:1/v1/chat/completions", "POST", 42))
        self.assertEqual(req.get_header("Content-type"), "application/json")
        self.assertEqual(json.loads(req.data.decode("utf-8")),
                         {"model": "pc1/gpt-oss", "messages": MSG, "stream": False, "tools": SPECS})

    def test_no_tools_key_without_specs(self):
        o = Opener({"choices": [{"message": {"content": "x"}}]})
        rc.make_chat("m", opener=o)(MSG, [])
        body = json.loads(o.requests[0][0].data)
        self.assertNotIn("tools", body)
        self.assertEqual(o.requests[0][0].full_url, rc.BASE + "/chat/completions")
        self.assertEqual(rc.BASE, "http://127.0.0.1:11502/v1")

    def test_a_model_is_needed(self):
        for bad in ("", None, 5):
            with self.assertRaises(ValueError):
                rc.make_chat(bad)


class Answer(unittest.TestCase):
    def test_plain_answer(self):
        o = Opener({"choices": [{"message": {"role": "assistant", "content": "done", "tool_calls": []}}],
                    "usage": {"total_tokens": 12}})
        self.assertEqual(rc.make_chat("m", opener=o)(MSG, SPECS),
                         {"role": "assistant", "content": "done", "usage": {"total_tokens": 12}})

    def test_tool_calls_with_dict_arguments(self):
        call = {"id": "c1", "type": "function", "function": {"name": "read", "arguments": {"path": "a.py"}}}
        keep = {"id": "c2", "type": "function", "function": {"name": "glob", "arguments": '{"pattern": "*"}'}}
        o = Opener({"choices": [{"message": {"content": None, "tool_calls": [call, keep]}}], "usage": "n/a"})
        r = rc.make_chat("m", opener=o)(MSG, SPECS)
        self.assertEqual(r["tool_calls"][0]["function"]["arguments"], '{"path": "a.py"}')
        self.assertEqual(r["tool_calls"][1]["function"]["arguments"], '{"pattern": "*"}')
        self.assertEqual((r["role"], r["content"]), ("assistant", None))
        self.assertNotIn("usage", r)                                      # not a dict: left out


class Native(unittest.TestCase):                                     # 2026-12-30: a machine's small default context
    def test_num_ctx_goes_to_ollamas_own_api(self):
        history = MSG + [{"role": "assistant", "content": None, "tool_calls": [
            {"id": "c1", "type": "function", "function": {"name": "read", "arguments": '{"path": "a"}'}}]},
            {"role": "tool", "tool_call_id": "c1", "content": "{}"}]
        o = Opener({"message": {"role": "assistant", "content": "", "tool_calls": [
            {"function": {"name": "glob", "arguments": {"pattern": "*.md"}}}]}, "prompt_eval_count": 900,
            "eval_count": 40})
        r = rc.make_chat("qwen3.5:9b", base_url="http://127.0.0.1:11434/v1", opener=o, num_ctx=32768)(history, SPECS)
        req = o.requests[0][0]
        self.assertEqual(req.full_url, "http://127.0.0.1:11434/api/chat")
        sent = json.loads(req.data)
        self.assertEqual((sent["options"], sent["stream"], sent["tools"]), ({"num_ctx": 32768}, False, SPECS))
        self.assertEqual(sent["messages"][1]["tool_calls"][0]["function"]["arguments"], {"path": "a"})   # an object
        self.assertEqual(history[1]["tool_calls"][0]["function"]["arguments"], '{"path": "a"}')        # not changed
        self.assertEqual(r["tool_calls"], [{"id": "call_0", "type": "function",
                                            "function": {"name": "glob", "arguments": '{"pattern": "*.md"}'}}])
        self.assertEqual(r["usage"]["total_tokens"], 940)

    def test_native_errors_are_plain(self):
        err = urllib.error.HTTPError("http://h/api/chat", 400, "x", {}, io.BytesIO(
            json.dumps({"error": "the prompt is longer than the context length"}).encode()))
        with self.assertRaises(rc.ChatFailed) as e:
            rc.make_chat("m", base_url="http://h:11434/v1", opener=Opener(err), num_ctx=8192)(MSG, SPECS)
        self.assertEqual(str(e.exception), "the model server answered 400: the prompt is longer than the context length")


class Failures(unittest.TestCase):
    def http(self, code, body):
        return urllib.error.HTTPError("http://h/v1/chat/completions", code, "x", {}, io.BytesIO(body))

    def fails(self, answer, start):
        with self.assertRaises(rc.ChatFailed) as e:
            rc.make_chat("m", base_url="http://h/v1", opener=Opener(answer))(MSG, SPECS)
        self.assertTrue(str(e.exception).startswith(start), str(e.exception))
        self.assertIsInstance(e.exception, RuntimeError)
        return str(e.exception)

    def test_http_error_with_a_message(self):
        self.assertEqual(self.fails(self.http(409, json.dumps({"error": {"message": "the GPU is busy"}}).encode()),
                                    "the model server answered 409"), "the model server answered 409: the GPU is busy")

    def test_http_error_with_text(self):
        msg = self.fails(self.http(500, b"boom" * 200), "the model server answered 500: boom")
        self.assertLessEqual(len(msg), len("the model server answered 500: ") + 300)

    def test_unreachable(self):
        msg = self.fails(urllib.error.URLError("Connection refused"), "can't reach the model server at http://h/v1")
        self.assertIn("Connection refused", msg)

    def test_a_timeout_says_so(self):                                   # Claude's review, round 4
        self.assertEqual(self.fails(TimeoutError("timed out"), "the model server did not answer"),
                         "the model server did not answer within 600 s")

    def test_a_broken_tool_call_is_asked_again(self):                  # Ollama 500, seen 2026-12-30
        err = json.dumps({"error": {"message": "error parsing tool call: invalid character 'N'"}}).encode()
        good = {"choices": [{"message": {"content": "ok"}}]}

        class Flaky(Opener):
            def __call__(o, req, timeout=None):
                o.requests.append((req, timeout))
                if len(o.requests) <= o.fails:
                    raise self.http(500, err)
                return Reply(good)
        o = Flaky(None)
        o.fails = 2
        self.assertEqual(rc.make_chat("m", opener=o)(MSG, SPECS)["content"], "ok")      # 2 retries by default
        self.assertEqual(len(o.requests), 3)
        o = Flaky(None)
        o.fails = 3
        with self.assertRaises(rc.ChatFailed):
            rc.make_chat("m", opener=o)(MSG, SPECS)
        self.assertEqual(len(o.requests), 3)
        o = Opener(self.http(500, b"other trouble"))                               # other errors: no retry
        with self.assertRaises(rc.ChatFailed):
            rc.make_chat("m", opener=o)(MSG, SPECS)
        self.assertEqual(len(o.requests), 1)

    def test_unreadable_answers(self):
        for bad in (b"not json", {"choices": []}, {"choices": ["x"]}, {"choices": [{"text": "x"}]}, {"nothing": 1}, [1, 2]):
            self.fails(bad, "the model server's answer could not be read")


if __name__ == "__main__":
    unittest.main()
