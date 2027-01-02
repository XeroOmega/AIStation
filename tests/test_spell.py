import os
import time
import unittest

from aistation import spell

WORDS = ["the", "word", "words", "world", "letter", "letters", "backwards", "receive", "because", "their", "there",
         "three", "then", "they", "form", "from", "dog", "god", "go", "don't", "dog's", "apple", "Paris",
         "credits", "acridest", "this", "shit", "hits"]


class Distance(unittest.TestCase):
    def test_a_swap_is_one_edit(self):
        self.assertEqual(spell.distance("teh", "the"), 1)
        self.assertEqual(spell.distance("recieve", "receive"), 1)
        self.assertEqual(spell.distance("word", "world"), 1)
        self.assertEqual(spell.distance("abc", "abc"), 0)

    def test_the_cap(self):
        self.assertEqual(spell.distance("a", "abcdefg", cap=2), 3)


class Suggest(unittest.TestCase):
    def setUp(self):
        self.s = spell.Speller(words=WORDS)

    def test_known_words(self):
        self.assertTrue(self.s.check("The"))
        self.assertTrue(self.s.check("don’t"))             # curly apostrophe
        self.assertTrue(self.s.check("word's"))            # a possessive of a known word
        self.assertEqual(self.s.suggest("the"), [])

    def test_swapped_letters(self):
        self.assertEqual(self.s.suggest("teh")[0], "the")
        self.assertEqual(self.s.suggest("recieve")[0], "receive")
        self.assertEqual(self.s.suggest("becuase")[0], "because")

    def test_jumbled_and_reversed_words_come_first(self):
        self.assertEqual(self.s.suggest("wrod")[0], "word")
        self.assertEqual(self.s.suggest("drow")[0], "word")
        self.assertEqual(self.s.suggest("sdrawkcab")[0], "backwards")
        self.assertEqual(self.s.suggest("ltteers")[0], "letters")
        self.assertEqual(self.s.suggest("fomr")[:2], ["form", "from"])   # both are the same letters

    def test_a_far_jumble_loses_to_a_one_letter_slip(self):          # 2027-01-01: "creadits"
        self.assertEqual(self.s.suggest("creadits")[:2], ["credits", "acridest"])

    def test_a_reversed_word_doesnt_beat_a_swap(self):                 # 2027-01-01: "tihs"
        self.assertEqual(self.s.suggest("tihs")[0], "this")

    def test_case_is_kept(self):
        self.assertEqual(self.s.suggest("Teh")[0], "The")
        self.assertEqual(self.s.suggest("TEH")[0], "THE")

    def test_nothing_close(self):
        self.assertEqual(self.s.suggest("zzzzqqq"), [])
        self.assertEqual(self.s.suggest(""), [])

    def test_at_most_five_and_no_possessive_noise(self):
        r = self.s.suggest("thre")
        self.assertLessEqual(len(r), 5)
        self.assertNotIn("dog's", self.s.suggest("dogs"))

    def test_errors(self):
        self.assertEqual(self.s.errors("teh dog and a wrod"), [(0, 3, "teh"), (8, 11, "and"), (14, 18, "wrod")])
        self.assertEqual(self.s.errors(""), [])
        self.assertEqual(self.s.errors("x 42 the"), [])


class Technical(unittest.TestCase):
    def setUp(self):
        self.s = spell.Speller(words=WORDS)

    def test_code_and_names_are_not_errors(self):
        t = "the NVMe and AIStation in ~/dev/foo.py, my_var, x=zq, #tag, `zzz qqq`, v2beta, fn(arg) a.b"
        self.assertEqual([e[2] for e in self.s.errors(t)], ["and", "in", "arg"])

    def test_a_sentence_end_is_still_checked(self):
        self.assertEqual([e[2] for e in self.s.errors("the wrod. the")], ["wrod"])


class UserWords(unittest.TestCase):
    def test_add_and_keep(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            f = os.path.join(d, "sub", "words.txt")
            self.assertEqual(spell.user_words(f), [])
            spell.add_user_word(f, "Xylofone ")
            s = spell.Speller(words=WORDS + spell.user_words(f))
            self.assertTrue(s.check("xylofone"))
            s2 = spell.Speller(words=WORDS)
            s2.add("Zorbly")
            self.assertTrue(s2.check("zorbly"))
            self.assertEqual(s2.suggest("zobrly")[0], "zorbly")


class Detect(unittest.TestCase):
    def test_the_list_that_knows_most(self):
        en = spell.Speller(words=["the", "dog", "is", "here"])
        de = spell.Speller(words=["der", "hund", "ist", "hier"])
        self.assertEqual(spell.detect("the dog is here", {"en": en, "de": de}), "en")
        self.assertEqual(spell.detect("der Hund ist hier", {"en": en, "de": de}), "de")
        self.assertIsNone(spell.detect("42 !", {"en": en}))


@unittest.skipUnless(spell.available().get("en_US"), "no system word list")
class System(unittest.TestCase):
    def test_the_real_list_is_quick_and_good(self):
        s = spell.Speller("en_US")
        for typed, want in (("teh", "the"), ("recieve", "receive"), ("wrod", "word"), ("sdrawkcab", "backwards"),
                            ("becuase", "because"), ("probelm", "problem"), ("thier", "their")):
            t0 = time.time()
            got = s.suggest(typed)
            self.assertIn(want, got[:3], (typed, got))
            self.assertLess(time.time() - t0, 1.0, typed)


if __name__ == "__main__":
    unittest.main()


class Common(unittest.TestCase):                                # 2027-01-01: word frequencies break ties
    def test_common_word_first(self):
        from aistation import spell
        s = spell.Speller("en_US")
        if not s.words:
            self.skipTest("no dictionary here")
        self.assertEqual(s.suggest("realy")[0], "really")
        self.assertEqual(s.suggest("adn")[0], "and")
        self.assertEqual(s.suggest("tihs")[0], "this")
