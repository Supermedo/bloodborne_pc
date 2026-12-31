# SPDX-License-Identifier: GPL-2.0-or-later
"""Help for the problems any installation can run into, whatever the release: the game files
(the clean 1.09 eboot.bin, a complete unpack, the right folder), Windows (the page file, an
antivirus, synced folders) and the graphics card. The launcher checks what it can on its own,
reads the log after a failed start for the known messages, and shows each fix step by step on
its Help page; the same steps the FAQ of the community Discord gives.

Logic first (no Tk, tested in tests/test_launcher_help.py), the Help page after it (HelpMixin).
The launcher module binds itself (bind()) for its helpers and texts.
"""
import ctypes
import hashlib
import os
import re
import threading
import webbrowser
from pathlib import Path

import bbport_theme as theme
import bbport_two_play as two_play
import bbport_lang_motion as motion_text

L = None  # bbport_launcher_win, set by bind()
DISCORD = 'https://discord.gg/WtYT4fXhEN'  # the community Discord (bbport.de); the old invite expired
# Help & Support on the community forum: help is asked there since 28 October 2026, not in the Discord any more.
FORUM_HELP = 'https://forum.bbport.de/t/help-support'
EBOOT_SIZE = 93_825_704  # the clean 1.09 eboot.bin as the update PKG unpacks it
EBOOT_ELF_SIZE = 93_667_640  # the same file as a plain ELF, as some dumpers write it (US CUSA00900 seen so)
# The 1.09 image with Lance McDonald's 60 fps patch built in (run.py LANCE_60FPS_IMAGE).
LANCE_60FPS_IMAGE = 'bbc91f4dff6bc3118b039464289e39878a8fdfc802a07fab9d5fe84d935a676f'
GUEST_MEMORY_GB = {'1080': 6, 'high': 10}  # what the game reserves at its start, with the page file


def bind(module):
    global L
    L = module


def _(*texts):
    """Translated; a page named by an older name (Game & language) by its name now."""
    return L.renamed(L._(*texts)) if L else texts[0]


def step_text(step):
    text = _(step)
    if step == motion_text.HELP_KEYS['Disable']:
        return text.format(expert=_('Expert view'), graphics=_('All graphics'),
                           option=_('Object motion vectors'))
    return text


def number(value, digits=0):
    """A number as the launcher's language writes it: 93,825,704 / 93.825.704; 29.3 / 29,3."""
    text = f'{value:,.{digits}f}'
    language = str(getattr(L, 'LANG', 'en') or 'en')[:2]
    if language in ('de', 'es', 'it', 'pt'):
        text = text.replace(',', '\0').replace('.', ',').replace('\0', '.')
    elif language in ('fr', 'ru'):
        text = text.replace(',', '\u202f').replace('.', ',')
    return text


