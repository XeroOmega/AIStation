"""Card 17 (mdview): fixed tests by the lead reviewer (Claude, 2026-12-31). Do not change them."""
import unittest

from aistation import mdview as m


class Plain(unittest.TestCase):
    def test_plain_text(self):
        self.assertEqual(m.spans("hello\n"), [("hello\n", [])])
        self.assertEqual(m.spans("one\ntwo"), [("one\ntwo", [])])

    def test_empty_and_odd_input(self):
        self.assertEqual(m.spans(""), [])
        for bad in (None, 5, b"x", ["a"]):
            self.assertEqual(m.spans(bad), [], bad)

    def test_lists_tables_and_stars_stay_plain(self):
        for t in ("- one\n1. two\n", "| a | b |\n|---|---|\n", "2 * 3 * 4\n", "snake_case_name\n"):
            self.assertEqual(m.spans(t), [(t, [])], t)


class Fences(unittest.TestCase):
    def test_a_block_with_a_language(self):
        self.assertEqual(m.spans("a\n```sh\nls -l\n```\nb\n"),
                         [("a\n", []), ("sh\n", ["codelang"]), ("ls -l\n", ["code"]), ("b\n", [])])

    def test_a_block_without_a_language(self):
        self.assertEqual(m.spans("```\nx = 1\ny = 2\n```\n"), [("x = 1\ny = 2\n", ["code"])])

    def test_nothing_is_parsed_inside(self):
        self.assertEqual(m.spans("```\n# not a heading\n**x** `y`\n```\n"),
                         [("# not a heading\n**x** `y`\n", ["code"])])

    def test_an_empty_block(self):
        self.assertEqual(m.spans("```py\n```\nafter\n"), [("py\n", ["codelang"]), ("after\n", [])])

    def test_the_closing_fence_without_a_newline(self):
        self.assertEqual(m.spans("```\nx\n```"), [("x\n", ["code"])])

    def test_an_unclosed_block_is_plain(self):
        self.assertEqual(m.spans("```py\nx = 1\n"), [("```py\nx = 1\n", [])])
        self.assertEqual(m.spans("before\n```\n**b**\n"), [("before\n```\n**b**\n", [])])

    def test_an_unclosed_block_keeps_what_came_before(self):       # Claude's review, 2027-01-01
        self.assertEqual(m.spans("**a**\n```\nx\n"), [("a", ["bold"]), ("\n```\nx\n", [])])

    def test_two_blocks(self):
        self.assertEqual(m.spans("```\na\n```\nmid\n```js\nb\n```\n"),
                         [("a\n", ["code"]), ("mid\n", []), ("js\n", ["codelang"]), ("b\n", ["code"])])


class Headings(unittest.TestCase):
    def test_levels(self):
        self.assertEqual(m.spans("# Title\n## Sub\n### Third\ntext\n"),
                         [("Title\n", ["h1"]), ("Sub\n", ["h2"]), ("Third\n", ["h3"]), ("text\n", [])])

    def test_four_hashes_and_no_space_are_plain(self):
        self.assertEqual(m.spans("#### four\n#tag\n"), [("#### four\n#tag\n", [])])

    def test_a_heading_is_not_inline_parsed_and_may_end_the_text(self):
        self.assertEqual(m.spans("## **Now** `x`"), [("**Now** `x`", ["h2"])])


class Inline(unittest.TestCase):
    def test_every_kind(self):
        self.assertEqual(m.spans("run `ls` now **bold** and *it* [site](http://x.y)\n"),
                         [("run ", []), ("ls", ["icode"]), (" now ", []), ("bold", ["bold"]), (" and ", []),
                          ("it", ["italic"]), (" ", []), ("site", ["link"]), ("\n", [])])

    def test_the_example(self):
        self.assertEqual(m.spans("run `ls` now\n"), [("run ", []), ("ls", ["icode"]), (" now\n", [])])

    def test_no_newline_at_the_end(self):
        self.assertEqual(m.spans("x `y`"), [("x ", []), ("y", ["icode"])])

    def test_unclosed_markers_stay(self):
        for t in ("a **b\n", "a `b\n", "a [b](\n", "*\n"):
            self.assertEqual(m.spans(t), [(t, [])], t)

    def test_not_nested(self):
        self.assertEqual(m.spans("**a `b` c**\n"), [("a `b` c", ["bold"]), ("\n", [])])
        self.assertEqual(m.spans("`**x**`\n"), [("**x**", ["icode"]), ("\n", [])])

    def test_equal_tags_merge_across_lines(self):
        self.assertEqual(m.spans("`a`\n`b`\n"), [("a", ["icode"]), ("\n", []), ("b", ["icode"]), ("\n", [])])
        self.assertEqual(m.spans("**a****b**\n"), [("ab", ["bold"]), ("\n", [])])


class Whole(unittest.TestCase):
    def test_a_real_reply(self):                       # from the session view screenshots, 2026-12-30
        t = ("The release:\n```sh\ncd ~/dev/AIStation && git push\n```\n**Stop:** `touch STOP`\n")
        r = m.spans(t)
        self.assertFalse(any("```" in p for p, _ in r), r)
        self.assertFalse(any("**" in p for p, _ in r), r)
        self.assertEqual(r, [("The release:\n", []), ("sh\n", ["codelang"]),
                             ("cd ~/dev/AIStation && git push\n", ["code"]), ("Stop:", ["bold"]), (" ", []),
                             ("touch STOP", ["icode"]), ("\n", [])])

    def test_no_empty_pieces_and_no_equal_neighbours(self):
        for t in ("a\n\n\nb", "```\n\n```\n", "# h\n\n", "`x``y`", "**a** **b**"):
            r = m.spans(t)
            self.assertTrue(all(p for p, _ in r), (t, r))
            self.assertTrue(all(r[i][1] != r[i + 1][1] for i in range(len(r) - 1)), (t, r))


if __name__ == "__main__":
    unittest.main()
