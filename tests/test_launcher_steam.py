"""Add to Steam (launcher/bbport_steam*.py) with a made-up Steam folder: the player's other games keep every byte, their own
pictures and names stay, a file that is not understood is not written, and the window and its messages say what is so."""
from paths import ROOT
import os
import queue
import struct
import sys
import tempfile
import tkinter as tk
from tkinter import ttk
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(ROOT / 'launcher'))
import bbport_lang  # noqa: E402
import bbport_lang_steam  # noqa: E402
import bbport_launcher_win as L  # noqa: E402
import bbport_steam as steam  # noqa: E402
import bbport_steam_art as art  # noqa: E402
import bbport_steam_ui as steam_ui  # noqa: E402
import bbport_textfile as textfile  # noqa: E402
import bbport_theme as theme  # noqa: E402
import bbport_two_play as two_play  # noqa: E402

FULL = OSError(28, 'No space left on device')


# ---- shortcuts.vdf as Steam writes it, without the module under test -------------------------------------------
def words(key, value):
    return b'\1' + key.encode() + b'\0' + (value if isinstance(value, bytes) else value.encode()) + b'\0'


def number(key, value):
    return b'\2' + key.encode() + b'\0' + struct.pack('<I', value)


def group(key, *fields):
    return b'\0' + str(key).encode() + b'\0' + b''.join(fields) + b'\x08'


def shortcut(index, name, exe, appid=0x90000001, options='', *more, start='"C:\\Games\\"', icon=''):
    return group(index, number('appid', appid), words('AppName', name), words('Exe', exe), words('StartDir', start),
                 words('icon', icon), words('ShortcutPath', ''), words('LaunchOptions', options), number('IsHidden', 0),
                 number('AllowDesktopConfig', 1), number('AllowOverlay', 1), number('OpenVR', 0), number('Devkit', 0),
                 words('DevkitGameID', ''), number('DevkitOverrideAppID', 0), number('LastPlayTime', 1700000000),
                 words('FlatpakAppID', ''), *more, group('tags', words('0', 'favorite')))


def library(*shortcuts):
    return group('shortcuts', *shortcuts) + b'\x08'


OTHER = shortcut(0, 'Quake', '"C:\\Games\\quake.exe"', 0x91111111)
LATIN = shortcut(1, b'Pok\xe9mon \xff', b'"C:\\Spi\xe9le\\p.exe"', 0x92222222, '', words('sortas', 'p'))
OLDER = group(2, words('appname', 'Doom'), words('exe', 'C:\\doom\\doom.exe'))  # an older tool's: few fields, lower case


def listed(data):
    """[(key, name, exe, options, number)] of a file, read by the module (which refuses what it cannot place)."""
    return [(entry.key, entry.text(b'appname'), entry.text(b'exe'), entry.text(b'launchoptions'), entry.number)
            for entry in steam.entries(data)[0]]


