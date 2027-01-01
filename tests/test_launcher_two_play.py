"""PLAY BETA and PLAY ORIGINAL (launcher/bbport_two_play.py): only the BETA's own button starts the new engine, every
other start is the original's and as it was; the preparation is the original's for both, but the files made for the
original engine reach only that one; the information window; the saves; the report; what an update does with the new
engine's folder; and, for both engines, a start in a folder with letters of another alphabet and what a start may
remove."""
from paths import ROOT
import codecs
import contextlib
import hashlib
import importlib.util
import io
import json
import os
import queue
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import tkinter as tk
from tkinter import ttk
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(ROOT / 'launcher'))
sys.path.insert(0, str(ROOT / 'scripts'))
import bbport_display as display  # noqa: E402
import bbport_help  # noqa: E402
import bbport_lang  # noqa: E402
import bbport_lang_two_play  # noqa: E402
import bbport_launcher_win as L  # noqa: E402
import bbport_news  # noqa: E402
import bbport_saves as saves  # noqa: E402
import bbport_two_play as two_play  # noqa: E402
import bbport_update  # noqa: E402
import bbport_yharnam  # noqa: E402
import patches  # noqa: E402

BETA, ORIGINAL = two_play.BETA, two_play.ORIGINAL
ELSEWHERE = r'E:\somewhere\else\bb-probe.exe'
OURS = str(L.PORT_DIR / 'bin-new-engine' / 'bb-probe.exe')


