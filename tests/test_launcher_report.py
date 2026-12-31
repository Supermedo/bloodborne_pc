"""Help > Save a report (launcher/bbport_help.py): the BB Report Tool's zip, made without its window; the
tool's own hints for a log."""
from paths import ROOT
import datetime
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(ROOT / 'launcher'))
sys.path.insert(0, str(ROOT / 'scripts'))
spec = importlib.util.spec_from_file_location('bbport_help', ROOT / 'launcher/bbport_help.py')
help_ = importlib.util.module_from_spec(spec)
spec.loader.exec_module(help_)


class ReportTests(unittest.TestCase):
    """Help > Save a report: the BB Report Tool's zip in <bbport>/reports, selected in Explorer, its summary in
    the clipboard; the launcher's own zip only without the tool."""

    def setUp(self):
        import queue
        import types
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        (root / 'BB-Report-Tool.bat').write_text('<# tool #>')
        launcher = types.SimpleNamespace(PORT_DIR=root, DATA_DIR=root, CONFIG_FILE=root / 'settings.json',
                                         saves_folder=lambda s: Path(s.get('user_dir') or root / 'user'),
                                         VERSION='1.9.4', VERSION_TEXT='1.9.4', NO_WINDOW=0, _=lambda *texts: texts[0],
                                         renamed=lambda text: text)
        saved, help_.L = help_.L, launcher
        self.addCleanup(setattr, help_, 'L', saved)
        self.root = root

        class Widget:
            def __init__(self):
                self.states, self.text, self.clip = [], '', ''

            def state(self, flags):
                self.states.append(flags[0])

            def configure(self, text='', **_options):
                self.text = text

            def clipboard_clear(self):
                self.clip = ''

            def clipboard_append(self, text):
                self.clip += text

        class Window(help_.HelpMixin):
            def collect(self):
                pass
        self.window = Window()
        self.window.app = {'user_dir': str(root / 'saves')}
        self.window.report_button, self.window.report_note, self.window.root = Widget(), Widget(), Widget()
        self.window.ui_calls = queue.Queue()

    def save(self, tool_makes_zip=True):
        import zipfile
        commands, opened = [], []

        def run(command, env=None, **_options):
            commands.append((command, env))
            if tool_makes_zip:
                with zipfile.ZipFile(Path(env['BBTOOL_OUT']) / 'BB-Report-20261022-120000.zip', 'w') as z:
                    z.writestr('report.txt', '```\nBB Report Tool 1.7.7\n```')

        class Thread:  # the work at once, in this thread
            def __init__(self, target, daemon=None):
                self.target = target

            def start(self):
                self.target()
        with mock.patch('subprocess.run', run), mock.patch('subprocess.Popen', lambda c: opened.append(c)), \
                mock.patch.object(help_.threading, 'Thread', Thread):
            self.window.save_report()
            self.window.ui_calls.get_nowait()()
        return commands, opened

    def test_the_tool_runs_without_its_window_into_reports(self):
        commands, opened = self.save()
        command, env = commands[0]
        self.assertEqual(command[0], 'powershell')
        self.assertEqual(env['BBTOOL'], str(self.root / 'BB-Report-Tool.bat'))
        self.assertEqual(env['BBTOOL_OUT'], str(self.root / 'reports'))  # it then asks nothing, opens nothing
        self.assertEqual(env['BBTOOL_VERSION'], '1.9.4')
        # this launcher's own log (its saves folder), not the newest of any installation the tool finds
        self.assertEqual(env['BBTOOL_LOG'], str(self.root / 'saves' / 'last_run.log'))
        archive = self.root / 'reports' / 'BB-Report-20261022-120000.zip'
        self.assertEqual(opened, [['explorer', '/select,', str(archive)]])
        self.assertIn('BB Report Tool 1.7.7', self.window.root.clip)
        self.assertEqual(self.window.report_button.states, ['disabled', '!disabled'])

    def test_the_report_button_beside_play(self):
        """The bar's Report button (instead of Log) makes the same zip and says how it went in the status line."""
        status, button = self.window.report_note.__class__(), self.window.report_button.__class__()
        self.window.report_note = self.window.report_button = None  # the Help page not built yet

        def save():
            with mock.patch('subprocess.run', lambda c, env=None, **o: zipfile.ZipFile(
                    Path(env['BBTOOL_OUT']) / 'BB-Report-20261022-130000.zip', 'w').close()),                     mock.patch('subprocess.Popen', lambda c: None),                     mock.patch.object(help_.threading, 'Thread', type('Thread', (), {
                        '__init__': lambda s, target, daemon=None: setattr(s, 't', target),
                        'start': lambda s: s.t()})):
                self.window.save_report(button, status)
                self.window.ui_calls.get_nowait()()
        save()
        self.assertEqual(button.states, ['disabled', '!disabled'])
        self.assertIn('BB-Report-20261022-130000.zip', status.text)
        source = (ROOT / 'launcher' / 'bbport_launcher_win.py').read_text(encoding='utf-8')
        self.assertIn("self.save_report(self.bar_report, self.status)", source)
        self.assertNotIn("command=lambda: self.show('log')).pack(", source)

    def test_no_zip_says_so(self):
        _commands, opened = self.save(tool_makes_zip=False)
        self.assertEqual(opened, [])
        self.assertIn('The BB Report Tool made no zip.', self.window.report_note.text)
        self.assertEqual(self.window.report_button.states[-1], '!disabled')

    def test_the_tool_ships_beside_bloodborne_exe(self):
        package = (ROOT / 'packaging' / 'windows' / 'package.sh').read_text(encoding='utf-8')
        self.assertIn('cp packaging/windows/BB-Report-Tool.bat "$dest/"', package)
        tool = (ROOT / 'packaging' / 'windows' / 'BB-Report-Tool.bat').read_text(encoding='utf-8')
        for name in ('BBTOOL_PORT', 'BBTOOL_SETTINGS', 'BBTOOL_VERSION', 'BBTOOL_OUT', 'BBTOOL_LOG'):
            self.assertIn(f'$env:{name}', tool)  # what save_report sets, so it asks nothing