# ---- what can go wrong, and the fix ---------------------------------------------------------------
# key: (title, what it means, [steps]). Only problems every release can have.
TOPICS = {
    'eboot_modified': (
        'eboot.bin is not the clean 1.09 one',
        'Re-uploaded 1.09 updates often have a 60 FPS patch or other changes built into eboot.bin. The port '
        'brings its own 60 FPS and patches only the clean file: with a changed one the game runs at 30 FPS, the '
        'effect options do nothing, and some patches (Lance McDonald\'s 60 FPS) crash the gestures menu '
        'or the cutscene after Rom.',
        ["Use the eboot.bin of an unmodified 1.09 update, in a new, empty folder. Don't use a loose "
         'eboot.bin someone shared.',
         'Copy eboot.bin from it into your game folder (Game & language > Game folder) and replace the old one. '
         'Make sure it is that folder, not another copy of the game.',
         'Right-click eboot.bin > Properties: the clean file is exactly 93,825,704 bytes (93,667,640 if your '
         'dump tool wrote it as a plain ELF file).',
         'Mods must not bring their own eboot.bin: the check at the top of this page names any that do.']),
    'eboot_truncated': (
        'eboot.bin is cut off',
        'It is shorter than the clean file: unpacking or copying it stopped early (the log then says "prepare '
        'failed: out of bounds").',
        ['Put the base game and the 1.09 update into two new, empty folders again.',
         'Check the size: eboot.bin of the update is exactly 93,825,704 bytes (89.4 MB), or 93,667,640 bytes as '
         'a plain ELF file.',
         'Copy everything from the update folder into the base game folder and replace the files.']),
    'eboot_unreadable': (
        'eboot.bin cannot be read',
        'It is neither the original file (a PS4 SELF file) nor a plain ELF file: it is still encrypted, another '
        'tool has converted it, or it is not from Bloodborne.',
        ['Use the eboot.bin of an unmodified 1.09 update (exactly 93,825,704 bytes, or 93,667,640 as a plain ELF '
         'file).',
         'Copy it again even if yours has that size: the size alone does not show damage.']),
    'program_files': (
        'A program file of the game is not the original',
        'eboot.bin or a file in sce_module was converted by another tool or comes from another release (the log '
        'says "is not the original file"). The port reads them as they come from a dump of your own game.',
        ['Put the base game and the 1.09 update into two new, empty folders again.',
         'Copy everything from the update folder into the base game folder and replace the files.',
         'Choose that folder in the launcher: eboot.bin is exactly 93,825,704 bytes, and sce_module comes from '
         'the same dump.']),
    'version': (
        'The game is not version 1.09',
        'The community patches (60 FPS and more, the effect options) exist for 1.09 only; other versions run at '
        '30 FPS.',
        ['Put the 1.09 update into a new, empty folder again.',
         'Open it, press Ctrl + A, then Ctrl + C.',
         'Open the base game folder (the one with dvdroot_ps4), press Ctrl + V and choose Replace the files in '
         'the destination.']),
    'update_only': (
        'Only the update folder was chosen',
        'The folder has eboot.bin but not the whole game (the log says gxshader.shaderbnd.dcx not found).',
        ['Copy everything from the update folder into the base game folder (replace the files).',
         'Choose the base game folder in Game & language. Its dvdroot_ps4 has about 29 GB in about 28,800 files.']),
    'empty_files': (
        'Files of the game are empty',
        'Unpacking broke: some files have 0 bytes.',
        ['Put the base game and the 1.09 update into new, empty folders again, then copy the update into the '
         'base game again.']),
    'mixed_versions': (
        'Files of different versions are mixed',
        "The port's program (bin\\bb-probe.exe) and its scripts come from different versions, for example after a "
        'test build was unpacked over an older version or only part of a package was copied. The game then stops at '
        'the start with a black screen (the log says "bad patch entry").',
        ['Download the whole package of the version you want to play.',
         'Unpack all of it over this folder and replace the files, or into a new, empty folder.']),
    'page_file': (
        'Windows has too little memory for the start',
        'The game reserves about 6 GB at its start (10 GB at 1440p and 4K) in one block, from the RAM and the '
        'page file together. When Windows refuses, the game closes at once with code 3 (the log says "cannot '
        'create … MiB of guest memory").',
        ['Press Win + R, type sysdm.cpl, press Enter.',
         'In the System Properties window that opens: the Advanced tab > Performance: Settings…, there the '
         'Advanced tab > Virtual memory: Change…',
         'Tick Automatically manage paging file size for all drives. Still crashing: untick it, select a drive '
         'with free space, Custom size: initial 16384, maximum 32768, then Set.',
         'OK, then restart the PC: the change works only after a restart.',
         'Close browsers and other big programs before you press PLAY.']),
    'antivirus': (
        'An antivirus blocks the port\'s files',
        'The launcher rebuilds a few files at every start; an antivirus that scans them at that moment blocks '
        'them (the log says PermissionError [WinError 32] or WinError 5).',
        ['Start menu > Windows Security > Virus & threat protection > Manage settings.',
         'Exclusions > Add or remove exclusions > Add an exclusion > Folder: the port folder (the one with '
         'Bloodborne.exe).',
         'Another antivirus (Avast, Norton, …): add the port folder to its exceptions there.',
         'Still there: move the port to a plain folder like C:\\Games\\BBPort.']),
    'location': (
        'The port is in a synced or protected folder',
        'OneDrive (Desktop and Documents often are synced) and Program Files lock or move files while the port '
        'writes them.',
        ['Move the whole port folder to a plain folder like C:\\Games\\BBPort and start Bloodborne.exe from there.']),
    'other_install': (
        'A folder of another installation is in use',
        "The mods or cache folder in the launcher's settings lies in another port folder (an earlier version or a "
        "test build): both installations share it. Another version's shader cache can crash the game, and its mods "
        'apply here too.',
        ['Click the button below: this installation uses its own mods and cache folders again. The saves folder '
         'stays, and with it your characters and achievements.']),
    'vram': (
        'The graphics card\'s memory runs full',
        'Cards with 6 GB or less, or the log says ErrorOutOfDeviceMemory or "memory pressure": textures no '
        'longer fit, the game stutters, shows broken faces or crashes.',
        ['All graphics (expert view): Quality preset Balanced or Performance (DLSS on GeForce RTX cards).',
         'Model detail (LOD) "As in the game", object motion vectors off.',
         'Close your browser and other programs while playing.']),
    'omv_rx6000': (
        motion_text.HELP_KEYS['Title'],
        motion_text.HELP_KEYS['Context'],
        [motion_text.HELP_KEYS[key] for key in ('Disable', 'Repeat', 'Report')]),
    'driver': (
        'The graphics driver stopped (device lost)',
        'The game needs Vulkan 1.3 and a current driver; an old or crashed driver ends the game with '
        '"device lost".',
        ['Update the driver: NVIDIA App, AMD Software (Adrenalin) or Intel Driver & Support Assistant.',
         'Restart the PC after installing it.',
         'Overclocked graphics card or memory: try the standard clocks.',
         'Close overlays such as MSI Afterburner and RivaTuner (RTSS): they hook into the graphics driver.']),
    'gpu_unseen': (
        'The game does not use your graphics card',
        "Windows has the card, but its Vulkan driver does not answer or is too old for the port: the game then runs "
        "on the processor's graphics, much slower, or finds no card at all. Usually a driver update went wrong, or "
        'one driver was installed over another.',
        ['NVIDIA: download the current driver from nvidia.com, start it, choose Custom (Advanced) and tick Perform '
         'a clean installation.',
         'AMD: start the current AMD Software (Adrenalin) installer and choose Factory Reset.',
         'Restart the PC after installing it.',
         'Still the same: remove the driver with Display Driver Uninstaller (DDU) in Safe Mode, then install it '
         'again.',
         'VK_ICD_FILENAMES or VK_DRIVER_FILES in the Windows environment variables: delete them. Vulkan then loads '
         'only the drivers they name.']),
    'vc_runtime': (
        'The Microsoft Visual C++ Redistributable is missing',
        "AMD's FSR 4 and frame generation files for DirectX 12 need it. Without it Windows cannot load them, and "
        'the launcher offers them as unavailable.',
        ['Download it from Microsoft (the button below), run it and let it install.',
         'Then close the launcher and start it again.']),
    'game_location': (
        'The game folder is in a synced folder',
        'OneDrive, Dropbox and Google Drive keep files online only until they are opened, and lock them while '
        'they sync: the game then hangs while loading or shows only a black screen.',
        ['Move the whole game folder (the one with eboot.bin) to a plain folder like C:\\Games\\CUSA03173.',
         'Then choose it again (the button below).']),
    'game_files': (
        'Game files are damaged',
        'Files of the game folder are not those of the clean 1.09: a copy or an unpack that went wrong, or a mod '
        'copied into the game folder. The game can then hang while loading, lose parts of the map, or crash in '
        'one place.',
        ['Unpack the base game and the 1.09 update into a new, empty folder again, and copy the update over the '
         'base game.',
         'Or copy only the files the check names from that new unpack into your game folder.',
         'Mods belong on the Mods page, not in the game folder.']),
    'firewall': (
        'Windows Firewall blocks the game',
        'Windows asked whether bb-probe.exe may use the network, and the answer was Cancel: it now blocks the '
        "game's incoming connections, and summons or joining others can fail.",
        ['Click the button below: Windows Defender Firewall with Advanced Security opens.',
         'Inbound Rules: delete the rules named bb-probe.exe that have a red sign (right-click > Delete).',
         'Start the game online, and when Windows asks again, click Allow.']),
    'black_screen': (
        'Only a black screen',
        'The game starts but shows nothing, or the picture breaks after a driver update: its shader cache no longer '
        'fits the driver.',
        ['Clear the shader cache (the button below). The next start stutters for a few minutes while it is '
         'built again.',
         'Still black: update the graphics driver and restart the PC.']),
    'shader_cache': (
        'Stutter in the first minutes',
        'Normal: the port builds its shader cache the first time it sees each effect. It is kept for the next '
        'starts.',
        ['Play on: it gets smooth once an area has been seen. After a driver update the cache is built again.']),
    'save_lost': (
        'A character is gone or the save is broken',
        'The Load Game menu is empty, a character is missing, or the game says the save is damaged. Before every '
        'start the launcher backs up your saves, so you can go back to how they were.',
        ['Close the game.',
         'Saves page, Backups: put back the newest backup from before the problem ("Before playing" with the '
         'date of your last good session).',
         'Your current saves are backed up first: trying an older backup loses nothing.',
         'Only one character is affected: under Your characters, open its earlier states and put back just that '
         'one.',
         'The character came from another version and there is no backup yet: import it again under '
         '"From other versions".']),
    'controller': (
        'The controller does nothing',
        'The game reads controllers the same way the controller test on the Controls page does: what lights up '
        'there reaches the game.',
        ['Open the controller test and press the buttons.',
         'Nothing lights up: connect the controller again (a cable is the surest), and close tools that take it '
         'over, like DS4Windows.',
         'Started from Steam: in the game\'s Steam properties, try Steam Input on or off.']),
    'shadnet_rejected': (
        'The shadNet server turned this port away',
        "shadPS4's public shadNet server checks which program connects and doesn't accept this port's version at the "
        'moment. The game then plays offline. Your account and your settings are fine.',
        ['Online play: Play with SuperMedo Server, then Sign in with Discord.',
          'Seamless co-op: choose SuperMedo Seamless co-op under Co-op pool, with the same account.',
         # The page offers an own server only when Seamless co-op opened the launcher (started_by_bbsc).
         "A friend's own server: open this launcher from Seamless co-op (OPEN BBPORT LAUNCHER + BBSC), then "
         'choose Own server and enter the address from the person who runs it under Server address.']),
    # Playing with others: the account, the party code, and the bells in the game (BBSC's for Seamless co-op).
    'play_together': (
        'Playing together online',
        'Online play needs a free SuperMedo account and the same game version (1.09) for everyone. Friends find '
        'each other with a party code from this launcher.',
        ['Online play: tick Play online, choose SuperMedo Server or SuperMedo Seamless co-op (everyone the same), '
         'and sign in: with Discord, with your Online ID and password, or with a new account.',
         "Party: one of you makes a party code and sends it, the others join with it. Leave the password in the "
         "game's network settings empty: the party brings you together.",
         'SuperMedo Server: in the game, summon and join as on the PS4, with the Beckoning Bell and the Small '
         'Resonant Bell.',
         'Seamless co-op: in the game, any of you can host. The host rings the Hunt Bell, the others ring the Kin '
         "Bell. The host's Seamless co-op settings count for the session.",
         "A new character in Seamless co-op: ring the bells for the first time in the Hunter's Dream, at the Doll, "
         'once you have chosen your weapon.',
         'Nobody shows up: Test connection on the Online play page, and when Windows asks about the firewall, '
         'click Allow.']),
    'steam_layout': (
        'Steam turns the controller into a mouse and keyboard',
        "With Steam open, its Desktop Layout sends mouse movement and key presses for a controller it manages, on "
        'top of the controller itself: the camera turns on its own and buttons do two things. The port ignores '
        'that mouse movement while the controller is used; the key presses it cannot tell apart.',
        ['Steam: Settings > Controller > Desktop Layout: turn it off, or turn Steam Input off for your type of '
         'controller.',
         'Or add Bloodborne.exe to Steam (Add a Non-Steam Game), then its Properties > Controller > Disable Steam '
         'Input.']),
    'smartscreen': (
        '"Windows protected your PC"',
        'Windows shows this for programs it does not know yet.',
        ['Click More info, then Run anyway.']),
}
TOPIC_ORDER = ['eboot_modified', 'eboot_truncated', 'eboot_unreadable', 'program_files', 'version', 'update_only',
               'empty_files', 'game_files', 'page_file', 'antivirus', 'location', 'game_location', 'save_lost',
               'controller', 'black_screen', 'vram', 'gpu_unseen', 'driver', 'vc_runtime', 'shader_cache',
               'play_together', 'firewall', 'smartscreen']
# Buttons under a topic's steps: (text, launcher method). They do the step for the player.
TOPIC_ACTIONS = {'black_screen': [('Clear the shader cache', 'clear_cache')],
                 'page_file': [('Open the memory settings', 'open_memory_settings')],
                 'antivirus': [('Open Windows Security', 'open_windows_security')],
                 'location': [('Open the port folder', 'open_port_folder')],
                 'other_install': [("Use this installation's own folders", 'use_own_folders')],
                 'eboot_modified': [('Open the game folder', 'open_game_folder')],
                 'eboot_truncated': [('Open the game folder', 'open_game_folder')],
                 'eboot_unreadable': [('Open the game folder', 'open_game_folder')],
                 'update_only': [('Choose the game folder', 'choose_game_page')],
                 'save_lost': [('Open the backups', 'open_backups')],
                 'controller': [('Open the controller test', 'open_controller_test')],
                 'vc_runtime': [('Download it from Microsoft', 'open_vc_redist')],
                 'game_location': [('Choose the game folder', 'choose_game_page')],
                 'game_files': [('Check the game files', 'check_game_files')],
                 'firewall': [('Open the firewall settings', 'open_firewall_settings')],
                 'shadnet_rejected': [('Open Online play', 'open_online_page')],
                 'play_together': [('Open Online play', 'open_online_page')]}
TOPIC_ORDER += [key for key in TOPICS if key not in TOPIC_ORDER]  # topics added later: at the end

