"""The "agent" job (M23, 2026-12-30): read-only on the project, writes come back to the asker; routed to the machine
that has the project (tests by Claude)."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from aistation import hub, jobs  # noqa: E402
from aistation.jobscripts import agent as job  # noqa: E402

CARD = "Change x = 1 to x = 2 in src/a.py."
DIFF = "--- a/src/a.py\n+++ b/src/a.py\n@@ -1 +1 @@\n-x = 1\n+x = 2\n"


def call(i, name, args):
    return {"id": i, "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}


class Check(unittest.TestCase):
    def test_good(self):
        self.assertEqual(jobs.TYPES["agent"].check({"project": "Team Project", "card": CARD})["project"],
                         "Team Project")                                    # 2026-12-30: a real project name
        for bad in (" lead", "trail ", "a/b", "..", "x\ny"):
            with self.assertRaises(ValueError):
                jobs.TYPES["agent"].check({"project": bad, "card": CARD})
        self.assertEqual(jobs.TYPES["agent"].check({"project": "my-proj", "card": CARD}),
                         {"project": "my-proj", "role": "builder", "card": CARD})
        self.assertEqual(jobs.TYPES["agent"].check({"project": "p", "role": "debugger", "card": CARD,
                                                    "model": "gpt-oss-20b-32k:latest"})["model"],
                         "gpt-oss-20b-32k:latest")

    def test_unknown_settings_are_refused(self):                      # never dropped silently
        with self.assertRaises(ValueError) as e:
            jobs.TYPES["agent"].check({"project": "p", "card": CARD, "kind": "find"})
        self.assertIn("agent jobs take no setting 'kind'", str(e.exception))

    def test_record_kind(self):
        c = jobs.TYPES["agent"].check
        self.assertEqual(c({"project": "p", "card": CARD, "record_kind": "find"})["record_kind"], "find")
        with self.assertRaises(ValueError) as e:
            c({"project": "p", "card": CARD, "record_kind": "note"})
        self.assertIn("record_kind must be log, bug or find", str(e.exception))

    def test_bad(self):
        c = jobs.TYPES["agent"].check
        for p, words in [({"project": "../etc", "card": CARD}, "not a path"),
                         ({"project": "/home/x", "card": CARD}, "not a path"),
                         ({"card": CARD}, "project must be"),
                         ({"project": "p", "card": " "}, "card must be"),
                         ({"project": "p", "card": "x" * 20001}, "card must be"),
                         ({"project": "p", "card": CARD, "role": "boss"}, "role must be one of: "),
                         ({"project": "p", "card": CARD, "model": "a b; rm"}, "model must be")]:
            with self.assertRaises(ValueError) as e:
                c(p)
            self.assertIn(words, str(e.exception), p)

    def test_only_read_only_roles(self):
        with tempfile.TemporaryDirectory() as d:
            for name, tools in (("reader", "read, grep"), ("maker", "read, build")):
                Path(d, f"{name}.md").write_text(f"---\nname: {name}\nslot: gpu\ntools: {tools}\nmax_steps: 5\n"
                                                 f"max_seconds: 60\nmax_tokens: 1000\n---\nYou read.\n")
            with mock.patch.object(jobs, "ROLES_DIR", Path(d)):
                self.assertEqual(list(jobs.agent_roles()), ["reader"])


class Build(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.out = Path(self.tmp.name) / "job" / "out"
        self.out.mkdir(parents=True)
        self.proj = Path(self.tmp.name) / "proj"
        self.proj.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def run_argv(self, argv):
        return subprocess.run(argv, capture_output=True, text=True, timeout=30)

    def test_no_such_project_fails_with_the_reason(self):
        with mock.patch("aistation.kit.projects_here", return_value=[self.proj]):
            argv = jobs._build_agent({"project": "other", "role": "builder", "card": CARD}, self.out, {})
        r = self.run_argv(argv)
        self.assertEqual(r.returncode, 2)
        self.assertIn("this machine has no project named other", r.stdout)

    def test_no_model_fails_with_the_reason(self):
        with mock.patch("aistation.kit.projects_here", return_value=[self.proj]), \
                mock.patch.object(jobs.roles, "setting", return_value=None):
            argv = jobs._build_agent({"project": "proj", "role": "builder", "card": CARD}, self.out, {})
        self.assertIn("no agent model is set on this machine", self.run_argv(argv).stdout)

    def test_the_argv(self):
        with mock.patch("aistation.kit.projects_here", return_value=[self.proj]):
            argv = jobs._build_agent({"project": "proj", "role": "builder", "card": CARD, "model": "m:1"}, self.out, {})
        self.assertEqual(argv[argv.index("--project-dir") + 1], str(self.proj))
        self.assertEqual(argv[argv.index("--model") + 1], "m:1")
        self.assertEqual(Path(argv[argv.index("--card-file") + 1]).read_text(), CARD)
        self.assertTrue(argv[argv.index("--role") + 1].endswith("kit/roles/builder.md"))
        self.assertEqual(argv[argv.index("--num-ctx") + 1], "32768")                   # the default


class Script(unittest.TestCase):
    """The job script end to end with a scripted model: the project stays untouched, the writes land in out/."""

    def test_read_only_and_flat_out(self):
        with tempfile.TemporaryDirectory() as d:
            proj = Path(d) / "proj"
            (proj / "src").mkdir(parents=True)
            (proj / "src" / "a.py").write_text("x = 1\n")
            before = sorted((str(p), p.stat().st_mtime_ns) for p in proj.rglob("*"))
            jd = Path(d) / "job"
            (jd / "out").mkdir(parents=True)
            (jd / "card.md").write_text(CARD)
            replies = iter([
                {"content": None, "tool_calls": [call("1", "propose_diff", {"text": DIFF})]},
                {"content": None, "tool_calls": [call("2", "write_record", {
                    "name": "20261230-notime_log_x-to-2.md", "text": "Changed x."})]},
                {"content": "Done: x is 2 in the diff.", "tool_calls": []}])

            def fake_make_chat(model, base_url=None, **kw):
                self.assertEqual((model, base_url, kw.get("num_ctx")), ("m:1", "http://127.0.0.1:11434/v1", 8192))
                return lambda messages, specs: dict(next(replies), usage={"total_tokens": 10})
            cwd = os.getcwd()
            os.chdir(jd)
            try:
                with mock.patch.object(job.runner_chat, "make_chat", fake_make_chat):
                    code = job.main(["--project-dir", str(proj), "--role", str(jobs.ROLES_DIR / "builder.md"),
                                     "--model", "m:1", "--card-file", str(jd / "card.md"), "--num-ctx", "8192"])
            finally:
                os.chdir(cwd)
            r = json.loads((jd / "out" / "result.json").read_text())
            self.assertEqual((code, r["ok"]), (0, True), r)
            names = sorted(p.name for p in (jd / "out").iterdir())
            self.assertEqual(names, ["proposal-builder-1.diff", "record-builder-20261230-notime_log_x-to-2.md", "report.md",
                                     "result.json", "run.jsonl"])
            self.assertEqual(r["files"], ["proposal-builder-1.diff", "record-builder-20261230-notime_log_x-to-2.md"])
            self.assertTrue(all(jobs.NAME_RE.match(n) for n in names), names)       # all come back to the asker
            self.assertEqual(sorted((str(p), p.stat().st_mtime_ns) for p in proj.rglob("*")), before)
            self.assertIn("# Run report", (jd / "out" / "report.md").read_text())


class Pair(unittest.TestCase):
    def test_check(self):
        c = jobs.TYPES["agent"].check
        r = c({"project": "p", "card": CARD, "review": "debugger", "review_model": "qwen3.5:9b"})
        self.assertEqual((r["review"], r["rounds"], r["review_model"]), ("debugger", 3, "qwen3.5:9b"))
        for p, words in [({"review": "boss"}, "review must be one of"), ({"review": "debugger", "rounds": 9}, "rounds"),
                         ({"review": "debugger", "rounds": True}, "rounds"), ({"rounds": 2}, "go with review"),
                         ({"review_model": "m"}, "go with review")]:
            with self.assertRaises(ValueError) as e:
                c(dict({"project": "p", "card": CARD}, **p))
            self.assertIn(words, str(e.exception), p)

    def test_argv(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "proj").mkdir()
            (Path(d) / "out").mkdir()
            with mock.patch("aistation.kit.projects_here", return_value=[Path(d) / "proj"]), \
                    mock.patch.object(jobs.roles, "setting", return_value=None):
                argv = jobs._build_agent({"project": "proj", "role": "builder", "card": CARD, "model": "m:1",
                                          "review": "debugger", "rounds": 2}, Path(d) / "out", {})
        self.assertEqual(argv[argv.index("--review-model") + 1], "m:1")               # same model by default
        self.assertEqual(argv[argv.index("--rounds") + 1], "2")
        self.assertTrue(argv[argv.index("--review-role") + 1].endswith("kit/roles/debugger.md"))

    def test_the_pair_end_to_end(self):
        with tempfile.TemporaryDirectory() as d:
            proj = Path(d) / "proj"
            (proj / "src").mkdir(parents=True)
            (proj / "src" / "a.py").write_text("x = 1\n")
            jd = Path(d) / "job"
            (jd / "out").mkdir(parents=True)
            (jd / "card.md").write_text(CARD)
            builder = iter([{"content": None, "tool_calls": [call("1", "propose_diff", {"text": DIFF})]},
                            {"content": "proposed", "tool_calls": []}])
            reviewer = iter([{"content": None, "tool_calls": [call("2", "read", {"path": "src/a.py"})]},
                             {"content": "- looked\nVERDICT: APPROVE", "tool_calls": []}])

            def fake_make_chat(model, base_url=None, **kw):
                it = builder if model == "b:1" else reviewer
                return lambda messages, specs: next(it)
            cwd = os.getcwd()
            os.chdir(jd)
            try:
                with mock.patch.object(job.runner_chat, "make_chat", fake_make_chat):
                    code = job.main(["--project-dir", str(proj), "--role", str(jobs.ROLES_DIR / "builder.md"),
                                     "--model", "b:1", "--card-file", str(jd / "card.md"), "--review-role",
                                     str(jobs.ROLES_DIR / "debugger.md"), "--review-model", "d:1", "--rounds", "2"])
            finally:
                os.chdir(cwd)
            names = sorted(p.name for p in (jd / "out").iterdir())
            self.assertEqual(code, 0, (jd / "out" / "result.json").read_text())
            self.assertEqual(names, ["01-builder.jsonl", "01-builder.md", "02-debugger.jsonl", "02-debugger.md",
                                     "final.diff", "proposal-builder-1.diff", "report.md", "result.json"])
            self.assertTrue(all(jobs.NAME_RE.match(n) for n in names))
            self.assertEqual((jd / "out" / "final.diff").read_text(), DIFF)
            self.assertIn("APPROVED: approved | rounds 1", (jd / "out" / "report.md").read_text())
            self.assertFalse((proj / ".ai").exists())                                    # read-only


class Route(unittest.TestCase):
    def setUp(self):
        self.n = {"name": "pc2", "host": "192.168.1.30", "mac": "aa:bb:cc:dd:ee:ff"}
        self.info = {"roles": [], "caps": {"gpu": 1, "cpu": 1}, "tools": [], "loaded": {"gpu": {}, "cpu": {}},
                     "gpu": {"used_mib": 1000, "total_mib": 12288}, "projects": ["proj"],
                     "jobs": {"types": sorted(jobs.TYPES), "busy": {}}}

    def test_only_the_machine_with_the_project(self):
        self.assertEqual(hub.judge(self.n, self.info, "agent", {"project": "proj"})[0], 0)
        self.assertEqual(hub.judge(self.n, self.info, "agent", {"project": "other"}),
                         (None, "pc2 has no project named other"))

    def test_the_survey_names_the_projects(self):                      # 2026-12-30: job_types showed nothing
        other = dict(self.n, name="pc3", host="192.168.1.31")
        infos = {"192.168.1.30": self.info, "192.168.1.31": dict(self.info, projects=["web", "game"])}

        class C:
            def __init__(s, n):
                s.n = n

            def info(s):
                return infos[s.n["host"]]
        with tempfile.TemporaryDirectory() as d:
            r = hub.Router(store=Path(d) / "hub", nodes_fn=lambda: [self.n, other], client_fn=C).survey(["agent"])
        self.assertTrue(r["agent"]["ok"])
        self.assertIn("pc2 is awake with a free GPU (its projects: proj)", r["agent"]["best"])
        self.assertIn("pc3 is awake with a free GPU (its projects: web, game)", r["agent"]["best"])
        infos["192.168.1.31"] = dict(self.info, projects=[])
        with tempfile.TemporaryDirectory() as d:
            r = hub.Router(store=Path(d) / "hub", nodes_fn=lambda: [other], client_fn=C).survey(["agent"])
        self.assertEqual(r["agent"]["why_not"], ["pc3 has no projects AIStation knows"])

    def test_asleep_by_what_it_had(self):
        self.assertEqual(hub.judge(self.n, None, "agent", {"project": "proj"}),
                         (None, "pc2 is asleep and isn't known to have the project proj"))
        self.assertEqual(hub.judge(dict(self.n, projects=["proj"]), None, "agent", {"project": "proj"})[0], 2)


if __name__ == "__main__":
    unittest.main()
