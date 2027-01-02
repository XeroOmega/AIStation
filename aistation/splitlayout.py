"""
Split-screen session layout model.
"""

NARROW = 900  #: width threshold for narrow mode


class Layout:
    """Model for split-screen session layout."""

    def __init__(self, main: str, width: int = 1400):
        self.main = main
        try:
            self.width = int(width)
        except Exception:
            self.width = 1400
        self._locals = []  # newest first
        self._titles = {}
        self.collapsed = False

    def open(self, sid, title):
        """Open a local session. Return True if added, False otherwise."""
        if not isinstance(sid, str):
            return False
        if sid == self.main or sid in self._locals:
            return False
        self._locals.insert(0, sid)
        self._titles[sid] = title
        self.collapsed = False
        return True

    def close(self, sid):
        """Close a local session. Return True if removed, False otherwise."""
        if not isinstance(sid, str):
            return False
        if sid not in self._locals:
            return False
        self._locals.remove(sid)
        self._titles.pop(sid, None)
        if not self._locals:
            self.collapsed = False
        return True

    def collapse(self):
        """Collapse the right pane. Return True if changed, False otherwise."""
        if not self._locals:
            return False
        self.collapsed = True
        return True

    def expand(self):
        """Expand the right pane. Return True if changed, False otherwise."""
        if not self._locals:
            return False
        self.collapsed = False
        return True

    def resize(self, width):
        """Resize the layout. Return True if width accepted, False otherwise."""
        try:
            w = int(width)
        except Exception:
            return False
        if w <= 0:
            return False
        self.width = w
        return True

    def state(self):
        """Return the current state as a dict."""
        mode = "single" if not self._locals or self.collapsed else (
            "tabs" if self.width < NARROW else "split"
        )
        right = None if not self._locals or self.collapsed else self._locals[0]
        others = (
            list(self._locals) if self.collapsed else self._locals[1:]
        )
        tabs = [self.main] + list(self._locals) if mode == "tabs" else []
        return {
            "mode": mode,
            "main": self.main,
            "right": right,
            "others": others,
            "tabs": tabs,
            "titles": dict(self._titles),
            "collapsed": self.collapsed,
        }
