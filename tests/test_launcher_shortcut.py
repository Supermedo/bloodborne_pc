"""The desktop shortcuts (launcher/bbport_launcher_win.py desktop_link) in folders whose names were in their way: a $, a ` or an
apostrophe is a part of PowerShell's language, and WScript.Shell knows only the letters of the PC's code page. Made in a
temporary folder in place of the desktop, and read back as Windows reads them."""
from paths import ROOT
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(ROOT / 'launcher'))
import bbport_launcher_win as L  # noqa: E402

PLACE = '[Environment]::GetFolderPath("Desktop")'
READ = ('$ErrorActionPreference="Stop";[Console]::OutputEncoding=[Text.Encoding]::UTF8;'
        '$all=(New-Object -ComObject Shell.Application).NameSpace($env:BB_TEST_PLACE).Items();'
        'foreach($one in $all){$link=$one.GetLink;$icon="";$n=$link.GetIconLocation([ref]$icon);'
        '($one.Name,$link.Path,$link.Arguments,$link.WorkingDirectory,$icon,$n) -join "|"}')


@unittest.skipUnless(os.name == 'nt', 'Windows shortcuts')
class ShortcutTests(unittest.TestCase):
    def test_in_folders_of_every_name(self):
        run = subprocess.run
        for place, name in (('here', 'BB'), ('here', "a$b`c $(x) o'neil \u2018it\u2019"),
                            ('\u0421\u0442\u043e\u043b \u684c\u9762', '\u0418\u0433\u0440\u044b \u8840\u6e90 $a')):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as temp:
                port, folder = Path(temp).resolve() / name, Path(temp).resolve() / place
                port.mkdir()
                folder.mkdir()
                for file in ('Bloodborne.exe', 'Play Bloodborne.exe'):
                    (port / file).write_bytes(b'MZ')

                def elsewhere(command, env=None, **options):
                    self.assertEqual(command[-1].count(PLACE), 1)
                    return run([*command[:-1], command[-1].replace(PLACE, '$env:BB_TEST_PLACE')],
                               env={**env, 'BB_TEST_PLACE': str(folder)}, **options)
                launcher = L.Launcher.__new__(L.Launcher)
                launcher.messagebox, launcher.root, launcher.collect = mock.Mock(), None, lambda: None
                with mock.patch.multiple(L, PORT_DIR=port, FROZEN=True, LANG='en'), \
                        mock.patch.object(sys, 'executable', str(port / 'Bloodborne.exe')), \
                        mock.patch.object(L.subprocess, 'run', elsewhere):
                    launcher.shortcut()
                    launcher.seamless_shortcut()
                self.assertEqual([call.args[1] for call in launcher.messagebox.showinfo.call_args_list],
                                 ['Shortcut created on the desktop.'] * 2)
                read = run(['powershell', '-NoProfile', '-Command', READ], capture_output=True, creationflags=L.NO_WINDOW,
                           env={**os.environ, 'BB_TEST_PLACE': str(folder)})
                self.assertEqual(sorted(read.stdout.decode('utf-8').splitlines()), [
                    f'Bloodborne Seamless co-op|{port}\\Play Bloodborne.exe|--seamless|{port}|{port}\\Bloodborne.exe|0',
                    f'Bloodborne|{port}\\Bloodborne.exe||{port}|{port}\\Bloodborne.exe|0'])

    def test_a_failure_is_said(self):
        launcher = L.Launcher.__new__(L.Launcher)
        launcher.messagebox = mock.Mock()
        with mock.patch.object(L.subprocess, 'run', return_value=mock.Mock(returncode=1, stderr=b'Access is denied')):
            launcher.shortcut()
        self.assertEqual(launcher.messagebox.showerror.call_args.args[1], 'Access is denied')
        launcher.messagebox.showinfo.assert_not_called()


if __name__ == '__main__':
    unittest.main()