class Folder(unittest.TestCase):
    """A made-up port folder and Steam account in a temporary folder."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name).resolve()
        self.port = self.port_folder('bb port')
        self.game = self.of(self.port)
        self.beta = self.of(self.port, 'Bloodborne BETA', '--beta', 'BETA')
        self.together = self.of(self.port, 'Bloodborne Seamless co-op', '--seamless', 'SEAMLESS CO-OP')
        self.config = self.account('1000')

    def port_folder(self, name):
        port = self.folder / name
        port.mkdir()
        (port / 'Play Bloodborne.exe').write_bytes(b'MZ')
        return port

    @staticmethod
    def of(port, name='Bloodborne', options='', label=None):
        return steam.Game(name, str(port / 'Play Bloodborne.exe'), str(port), options, label)

    def account(self, name, data=None):
        config = self.folder / 'Steam' / 'userdata' / name / 'config'
        config.mkdir(parents=True)
        if data is not None:
            (config / 'shortcuts.vdf').write_bytes(data)
        return config

    def grid(self, config=None):
        folder = (config or self.config) / 'grid'
        return sorted(os.listdir(folder)) if folder.is_dir() else []


# ---- the file --------------------------------------------------------------------------------------------------
class ListTests(Folder):
    def test_into_an_empty_library(self):
        data, appid = steam.put_in(steam.EMPTY, self.game)
        exe = str(self.port / 'Play Bloodborne.exe')
        self.assertEqual(listed(data), [(b'0', 'Bloodborne', f'"{exe}"', '', appid)])
        self.assertEqual(data, library(group(
            0, number('appid', appid), words('AppName', 'Bloodborne'), words('Exe', f'"{exe}"'),
            words('StartDir', f'"{self.port}"'), words('icon', exe), words('ShortcutPath', ''), words('LaunchOptions', ''),
            number('IsHidden', 0), number('AllowDesktopConfig', 1), number('AllowOverlay', 1), number('OpenVR', 0),
            number('Devkit', 0), words('DevkitGameID', ''), number('DevkitOverrideAppID', 0), number('LastPlayTime', 0),
            words('FlatpakAppID', ''), group('tags'))))
        self.assertTrue(appid & 0x80000000)  # Steam's own rule for a non-Steam game
        self.assertEqual(steam.put_in(data, self.game), (data, appid))  # a second time: nothing changes

    def test_the_other_games_keep_every_byte(self):
        """Read and written again, a name that is no UTF-8 came out changed."""
        old = library(OTHER, LATIN, OLDER)
        data, _appid = steam.put_in(old, self.game)
        self.assertTrue(data.startswith(old[:-2]) and data.endswith(old[-2:]))
        self.assertEqual([entry[0] for entry in listed(data)], [b'0', b'1', b'2', b'3'])
        back, _numbers = steam.take_out(data, self.game)
        self.assertEqual(back, old)

    def test_the_three_ways_have_their_own_entries(self):
        data = library(OTHER)
        for game in (self.game, self.beta, self.together):
            data, _appid = steam.put_in(data, game)
        entries = listed(data)
        self.assertEqual([entry[1] for entry in entries], ['Quake', self.game.name, self.beta.name, self.together.name])
        self.assertEqual(len({entry[4] for entry in entries}), 4)
        for game in (self.game, self.beta, self.together):
            self.assertEqual([entry.text(b'appname') for entry in steam.ours(data, game)], [game.name])
        data, _numbers = steam.take_out(data, self.game)
        self.assertEqual([entry[:2] for entry in listed(data)],
                         [(b'0', 'Quake'), (b'1', self.beta.name), (b'2', self.together.name)])

    def test_added_by_hand_it_keeps_its_name_and_number(self):
        """With Steam's own "Add a Non-Steam Game", or renamed there: its number carries the play time and pictures."""
        exe = str(self.port / 'Play Bloodborne.exe')
        old = library(OTHER, shortcut(1, 'BB <3', f'"{exe}"', 0xABCDEF01, '-x', icon='C:\\my.ico'))
        self.assertEqual(steam.put_in(old, self.game), (old, 0xABCDEF01))
        for written in (exe, exe.upper(), f'"{exe}" -x', exe.replace('\\', '/')):
            self.assertTrue(steam.ours(library(shortcut(0, 'x', written)), self.game), written)

    def test_an_entry_without_number_or_icon_gets_them(self):
        """An entry of launchers before 1.9.8 has none in the file: Steam could not find pictures for it."""
        exe = f'"{self.port / "Play Bloodborne.exe"}"'
        data, appid = steam.put_in(library(OTHER, group(1, words('appname', 'BB'), words('exe', exe),
                                                        words('Icon', ''))), self.game)
        self.assertEqual(listed(data)[1], (b'1', 'BB', exe, '', appid))
        self.assertEqual(steam.entries(data)[0][1].text(b'icon'), self.game.exe)
        self.assertTrue(data.startswith(library(OTHER)[:-2]))
        self.assertEqual(steam.put_in(data, self.game), (data, appid))

    def test_a_moved_port_folder(self):
        """Its entry is put right, with its number and play time; before, a second one came beside the dead one."""
        gone = self.folder / 'old place'
        old = library(OTHER, shortcut(1, 'My Bloodborne', f'"{gone}\\Play Bloodborne.exe"', 0xABCDEF01,
                                      icon=f'{gone}\\Play Bloodborne.exe'))
        data, appid = steam.put_in(old, self.game)
        entry = steam.entries(data)[0][1]
        self.assertEqual((appid, len(listed(data)), entry.text(b'appname')), (0xABCDEF01, 2, 'My Bloodborne'))
        self.assertEqual((entry.text(b'exe'), entry.text(b'startdir'), entry.text(b'icon')),
                         (f'"{self.game.exe}"', f'"{self.port}"', self.game.exe))
        self.assertIn(number('LastPlayTime', 1700000000), data[entry.start:entry.end])

    def test_another_installation_keeps_its_entry(self):
        second = self.port_folder('second port')
        old = library(shortcut(0, 'Bloodborne', f'"{second}\\Play Bloodborne.exe"', 0xABCDEF01),
                      shortcut(1, 'Bloodborne', '"Q:\\not there\\Play Bloodborne.exe"', 0xABCDEF02))
        data, _appid = steam.put_in(old, self.game)
        self.assertEqual(len(listed(data)), 3)
        self.assertEqual(steam.take_out(data, self.game)[0], old)

    def test_a_number_that_is_taken(self):
        _data, appid = steam.put_in(steam.EMPTY, self.game)
        data, other = steam.put_in(library(shortcut(0, 'Quake', '"C:\\q.exe"', appid)), self.game)
        self.assertNotEqual(other, appid)
        self.assertTrue(other & 0x80000000)
        self.assertEqual([entry[4] for entry in listed(data)], [appid, other])

    def test_numbered_otherwise(self):
        """A gap left by another tool: the count of the entries named a place that was taken."""
        old = library(shortcut(0, 'A', 'a.exe', 1), shortcut(2, 'B', 'b.exe', 2))
        data, _appid = steam.put_in(old, self.game)
        self.assertEqual([entry[0] for entry in listed(data)], [b'0', b'2', b'3'])
        self.assertEqual(steam.take_out(data, self.game)[0], old)

    def test_taken_out_of_the_middle(self):
        exe = f'"{self.game.exe}"'
        old = library(OTHER, shortcut(1, 'Bloodborne', exe, 7), shortcut(2, b'\xff', 'c.exe', 8), shortcut(3, 'D', 'd.exe', 9))
        data, numbers = steam.take_out(old, self.game)
        self.assertEqual((data, numbers), (library(OTHER, shortcut(1, b'\xff', 'c.exe', 8), shortcut(2, 'D', 'd.exe', 9)), [7]))
        self.assertEqual(steam.take_out(data, self.game), (data, []))

    def test_what_is_not_understood_is_refused(self):
        good = library(OTHER, LATIN)
        cases = {'cut off': good[:-40], 'cut in a word': good[:30], 'zeros': bytes(400), 'text': b'"shortcuts"\n{\n}\n',
                 'more behind it': good + b'x', 'a new kind of value': library(group(0, b'\x05new\0\1\0\0\0')),
                 'another list': group('games') + b'\x08', 'no list in the list': library(words('0', 'x')),
                 'a name for a number': library(group('first', words('AppName', 'x')))}
        for name, data in cases.items():
            with self.subTest(name), self.assertRaises(steam.Unreadable):
                steam.entries(data)


