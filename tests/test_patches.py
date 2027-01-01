from paths import ROOT
import contextlib
import io
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
import xml.etree.ElementTree as ET
from pathlib import Path

from patches import (EBOOT_BASE, FIXES, FPS_PRESETS, OUTPUT_SIZE, RESOLUTION_TEMPLATE, SCENE_HEIGHT,
                     SCENE_WIDTH, UI_HEIGHT, UI_WIDTH, compile_patches,
                     render_size, resolution_writes, scaled_sizes, effect_patches,
                     validate_patch_requirements, external_patches, external_selection,
                     compile_external, unreadable, LINE_BYTES, eboot_bytes, eboot_matches_patches, patch_fingerprint,
                     patch_sites, PATCH_GROUPS, image_groups, matching_groups, game_app_version, eboot_is_109,
                     EFFECTS, OFFLINE_ONLY, DEBUG_MENU, fair_play, online)

XML = ROOT / 'patches/Bloodborne.xml'
SEGMENTS = [(0, 0x6000000)]


def immediate(writes, address):
    # The XML splits a 9-byte MOV imm32 + NOP into 4+4+1 byte writes.
    data = bytearray(9)
    for offset, value in writes:
        if address <= offset < address + 9:
            data[offset-address:offset-address+len(value)] = value
    assert data[5:] == b'\x0f\x1f\x40\x00'
    return data[0], struct.unpack_from('<I', data, 1)[0]


class NativeUiTests(unittest.TestCase):
    def test_presets_keep_ui_native(self):
        for preset, expected in [(1, (1280, 720)), (2, (1130, 636)),
                                 (3, (960, 540)), (4, (640, 360))]:
            with self.subTest(preset=preset):
                size = render_size({'upscaler': 'fsr3', 'preset': str(preset)})
                self.assertEqual(size, expected)
                writes = resolution_writes(XML, size, '01.09', SEGMENTS)
                self.assertEqual(immediate(writes, SCENE_WIDTH), (0xB8, size[0]))
                self.assertEqual(immediate(writes, SCENE_HEIGHT), (0xB8, size[1]))
                self.assertEqual(immediate(writes, UI_WIDTH), (0xB8, OUTPUT_SIZE[0]))
                self.assertEqual(immediate(writes, UI_HEIGHT), (0xB9, OUTPUT_SIZE[1]))

    def test_explicit_scene_resolution_keeps_native_ui(self):
        writes = resolution_writes(XML, (800, 450), '01.09', SEGMENTS)
        self.assertEqual(immediate(writes, SCENE_WIDTH)[1], 800)
        self.assertEqual(immediate(writes, UI_WIDTH)[1], 1920)
        self.assertEqual(immediate(writes, UI_HEIGHT)[1], 1080)

    def test_coordinate_and_aspect_fixes_are_preserved(self):
        original = compile_patches(XML, [RESOLUTION_TEMPLATE], '01.09', SEGMENTS)
        modified = resolution_writes(XML, (960, 540), '01.09', SEGMENTS)
        self.assertEqual(len(original), len(modified))
        changed = {SCENE_WIDTH, SCENE_HEIGHT, UI_WIDTH, UI_HEIGHT}
        self.assertEqual([w for w in original if w[0] not in changed],
                         [w for w in modified if w[0] not in changed])

    def test_unexpected_or_missing_ui_instruction_is_rejected(self):
        for remove in (False, True):
            tree = ET.parse(XML)
            for meta in tree.getroot().iter('Metadata'):
                if meta.get('Name') == RESOLUTION_TEMPLATE and meta.get('AppVer') == '01.09':
                    patch_list = meta.find('PatchList')
                    for line in list(patch_list):
                        if int(line.get('Address'), 0) == UI_WIDTH + EBOOT_BASE:
                            if remove:
                                patch_list.remove(line)
                            else:
                                line.set('Value', '0x000500B9')
            with tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / 'patch.xml'
                tree.write(path)
                with self.assertRaises(ValueError):
                    resolution_writes(path, (960, 540), '01.09', SEGMENTS)

    def test_native_and_disabled_upscaler_need_no_resolution_patch(self):
        self.assertIsNone(render_size({'preset': '0'}))
        self.assertIsNone(render_size({'upscaler': 'off', 'preset': '3'}))

    def test_output_other_than_1080p_scales_the_scene(self):
        self.assertIsNone(scaled_sizes({'output_res': '1920x1080', 'preset': '2'}))
        # Steam Deck: below 1080p the scene is still the preset's fraction of the output.
        for preset, expected in [(0, (1280, 720)), (2, (752, 424)), (4, (426, 240))]:
            with self.subTest(preset=preset):
                self.assertEqual(scaled_sizes({'output_res': '1280x720', 'preset': str(preset)}),
                                 (expected, (1280, 720)))
        self.assertEqual(scaled_sizes({'output_res': '3840x2160', 'preset': '3'}),
                         ((1916, 1078), (3840, 2160)))
        # TAA is native-only and uses the live host targets.
        self.assertIsNone(scaled_sizes({'output_res': '1280x720', 'upscaler': 'taa', 'preset': '3'}))


class PhysicsStepTests(unittest.TestCase):
    # The FPS presets set the physics step, a float immediate at 0x00F383CA (1/30 in the game).
    # The file had it at 0x011383CA, inside a NOP, with garbled values; these are the values of
    # shadPS4's maintained patch file (shadps4-emu/ps4_cheats PATCHES/Bloodborne.xml).
    def test_presets_write_the_physics_step(self):
        for preset, step in [('30 FPS++', 60), ('60 FPS++', 30), ('90 FPS++', 90), ('Uncap FPS++', 120)]:
            with self.subTest(preset=preset):
                writes = dict(compile_patches(XML, [preset], '01.09', SEGMENTS))
                value = struct.unpack('<f', writes[0x00F383CA - EBOOT_BASE])[0]
                self.assertAlmostEqual(1 / value, step, places=2)
                self.assertNotIn(0x011383CA - EBOOT_BASE, writes)