# The game's and run.py's messages that name the cause of a failed start or crash.
LOG_HINTS = [
    (r'of guest memory|page file is too small|commit limit', 'page_file'),
    # also open()'s own words for it, and the game's program taken into an antivirus's quarantine (run.py)
    (r'WinError (?:32|5)\b|PermissionError|Errno 13\b|bb-probe\.exe is missing', 'antivirus'),
    (r'out of bounds: 0x', 'eboot_truncated'),
    (r'gxshader\.shaderbnd\.dcx', 'update_only'),
    (r'bad patch entry|Files: \d+ differ from the package', 'mixed_versions'),
    (r'not the 01\.09 build|Lance McDonald', 'eboot_modified'),
    (r'expected PS4 SELF', 'eboot_unreadable'),
    (r'is not the original file', 'program_files'),
    (r'ErrorOutOfDeviceMemory|Texture cache: memory pressure', 'vram'),
    (r'ErrorDeviceLost|device lost', 'driver'),
    (r'Vulkan: the drivers it loads are limited by', 'gpu_unseen'),  # run.py: VK_ICD_FILENAMES and the like
    (r"Server rejected this client|doesn't accept your shadPS4 build", 'shadnet_rejected'),
    (r"Input: mouse motion from Steam's Desktop Layout", 'steam_layout'),
    (r'Fault: .* at (?:amdvlk|amdxc|nvoglv|nvvk|nvwgf|igvk|igxe|igd)\w*\.dll', 'driver'),
]


# Lines of a game that went on but worked differently than the player expects: (text in the line,
# Help topic). The launcher says it once the game is closed (after_exit), with NOTICE_INTROS.
GAME_NOTICES = [("doesn't accept your shadPS4 build", 'shadnet_rejected'),
                ("Input: mouse motion from Steam's Desktop Layout", 'steam_layout')]
NOTICE_INTROS = {'shadnet_rejected': 'Online play was off this time. Its log names the cause:',
                 'steam_layout': "The controller's input was doubled this time. Its log names the cause:"}


def ssbo_device_loss(text):
    """Track the active path at device loss; this is context, not a cause diagnosis."""
    active = False
    for line in (text or '').splitlines():
        if 'Object motion: storage path ' in line:
            active = bool(re.search(r'Object motion: storage path SSBO\b', line))
        elif re.search(r'Object motion: (?:off\b|.*(?:unsupported|failed), off\b)', line):
            active = False
        if active and re.search(r'ErrorDeviceLost|\bdevice lost\b', line):
            return True
    return False


def hints_in_log(text):
    """The topics whose messages the log has, in the order of LOG_HINTS. The texture cache's "memory pressure" lines
    only say it evicted textures to stay inside its budget, which it does on every card: in a game that ended with a
    device loss, the lost device is the cause shown first (a TDR on an 8 GB card with 3.7-5 GB in use was shown as
    full video memory). Only the driver's own ErrorOutOfDeviceMemory keeps video memory first."""
    topics = [topic for pattern, topic in LOG_HINTS if re.search(pattern, text or '')]
    if 'vram' in topics and 'driver' in topics and 'ErrorOutOfDeviceMemory' not in (text or ''):
        topics.remove('vram')
        topics.insert(topics.index('driver') + 1, 'vram')
    if 'driver' in topics and ssbo_device_loss(text):
        topics.insert(topics.index('driver'), 'omv_rx6000')
    return topics


def hints_for_game(text, game_dir):
    """hints_in_log for the game in game_dir. Any eboot.bin whose program does not build makes the log say "out of
    bounds": one of the clean file's size is then damaged, not cut off (eboot_state), and its topic must not send
    the player to check a size that is right (R78)."""
    topics = hints_in_log(text)
    try:
        full = bool(game_dir) and (Path(game_dir) / 'eboot.bin').stat().st_size >= EBOOT_SIZE
    except OSError:
        full = False
    if full:
        topics = ['eboot_unreadable' if topic == 'eboot_truncated' else topic for topic in topics]
    return list(dict.fromkeys(topics))


# The folders of the launcher's settings that belong to an installation: (setting, its name on its page).
OWN_FOLDERS = (('user_dir', ('Saves folder', 'Папка сохранений')), ('mods_dir', ('Mods folder', 'Папка модов')),
               ('cache_dir', ('Cache folder',)))
# The ones an installation must not share with another (Help's check and button): another version's mods apply here
# too, and its shaders can break the picture. A shared saves folder is fine (the characters in every version, backed
# up before every start): testers who set it back found their characters and achievements gone in both versions.
SEPARATE_FOLDERS = ('mods_dir', 'cache_dir')


def installation_of(path):
    """The port installation folder `path` lies in (run.py beside bin\\bb-probe.exe or Bloodborne.exe), or None."""
    try:
        path = Path(path).resolve()
    except (OSError, ValueError):
        return None
    for folder in (path, *path.parents):
        if (folder / 'run.py').is_file() and ((folder / 'bin' / 'bb-probe.exe').is_file()
                                              or (folder / 'Bloodborne.exe').is_file()):
            return folder
    return None


def other_installations(settings, port_dir, data_dir):
    """[(setting, its name, the other installation)] for the folders of the settings that lie in another
    installation of the port. The launcher's settings are shared by every installation (%APPDATA%), so a
    test build beside the old version takes its saves, shader cache and mods."""
    own = set()
    for folder in (port_dir, data_dir):
        try:
            own.add(Path(folder).resolve())
        except (OSError, ValueError):
            pass
    found = []
    for key, name in OWN_FOLDERS:
        value = str(settings.get(key) or '').strip()
        other = installation_of(value) if value else None
        if other and other not in own:
            found.append((key, name, other))
    return found


# ---- the checks ----------------------------------------------------------------------------------
def clean_size(start):
    """The clean 1.09 eboot.bin's size in the format of a file that begins with `start`."""
    return EBOOT_ELF_SIZE if start[:4] == b'\x7fELF' else EBOOT_SIZE


def eboot_state(folder):
    """'clean', 'lance' (Lance McDonald's 60 fps patch), 'modified' (another build, or changed),
    'truncated' (shorter than the clean file), 'unreadable' or 'missing'; with the file size."""
    path = Path(folder or '.') / 'eboot.bin'
    try:
        data = path.read_bytes()
    except OSError:
        return 'missing', 0
    # Only a file shorter than the clean one is cut off: a full-size one that does not read is damaged or
    # converted, and "cut off (93,825,704 bytes, the clean one has 93,825,704)" told players nothing (R78).
    broken = 'truncated' if len(data) < clean_size(data) else 'unreadable'
    try:
        from prepare import parse_self, span
        from patches import PATCH_GROUPS, eboot_bytes, matching_groups_of
        elf, _header, ph, _segments, _missing = parse_self(data)
    except ValueError as error:
        # another format (another file, or an ELF that isn't the PS4's: a plain one is read)
        if 'expected PS4 SELF' in str(error) or 'ELF' in str(error) or 'program headers' in str(error):
            return 'unreadable', len(data)
        return broken, len(data)
    except (ImportError, KeyError, IndexError, OSError):
        return 'unreadable', len(data)
    try:
        loads = [p for p in ph if p['type'] in (1, 0x61000010)]
        image = bytearray(max(p['vaddr'] + p['memsz'] for p in loads))
        for p in loads:
            image[p['vaddr']:p['vaddr'] + p['filesz']] = span(elf, p['offset'], p['filesz'])
        if hashlib.sha256(image).hexdigest() == LANCE_60FPS_IMAGE:
            return 'lance', len(data)
        # Every patch group's original bytes (patches.py fingerprints each group on its own).
        clean = matching_groups_of(lambda start, end: eboot_bytes(elf, start, end)) == set(PATCH_GROUPS)
    except (ValueError, KeyError, IndexError, OSError):
        return broken, len(data)
    return ('clean' if clean else 'modified'), len(data)


def restore_eboot(game):
    """scripts/clean_eboot.py's restore: (source, backup) when eboot.bin was put back from a clean copy on this PC,
    with a line for the next start's log; None otherwise. A repair never stops the check."""
    try:
        import clean_eboot
        import bbport_textfile
        restored = clean_eboot.restore(game)
    except Exception:
        return None
    if restored:
        bbport_textfile.REPAIRS.append(clean_eboot.note(restored))
    return restored


ONLINE_ONLY = 0x400000 | 0x40000 | 0x1000  # FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS, _RECALL_ON_OPEN, _OFFLINE


def scan_game(folder, limit=60000):
    """{'files', 'bytes', 'empty': [first few empty files], 'online_only': number of files a cloud program
    (OneDrive) keeps online only, 'first_online': the first of them, 'shaders': bool} of a game folder."""
    root = Path(folder)
    files = size = online = 0
    empty, first_online = [], None
    stack = [root]
    while stack and files < limit:
        try:
            entries = list(os.scandir(stack.pop()))
        except OSError:
            continue
        for entry in entries:
            try:
                if entry.is_dir(follow_symlinks=False):
                    stack.append(entry.path)
                elif entry.is_file(follow_symlinks=False):
                    files += 1
                    stat = entry.stat()
                    size += stat.st_size
                    if not stat.st_size and len(empty) < 5:
                        empty.append(os.path.relpath(entry.path, root))
                    if getattr(stat, 'st_file_attributes', 0) & ONLINE_ONLY:
                        online += 1
                        first_online = first_online or os.path.relpath(entry.path, root)
            except OSError:
                pass
    return {'files': files, 'bytes': size, 'empty': empty, 'online_only': online, 'first_online': first_online,
            'shaders': (root / 'dvdroot_ps4' / 'shader' / 'gxshader.shaderbnd.dcx').is_file()}