# ---- one account -----------------------------------------------------------------------------------------------
class AccountTests(Folder):
    def change(self, **wanted):
        return steam.Change(self.config, {getattr(self, name): there for name, there in wanted.items()})

    def test_the_list_and_the_pictures(self):
        self.config.joinpath('shortcuts.vdf').write_bytes(library(OTHER))
        change = self.change(game=True, beta=False)
        self.assertTrue(change.needed())
        change.make()
        _key, name, _exe, _options, appid = listed(steam.read(self.config))[1]
        self.assertEqual(name, 'Bloodborne')
        self.assertEqual(self.grid(), sorted(f'{appid}{kind}.png' for kind in ('p', '', '_hero', '_logo')))
        self.assertEqual({kind: theme.Image.open(self.config / 'grid' / f'{appid}{kind}.png').size
                          for kind in ('p', '', '_hero', '_logo')},
                         {'p': (600, 900), '': (920, 430), '_hero': (1920, 620), '_logo': (980, 260)})
        self.assertFalse(self.change(game=True, beta=False).needed())
        self.change(game=False, beta=False).make()
        self.assertEqual((steam.read(self.config), self.grid()), (library(OTHER), []))

    def test_the_old_lists_are_kept_beside_it(self):
        path = self.config / 'shortcuts.vdf'
        path.write_bytes(library(OTHER))
        self.change(game=True).make()
        second = path.read_bytes()
        self.change(beta=True).make()
        self.assertEqual(path.with_name('shortcuts.vdf.first.bak').read_bytes(), library(OTHER))
        self.assertEqual(path.with_name('shortcuts.vdf.bak').read_bytes(), second)

    def test_the_players_own_pictures_stay(self):
        self.change(game=True).make()
        appid = listed(steam.read(self.config))[0][4]
        grid = self.config / 'grid'
        (grid / f'{appid}p.png').unlink()
        (grid / f'{appid}p.jpg').write_bytes(b'mine')
        (grid / f'{appid}_hero.png').write_bytes(b'mine too')
        self.assertFalse(self.change(game=True).needed())
        self.change(game=False).make()
        self.assertEqual(self.grid(), [f'{appid}_hero.png', f'{appid}p.jpg'])

    def test_pictures_of_an_older_launcher_are_drawn_anew(self):
        with mock.patch.object(art, 'DRAWN', f'{art.MARK} 0'):
            art.png.cache_clear()
            self.change(game=True).make()
        art.png.cache_clear()
        change = self.change(game=True)
        self.assertTrue(change.needed())
        change.make()
        self.assertFalse(self.change(game=True).needed())
        self.assertEqual(len(self.grid()), 4)

    def test_no_room_for_the_pictures(self):
        """Said, and the library is as it was: an entry without its pictures would stay so unseen."""
        self.config.joinpath('shortcuts.vdf').write_bytes(library(OTHER))
        with mock.patch.object(textfile.os, 'replace', side_effect=FULL), self.assertRaises(OSError):
            self.change(game=True).make()
        self.assertEqual((steam.read(self.config), self.grid()), (library(OTHER), []))

    def test_without_the_launchers_art(self):
        """Its picture files are gone: the game is added all the same."""
        with mock.patch.dict(art.PICTURES, {kind: mock.Mock(side_effect=OSError) for kind in art.PICTURES}):
            art.png.cache_clear()
            self.change(game=True).make()
        art.png.cache_clear()
        self.assertEqual(([entry[1] for entry in listed(steam.read(self.config))], self.grid()), (['Bloodborne'], []))

    def test_the_accounts(self):
        users = self.config.parent.parent
        for name in ('0', 'anonymous', '20'):
            (users / name / 'config').mkdir(parents=True)
        self.assertEqual([config.parent.name for config in steam.user_configs(users.parent)], ['1000', '20'])
        self.assertEqual(steam.user_configs(self.folder), [])
        self.assertEqual(steam.read(users / '20' / 'config'), steam.EMPTY)

    def test_the_pictures_tell_the_games_apart(self):
        for kind in ('p', '', '_logo'):
            self.assertEqual(len({art.png(kind, label) for label in (None, 'BETA', 'SEAMLESS CO-OP')}), 3, kind)
        self.assertTrue(all(art.MARK.encode() in art.png(kind, 'BETA')[:1024] for kind in art.PICTURES))


