#!/usr/bin/env python3
"""AIStation (GTK4 + libadwaita). Run: python3 ~/dev/AIStation/aistation.py
--working: the working-mode card (the daemon opens it when someone sits down while this machine works for another)."""
import sys

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

if __name__ == "__main__":
    if "--working" in sys.argv[1:]:
        from aistation.ui.working import WorkingApp
        sys.exit(WorkingApp(kiosk="--kiosk" in sys.argv[1:]).run([sys.argv[0]]))
    from aistation.ui.window import App
    sys.exit(App().run(sys.argv))