class DebugPatchTests(unittest.TestCase):
    def test_camera_patch_is_optional_and_compatible_with_fps_and_debug_menu(self):
        self.assertEqual(effect_patches({'debug_camera': '0', 'debug_menu': '0'}), [])
        camera = effect_patches({'debug_camera': '1'})
        writes = compile_patches(XML, camera, '01.09', SEGMENTS)
        self.assertGreater(len(writes), 0)
        camera_bytes = {offset+i: byte for offset, data in writes for i, byte in enumerate(data)}
        for patch in ('Uncap FPS++', '60 FPS++', '90 FPS++', 'Restore Debug Menu (READ NOTES)'):
            for offset, data in compile_patches(XML, [patch], '01.09', SEGMENTS):
                for i, byte in enumerate(data):
                    if offset+i in camera_bytes:
                        self.assertEqual(camera_bytes[offset+i], byte, patch)

    def test_debug_menu_checks_both_fonts_but_camera_does_not_need_them(self):
        names = effect_patches({'debug_menu': '1'})
        with tempfile.TemporaryDirectory() as directory:
            game = Path(directory)
            validate_patch_requirements(['Restore Debug Camera'], game)
            with self.assertRaisesRegex(ValueError, 'DbgFont14h.ccm.*DbgFont14h.tpf'):
                validate_patch_requirements(names, game)
            font = game / 'dvdroot_ps4/font'
            font.mkdir(parents=True)
            (font / 'DbgFont14h.ccm').write_bytes(b'test')
            (font / 'DbgFont14h.tpf').touch()
            with self.assertRaisesRegex(ValueError, 'DbgFont14h.tpf'):
                validate_patch_requirements(names, game)
            (font / 'DbgFont14h.tpf').write_bytes(b'test')
            validate_patch_requirements(names, game)

    def test_fixes_raise_the_frame_heaps_without_touching_other_patches(self):
        writes = compile_patches(XML, FIXES, '01.09', SEGMENTS)
        self.assertIn((0x2195c0a, b'\x00\x00\x10\x00'), writes)
        self.assertIn((0x2195c47, b'\x00\x00\x10\x00'), writes)
        self.assertIn((0x4736dc8, b'\x00\x00\x60\x11'), writes)  # GFX heap, 278 MiB
        self.assertIn((0x1d96b26, b'\x60\x03\x00\x00'), writes)  # 864 render commands
        offsets = {offset for offset, _ in writes}
        for offset in (0x17bcb33, 0x17bcb59, 0x106800b, 0x1068040, 0x1068075, 0x1d96aff):  # NPC talk, Laurence, clear
            self.assertIn(offset, offsets)
        others = [n for names in FPS_PRESETS.values() for n in names] + [RESOLUTION_TEMPLATE]
        for offset, data in compile_patches(XML, others, '01.09', SEGMENTS):
            for fix, value in writes:
                self.assertFalse(offset < fix + len(value) and fix < offset + len(data), hex(offset))

    def test_conflicting_enemy_control_patch_is_rejected(self):
        with self.assertRaisesRegex(ValueError, 'conflicts with Enemy Control'):
            validate_patch_requirements(['Enemy Control', 'Restore Debug Camera'], Path('.'))


class FairPlayTests(unittest.TestCase):
    """Cheats and debug features run offline only, whichever way they were turned on."""

    def test_online_leaves_cheats_and_debug_features_out(self):
        settings = {key: '1' for key in ('cheat_no_death', 'cheat_stealth', 'cheat_silent', 'cheat_rally_no_decay',
                                         'debug_menu', 'skip_intro', 'tweak_camera_distance')}
        names = FPS_PRESETS['60'] + effect_patches(settings) + ['Enemy Control']
        kept, left_out = fair_play(names, True)
        self.assertEqual(sorted(left_out), sorted(OFFLINE_ONLY[:4] + (DEBUG_MENU, 'Enemy Control')))
        self.assertEqual(kept, FPS_PRESETS['60'] + ['Skip Intro', 'Increased camera distance'])
        self.assertEqual(fair_play(names, False), (names, []))

    def test_every_cheat_and_debug_setting_is_offline_only(self):
        # A cheat added to the launcher later must not go online by being missing here.
        for key, (_off, on) in EFFECTS.items():
            if key.startswith(('cheat_', 'debug_')):
                self.assertIn(on, OFFLINE_ONLY, key)
        names = {element.get('Name') for element in ET.parse(XML).getroot().iter('Metadata')}
        self.assertLessEqual(set(OFFLINE_ONLY), names)

    def test_online_follows_the_launcher_and_seamless_co_op(self):
        for env, expected in (({'BB_ONLINE': '1'}, True), ({'BB_ONLINE': '0'}, False), ({}, False),
                              ({'BB_PROBE': r'C:\Port\bbsc\BBSC-Launch.exe'}, True),
                              ({'BB_PROBE': r'C:\Port\bin\bb-probe.exe'}, False)):
            with mock.patch.dict(os.environ, env, clear=True):
                self.assertEqual(online(), expected, env)

    def test_patches_py_online_drops_cheats_and_third_party_patches(self):
        # The launcher's bbport.ini, its BB_PATCHES (--extra) and a player's patch file, on a blank image the size
        # of the game's (the in-game patches find unexpected code there and skip themselves).
        header = bytearray(elf_image(bytes(0x1000)))
        struct.pack_into('<Q', header, 0x40 + 0x28, 0x6000000)
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            (folder / 'eboot.elf').write_bytes(bytes(header))
            settings = folder / 'bbport.ini'
            settings.write_text('cheat_no_death=1\ndebug_camera=1\nskip_intro=1\n')
            patches = folder / 'patches'
            patches.mkdir()
            (patches / 'extra.xml').write_text(EXTERNAL)
            command = [sys.executable, str(ROOT / 'scripts/patches.py'), '--out', str(folder), '--fps', '30',
                       '--settings', str(settings), '--game-dir', str(folder), '--extra', 'Player Stealth (Read note)',
                       '--patches-dir', str(patches), '--patches-config', str(folder / 'patches.json')]
            env = {k: v for k, v in os.environ.items() if k not in ('BB_ONLINE', 'BB_PROBE')}
            env['BB_FORCE_PATCHES'] = '1'
            played = subprocess.run(command, capture_output=True, text=True, env={**env, 'BB_ONLINE': '1'})
            self.assertEqual(played.returncode, 0, played.stderr)
            self.assertIn('online play: Player Stealth (Read note), Restore Debug Camera, Player No Dead (Read note) '
                          'stay off', played.stdout)
            self.assertIn('the third-party patches extra.xml/On, extra.xml/Mask stay off', played.stdout)
            self.assertIn("from ['Larger Frame Heaps', 'More Render Commands', 'NPC Talk Crash Fix', "
                          "'Laurence Cutscene Hang Fix', 'Black Clear Colour', 'Skip Intro']", played.stdout)
            played = subprocess.run(command, capture_output=True, text=True, env=env)
            self.assertEqual(played.returncode, 0, played.stderr)
            self.assertNotIn('online play', played.stdout)
            self.assertIn("'Player Stealth (Read note)', 'Skip Intro', 'Restore Debug Camera'", played.stdout)
            self.assertIn('external extra.xml/On', played.stdout)