class ChoiceTests(unittest.TestCase):
    def environment(self, engine, extra=f'BB_PROBE={ELSEWHERE} BB_OTHER=1', own=None):
        settings = {**L.APP_DEFAULTS, 'extra_env': extra}
        with mock.patch.dict(os.environ, {'BB_PROBE': own} if own else {}):
            if not own:
                os.environ.pop('BB_PROBE', None)
            env = L.game_environment(settings, dict(L.INI_DEFAULTS), engine)
        self.assertEqual(settings['extra_env'], extra)
        return env

    def test_the_beta_has_the_new_engine(self):
        for extra, own in ((f'BB_PROBE={ELSEWHERE}', None), ('', ELSEWHERE), ('', None)):
            self.assertEqual(self.environment(BETA, extra, own)['BB_PROBE'], OURS)

    def test_the_original_is_the_start_without_the_buttons(self):
        for extra, own in ((f'BB_PROBE={ELSEWHERE} BB_OTHER=1', None), ('', ELSEWHERE), ('', None)):
            self.assertEqual(self.environment(ORIGINAL, extra, own), self.environment(None, extra, own))

    def test_the_original_is_never_the_new_engine(self):
        for extra, own in ((f'BB_PROBE={OURS}', None), (f'bb_probe={OURS.upper()}', None), ('', OURS)):
            env = self.environment(ORIGINAL, extra, own)
            self.assertEqual([name for name in env if name.upper() == 'BB_PROBE'], [])

    def test_everything_else_is_the_same(self):
        beta, original = self.environment(BETA, ''), self.environment(ORIGINAL, '')
        self.assertEqual({k: v for k, v in beta.items() if k != 'BB_PROBE' and not k.startswith('BB_BETA_')}, original)

    def test_only_with_the_new_engine_beside_bin(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertIsNone(two_play.new_engine(folder))
            program = Path(folder) / 'bin-new-engine' / 'bb-probe.exe'
            program.parent.mkdir()
            self.assertIsNone(two_play.new_engine(folder))
            program.write_bytes(b'')
            self.assertEqual(two_play.new_engine(folder), program)


class BetaWindowTests(unittest.TestCase):
    """The launcher puts the original's window in its place; the new engine is told where its own one goes (BB_BETA_*)."""
    MAIN = display.Monitor('\\\\.\\DISPLAY1', (0, 0, 2560, 1440), (0, 0, 2560, 1392), True)
    LEFT = display.Monitor('\\\\.\\DISPLAY2', (-1920, 100, 0, 1180), (-1920, 100, 0, 1180), False)

    def told(self, output='1280x720', **given):
        settings = {**L.APP_DEFAULTS, 'fullscreen': False, 'borderless_fullscreen': False, **given}
        clean = {name: value for name, value in os.environ.items() if not name.startswith('BB_')}
        with mock.patch.object(display, 'monitors', return_value=[self.MAIN, self.LEFT]), \
                mock.patch.dict(os.environ, clean, clear=True):
            beta, original = ({name[8:]: value for name, value in L.game_environment(
                settings, dict(L.INI_DEFAULTS, output_res=output), engine).items() if name.startswith('BB_BETA_')}
                for engine in (BETA, ORIGINAL))
        self.assertEqual(original, beta if 'extra_env' in given else {})  # Extra variables are for every start
        return beta

    def test_the_monitor(self):
        for device, told in ((self.LEFT.device, {'MONITOR': '-1920,100,1920,1080'}), (self.MAIN.device, {}), ('', {}),
                             ('\\\\.\\DISPLAY9', {})):  # gone: the main one
            self.assertEqual(self.told(fullscreen=True, game_monitor=device), told, device)

    def test_borderless(self):
        self.assertEqual(self.told(borderless_fullscreen=True), {'BORDERLESS': '1'})
        self.assertEqual(self.told(borderless_fullscreen=True, fullscreen=True), {})  # Fullscreen wins, as with the original

    def test_the_size_of_a_window(self):
        for settings, size in (({}, '1280x720'), ({'window_size': 'custom', 'window_custom': '1600x900'}, '1600x900'),
                               ({'window_size': 'last', 'window_last': '1700x950'}, '1700x950')):
            self.assertEqual(self.told(**settings), {'WINDOW': size})
        self.assertEqual(self.told(window_size='game'), {})  # as the game opens it
        self.assertEqual(self.told(fullscreen=True), {})

    def test_a_window_fits_its_monitor(self):
        """As the launcher places the original's: with its frame inside the work area, in the same shape."""
        width, height = map(int, self.told('2560x1440')['WINDOW'].split('x'))
        self.assertLess(height, 1392)
        self.assertAlmostEqual(width / height, 16 / 9, delta=0.01)
        left = self.told('2560x1440', game_monitor=self.LEFT.device)
        self.assertLess(int(left['WINDOW'].split('x')[1]), 1080)

    def test_typed_by_hand_it_stays(self):
        self.assertEqual(self.told(extra_env='BB_BETA_WINDOW=800x600'), {'WINDOW': '800x600'})


class SteerTests(unittest.TestCase):
    """run.py's process: the BETA is prepared as the original is and started in its place at the end."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.port = Path(folder.name)
        two_play.program(self.port).parent.mkdir()
        two_play.program(self.port).touch()
        self.started = []
        started = self.started

        class Popen:  # in place of the real one: nothing is started
            def __init__(self, args, *rest, **options):
                started.append((args, os.environ.get('BB_PROBE')))
                self.args, self.returncode, self.pid = args, 7, 1

            def __enter__(self):
                return self

            def __exit__(self, *_error):
                pass

            def communicate(self, _input=None, timeout=None):
                return None, None

            def poll(self):
                return self.returncode

            def wait(self, timeout=None):
                return self.returncode
        for patch in (mock.patch.object(subprocess, 'Popen', Popen), mock.patch.dict(os.environ),
                      mock.patch.object(subprocess, 'run', subprocess.run)):
            patch.start()
            self.addCleanup(patch.stop)
        os.environ.pop('BB_PROBE', None)
        self.popen, self.run = Popen, subprocess.run

    def run_py(self):
        """What run.py does: a look-up beside bin's program, then the game (with a backup after it, or without)."""
        probe = str(self.port / 'bin' / 'bb-probe.exe')
        import bbport_exit_backup
        self.before = os.environ.get('BB_PROBE')
        codes = [subprocess.run(['tasklist', '/NH']).returncode,
                 subprocess.run([str(self.port / 'bin' / 'bb-gpu-capabilities.exe'), '--vram']).returncode,
                 subprocess.run([probe, 'boot-linked.bin', '--user', 'user']).returncode]
        with mock.patch.object(saves, 'backup', return_value=None), mock.patch('builtins.print'):
            codes.append(bbport_exit_backup.run_with_backup([probe, 'boot-linked.bin'], 'user'))
        return codes

    def test_the_beta(self):
        named = str(two_play.program(self.port))
        os.environ['BB_PROBE'] = named
        self.assertTrue(two_play.steer(self.port))
        self.assertEqual(self.run_py(), [7, 7, 7, 7])
        self.assertIsNone(self.before)  # run.py looks in bin for everything
        self.assertEqual(self.started, [
            (['tasklist', '/NH'], None),
            ([str(self.port / 'bin' / 'bb-gpu-capabilities.exe'), '--vram'], None),
            ([named, 'boot-linked.bin', '--user', 'user'], named),
            ([named, 'boot-linked.bin'], named)])

    def test_any_other_start_is_left_alone(self):
        for value in (None, ELSEWHERE, str(self.port / 'bbsc' / 'bbsc-launch.exe'), str(self.port / 'bin' / 'bb-probe.exe')):
            with self.subTest(value=value):
                os.environ.pop('BB_PROBE', None)
                if value:
                    os.environ['BB_PROBE'] = value
                self.assertFalse(two_play.steer(self.port))
                self.assertIs(subprocess.Popen, self.popen)
                self.assertIs(subprocess.run, self.run)
                self.assertEqual(os.environ.get('BB_PROBE'), value)


class PackTests(unittest.TestCase):
    """The files of the game that run.py changes for the original engine (two_play.PACKS): run.py's whole start with a
    small made-up game and the real mods.py. The scripts that make them only write what a pack holds."""
    MADE = {'quit_menu.py': ('msg/engus/menu.msgbnd.dcx', 'menu/optionsetting.gfx'),
            'rebirth.py': ('msg/engus/menu.msgbnd.dcx', 'script/talk/m21_00_00_00.talkesdbnd.dcx'),
            'bbsc_items.py': ('msg/engus/item.msgbnd.dcx',),
            'hud_layout.py': ('menu/fe.gfx',),
            'fov.py': ('param/gameparam/gameparam.parambnd.dcx',)}
    MENU, CAMERAS = 'msg/engus/menu.msgbnd.dcx', 'param/gameparam/gameparam.parambnd.dcx'
    # What the original engine gets; Rebirth's menu texts are made of Quit to Desktop's.
    ORIGINALS = {MENU: b'rebirth.py', 'script/talk/m21_00_00_00.talkesdbnd.dcx': b'rebirth.py',
                 'menu/optionsetting.gfx': b'quit_menu.py', 'msg/engus/item.msgbnd.dcx': b'bbsc_items.py'}

    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location('bbrun', ROOT / 'run.py')
        cls.run_py = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.run_py)

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        top = Path(folder.name).resolve()
        self.port, self.game, self.data = top / 'port', top / 'CUSA03173', top / 'data'
        self.own = {name: b'the game' for made in self.MADE.values() for name in made}
        remove = shutil.rmtree

        def rmtree(path, *rest, **options):  # nothing but this test's own goes, whatever run.py takes for its view
            self.assertIn(top, Path(path).parents)
            return remove(path, *rest, **options)
        within = mock.patch.object(shutil, 'rmtree', rmtree)
        within.start()
        self.addCleanup(within.stop)
        version = struct.pack('<4s4I', b'\0PSF', 0x101, 36, 44, 1) + struct.pack('<HHIII', 0, 0x204, 6, 8, 0) + \
            b'APP_VER\0' + b'01.09\0\0\0'
        files = {self.game / 'dvdroot_ps4' / name: content for name, content in self.own.items()}
        files.update({self.game / 'eboot.bin': b'no eboot', self.game / 'sce_sys/param.sfo': version,
                      self.game / 'sce_module/libc.prx': b'', self.data / 'bbport.ini': b'rebirth=1\n',
                      two_play.program(self.port): b'', self.port / 'bin/bb-probe.exe': b''})
        for path, content in files.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
        self.scripts, self.engines, self.groups = [], [], set()
        self.real, self.more = {'mods.py'}, {}
        test, real = self, subprocess.Popen

        class Popen:  # real for mods.py only (self.real)
            def __init__(self, args, *_rest, **_options):
                self.args, self.returncode, self.said, self.pid = args, 0, (b'', b''), 1
                name = Path(args[0]).name if args[0] != sys.executable else Path(args[1]).name
                if name == 'bb-probe.exe':
                    view = Path(args[args.index('--app0') + 1])
                    files = {str(Path(folder, file).relative_to(view / 'dvdroot_ps4')).replace(os.sep, '/'):
                             Path(folder, file).read_bytes()
                             for folder, _folders, names in os.walk(view / 'dvdroot_ps4', followlinks=True)
                             for file in names}
                    env = {key: value for key, value in os.environ.items() if key != 'BB_PROBE'}
                    test.engines.append((args[0], view, files, env))
                elif name in test.real:
                    process = real(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                    self.said = process.communicate()
                    self.returncode = process.returncode
                else:
                    test.scripts.append(name)
                    for file in test.MADE.get(name, ()) if '--out' in args else ():
                        target = Path(args[args.index('--out') + 1]) / 'dvdroot_ps4' / file
                        target.parent.mkdir(parents=True, exist_ok=True)
                        target.write_bytes(name.encode())

            def __enter__(self):
                return self

            def __exit__(self, *_error):
                pass

            def communicate(self, _input=None, timeout=None):
                return self.said

            def poll(self):
                return self.returncode
        self.popen, self.run = Popen, subprocess.run
        before = os.getcwd()
        self.addCleanup(os.chdir, before)

    def start(self, engine):
        """One start with that button: (the folder the engine reads the game from, its files that are not the game's
        own, the engine's environment)."""
        env = {name: value for name, value in os.environ.items() if not name.startswith('BB_')}
        env.update(BB_GAME_DIR=str(self.game), BB_DATA_DIR=str(self.data), BB_SKIP_GAME_CHECK='1', BB_DISCORD='0',
                   **self.more)
        self.scripts.clear()
        with contextlib.ExitStack() as stack:
            for patch in (mock.patch.dict(os.environ, two_play.choose(env, engine, self.port), clear=True),
                          mock.patch.object(subprocess, 'Popen', self.popen),
                          mock.patch.object(subprocess, 'run', self.run),
                          mock.patch.object(sys, 'argv', ['run.py']), mock.patch.object(sys, 'path', list(sys.path)),
                          mock.patch.object(self.run_py, 'hold_game_mutex', return_value=True),
                          mock.patch.object(self.run_py, 'eboot_image', return_value=b''),
                          mock.patch.object(self.run_py, 'find_executable',
                                            return_value=self.port / 'bin/bb-probe.exe'),
                          mock.patch.object(patches, 'image_groups', return_value=self.groups),
                          contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO())):
                stack.enter_context(patch)
            two_play.steer(self.port)
            self.assertEqual(self.run_py.main(), 0)
        program, view, files, env = self.engines.pop()
        self.assertEqual(Path(program).parent.name, two_play.FOLDER if engine == BETA else 'bin')
        self.assertEqual(self.engines, [])
        return view, {name: content for name, content in files.items() if self.own.get(name) != content}, env

    def mod(self):
        for name, content in {self.MENU: b'the mod', 'chr/new.bin': b'the mod'}.items():
            path = self.data / 'mods' / 'A mod' / 'dvdroot_ps4' / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)

    def test_the_beta_gets_the_games_own_files(self):
        view, changed, env = self.start(BETA)
        self.assertEqual((view, changed), (self.game, {}))  # the game folder itself: nothing to put in place
        self.assertEqual([name for name in self.scripts if name in self.MADE], [])
        view, changed, other = self.start(ORIGINAL)
        self.assertEqual((view.parent, changed), (self.data / 'out', self.ORIGINALS))
        self.assertEqual(env, other)
        self.assertEqual((self.data / 'bbport.ini').read_bytes(), b'rebirth=1\n')

    def test_the_players_mods_are_in_both(self):
        self.mod()
        _view, changed, _env = self.start(BETA)
        self.assertEqual(changed, {self.MENU: b'the mod', 'chr/new.bin': b'the mod'})
        _view, changed, _env = self.start(ORIGINAL)
        self.assertEqual(changed, {**self.ORIGINALS, self.MENU: b'the mod', 'chr/new.bin': b'the mod'})

    def test_one_after_the_other(self):
        """Whatever a start left in out, also where Windows would not let it go."""
        self.mod()
        (self.data / 'bbport.ini').write_text('fov=55\n', encoding='utf-8')
        first = {engine: self.start(engine)[1] for engine in (BETA, ORIGINAL)}
        for keeps in (False, True):
            for engine in (ORIGINAL, BETA, BETA, ORIGINAL, ORIGINAL, BETA):
                remove = shutil.rmtree

                def rmtree(path, *rest, **options):
                    if not keeps or Path(path).name not in two_play.PACKS:
                        remove(path, *rest, **options)
                with self.subTest(engine=engine, keeps=keeps), mock.patch.object(shutil, 'rmtree', rmtree):
                    self.assertEqual(self.start(engine)[1], first[engine])

    def test_a_wide_screen_and_a_field_of_view(self):
        """The new engine reads both settings itself and widens the game's own menus and cameras: not twice."""
        self.groups = set(patches.PATCH_GROUPS)
        wide = {'menu/fe.gfx': b'hud_layout.py'}
        for fov, field in (('43', {}), ('55', {self.CAMERAS: b'fov.py'})):
            with self.subTest(fov=fov):
                (self.data / 'bbport.ini').write_text(f'output_res=2560x1080\nupscaler=fsr3\nfov={fov}\n',
                                                      encoding='utf-8')
                self.assertEqual(self.start(BETA)[1], {})
                self.assertEqual(self.start(ORIGINAL)[1], {**self.ORIGINALS, **wide, **field})
        self.mod()  # and one with cameras of its own, which are the player's wish
        path = self.data / 'mods' / 'A mod' / 'dvdroot_ps4' / self.CAMERAS
        path.parent.mkdir(parents=True)
        path.write_bytes(b'the mod')
        mod = {name: b'the mod' for name in (self.MENU, 'chr/new.bin', self.CAMERAS)}
        self.assertEqual(self.start(BETA)[1], mod)
        self.assertEqual(self.start(ORIGINAL)[1], {**self.ORIGINALS, **wide, **mod})

    def test_a_faulty_line_in_a_patch_file_of_the_players_own(self):
        """Until 1.9.10 it ended the start with both buttons. Now the game starts with all the other patches."""
        self.real.add('patches.py')  # run.py's own call of it, on a blank image of the game's size
        self.more['BB_FORCE_PATCHES'] = '1'
        header = bytearray(0x2000)
        struct.pack_into('<Q', header, 0x20, 0x40)
        struct.pack_into('<HH', header, 0x36, 56, 1)
        struct.pack_into('<IIQQQQQQ', header, 0x40, 1, 5, 0x1000, 0, 0, 0x1000, 0x6000000, 0x1000)
        for folder in ('out', 'patches'):
            (self.data / folder).mkdir()
        (self.data / 'out' / 'eboot.elf').write_bytes(header)

        def own(*lines):
            (self.data / 'patches' / 'own.xml').write_text('<Patch>' + ''.join(
                f'<Metadata Name="{number}" AppVer="01.09" isEnabled="true"><PatchList><Line Type="bytes" '
                f'Address="0x401000" Value="AB{number}0"/>{line}</PatchList></Metadata>'
                for number, line in enumerate(lines)) + '</Patch>')
        made = self.data / 'out' / 'patches.bin'
        for engine in (BETA, ORIGINAL):
            own('', '')
            self.start(engine)
            good = made.read_bytes()
            self.assertEqual((good.count(b'\xab\x00'), good.count(b'\xab\x10')), (1, 1))
            for fault in ('Type="bytes" Address="0x401000"', 'Type="bytes" Address="0x401000" Value=""',
                          'Type="bytes32" Address="0x401000" Value="-1"', 'Type="bytes" Value="90"',
                          'Type="bytes16" Address="0x401000" Value="0x12345"',
                          'Type="bytes64" Address="0x401000" Value="jump"'):
                with self.subTest(engine=engine, fault=fault):
                    made.unlink()
                    own('', '', f'<Line {fault}/>')
                    self.start(engine)  # its engine was started
                    self.assertEqual(made.read_bytes(), good)

    def test_run_pys_other_commands_are_as_they_were(self):
        for command in (['Bloodborne.exe', '--script', 'bbsc_items.py', '--repair', r'C:\saves\SPRJ0005', '--backups',
                         r'C:\saves\rebirth'], ['bb-probe.exe', 'boot-linked.bin', '--app0', r'C:\Games\rebirth'],
                        ['python', 'prepare.py', r'C:\Games\rebirth', '--out', r'C:\port\out'], ['tasklist'], []):
            self.assertEqual(two_play.without_packs(command), command)

    def test_every_pack_of_run_py_is_decided_on(self):
        """A pack added to run.py later: does the new engine need the game's own files instead (PACKS)?"""
        source = (ROOT / 'run.py').read_text(encoding='utf-8')
        folders = dict(re.findall(r"^    (\w+) = out / '(\w+)'$", source, re.M))
        laid = {folders[name] for name in re.findall(r"'--layer', (\w+)", source)}
        self.assertEqual(laid, set(two_play.PACKS))


