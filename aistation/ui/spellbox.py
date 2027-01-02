"""Spellcheck on a Gtk.TextView (aistation/spell.py): misspelled words get a red wavy underline a moment after
typing stops; a right-click on one shows the best suggestions (a click replaces the word), "Add to dictionary"
and "Ignore". Language: the setting "spell_lang" ("auto" = detected from the text; else a code from
spell.available()). The word lists load in the background, once per language."""
import threading

from gi.repository import GLib, Gtk, Pango

from .. import roles, spell

def user_words_file():
    """The user's own words, next to the settings (asked each time: the settings' place can change)."""
    return roles.CONFIG.parent / "spell-words.txt"
_spellers, _lock = {}, threading.Lock()


def speller(lang):
    """A loaded Speller for lang (the user's own words added), or None while it loads (it starts loading)."""
    with _lock:
        sp = _spellers.get(lang)
        if sp is None and lang not in _spellers:
            _spellers[lang] = None

            def load():
                try:
                    s = spell.Speller(lang, words=None)
                    for w in spell.user_words(user_words_file()):
                        s.add(w)
                except OSError:
                    s = False                              # no list: never checked
                with _lock:
                    _spellers[lang] = s
            threading.Thread(target=load, daemon=True).start()
        return sp or None


def languages():
    return sorted(spell.available())


class SpellBox:
    def __init__(self, view: Gtk.TextView):
        self.view, self.ignored, self.pending, self.lang = view, set(), None, None
        buf = view.get_buffer()
        self.tag = buf.create_tag("misspelled", underline=Pango.Underline.ERROR)
        buf.connect("changed", lambda _b: self._soon())
        click = Gtk.GestureClick(button=3)
        click.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        click.connect("pressed", self._right_click)
        view.add_controller(click)

    # --- checking ---
    def _soon(self):
        if self.pending:
            GLib.source_remove(self.pending)
        self.pending = GLib.timeout_add(400, self.recheck)

    def _pick_lang(self, text):
        want = roles.setting("spell_lang", "auto")
        if want != "auto" and want in spell.available():
            return want
        if self.lang is None:
            self.lang = "en_US" if "en_US" in spell.available() else (languages() or [None])[0]
        cur = speller(self.lang) if self.lang else None
        words = [w for _a, _b, w in spell.Speller(words=[]).errors(text)] if cur else []
        if cur and len(words) >= 5 and sum(cur.check(w) for w in words) < len(words) / 2:
            loaded = {c: sp for c in languages() if (sp := speller(c))}     # mostly unknown: another language?
            self.lang = spell.detect(text, loaded) or self.lang
        return self.lang

    def recheck(self):
        self.pending = None
        buf = self.view.get_buffer()
        text = buf.get_text(buf.get_start_iter(), buf.get_end_iter(), False)
        lang = self._pick_lang(text)
        sp = speller(lang) if lang else None
        buf.remove_tag(self.tag, buf.get_start_iter(), buf.get_end_iter())
        if sp is None:
            if lang and _spellers.get(lang) is None:           # still loading: look again soon
                self.pending = GLib.timeout_add(500, self.recheck)
            return False
        for a, b, w in sp.errors(text):
            if w.lower() not in self.ignored:
                buf.apply_tag(self.tag, buf.get_iter_at_offset(a), buf.get_iter_at_offset(b))
        return False

    # --- the right-click menu ---
    def _word_at(self, x, y):
        bx, by = self.view.window_to_buffer_coords(Gtk.TextWindowType.WIDGET, int(x), int(y))
        ok, it = self.view.get_iter_at_location(bx, by)
        if not ok or not it.has_tag(self.tag):
            return None
        start, end = it.copy(), it.copy()
        if not start.starts_tag(self.tag):
            start.backward_to_tag_toggle(self.tag)
        end.forward_to_tag_toggle(self.tag)
        return start.get_offset(), end.get_offset()      # numbers: GTK iters go stale when the text changes

    def _right_click(self, gesture, n, x, y):
        span = self._word_at(x, y)
        if span is None:
            return                                          # not a marked word: GTK's own menu
        gesture.set_state(Gtk.EventSequenceState.CLAIMED)
        buf = self.view.get_buffer()
        word = buf.get_text(buf.get_iter_at_offset(span[0]), buf.get_iter_at_offset(span[1]), False)
        sp = speller(self.lang) if self.lang else None
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        pop = Gtk.Popover(child=box, has_arrow=True)
        pop.set_parent(self.view)
        rect = Gdk_rect(x, y)
        pop.set_pointing_to(rect)
        sugg = sp.suggest(word) if sp else []
        if not sugg:
            box.append(Gtk.Label(label="No suggestions", css_classes=["dim-label"], margin_start=6, margin_end=6))
        for s in sugg:
            b = Gtk.Button(label=s, css_classes=["flat"])
            b.connect("clicked", lambda _b, s=s: self._replace(span, s, pop))
            box.append(b)
        box.append(Gtk.Separator())
        add = Gtk.Button(label="Add to dictionary", css_classes=["flat"])
        add.connect("clicked", lambda _b: self._add(word, pop))
        ign = Gtk.Button(label="Ignore", css_classes=["flat"])
        ign.connect("clicked", lambda _b: (self.ignored.add(word.lower()), self.recheck(), pop.popdown()))
        box.append(add)
        box.append(ign)
        pop.connect("closed", lambda p: GLib.idle_add(p.unparent))
        pop.popup()

    def _replace(self, span, word, pop):
        buf = self.view.get_buffer()
        buf.begin_user_action()
        a, b = buf.get_iter_at_offset(span[0]), buf.get_iter_at_offset(span[1])
        buf.delete(a, b)
        buf.insert(buf.get_iter_at_offset(span[0]), word)
        buf.end_user_action()
        pop.popdown()

    def _add(self, word, pop):
        spell.add_user_word(user_words_file(), word)
        with _lock:
            for s in _spellers.values():
                if s:
                    s.add(word)
        self.recheck()
        pop.popdown()


def Gdk_rect(x, y):
    from gi.repository import Gdk
    r = Gdk.Rectangle()
    r.x, r.y, r.width, r.height = int(x), int(y), 1, 1
    return r