EXTERNAL = """<?xml version="1.0"?>
<Patch>
  <TitleID><ID>CUSA03173</ID><ID>CUSA00207</ID></TitleID>
  <Metadata Title="Bloodborne" Name="On" Author="x" PatchVer="1.0" AppVer="01.09" AppElf="eboot.bin" isEnabled="true">
    <PatchList><Line Type="bytes" Address="0x00401000" Value="9090"/></PatchList>
  </Metadata>
  <Metadata Title="Bloodborne" Name="Off" Author="x" PatchVer="1.0" AppVer="01.09" AppElf="eboot.bin">
    <PatchList><Line Type="bytes32" Address="0x00402000" Value="0x12345678"/></PatchList>
  </Metadata>
  <Metadata Title="Bloodborne" Name="Mask" Author="x" PatchVer="1.0" AppVer="01.09" AppElf="eboot.bin" isEnabled="true">
    <PatchList><Line Type="mask" Value="90 ?? 90" Offset="0"/></PatchList>
  </Metadata>
  <Metadata Title="Bloodborne" Name="Old" Author="x" PatchVer="1.0" AppVer="01.00" AppElf="eboot.bin" isEnabled="true">
    <PatchList><Line Type="bytes" Address="0x00403000" Value="90"/></PatchList>
  </Metadata>
</Patch>"""


