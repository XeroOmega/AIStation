import unittest


class ToolLines(unittest.TestCase):                             # 2027-01-01: collapsible tool lines
    PART = {"type": "tool", "name": "shell",
            "state": {"status": "completed", "input": {"description": "list", "command": "ls -l\nwc -l x"},
                      "content": [{"type": "text", "text": "total 0\n"}]}}

    def test_title_is_the_first_line_of_the_first_argument(self):
        from aistation import opencode_api as oc
        self.assertEqual(oc.tool_title(self.PART), "▸ shell: ls -l")
        self.assertEqual(oc.tool_title({"name": "read"}), "▸ read")
        self.assertTrue(oc.tool_title({"name": "x", "state": {"input": {"p": "a" * 150}}}).endswith("…"))

    def test_detail_holds_input_and_output_and_is_cut(self):
        from aistation import opencode_api as oc
        d = oc.tool_detail(self.PART)
        self.assertIn("command: ls -l\nwc -l x", d)
        self.assertIn("──\ntotal 0", d)
        big = {"state": {"input": {"c": "x"}, "content": [{"type": "text", "text": "y" * 9000}]}}
        self.assertIn("more characters", oc.tool_detail(big))

    def test_message_items(self):
        from aistation import opencode_api as oc
        m = {"type": "assistant", "content": [{"type": "text", "text": "hi"}, self.PART]}
        items = oc.message_items(m)
        self.assertEqual(items[0], ("ai", "hi", None))
        self.assertEqual(items[1][:2], ("tool", "▸ shell: ls -l"))
        self.assertEqual(oc.message_items({"type": "user", "text": "q"}), [("you", "q", None)])


class Results(unittest.TestCase):                               # 2027-01-01: the simple screen's session pane
    def test_the_last_text_of_each_answer(self):
        from aistation import opencode_api as oc
        msgs = [{"type": "user", "text": "q"},
                {"type": "assistant", "content": [{"type": "text", "text": "looking"}, {"type": "tool", "name": "x"},
                                                  {"type": "text", "text": "the answer"}]},
                {"type": "assistant", "content": [{"type": "tool", "name": "y"}]},
                {"type": "assistant", "content": [{"type": "text", "text": "  "}]},
                {"type": "assistant", "content": [{"type": "text", "text": "second"}]}]
        self.assertEqual(oc.results(msgs), ["the answer", "second"])
        self.assertEqual(oc.results(msgs, n=1), ["second"])
        self.assertEqual(oc.results(None), [])
        self.assertEqual(oc.results([5, {"type": "assistant"}]), [])


class AllMessages(unittest.TestCase):                           # 2027-01-01: the server pages at 200
    def test_pages_until_the_end(self):
        from aistation import opencode_api as oc
        msgs = [{"id": f"m{i}", "time": {"created": i}} for i in range(450)]
        calls = []

        class Fake(oc.OpenCode):
            def __init__(self):
                pass

            def call(self, method, path, body=None, params=None, timeout=30):
                calls.append(dict(params))
                start = int(params.get("cursor", "0"))
                newest_first = list(reversed(msgs))
                page = newest_first[start:start + params["limit"]]
                nxt = str(start + params["limit"]) if start + params["limit"] < len(msgs) else None
                return {"data": page, "cursor": {"next": nxt}}
        got = Fake().all_messages("s")
        self.assertEqual([m["id"] for m in got], [f"m{i}" for i in range(450)])
        self.assertEqual(calls[0], {"limit": 200, "order": "desc"})
        self.assertEqual(calls[1], {"cursor": "200", "limit": 200})
        self.assertEqual(len(calls), 3)