# The end of a normal run, as in players' logs of 1.8.2 and 1.9.4: every run has a few '== Stall during
# rendering' lines, and after the last one only save data and statistics lines came before the player quit.
NORMAL_RUN = '\n'.join([
    "Runtime: guest thread 'CSClothThread5' created (stack=65536, prio=700)",
    '== Stall during rendering at flush 1',
    "Runtime: save data 'SPRJ0005' mounted at /savedata0 (existing)",
    'Upscaler: scene texture LOD bias -0.58',
    'DLSS: DLSS 1280x720 -> 1920x1080, quality 1, preset 0, HDR input',
    '== Stall during rendering at flush 154',
    "Runtime: save data 'SPRJ0005' mounted at /savedata0 (existing)",
    'Memory: VRAM 2946 MiB; textures 900 (774 MiB), game memory backing 508 MiB; process 5922 MiB committed',
]) + '\n'


@unittest.skipUnless(sys.platform == 'win32', 'the BB Report Tool runs in Windows PowerShell')
class ToolHintTests(unittest.TestCase):
    """The BB Report Tool itself on a made-up port folder (nothing in it runs): the hints in its zip for a log,
    with the Windows events handed in (BBTOOL_EVENTS) instead of this PC's."""
    LOG_TIME = datetime.datetime(2026, 10, 21, 16, 49)

    def hints(self, log, events=(), settings=None, version='1.9.4', ini='', gpu='', program='bb-probe.exe',
              file='hints.txt'):
        """hints.txt (or another `file` of the zip) for this last_run.log, None: there is none; events: (Windows event
        id, seconds after the log's time) of `program`; ini: the port's bbport.ini; gpu: the card's name (BBTOOL_GPU)
        instead of this PC's."""
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        port = root / 'port'
        (port / 'bin').mkdir(parents=True)
        (port / 'user').mkdir()
        (port / 'Bloodborne.exe').write_bytes(b'')
        (port / 'bin' / 'bb-probe.exe').write_bytes(b'')
        if ini:
            (port / 'bbport.ini').write_text(ini, encoding='utf-8')
        path = port / 'user' / 'last_run.log'
        if log is not None:
            path.write_text(log, encoding='utf-8')
            os.utime(path, (self.LOG_TIME.timestamp(), self.LOG_TIME.timestamp()))
        (root / 'settings.json').write_text(json.dumps(settings or {}), encoding='utf-8')
        (root / 'events.json').write_text(json.dumps([
            {'Id': number, 'TimeCreated': (self.LOG_TIME + datetime.timedelta(seconds=seconds)).isoformat(),
             'Properties': [{'Value': program}]} for number, seconds in events]), encoding='utf-8')
        (root / 'out').mkdir()
        env = {**os.environ, 'BBTOOL': str(ROOT / 'packaging' / 'windows' / 'BB-Report-Tool.bat'),
               'BBTOOL_PORT': str(port), 'BBTOOL_SETTINGS': str(root / 'settings.json'), 'BBTOOL_VERSION': version,
               'BBTOOL_OUT': str(root / 'out'), 'BBTOOL_EVENTS': str(root / 'events.json'),
               'TEMP': str(root), 'TMP': str(root)}
        if gpu:
            env['BBTOOL_GPU'] = gpu
        subprocess.run(['powershell', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-Command',
                        'Invoke-Expression ([IO.File]::ReadAllText($env:BBTOOL))'], env=env,
                       stdin=subprocess.DEVNULL, capture_output=True, timeout=300)
        archive, = (root / 'out').glob('BB-Report-*.zip')
        with zipfile.ZipFile(archive) as z:
            return z.read(file).decode('utf-8-sig')

    def test_a_log_ending_with_a_stall_is_no_freeze(self):
        hints = self.hints(NORMAL_RUN)
        self.assertNotIn('not responding', hints)
        self.assertNotIn('waits on the GPU', hints)  # what 1.7.6 said after every such quit
        self.assertNotIn('Two-stage', hints)

    def test_a_hang_from_before_this_log_is_no_freeze_either(self):
        hints = self.hints(NORMAL_RUN, events=[(1002, -24 * 3600), (1000, -3600)])
        self.assertNotIn('not responding', hints)
        self.assertNotIn('Two-stage', hints)

    def test_a_hang_at_the_end_of_the_log_is_a_freeze(self):
        hints = self.hints(NORMAL_RUN, events=[(1002, 20)])
        self.assertIn('Windows recorded the game as not responding at the end of this log (2026-10-21 16:49): '
                      'a freeze, not a crash; it was waiting on the GPU.', hints)
        # Switching the pipeline off is one test, never a standing step; object motion is no freeze fix.
        self.assertIn('Test Advanced > Two-stage GPU pipeline Off once, and switch it back to Auto if it changes '
                      'nothing', hints)
        self.assertNotIn('Object motion', hints)

    def test_with_the_pipeline_already_off_the_freeze_hint_says_set_it_back(self):
        hints = self.hints(NORMAL_RUN, events=[(1002, 20)], settings={'draw_pipe': '0'})
        self.assertIn('Two-stage GPU pipeline is Off here: if that did not stop the freezes, set it back to Auto',
                      hints)
        self.assertNotIn('Test Advanced > Two-stage', hints)

    # Online without an account (R67, 30.10.2026): the game's online check, then no sign-in.
    SIGNED_OUT_RUN = NORMAL_RUN + '\n'.join([
        'GPU [Lib.NpManager] <Warning> np_manager.cpp:450 sceNpPollAsync: called req_id = 0x20000001, returning result = 0x0',
        'GPU [Lib.NpManager] <Warning> np_manager.cpp:450 sceNpPollAsync: called req_id = 0x20000003, returning result = 0x0',
        'Runtime: Quit to Desktop']) + '\n'

    def test_online_without_a_supermedo_account_says_sign_in(self):
        hints = self.hints(self.SIGNED_OUT_RUN, settings={'online': True, 'online_pool': 'supermedo'}, version='1.9.6')
        self.assertIn("Online is on, but the launcher is not signed in to SuperMedo Server, so the game can't play "
                      "online", hints)
        self.assertIn('The log shows it: the game never signed in.', hints)
        self.assertIn('Sign in with Discord, or New SuperMedo account', hints)

    def test_a_signed_in_account_gets_no_sign_in_hint(self):
        settings = {'online': True, 'online_pool': 'supermedo', 'supermedo_npid': 'hunter', 'supermedo_pass': 'x'}
        hints = self.hints(NORMAL_RUN, settings=settings, version='1.9.6')
        self.assertNotIn('not signed in', hints)
        self.assertNotIn('hunter', hints)  # the account name never reaches the report

    def test_offline_or_old_ports_get_no_sign_in_hint(self):
        self.assertNotIn('not signed in', self.hints(NORMAL_RUN, settings={'online': False}, version='1.9.6'))
        self.assertNotIn('not signed in', self.hints(NORMAL_RUN, settings={'online': True}, version='1.9.4'))

    def test_server_drops_are_the_servers(self):
        drop = ('GPU [ShadNet] <Warning> client.cpp:241 ReaderThread: Reader header recv failed (recv 0, error 0), '
                'disconnecting\nGPU [NpHandler] <Warning> np_handler.cpp:550 TryReconnect: user_id=1 reconnected to '
                'shadNet before the game noticed\n')
        hints = self.hints(NORMAL_RUN + drop * 5, version='1.9.6')
        self.assertIn('the server closed the co-op connection 5 times during this game', hints)
        self.assertNotIn('co-op connection', self.hints(NORMAL_RUN + drop * 2, version='1.9.6'))

    def test_fsr4_is_slow_only_on_radeons_before_rx_7000(self):
        # Measured on an RX 6000 (about 6 FPS at 4K); an Arc B580 runs FSR 4.1.1 at native 1080p at 78 FPS.
        for upscaler in ('fsr4', 'fsr411'):
            ini = f'upscaler={upscaler}\n'
            self.assertIn('FSR 4 is very slow on AMD Radeon RX 6700 XT',
                          self.hints(NORMAL_RUN, ini=ini, gpu='AMD Radeon RX 6700 XT'))
            for card in ('Intel(R) Arc(TM) B580 Graphics', 'NVIDIA GeForce GTX 1660', 'AMD Radeon RX 9070 XT'):
                self.assertNotIn('FSR 4 is very slow', self.hints(NORMAL_RUN, ini=ini, gpu=card), card)

    def test_only_real_drops_count(self):
        # R92: each refused login (code 6) closes the port's own socket, and its reader then logs error 10038.
        line = ('GPU [ShadNet] <Warning> client.cpp:241 ReaderThread: Reader header recv failed (recv {}, error {}), '
                'disconnecting\n')
        refused = ('GPU [ShadNet] <Error> client.cpp:778 HandleLoginReply: Login rejected error code 6\n'
                   + line.format(-1, 10038))
        hints = self.hints(NORMAL_RUN + refused * 6, version='1.9.6')
        self.assertNotIn('the server closed the co-op connection', hints)
        self.assertIn('Online login error code 6', hints)
        real = line.format(-1, 10054) + line.format(-1, 10060) + line.format(0, 0) + refused * 4
        self.assertIn('the server closed the co-op connection 3 times during this game',
                      self.hints(NORMAL_RUN + real, version='1.9.6'))

    # PLAY BETA's log: the launcher's own lines, then the new engine's. Its harmless lines are never the error.
    BETA_RUN = ('PLAY BETA: bin-new-engine\\bb-probe.exe\nGame: CUSA03173\n'
                'new engine: a window of 1280x720\nnew engine: the new engine, beta 1\n'
                "warning: libc: import '' is not in NID form; left 0\n"
                "dxc: compiled the whole way (the quick way's was refused: fatal error: generated SPIR-V is invalid)\n")
    CRASH = ('error: access violation at 0x7ff638671d03 (bb-engine.exe+0x231d03), reading 0xffffffffffffffff on thread '
             '338060 "bbe gpu"')
    BETA_CRASH = BETA_RUN + CRASH + ('\nerror:   rax 0x0000000000000000 rbx 0x0000000000000001\n'
                                     'error:   stack +0x0010: 0x00007ff638671d03\n'
                                     'new engine: the engine ended with -1073741819\n')

    def summary(self, log, **more):
        """report.txt, what players post: {name: what stands after it}, in the order of its lines."""
        text = self.hints(log, version='1.9.10', file='report.txt', **more)
        return {name.strip(): value for name, _colon, value in (line.partition(': ') for line in text.splitlines())}

    def test_the_report_says_which_button_was_used(self):
        for log, played in ((self.BETA_RUN, 'PLAY BETA (new engine)'), (NORMAL_RUN, 'PLAY ORIGINAL')):
            summary = self.summary(log)
            self.assertEqual((summary['Port version'], summary['Played']), ('1.9.10', played))
            names = list(summary)
            self.assertEqual(names[names.index('Port version') + 1], 'Played')
            self.assertIn('(no error at the end of the log)', summary['Log'])
            self.assertEqual(summary['Last error'], '-')
        self.assertNotIn('Played', self.summary(None))

    def test_a_crash_of_the_beta(self):
        summary = self.summary(self.BETA_CRASH, events=[(1000, 0)], program='bb-engine.exe')
        self.assertEqual(summary['Played'], 'PLAY BETA (new engine)')
        self.assertEqual(summary['Last error'], self.CRASH)  # not the lines with its details
        self.assertTrue(summary['Log'].endswith(' MB (the BETA ended with an error, code 0xC0000005)'), summary['Log'])
        self.assertIn('bb-engine.exe crashed', summary['Win crashes'])

    def test_a_beta_that_could_not_start(self):
        summary = self.summary(self.BETA_RUN + 'error: this card has no Vulkan 1.3\n'
                               'new engine: the engine ended with 77\n')
        self.assertTrue(summary['Log'].endswith(' MB (the BETA could not start)'), summary['Log'])
        self.assertEqual(summary['Last error'], 'error: this card has no Vulkan 1.3')
        # Nothing of it started: only the launcher's own lines are there, and they name the cause.
        summary = self.summary("PLAY BETA: bin-new-engine\\bb-probe.exe\nPermissionError: [WinError 32] 'out'\n")
        self.assertEqual((summary['Played'], summary['Last error']),
                         ('PLAY BETA (new engine)', "PermissionError: [WinError 32] 'out'"))

    def test_the_last_start_of_a_beta_counts(self):
        again = self.BETA_RUN + 'new engine: the engine ended with 75\n' + self.BETA_RUN.split('CUSA03173\n')[1]
        summary = self.summary(again + 'new engine: the engine ended with 0\n')
        self.assertIn('(no error at the end of the log)', summary['Log'])
        self.assertEqual((summary['Played'], summary['Last error']), ('PLAY BETA (new engine)', '-'))
        summary = self.summary(again + 'new engine: the engine ended with 3\n')
        self.assertIn('(the BETA ended with an error, code 3)', summary['Log'])

    def test_a_file_of_the_game_that_is_cut_off(self):
        line = "the game's file dvdroot_ps4/chr/c2020.chrbnd.dcx is cut off: it has 4096 bytes of 8813.\n"
        said = "- Log: the game's file dvdroot_ps4/chr/c2020.chrbnd.dcx is cut off (4096 of 8813 bytes)"
        self.assertIn(said, self.hints(self.BETA_RUN + line))
        self.assertNotIn('is cut off', self.hints(NORMAL_RUN + line))  # the new engine's line only


if __name__ == '__main__':
    unittest.main()