def synced_game(game_dir):
    """Whether the game folder lies in OneDrive or another cloud sync folder (bbport_launcher_win.synced_folder)."""
    synced = getattr(L, 'synced_folder', None)
    return bool(game_dir) and ('onedrive' in str(game_dir).lower() or bool(synced and synced(game_dir)))


# The Microsoft Visual C++ runtime that AMD's DirectX 12 FSR 4 and frame generation files load (their imports; the
# port's own programs need only Windows' universal C runtime).
VC_RUNTIME = ('msvcp140.dll', 'vcruntime140.dll', 'vcruntime140_1.dll')
VC_REDIST = 'https://aka.ms/vs/17/release/vc_redist.x64.exe'  # Microsoft's own link to the x64 installer


def missing_runtime(port_dir, system=None):
    """The VC_RUNTIME files that are neither in Windows' System32 nor beside the game's program (bin)."""
    system = Path(system or Path(os.environ.get('SystemRoot', r'C:\Windows')) / 'System32')
    return [name for name in VC_RUNTIME
            if not (system / name).is_file() and not (Path(port_dir or '.') / 'bin' / name).is_file()]


def runtime_failed(*results):
    """Whether any of the AMD feature checks' answers (bbport_fsr41, bbport_fg401) says its files could not be
    loaded (reason 'runtime'), however deep it sits in them."""
    stack = list(results)
    while stack:
        item = stack.pop()
        if isinstance(item, dict):
            if item.get('reason') == 'runtime':
                return True
            stack += item.values()
        elif isinstance(item, (list, tuple)):
            stack += item
    return False


FIREWALL_RULES = r'SYSTEM\CurrentControlSet\Services\SharedAccess\Parameters\FirewallPolicy\FirewallRules'


def firewall_blocks(program, rules=None):
    """Whether an active Windows Firewall rule blocks the program's incoming connections (what Cancel at Windows'
    "allow this app" question leaves). rules: the rule strings, read from the registry (no admin needed) when
    None; 'v2.10|Action=Block|Active=TRUE|Dir=In|…|App=C:\\…\\bb-probe.exe|…'."""
    if rules is None:
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, FIREWALL_RULES) as key:
                rules = [str(winreg.EnumValue(key, i)[1]) for i in range(winreg.QueryInfoKey(key)[1])]
        except (OSError, ImportError):
            return False
    wanted = os.path.normcase(os.path.abspath(str(program)))
    for rule in rules:
        fields = {}
        for part in rule.split('|'):
            name, _sep, value = part.partition('=')
            fields.setdefault(name.lower(), value)
        if fields.get('action', '').lower() == 'block' and fields.get('active', '').upper() == 'TRUE' and \
                fields.get('dir', '').lower() == 'in' and fields.get('app') and \
                os.path.normcase(os.path.abspath(os.path.expandvars(fields['app']))) == wanted:
            return True
    return False


def mods_with_eboot(mods_dir):
    """The mods (their folders) that bring an eboot.bin of their own."""
    root = Path(mods_dir or '')
    found = []
    if root.is_dir():
        for mod in sorted(p for p in root.iterdir() if p.is_dir()):
            if any(True for _p in mod.rglob('eboot.bin')):
                found.append(mod.name)
    return found


class MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [('dwLength', ctypes.c_ulong), ('dwMemoryLoad', ctypes.c_ulong),
                ('ullTotalPhys', ctypes.c_ulonglong), ('ullAvailPhys', ctypes.c_ulonglong),
                ('ullTotalPageFile', ctypes.c_ulonglong), ('ullAvailPageFile', ctypes.c_ulonglong),
                ('ullTotalVirtual', ctypes.c_ulonglong), ('ullAvailVirtual', ctypes.c_ulonglong),
                ('ullAvailExtendedVirtual', ctypes.c_ulonglong)]


def memory_status():
    """(free for programs now, limit, RAM) in GB: Windows' commit charge, RAM and page file together."""
    status = MEMORYSTATUSEX()
    status.dwLength = ctypes.sizeof(status)
    try:
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status))
    except (AttributeError, OSError):
        return None
    gb = 1024 ** 3
    return status.ullAvailPageFile / gb, status.ullTotalPageFile / gb, status.ullTotalPhys / gb


def memory_needed(output_res):
    """GB the game reserves at its start for an output resolution ('2560x1440')."""
    try:
        height = int(str(output_res).lower().split('x')[1])
    except (IndexError, ValueError):
        height = 1080
    return GUEST_MEMORY_GB['high' if height > 1080 else '1080']


def memory_problem(output_res, status=None):
    """None, or (free GB, needed GB, page file off) when the start would likely fail."""
    status = status or memory_status()
    if not status:
        return None
    free, limit, ram = status
    need = memory_needed(output_res)
    page_file_off = limit - ram < 1
    return (free, need, page_file_off) if free < need + 1 else None


def system_problem(game_dir):
    """Why a game folder with eboot.bin cannot start before the game itself says so (with a path inside the game
    view): no sce_module, or no sce_sys with param.sfo, also not as a PKG tool's Sc0 (run.py maps that). None
    when both are there."""
    game = Path(game_dir or '.')
    try:
        from prepare import system_folder
        system = system_folder(game)
    except ImportError:
        system = game / 'sce_sys'
    missing = [name for name, there in (('sce_module', (game / 'sce_module').is_dir()),
                                        ('sce_sys', (system / 'param.sfo').is_file())) if not there]
    if not missing:
        return None
    return _('The game folder has no {}: the game was not unpacked completely. Unpack the base game into a new, '
             'empty folder again and copy the 1.09 update over it.',
             'В папке игры нет {}: игра распакована не полностью. Распакуйте базовую игру заново в новую пустую '
             'папку и скопируйте поверх неё обновление 1.09.').format(' / '.join(missing))


def location_problem(port_dir):
    text = str(port_dir).lower()
    synced = getattr(L, 'synced_folder', None)  # OneDrive, Dropbox, Google Drive, iCloud, Nextcloud
    return 'location' if 'onedrive' in text or 'program files' in text or (synced and synced(port_dir)) else None


# The folders an archive program puts a file in that is opened from inside a zip or rar: WinRAR's Rar$EX…, 7-Zip's
# 7zO…, Windows' own Temp1_<name>.zip (all in %TEMP%). Not %TEMP% as a whole: other folders there are no archive's.
ARCHIVE_FOLDER = re.compile(r'[\\/](?:rar\$ex[^\\/]*|7zo[^\\/]*|temp\d+_[^\\/]*\.zip)(?:[\\/]|$)', re.I)


def temporary_folder(port_dir):
    """Whether the port runs from an archive program's folder (ARCHIVE_FOLDER): it is deleted when the archive
    closes, the saves in it too."""
    return ARCHIVE_FOLDER.search(os.path.abspath(str(port_dir))) is not None


