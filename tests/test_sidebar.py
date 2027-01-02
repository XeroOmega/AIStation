import unittest

try:
    import gi
    gi.require_version("Gtk", "4.0")
    from aistation.ui import sidebar
except (ImportError, ValueError):
    sidebar = None


@unittest.skipIf(sidebar is None, "no GTK 4 here")
class Look(unittest.TestCase):                                  # 2027-01-01: the tabs' sidebar
    def test_looks(self):
        L = sidebar.look
        self.assertEqual((L("auto", 1400, False), L("auto", 900, False), L("auto", None, False)),
                         ("full", "icons", "icons"))
        self.assertEqual((L("full", 600, False), L("icons", 2000, False)), ("full", "icons"))
        self.assertEqual((L("auto", 1400, True), L("full", 1400, True)), ("hidden", "hidden"))


if __name__ == "__main__":
    unittest.main()
