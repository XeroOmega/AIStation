"""M23 step 2: one role run end to end (tests by Claude, 2026-12-30; the module is the model's)."""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from aistation import agent, runner, runner_build  # noqa: E402

ROLE = {"name": "builder", "slot": "gpu", "tools": ["read", "glob", "build"], "max_steps": 5, "max_seconds": 60,
        "max_tokens": 10000, "prompt": "You build."}
ROLE_TEXT = """---
name: builder
slot: gpu
tools: read, glob, build
max_steps: 5
---
You build.
"""


def tc(i, name, args):
    return {"id": i, "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.p = self.tmp.name
        with open(os.path.join(self.p, "a.py"), "w") as f:
            f.write("x = 1\n")
        self.builds = []

    def tearDown(self):
        self.tmp.cleanup()

    def fake_build(self, project, kind):
        self.builds.append((project, kind))
        return {"ok": True, "passed": True, "code": 0, "output": "fine"}


class Tools(Base):
    def test_allowed_tool_goes_to_runner_tools(self):
        t = agent.RoleTools(self.p, ROLE, build=self.fake_build)
        self.assertEqual(t.call("read", {"path": "a.py"}), {"ok": True, "text": "1: x = 1"})
        self.assertIs(t.log, t.tools.log)
        self.assertEqual(t.log, [{"tool": "read", "args": {"path": "a.py"}, "ok": True}])       # logged once

    def test_a_tool_the_role_lacks(self):
        t = agent.RoleTools(self.p, ROLE, build=self.fake_build)
        r = t.call("write_record", {"name": "x", "text": "y"})
        self.assertEqual(r, {"ok": False, "reason": "the role builder may not use 'write_record': it may use read, "
                                                    "glob, build"})
        self.assertEqual(t.log, [{"tool": "write_record", "args": {"name": "x", "text": "y"}, "ok": False}])
        self.assertFalse(os.path.exists(os.path.join(self.p, ".ai")))

    def test_build(self):
        t = agent.RoleTools(self.p, ROLE, build=self.fake_build)
        self.assertEqual(t.call("build", {"kind": "python-tests"})["output"], "fine")
        self.assertEqual(self.builds, [(self.p, "python-tests")])
        self.assertEqual(t.log, [{"tool": "build", "args": {"kind": "python-tests"}, "ok": True}])
        for bad in ({}, {"kind": "x", "extra": 1}, ["python-tests"]):
            r = t.call("build", bad)
            self.assertIs(r["ok"], False)
            self.assertIn("arguments", r["reason"])
            self.assertIn("python-tests", r["reason"])                  # says what it takes
        self.assertEqual(len(self.builds), 1)
        self.assertEqual(len(t.log), 4)

    def test_the_cap_counts_every_call(self):
        t = agent.RoleTools(self.p, ROLE, max_calls=2, build=self.fake_build)
        t.call("write_record", {})                       # refused, still counted
        t.call("build", {"kind": "python-tests"})
        r = t.call("read", {"path": "a.py"})
        self.assertEqual(r, {"ok": False, "reason": "step cap reached (2 tool calls)"})
        self.assertEqual(len(t.log), 3)

    def test_specs_for(self):
        names = [s["function"]["name"] for s in agent.specs_for(ROLE)]
        self.assertEqual(names, ["read", "glob", "build"])
        b = agent.specs_for(ROLE)[-1]["function"]["parameters"]
        self.assertEqual(b, {"type": "object", "properties": {"kind": {"type": "string",
                                                                      "enum": sorted(runner_build.KINDS)}},
                             "required": ["kind"]})
        no_build = dict(ROLE, tools=["grep", "read"])
        self.assertEqual([s["function"]["name"] for s in agent.specs_for(no_build)], ["read", "grep"])
        self.assertEqual(agent.specs_for(no_build)[0], runner.specs()[0])


class RunRole(Base):
    def role_file(self, text=ROLE_TEXT, name="builder.md"):
        path = os.path.join(self.p, name)
        with open(path, "w") as f:
            f.write(text)
        return path

    def test_end_to_end(self):
        seen = []

        def chat(messages, specs):
            seen.append(([m["role"] for m in messages], [s["function"]["name"] for s in specs], messages[0]))
            if len(seen) == 1:
                return {"role": "assistant", "content": None, "tool_calls": [tc("1", "read", {"path": "a.py"}),
                                                                             tc("2", "build", {"kind": "python-tests"})]}
            return {"role": "assistant", "content": "built"}
        with tempfile.TemporaryDirectory() as d:
            log = os.path.join(d, "run.jsonl")
            r = agent.run_role(self.p, self.role_file(), "TASK", chat, log_path=log, build=self.fake_build)
            with open(log) as f:
                events = [json.loads(line)["event"] for line in f]
        self.assertEqual((r["ok"], r["answer"], r["stopped"], r["steps"], r["role"], r["calls"]),
                         (True, "built", "done", 2, "builder", 2))
        self.assertEqual(seen[0][1], ["read", "glob", "build"])            # the model sees only its own tools
        self.assertEqual(seen[0][2], {"role": "system", "content": "You build."})
        self.assertEqual(seen[1][0], ["system", "user", "assistant", "tool", "tool"])
        self.assertEqual(self.builds, [(self.p, "python-tests")])
        self.assertEqual(events, ["start", "reply", "tool", "tool", "reply", "stop"])

    def test_the_roles_caps_are_used(self):
        def chat(messages, specs):
            return {"role": "assistant", "content": "w", "tool_calls": [tc("1", "glob", {"pattern": "*"})]}
        r = agent.run_role(self.p, self.role_file(), "T", chat, build=self.fake_build)
        self.assertEqual((r["ok"], r["steps"], r["stopped"]), (False, 5, "step cap reached (5 steps)"))

    def test_a_bad_role_file(self):
        r = agent.run_role(self.p, self.role_file(ROLE_TEXT.replace("slot: gpu", "slot: tpu")), "T",
                           lambda m, s: {"content": "x"})
        self.assertEqual((r["ok"], r["steps"], r["role"]), (False, 0, None))
        self.assertTrue(r["stopped"].startswith("the role could not be loaded: "))
        self.assertIn("tpu", r["stopped"])


if __name__ == "__main__":
    unittest.main()
