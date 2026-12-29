#!/usr/bin/env python3
"""AIStation (GTK4 + libadwaita). Run: python3 ~/dev/AIStation/aistation.py"""
import sys

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from aistation.ui.window import App  # noqa: E402

if __name__ == "__main__":
    sys.exit(App().run(sys.argv))
