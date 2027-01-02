"""Card 20 (mdlines): fixed tests by the lead reviewer (Claude, 2027-01-01). Do not change them."""
import unittest

from aistation import mdlines as m


def k(kind, level, marker, body):
    return {"kind": kind, "level": level, "marker": marker, "body": body}


class Classify(unittest.TestCase):
    def test_bullets_and_levels(self):
        self.assertEqual(m.classify("  - item\n"), k("bullet", 1, "- ", "item"))
        self.assertEqual(m.classify("* star"), k("bullet", 0, "* ", "star"))
        self.assertEqual(m.classify("\t+ tab\r\n"), k("bullet", 2, "+ ", "tab"))
        self.assertEqual(m.classify("     - five"), k("bullet", 2, "- ", "five"))

    def test_tasks(self):
        self.assertEqual(m.classify("- [ ] open one"), k("task", 0, "- [ ] ", "open one"))
        self.assertEqual(m.classify("  - [X] done"), k("task", 1, "- [X] ", "done"))
        self.assertEqual(m.classify("- [y] no"), k("bullet", 0, "- ", "[y] no"))

    def test_numbers(self):
        self.assertEqual(m.classify("12. twelve"), k("number", 0, "12. ", "twelve"))
        self.assertEqual(m.classify("   3) three"), k("number", 1, "3) ", "three"))
        self.assertEqual(m.classify("3.5 is a number"), k("text", 0, "", "3.5 is a number"))

    def test_quotes(self):
        self.assertEqual(m.classify("> said"), k("quote", 0, "> ", "said"))
        self.assertEqual(m.classify(">"), k("quote", 0, ">", ""))
        self.assertEqual(m.classify(">x"), k("quote", 0, ">", "x"))

    def test_rules(self):
        for r in ("---", "*****", "___\n", "  ----  "):
            self.assertEqual(m.classify(r), k("rule", 0, "", ""), r)
        self.assertEqual(m.classify("* * *")["kind"], "bullet")
        self.assertEqual(m.classify("--")["kind"], "text")
        self.assertEqual(m.classify("-*-")["kind"], "text")

    def test_rule_before_bullet(self):
        self.assertEqual(m.classify("- - -")["kind"], "bullet")
        self.assertEqual(m.classify("---")["kind"], "rule")

    def test_tables_and_text(self):
        self.assertEqual(m.classify(" | a | b | \n"), k("table", 0, "", "| a | b |"))
        self.assertEqual(m.classify("|"), k("text", 0, "", "|"))
        self.assertEqual(m.classify("    plain words\n"), k("text", 2, "", "plain words"))
        self.assertEqual(m.classify("-no space"), k("text", 0, "", "-no space"))

    def test_odd_input(self):
        self.assertEqual(m.classify(None), k("text", 0, "", ""))
        self.assertEqual(m.classify(""), k("text", 0, "", ""))


class Table(unittest.TestCase):
    def test_the_example(self):
        self.assertEqual(m.table(["| a | b |", "|---|:---:|", "| 1 | 22 |"]), [["a", "b"], ["1", "22"]])

    def test_newlines_and_empty_cells(self):
        self.assertEqual(m.table(["|x||\n", "| y | z |\n"]), [["x", ""], ["y", "z"]])

    def test_not_tables(self):
        self.assertIsNone(m.table(["| only one |"]))
        self.assertIsNone(m.table(["| a |", "not a row"]))
        self.assertIsNone(m.table("| a |\n| b |"))
        self.assertIsNone(m.table(["| a |", 5]))
        self.assertIsNone(m.table([]))

    def test_a_row_of_dashes_that_is_short_is_kept(self):
        self.assertEqual(m.table(["| a |", "| -- |"]), [["a"], ["--"]])

    def test_widths(self):
        self.assertEqual(m.widths([["a", "bbb"], ["cc"], ["d", "e", "ffff"]]), [2, 3, 4])
        self.assertEqual(m.widths([]), [])


if __name__ == "__main__":
    unittest.main()