def run_checks(game_dir, mods_dir, port_dir, output_res, cached=None):
    """[(state, topic or None, text)] for this installation; `cached` is a previous eboot result
    {'key': …, 'state': …} that is used while eboot.bin is unchanged. Returns (checks, eboot)."""
    checks = []
    game = Path(game_dir) if game_dir else None
    eboot = None
    if not game or not (game / 'eboot.bin').is_file():
        checks.append(('bad', None, _('No eboot.bin in the game folder: choose the folder that has eboot.bin, '
                                      'sce_sys and dvdroot_ps4 directly inside (Game & language).')))
    else:
        stat = (game / 'eboot.bin').stat()
        # '3|': a full-size file that does not read is unreadable, not cut off (R78); an older launcher's answer
        # ('2|': checked per patch group) is not reused.
        key = f'3|{(game / "eboot.bin").resolve()}|{stat.st_size}|{int(stat.st_mtime)}'
        state = cached.get('state') if cached and cached.get('key') == key else eboot_state(game)[0]
        # Not the clean one: the clean copy back when it is still on this PC (scripts/clean_eboot.py), silently,
        # the other one kept beside it.
        restored = restore_eboot(game) if state != 'clean' else None
        if restored:
            source, backup = restored
            checks.append(('ok', None, _('eboot.bin was not the clean 1.09 file: the clean copy from {0} is used '
                                         'now, the other one is kept as {1}.').format(source.parent, backup.name)))
            stat = (game / 'eboot.bin').stat()
            key = f'3|{(game / "eboot.bin").resolve()}|{stat.st_size}|{int(stat.st_mtime)}'
            state = eboot_state(game)[0]
        eboot = {'key': key, 'state': state}
        size = number(stat.st_size)
        try:
            # game_app_version: Game of the Year dumps say APP_VER 01.00 over the 1.09 code.
            from patches import game_app_version
            version = game_app_version(game)
        except ImportError:
            version = None
        # Another version's eboot.bin is not 1.09's anyway (the base game 1.00): the version line below
        # says what to do, with the update's steps.
        other_version = state == 'modified' and version and version != '01.09'
        try:
            with open(game / 'eboot.bin', 'rb') as file:
                clean = clean_size(file.read(4))
        except OSError:
            clean = EBOOT_SIZE
        checks.append(None if other_version else {
            'clean': ('ok', None, _('eboot.bin is the clean 1.09 file ({} bytes).').format(size)),
            'lance': ('bad', 'eboot_modified', _('eboot.bin has Lance McDonald\'s 60 FPS patch built in: the game '
                                                 'crashes with it. Use the clean one.')),
            'modified': ('warn', 'eboot_modified', _('eboot.bin is not the clean 1.09 file ({} bytes): the game runs '
                                                     'at 30 FPS without the effect options.').format(size)),
            'truncated': ('bad', 'eboot_truncated', _('eboot.bin is cut off ({} bytes, the clean one has {}).')
                          .format(size, number(clean))),
            'unreadable': ('bad', 'eboot_unreadable', _('eboot.bin cannot be read ({} bytes).').format(size)),
        }.get(state, ('bad', None, _('eboot.bin cannot be read.'))))
        if checks[-1] is None:
            checks.pop()
        if version and version != '01.09':
            checks.append(('warn', 'version', _('Game version {}: it needs the 1.09 update.').format(version)))
        scan = scan_game(game)
        # The whole game: about 28,800 files and 29 GB (more with mods); the update alone is far less.
        if not scan['shaders'] or scan['files'] < 20000 or scan['bytes'] < 20 * 1024 ** 3:
            checks.append(('bad', 'update_only', _('dvdroot_ps4 is incomplete ({} files, {} GB): this looks like '
                                                   'the update folder alone.').format(
                number(scan['files']), number(scan['bytes'] / 1024 ** 3, 1))))
        elif scan['empty']:
            checks.append(('bad', 'empty_files', _('Empty files in the game folder, for example {}.').format(
                scan['empty'][0])))
        else:
            checks.append(('ok', None, _('The game folder is complete ({} files, {} GB).').format(
                number(scan['files']), number(scan['bytes'] / 1024 ** 3, 1))))
        # OneDrive and the like: files kept online only hang the game while it loads them.
        if scan.get('online_only'):
            checks.append(('bad', 'game_location', _('{0} files of the game are kept online only by OneDrive or '
                                                     'another cloud program, for example {1}: the game hangs when '
                                                     'it loads them.').format(number(scan['online_only']),
                                                                              scan['first_online'])))
        elif synced_game(game):
            checks.append(('warn', 'game_location', _('The game folder is in a synced folder: {}.').format(game)))
    problem = system_problem(game) if game and (game / 'eboot.bin').is_file() else None
    if problem:
        checks.append(('bad', None, problem))
    mods = mods_with_eboot(mods_dir)
    if mods:
        checks.append(('warn', 'eboot_modified', _('These mods bring their own eboot.bin: {}. Turn them off or '
                                                   'remove that file from them.').format(', '.join(mods))))
    memory = memory_problem(output_res)
    status = memory_status()
    if memory:
        free, need, off = memory
        checks.append(('warn', 'page_file', (_('The page file is off: ') if off else '') + _(
            'only {} GB are free for the game\'s start right now, it reserves about {} GB.').format(number(free, 1), need)))
    elif status:
        checks.append(('ok', None, _('Memory for the start: {} GB free (RAM and page file), about {} GB '
                                     'needed.').format(number(status[0], 1), memory_needed(output_res))))
    version, differ = files_check(port_dir)
    if differ:
        checks.append(('bad', 'mixed_versions', _('Files of different versions in this installation: {}.').format(files_text(differ))))
    elif version:
        checks.append(('ok', None, _("The port's files all belong to version {}.").format(version)))
    if location_problem(port_dir):
        checks.append(('warn', 'location', _('The port is in {}.').format(port_dir)))
    if port_dir and firewall_blocks(Path(port_dir) / 'bin' / 'bb-probe.exe'):
        checks.append(('warn', 'firewall', _("Windows Firewall blocks the game's incoming connections: co-op can "
                                             'fail.')))
    return checks, eboot


def files_check(port_dir, quick=False):
    """scripts/package_files.py's (version, [files that differ]) for this installation; (None, []) for a build
    from the sources (no list)."""
    if not port_dir:
        return None, []
    try:
        from package_files import check
    except ImportError:
        return None, []
    return check(port_dir, quick)


def files_text(differ):
    return ', '.join(name.replace('/', '\\') for name in differ[:3]) + (' …' if len(differ) > 3 else '')