class ExternalPatchTests(unittest.TestCase):
    def test_selection_and_unsupported_lines(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            (folder / 'extra.xml').write_text(EXTERNAL)
            (folder / 'other.xml').write_text(EXTERNAL.replace('CUSA03173', 'CUSA99999')
                                              .replace('CUSA00207', 'CUSA99998'))
            (folder / 'broken.xml').write_text('<Patch>')
            found = external_patches(folder)
            self.assertEqual([key for key, _, _ in found],
                             ['extra.xml/On', 'extra.xml/Off', 'extra.xml/Mask'])
            # The file's isEnabled; the mask patch is skipped as a whole.
            writes = compile_external(external_selection(found, None), SEGMENTS)
            self.assertEqual(writes, [(0x1000, bytes.fromhex('9090'))])
            config = folder / 'patches.json'
            config.write_text('{"enabled": ["extra.xml/Off"], "disabled": ["extra.xml/On"]}')
            writes = compile_external(external_selection(found, config), SEGMENTS)
            self.assertEqual(writes, [(0x2000, (0x12345678).to_bytes(4, 'little'))])

    def test_built_in_file_is_not_external(self):
        self.assertEqual(external_patches(XML.parent), [])

    def test_a_copy_of_the_ports_file_is_not_external(self):
        # Another installation's patches folder (the launcher's settings are shared): its
        # Bloodborne.xml's isEnabled flags (the ultrawide template among them) were all applied.
        with tempfile.TemporaryDirectory() as directory:
            copy = Path(directory) / 'patches'
            copy.mkdir()
            shutil.copy(XML, copy / 'Bloodborne.xml')
            self.assertEqual(external_patches(copy), [])
            # Also beside another installation's program, by its name alone.
            plain = Path(directory) / 'old-port'
            (plain / 'patches').mkdir(parents=True)
            (plain / 'run.py').write_text('')
            (plain / 'patches' / 'Bloodborne.xml').write_text(EXTERNAL)
            self.assertEqual(external_patches(plain / 'patches'), [])
            # A player's file of patches stays external.
            (copy / 'extra.xml').write_text(EXTERNAL)
            self.assertEqual(len(external_patches(copy)), 3)


def a_patch(name, *lines, on=True):
    """A patch of a player's own file for 1.09."""
    return (f'<Metadata Title="Bloodborne" Name="{name}" AppVer="01.09" AppElf="eboot.bin" '
            f'isEnabled="{"true" if on else "false"}"><PatchList>{"".join(lines)}</PatchList></Metadata>')


def a_line(kind, value, address='0x00401010'):
    """A line with these attributes, without the ones that are None."""
    return '<Line' + ''.join(f' {name}="{text}"' for name, text in
                             (('Type', kind), ('Address', address), ('Value', value)) if text is not None) + '/>'


def own_file(folder, name, *parts, head=''):
    path = Path(folder) / name
    path.write_text(f'<?xml version="1.0" encoding="utf-8"?><Patch>{head}{"".join(parts)}</Patch>', encoding='utf-8')
    return path


class FaultyLineTests(unittest.TestCase):
    """A player's own file with a line that cannot be read. Until 1.9.10 a missing Value and a number that does not fit
    its Type ended the start with both PLAY buttons; now only the patch with that line is left out."""
    # What is wrong: the line, and what the log and the Mods page say after "line 2 of the patch (its Address): ".
    FAULTS = {
        'a missing Value': (a_line('bytes', None), 'no Value'),
        'a missing Value of a number': (a_line('bytes32', None), 'no Value'),
        'a missing Value of a text': (a_line('utf8', None), 'no Value'),
        'an empty Value': (a_line('bytes', ''), 'an empty Value'),
        'a Value of spaces': (a_line('bytes', '  '), 'an empty Value'),
        'an empty Value of a number': (a_line('bytes16', ''), 'an empty Value'),
        'an empty Value of a float': (a_line('float32', ''), 'an empty Value'),
        'a negative bytes16': (a_line('bytes16', '-1'), "the Value '-1' does not fit in bytes16"),
        'a negative bytes32': (a_line('bytes32', '-1'), "the Value '-1' does not fit in bytes32"),
        'a negative bytes64': (a_line('bytes64', '-0x10'), "the Value '-0x10' does not fit in bytes64"),
        'a negative number in bytes': (a_line('bytes', '-1'), "the Value '-1' is not pairs of hex digits"),
        'too big for bytes16': (a_line('bytes16', '0x10000'), "the Value '0x10000' does not fit in bytes16"),
        'too big for bytes32': (a_line('bytes32', '4294967296'), "the Value '4294967296' does not fit in bytes32"),
        'too big for bytes64': (a_line('bytes64', '0x1' + '0' * 16),
                                "the Value '0x10000000000000000' does not fit in bytes64"),
        'too big for float32': (a_line('float32', '1e39'), "the Value '1e39' does not fit in float32"),
        'too much for one line of bytes': (a_line('bytes', '90' * 4097), '4097 bytes, 4096 at most in one line'),
        'too long a text': (a_line('utf8', 'a' * 4096), '4097 bytes, 4096 at most in one line'),
        'a word in bytes': (a_line('bytes', 'jump'), "the Value 'jump' is not pairs of hex digits"),
        'half a byte': (a_line('bytes', '909'), "the Value '909' is not pairs of hex digits"),
        'bytes with 0x': (a_line('bytes', '0x90'), "the Value '0x90' is not pairs of hex digits"),
        'a word in bytes16': (a_line('bytes16', 'jump'), "the Value 'jump' is not a number (hex needs 0x)"),
        'a word in bytes32': (a_line('bytes32', '3F800000'), "the Value '3F800000' is not a number (hex needs 0x)"),
        'a word in bytes64': (a_line('bytes64', 'jump'), "the Value 'jump' is not a number (hex needs 0x)"),
        'a word in float32': (a_line('float32', '1,5'), "the Value '1,5' is not a number like 1.5"),
        'a word in float64': (a_line('float64', 'jump'), "the Value 'jump' is not a number like 1.5"),
        'a long word': (a_line('bytes', 'jump' * 20), f"the Value '{'jump' * 10}...' is not pairs of hex digits"),
        'a missing Address': (a_line('bytes', '90', None), 'no Address'),
        'an empty Address': (a_line('bytes', '90', ''), 'no Address'),
        'an Address without 0x': (a_line('bytes', '90', '01A00000'), 'the Address is not a number (hex needs 0x)'),
        'a word as Address': (a_line('bytes', '90', 'jump'), 'the Address is not a number (hex needs 0x)'),
        'a missing Type': (a_line(None, '90'), 'no Type'),
        'an unknown Type': (a_line('byte', '0x90'), "unsupported patch type 'byte'"),
        'a pattern': (a_line('mask', '90', '48 8B ?? 90'), "unsupported patch type 'mask'"),
        'a long pattern': (a_line('mask', '90', '48 8B' + ' ??' * 20), "unsupported patch type 'mask'"),
    }

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.own = self.folder / 'patches'
        self.own.mkdir()

    def compiled(self, config=None):
        """(the writes, what the log says) of the player's files."""
        said = io.StringIO()
        with contextlib.redirect_stdout(said), contextlib.redirect_stderr(said):
            writes = compile_external(external_selection(external_patches(self.own), config), SEGMENTS)
        return writes, said.getvalue().splitlines()

    def test_only_that_patch_is_left_out(self):
        own_file(self.own, 'b.xml', a_patch('Another file', a_line('bytes16', '0x1234', '0x00405000')))
        for fault, (line, why) in self.FAULTS.items():
            with self.subTest(fault):
                own_file(self.own, 'a.xml', a_patch('Before', a_line('bytes', '9090', '0x00401000')),
                         a_patch('It', a_line('bytes', 'CC', '0x00402000'), line, a_line('bytes', 'CC', '0x00403000')),
                         a_patch('After', a_line('float32', '1.5', '0x00404000')))
                writes, said = self.compiled()
                self.assertEqual(writes, [(0x1000, b'\x90\x90'), (0x4000, struct.pack('<f', 1.5)),
                                          (0x5000, b'\x34\x12')])
                self.assertEqual([text for text in said if 'skipped' in text],
                                 [f'Patches: skipped a.xml/It: {self.problem(line, why)}'])
                self.assertEqual([text for text in said if 'external' in text],
                                 ['Patches: external a.xml/Before (1 writes)', 'Patches: external a.xml/After (1 writes)',
                                  'Patches: external b.xml/Another file (1 writes)'])
                # The same words for the Mods page, and none for the good ones.
                self.assertEqual([unreadable(meta) for _key, _path, meta in external_patches(self.own)],
                                 [None, self.problem(line, why), None, None])

    @staticmethod
    def problem(line, why):
        address = ET.fromstring(line).get('Address')
        if address and len(address) > 40:
            address = address[:40] + '...'
        return 'line 2 of the patch' + (f' ({address})' if address else '') + f': {why}'

    def test_the_start_goes_on(self):
        """patches.py as run.py starts it, on a blank image of the game's size: with all these faults in one file and
        without them it ends well, and the game gets the same writes, byte for byte."""
        header = bytearray(elf_image(bytes(0x1000)))
        struct.pack_into('<Q', header, 0x40 + 0x28, 0x6000000)
        (self.folder / 'eboot.elf').write_bytes(bytes(header))
        (self.folder / 'bbport.ini').write_text('skip_intro=1\n')
        good = a_patch('Good', a_line('bytes', '9090', '0x00401000'))
        env = {key: value for key, value in os.environ.items() if key not in ('BB_ONLINE', 'BB_PROBE')}

        def start():
            played = subprocess.run([sys.executable, str(ROOT / 'scripts/patches.py'), '--out', str(self.folder),
                                     '--fps', '60', '--settings', str(self.folder / 'bbport.ini'),
                                     '--game-dir', str(self.folder), '--patches-dir', str(self.own),
                                     '--patches-config', str(self.folder / 'patches.json')],
                                    capture_output=True, text=True, env={**env, 'BB_FORCE_PATCHES': '1'})
            self.assertEqual(played.returncode, 0, played.stderr)
            self.assertIn('external own.xml/Good (1 writes)', played.stdout)
            return (self.folder / 'patches.bin').read_bytes(), played.stderr
        own_file(self.own, 'own.xml', good)
        without, said = start()
        self.assertNotIn('skipped', said)
        own_file(self.own, 'own.xml', *(a_patch(fault, a_line('bytes', 'CC', '0x00402000'), line)
                                        for fault, (line, _why) in self.FAULTS.items()), good)
        with_them, said = start()
        self.assertEqual(with_them, without)
        for fault, (line, why) in self.FAULTS.items():
            self.assertIn(f'Patches: skipped own.xml/{fault}: {self.problem(line, why)}', said)

    def test_what_just_fits(self):
        long_text = 'a' * (LINE_BYTES - 1)
        fits = {('bytes', '90' * LINE_BYTES): b'\x90' * LINE_BYTES, ('bytes', ' 90 9 0'): b'\x90\x90',
                ('bytes16', '0'): bytes(2), ('bytes16', '0xFFFF'): b'\xff' * 2,
                ('bytes32', '4294967295'): b'\xff' * 4, ('bytes64', '0xFFFFFFFFFFFFFFFF'): b'\xff' * 8,
                ('float32', '-3.4e38'): struct.pack('<f', -3.4e38), ('float64', '1e39'): struct.pack('<d', 1e39),
                ('utf8', long_text): long_text.encode() + b'\0',
                ('utf8', ''): b'\0', ('utf16', ''): b'\0\0'}  # an empty text: its end only
        for (kind, value), data in fits.items():
            with self.subTest(kind=kind, value=value[:20]):
                own_file(self.own, 'a.xml', a_patch('It', a_line(kind, value)))
                self.assertEqual(self.compiled()[0], [(0x1010, data)])

    def test_a_text_as_it_stands(self):
        """XML's own signs (&amp;) are read, nothing else is: a backslash stays one. A closing zero follows."""
        own_file(self.own, 'a.xml', a_patch('8', a_line('utf8', r'a&amp;b\n\0%s&#10;ü')),
                 a_patch('16', a_line('utf16', r'a&amp;\nü')))
        self.assertEqual([data for _offset, data in self.compiled()[0]],
                         [b'a&b\\n\\0%s\n\xc3\xbc\0', b'a\0&\0\\\0n\0\xfc\0\0\0'])

    @unittest.skipUnless(os.name == 'nt', "the order of file names is Windows' there")
    def test_the_later_file_wins(self):
        """By the files' names, without regard to capitals, then as they stand in the file. What switched a patch on
        and the order in patches.json do not matter."""
        names = ['B.xml', 'a.xml', 'C.xml', '10.xml', '9.xml', '_.xml']
        itself = ['a.xml/2', '9.xml/2']  # on through their own file
        for name in names:
            own_file(self.own, name, a_patch('2', a_line('utf8', name + ' 2'), on=f'{name}/2' in itself),
                     a_patch('1', a_line('utf8', name + ' 1'), on=False))
        on = [key for name in names for key in (f'{name}/1', f'{name}/2') if key not in itself]
        config = self.folder / 'patches.json'
        in_order = ['10.xml', '9.xml', '_.xml', 'a.xml', 'B.xml', 'C.xml']
        expected = [f'{name} {patch}' for name in in_order for patch in '21']
        for order in (on, on[::-1]):
            config.write_text(json.dumps({'enabled': order, 'disabled': []}))
            self.assertEqual([data[:-1].decode() for _offset, data in self.compiled(config)[0]], expected)

    def test_a_file_that_cannot_be_read(self):
        own_file(self.own, 'good.xml', a_patch('Good', a_line('bytes', '90')))
        (self.own / 'broken.xml').write_text('<Patch>')
        (self.own / 'chinese.xml').write_bytes('<?xml version="1.0" encoding="GB2312"?><Patch/>'.encode('gb2312'))
        (self.own / 'nowhere.xml').write_bytes(b'<?xml version="1.0" encoding="nowhere"?><Patch/>')
        (self.own / 'unpacked.xml').mkdir()
        problems, said = [], io.StringIO()
        with contextlib.redirect_stderr(said):
            found = external_patches(self.own, problems=problems)
            self.assertEqual([key for key, _path, _meta in found], ['good.xml/Good'])
            self.assertEqual(len(external_patches(self.own)), 1)
        self.assertEqual([name for name, _why in problems],
                         ['broken.xml', 'chinese.xml', 'nowhere.xml', 'unpacked.xml'])
        for name, why in problems:
            self.assertTrue(why)
            self.assertEqual(said.getvalue().count(f'Patches: {name}: {why}\n'), 2)


FINGERPRINTED = """<?xml version="1.0"?>
<Patch>
  <Metadata Name="60 FPS++" AppVer="01.09" AppElf="eboot.bin">
    <PatchList>
      <Line Type="bytes" Address="0x00400100" Value="909090"/>
      <Line Type="bytes" Address="0x00400102" Value="9090"/>
      <Line Type="bytes32" Address="0x00402ffe" Value="0x12345678"/>
    </PatchList>
  </Metadata>
  <Metadata Name="Skip Intro" AppVer="01.09" AppElf="eboot.bin">
    <PatchList><Line Type="bytes" Address="0x00400800" Value="90"/></PatchList>
  </Metadata>
</Patch>"""


def elf_image(code):
    """ELF64 with one PT_LOAD: `code` at vaddr 0 (file offset 0x1000), memory size 0x4000."""
    header = bytearray(0x1000)
    struct.pack_into('<Q', header, 0x20, 0x40)
    struct.pack_into('<HH', header, 0x36, 56, 1)
    struct.pack_into('<IIQQQQQQ', header, 0x40, 1, 5, 0x1000, 0, 0, len(code), 0x4000, 0x1000)
    return bytes(header) + bytes(code)


class FingerprintTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.xml = Path(directory.name) / 'patches.xml'
        self.xml.write_text(FINGERPRINTED)
        self.code = bytearray(range(256)) * 48  # 0x3000 bytes; the image is zero after that

    def fingerprint(self, code):
        return patch_fingerprint(elf_image(code), self.xml, '01.09')

    def test_sites_merge_and_ignore_other_patches(self):
        self.assertEqual(patch_sites(self.xml, '01.09'), [(0x100, 0x104), (0x2ffe, 0x3002)])

    def test_image_bytes_past_the_file_are_zero(self):
        self.assertEqual(eboot_bytes(elf_image(self.code), 0x2ffe, 0x3002),
                         bytes(self.code[0x2ffe:]) + b'\0\0')

    def test_only_patched_bytes_count(self):
        expected = self.fingerprint(self.code)
        other = bytearray(self.code)
        other[0x800] ^= 0xff  # written only by a patch outside the fingerprint
        other[0x50] ^= 0xff
        self.assertEqual(self.fingerprint(other), expected)
        other[0x103] ^= 0xff
        self.assertNotEqual(self.fingerprint(other), expected)

    @unittest.skipUnless((ROOT / 'out/eboot.elf').is_file(), 'needs a run of the game (out/eboot.elf)')
    def test_stored_fingerprint_matches_the_prepared_game(self):
        # Fails after the FPS or resolution patches change: update PATCH_FINGERPRINTS.
        self.assertTrue(eboot_matches_patches(ROOT / 'out/eboot.elf'))


def with_patches_applied(elf, names):
    """`elf` with the named patches written over it, as a modified eboot.bin ships them."""
    out = bytearray(elf)
    phoff, = struct.unpack_from('<Q', elf, 0x20)
    phentsize, phnum = struct.unpack_from('<HH', elf, 0x36)
    loads = []
    for i in range(phnum):
        kind, _f, offset, vaddr, _p, filesz, _m, _a = struct.unpack_from('<IIQQQQQQ', elf, phoff + i * phentsize)
        if kind == 1:
            loads.append((vaddr, offset, filesz))
    for at, data in compile_patches(XML, names, '01.09', SEGMENTS):
        vaddr, offset, _size = next(l for l in loads if l[0] <= at < l[0] + l[2])
        out[offset + at - vaddr:offset + at - vaddr + len(data)] = data
    return bytes(out)


@unittest.skipUnless((ROOT / 'out/eboot.elf').is_file(), 'needs a run of the game (out/eboot.elf)')
class PatchGroupTests(unittest.TestCase):
    """A modified eboot.bin keeps the groups of patches whose code it did not change."""

    def setUp(self):
        self.clean = (ROOT / 'out/eboot.elf').read_bytes()
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.dir = Path(directory.name)

    def groups(self, elf):
        path = self.dir / 'eboot.elf'
        path.write_bytes(elf)
        return matching_groups(path)

    def test_clean_game_has_every_group(self):
        self.assertEqual(self.groups(self.clean), set(PATCH_GROUPS))

    def test_a_60_fps_eboot_keeps_resolution_and_effects(self):
        modified = with_patches_applied(self.clean, ['60 FPS++'])
        self.assertEqual(self.groups(modified), {'resolution', 'effects'})
        self.assertFalse(eboot_matches_patches(self.dir / 'eboot.elf'))

    def test_changed_resolution_code_keeps_the_frame_rate(self):
        modified = with_patches_applied(self.clean, [RESOLUTION_TEMPLATE])
        self.assertEqual(self.groups(modified), {'fps', 'effects'})

    def test_loaded_image_gives_the_same_groups(self):
        # run.py checks eboot.bin's image before prepare.py writes eboot.elf.
        modified = with_patches_applied(self.clean, ['60 FPS++'])
        image = bytearray(0x6000000)
        phoff, = struct.unpack_from('<Q', modified, 0x20)
        phentsize, phnum = struct.unpack_from('<HH', modified, 0x36)
        for i in range(phnum):
            kind, _f, offset, vaddr, _p, filesz, _m, _a = struct.unpack_from('<IIQQQQQQ', modified, phoff + i * phentsize)
            if kind == 1:
                image[vaddr:vaddr + filesz] = modified[offset:offset + filesz]
        self.assertEqual(image_groups(image), {'resolution', 'effects'})

    def test_ultrawide_without_the_frame_rate(self):
        # patches.py on a 60 fps eboot.elf with a 32:9 output: the resolution and ultrawide
        # writes, no FPS ones.
        (self.dir / 'eboot.elf').write_bytes(with_patches_applied(self.clean, ['60 FPS++']))
        settings = self.dir / 'bbport.ini'
        settings.write_text('output_res=5120x1440\nupscaler=fsr4\npreset=0\nquit_to_desktop=0\n')
        result = subprocess.run([sys.executable, str(ROOT / 'scripts/patches.py'), '--out', str(self.dir),
                                 '--fps', '30', '--settings', str(settings), '--game-dir', str(self.dir),
                                 '--render-res', '5120x1440', '--output-res', '5120x1440'],
                                capture_output=True, text=True, env={**os.environ, 'BB_FORCE_PATCHES': ''})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('frame rate code differs', result.stdout)
        self.assertIn('ultrawide 5120x1440', result.stdout)
        blob = (self.dir / 'patches.bin').read_bytes()
        self.assertGreater(struct.unpack_from('<Q', blob, 16)[0], 0)

    def test_an_external_resolution_patch_does_not_mix_with_the_ports(self):
        # A player's shadPS4 Bloodborne.xml with Kyo's 21:9 2560x1080 patch on, output 2560x1440:
        # both were applied over the same code and the picture was cut off (reported on 1.9.5 beta 2).
        (self.dir / 'eboot.elf').write_bytes(self.clean)
        text = XML.read_text(encoding='utf-8')
        start = text.index('<Metadata Title="Bloodborne" Name="Resolution Patch 2560x1080 (21:9)"')
        block = text[start:text.index('</Metadata>', start) + len('</Metadata>')]
        patches = self.dir / 'patches'
        patches.mkdir()
        (patches / 'Bloodborne.xml').write_text(f'<?xml version="1.0"?>\n<Patch>\n{block}\n</Patch>\n', encoding='utf-8')
        config = self.dir / 'patches.json'
        config.write_text('{"enabled": ["Bloodborne.xml/Resolution Patch 2560x1080 (21:9)"], "disabled": []}')
        settings = self.dir / 'bbport.ini'
        settings.write_text('output_res=2560x1440\nupscaler=fsr4\npreset=1\nquit_to_desktop=0\nrebirth=0\n')
        result = subprocess.run([sys.executable, str(ROOT / 'scripts/patches.py'), '--out', str(self.dir),
                                 '--fps', '60', '--settings', str(settings), '--game-dir', str(self.dir),
                                 '--render-res', '1706x960', '--output-res', '2560x1440',
                                 '--patches-dir', str(patches), '--patches-config', str(config)],
                                capture_output=True, text=True, env={**os.environ, 'BB_FORCE_PATCHES': ''})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('Resolution Patch 2560x1080 (21:9) skipped: the port sets the resolution', result.stdout)
        self.assertIn('Patches: scene 1706x960', result.stdout)


def param_sfo(app_ver):
    """param.sfo with the single string entry APP_VER."""
    key, value = b'APP_VER\0', app_ver.encode() + b'\0'
    keys, values = 20 + 16, 20 + 16 + len(key)
    return (struct.pack('<4sIIII', b'\0PSF', 0x101, keys, values, 1)
            + struct.pack('<HHIII', 0, 0x204, len(value), len(value), 0) + key + value)


class GameVersionTests(unittest.TestCase):
    def game(self, app_ver, eboot=True):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        game = Path(directory.name)
        (game / 'sce_sys').mkdir()
        (game / 'sce_sys/param.sfo').write_bytes(param_sfo(app_ver))
        if eboot:
            (game / 'eboot.bin').write_bytes(b'eboot')
        return game

    def test_goty_dump_with_the_109_code_is_109(self):
        # Game of the Year discs say APP_VER 01.00 over the 1.09 executable.
        with mock.patch('patches.eboot_is_109', return_value=True):
            self.assertEqual(game_app_version(self.game('01.00')), '01.09')

    def test_other_code_keeps_the_app_ver(self):
        with mock.patch('patches.eboot_is_109', return_value=False):
            self.assertEqual(game_app_version(self.game('01.00')), '01.00')

    def test_missing_eboot_keeps_the_app_ver(self):
        with mock.patch('patches.eboot_is_109') as check:
            self.assertEqual(game_app_version(self.game('01.00', eboot=False)), '01.00')
        check.assert_not_called()

    def test_109_app_ver_skips_the_fingerprint(self):
        with mock.patch('patches.eboot_is_109') as check:
            self.assertEqual(game_app_version(self.game('01.09')), '01.09')
        check.assert_not_called()

    def test_unreadable_eboot_is_not_109(self):
        game = self.game('01.00')
        self.assertFalse(eboot_is_109(str(game / 'eboot.bin')))

    def test_eboot_with_a_109_group_is_109(self):
        # Not mocked: the check must work with PATCH_FINGERPRINTS' per-group hashes. The size argument (1, 2)
        # keeps eboot_is_109's cache from answering the second check with the first one's result.
        game = self.game('01.00')
        eboot = bytearray(elf_image(b'\0' * 16))
        eboot[:7] = b'\x7fELF\x02\x01\x01'  # parse_self: a little-endian ELF64 for x86-64
        struct.pack_into('<H', eboot, 0x12, 62)
        (game / 'eboot.bin').write_bytes(eboot)
        with mock.patch.dict('patches.PATCH_FINGERPRINTS', {'01.09': {'fps': 'other', 'resolution': 'other'}}):
            self.assertFalse(eboot_is_109(str(game / 'eboot.bin'), 1))
        expected = {'fps': 'other', 'resolution': patch_fingerprint(
            elf_image(b'\0' * 16), names=PATCH_GROUPS['resolution'])}
        with mock.patch.dict('patches.PATCH_FINGERPRINTS', {'01.09': expected}):
            self.assertTrue(eboot_is_109(str(game / 'eboot.bin'), 2))


class SsrCrashGuardPatchTests(unittest.TestCase):
    @staticmethod
    def _mock_eboot_bytes(overrides=None):
        sys.path.insert(0, str(ROOT / 'scripts'))
        import crash_guards
        import pc_menu

        chunks = {
            crash_guards.EVENT_CASE: crash_guards.EVENT_CASE_BYTES,
            crash_guards.TEX_QUERY_SITE: crash_guards.TEX_QUERY_ORIGINAL,
            crash_guards.VISCERAL_SITE: crash_guards.VISCERAL_SITE_BYTES,
            crash_guards.GNM_COPY_SITE: crash_guards.GNM_COPY_BYTES + bytes.fromhex('415641554154'),
            0x21688A2: bytes.fromhex('410fb65e3b'),
            crash_guards.GNM_COPY_CAVE: bytes(crash_guards.GNM_COPY_CAVE_END - crash_guards.GNM_COPY_CAVE),
            0x21C2128: bytes.fromhex('4d85ff7445'),
            0x21C23E0: bytes.fromhex('4c89bde8feffff'),
            0x21C2430: bytes.fromhex('742f'),
            0x21C2458: bytes.fromhex('7407'),
            crash_guards.SSR_SITE: crash_guards.SSR_ORIGINAL,
            0x21C24D5: bytes.fromhex('4c8bbde8feffff498b4748'),
            0x21C26E3: bytes.fromhex('0f84e7010000'),
            crash_guards.SSR_LOOP_EXIT: bytes.fromhex('4d85f67421'),
            0x21C295D: bytes.fromhex('b3014d85ff7418'),
        }
        for addr, hexbytes in pc_menu.ORIGINAL.items():
            chunks[addr] = bytes.fromhex(hexbytes)
        if overrides:
            chunks.update(overrides)

        def reader(_elf, start, end):
            if start in chunks and len(chunks[start]) == end - start:
                return chunks[start]
            raise ValueError(f'mock eboot mismatch at {start:#x}')

        return reader

    @staticmethod
    def _parse_writes(blob):
        sig, base, count = struct.unpack_from('<8sQQ', blob)
        assert sig == b'BBPATCH2' and base == EBOOT_BASE
        pos = 24
        out = []
        for _ in range(count):
            at, length = struct.unpack_from('<QQ', blob, pos)
            pos += 16
            out.append((at, blob[pos:pos + length]))
            pos += length
        assert pos == len(blob)
        return out

    def _compile(self, ssr_on, overrides=None):
        import contextlib
        import io
        import patches
        import crash_guards

        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / 'out'
            out.mkdir()
            (out / 'eboot.elf').write_bytes(elf_image(b'\0' * 16))
            settings = Path(tmp) / 'bbport.ini'
            settings.write_text(
                f'output_res=1920x1080\nupscaler=off\npreset=0\neffect_ssr={int(ssr_on)}\n'
                'quit_to_desktop=0\nrebirth=0\npc_menu=1\nsteady_cloth=0\n',
                encoding='utf-8',
            )
            argv = [
                'patches.py', '--out', str(out), '--xml', str(XML), '--game-dir', tmp,
                '--settings', str(settings), '--fps', '60', '--output-res', '1920x1080',
            ]
            reader = self._mock_eboot_bytes(overrides)
            env = {k: v for k, v in os.environ.items() if k not in ('BB_FORCE_PATCHES', 'BB_CRASH_GUARDS')}
            env.update({
                'BB_ONLINE': '1',
                'BB_QUIT_TO_DESKTOP': '0',
                'BB_REBIRTH': '0',
                'BB_CLOTH_TIME': '0',
                'BB_FOLIAGE_TIME': '0',
                'BB_AIR_DRAG': '0',
                'BB_EFFECT_TIME': '0',
            })
            buf = io.StringIO()
            with mock.patch.dict(os.environ, env, clear=True), \
                 mock.patch('patches.game_app_version', return_value='01.09'), \
                 mock.patch('patches.matching_groups', return_value=set(PATCH_GROUPS)), \
                 mock.patch('patches.eboot_segments', return_value=SEGMENTS), \
                 mock.patch('patches.eboot_bytes', side_effect=reader), \
                 mock.patch.object(sys, 'argv', argv), \
                 contextlib.redirect_stdout(buf):
                patches.main()
            return self._parse_writes((out / 'patches.bin').read_bytes()), buf.getvalue(), crash_guards

    def test_ssr_enabled_adds_loop_abort_guards_and_respects_pc_settings_runtime_table(self):
        writes, out, cg = self._compile(True)
        self.assertIn("'Crash guards'", out)
        self.assertIn("'SSR null guard'", out)
        self.assertIn("'SSR loop-abort guard'", out)
        for item in cg.code_writes() + cg.ssr_code_writes():
            self.assertIn(item, writes)

    def test_ssr_disabled_omits_ssr_loop_abort_guards(self):
        writes, out, cg = self._compile(False)
        self.assertIn("'Crash guards'", out)
        self.assertNotIn("'SSR null guard'", out)
        for item in cg.code_writes():
            self.assertIn(item, writes)
        for item in cg.ssr_code_writes():
            self.assertNotIn(item, writes)

    def test_ssr_enabled_fails_closed_when_ssr_site_differs(self):
        with self.assertRaises(ValueError):
            self._compile(True, overrides={0x21C2461: b'\x90' * 12})


if __name__ == '__main__':
    unittest.main()
