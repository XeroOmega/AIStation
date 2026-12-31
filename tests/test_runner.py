"""M23 step 2: the agent loop (tests by Claude, 2026-12-30; the module is the model's)."""
import copy
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from aistation import runner, runner_tools  # noqa: E402


def tc(i, name, args):
    return {"id": i, "type": "function", "function": {"name": name, "arguments": args}}


class FakeTools:
    def __init__(self, result=None):
        self.log, self.calls = [], []
        self.result = result

    def call(self, name, args):
        self.calls.append((name, args))
        r = self.result or {"ok": True, "text": f"{name} result"}
        self.log.append({"tool": name, "args": args, "ok": r["ok"]})
        return r


class Chat:
    """Answers with the given replies in turn (the last one again when they run out); keeps what it was sent."""
    def __init__(self, *replies, each=None):
        self.replies, self.each, self.seen, self.specs = list(replies), each, [], []

    def __call__(self, messages, tool_specs):
        self.seen.append(copy.deepcopy(messages))
        self.specs.append(tool_specs)
        if self.each:
            self.each()
        return copy.deepcopy(self.replies[min(len(self.seen), len(self.replies)) - 1])


def say(text, *calls, tokens=None):
    m = {"role": "assistant", "content": text}
    if calls:
        m["tool_calls"] = list(calls)
    if tokens is not None:
        m["usage"] = {"total_tokens": tokens}
    return m


class Loop(unittest.TestCase):
    def test_a_tool_call_then_the_answer(self):
        chat, tools = Chat(say(None, tc("c1", "read", '{"path": "a.py"}'), tokens=10), say("done text")), FakeTools()
        r = runner.run(chat, tools, "SYS", "TASK")
        self.assertEqual((r["ok"], r["answer"], r["stopped"], r["steps"]), (True, "done text", "done", 2))
        self.assertEqual(chat.seen[0], [{"role": "system", "content": "SYS"}, {"role": "user", "content": "TASK"}])
        second = chat.seen[1]
        self.assertEqual(second[2], {"role": "assistant", "content": None,
                                     "tool_calls": [tc("c1", "read", '{"path": "a.py"}')]})   # no "usage" in it
        self.assertEqual(second[3]["role"], "tool")
        self.assertEqual(second[3]["tool_call_id"], "c1")
        self.assertEqual(json.loads(second[3]["content"]), {"ok": True, "text": "read result"})
        self.assertEqual(tools.calls, [("read", {"path": "a.py"})])
        self.assertEqual(r["tokens"], 10)
        self.assertIsInstance(r["seconds"], float)

    def test_the_tool_specs_go_with_every_call(self):
        chat = Chat(say(None, tc("c1", "glob", '{"pattern": "*"}')), say("ok"))
        runner.run(chat, FakeTools(), "S", "T")
        self.assertEqual(chat.specs, [runner.specs(), runner.specs()])

    def test_two_calls_run_in_order(self):
        chat = Chat(say(None, tc("a", "grep", '{"pattern": "x"}'), tc("b", "glob", '{"pattern": "*.py"}')), say("ok"))
        tools = FakeTools()
        runner.run(chat, tools, "S", "T")
        self.assertEqual(tools.calls, [("grep", {"pattern": "x"}), ("glob", {"pattern": "*.py"})])
        self.assertEqual([m["tool_call_id"] for m in chat.seen[1] if m["role"] == "tool"], ["a", "b"])

    def test_no_content_and_no_tool_calls_key(self):
        r = runner.run(Chat({"role": "assistant", "content": None}), FakeTools(), "S", "T")
        self.assertEqual((r["ok"], r["answer"], r["stopped"], r["steps"]), (True, "", "done", 1))

    def test_bad_arguments_never_reach_the_tools(self):
        for bad in ("{not json", "[1, 2]", "3"):
            chat, tools = Chat(say(None, tc("c1", "read", bad)), say("ok")), FakeTools()
            runner.run(chat, tools, "S", "T")
            self.assertEqual(tools.calls, [], bad)
            res = json.loads(chat.seen[1][3]["content"])
            self.assertIs(res["ok"], False)
            self.assertIn("read", res["reason"])
            self.assertIn("not a JSON object", res["reason"])

    def test_with_the_real_tools(self):
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "a.py"), "w") as f:
                f.write("x = 1\n")
            chat = Chat(say(None, tc("c1", "read", '{"path": "a.py"}')), say("ok"))
            runner.run(chat, runner_tools.Tools(d, "builder"), "S", "T")
            self.assertEqual(json.loads(chat.seen[1][3]["content"]), {"ok": True, "text": "1: x = 1"})