# ---- the button ------------------------------------------------------------------------------------------------
class ButtonTests(Folder):
    """From the click to the message, with Steam and its folder made up."""

    def setUp(self):
        super().setUp()
        self.running, self.asked, self.answer = [False], [], None
        (self.port / two_play.FOLDER).mkdir()
        two_play.program(self.port).write_bytes(b'MZ')
        self.app = types.SimpleNamespace(ui_calls=queue.Queue(), messagebox=mock.Mock(), collect=mock.Mock(),
                                         close=mock.Mock(), seamless_saves_said=mock.Mock(return_value=True))
        self.app.messagebox.askyesno.return_value = True

        def ask(_app, there, closes):
            self.asked.append(({game.name: is_there for game, is_there in there.items()}, closes))
            return {game: game.name in self.answer for game in there} if self.answer is not None else None
        for patcher in (mock.patch.object(L, 'LANG', 'en'), mock.patch.object(L, 'FROZEN', True),
                        mock.patch.object(L, 'PORT_DIR', self.port), mock.patch.object(steam_ui, 'ask', ask),
                        mock.patch.object(steam, 'steam_folder', return_value=self.folder / 'Steam'),
                        mock.patch.object(steam, 'steam_running', side_effect=lambda: self.running[0]),
                        mock.patch.object(steam_ui.time, 'sleep')):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.popen = self.patched(steam_ui.subprocess, 'Popen', side_effect=self.shut_down)
        self.startfile = self.patched(steam_ui.os, 'startfile', create=True)

    def patched(self, owner, name, **options):
        patcher = mock.patch.object(owner, name, **options)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def shut_down(self, command, **_options):
        self.assertEqual(command, [str(self.folder / 'Steam' / 'steam.exe'), '-shutdown'])
        self.running[0] = False

    def press(self, *answer, seamless=False):
        """The button, with these games switched on in the window. Returns the message."""
        self.answer = answer
        self.app.messagebox.reset_mock()
        steam_ui.add(self.app, seamless)
        if getattr(self.app, 'steam_adding', False):
            self.app.ui_calls.get(timeout=20)()
        calls = self.app.messagebox.showinfo.call_args_list + self.app.messagebox.showerror.call_args_list
        self.assertLessEqual(len(calls), 1)
        return calls[0].args[1] if calls else None

    def names(self, config=None):
        return [entry[1] for entry in listed(steam.read(config or self.config))]

    def test_added_while_steam_runs(self):
        self.running[0] = True
        said = self.press('Bloodborne')
        self.assertEqual(self.asked, [({'Bloodborne': False, 'Bloodborne BETA': False}, True)])
        self.assertEqual(said, 'Bloodborne is in your Steam library. It starts with the settings saved in this launcher.')
        self.assertEqual((self.names(), len(self.grid())), (['Bloodborne'], 4))
        self.popen.assert_called_once()
        self.startfile.assert_called_once_with('steam://open/games')
        self.app.collect.assert_called_once()
        self.app.messagebox.askyesno.assert_not_called()  # the window has said that Steam closes

    def test_both_then_one_out(self):
        self.assertIn('Bloodborne BETA is in your Steam library.', self.press('Bloodborne', 'Bloodborne BETA'))
        entries = listed(steam.read(self.config))
        self.assertEqual([entry[3] for entry in entries], ['', '--beta'])
        self.assertEqual({entry[2] for entry in entries}, {f'"{self.port}\\Play Bloodborne.exe"'})
        said = self.press('Bloodborne BETA')
        self.assertEqual(self.asked[-1], ({'Bloodborne': True, 'Bloodborne BETA': True}, False))
        self.assertTrue(said.endswith('Taken out of your Steam library: Bloodborne.'), said)
        self.assertEqual((self.names(), len(self.grid())), (['Bloodborne BETA'], 4))
        self.popen.assert_not_called()  # Steam was closed all the time, and stays so
        self.startfile.assert_not_called()

    def test_nothing_to_do_leaves_steam_alone(self):
        self.press('Bloodborne')
        self.running[0] = True
        before = steam.read(self.config)
        self.assertIn('Bloodborne is in your Steam library', self.press('Bloodborne'))
        self.popen.assert_not_called()
        self.assertEqual(steam.read(self.config), before)

    def test_nothing_chosen(self):
        self.running[0] = True
        self.assertIsNone(self.press())
        self.popen.assert_not_called()
        self.assertFalse(self.config.joinpath('shortcuts.vdf').exists())

    def test_back(self):
        self.running[0] = True
        self.answer = None
        steam_ui.add(self.app)
        self.app.collect.assert_not_called()
        self.popen.assert_not_called()
        self.assertEqual(self.app.messagebox.method_calls, [])

    def test_steam_started_while_the_window_was_open(self):
        real = steam_ui.ask

        def ask(*arguments):
            self.running[0] = True
            return real(*arguments)
        with mock.patch.object(steam_ui, 'ask', ask):
            self.app.messagebox.askyesno.return_value = False
            self.assertIsNone(self.press('Bloodborne'))
            self.assertIn('Close Steam now?', self.app.messagebox.askyesno.call_args.args[1])
            self.popen.assert_not_called()
            self.assertEqual(self.names(), [])
            self.running[0] = False
            self.app.messagebox.askyesno.return_value = True
            self.press('Bloodborne')
        self.assertEqual(self.names(), ['Bloodborne'])

    def test_steam_does_not_close(self):
        self.running[0] = True
        self.popen.side_effect = None
        self.assertEqual(self.press('Bloodborne'), 'Steam did not close. Close it yourself and try again.')
        self.assertEqual((self.names(), self.grid()), ([], []))
        self.startfile.assert_not_called()

    def test_steam_is_back_before_the_list_is_written(self):
        """Started again by the player, or its own restart: it would write its old list over ours as it exits."""
        self.running[0], states = True, iter([True, True, False, True])
        with mock.patch.object(steam, 'steam_running', side_effect=lambda: next(states)):
            self.assertIn('Steam did not close', self.press('Bloodborne'))
        self.assertEqual(self.names(), [])

    def test_steam_changes_its_list_as_it_exits(self):
        self.config.joinpath('shortcuts.vdf').write_bytes(library(OTHER))
        self.running[0] = True

        def shut_down(*_arguments, **_options):
            self.config.joinpath('shortcuts.vdf').write_bytes(library(OTHER, LATIN))
            self.running[0] = False
        self.popen.side_effect = shut_down
        self.press('Bloodborne')
        self.assertEqual([entry[0] for entry in listed(steam.read(self.config))], [b'0', b'1', b'2'])
        self.assertTrue(steam.read(self.config).startswith(library(OTHER, LATIN)[:-2]))

    def test_one_account_cannot_be_read(self):
        """Named, untouched, and in the way of nobody else's."""
        broken = self.account('2000', library(OTHER)[:-30])
        last = self.account('3000')
        said = self.press('Bloodborne')
        self.assertIn('Steam account 2000: its list of games could not be read', said)
        self.assertIn('Bloodborne is in your Steam library', said)
        self.assertEqual((self.names(), self.names(last)), (['Bloodborne'], ['Bloodborne']))
        self.assertEqual(broken.joinpath('shortcuts.vdf').read_bytes(), library(OTHER)[:-30])
        self.assertEqual(sorted(os.listdir(broken)), ['shortcuts.vdf'])

    def test_a_full_drive_is_said_and_steam_opens_again(self):
        self.running[0] = True
        with mock.patch.object(textfile.os, 'replace', side_effect=FULL):
            self.assertIn('Could not add the game to Steam: ', self.press('Bloodborne'))
        self.startfile.assert_called_once_with('steam://open/games')
        self.assertEqual(self.names(), [])

    def test_no_steam(self):
        for folder in (None, self.folder / 'nothing'):
            with mock.patch.object(steam, 'steam_folder', return_value=folder):
                self.assertIn('Steam was not found on this PC', self.press('Bloodborne'))
        self.assertEqual(self.asked, [])

    def test_seamless_has_its_own_button(self):
        self.press('Bloodborne')
        asked, self.running[0] = len(self.asked), True
        said = self.press(seamless=True)
        self.assertEqual(said, 'Bloodborne Seamless co-op is in your Steam library. It starts with the settings saved '
                               'in this launcher.')
        self.assertIn('Close Steam now?', self.app.messagebox.askyesno.call_args.args[1])
        self.assertEqual((self.names(), len(self.grid()), len(self.asked)),
                         (['Bloodborne', 'Bloodborne Seamless co-op'], 8, asked))
        self.assertEqual(listed(steam.read(self.config))[1][3], '--seamless')
        self.app.seamless_saves_said.return_value = False
        self.assertIsNone(self.press(seamless=True))

    def test_only_one_play_only_one_game(self):
        two_play.program(self.port).unlink()
        self.press('Bloodborne')
        self.assertEqual(self.asked, [({'Bloodborne': False}, False)])

    def test_from_a_source_tree(self):
        with mock.patch.object(L, 'FROZEN', False):
            self.press('Bloodborne', 'Bloodborne BETA')
        script = Path(L.__file__).resolve()
        self.assertEqual([entry[3] for entry in listed(steam.read(self.config))],
                         [f'"{script}" --play', f'"{script}" --play --beta'])

    def test_every_language(self):
        for language in (code for code, _name in bbport_lang.LANGUAGE_NAMES if code):
            with self.subTest(language), mock.patch.object(L, 'LANG', language):
                self.press()
                said = self.press('Bloodborne', 'Bloodborne BETA')
                self.assertIn('Bloodborne BETA', said)
                said = self.press('Bloodborne')
                self.assertIn('Bloodborne BETA', said)
                self.assertNotIn('{', said)
                table = bbport_lang.table(language)
                for key in bbport_lang_steam.KEYS if language != 'en' else ():
                    self.assertTrue(table.get(key) and table[key] != key, key)
                    self.assertEqual(('{}' in key, '{beta}' in key), ('{}' in table[key], '{beta}' in table[key]), key)