class SaveTests(unittest.TestCase):
    """The original engine keeps param.bin and icon0.png in SPRJ0005.sce_sys beside the save, the new one inside."""

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.save = Path(self.folder.name) / 'savedata' / '1' / 'CUSA00207' / 'SPRJ0005'
        (self.save / 'sce_sys').mkdir(parents=True)
        self.beside = self.save.with_name('SPRJ0005.sce_sys')
        for name in ('userdata0000', 'userdata0010', 'backup0000'):
            (self.save / name).write_bytes(name.encode() * 40)
        (self.save / 'sce_sys' / 'param.bin').write_bytes(b'p' * 1328)
        (self.save / 'sce_sys' / 'icon0.png').write_bytes(b'picture')
        os.utime(self.save / 'sce_sys' / 'param.bin', (1_000_000_000, 1_000_000_000))

    def files(self):
        return {p.relative_to(self.folder.name).as_posix(): (hashlib.sha256(p.read_bytes()).digest(), p.stat().st_mtime_ns)
                for p in Path(self.folder.name).rglob('*') if p.is_file()}

    def fill(self):
        before = self.files()
        added = two_play.complete_save(self.folder.name)
        after = self.files()
        self.assertEqual({k: after.get(k) for k in before}, before)  # nothing that was there changed
        self.assertEqual({Path(k).name for k in after if k not in before}, set(added))
        return added

    def test_what_is_missing_is_copied(self):
        self.assertEqual(self.fill(), ['param.bin', 'icon0.png'])
        self.assertEqual((self.beside / 'param.bin').read_bytes(), b'p' * 1328)
        self.assertEqual((self.beside / 'param.bin').stat().st_mtime, 1_000_000_000)
        self.assertEqual(self.fill(), [])

    def test_what_is_there_stays(self):
        self.beside.mkdir()
        (self.beside / 'param.bin').write_bytes(b'own')
        self.assertEqual(self.fill(), ['icon0.png'])
        self.assertEqual((self.beside / 'param.bin').read_bytes(), b'own')

    def test_a_file_of_another_size_is_not_taken(self):
        (self.save / 'sce_sys' / 'param.bin').write_bytes(b'short')
        self.assertEqual(self.fill(), ['icon0.png'])

    def test_no_save_no_folder(self):
        for path in self.save.glob('userdata*'):
            path.unlink()
        self.assertEqual(self.fill(), [])
        self.assertFalse(self.beside.exists())

    def test_the_line_for_the_log(self):
        self.assertEqual(two_play.completed_save(self.folder.name),
                         'Saves: param.bin, icon0.png added beside the save for the original engine')
        self.assertIsNone(two_play.completed_save(self.folder.name))
        with mock.patch.object(two_play, 'complete_save', side_effect=PermissionError('locked')):
            self.assertIn('locked', two_play.completed_save(self.folder.name))  # never stops a start

    def backups(self, app, *starts):
        window = L.Launcher.__new__(L.Launcher)
        window.app, said = app, []
        window.append, window.refresh_saves = said.append, lambda: None
        for beta in starts:
            L.Launcher.auto_backup(window, app, beta)
        return sorted((b.reason, b.label) for b in saves.backups(self.folder.name))

    def settings(self, **more):
        return {**L.APP_DEFAULTS, 'user_dir': self.folder.name, 'game_dir': '', **more}

    def test_the_betas_first_backup_has_a_name(self):
        """It is not one of the ten automatic ones that go one by one."""
        app = self.settings()
        self.assertEqual(self.backups(app, False), [('auto', '')])
        self.assertEqual(self.backups(app, True), [('auto', ''), ('auto', 'Before the first start of the BETA')])
        self.assertEqual(len(self.backups(app, True, False)), 2)  # nothing played since

    def test_a_start_of_the_beta_is_always_backed_up(self):
        app = self.settings(auto_backup=False, beta_backup=True)
        self.assertEqual(self.backups(app, False), [])
        self.assertEqual(self.backups(app, True), [('auto', '')])


    def test_a_hunter_of_the_first_beta_is_offered(self):
        """The Saves page of another edition: PLAY BETA of 1.9.10 kept it under CUSA00207 for every one."""
        window = L.Launcher.__new__(L.Launcher)
        window.normal_user_dir, window.ui_calls = lambda: Path(self.folder.name), queue.Queue()
        window.var = lambda _key, _store: types.SimpleNamespace(get=lambda: 'game')
        for seamless, first, extra in ((False, self.save, [('PLAY BETA of version 1.9.10', self.save)]), (False, None, []),
                                       (True, self.save, [('Your normal characters', mock.ANY)])):
            with mock.patch.object(saves, 'first_beta_dir', return_value=first), mock.patch.object(L, 'LANG', 'en'), \
                    mock.patch.object(saves, 'scan', return_value=[]) as scan:
                window.find_saves(lambda _found: None, seamless)
                window.ui_calls.get(timeout=10)()
            self.assertEqual(scan.call_args.kwargs['extra'], extra)


