"""The OpenCode client against a fake opencode-cli; the event parser and the feed wording."""
import json
import os
import pathlib
import stat
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from aistation import opencode_api as oc  # noqa: E402

HERE = pathlib.Path(__file__).resolve().parent
SID = "ses_abc"


class Client(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = pathlib.Path(self.tmp.name)
        self.state = d / "state.json"
        self.cli = d / "opencode-cli"
        self.cli.write_text(f"#!/bin/sh\nexec {sys.executable} {HERE / 'fake_opencode_cli.py'} \"$@\"\n")
        self.cli.chmod(self.cli.stat().st_mode | stat.S_IEXEC)
        os.environ["FAKE_OC_STATE"] = str(self.state)
        self.write({"replies": {
            "GET /api/info": {"version": "2.6.6", "hostname": "pc1"},
            "GET /api/session": {"data": [{"id": SID, "title": "AIStation"}]},
            "GET /api/session/active": {"data": {SID: {"busy": True}}},
            f"GET /api/session/{SID}/message": {"data": [
                {"type": "assistant", "content": [{"type": "text", "text": "second"}]},
                {"type": "user", "text": "first"}]},
            f"GET /api/session/{SID}/permission": {"data": [{"id": "per_1", "sessionID": SID, "action": "bash",
                                                             "resources": ["ls"]}]},
            f"GET /api/session/{SID}/form": {"data": [{"id": "frm_1", "sessionID": SID, "title": "Pick",
                                                       "fields": []}]},
            f"POST /api/session/{SID}/prompt": {"data": {"id": "msg_1"}},
            f"POST /api/session/{SID}/permission/per_1/reply": None,
            f"POST /api/session/{SID}/form/frm_1/reply": None,
            f"POST /api/session/{SID}/interrupt": None}})
        self.c = oc.OpenCode(cli=str(self.cli))

    def tearDown(self):
        os.environ.pop("FAKE_OC_STATE", None)
        self.tmp.cleanup()

    def write(self, st):
        self.state.write_text(json.dumps(st))

    def calls(self):
        return json.loads(self.state.read_text())["calls"]

    def test_reads(self):
        self.assertEqual(self.c.info()["hostname"], "pc1")
        self.assertEqual(self.c.sessions()[0]["id"], SID)
        self.assertEqual(self.calls()[-1][2], {"limit": "40", "order": "desc"})
        self.assertEqual(self.c.active(), {SID})
        self.assertEqual([m.get("text") or m["content"][0]["text"] for m in self.c.messages(SID)],
                         ["first", "second"])                         # oldest first
        self.assertEqual(self.c.pending(SID)[0]["action"], "bash")
        self.assertEqual(self.c.forms(SID)[0]["id"], "frm_1")

    def test_options_go_in_the_url(self):
        self.c.sessions()
        self.assertEqual(self.calls()[-1][1], "/api/session")            # the fake split the query off
        self.assertEqual(self.calls()[-1][2], {"limit": "40", "order": "desc"})

    def test_order_is_right_whatever_the_server_does(self):
        # The real server ignored limit / order: 50 messages back, oldest first.
        st = json.loads(self.state.read_text())
        st["replies"][f"GET /api/session/{SID}/message"] = {"data": [
            {"type": "user", "text": f"m{i}", "time": {"created": 1000 + i}} for i in range(50)]}
        st["replies"]["GET /api/session"] = {"data": [
            {"id": f"ses_{i}", "time": {"created": i, "updated": 100 + i}} for i in range(50)]}
        self.write(st)
        msgs = self.c.messages(SID, limit=10)
        self.assertEqual([m["text"] for m in msgs], [f"m{i}" for i in range(40, 50)])   # newest 10, in order
        ss = self.c.sessions(limit=5)
        self.assertEqual([s["id"] for s in ss], ["ses_49", "ses_48", "ses_47", "ses_46", "ses_45"])

    def test_writes_send_the_right_bodies(self):
        self.c.prompt(SID, "hello there")
        self.c.reply_permission(SID, "per_1", "once")
        self.c.reply_permission(SID, "per_1", "reject", "not that")
        self.c.reply_form(SID, "frm_1", {"choice": "a"})
        self.c.interrupt(SID)
        c = self.calls()
        self.assertEqual(c[0][:2], ["POST", f"/api/session/{SID}/prompt"])
        self.assertEqual(c[0][3], {"text": "hello there"})
        self.assertEqual(c[1][3], {"decision": "once"})
        self.assertEqual(c[2][3], {"decision": "reject", "message": "not that"})
        self.assertEqual(c[3][3], {"answer": {"choice": "a"}})
        self.assertEqual(c[4][:2], ["POST", f"/api/session/{SID}/interrupt"])

    def test_attachments(self):
        d = pathlib.Path(self.tmp.name)
        note = d / "note.txt"
        note.write_text("hi")
        self.c.prompt(SID, "look", [str(note), str(d)])                  # this machine: file: URLs, a folder too
        self.assertEqual(self.calls()[0][3], {"text": "look", "files": [
            {"uri": note.resolve().as_uri(), "name": "note.txt"}, {"uri": d.resolve().as_uri(), "name": d.name}]})
        a = oc.attachment(note, inline=True)                                # a LAN peer: inline data: URL
        self.assertEqual(a, {"uri": "data:text/plain;base64,aGk=", "name": "note.txt"})
        with self.assertRaisesRegex(oc.OpenCodeError, "can't see our folders"):
            oc.attachment(d, inline=True)
        with self.assertRaisesRegex(oc.OpenCodeError, "not a file"):
            oc.attachment(d / "gone.txt")
        big = d / "big.bin"
        with open(big, "wb") as f:
            f.truncate(oc.MAX_FILE + 1)                                     # sparse: no 20 MB written
        with self.assertRaisesRegex(oc.OpenCodeError, "at most 20 MB"):
            oc.attachment(big)

    def test_bad_input_is_refused_before_calling(self):
        with self.assertRaises(oc.OpenCodeError):
            self.c.prompt(SID, "   ")
        with self.assertRaises(oc.OpenCodeError):
            self.c.reply_permission(SID, "per_1", "yes please")
        self.assertNotIn("calls", json.loads(self.state.read_text()))

    def test_errors_carry_the_cli_message(self):
        st = json.loads(self.state.read_text())
        st["login_fails"] = True
        self.write(st)
        with self.assertRaisesRegex(oc.OpenCodeError, "401 Unauthorized"):
            self.c.info()

    def test_event_stream(self):
        st = json.loads(self.state.read_text())
        st["events"] = [{"type": "session.text.delta", "data": {"sessionID": SID, "delta": "Hi"}},
                        {"type": "permission.asked", "data": {"sessionID": SID, "action": "edit",
                                                              "resources": ["a.py"]}}]
        self.write(st)
        got, ended = [], threading.Event()
        self.c.events(got.append, lambda why: ended.set())
        self.assertTrue(ended.wait(10))
        self.assertEqual([e["type"] for e in got], ["session.text.delta", "permission.asked"])

    def test_missing_cli_is_a_clear_error(self):
        old = os.environ.get("PATH")
        os.environ["AISTATION_OPENCODE_CLI"] = "/nonexistent"
        try:
            real = oc.CLI_GLOBS
            oc.CLI_GLOBS = []
            os.environ["PATH"] = "/nonexistent"
            with self.assertRaisesRegex(oc.OpenCodeError, "opencode-cli not found"):
                oc.OpenCode()
        finally:
            oc.CLI_GLOBS = real
            os.environ["PATH"] = old
            os.environ.pop("AISTATION_OPENCODE_CLI")


class Peer(unittest.TestCase):
    def test_ssh_options_come_before_the_target_and_args_are_quoted(self):
        c = oc.OpenCode(cli="/home/alex/.local/share/x/opencode-cli", via=("alex", "192.168.1.30"))
        argv = c._argv(["api", "post", "/api/session/s/prompt", "--data", '{"text": "it\'s $(rm -rf ~)"}'])
        i = argv.index("--")
        self.assertIn("BatchMode=yes", argv[:i])
        self.assertEqual(argv[i + 1], "alex@192.168.1.30")
        remote = argv[-1]
        self.assertIn("'{\"text\": \"it'\"'\"'s $(rm -rf ~)\"}'", remote)     # one quoted word: never run
        with self.assertRaisesRegex(RuntimeError, "not a private LAN address"):
            oc.OpenCode(cli="x", via=("alex", "8.8.8.8"))


class Parsing(unittest.TestCase):
    def test_sse_and_json_lines(self):
        ev = {"type": "session.idle", "data": {"sessionID": SID}}
        sse = ["id: 1\n", "event: message\n", f"data: {json.dumps(ev)}\n", "\n", ": keepalive\n"]
        self.assertEqual(list(oc.parse_sse(sse)), [ev])
        self.assertEqual(list(oc.parse_sse([json.dumps(ev) + "\n"])), [ev])
        wrapped = {"id": "1", "event": "message", "data": json.dumps(ev)}
        self.assertEqual(list(oc.parse_sse([json.dumps(wrapped) + "\n"])), [ev])
        multi = ["data: {\"type\": \"session.idle\",\n", "data:  \"data\": {}}\n", "\n"]
        self.assertEqual(list(oc.parse_sse(multi)), [{"type": "session.idle", "data": {}}])
        self.assertEqual(list(oc.parse_sse(["data: not json\n", "\n", "garbage\n"])), [])

    def test_describe(self):
        d = oc.describe
        self.assertEqual(d({"type": "session.text.delta", "data": {"sessionID": SID, "delta": "x"}}),
                         (SID, "delta", "x"))
        self.assertEqual(d({"type": "session.tool.input.started", "data": {"sessionID": SID, "name": "read"}}),
                         (SID, "line", "▸ read"))
        self.assertEqual(d({"type": "permission.asked", "data": {"sessionID": SID, "action": "bash",
                                                                  "resources": ["ls -la"]}}),
                         (SID, "ask", "needs approval: bash ls -la"))
        self.assertEqual(d({"type": "form.created", "data": {"form": {"sessionID": SID, "title": "Pick one"}}}),
                         (SID, "ask", "asks: Pick one"))
        self.assertIsNone(d({"type": "models-dev.refreshed", "data": {}}))

    def test_form_answer(self):
        fields = [{"key": "name", "type": "string", "title": "Name", "required": True, "maxLength": 5},
                  {"key": "n", "type": "integer", "title": "Count", "minimum": 1, "maximum": 3},
                  {"key": "ok", "type": "boolean"},
                  {"key": "pick", "type": "multiselect", "maxItems": 1},
                  {"key": "secret", "type": "string", "hidden": True, "required": True},
                  {"key": "web", "type": "external", "url": "https://x"}]
        self.assertEqual(oc.form_answer(fields, {"name": "Sam", "n": "2", "ok": False, "pick": ["a"]}),
                         ({"name": "Sam", "n": 2, "ok": False, "pick": ["a"]}, []))
        ans, probs = oc.form_answer(fields, {"name": "", "n": "9", "pick": ["a", "b"]})
        self.assertEqual(ans, {})
        self.assertEqual(len(probs), 3)                       # name required, count range, too many picks
        self.assertEqual(oc.form_answer(fields, {"name": "toolong", "n": "x"})[1],
                         ["Name is too long (max 5)", "Count must be a whole number"])

    def test_message_lines(self):
        self.assertEqual(oc.message_lines({"type": "user", "text": "hi"}), [("you", "hi")])
        self.assertEqual(oc.message_lines({"type": "assistant", "content": [
            {"type": "reasoning", "text": "hmm"}, {"type": "text", "text": "ok"}, {"type": "tool", "name": "bash"}]}),
            [("ai", "ok"), ("tool", "▸ bash")])
        self.assertEqual(oc.message_lines({"type": "idle"}), [])


if __name__ == "__main__":
    unittest.main()