# ---- the window ------------------------------------------------------------------------------------------------
def widgets(parent):
    return [widget for child in parent.winfo_children() for widget in (child, *widgets(child))]


def texts(parent):
    return [str(widget.cget('text')) for widget in widgets(parent) if 'text' in widget.keys() and widget.cget('text')]


class WindowTests(Folder):
    CLOSES, OFF = 'Steam closes for a moment and opens again.', 'To take a game out of the library, turn its switch off.'

    def setUp(self):
        super().setUp()
        self.root = tk.Tk()
        self.addCleanup(self.root.destroy)
        self.root.geometry('700x600+0+0')
        self.root.focus_force()  # a window over a hidden one gets no clicks, and one without the keyboard no keys
        self.root.update()
        (self.port / two_play.FOLDER).mkdir()
        two_play.program(self.port).write_bytes(b'MZ')
        for patcher in (mock.patch.object(L, 'LANG', 'en'), mock.patch.object(L, 'FROZEN', True),
                        mock.patch.object(L, 'PORT_DIR', self.port)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def ask(self, step, *there, closes=False):
        """The window with these games in the library, and what is done in it. (the names it answers, its texts)"""
        seen, failed = [], []

        def go():
            window = next(w for w in self.root.winfo_children() if isinstance(w, tk.Toplevel))
            window.update()
            seen.extend(texts(window))
            try:
                step(window)
            except BaseException as error:
                failed.append(error)
            if window.winfo_exists():  # never left waiting
                failed.append(AssertionError('the window is still open'))
                window.destroy()
        self.root.after(1, go)
        library = {game: game.name in there for game in steam_ui.games()}
        try:
            answer = steam_ui.ask(types.SimpleNamespace(root=self.root, px=round), library, closes)
        except IndexError:  # closed by go(), without an answer
            answer = None
        if failed:
            raise failed[0]
        return answer and [game.name for game, tick in answer.items() if tick], seen

    def test_the_first_time(self):
        chosen, seen = self.ask(lambda window: window.ok.invoke())
        self.assertEqual(chosen, ['Bloodborne'])  # the BETA is the player's own wish
        for text in ('Add to Steam', 'Bloodborne', 'PLAY ORIGINAL', 'Bloodborne BETA', 'PLAY BETA'):
            self.assertIn(text, seen)
        self.assertFalse([text for text in seen if self.CLOSES in text or self.OFF in text])

    def test_it_opens_with_what_is_in_the_library(self):
        ok = (lambda window: window.ok.invoke())
        for there in (['Bloodborne BETA'], ['Bloodborne'], ['Bloodborne', 'Bloodborne BETA']):
            chosen, seen = self.ask(ok, *there, closes=True)
            self.assertEqual(chosen, there)
            self.assertIn(f'{self.CLOSES} {self.OFF}', seen)

    def test_a_click_anywhere_on_the_card(self):
        def press(widget):
            widget.event_generate('<Button-1>')
            widget.event_generate('<ButtonRelease-1>')

        def click(window):
            pictures = [w for w in widgets(window) if w.winfo_class() == 'Label' and str(w.cget('image'))]
            line = next(w for w in widgets(window) if w.winfo_class() == 'Label' and w.cget('text') == 'PLAY BETA')
            switches = [w for w in widgets(window) if w.winfo_class() == 'TCheckbutton']
            beta, before = list(window.ticks.values())[1], str(pictures[1].cget('image'))
            for go, on in ((lambda: press(pictures[1]), True), (lambda: press(line), False), (switches[1].invoke, True)):
                go()
                self.assertEqual((beta.get(), str(pictures[1].cget('image')) != before), (on, on))  # its golden frame
            switches[0].invoke()
            window.ok.invoke()
        self.assertEqual(self.ask(click)[0], ['Bloodborne BETA'])

    def test_back(self):
        for step in (lambda w: w.back.invoke(), lambda w: w.event_generate('<Escape>'),
                     lambda w: w.tk.call('eval', w.protocol('WM_DELETE_WINDOW'))):
            self.assertIsNone(self.ask(step)[0])

    def test_enter_and_escape_do_not_reach_the_setup_guide(self):
        """Its last page has the button too, and turns its pages with both keys: Enter there is PLAY."""
        turned = []
        for key in ('<Return>', '<Escape>'):
            self.root.bind_all(key, turned.append)
        self.assertEqual(self.ask(lambda w: w.ok.event_generate('<Return>'))[0], ['Bloodborne'])
        self.assertIsNone(self.ask(lambda w: (w.back.focus_set(), w.update(), w.back.event_generate('<Return>')))[0])
        self.assertIsNone(self.ask(lambda w: w.ok.event_generate('<Escape>'))[0])
        self.assertEqual(turned, [])

    def test_only_one_play(self):
        two_play.program(self.port).unlink()
        chosen, seen = self.ask(lambda window: window.ok.invoke())
        self.assertEqual(chosen, ['Bloodborne'])
        self.assertFalse([text for text in seen if 'BETA' in text or 'ORIGINAL' in text])

    def test_without_the_launchers_art(self):
        with mock.patch.dict(art.PICTURES, {'p': mock.Mock(side_effect=OSError)}):
            self.assertEqual(self.ask(lambda window: window.ok.invoke())[0], ['Bloodborne'])


class PageTests(unittest.TestCase):
    """The button at the foot of the Play page's ready check."""

    def test_only_where_the_lines_leave_the_room(self):
        root = tk.Tk()
        self.addCleanup(root.destroy)
        root.geometry('420x260+0+0')
        app = L.Launcher.__new__(L.Launcher)
        app.root, app.ttk, app.px, app.add_to_steam = root, ttk, round, mock.Mock()
        card = ttk.Frame(root, padding=10)
        card.pack(fill='both', expand=True)
        line = ttk.Label(card, text='a line')
        line.pack(anchor='w')
        app.check_lines = {'one': (line, None)}
        with mock.patch.object(L, 'LANG', 'en'):
            row = app.steam_row(card)

        def shown():
            for _n in range(3):
                root.update()
            return bool(row.winfo_ismapped())
        self.assertTrue(shown())
        self.assertGreaterEqual(row.winfo_y(), line.winfo_y() + line.winfo_height())
        self.assertEqual(texts(row), ['Add to Steam', 'with icon and cover'])
        row.winfo_children()[0].invoke()
        app.add_to_steam.assert_called_once_with()
        line.configure(text='many lines\n' * 20)
        self.assertFalse(shown())
        line.configure(text='a line')
        self.assertTrue(shown())
        root.geometry('420x60')
        self.assertFalse(shown())


if __name__ == '__main__':
    unittest.main()