class Widget:
    def __init__(self):
        self.said = {}

    def configure(self, **options):
        self.said.update(options)

    def pack(self, *_a, **_o):
        pass


class PlayTests(unittest.TestCase):
    """The launcher's play(): which engine a start gets, and what a player who never presses PLAY BETA keeps."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.user = Path(folder.name)
        self.asked, self.environments, self.log = [], [], []
        self.answer = True

    def window(self, pair=True, **app):
        window = L.Launcher.__new__(L.Launcher)
        window.app = {**L.APP_DEFAULTS, 'user_dir': str(self.user), 'game_dir': 'game', **app}
        window.ini = dict(L.INI_DEFAULTS, upscaler='fsr3')
        window.process, window.fsr411_downloading = None, False
        variables = {}

        def var(key, store):
            value = window.app.get(key) if store == 'app' else window.ini.get(key)
            return variables.setdefault(key, types.SimpleNamespace(get=lambda: value, set=lambda _v: None))
        window.var = var
        for name in ('update_installing', 'account_name'):
            setattr(window, name, lambda: None)
        window.offline_only_on, window.save_settings, window.preflight = lambda: [], lambda: True, lambda: True
        for name in ('pad_stop', 'refresh_fsr411', 'refresh_saves', 'remember_game_start'):
            setattr(window, name, lambda: None)
        window.set_log = lambda text: self.log.clear()
        window.append = self.log.append
        window.log = types.SimpleNamespace(get=lambda *_a: ''.join(self.log))
        window.status, window.play_button, window.stop_button = Widget(), Widget(), Widget()
        window.root = types.SimpleNamespace(after=lambda *_a: None)
        window.setting = lambda key: 'stay'
        window.read_output = lambda *_a: None
        if pair:
            window.play_pair = types.SimpleNamespace(running=self.asked.append)
        return window

    def play(self, window, *engine, version='01.09'):
        def ask(_app):
            self.asked.append('window')
            return self.answer

        def popen(_command, env=None, **_options):
            self.environments.append(env)
            return types.SimpleNamespace()
        with mock.patch.object(two_play, 'ask', ask), mock.patch.object(L.subprocess, 'Popen', popen), \
                mock.patch.object(L, 'game_underway', return_value=False), \
                mock.patch.object(L, 'game_info', return_value=('Bloodborne', version)), \
                mock.patch.object(L, 'start_problem', return_value=None), \
                mock.patch.object(L, 'misplaced_saves', return_value=(None, None)), \
                mock.patch.object(L, 'GameJob', lambda _p: None), \
                mock.patch.object(L.textfile, 'REPAIRS', []), \
                mock.patch.object(L.display, 'Placer', lambda *_a: types.SimpleNamespace(start=lambda: None)), \
                mock.patch.dict(os.environ):
            os.environ.pop('BB_PROBE', None)
            window.process = None
            L.Launcher.play(window, *engine)
        return self.environments[-1] if self.environments else None

    def test_without_a_button_it_is_the_original(self):
        """The setup guide's PLAY and the start after a sign-in name no engine."""
        window = self.window()
        for engine in ((), (None,), (ORIGINAL,)):
            self.assertNotIn('BB_PROBE', self.play(window, *engine))
        self.assertEqual(self.asked, [ORIGINAL] * 3)  # no information window

    def test_a_player_who_never_presses_it_keeps_everything(self):
        """Settings, log and environment: as with the one PLAY."""
        one, two = self.window(pair=False), self.window()
        settings = dict(two.app)
        with mock.patch.object(two_play, 'complete_save', side_effect=AssertionError):
            before, log = self.play(one), list(self.log)
            self.assertEqual(self.play(two, ORIGINAL), before)
        self.assertEqual(self.log, log)
        self.assertEqual(two.app, settings)

    def test_the_beta_is_explained_once(self):
        window = self.window()
        self.answer = False
        self.assertIsNone(self.play(window, BETA))  # back: nothing started
        self.assertNotIn('beta_told', window.app)
        self.answer = True
        for _start in range(2):
            self.assertEqual(self.play(window, BETA)['BB_PROBE'], OURS)
        self.assertEqual(self.asked, ['window', 'window', BETA, BETA])
        self.assertEqual(self.log[0], two_play.LOG_LINE + '\n')

    def test_another_version_of_the_game(self):
        """The new engine is made for 1.09: with another one PLAY BETA says so and starts nothing. PLAY ORIGINAL starts."""
        window, said = self.window(), []
        window.messagebox = types.SimpleNamespace(showinfo=lambda _t, text: said.append(text))
        for version, starts in (('01.00', False), ('01.08', False), ('?', True), ('01.09', True)):
            self.environments.clear()
            said.clear()
            self.assertEqual(bool(self.play(window, BETA, version=version)), starts)
            self.assertEqual(said, [] if starts else
                             ['The new engine needs version 1.09 of the game. Please use PLAY ORIGINAL.'])
            self.assertTrue(self.play(window, ORIGINAL, version=version))
        with mock.patch.object(L, 'game_info', return_value=None):
            self.assertIsNone(two_play.refusal('nowhere'))
        self.assertEqual(self.asked.count('window'), 1)  # not before a start that is refused

    def test_after_the_beta_the_original_finds_the_save_complete(self):
        window, calls = self.window(beta_told=True), []
        with mock.patch.object(two_play, 'complete_save', side_effect=lambda *a: calls.append(a) or []):
            self.play(window, BETA)
            self.assertEqual(calls, [])
            self.play(window, ORIGINAL)
        self.assertEqual(calls, [(self.user, 'game')])

    def test_the_beta_does_not_ask_for_amd_fsr(self):
        """Where the card has no FSR 4.1, the new engine takes FSR 3.1."""
        window = self.window(beta_told=True)
        window.ini['upscaler'] = 'fsr411'
        with mock.patch.object(L.bbport_fsr41, 'query', side_effect=AssertionError):
            self.assertEqual(self.play(window, BETA)['BB_PROBE'], OURS)

    def test_the_beta_never_plays_seamless(self):
        window = self.window(beta_told=True, online=True, online_pool='seamless', supermedo_npid='a', supermedo_pass='b')
        window.account_name = lambda: 'a'
        with mock.patch.object(L, 'BBSC_LAUNCH', Path(sys.executable)):
            env = self.play(window, BETA)
        self.assertEqual((env['BB_PROBE'], env['BB_SHADNET_SERVER']), (OURS, L.SUPERMEDO_SERVER))

    def test_the_status_line_while_the_beta_runs(self):
        window = self.window()
        for engine, running in ((ORIGINAL, False), (None, False), (BETA, True)):
            window.engine, window.status = engine, Widget()
            window.app['on_play'] = 'stay'
            L.Launcher.game_line(window, 'new engine: the new engine, beta 1\n')
            self.assertEqual('text' in window.status.said, running)

    def test_clear_the_shader_cache_of_both(self):
        window = self.window(cache_dir=str(self.user / 'own'))
        window.game_running, said = lambda: False, []
        window.messagebox = types.SimpleNamespace(showinfo=lambda *a: said.append(a), showerror=None)
        folders = [self.user / 'own' / 'cache', self.user / 'own' / two_play.CACHE, self.user / two_play.CACHE]
        for folder in folders:
            (folder / 'deep').mkdir(parents=True)
            (folder / 'deep' / 'file').write_bytes(b'x')
        keep = self.user / 'savedata'
        keep.mkdir()
        L.Launcher.clear_cache(window)
        self.assertEqual(([f.exists() for f in folders], keep.exists(), len(said)), ([False] * 3, True, 1))


