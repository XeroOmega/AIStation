"""Card 18 (cardcheck): fixed tests by the lead reviewer (Claude, 2027-01-01). Do not change them."""
import unittest

from aistation import cardcheck as c

CARD = 'SPEC\n- no header: the reason says   "the header is missing";\n- kind must be a LIMITS key.\n'


class Quotes(unittest.TestCase):
    def test_kinds_of_quotes_and_the_minimum(self):
        self.assertEqual(c.quotes('a "the header   is missing" b `x` “kind must be a”'),
                         ["the header is missing", "kind must be a"])
        self.assertEqual(c.quotes("no quotes here"), [])
        self.assertEqual(c.quotes('"short"'), [])


class Check(unittest.TestCase):
    def test_no_claim_is_kept(self):
        r = c.check(["line 29 returns the wrong value"], CARD)
        self.assertEqual((r["kept"], r["dropped"]), (["line 29 returns the wrong value"], []))

    def test_a_claim_with_a_real_quote_is_kept(self):
        f = 'the card requires "the header is missing" but line 29 says other'
        self.assertEqual(c.check([f], CARD)["kept"], [f])

    def test_case_and_spaces_dont_matter(self):
        f = 'The SPEC says "THE HEADER IS\nMISSING"'
        self.assertEqual(c.check([f], CARD)["kept"], [f])

    def test_a_claim_without_a_quote_is_dropped(self):
        r = c.check(["the spec says the reason must list the kinds"], CARD)
        self.assertEqual(r["kept"], [])
        self.assertEqual(r["dropped"][0]["reason"],
                         'it says what the card requires but quotes none of the card\'s words (quote them in "double quotes")')

    def test_an_invented_quote_is_dropped(self):
        r = c.check(['the card requires "listing the allowed kinds"'], CARD)
        self.assertEqual(r["dropped"][0]["reason"], "its quote 'listing the allowed kinds' is not in the card")

    def test_one_good_quote_is_enough(self):
        f = 'the card says "made up words here" and "kind must be a LIMITS key"'
        self.assertEqual(c.check([f], CARD)["kept"], [f])

    def test_claim_words(self):
        for f in ("card's spec demands it", "the specification specifies x", "Card forbids this", "card asks for y"):
            self.assertEqual(len(c.check([f], CARD)["dropped"]), 1, f)
        self.assertEqual(len(c.check(["a scorecard entry"], CARD)["kept"]), 1)

    def test_order_and_odd_input(self):
        r = c.check(["plain", 'card says "nothing like this"', 5], CARD)
        self.assertEqual(r["kept"], ["plain"])
        self.assertEqual([d["finding"] for d in r["dropped"]], ['card says "nothing like this"', 5])
        self.assertEqual(r["dropped"][1]["reason"], "not text")
        self.assertEqual(c.check(None, CARD), {"kept": [], "dropped": []})
        self.assertEqual(len(c.check(['card says "the header is missing"'], None)["dropped"]), 1)

    def test_long_quotes_are_cut_in_the_reason(self):
        q = "x" * 100
        r = c.check([f'the card requires "{q}"'], CARD)
        self.assertEqual(r["dropped"][0]["reason"], f"its quote {q[:80]!r} is not in the card")


if __name__ == "__main__":
    unittest.main()
