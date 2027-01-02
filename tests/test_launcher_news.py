"""What's new (launcher/bbport_news.py): notes for the version being built, so a version bump does not ship
without them, and the window shown once per version (VERSION_TEXT: every beta counts)."""
from paths import ROOT
import ast
import inspect
import re
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(ROOT / 'launcher'))
import bbport_lang  # noqa: E402
import bbport_launcher_win as L  # noqa: E402  (one copy: a second would bind the shared modules to itself)
import bbport_news  # noqa: E402


class FakeApp:
    def __init__(self, seen, guide=None):
        self.app, self.guide, self.opened = {'seen_version': seen}, guide, 0

    def open_news(self):
        self.opened += 1


class NewsTests(unittest.TestCase):
    def test_this_version_has_notes(self):
        notice, sections = bbport_news.notes(L.VERSION_TEXT)
        self.assertTrue(sections and all(title and items for title, items in sections))
        self.assertTrue(notice is None or notice())

    def test_a_line_names_the_controls_as_the_launcher_does(self):
        """1.9.11 sends players with a Radeon card to a row of All graphics, by the names it has in their language."""
        page = inspect.getsource(L.Launcher.build_graphics)
        row = re.search(r"self\.row\(f, _(\([^()]*\)), self\.choice\(f, 'present_mode'", page).group(1)
        switch = re.search(r"self\.mode_switch = ttk\.Checkbutton\(side, text=_\(('[^']*')\)",
                           inspect.getsource(L.Launcher)).group(1)
        lines = [item for _title, items in bbport_news.notes('1.9.11')[1] for item in items if callable(item)]
        self.assertEqual(len(lines), 1)
        for lang, _names in bbport_lang.LANGUAGE_NAMES:
            with self.subTest(lang=lang), mock.patch.object(L, 'LANG', lang or 'en'):
                names = [L._(*texts) for texts in (dict(L.PRESENT_MODES)['Immediate'], ast.literal_eval(row),
                                                   dict(L.NAV_EXPERT)['graphics'], [ast.literal_eval(switch)])]
                self.assertTrue(lines[0]().endswith(' choose {} under {} on the {} page ({}).'.format(*names)),
                                lines[0]())

    def test_1_9_12_names_its_two_rows_and_keeps_the_box(self):
        """The rows for VRR and Rebirth by their names in the player's language, and the box on the two PLAY buttons for
        everyone who comes from a version before them."""
        notice, sections = bbport_news.notes('1.9.12')
        self.assertIs(notice, bbport_news.notes('1.9.10')[0])
        before = inspect.getsource(L.Launcher.build_graphics).split("self.choice(f, 'vrr'")[0]
        vrr = ast.literal_eval(before.rsplit('self.row(f, _', 1)[1].strip().rstrip(','))
        rebirth = next(texts for key, texts, _on in L.TWEAKS if key == 'rebirth')
        lines = [item for _title, items in sections for item in items if callable(item)]
        self.assertEqual(len(lines), 2)
        for lang, _names in bbport_lang.LANGUAGE_NAMES:
            with self.subTest(lang=lang), mock.patch.object(L, 'LANG', lang or 'en'):
                self.assertTrue(lines[0]().startswith(f'With "{L._(*vrr)}" on, '), lines[0]())
                row, page = re.search(r'\. "([^"]+)" on the (.+) page switches it on\.$', lines[1]()).groups()
                self.assertRegex(L._(*rebirth), '^' + re.escape(row) + r'\s*[:：]')
                self.assertEqual(page, L._(*dict(L.NAV_SIMPLE)['gameplay']))

    def test_1_9_13_names_the_reflections_and_keeps_the_box(self):
        """The option by its name on the All graphics page in the player's language, and the box on the two PLAY buttons
        for everyone who comes from a version before them."""
        notice, sections = bbport_news.notes('1.9.13')
        self.assertIs(notice, bbport_news.notes('1.9.10')[0])
        reflections = next(texts for key, texts, _on in L.EFFECTS if key == 'effect_ssr')
        line, = [item for _title, items in sections for item in items if callable(item)]
        for lang, _names in bbport_lang.LANGUAGE_NAMES:
            with self.subTest(lang=lang), mock.patch.object(L, 'LANG', lang or 'en'):
                self.assertTrue(line().startswith(f'With "{L._(*reflections)}" on, '), line())

    def test_shown_once_per_version(self):
        for seen, opened in (('1.9.4', 1), ('1.9.5 beta 9', 1), ('', 1), (L.VERSION_TEXT, 0)):
            app = FakeApp(seen)
            L.Launcher.maybe_show_news(app)
            self.assertEqual(app.opened, opened, seen)

    def test_the_setup_guide_counts_as_seeing_it(self):
        app = FakeApp('', guide=object())
        L.Launcher.maybe_show_news(app)
        self.assertEqual((app.opened, app.app['seen_version']), (0, L.VERSION_TEXT))


if __name__ == '__main__':
    unittest.main()