class SteamEntryTests(unittest.TestCase):
    """Play Bloodborne.exe --beta, "Bloodborne BETA" in the Steam library: PLAY BETA without the launcher's window."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.port, self.user, self.game = (Path(folder.name) / name for name in ('port', 'user', 'game'))
        for path in (two_play.program(self.port), self.game / 'eboot.bin'):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b'')
        self.saved = self.port / 'settings.json'
        self.settings = {**L.APP_DEFAULTS, 'game_dir': str(self.game), 'user_dir': str(self.user), 'beta_told': True,
                         'beta_backup': True}
        for patcher in (mock.patch.multiple(L, PORT_DIR=self.port, DATA_DIR=self.port, CONFIG_FILE=self.saved, LANG='en'),
                        mock.patch.dict(os.environ, {'BB_CONFIG': str(self.port / 'bbport.ini')}),
                        mock.patch.object(L, 'game_info', return_value=('Bloodborne', '01.09')),
                        mock.patch.object(L, 'attach_stdio'), mock.patch.object(L, 'game_underway', return_value=False),
                        mock.patch.object(L.textfile, 'REPAIRS', [])):
            patcher.start()
            self.addCleanup(patcher.stop)
        os.environ.pop('BB_PROBE', None)

    def start(self, engine=BETA, upscaler='fsr3', **settings):
        """play_without_window: (the game's environment, the lines of its log, the calls of the backups)."""
        settings = {**self.settings, **settings}
        self.saved.write_text(json.dumps(settings), encoding='utf-8')
        process = mock.Mock(stdout=io.BytesIO(b'Game\n'))
        process.wait.return_value = 0
        with mock.patch.object(L, 'load_ini', return_value=(dict(L.INI_DEFAULTS, upscaler=upscaler), [])), \
                mock.patch.object(L, 'save_ini'), mock.patch.object(L.display, 'Placer'), \
                mock.patch.object(L.trophies, 'Tracker'), mock.patch.object(L, 'remember_window'), \
                mock.patch.object(L.saves, 'backup') as first, mock.patch.object(L.saves, 'auto_backup') as usual, \
                mock.patch.object(L.subprocess, 'Popen', return_value=process) as started:
            self.assertEqual(L.play_without_window(settings, *([engine] if engine else [])), 0)
        log = (self.user / 'last_run.log').read_text(encoding='utf-8').splitlines()
        return started.call_args.kwargs['env'], log, (first.call_args_list, usual.call_args_list)

    def test_it_starts_the_new_engine(self):
        env, log, (first, usual) = self.start()
        self.assertEqual(env['BB_PROBE'], str(two_play.program(self.port)))
        self.assertEqual(log[0], two_play.LOG_LINE)  # the report and the Help page know whose log it is
        self.assertEqual((len(first), len(usual)), (0, 1))
        env, log, _backups = self.start(None)
        self.assertNotIn('BB_PROBE', env)
        self.assertNotIn(two_play.LOG_LINE, log)

    def test_the_saves_before_it(self):
        """As with the button: always backed up, the first one by name; what the original needs is made before that one."""
        _env, _log, (first, usual) = self.start(auto_backup=False, beta_backup=False)
        self.assertEqual((first[0].kwargs['label'], usual), ('Before the first start of the BETA', []))
        self.assertTrue(json.loads(self.saved.read_text(encoding='utf-8'))['beta_backup'])
        self.assertEqual(len(self.start(auto_backup=False)[2][1]), 1)
        self.assertEqual(self.start(None, auto_backup=False)[2], ([], []))
        with mock.patch.object(two_play, 'completed_save', return_value='Saves: x') as completed:
            self.assertNotIn('Saves: x', self.start()[1])
            completed.assert_not_called()
            self.assertIn('Saves: x', self.start(None)[1])

    def test_no_seamless_and_no_question_about_amd_fsr(self):
        with mock.patch.object(L.bbport_fsr41, 'query', side_effect=AssertionError):
            env = self.start(upscaler='fsr411', online=True, online_pool='seamless', supermedo_npid='a',
                             supermedo_pass='b')[0]
        self.assertEqual((env['BB_PROBE'], env['BB_SHADNET_SERVER']), (str(two_play.program(self.port)), L.SUPERMEDO_SERVER))

    def main(self, *arguments, result=0, **settings):
        """main() with these arguments: (play_without_window's calls, the launcher's window or None)."""
        settings = {**self.settings, **settings}
        self.saved.write_text(json.dumps(settings), encoding='utf-8')
        window, root = mock.Mock(), mock.Mock()
        root.after.side_effect = lambda _ms, call: call()
        with mock.patch.object(sys, 'argv', ['Bloodborne.exe', *arguments]), mock.patch.object(L, 'FROZEN', False), \
                mock.patch.object(L, 'load_settings', return_value=settings), \
                mock.patch.object(L, 'start_problem', return_value=None), mock.patch('tkinter.messagebox.showerror'), \
                mock.patch.object(L.updater, 'underway', return_value=False), \
                mock.patch.object(L, 'restore_benchmark_backup'), mock.patch.object(L, 'one_launcher', return_value=True), \
                mock.patch.object(L, 'bring_to_front_on_request'), mock.patch.object(tk, 'Tk', return_value=root), \
                mock.patch.object(L, 'play_without_window', return_value=result) as play, \
                mock.patch.object(L, 'Launcher', return_value=window) as opened, contextlib.suppress(SystemExit):
            L.main()
        return [call.args[1:] for call in play.call_args_list], window if opened.called else None

    def test_only_its_own_word_starts_the_beta(self):
        self.assertEqual(self.main('--play', '--beta'), ([(BETA,)], None))
        self.assertEqual(self.main('--play'), ([(None,)], None))
        self.assertEqual(self.main('--play', beta_told=False), ([(None,)], None))  # the original has nothing to say

    def test_what_has_to_be_asked_opens_the_launcher_and_presses_its_button(self):
        online = {'online': True, 'online_pool': 'supermedo', 'supermedo_npid': '', 'supermedo_pass': ''}
        for settings in ({'beta_told': False}, online):
            calls, window = self.main('--play', '--beta', **settings)
            self.assertEqual(calls, [])
            window.play.assert_called_once_with(BETA)
        with mock.patch.object(L, 'game_info', return_value=('Bloodborne', '01.00')):
            calls, window = self.main('--play', '--beta')
        self.assertEqual((calls, window.play.call_args.args), ([], (BETA,)))
        _calls, window = self.main('--play', **online)
        window.play.assert_called_once_with(None)

    def test_after_an_error(self):
        _calls, window = self.main('--play', '--beta', result=5)
        window.show.assert_called_once_with('help')
        window.after_exit.assert_called_once_with(5, always=True)
        self.assertEqual(window.engine, BETA)  # whose log Help reads
        for arguments, page in ((('--play', '--beta'), []), (('--play',), ['help'])):  # it has said it itself
            _calls, window = self.main(*arguments, result=two_play.TOLD)
            self.assertEqual([call.args[0] for call in window.show.call_args_list], page)

    def test_without_the_new_engine(self):
        """Taken by an antivirus: no notice and no question before a start that ends with run.py's own words for it."""
        two_play.program(self.port).unlink()
        self.assertEqual(self.main('--play', '--beta', result=1, beta_told=False)[0], [(BETA,)])

    def test_a_second_click_brings_its_window_to_the_front(self):
        windows = {1: None, 2: 0x22}
        with mock.patch.object(L.bench, 'game_pids', side_effect=lambda name='bb-probe.exe': {
                'bb-probe.exe': [1], two_play.WINDOW: [2]}[name]), \
                mock.patch.object(L.bench, 'game_window', side_effect=windows.get), \
                mock.patch.object(L.ctypes, 'windll') as windll:
            windll.user32.IsIconic.return_value = 0
            self.assertTrue(L.front_game_window())
        windll.user32.SetForegroundWindow.assert_called_once_with(0x22)


class LogTests(unittest.TestCase):
    """What the launcher says after a BETA that ended with an error (its report: test_launcher_report)."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.log = Path(folder.name) / 'last_run.log'

    def after_exit(self, code, text, engine=BETA):
        said = []
        window = bbport_help.HelpMixin()
        window.engine, window.app = engine, {'user_dir': str(self.log.parent), 'game_dir': ''}
        window.messagebox = types.SimpleNamespace(showinfo=lambda _t, text: said.append(text),
                                                  askyesno=lambda _t, text: said.append(text))
        self.log.write_text(text, encoding='utf-8')
        window.after_exit(code)
        return said

    def test_a_crash_of_the_beta_names_the_way_out(self):
        said = self.after_exit(3221225477, 'PLAY BETA: x\nnew engine: ErrorDeviceLost\n')
        self.assertEqual(len(said), 1)
        for word in ('0xC0000005', 'PLAY ORIGINAL', 'Report'):
            self.assertIn(word, said[0])
        # It said itself what is missing: nothing more, whatever the launcher's own lines hold.
        self.assertEqual(self.after_exit(77, 'PLAY BETA: x\neboot.bin is not the 01.09 build\n'), [])
        self.assertEqual(self.after_exit(3221225477, 'Game\n', ORIGINAL), [])  # as before: no known cause

    def test_the_known_causes_come_from_the_launchers_lines_only(self):
        # Most of the new engine's lines are not marked, and its log can be longer than what is read of the original's.
        text = 'PLAY BETA: x\nGame\nnew engine: 1\ndevice lost\n' + 'PermissionError\n' * 40_000
        with mock.patch.object(bbport_help, 'hints_for_game', return_value=[]) as hints:
            self.after_exit(5, text)
            self.after_exit(5, text, ORIGINAL)
        self.assertEqual([call.args[0] for call in hints.call_args_list], ['PLAY BETA: x\nGame\n', text[-400_000:]])
        self.log.unlink()
        self.assertEqual(two_play.before_it(self.log), '')

    def test_a_file_of_the_game_that_is_cut_off(self):
        line = ("the game's file dvdroot_ps4/chr/c2020.chrbnd.dcx is cut off: it has 4096 bytes of 8813. This copy of the "
                'game is damaged: a loading screen may never end. Copy the game again.\n')
        for text in ('PLAY BETA: x\nnew engine: 1\n' + line, 'PLAY BETA: x\nnew engine: 1\n' + 'x\n' * 300_000 + line):
            said = self.after_exit(1, text)
            self.assertEqual(len(said), 1)
            self.assertIn(bbport_help.TOPICS['game_files'][0], said[0])
        self.assertEqual(self.after_exit(1, line, ORIGINAL), [])  # the new engine's line only
        self.assertEqual(self.after_exit(0, 'PLAY BETA: x\n' + line), [])

    def test_the_betas_program_taken_by_an_antivirus(self):
        with mock.patch.dict(os.environ, BB_PROBE=str(two_play.program(self.log.parent))), \
                mock.patch.object(sys, 'stderr', io.StringIO()) as said, self.assertRaises(SystemExit) as stop:
            two_play.steer(self.log.parent)
        self.assertEqual(stop.exception.code, 1)
        self.assertEqual(bbport_help.hints_in_log(said.getvalue()), ['antivirus'])
        self.assertIn(two_play.FOLDER, said.getvalue())


class ButtonTests(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.addCleanup(self.root.destroy)
        self.pressed = []
        pause = mock.patch.object(two_play, 'PAUSE', 60)
        pause.start()
        self.addCleanup(pause.stop)
        self.pair = two_play.PlayButtons(self.root, round, self.pressed.append, lambda: self.pressed.append('stop'))
        self.beta, self.original = self.pair.buttons[BETA], self.pair.buttons[ORIGINAL]

    def look(self):
        return [(str(b.cget('text')), str(b.cget('state'))) for b in (self.beta, self.original)]

    def wait(self, seconds=0.12):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self.root.update()
            time.sleep(0.005)

    def test_each_names_its_engine(self):
        self.beta.invoke()
        self.original.invoke()
        self.assertEqual(self.pressed, [BETA, ORIGINAL])
        self.assertEqual(self.look(), [('PLAY BETA', 'normal'), ('PLAY ORIGINAL', 'normal')])

    def test_the_original_is_where_play_was(self):
        self.assertEqual([engine for engine, _name in two_play.BUTTONS][-1], ORIGINAL)  # at the right edge
        self.assertGreater(int(self.original.grid_info()['column']), int(self.beta.grid_info()['column']))

    def test_the_state_is_both_buttons(self):
        self.pair.configure(state='disabled')
        self.assertEqual([state for _text, state in self.look()], ['disabled', 'disabled'])
        self.beta.invoke()
        self.assertEqual(self.pressed, [])
        self.pair.configure(state='normal')
        self.assertEqual([state for _text, state in self.look()], ['normal', 'normal'])

    def test_the_pressed_one_is_stop_until_the_end(self):
        for engine, other, button in ((BETA, 1, self.beta), (ORIGINAL, 0, self.original)):
            self.pressed.clear()
            self.pair.running(engine)
            button.invoke()  # the second click of a double click
            self.assertEqual(self.pressed, [])
            self.wait()
            look = self.look()
            self.assertEqual(look[1 - other], ('STOP', 'normal'))
            self.assertEqual(look[other][1], 'disabled')
            self.pair.configure(state='disabled')  # a download that greys PLAY out leaves Stop alone
            self.assertEqual(self.look(), look)
            button.invoke()
            self.assertEqual(self.pressed, ['stop'])
            self.pair.ended()
            self.pair.configure(state='normal')
            button.invoke()  # the second click on Stop starts nothing
            self.assertEqual(self.pressed, ['stop'])
            self.wait()
            self.assertEqual(self.look(), [('PLAY BETA', 'normal'), ('PLAY ORIGINAL', 'normal')])

    def test_the_same_size(self):
        self.pair.pack()
        self.root.update_idletasks()
        width = self.beta.winfo_width()
        self.assertEqual(width, self.original.winfo_width())
        self.pair.running(ORIGINAL)
        self.root.update_idletasks()
        self.assertEqual((self.beta.winfo_width(), self.original.winfo_width()), (width, width))

    def ask(self, *steps):
        """two_play.ask with `steps` done in its window, one after the other."""
        app = types.SimpleNamespace(root=self.root, tk=tk, ttk=ttk, px=round)
        seen = []

        def go(left):
            window = next(w for w in self.root.winfo_children() if isinstance(w, tk.Toplevel))
            seen.append(str(window.ok.cget('state')))
            left[0](window)
            if left[1:] and window.winfo_exists():
                self.root.after(120, go, left[1:])
        self.root.after(1, go, steps)
        return two_play.ask(app), seen

    def test_the_information_window(self):
        ok, back = (lambda w: w.ok.invoke()), (lambda w: w.back.invoke())
        self.assertEqual(self.ask(ok, ok), (True, ['disabled', 'normal']))  # not at once: a double click's second click
        self.assertEqual(self.ask(back)[0], False)
        self.assertEqual(self.ask(lambda w: w.event_generate('<Escape>'), back)[0], False)
        self.assertEqual(self.ask(lambda w: w.tk.call('eval', w.protocol('WM_DELETE_WINDOW')))[0], False)
        self.assertEqual(self.ask(lambda w: (w.ok.focus_set(), w.event_generate('<Return>')), back)[0], False)

    def test_what_it_says(self):
        english = '\n'.join(two_play.about())
        for word in ('beta', 'one to three minutes', 'bloodstains', 'chalice dungeons', 'same saves', 'backs them up',
                     'Report', 'Co-op and invasions work, also together with players of PLAY ORIGINAL.',
                     'Seamless co-op and frame generation do not work in it yet. They are in PLAY ORIGINAL.'):
            self.assertIn(word, english)

    def test_every_place_says_the_same(self):
        """The window, What's new and the README files: what works in the BETA, what does not, and the measurement."""
        readme = (ROOT / 'README.md').read_text(encoding='utf-8').split('\n## PLAY BETA\n')[1].split('\n## ')[0]
        windows = (ROOT / 'packaging' / 'windows' / 'README-Windows.txt').read_text(encoding='utf-8')
        windows = windows.split('\nPLAY BETA (')[1].split('\nData\n')[0]
        news = dict(bbport_news.notes('1.9.10')[1])['PLAY BETA (new)']
        for place, text in (('window', '\n- '.join(two_play.about())), ('news', '\n- '.join(news)),
                            ('README.md', readme), ('README-Windows.txt', windows)):
            points = [' '.join(point.split()) for point in text.replace('**', '').split('\n- ')]
            with self.subTest(place=place):
                coop, missing, speed, fsr = ([point for point in points if word in point]
                                             for word in ('nvasions', 'Seamless co-op', '12 %', 'FSR'))
                self.assertEqual((len(coop), len(missing), len(speed)), (1, 1, 1))
                self.assertRegex(coop[0], r'^Co-op .*invasions .*work, also together with players of PLAY ORIGINAL\.$')
                self.assertRegex(missing[0], r'\bSeamless co-op and frame generation\b.* PLAY ORIGINAL\b')
                self.assertIn('(measured against version 1.9.8.8)', speed[0])
                self.assertEqual(fsr, [
                    'It has AMD FSR too: FSR 3.1 on every graphics card, FSR 4.1 on Radeon RX 6000 and newer. On other '
                    'cards the FSR 4 choices use FSR 3.1.'] if place.startswith('README') else [])

    def test_every_language(self):
        """The buttons' names are filled in, in the notice and the messages as well."""
        languages = [code for code, _name in bbport_lang.LANGUAGE_NAMES if code]
        for language in languages:
            with self.subTest(language=language), mock.patch.object(L, 'LANG', language):
                texts = [*two_play.about(), bbport_news.notes('1.9.10')[0]()]
                self.assertFalse([text for text in texts if '{' in text or '}' in text])
                self.assertIn('BETA', texts[0])
                where = {word: [n for n, text in enumerate(texts) if word in text]
                         for word in ('ORIGINAL', '1.9.8.8', 'FSR')}
                # The speed, co-op, what is missing, when something goes wrong, the notice.
                self.assertEqual(where, {'ORIGINAL': [1, 4, 5, 7, 8], '1.9.8.8': [1], 'FSR': []})
                if language != 'en':
                    table = bbport_lang.table(language)
                    for key in bbport_lang_two_play.KEYS:
                        self.assertTrue(table.get(key) and table[key] != key, key)
                        self.assertEqual(sorted(p for p in ('{beta}', '{original}', '{report}', '{code}') if p in key),
                                         sorted(p for p in ('{beta}', '{original}', '{report}', '{code}') if p in table[key]))


class NameTests(unittest.TestCase):
    """run.py and mods.py in a folder with letters that the PC's code page does not have: the path of the game's view was
    lost on its way between them."""
    NAMES = ('Игры', 'ألعاب', '血源', 'Paweł', 'Jürgen Игры ß', 'ゲーム\u3000', 'a\ud83d\udc80')

    def printed(self, path, mark=codecs.BOM_UTF8, code_page='cp1252'):
        pipe = io.BytesIO()
        script = L.LossyStream(io.TextIOWrapper(pipe, encoding=code_page, newline='\r\n', line_buffering=True), mark)
        with mock.patch.object(os, 'linesep', '\r\n'):
            print(path, file=script)
        return pipe.getvalue()

    def test_a_path_reaches_run_py(self):
        for name in self.NAMES:
            path = f'C:\\{name}\\out\\mod-game-abcdefg1'
            data = self.printed(path)
            self.assertEqual(L.ScriptOutput(io.BytesIO(data)).read(), path + '\n')
            self.assertEqual(self.printed(path, b''), (path + '\r\n').encode('utf-8', 'surrogatepass'))  # in the log

    def test_any_other_output_is_what_it_was(self):
        for path in ('C:\\Games\\out\\mod-game-abcdefg1', 'C:\\Jürgen Groß\\out\\mod-game-abcdefg1'):
            data = self.printed(path)
            self.assertEqual(data, (path + '\r\n').encode('cp1252'))
            self.assertEqual(L.ScriptOutput(io.BytesIO(data), encoding='cp1252').read(), path + '\n')
        plain = b'1280x720 1920x1080\r\n'
        self.assertEqual(L.ScriptOutput(io.BytesIO(plain)).read(), io.TextIOWrapper(io.BytesIO(plain)).read())

    def test_a_reader_that_is_gone(self):
        class Gone(io.RawIOBase):
            def writable(self):
                return True

            def write(self, _data):
                raise OSError(22, 'Invalid argument')
        script = L.LossyStream(io.TextIOWrapper(io.BufferedWriter(Gone()), encoding='cp1252', line_buffering=True))
        for text in ('plain\n', 'Игры\n'):
            self.assertEqual(script.write(text), len(text))
        with contextlib.suppress(OSError):
            script.stream.close()


class CleanUpTests(unittest.TestCase):
    """A start removes only what a start makes: never the port, the game, the saves or the mods."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.top = Path(folder.name).resolve()
        self.port, self.game, self.temp = self.top / 'My Port', self.top / 'Игры' / 'CUSA03173', self.top / 'temp'
        self.out, self.user = self.port / 'out', self.port / 'user'
        for file in (self.port / 'bin' / 'bb-probe.exe', self.port / 'mods' / 'One' / 'chr' / 'c0000.bin',
                     self.user / 'savedata' / 'userdata0000', self.game / 'eboot.bin',
                     self.game / 'dvdroot_ps4' / 'chr' / 'c0000.bin', self.game / 'dvdroot_ps4' / 'map' / 'm24.bin',
                     self.game / 'sce_sys' / 'param.sfo'):
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(file.name.encode())
        self.out.mkdir()
        self.temp.mkdir()
        before = os.getcwd()
        os.chdir(self.port)
        self.addCleanup(os.chdir, before)
        env = {name: value for name, value in os.environ.items() if not name.startswith('BB_')}
        for patch in (mock.patch.object(shutil, 'rmtree', shutil.rmtree), mock.patch.object(L, 'PORT_DIR', self.port),
                      mock.patch.object(L, 'DATA_DIR', self.port), mock.patch.object(tempfile, 'tempdir', str(self.temp)),
                      mock.patch.dict(os.environ, {**env, 'BB_GAME_DIR': str(self.game)}, clear=True),
                      mock.patch.object(sys, 'stdout', io.StringIO())):
            patch.start()
            self.addCleanup(patch.stop)
        self.files = self.listed()

    def listed(self):
        return {path.relative_to(self.top).as_posix(): path.read_bytes() for path in self.top.rglob('*') if path.is_file()}

    def view(self, place):
        return Path(tempfile.mkdtemp(prefix='mod-game-', dir=place))

    def made(self):
        """One of each folder a start makes."""
        beside, backup = self.temp / 'bbport-game-view', self.user / 'save-backups' / '20261230-224500'
        for folder in (beside, backup, self.out / 'quit_text'):
            folder.mkdir(parents=True, exist_ok=True)
        return [self.out / 'quit_text', backup, self.view(self.out), self.view(beside), self.view(self.game.parent)]

    def refused(self):
        """Everything else: the port, the game, what holds them, a path cut short, a link, another folder of that name."""
        view, elsewhere = self.view(self.game.parent), self.view(self.top)
        link = self.game.parent / 'mod-game-abcdefgh'
        bbport_yharnam.make_junction(link, self.game)
        self.addCleanup(bbport_yharnam.remove_link, link)
        others = [self.game.parent / 'mod-game-backup of mine', self.top / 'save-backups' / 'mine']
        for folder in others:
            folder.mkdir(parents=True)
        return ['', '.', '..', 'out', 'out/..', self.port, str(self.port).upper(), self.top, self.out, self.user,
                self.user / 'savedata', self.port / 'bin', self.port / 'mods', self.port / 'mods' / 'One', self.game,
                f'{self.game} ', self.game / 'dvdroot_ps4', self.game.parent, link, elsewhere, *others, view.name,
                str(view)[:-3], view.parent / 'mod-game-', f'{view}\\..']

    def test_the_rule(self):
        for path in self.made():
            self.assertTrue(L.made_by_a_start(path), path)
        for path in self.refused():
            self.assertFalse(L.made_by_a_start(Path(path)), path)

    def test_what_is_refused_is_never_removed(self):
        with mock.patch.object(shutil, 'rmtree') as removed:  # it stands in for the real one: nothing goes here
            removed.__name__ = 'rmtree'
            L.guard_clean_up()
            guarded = shutil.rmtree
            for path in map(Path, self.refused()):
                self.assertIsNone(guarded(path, ignore_errors=True))
                for options in ({}, {'onexc': lambda *_a: None}):  # as mods.remove_overlay calls it
                    with self.assertRaises(PermissionError):
                        guarded(path, **options)
            removed.assert_not_called()
            made = self.made()
            for path in made:
                guarded(path, ignore_errors=True)
            self.assertEqual([call.args[0] for call in removed.call_args_list], made)
        self.assertIn("Clean-up: '.' is not a folder this start made, so it stays", sys.stdout.getvalue())

    def test_folders_of_the_players_own(self):
        """The saves, the caches or the mods in another place: kept there too."""
        own = self.view(self.out)
        for name in ('BB_USER_DIR', 'BB_GPU_USER_DIR', 'BB_MODS_DIR'):
            with mock.patch.dict(os.environ, {name: str(own / 'mine')}):
                self.assertFalse(L.made_by_a_start(own))
            self.assertTrue(L.made_by_a_start(own))

    def test_in_doubt_it_stays(self):
        view = self.view(self.out)
        with mock.patch.object(Path, 'resolve', side_effect=OSError(5, 'Access is denied')):
            self.assertFalse(L.made_by_a_start(view))
        self.assertTrue(L.made_by_a_start(view))

    def test_what_a_start_made_goes(self):
        L.guard_clean_up()
        for folder in self.made():
            (folder / 'file').write_bytes(b'x')
            shutil.rmtree(folder)
            self.assertFalse(folder.exists())
        self.assertEqual(self.listed(), self.files)

    def test_a_view_of_the_game_and_its_end(self):
        """mods.py's view (links to the game and the mods) made and removed: the links go, never what is behind them."""
        import mods
        L.guard_clean_up()
        for file in (self.game / 'eboot.bin', self.game / 'dvdroot_ps4' / 'chr' / 'c0000.bin'):
            os.chmod(file, 0o444)  # Windows refuses to remove such a link as it is
            self.addCleanup(os.chmod, file, 0o666)
        with mock.patch.object(sys, 'stderr', io.StringIO()):
            view = mods.build_overlay(self.game, self.out, [('One', self.port / 'mods' / 'One')])
        self.assertEqual((view / 'dvdroot_ps4' / 'chr' / 'c0000.bin').read_bytes(), b'c0000.bin')
        self.assertTrue((view / 'dvdroot_ps4' / 'map' / 'm24.bin').is_file())
        self.assertTrue(L.made_by_a_start(view))
        mods.remove_overlay(view, self.game)
        self.assertFalse(view.exists())
        self.assertEqual(self.listed(), self.files)


class UpdateTests(unittest.TestCase):
    def test_what_a_later_update_takes_along(self):
        """The player's files in the new engine's folder, not the DLSS file it links there itself."""
        with tempfile.TemporaryDirectory() as folder:
            old, new = Path(folder) / 'bin-new-engine', Path(folder) / 'staging' / 'bin-new-engine'
            for root, names in ((old, ('bb-probe.exe', 'engine/NVNGX_DLSS.dll', 'engine/own.ini')), (new, ('bb-probe.exe',))):
                for name in names:
                    (root / name).parent.mkdir(parents=True, exist_ok=True)
                    (root / name).write_text(root.parent.name)
            bbport_update.carry_over(old, new, [])
            self.assertEqual(sorted(p.relative_to(new).as_posix() for p in new.rglob('*') if p.is_file()),
                             ['bb-probe.exe', 'engine/own.ini'])
            self.assertEqual((new / 'bb-probe.exe').read_text(), 'staging')
            other = Path(folder) / 'bin' / 'engine'  # only there: any other folder's file is kept
            other.mkdir(parents=True)
            (other / 'nvngx_dlss.dll').write_text('x')
            bbport_update.carry_over(other.parent, Path(folder) / 'staging' / 'bin', [])
            self.assertTrue((Path(folder) / 'staging' / 'bin' / 'engine' / 'nvngx_dlss.dll').is_file())


if __name__ == '__main__':
    unittest.main()