class EmptyEnd(unittest.TestCase):                                  # 2026-12-30: the debugger's empty last reply
    def test_an_empty_end_after_tools_is_asked_once(self):
        chat = Chat(say(None, tc("c1", "read", '{"path": "a"}')), say(""), say("VERDICT: APPROVE"))
        r = runner.run(chat, FakeTools(), "S", "T")
        self.assertEqual((r["ok"], r["answer"], r["steps"]), (True, "VERDICT: APPROVE", 3))
        self.assertEqual(chat.seen[2][-1], {"role": "user", "content": runner.EMPTY_NUDGE})

    def test_only_once_and_not_without_tools(self):
        chat = Chat(say(None, tc("c1", "read", '{"path": "a"}')), say(""), say(" "))
        r = runner.run(chat, FakeTools(), "S", "T")
        self.assertEqual((r["ok"], r["answer"], r["steps"]), (True, " ", 3))
        chat = Chat(say(""))
        self.assertEqual(runner.run(chat, FakeTools(), "S", "T")["steps"], 1)


class Requires(unittest.TestCase):                                  # 2026-12-30: the job's builder skipped its record
    def test_asked_once_when_a_required_tool_is_missing(self):
        chat = Chat(say("answer"), say(None, tc("c1", "write_record", '{"name": "n", "text": "t"}')), say("answer 2"))
        r = runner.run(chat, FakeTools(), "S", "T", requires=["write_record"])
        self.assertEqual((r["ok"], r["answer"], r["steps"]), (True, "answer 2", 3))
        self.assertIn("write_record", chat.seen[1][-1]["content"])

    def test_a_refused_call_doesnt_count_and_it_asks_only_once(self):
        chat = Chat(say(None, tc("c1", "write_record", '{}')), say("answer"), say("still no record"))
        r = runner.run(chat, FakeTools({"ok": False, "reason": "bad name"}), "S", "T", requires=["write_record"])
        self.assertEqual((r["ok"], r["answer"], r["steps"]), (True, "still no record", 3))

    def test_done_at_once_when_it_was_used(self):
        chat = Chat(say(None, tc("c1", "write_record", '{}')), say("answer"))
        self.assertEqual(runner.run(chat, FakeTools(), "S", "T", requires=["write_record"])["steps"], 2)


class Caps(unittest.TestCase):
    def test_step_cap(self):
        chat = Chat(say("working", tc("c", "glob", '{"pattern": "*"}')))
        r = runner.run(chat, FakeTools(), "S", "T", max_steps=3)
        self.assertEqual((r["ok"], r["steps"], r["stopped"], r["answer"]),
                         (False, 3, "step cap reached (3 steps)", "working"))
        self.assertEqual(len(chat.seen), 3)

    def test_time_cap(self):
        now = [0.0]
        chat = Chat(say("w", tc("c", "glob", '{"pattern": "*"}')), each=lambda: now.__setitem__(0, now[0] + 100))
        r = runner.run(chat, FakeTools(), "S", "T", max_seconds=250, clock=lambda: now[0])
        self.assertEqual((r["ok"], r["steps"], r["stopped"]), (False, 3, "time cap reached (250 s)"))

    def test_token_cap(self):
        chat = Chat(say("w", tc("c", "glob", '{"pattern": "*"}'), tokens=400))
        r = runner.run(chat, FakeTools(), "S", "T", max_tokens=1000)
        self.assertEqual((r["ok"], r["steps"], r["tokens"], r["stopped"]),
                         (False, 3, 1200, "token cap reached (1000 tokens)"))

    def test_the_model_failing(self):
        def chat(messages, specs):
            raise RuntimeError("boom")
        r = runner.run(chat, FakeTools(), "S", "T")
        self.assertEqual((r["ok"], r["stopped"], r["answer"]), (False, "the model call failed: boom", ""))