# ---- the Help page -------------------------------------------------------------------------------
class HelpMixin:
    """The Help page, the check before PLAY and the hint after a failed start."""

    def build_help(self):
        tk, ttk, px = self.tk, self.ttk, self.px
        f = self.scrolled_page('help', _('Help'), _('The problems any installation can run into, checked for '
                                                    'this PC, and how to fix each of them.'))
        card = ttk.Frame(f, style='Card.TFrame', padding=(px(22), px(16)))
        card.grid(row=self.next_row(f), column=0, columnspan=2, sticky='we', pady=(px(10), 0))
        head = tk.Frame(card, bg=theme.CARD)
        head.pack(fill='x')
        tk.Label(head, text=_('Check this installation'), bg=theme.CARD, fg=theme.GOLD_LIGHT,
                 font=(theme.HEAD, 12)).pack(side='left')
        self.help_button = ttk.Button(head, text=_('Check again'), style='Card.TButton', command=self.help_check)
        self.help_button.pack(side='right')
        self.help_list = tk.Frame(card, bg=theme.CARD)
        self.help_list.pack(fill='x', pady=(px(10), 0))
        # Every game file against the clean 1.09's checksums: minutes, so only on a click.
        files = tk.Frame(card, bg=theme.CARD)
        files.pack(fill='x', pady=(px(10), 0))
        self.files_button = ttk.Button(files, text=_('Check the game files'), style='Card.TButton',
                                       command=self.check_game_files)
        self.files_button.pack(side='left')
        self.index_entry(self.files_button, _('Check the game files'), key='button:game_files')
        self.files_note = tk.Label(files, text=_('Compares every file with the clean 1.09 (a few minutes).'),
                                   bg=theme.CARD, fg=theme.MUTED, font=(theme.BODY, 9), justify='left', anchor='w')
        self.wrap_within(self.files_note, 560).pack(side='left', fill='x', expand=True, padx=(px(12), 0))
        # The upkeep players asked for in the simple view too, beside the game files (Advanced has it as well): the
        # shader cache, the updates, another version. Their search entries lead here, a page of both views.
        cache = tk.Frame(card, bg=theme.CARD)
        cache.pack(fill='x', pady=(px(8), 0))
        button = ttk.Button(cache, text=_('Clear the shader cache'), style='Card.TButton', command=self.clear_cache)
        button.pack(side='left')
        hint = _('For a black screen, or a broken picture after a driver update. The next start stutters for a few '
                 'minutes.')
        self.wrap_within(tk.Label(cache, text=hint, bg=theme.CARD, fg=theme.MUTED, font=(theme.BODY, 9),
                                  justify='left', anchor='w'), 560).pack(side='left', fill='x', expand=True,
                                                                         padx=(px(12), 0))
        self.index_entry(button, _('Clear the shader cache'), hint, key='button:shader_cache')
        versions = tk.Frame(card, bg=theme.CARD)
        versions.pack(fill='x', pady=(px(8), 0))
        button = ttk.Button(versions, text=_('Check for updates', 'Проверить обновления'), style='Card.TButton',
                            command=self.check_update_now)
        button.pack(side='left')
        self.index_entry(button, _('Check for updates', 'Проверить обновления'), key='button:updates')
        button = ttk.Button(versions, text=_('Other versions…', 'Другие версии…'), style='Card.TButton',
                            command=self.choose_version)
        button.pack(side='left', padx=(px(8), 0))
        self.index_entry(button, _('Other versions…', 'Другие версии…'), key='button:versions')
        tk.Label(versions, text=_('Installed: v{}', 'Установлена: v{}').format(L.VERSION_TEXT),
                 bg=theme.CARD, fg=theme.MUTED, font=(theme.BODY, 9)).pack(side='left', padx=(px(12), 0))
        self.link_row(f, _('Set everything up again, step by step.'), None, _('Repeat the setup'), self.open_setup)
        # What's new again, whenever: the Play page's line goes once it was seen (bbport_news).
        news = self.link_row(f, _('What changed in this version, and what to know.'), None, _("What's new", 'Что нового'),
                             self.open_news)
        self.index_entry(news, _("What's new", 'Что нового'), key='button:news')

        # Asking for help above the problems: below their 26 cards nobody found the report (the Report button beside
        # Play makes the same zip).
        self.section(f, _('Ask for help'))
        last = ttk.Frame(f, style='Card.TFrame', padding=(px(22), px(16)))
        last.grid(row=self.next_row(f), column=0, columnspan=2, sticky='we', pady=(px(4), 0))
        self.piracy_notice(last, theme.CARD, wrap=700).pack(fill='x', pady=(0, px(12)))
        self.wrap_within(tk.Label(last, text=_(
            'Ask in Help & Support on forum.bbport.de: start a new topic. Save a report and attach it: it has the log, '
            "your settings and this PC's details (no passwords), so a helper sees the cause at once."), bg=theme.CARD,
            fg=theme.TEXT, font=(theme.BODY, 10), justify='left', anchor='w'), 720).pack(fill='x')
        row = tk.Frame(last, bg=theme.CARD)
        row.pack(anchor='w', pady=(px(10), 0))
        button = ttk.Button(row, text=_('Save a report'), style='Card.Accent.TButton', command=self.save_report)
        button.pack(side='left')
        self.report_button = button
        self.index_entry(button, _('Save a report'), key='button:report')
        button = ttk.Button(row, text=_('Copy a summary'), style='Card.TButton', command=self.copy_diagnostics)
        button.pack(side='left', padx=(px(8), 0))
        self.index_entry(button, _('Copy a summary'), key='button:copy_summary')
        # Where the report goes, beside it; the Discord (the community, no longer its help) in the row below.
        forum = ttk.Button(row, text=_('Open the forum'), style='Card.TButton', command=self.open_forum)
        forum.pack(side='left', padx=(px(8), 0))
        self.index_entry(forum, _('Open the forum'), key='button:forum')
        more = tk.Frame(last, bg=theme.CARD)
        more.pack(anchor='w', pady=(px(8), 0))
        button = ttk.Button(more, text=_('Show the log'), style='Card.TButton', command=lambda: self.show('log'))
        button.pack(side='left')
        self.index_entry(button, _('Show the log'), key='button:show_log')  # the Log page is an expert one
        # Repeat the setup is the link above (it was here a second time).
        discord = ttk.Button(more, text=_('Open the Discord'), style='Card.TButton',
                             command=lambda: webbrowser.open(DISCORD))
        discord.pack(side='left', padx=(px(8), 0))
        self.index_entry(discord, _('Open the Discord'), key='button:discord')
        self.report_note = tk.Label(last, text='', bg=theme.CARD, fg=theme.MUTED, font=(theme.BODY, 9),
                                    justify='left', anchor='w')
        self.wrap_within(self.report_note, 720).pack(fill='x', pady=(px(6), 0))

        self.section(f, _('Problems and their fixes'))
        self.help_topics = {}
        for key in TOPIC_ORDER:
            self.help_topics[key] = self.topic_card(f, key)
        self.help_results = []
        self.root.after(1500, self.help_check)

    def topic_card(self, parent, key):
        """A problem: its title, what it means; the steps fold out on a click."""
        tk, px = self.tk, self.px
        title, why, steps = TOPICS[key]
        card = tk.Frame(parent, bg=theme.CARD, cursor='hand2')
        card.grid(row=self.next_row(parent), column=0, columnspan=2, sticky='we', pady=(px(4), 0))
        top = tk.Frame(card, bg=theme.CARD)
        top.pack(fill='x', padx=px(18), pady=(px(10), px(10)))
        arrow = tk.Label(top, text='›', bg=theme.CARD, fg=theme.GOLD_LIGHT, font=(theme.BODY_SEMI, 13), width=2)
        arrow.pack(side='left')
        tk.Label(top, text=_(title), bg=theme.CARD, fg=theme.TEXT_STRONG, font=(theme.BODY_SEMI, 10),
                 anchor='w').pack(side='left', fill='x', expand=True)
        body = tk.Frame(card, bg=theme.CARD)
        self.wrap_within(tk.Label(body, text=_(why), bg=theme.CARD, fg=theme.MUTED, font=(theme.BODY, 9),
                                  justify='left', anchor='w'), 700).pack(fill='x', pady=(0, px(6)))
        for number, step in enumerate(steps, 1):
            line = tk.Frame(body, bg=theme.CARD)
            line.pack(fill='x', pady=px(2))
            tk.Label(line, text=f'{number}.', bg=theme.CARD, fg=theme.GOLD_LIGHT, font=(theme.BODY_SEMI, 10),
                     width=3, anchor='ne').pack(side='left', anchor='n')
            self.wrap_within(tk.Label(line, text=step_text(step), bg=theme.CARD, fg=theme.TEXT, font=(theme.BODY, 10),
                                      justify='left', anchor='w'), 660).pack(side='left', fill='x', expand=True)

        actions = TOPIC_ACTIONS.get(key, [])
        if actions:
            row = tk.Frame(body, bg=theme.CARD)
            row.pack(anchor='w', pady=(px(8), 0), padx=(px(38), 0))
            for text, method in actions:
                self.ttk.Button(row, text=_(text), style='Card.TButton',
                                command=getattr(self, method)).pack(side='left', padx=(0, px(8)))

        def toggle(_event=None, show=None):
            show = not body.winfo_ismapped() if show is None else show
            if show:
                body.pack(fill='x', padx=(px(52), px(18)), pady=(0, px(12)))
            else:
                body.pack_forget()
            arrow.configure(text='⌄' if show else '›')
        for widget in (card, top, arrow) + tuple(top.winfo_children()):
            widget.bind('<Button-1>', toggle)
        card.toggle = toggle
        return card

    def open_online_page(self):
        self.show('online')

    def open_topic(self, key):
        """The Help page with that problem's steps open, scrolled to it."""
        self.show('help')
        card = self.help_topics.get(key)
        if not card:
            return
        card.toggle(show=True)
        self.root.update_idletasks()
        canvas = card.master.master
        try:
            top = card.winfo_rooty() - card.master.winfo_rooty()
            canvas.yview_moveto(max(0, top - self.px(20)) / max(1, card.master.winfo_height()))
        except self.tk.TclError:
            pass

    def help_check(self):
        if getattr(self, 'help_running', False):
            return
        self.help_running = True
        self.help_button.configure(state='disabled')
        for child in self.help_list.winfo_children():
            child.destroy()
        self.state_line(self.help_list, 'info', _('Checking the game files…'), theme.CARD).pack(fill='x')
        get = lambda key, store: self.var(key, store).get()
        settings = {key: get(key, 'app') for key in SEPARATE_FOLDERS}
        args = (get('game_dir', 'app'), get('mods_dir', 'app') or str(L.DATA_DIR / 'mods'), L.PORT_DIR,
                get('output_res', 'ini'), self.app.get('eboot_check') or {})

        def work():
            try:
                result = run_checks(*args)
                elsewhere = other_installations(settings, L.PORT_DIR, L.DATA_DIR)
                result = (result[0] + [('warn', 'other_install', _('The {0} is in another installation of the port: '
                                                                   '{1}.').format(_(*name), folder))
                                       for _key, name, folder in elsewhere], result[1])
            except Exception as error:  # a check must never take the launcher down
                result = ([('warn', None, _('The check stopped: {}').format(error))], None)
            self.ui_calls.put(lambda: self.help_done(*result))
        threading.Thread(target=work, daemon=True).start()

    def help_done(self, checks, eboot):
        self.help_running = False
        self.help_button.configure(state='normal')
        if eboot:
            self.app['eboot_check'] = eboot
        gpu = self.gpu_check()
        checks = checks + ([gpu] if gpu else [])
        if self.runtime_problem():
            checks.append(('warn', 'vc_runtime', _("AMD's FSR 4 files could not be loaded: the Microsoft Visual C++ "
                                                   'Redistributable is missing ({}).').format(
                ', '.join(missing_runtime(L.PORT_DIR if L else None)))))
        self.help_results = checks
        for child in self.help_list.winfo_children():
            child.destroy()
        for state, topic, text in checks:
            line = self.state_line(self.help_list, state, text, theme.CARD, wrap=640)
            line.pack(fill='x', pady=self.px(3))
            if topic:
                self.link_to_topic(line, topic).pack(side='right', anchor='n')
        self.refresh_status()

    def runtime_problem(self):
        """Whether AMD's DirectX 12 FSR 4 or frame generation files could not be loaded (their checks' reason
        'runtime') while the Visual C++ runtime they need is missing: then that is why."""
        return runtime_failed(getattr(self, 'fsr411_support', None), getattr(self, 'fg401_support', None)) and \
            bool(missing_runtime(L.PORT_DIR if L else None))

    # the topics' buttons
    def open_vc_redist(self):
        webbrowser.open(VC_REDIST)

    def open_firewall_settings(self):
        os.startfile('wf.msc')  # Windows Defender Firewall with Advanced Security

    def check_game_files(self):
        """Help's button: every game file against the clean 1.09's checksums (scripts/game_files.py), in the
        background, a few minutes for 29 GB; the result as lines under the installation check."""
        if getattr(self, 'files_running', False):
            return
        game = self.var('game_dir', 'app').get()
        self.show('help')
        if not game or not (Path(game) / 'dvdroot_ps4').is_dir():
            self.files_note.configure(text=_('No game folder chosen yet.'))
            return
        self.files_running = True
        self.files_button.configure(state='disabled')
        self.files_note.configure(text=_('Checking the game files… {}%').format(0))

        def progress(done, total):
            percent = int(done * 100 / max(1, total))
            if percent != getattr(self, 'files_percent', -1):
                self.files_percent = percent
                self.ui_calls.put(lambda p=percent: self.files_note.configure(
                    text=_('Checking the game files… {}%').format(p)))

        def work():
            try:
                import game_files
                result = game_files.check(game, progress)
                game_files.write_result(result, Path(self.app.get('user_dir') or L.DATA_DIR / 'user')
                                        / 'game_files_check.txt')
                bad = result['differ'] + result['missing']
                text = (_('All {} game files are those of the clean 1.09.').format(number(result['checked']))
                        if not bad else
                        _('{0} of {1} game files differ from the clean 1.09 or are missing, for example: {2}. See '
                          '"Game files are damaged" below.').format(number(len(bad)), number(result['checked']),
                                                                   ', '.join(bad[:3])))
            except Exception as error:  # a check must never take the launcher down
                text, bad = _('The check stopped: {}').format(error), None

            def done():
                self.files_running = False
                self.files_button.configure(state='normal')
                self.files_note.configure(text=text, fg=theme.MUTED if not bad else theme.AMBER)
            self.ui_calls.put(done)
        threading.Thread(target=work, daemon=True).start()

    def open_memory_settings(self):
        import subprocess
        subprocess.Popen(['SystemPropertiesAdvanced.exe'])  # Advanced > Performance > Virtual memory

    def use_own_folders(self):
        """Help's button: the mods and cache folders that lie in another installation set back to this
        installation's own (empty: the default). The saves folder stays (SEPARATE_FOLDERS)."""
        settings = {key: self.var(key, 'app').get() for key in SEPARATE_FOLDERS}
        for key, _name, _folder in other_installations(settings, L.PORT_DIR, L.DATA_DIR):
            self.var(key, 'app').set('')
        self.collect()
        self.refresh_status()
        self.help_check()

    def open_windows_security(self):
        try:
            os.startfile('windowsdefender://threatsettings/')
        except OSError:
            webbrowser.open('https://support.microsoft.com/windows/add-an-exclusion-to-windows-security')

    def open_port_folder(self):
        self.open_path(L.PORT_DIR)

    def open_game_folder(self):
        self.open_path(self.var('game_dir', 'app').get())

    def choose_game_page(self):
        self.show('game')

    def open_backups(self):
        self.show('saves')
        self.root.update_idletasks()
        self.scroll_to(self.backups_view, above=self.px(40))

    def open_controller_test(self):
        self.show('controls')
        self.root.update_idletasks()
        self.scroll_to(self.pad_card, above=self.px(40))

    def link_to_topic(self, parent, topic):
        label = self.tk.Label(parent, text=_('How to fix') + '  ›', bg=theme.CARD, fg=theme.GOLD_LIGHT,
                              cursor='hand2', font=(theme.BODY_MEDIUM, 9))
        label.bind('<Button-1>', lambda _e: self.open_topic(topic))
        return label

    def eboot_note(self):
        """('✗ …' or '⚠ …') for the Play page while eboot.bin is known not to be clean, else None."""
        state = (self.app.get('eboot_check') or {}).get('state')
        return {'lance': '✗ ' + _('eboot.bin has a 60 FPS patch built in: the game crashes with it (Help)'),
                'modified': '⚠ ' + _('eboot.bin is not the clean 1.09 one: 30 FPS, no effect options (Help)'),
                'truncated': '✗ ' + _('eboot.bin is cut off: unpack the game again (Help)'),
                'unreadable': '✗ ' + _('eboot.bin cannot be read (Help)')}.get(state)

    def gpu_check(self):
        """Help's line for the start check (scripts/vulkan_check.py): the card the game uses and its Vulkan,
        or why the game would not start on it; None before it answered."""
        verdict = getattr(self, 'vulkan', None)
        if not verdict:
            return None
        if verdict.get('ok'):
            device = verdict.get('device') or {}
            if self.unused_card():
                return ('warn', 'gpu_unseen', self.gpu_unseen())
            return ('ok', None, _('Graphics card {0}: Vulkan {1} and everything else the port needs.').format(device.get('name', '?'), device.get('api', '?')))
        return ('bad', 'gpu_unseen' if verdict.get('unseen') else 'driver', self.gpu_problem())

    def unused_card(self):
        """The better card the game does not use (scripts/vulkan_check.py): one Vulkan does not see ('unseen'), or
        one its driver holds back ('held_back'); None."""
        verdict = getattr(self, 'vulkan', None) or {}
        held = verdict.get('held_back') or []
        return (verdict.get('unseen') or [None])[0] or (held[0]['name'] if held else None)

    def gpu_unseen(self):
        """Why the game does not use the better card (unused_card), while it would run on a lesser one or on none,
        as a sentence; None when there is none."""
        verdict = getattr(self, 'vulkan', None) or {}
        unseen, device = verdict.get('unseen') or [], verdict.get('device') or {}
        held = verdict.get('held_back') or []
        if not unseen and held and verdict.get('ok'):
            return _('{0} is not used: its driver lacks {1}, so the game runs on {2}, much slower. Install the '
                     'current driver for {0} (clean installation), then restart the PC.').format(
                held[0]['name'], ', '.join(held[0].get('missing', [])), device.get('name', '?'))
        if not unseen:
            return None
        if verdict.get('ok'):
            return _('Windows has {0}, but its Vulkan driver does not answer, so the game runs on {1}, much slower. '
                     'Install the driver for {0} anew (clean installation), then restart the PC.').format(
                unseen[0], device.get('name', '?'))
        return _('Windows has {0}, but its Vulkan driver does not answer. Install the driver for {0} anew (clean '
                 'installation), then restart the PC.').format(unseen[0])

    def gpu_unused_line(self):
        """The Play page's line for unused_card, '' without one."""
        card = self.unused_card()
        if not card:
            return ''
        if (getattr(self, 'vulkan', None) or {}).get('unseen'):
            return '⚠ ' + _('{} is not used: its Vulkan driver does not answer (Help)').format(card)
        return '⚠ ' + _('{} is not used: its driver is too old for the port (Help)').format(card)

    def gpu_problem(self):
        """Why the game's renderer would not start on this PC, or None: scripts/vulkan_check.py asks the
        graphics driver for what the renderer needs (a Vulkan 1.3 loader and card, its extensions and
        features) on the card the game would use. No list of card names: the driver's own answer."""
        verdict = getattr(self, 'vulkan', None) or {}
        problem, device = verdict.get('problem'), verdict.get('device') or {}
        if problem in ('devices', 'device') and verdict.get('unseen'):
            return self.gpu_unseen()  # the card that would run it is there: its driver is the fix
        if problem == 'loader':
            return _('No working Vulkan driver was found (vulkan-1.dll is missing or broken). Install the current '
                     'driver for your graphics card.')
        if problem == 'loader_version':
            return _('The Vulkan files of the graphics driver are too old ({} of the 1.3 the port needs). Install '
                     'the current driver for your graphics card.').format(verdict.get('loader'))
        if problem == 'devices':
            return _('No graphics card with Vulkan 1.3 was found. The port needs one (GTX 1050 Ti, GTX 1650, RX 570 '
                     'or newer) with a current driver.')
        if problem == 'device':
            lacks = ', '.join(device.get('missing', []))  # its names in Vulkan's words: what to search for
            return _('{0} cannot run the port: its driver lacks {1}. Update the graphics driver; if that does not '
                     'help, the card is too old for the port.').format(device.get('name', '?'), lacks)
        if problem == 'crashed':
            return _('The graphics driver stopped while the launcher asked it about the card (code {}). Install the '
                     'current driver for your graphics card.').format(verdict.get('code'))
        return None

    def preflight(self):
        """Before PLAY: False when the start would fail for a reason the player can fix first."""
        # A graphics card the port cannot run on: asked once per card (some play on one anyway).
        verdict = getattr(self, 'vulkan', None) or {}
        problem, card = self.gpu_problem(), (verdict.get('device') or {}).get('name') or verdict.get('problem')
        if problem and self.app.get('gpu_warned') != card:
            text = (problem + '\n\n' + _('The game will likely not start, or close right away.') + '\n\n' +
                    _('Start anyway?'))
            if not self.messagebox.askyesno('Bloodborne', text, icon='warning'):
                return False
            self.app['gpu_warned'] = card
        # A better card the game does not use (not seen, or held back by its driver) while it runs on a slower one:
        # asked once per card as well.
        unused = self.unused_card()
        if unused and not problem and self.app.get('gpu_warned') != unused:
            if not self.messagebox.askyesno('Bloodborne', self.gpu_unseen() + '\n\n' + _('Start anyway?'),
                                            icon='warning'):
                self.open_topic('gpu_unseen')
                return False
            self.app['gpu_warned'] = unused
        problem = memory_problem(self.var('output_res', 'ini').get())
        if problem:
            free, need, off = problem
            text = (_('Windows has only {} GB free for programs right now; the game reserves about {} GB at its '
                      'start and would close at once (code 3).').format(number(free, 1), need) + '\n\n' +
                    (_('The page file is off. ') if off else '') +
                    _('Close big programs (browsers), or let Windows manage the page file (Help shows how).') +
                    '\n\n' + _('Start anyway?'))
            if not self.messagebox.askyesno('Bloodborne', text, icon='warning'):
                self.open_topic('page_file')
                return False
        # Program files of different versions: the game would stop at a black screen ("bad patch entry").
        _version, differ = files_check(L.PORT_DIR if L else None, quick=True)
        if differ:
            text = (_('Files of different versions in this installation: {}.').format(files_text(differ)) + '\n\n' +
                    _(TOPICS['mixed_versions'][1]) + '\n\n' + _('Start anyway?'))
            if not self.messagebox.askyesno('Bloodborne', text, icon='warning'):
                self.open_topic('mixed_versions')
                return False
        return True

    def after_exit(self, code, always=False):
        """After the game ended with an error: the known causes its log names, with the fix. always: also
        when it names none (the game started without the launcher's window, which has its output)."""
        if not code:
            # Ended normally, but the game said something went wrong all along (GAME_NOTICES).
            notices, self.game_notices = getattr(self, 'game_notices', []), []
            for topic in notices[:1]:
                title, why, _steps = TOPICS[topic]
                if self.messagebox.askyesno('Bloodborne', _(NOTICE_INTROS[topic]) + '\n\n' + _(title) + '\n' +
                                            _(why) + '\n\n' + _('Show the fix?')):
                    self.open_topic(topic)
            return
        beta = getattr(self, 'engine', None) == two_play.BETA
        if beta and code == two_play.TOLD:
            return
        # A Windows exception code the way helpers know it: 0xC0000005, not 3221225477.
        shown = f'0x{code & 0xffffffff:08X}' if code < 0 or code > 255 else code
        try:
            log = Path(self.app.get('user_dir') or L.DATA_DIR / 'user') / 'last_run.log'
            text = log.read_text(encoding='utf-8', errors='replace')[-400_000:]
        except OSError:
            text = ''
        if beta:
            topics = two_play.topics(log) + hints_for_game(two_play.before_it(log), self.app.get('game_dir'))
        else:
            topics = hints_for_game(text, self.app.get('game_dir'))
        if not topics:
            if beta and shown != code:  # it crashed; what it says itself comes with a small code
                self.messagebox.showinfo('Bloodborne', _(
                    'The new engine stopped with an error (code {code}).\n\n{original} starts the port you know. Please '
                    'tell us with the {report} button: it saves what happened.').format(code=shown, **two_play.names()))
            elif always:
                self.messagebox.showinfo('Bloodborne', _('The game ended with an error (code {}). Help has the checks, '
                                                         'and "Save a report" makes the zip to attach when you ask for '
                                                         'help.').format(shown))
            return
        title, why, _steps = TOPICS[topics[0]]
        intro = (motion_text.HELP_KEYS['Intro'] if topics[0] == 'omv_rx6000' else
                 'The game ended with an error (code {}). Its log names the cause:')
        if self.messagebox.askyesno('Bloodborne', _(intro).format(shown) +'\n\n' + _(title) + '\n' + _(why) +
                                    '\n\n' + _('Show the fix?')):
            self.open_topic(topics[0])

    def open_forum(self):
        """Help & Support on the community forum, where a report goes in a new topic."""
        webbrowser.open(FORUM_HELP)

    def save_report(self, button=None, note=None):
        """The BB Report Tool's zip, the one the helpers ask for: run without its window into
        <bbport>/reports, then shown selected in Explorer with its summary in the clipboard for a new topic in
        the forum's Help & Support. Without the tool (a build from the sources): the launcher's own zip on the
        desktop. `button` and `note`: where it was asked for (Help's, or the Report button beside Play and the
        status line). The tool gets this port folder and the log this launcher wrote (<saves folder>/last_run.log):
        on its own it took the newest log of any installation it found."""
        import subprocess
        import time
        button, note = button or self.report_button, note or self.report_note
        tool = report_tool()
        if not tool:
            return self.save_own_report(note)
        self.collect()  # the tool reads the settings from the files
        folder = L.DATA_DIR / 'reports'
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            note.configure(text=_('Could not save it: {}').format(error), fg=theme.BLOOD_LIGHT)
            return
        button.state(['disabled'])
        note.configure(text=_('Collecting the report… (up to a minute)'), fg=theme.MUTED)
        # BBTOOL_*: the port, its settings, version and log, and the folder for the zip; it asks nothing then.
        env = {**os.environ, 'BBTOOL': str(tool), 'BBTOOL_PORT': str(L.PORT_DIR),
               'BBTOOL_SETTINGS': str(L.CONFIG_FILE), 'BBTOOL_VERSION': L.VERSION_TEXT, 'BBTOOL_OUT': str(folder),
               'BBTOOL_LOG': str(L.saves_folder(self.app) / 'last_run.log')}
        started = time.time()

        def work():
            error = None
            try:
                subprocess.run(['powershell', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-Command',
                                'Invoke-Expression ([IO.File]::ReadAllText($env:BBTOOL))'], env=env,
                               stdin=subprocess.DEVNULL, capture_output=True, timeout=300, creationflags=L.NO_WINDOW)
            except Exception as failure:  # whatever stopped the tool: its zip may be there all the same
                error = L.error_text(failure)
            try:
                made = sorted((p for p in folder.glob('BB-Report-*.zip') if p.stat().st_mtime >= started - 2),
                              key=lambda p: p.stat().st_mtime)
            except Exception:  # a zip gone while it was listed: the button must come back all the same
                made = []
            self.ui_calls.put(lambda: self.report_done(made[-1] if made else None, error, button, note))
        threading.Thread(target=work, daemon=True).start()

    def report_done(self, archive, error=None, button=None, note=None):
        """The report is there (or not): Explorer with it selected, its summary in the clipboard."""
        import subprocess
        import zipfile
        button, note = button or self.report_button, note or self.report_note
        button.state(['!disabled'])
        if archive is None:
            why = error or _('The BB Report Tool made no zip.')
            note.configure(text=_('Could not save it: {}').format(why), fg=theme.BLOOD_LIGHT)
            return
        text = _('Saved: {}').format(archive)
        try:
            with zipfile.ZipFile(archive) as z:
                summary = z.read('report.txt').decode('utf-8-sig', errors='replace').strip()
            self.root.clipboard_clear()
            self.root.clipboard_append(summary)
            text += '\n' + _('Its summary is in the clipboard: post it in a new topic in Help & Support on '
                             'forum.bbport.de (Help > "Open the forum"), then attach the zip.')
        except (OSError, KeyError, zipfile.BadZipFile):
            pass
        note.configure(text=text, fg=theme.GOLD_LIGHT)
        try:
            subprocess.Popen(['explorer', '/select,', str(archive)])
        except OSError:
            pass

    def save_own_report(self, note=None):
        """A zip on the desktop for asking for help: the log, the settings without passwords, this PC
        and the checks."""
        note = note or self.report_note
        import json
        import platform
        import time
        import zipfile
        desktop = Path(os.environ.get('USERPROFILE', '.')) / 'Desktop'
        target = (desktop if desktop.is_dir() else Path.home()) / time.strftime('bbport-report-%Y%m%d-%H%M%S.zip')
        user = Path(self.app.get('user_dir') or L.DATA_DIR / 'user')
        self.collect()
        try:
            with zipfile.ZipFile(target, 'w', zipfile.ZIP_DEFLATED) as z:
                z.writestr('summary.txt', self.diagnostics() + '\n\nChecks:\n' + '\n'.join(
                    f'[{state}] {text}' for state, _t, text in self.help_results) + f'\n\nPython {platform.python_version()}, '
                    f'{platform.platform()}\n')
                z.writestr('settings.json', json.dumps(private_free(self.app), indent=2, ensure_ascii=False))
                if L.ini_path().is_file():
                    z.write(L.ini_path(), 'bbport.ini')
                for name in ('last_run.log',):
                    if (user / name).is_file():
                        z.write(user / name, name)
            note.configure(text=_('Saved: {}').format(target), fg=theme.GOLD_LIGHT)
        except OSError as error:
            note.configure(text=_('Could not save it: {}').format(error), fg=theme.BLOOD_LIGHT)


