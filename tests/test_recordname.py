"""Card 19 (recordname): fixed tests by the lead reviewer (Claude, 2027-01-01). Do not change them."""
import unittest

from aistation import recordname as r


class Fix(unittest.TestCase):
    def test_a_right_name_is_unchanged(self):
        self.assertEqual(r.fix("20261231-0900_find_project-purpose.md"),
                         {"name": "20261231-0900_find_project-purpose.md", "changed": [], "reason": ""})
        self.assertEqual(r.fix("  20261231-notime_bug_x2.md  ")["name"], "20261231-notime_bug_x2.md")

    def test_the_real_misses(self):                           # 2026-12-31
        self.assertEqual(r.fix("20261231-log_todo-count.md"),
                         {"name": "20261231-notime_log_todo-count.md", "changed": ["added the time 'notime'"],
                          "reason": ""})
        self.assertEqual(r.fix("20261231-notime_log_find_first_two_entries.md", kind="find"),
                         {"name": "20261231-notime_find_find-first-two-entries.md",
                          "changed": ["the kind is find, not log", "the title may only have a-z, 0-9 and '-'"],
                          "reason": ""})
        self.assertEqual(r.fix("20261231-log_countTODO.md")["name"], "20261231-notime_log_counttodo.md")

    def test_no_kind(self):
        self.assertEqual(r.fix("20261231-1200_open-items.md"),
                         {"name": "20261231-1200_log_open-items.md", "changed": ["added the kind 'log'"], "reason": ""})
        self.assertEqual(r.fix("20261231-1200_open-items.md", kind="bug")["name"], "20261231-1200_bug_open-items.md")

    def test_no_md_and_no_date(self):
        self.assertEqual(r.fix("todo count", kind="find", today="20270101"),
                         {"name": "20270101-notime_find_todo-count.md",
                          "changed": ["added .md", "added the date", "added the kind 'find'",
                                      "the title may only have a-z, 0-9 and '-'"], "reason": ""})

    def test_titles(self):
        self.assertEqual(r.fix("20261231-notime_log_--Hello__World!!--.md")["name"],
                         "20261231-notime_log_hello-world.md")
        self.assertEqual(r.fix("20261231-notime_log_a.b c.md")["name"], "20261231-notime_log_a-b-c.md")

    def test_no_title_or_nothing(self):
        self.assertEqual(r.fix("20261231-notime_log_.md"),
                         {"name": None, "changed": [], "reason": "there is no short title after the kind"})
        self.assertEqual(r.fix("20261231-notime_log_!!!.md")["reason"], "there is no short title after the kind")
        for bad in ("", "   ", None, 7):
            self.assertEqual(r.fix(bad), {"name": None, "changed": [], "reason": "the name is empty"})

    def test_same_kind_given_is_no_note(self):
        self.assertEqual(r.fix("20261231-notime_find_x.md", kind="find")["changed"], [])


if __name__ == "__main__":
    unittest.main()