class ReviewFindings(unittest.TestCase):                                        # Claude's review, round 3
    def test_only_new_tokens_count(self):                              # 2026-12-31: the history is cached
        def grow(n):
            m = say("w", tc(f"c{n}", "glob", '{"pattern": "*"}'))
            m["usage"] = {"prompt_tokens": 10000 + 500 * n, "completion_tokens": 100, "total_tokens": 0}
            return m
        r = runner.run(Chat(*[grow(n) for n in range(5)], say("done")), FakeTools(), "S", "T", max_tokens=20000)
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["tokens"], 10000 + 4 * 500 + 5 * 100)

    def test_a_finished_answer_over_the_token_cap_is_kept(self):
        r = runner.run(Chat(say("all done", tokens=5000)), FakeTools(), "S", "T", max_tokens=1000)
        self.assertEqual((r["ok"], r["answer"], r["stopped"], r["tokens"]), (True, "all done", "done", 5000))

    def test_null_tool_calls_and_usage(self):
        r = runner.run(Chat({"role": "assistant", "content": "hi", "tool_calls": None, "usage": None}), FakeTools(),
                       "S", "T")
        self.assertEqual((r["ok"], r["answer"]), (True, "hi"))

    def test_a_broken_tool_call_is_refused_not_a_crash(self):
        chat, tools = Chat(say(None, {"id": "x"}), say("ok")), FakeTools()
        r = runner.run(chat, tools, "S", "T")
        self.assertEqual((r["ok"], tools.calls), (True, []))
        self.assertIs(json.loads(chat.seen[1][3]["content"])["ok"], False)

    def test_the_log_uses_the_runs_clock_and_this_calls_args(self):
        now = [1000.0]
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "run.jsonl")
            chat = Chat(say(None, tc("a", "glob", '{"pattern": "*"}'), tc("b", "read", "{bad")), say("ok"),
                        each=lambda: now.__setitem__(0, now[0] + 2))
            runner.run(chat, FakeTools(), "S", "T", log_path=path, clock=lambda: now[0])
            with open(path, encoding="utf-8") as f:
                ev = [json.loads(line) for line in f]
        self.assertEqual([e["t"] for e in ev], [0.0, 2.0, 2.0, 2.0, 4.0, 4.0])
        self.assertEqual([e["args"] for e in ev if e["event"] == "tool"], [{"pattern": "*"}, "{bad"])


class StepLog(unittest.TestCase):
    def test_one_json_line_per_event(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "run.jsonl")
            chat = Chat(say("look", tc("c1", "read", '{"path": "x"}')), say("bye"))
            runner.run(chat, FakeTools({"ok": False, "reason": "nope"}), "S", "THE TASK", log_path=path)
            with open(path, encoding="utf-8") as f:
                lines = [json.loads(line) for line in f]
        self.assertTrue(all("t" in e for e in lines))
        self.assertEqual([e["event"] for e in lines], ["start", "reply", "tool", "reply", "stop"])
        self.assertEqual(lines[0]["task"], "THE TASK")
        self.assertEqual((lines[1]["step"], lines[1]["content"], lines[1]["tool_calls"]), (1, "look", ["read"]))
        self.assertEqual((lines[2]["name"], lines[2]["args"], lines[2]["ok"], lines[2]["reason"]),
                         ("read", {"path": "x"}, False, "nope"))
        self.assertEqual((lines[3]["step"], lines[3]["tool_calls"]), (2, []))
        self.assertEqual((lines[4]["stopped"], lines[4]["ok"]), ("done", True))

    def test_a_good_tool_line_has_no_reason(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "run.jsonl")
            runner.run(Chat(say(None, tc("c1", "glob", '{"pattern": "*"}')), say("ok")), FakeTools(), "S", "T",
                       log_path=path)
            with open(path, encoding="utf-8") as f:
                tool = [e for e in map(json.loads, f) if e.get("event") == "tool"][0]
        self.assertNotIn("reason", tool)
        self.assertIs(tool["ok"], True)


class Specs(unittest.TestCase):
    def test_the_five_tools(self):
        s = runner.specs()
        self.assertEqual([x["function"]["name"] for x in s], ["read", "grep", "glob", "write_record", "propose_diff"])
        want = {"read": (["path"], {"path", "start", "end"}), "grep": (["pattern"], {"pattern", "path"}),
                "glob": (["pattern"], {"pattern"}), "write_record": (["name", "text"], {"name", "text"}),
                "propose_diff": (["text"], {"text"})}
        for x in s:
            f = x["function"]
            self.assertEqual(x["type"], "function")
            self.assertTrue(f["description"])
            self.assertEqual(f["parameters"]["type"], "object")
            req, props = want[f["name"]]
            self.assertEqual(sorted(f["parameters"]["required"]), sorted(req))
            self.assertEqual(set(f["parameters"]["properties"]), props)
        self.assertEqual(next(x for x in s if x["function"]["name"] == "read")["function"]["parameters"]
                         ["properties"]["start"]["type"], "integer")


if __name__ == "__main__":
    unittest.main()