def report_tool():
    """BB-Report-Tool.bat beside Bloodborne.exe (packaging/windows in the sources), or None."""
    for path in (L.PORT_DIR / 'BB-Report-Tool.bat', L.PORT_DIR / 'packaging' / 'windows' / 'BB-Report-Tool.bat'):
        if path.is_file():
            return path
    return None


# Keys whose values are secret or name the player. 'pass' and 'key' too: supermedo_pass and party_key went into the
# zip in clear text (2026-11-02), as 'password' alone did not match them. A harmless key hidden by mistake (menu_key)
# costs less than a password in a forum post.
SECRET = re.compile(r'pass|token|secret|key|npid|online_id|mail|session|auth|cookie|user$', re.I)
# Variables in extra_env ("NAME=value ..."): the value of a secret-sounding name is hidden as well.
SECRET_ASSIGNMENT = re.compile(r'(\b\w*(?:PASS|TOKEN|SECRET|KEY|NPID|ONLINE_ID|AUTH)\w*\s*=\s*)("[^"]*"|\S+)', re.I)


def private_free(settings):
    """The launcher settings without passwords, tokens, keys and account names."""
    clean = {}
    for key, value in settings.items():
        if SECRET.search(key) and value:
            value = '(hidden)'
        elif isinstance(value, str):
            value = SECRET_ASSIGNMENT.sub(r'\1(hidden)', value)
        clean[key] = value
    return clean
