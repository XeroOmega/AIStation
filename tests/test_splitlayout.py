"""Card 21 (splitlayout): fixed tests by the lead reviewer (Claude, 2027-01-01). Do not change them."""
import unittest

from aistation import splitlayout as s


class Start(unittest.TestCase):
    def test_a_main_session_alone(self):
        self.assertEqual(s.Layout("m").state(), {"mode": "single", "main": "m", "right": None, "others": [],
                                                 "tabs": [], "titles": {}, "collapsed": False})
        self.assertEqual(s.NARROW, 900)


class Opening(unittest.TestCase):
    def test_a_local_session_splits(self):
        L = s.Layout("m")
        self.assertTrue(L.open("a", "coder"))
        self.assertEqual(L.state(), {"mode": "split", "main": "m", "right": "a", "others": [], "tabs": [],
                                     "titles": {"a": "coder"}, "collapsed": False})

    def test_the_newest_is_on_the_right(self):
        L = s.Layout("m")
        L.open("a", "coder"); L.open("b", "debugger"); L.open("c", "tester")
        st = L.state()
        self.assertEqual((st["right"], st["others"]), ("c", ["b", "a"]))

    def test_again_or_main_or_odd(self):
        L = s.Layout("m")
        L.open("a", "x")
        self.assertFalse(L.open("a", "y"))
        self.assertFalse(L.open("m", "main"))
        self.assertFalse(L.open(None, "z"))
        self.assertFalse(L.open(5, "z"))
        self.assertEqual(L.state()["titles"], {"a": "x"})

    def test_a_new_session_uncollapses(self):
        L = s.Layout("m")
        L.open("a", "x"); L.collapse()
        L.open("b", "y")
        self.assertEqual((L.state()["mode"], L.state()["collapsed"]), ("split", False))


class Closing(unittest.TestCase):
    def test_the_next_newest_comes_back(self):
        L = s.Layout("m")
        L.open("a", "x"); L.open("b", "y")
        self.assertTrue(L.close("b"))
        self.assertEqual((L.state()["right"], L.state()["others"]), ("a", []))
        self.assertFalse(L.close("b"))
        self.assertFalse(L.close(None))

    def test_closing_an_older_one_keeps_the_right(self):
        L = s.Layout("m")
        L.open("a", "x"); L.open("b", "y"); L.open("c", "z")
        L.close("a")
        self.assertEqual((L.state()["right"], L.state()["others"]), ("c", ["b"]))

    def test_the_last_one_back_to_single(self):
        L = s.Layout("m")
        L.open("a", "x"); L.collapse()
        L.close("a")
        self.assertEqual(L.state(), s.Layout("m").state())


class Collapse(unittest.TestCase):
    def test_collapse_and_expand(self):
        L = s.Layout("m")
        self.assertFalse(L.collapse())
        self.assertFalse(L.expand())
        L.open("a", "x"); L.open("b", "y")
        self.assertTrue(L.collapse())
        st = L.state()
        self.assertEqual((st["mode"], st["right"], st["others"], st["collapsed"]), ("single", None, ["b", "a"], True))
        self.assertTrue(L.expand())
        self.assertEqual((L.state()["mode"], L.state()["right"]), ("split", "b"))


class Narrow(unittest.TestCase):
    def test_tabs_when_narrow(self):
        L = s.Layout("m", width=800)
        L.open("a", "x"); L.open("b", "y")
        st = L.state()
        self.assertEqual((st["mode"], st["tabs"], st["right"]), ("tabs", ["m", "b", "a"], "b"))

    def test_resize(self):
        L = s.Layout("m")
        L.open("a", "x")
        self.assertTrue(L.resize(899.7))
        self.assertEqual(L.state()["mode"], "tabs")
        self.assertTrue(L.resize(900))
        self.assertEqual(L.state()["mode"], "split")
        for bad in (0, -5, "wide", None):
            self.assertFalse(L.resize(bad), bad)
        self.assertEqual(L.state()["mode"], "split")

    def test_narrow_alone_is_single(self):
        self.assertEqual(s.Layout("m", width=300).state()["mode"], "single")


if __name__ == "__main__":
    unittest.main()
