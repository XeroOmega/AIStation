"""M23 roles (tests by Claude, 2026-12-30; the module is the model's)."""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from aistation import runner_roles as rr  # noqa: E402

EXAMPLE = """---
name: builder
slot: gpu
tools: read, grep, glob, propose_diff, write_record
max_steps: 30
max_seconds: 900
max_tokens: 80000
---
You are the builder. Read the task card, ...
"""


def role(**head):
    """A valid role text, with header lines changed (None = left out)."""
    h = {"name": "builder", "slot": "gpu", "tools": "read, grep"}
    h.update(head)
    lines = ["---"] + [f"{k}: {v}" for k, v in h.items() if v is not None] + ["---", "Do the work."]
    return "\n".join(lines) + "\n"


class Requires(unittest.TestCase):                                  # 2026-12-30
    def test_requires(self):
        self.assertEqual(rr.parse(role(tools="read, write_record", requires="write_record"))["role"]["requires"],
                         ["write_record"])
        r = rr.parse(role(requires="write_record"))
        self.assertIs(r["ok"], False)
        self.assertIn("requires 'write_record', but 'write_record' is not one of the role's tools", r["reason"])


class Parse(unittest.TestCase):
    def test_the_example(self):
        self.assertEqual(rr.parse(EXAMPLE), {"ok": True, "role": {
            "name": "builder", "slot": "gpu", "tools": ["read", "grep", "glob", "propose_diff", "write_record"],
            "requires": [], "max_steps": 30, "max_seconds": 900, "max_tokens": 80000,
            "prompt": "You are the builder. Read the task card, ..."}})

    def test_defaults_and_blank_lines(self):
        r = rr.parse("---\nname: b\n\nslot: cpu\ntools: build\n---\nGo.\n")
        self.assertTrue(r["ok"], r)
        self.assertEqual({k: r["role"][k] for k in rr.DEFAULTS}, rr.DEFAULTS)
        self.assertEqual((r["role"]["slot"], r["role"]["tools"]), ("cpu", ["build"]))

    def refused(self, text, *words):
        r = rr.parse(text)
        self.assertIs(r["ok"], False, r)
        for w in words:
            self.assertIn(w, r["reason"])
        self.assertGreaterEqual(len(r["reason"].split()), 4, r["reason"])
        return r["reason"]

    def test_no_header(self):
        self.refused("name: builder\nDo it.\n", "header")
        self.refused("---\nname: builder\nslot: gpu\n", "header")          # never closed

    def test_bad_header_lines(self):
        self.refused(role(name=None).replace("---\n", "---\nnonsense line\n", 1), "nonsense line")
        self.refused(role(colour="red"), "colour", "max_tokens")             # names the key, lists the allowed

    def test_name_is_required_and_checked(self):
        self.refused(role(name=None), "name")
        self.refused(role(name="Bad Name"), "Bad Name")

    def test_slot_is_required_and_checked(self):
        self.refused(role(slot=None), "slot")
        self.refused(role(slot="tpu"), "tpu", "gpu", "cpu")

    def test_tools(self):
        self.refused(role(tools="read, shell"), "shell", "propose_diff")      # names it, lists the allowed ones
        self.refused(role(tools="read, read"), "read")
        self.refused(role(tools=""), "tool")
        self.refused(role(tools=None), "tool")

    def test_caps(self):
        self.refused(role(max_steps="0"), "max_steps", "0")
        self.refused(role(max_seconds="ten"), "max_seconds", "ten")
        self.refused(role(max_steps="201"), "201", "200")
        self.refused(role(max_seconds="21601"), "21601", "21600")
        self.refused(role(max_tokens="1000001"), "1000001", "1000000")
        self.assertEqual(rr.parse(role(max_steps="200"))["role"]["max_steps"], 200)   # the limit itself is fine

    def test_empty_prompt(self):
        self.assertIn("the role has no instructions", self.refused("---\nname: b\nslot: gpu\ntools: read\n---\n \n"))


class Load(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def put(self, name, text):
        p = os.path.join(self.d, name)
        with open(p, "w", encoding="utf-8") as f:
            f.write(text)
        return p

    def test_load(self):
        self.assertEqual(rr.load(self.put("builder.md", EXAMPLE))["role"]["name"], "builder")

    def test_the_name_must_match_the_file(self):
        r = rr.load(self.put("fixer.md", EXAMPLE))
        self.assertIs(r["ok"], False)
        self.assertIn("builder", r["reason"])
        self.assertIn("fixer", r["reason"])

    def test_missing_file(self):
        p = os.path.join(self.d, "nope.md")
        r = rr.load(p)
        self.assertEqual(r, {"ok": False, "reason": f"{p} was not found"})

    def test_load_all(self):
        self.put("builder.md", EXAMPLE)
        self.put("checker.md", role(name="checker"))
        self.put("bad.md", role(name="bad", slot="tpu"))
        self.put("notes.txt", "not a role")
        r = rr.load_all(self.d)
        self.assertIs(r["ok"], True)
        self.assertEqual(sorted(r["roles"]), ["builder", "checker"])
        self.assertEqual(list(r["errors"]), ["bad.md"])
        self.assertIn("tpu", r["errors"]["bad.md"])

    def test_load_all_missing_folder(self):
        r = rr.load_all(os.path.join(self.d, "none"))
        self.assertIs(r["ok"], False)
        self.assertIn("none", r["reason"])


if __name__ == "__main__":
    unittest.main()
