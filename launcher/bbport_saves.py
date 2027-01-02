# SPDX-License-Identifier: GPL-2.0-or-later
"""Bloodborne saves from other PC versions: finding them, telling what is in them and copying
them into this port's saves folder.

Every host keeps the game's own files (userdata0000-0009: the ten character slots, an unused one
all zeros; userdata0010: the profile; backup00xx: the game's copies) byte for byte; only the
folder and the metadata beside it differ (checked against their source, 2026-10):

  this port, Awaken's port   <user>/savedata/1/<save title>/SPRJ0005 + SPRJ0005.sce_sys/param.bin
  shadPS4 0.16 and later     %APPDATA%/shadPS4/home/<1000..>/savedata/<save title>/SPRJ0005/sce_sys/param.sfo
  shadPS4 0.3 to 0.15        %APPDATA%/shadPS4/savedata/1/<title>/SPRJ0005 (or a portable user/ folder)
  Apollo Save Tool (PS4)     PS4/APOLLO/<user>_CUSA00207_SPRJ0005 (sce_sys/param.sfo)

This port reads one folder only: <saves folder>/savedata/1/<the dump's INSTALL_DIR_SAVEDATA or
TITLE_ID>/SPRJ0005, so a save is copied there whatever its folder was called. The game's files are
copied through a staging folder, after the current saves were packed into
<saves folder>/save_backups/, and swapped in as one step (swap_in); nothing is written to the source.
Folders beside the save in <save title>/ count as saves to the game, so nothing else is ever put there.
The achievements of a bbport saves folder (its trophies.log) come along with its characters: added to
this one's, never removed.
"""
import datetime
import glob
import hashlib
import json
import os
import re
import shutil
import struct
import time
import zipfile
from pathlib import Path

import bbport_character as character
import bbport_trophies as trophies

SAVE_DIR = 'SPRJ0005'
DEFAULT_TITLE = 'CUSA00207'  # what the Game of the Year Edition (CUSA03173) and the EU base game use
FIRST_BETA = datetime.datetime(2026, 12, 31).timestamp()  # the day of version 1.9.10
SLOTS = [f'userdata{i:04d}' for i in range(10)]
PROFILE = 'userdata0010'
SAVE_FILES = re.compile(r'^(userdata|backup)\d{4}$')
SKIP = {'dvdroot_ps4', 'sce_module', 'cache', 'shader', 'shader_cache', 'fsr4_shaders', '_internal', 'bin',
        'bin-new-engine', 'cache-new-engine',  # PLAY BETA's engine and its shaders (bbport_two_play)
        'mods', 'patches', 'licenses', 'tools', 'scripts', 'out', 'node_modules', '.git', 'windows', 'program files',
        # a benchmark's own character (an old build's benchmark/ folder, the game tests' scenarios in
        # assets, recorded routes): not a player's save
        'benchmark', 'recordings', 'assets',
        # Seamless co-op's own characters (run.py COOP_SAVES): BBSC's items in them, which the game without it
        # cannot name; never offered to the normal saves
        'seamless-coop'}
# run.py COOP_SAVES: Seamless co-op's own user folder inside the saves folder.
COOP_SAVES = 'seamless-coop'
# The save the route benchmark of the 1.9.3 test builds left in place of the player's, put aside when the
# player's came back (bbport_launcher_win.restore_benchmark_backup): savedata.benchmark, or with the time after a
# space when that is taken. Kept but never offered as a save.
BENCHMARK_SAVE = 'savedata.benchmark'


LANGUAGE = ''  # the launcher's language (Launcher.__init__), for the dates it shows


def date_format(clock=True):
    """The strftime format of a date the player reads, in a dialog or on a page. Never for a file name or a text
    that is read back: those keep %Y-%m-%d."""
    day = '%Y. %m. %d.' if LANGUAGE == 'ko' else '%d.%m.%Y'
    return f'{day} %H:%M' if clock else day


def date_text(moment, clock=True):
    return moment.strftime(date_format(clock))


def benchmark_save(name):
    """True for a (lower-case) folder name restore_benchmark_backup gives the test's save. Not for
    savedata.benchmark-backup: that one holds the player's own save while a test runs or after it broke off."""
    return name == BENCHMARK_SAVE or name.startswith(BENCHMARK_SAVE + ' ')


# ---- where this port wants them --------------------------------------------------------------
def save_title(game_dir):
    """The title the dump's saves go under (INSTALL_DIR_SAVEDATA, else TITLE_ID), as bbport does."""
    try:
        from prepare import sfo, system_folder
        values = sfo((system_folder(game_dir) / 'param.sfo').read_bytes())
        title = str(values.get('INSTALL_DIR_SAVEDATA') or values.get('TITLE_ID') or '').strip()
        if re.fullmatch(r'[A-Z]{4}\d{5}', title):
            return title
    except (OSError, ValueError, ImportError, TypeError):
        pass
    return DEFAULT_TITLE


def target_dir(user_dir, game_dir=''):
    return Path(user_dir) / 'savedata' / '1' / save_title(game_dir) / SAVE_DIR


def first_beta_dir(user_dir, game_dir=''):
    """Where PLAY BETA of version 1.9.10 kept its hunters, when that is not where this edition's belong: it used
    DEFAULT_TITLE for every edition. None when it kept none there."""
    if save_title(game_dir) == DEFAULT_TITLE:
        return None
    try:
        save = SaveSet('', Path(user_dir) / 'savedata' / '1' / DEFAULT_TITLE / SAVE_DIR)
    except OSError:
        return None
    return save.folder if save.slots and save.modified >= FIRST_BETA else None


# ---- what a save folder holds -------------------------------------------------------------------
class SaveSet:
    """One save folder: where it is, which version it came from, and what it holds."""

    def __init__(self, source, folder):
        self.source, self.folder = source, Path(folder)
        self.files = sorted(p for p in self.folder.iterdir() if p.is_file() and SAVE_FILES.match(p.name))
        self.modified = max((p.stat().st_mtime for p in self.files), default=0)
        self.slots = slots_in_use(self.folder)
        self.names = [n for n in (character_name(self.folder / slot) for slot in self.slots) if n]

    @property
    def complete(self):
        """The profile and at least one slot: without userdata0010 the game crashes on loading."""
        names = {p.name for p in self.files}
        return PROFILE in names and any(slot in names for slot in SLOTS)

    def when(self):
        return date_text(datetime.datetime.fromtimestamp(self.modified)) if self.modified else '?'


def used(path):
    """A character slot with anything in it (an unused slot is all zeros)."""
    try:
        with open(path, 'rb') as stream:
            return any(stream.read(4096))
    except OSError:
        return False


# The profile's byte per slot just before the Load Game blocks (0x1096): 1 while the game lists that
# character. Deleting one in the game sets its byte to 0 and leaves its slot file as it was (checked in
# the game, 2026-10-29), so a used slot file alone is no character.
PROFILE_LISTED = 0x108c


def listed_slots(profile):
    """The slots the profile (its first bytes are enough) marks as the game's characters; None when it
    cannot tell: too short, or not 0 or 1 there (another layout)."""
    flags = bytes(profile[PROFILE_LISTED:PROFILE_LISTED + len(SLOTS)])
    if len(flags) < len(SLOTS) or any(flag > 1 for flag in flags):
        return None
    return {slot for slot, flag in zip(SLOTS, flags) if flag}


def slots_in_use(folder):
    """The slots of a save folder with a character the game lists: a used slot file, and not deleted in
    the game when the profile can tell."""
    folder = Path(folder)
    try:
        with open(folder / PROFILE, 'rb') as stream:
            listed = listed_slots(stream.read(PROFILE_LISTED + len(SLOTS)))
    except OSError:
        listed = None
    return [slot for slot in SLOTS if used(folder / slot) and (listed is None or slot in listed)]


# A character's name in its slot: UTF-16 after eight zero bytes, ending in a zero character.
# Latin, Greek, Cyrillic, Japanese, Chinese and Korean letters; anything else is not a name.
NAME = re.compile('(?<=\x00\x00\x00\x00)([0-9A-Za-zÀ-ɏͰ-ӿ぀-ヿ一-鿿'
                  '가-힯 _\\-.\'!?]{2,16})(?=\x00)')


def character_name(slot):
    """The name of the character in a slot file (best effort; '' when not found)."""
    try:
        with open(slot, 'rb') as stream:
            data = stream.read(0x20000)
    except OSError:
        return ''
    return name_in(data)


def name_in(data):
    """The character's name in the first bytes of a slot ('' when not found)."""
    match = NAME.search(data.decode('utf-16-le', errors='replace'))
    if not match:
        return ''
    name = match.group(1)
    # Only the first candidate, and only when it looks like a name: better none than a wrong one.
    if name != name.strip() or len(name) < 3 or sum(ch.isalpha() for ch in name) < 2:
        return ''
    return name


def is_save_folder(folder):
    folder = Path(folder)
    return (folder / PROFILE).is_file() or (folder / SLOTS[0]).is_file()


# ---- finding them ----------------------------------------------------------------------------------
def _json(path):
    try:
        return json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}


def _toml_value(path, section, key):
    """One string value of a small TOML file (no parser in the standard library of 3.10)."""
    try:
        text = Path(path).read_text(encoding='utf-8')
    except OSError:
        return ''
    current = ''
    for line in text.splitlines():
        line = line.strip()
        if line.startswith('['):
            current = line.strip('[]').strip()
        elif current == section and line.split('=')[0].strip() == key and '=' in line:
            return line.split('=', 1)[1].strip().strip('"\'')
    return ''


def label_for(folder):
    """Which version a save folder belongs to, from where it is."""
    parts = [p.lower() for p in Path(folder).parts]
    if 'apollo' in parts:
        return 'PS4 (Apollo Save Tool)'
    if 'home' in parts and 'savedata' in parts:
        root = Path(*Path(folder).parts[:parts.index('home')])
        if root.name.lower() == 'shadps4':
            return 'shadPS4'
        while root.name.lower() in ('user', 'data') and root.parent != root:
            root = root.parent  # a portable shadPS4: <install>/DATA/user/home/...
        return f'shadPS4 ({root.name})'
    if 'savedata' in parts:
        root = Path(*Path(folder).parts[:parts.index('savedata')])
        if root.name.lower() == 'shadps4':
            return 'shadPS4'
        install = root.parent if root.name.lower() == 'user' else root
        if 'profiles' in parts:
            install = Path(*Path(folder).parts[:parts.index('profiles')])
        if any((install / name).exists() for name in ('Bloodborne Launcher.exe', 'BloodborneLauncher.exe')):
            profile = f' · {Path(folder).parts[parts.index("profiles") + 1]}' if 'profiles' in parts else ''
            return f"Awaken's port{profile}"
        if (install / 'run.py').is_file() or (install / 'Bloodborne.exe').is_file():
            return f'bbport ({install.name})'
        if (install / 'shadPS4.exe').is_file() or (install.parent / 'shadPS4.exe').is_file():
            return f'shadPS4 ({install.name})'
        return f'Backup ({install.name})'
    ancestor = next((q for q in Path(folder).parents
                     if q.name and not re.fullmatch(r'[A-Z]{4}\d{5}|\d+|savedata', q.name, re.I)), None)
    return f'Backup ({ancestor.name})' if ancestor else str(folder)


def sources(port_dir, game_dir=''):
    """Folder globs where other versions keep Bloodborne saves on this PC (see the module text)."""
    port_dir = Path(port_dir)
    appdata = os.environ.get('APPDATA', '')
    globs = []
    if appdata:
        shad = Path(appdata) / 'shadPS4'
        globs += [shad / 'home' / '*' / 'savedata' / '*' / SAVE_DIR, shad / 'savedata' / '*' / '*' / SAVE_DIR]
        home = (_json(shad / 'config.json').get('General') or {}).get('home_dir')
        if home:
            globs.append(Path(home) / '*' / 'savedata' / '*' / SAVE_DIR)
        saved = _toml_value(shad / 'config.toml', 'GUI', 'saveDataPath')
        if saved:
            globs.append(Path(saved) / '*' / '*' / SAVE_DIR)
        # Awaken's launcher shares %APPDATA%/bbport-launcher/settings.json and adds port_dir.
        other = _json(Path(appdata) / 'bbport-launcher' / 'settings.json').get('port_dir')
        if other:
            globs += [Path(other) / 'user' / 'savedata' / '1' / '*' / SAVE_DIR,
                      Path(other) / 'profiles' / '*' / 'savedata' / '1' / '*' / SAVE_DIR]
    return [str(g) for g in globs]


def walk(roots, depth=9, limit=30000):
    """SPRJ0005 save folders under `roots` (other installations beside this one), skipping the
    big folders of dumps and ports."""
    found, seen = [], 0
    level = [Path(r) for r in roots if r and Path(r).is_dir()]
    for _ in range(depth + 1):
        following = []
        for folder in level:
            try:
                children = [p for p in folder.iterdir() if p.is_dir()]
            except OSError:
                continue
            for child in children:
                seen += 1
                name = child.name.lower()
                if name == SAVE_DIR.lower() and is_save_folder(child):
                    found.append(child)
                elif name not in SKIP and not name.endswith('.sce_sys') and not name.startswith('sdimg_') and \
                        not benchmark_save(name):
                    following.append(child)
            if seen > limit:
                return found
        level = following
    return found


def from_seamless(folder):
    """A save of Seamless co-op's own: its characters (run.py COOP_SAVES) or a copy BBSC made in bbsc/save-backups
    before it changed a character. BBSC's items are in them, which the game without it cannot name ("?GoodsName?"),
    and the bells are gone: never for the normal saves."""
    parts = [part.lower() for part in Path(folder).parts]
    return COOP_SAVES in parts or any(a == 'bbsc' and b == 'save-backups' for a, b in zip(parts, parts[1:]))


def scan(port_dir, game_dir='', exclude=(), extra=(), seamless=False):
    """[SaveSet] of every complete save on this PC that is not this port's own, newest first, and the
    (label, folder) pairs in `extra` (Seamless co-op's: the normal characters). `seamless`: for Seamless co-op's
    characters; else Seamless co-op's own saves and copies are left out (from_seamless)."""
    seen = set()
    for path in exclude:
        try:
            seen.add(os.path.normcase(str(Path(path).resolve())))
        except OSError:
            pass
    folders = [Path(name) for pattern in sources(port_dir, game_dir) for name in glob.glob(pattern)]
    folders += walk([Path(port_dir).parent] + ([Path(game_dir).parent] if game_dir else []))
    labels = {}
    for label, folder in extra:
        folders.insert(0, Path(folder))
        labels[Path(folder)] = label
    sets = []
    for folder in folders:
        try:
            key = os.path.normcase(str(folder.resolve()))  # shadPS4 0.16 may leave symlinks behind
        except OSError:
            continue
        if key in seen or not folder.is_dir():
            continue
        if not seamless and from_seamless(folder):
            continue  # for the normal saves: Seamless co-op's characters and copies are not offered
        seen.add(key)
        try:
            save = SaveSet(labels.get(folder) or label_for(folder), folder)
        except OSError:
            continue
        if save.complete:
            sets.append(save)
    return sorted(sets, key=lambda s: (s.folder not in labels, -s.modified))


def find_in(root, depth=6):
    """Save folders at or under a folder the player picked: (found, encrypted ones seen)."""
    root = Path(root)
    if is_save_folder(root):
        return [root], []
    found, encrypted, level = [], [], [root]
    for _ in range(depth + 1):
        following = []
        for folder in level:
            try:
                children = [p for p in folder.iterdir() if p.is_dir()]
            except OSError:
                continue
            for child in children:
                if child.name.lower().startswith('sdimg_'):
                    encrypted.append(child)  # a console's own USB backup: encrypted, of no use here
                elif is_save_folder(child):
                    found.append(child)
                elif child.name.lower() not in SKIP:
                    following.append(child)
        level = following[:4000]
    return found, encrypted


# ---- put where the game does not read it ---------------------------------------------------------------
# Copies of this port's own saves in its saves folder (the backups, the copies an appearance change and the
# respec of earlier versions kept, an import's staging, the files an import or a restore replaced): never taken
# for a save the player put in the wrong place.
REPLACED_DIR = 'save_replaced'
OWN_COPIES = {'save_backups', 'save-backups', 'respec-backups', 'appearance-backups', 'save_import', REPLACED_DIR,
              'savedata.benchmark-backup'}


def misplaced(user_dir, game_dir=''):
    """([SaveSet], [encrypted]) while this port's own save folder has no complete save: the complete saves
    elsewhere in the saves folder, where the game does not read them (another title's folder, shadPS4's
    savedata/1000, a folder level too many or too few), and a PS4's encrypted ones (sdimg_ files or folders)."""
    user, target = Path(user_dir), target_dir(user_dir, game_dir)
    try:
        if SaveSet('', target).complete:
            return [], []
    except OSError:
        pass
    here = os.path.normcase(os.path.abspath(target))
    found, encrypted, level = [], [], [user]
    for _ in range(7):
        following = []
        for folder in level:
            try:
                children = list(folder.iterdir())
            except OSError:
                continue
            for child in children:
                name = child.name.lower()
                if name.startswith('sdimg_'):
                    encrypted.append(child)
                elif not child.is_dir() or name in SKIP or name in OWN_COPIES or name.endswith('.sce_sys') or \
                        benchmark_save(name):
                    continue
                elif is_save_folder(child):
                    try:
                        save = SaveSet(label_for(child), child)
                    except OSError:
                        continue
                    if save.complete and os.path.normcase(os.path.abspath(child)) != here:
                        found.append(save)
                else:
                    following.append(child)
        level = following[:4000]
    return found, encrypted


def adopt_misplaced(user_dir, game_dir=''):
    """Before a start: the one complete save in the saves folder where the game does not read it, copied to
    where it does (import_set: what is there backed up first, the found save left where it is). Returns (the
    save copied or None, the encrypted ones seen); with several found none is copied (which is the player's?)."""
    found, encrypted = misplaced(user_dir, game_dir)
    if len(found) != 1:
        return None, encrypted
    import_set(found[0], user_dir, game_dir)
    return found[0], encrypted


# ---- copying ---------------------------------------------------------------------------------------
# ---- backups ---------------------------------------------------------------------------------------
# <saves folder>/save_backups/*.zip, each with the game's files as this port keeps them and
# bbport-backup.json: why it was made, a name the player gave it, when, and who is in it. The file
# name says the same ("2026-10-20 15.32 - Before playing - Nick, Maria.zip"), so a backup can be told
# apart in Explorer too. Backups from before (saves_<date>.zip) have no such file: 'old'.
BACKUP_DIR = 'save_backups'
BACKUP_META = 'bbport-backup.json'
# 'respec': the launcher's respec of earlier versions; its backups are still listed.
REASONS = {'manual': 'Saved by hand', 'auto': 'Before playing', 'exit': 'After playing',
           'import': 'Before an import', 'restore': 'Before a restore', 'respec': 'Before a respec',
           'appearance': 'Before an appearance change', 'file': 'From a file', 'old': 'Earlier backup'}
WORDS = dict(REASONS)  # the words for file names; the launcher puts its translations here
AUTO_KEEP = 10  # automatic backups kept; the player's own are never removed by the launcher
META_FILES = {'param.bin', 'icon0.png'}


def backup_dir(user_dir):
    return Path(user_dir) / BACKUP_DIR


# R86: the saves and their backups live in the port folder, so a port extracted into a new folder (or a folder
# deleted for a reinstall) started without them. Every backup is also kept in OUTSIDE (%APPDATA%\bbport-launcher\
# save_backups, beside the launcher's settings), under the same file name, and backups() lists those with the port
# folder's own: the new folder restores from them. A backup written, renamed or removed in the port folder is
# written, renamed or removed there too. The launcher and run.py set OUTSIDE (outside_dir()); None (tests) keeps
# everything in the port folder.
OUTSIDE = None


def outside_dir():
    appdata = os.environ.get('APPDATA')
    return Path(appdata) / 'bbport-launcher' / BACKUP_DIR if appdata else None


def _same(a, b):
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def outside_copy(path):
    """Where the copy of a port folder's backup goes outside it; None when there is none (OUTSIDE unset, or the
    backup is itself one of those copies)."""
    if OUTSIDE is None or _same(Path(path).parent, OUTSIDE):
        return None
    return Path(OUTSIDE) / Path(path).name


def keep_outside(path):
    """The backup copied outside the port folder; a failure (a full or locked drive) costs only the copy."""
    copy = outside_copy(path)
    if copy:
        try:
            copy.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, copy)
        except OSError:
            pass


def drop_outside(path):
    """The copy outside the port folder of a backup removed from it."""
    copy = outside_copy(path)
    if copy:
        try:
            copy.unlink()
        except OSError:
            pass


def copy_outside(user_dir):
    """The port folder's backups without a copy outside it yet (those from before R86) copied there."""
    folder = backup_dir(user_dir)
    if OUTSIDE is None or not folder.is_dir():
        return
    for path in folder.glob('*.zip'):
        copy = outside_copy(path)
        if copy and not copy.exists():
            keep_outside(path)


def backup_file_name(created, reason, label='', detail='', names=()):
    """'2026-10-20 15.32 - Before playing - Nick, Maria.zip', safe for Windows, at most 120 characters."""
    words = label or WORDS.get(reason, REASONS.get(reason, reason))
    parts = [created.strftime('%Y-%m-%d %H.%M'), words, '' if label else detail, ', '.join(names)]
    text = ' - '.join(p.strip() for p in parts if p and p.strip())
    text = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', text).strip(' .')
    return text[:116].rstrip(' .-') + '.zip'


def free_name(folder, name):
    """`name` in `folder`, with ' (2)', ' (3)' … when it is taken."""
    candidate, number = Path(folder) / name, 1
    while candidate.exists():
        number += 1
        candidate = Path(folder) / f'{name[:-4]} ({number}).zip'
    return candidate


def write_backup(target, files, meta):
    """A backup zip: `files` [(member name, path or bytes)] and the meta file, checked after writing."""
    staging = target.with_name(target.name + '.part')
    try:
        with zipfile.ZipFile(staging, 'w', zipfile.ZIP_DEFLATED) as zipped:
            for member, source in files:
                if isinstance(source, bytes):
                    zipped.writestr(member, source)
                else:
                    zipped.write(source, member)
            zipped.writestr(BACKUP_META, json.dumps(meta, ensure_ascii=False, indent=1))
        verify_backup(staging)  # CRC and optional SHA-256 before publishing the archive.
        os.replace(staging, target)
    finally:
        if staging.exists():
            staging.unlink()
    keep_outside(target)
    return target


def backup(user_dir, game_dir='', reason='manual', label='', detail='', exit_info=None):
    """Packs this port's current save (and its metadata) into save_backups/; None without one."""
    current = target_dir(user_dir, game_dir)
    parts = [p for p in (current, current.with_name(SAVE_DIR + '.sce_sys')) if p.is_dir()]
    if not parts or not any(current.glob('userdata*')):
        return None
    names = SaveSet('', current).names
    created = datetime.datetime.now()
    folder = backup_dir(user_dir)
    folder.mkdir(parents=True, exist_ok=True)
    root = Path(user_dir)
    files = [(p.relative_to(root).as_posix(), p) for part in parts for p in sorted(part.rglob('*')) if p.is_file()]
    meta = {'version': 1, 'reason': reason, 'label': label, 'detail': detail,
            'created': created.isoformat(timespec='seconds'), 'characters': names}
    if reason == 'exit':
        meta['sha256'] = {member: hashlib.sha256(path.read_bytes()).hexdigest() for member, path in files}
        for key in ('game_pid', 'exit_code'):
            if exit_info and key in exit_info: meta[key] = int(exit_info[key])
    return write_backup(free_name(folder, backup_file_name(created, reason, label, detail, names)), files, meta)


def verify_backup(path):
    """Check an archive without extracting it; legacy archives need no SHA-256 manifest."""
    try:
        with zipfile.ZipFile(path) as zipped:
            if zipped.testzip() is not None: raise OSError('the backup is damaged')
            if BACKUP_META not in zipped.namelist(): return
            meta = json.loads(zipped.read(BACKUP_META).decode('utf-8'))
            if not isinstance(meta, dict): raise OSError('the backup metadata is not an object')
            expected = meta.get('sha256')
            if expected is None: return
            members = {info.filename for info in zipped.infolist() if not info.is_dir() and info.filename != BACKUP_META}
            if not isinstance(expected, dict) or set(expected) != members:
                raise OSError('the backup SHA-256 manifest is incomplete')
            for name, digest in expected.items():
                if hashlib.sha256(zipped.read(name)).hexdigest() != digest:
                    raise OSError('the backup SHA-256 does not match: ' + name)
    except (zipfile.BadZipFile, ValueError, TypeError, KeyError, RuntimeError, NotImplementedError) as error:
        raise OSError('the backup could not be verified: ' + str(error)) from error


def archive_files(archive):
    """{'save': {file name: member}, 'meta': {file name: member}} of a backup zip, whatever folders the
    files were packed in. Only the game's own files count (userdata/backup, param.bin, icon0.png);
    raises OSError when it is no complete save or holds two."""
    found = {'save': {}, 'meta': {}}
    try:
        with zipfile.ZipFile(archive) as zipped:
            for info in zipped.infolist():
                if info.is_dir():
                    continue
                parts = info.filename.replace('\\', '/').split('/')
                name, parent = parts[-1], (parts[-2] if len(parts) > 1 else '')
                kind = 'meta' if parent.lower().endswith('sce_sys') else 'save'
                if (kind == 'save' and not SAVE_FILES.match(name)) or (kind == 'meta' and name not in META_FILES):
                    continue
                if name in found[kind]:
                    raise OSError('the file holds more than one save')
                found[kind][name] = info.filename
    except (zipfile.BadZipFile, OSError) as error:
        raise OSError(str(error) or 'not a zip file') from error
    names = set(found['save'])
    if PROFILE not in names or not any(slot in names for slot in SLOTS):
        raise OSError('no complete save: it needs userdata0010 and at least one character')
    return found


class Backup:
    """One zip in save_backups: why, when, who; `ok` is False for a file that is no usable backup."""

    def __init__(self, path):
        self.path = Path(path)
        try:
            self.size = self.path.stat().st_size
            self.modified = stamp = self.path.stat().st_mtime
        except OSError:
            self.size = self.modified = stamp = 0
        meta, names, self.ok = {}, [], True
        try:
            files = archive_files(self.path)
            with zipfile.ZipFile(self.path) as zipped:
                if BACKUP_META in zipped.namelist():
                    meta = json.loads(zipped.read(BACKUP_META).decode('utf-8'))
                if not meta.get('characters'):
                    listed = listed_slots(zipped.read(files['save'][PROFILE])) if PROFILE in files['save'] else None
                    for slot in SLOTS:
                        if slot in files['save'] and (listed is None or slot in listed):
                            with zipped.open(files['save'][slot]) as stream:
                                data = stream.read(0x20000)
                            name = name_in(data) if any(data[:4096]) else ''
                            names += [name] if name else []
        except (OSError, ValueError, KeyError):
            self.ok = False
        self.reason = meta.get('reason') if meta.get('reason') in REASONS else 'old'
        self.label, self.detail = str(meta.get('label') or ''), str(meta.get('detail') or '')
        self.names = [str(n) for n in meta.get('characters') or names]
        self.created = None
        try:
            self.created = datetime.datetime.fromisoformat(meta['created'])
        except (KeyError, TypeError, ValueError):
            match = re.search(r'(\d{4}-\d{2}-\d{2})_(\d{6})', self.path.name)  # saves_2026-10-20_153200.zip
            if match:
                self.created = datetime.datetime.strptime(''.join(match.groups()), '%Y-%m-%d%H%M%S')
        if self.created is None:
            self.created = datetime.datetime.fromtimestamp(stamp)
        self.meta = meta


def characters(folder):
    """{slot: Character} of a save folder's readable characters."""
    found = {slot: character.read_file(Path(folder) / slot) for slot in slots_in_use(folder)}
    return {slot: info for slot, info in found.items() if info}


_IN_BACKUPS = {}  # (path, size, modified) -> {slot: Character}; a backup's file does not change


def backup_characters(item):
    """{slot: Character} of a backup's readable characters (each file read once)."""
    key = (str(item.path), item.size, item.modified)
    if key not in _IN_BACKUPS:
        found = {}
        try:
            members = archive_files(item.path)['save']
            with zipfile.ZipFile(item.path) as zipped:
                listed = listed_slots(zipped.read(members[PROFILE])) if PROFILE in members else None
                for slot in SLOTS:
                    if slot in members and (listed is None or slot in listed):
                        info = character.read(zipped.read(members[slot]))
                        if info:
                            found[slot] = info
        except (OSError, zipfile.BadZipFile, KeyError):
            pass
        _IN_BACKUPS[key] = found
    return _IN_BACKUPS[key]


def backups(user_dir):
    """The backups in save_backups and those kept outside the port folder (OUTSIDE) that it does not have,
    newest first."""
    folder = backup_dir(user_dir)
    paths = list(folder.glob('*.zip')) if folder.is_dir() else []
    if OUTSIDE is not None and Path(OUTSIDE).is_dir() and not _same(OUTSIDE, folder):
        here = {p.name for p in paths}
        paths += [p for p in Path(OUTSIDE).glob('*.zip') if p.name not in here]
    return sorted((Backup(p) for p in paths), key=lambda b: b.created, reverse=True)


def rename_backup(path, label):
    """Gives a backup the player's own name ('' gives back the reason's); returns its new path."""
    item = Backup(path)
    if not item.ok:
        raise OSError('not a usable backup')
    with zipfile.ZipFile(item.path) as zipped:
        files = [(i.filename, zipped.read(i.filename)) for i in zipped.infolist()
                 if not i.is_dir() and i.filename != BACKUP_META]
    meta = {**item.meta, 'version': 1, 'reason': item.reason, 'detail': item.detail,
            'created': item.created.isoformat(timespec='seconds'), 'characters': item.names, 'label': label.strip()}
    name = backup_file_name(item.created, item.reason, meta['label'], item.detail, item.names)
    target = item.path if name == item.path.name else free_name(item.path.parent, name)
    write_backup(target, files, meta)
    if target != item.path:
        item.path.unlink()
        drop_outside(item.path)
    return target


def latest_change(user_dir, game_dir=''):
    """When the game last wrote this port's save (0 without one)."""
    current = target_dir(user_dir, game_dir)
    try:
        return max((p.stat().st_mtime for p in current.iterdir() if p.is_file() and SAVE_FILES.match(p.name)),
                   default=0)
    except OSError:
        return 0


def auto_backup(user_dir, game_dir='', keep=AUTO_KEEP, notes=None):
    """Before a start: a backup when the save changed since the newest backup; the oldest automatic
    ones beyond `keep` go. Returns the new backup or None. A backup dated more than a day ahead was made
    while the PC's clock was wrong: it is not taken for the newest (it stopped every automatic backup
    until its date), and `notes` gets a line for the log."""
    copy_outside(user_dir)
    changed = latest_change(user_dir, game_dir)
    if not changed:
        return None
    ahead = time.time() + 86400
    every = backups(user_dir)
    existing = [b for b in every if b.created.timestamp() <= ahead]
    future = len(every) - len(existing)
    if future and notes is not None:
        notes.append(f'Saves: {future} backup(s) dated in the future (the PC\'s clock was wrong when they were '
                     'made) are not taken for the newest')
    # "Nothing played since" only by a readable copy of this save (not one added from a file, dated now but holding
    # another save; not a broken zip): such a backup cancelled the next automatic one, and the session played before
    # it was in no backup (2026-11-02).
    copies = [b for b in existing if b.ok and b.reason not in ('file', 'old')]
    if copies and copies[0].created.timestamp() >= int(changed):
        return None  # nothing played since
    made = backup(user_dir, game_dir, reason='auto')
    # Only unnamed automatic ones go, the oldest first: one the player named is theirs (it went after ten starts).
    # Those dated in the future count as the oldest.
    automatic = [b for b in backups(user_dir) if b.reason == 'auto' and not b.label]
    dated = [b for b in automatic if b.created.timestamp() <= ahead] + \
            [b for b in automatic if b.created.timestamp() > ahead]
    for old in dated[keep:]:
        try:
            old.path.unlink()
        except OSError:
            pass
        drop_outside(old.path)
    return made


def add_backup_file(path, user_dir):
    """A backup zip from elsewhere (another PC, a friend's) into save_backups, as 'From a file' with
    its file name; only the game's files are taken. Returns the new path (OSError: not a save)."""
    verify_backup(path)
    files = archive_files(path)
    title = DEFAULT_TITLE
    with zipfile.ZipFile(path) as zipped:
        packed = [(f'savedata/1/{title}/{SAVE_DIR}/{name}', zipped.read(member)) for name, member in
                  sorted(files['save'].items())]
        packed += [(f'savedata/1/{title}/{SAVE_DIR}.sce_sys/{name}', zipped.read(member)) for name, member in
                   sorted(files['meta'].items())]
    names = []
    listed = listed_slots(next((data for member, data in packed if member.endswith(f'{SAVE_DIR}/{PROFILE}')), b''))
    for member, data in packed:
        slot = member.rsplit('/', 1)[-1]
        if slot in SLOTS and any(data[:4096]) and (listed is None or slot in listed):
            name = name_in(data[:0x20000])
            names += [name] if name else []
    created = datetime.datetime.now()
    detail = Path(path).stem[:60]
    meta = {'version': 1, 'reason': 'file', 'label': '', 'detail': detail,
            'created': created.isoformat(timespec='seconds'), 'characters': names}
    folder = backup_dir(user_dir)
    folder.mkdir(parents=True, exist_ok=True)
    return write_backup(free_name(folder, backup_file_name(created, 'file', '', detail, names)), packed, meta)


def to_recycle_bin(path):
    """Moves a file to the Recycle Bin (Windows); True when it is gone from its folder."""
    path = Path(path)
    try:
        import ctypes
        from ctypes import wintypes

        class SHFILEOPSTRUCTW(ctypes.Structure):
            _fields_ = [('hwnd', wintypes.HWND), ('wFunc', wintypes.UINT), ('pFrom', wintypes.LPCWSTR),
                        ('pTo', wintypes.LPCWSTR), ('fFlags', ctypes.c_ushort), ('fAnyOperationsAborted', wintypes.BOOL),
                        ('hNameMappings', ctypes.c_void_p), ('lpszProgressTitle', wintypes.LPCWSTR)]
        # FO_DELETE; FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT | FOF_NOERRORUI
        operation = SHFILEOPSTRUCTW(None, 3, str(path.resolve()) + '\0', None, 0x40 | 0x10 | 0x4 | 0x400)
        ctypes.windll.shell32.SHFileOperationW(ctypes.byref(operation))
    except (AttributeError, OSError):
        return False
    return not path.exists()


def param_from_sfo(path):
    """This port's param.bin (SceSaveDataParam, 1328 bytes) from a shadPS4 / PS4 param.sfo."""
    try:
        from prepare import sfo
        values = sfo(Path(path).read_bytes())
    except (OSError, ValueError, ImportError):
        return None
    text = lambda key, size: str(values.get(key, '')).encode('utf-8')[:size - 1].ljust(size, b'\0')
    user_param = values.get('SAVEDATA_LIST_PARAM', 0)
    user_param = user_param if isinstance(user_param, int) else 0
    data = text('MAINTITLE', 128) + text('SUBTITLE', 128) + text('DETAIL', 1024) + struct.pack('<I', user_param)
    data += b'\0' * 4 + struct.pack('<q', int(Path(path).stat().st_mtime)) + b'\0' * 32
    return data if len(data) == 1328 else None


LOCK_TRIES, LOCK_WAIT = 4, 0.6


def retried(action, *args):
    """An antivirus that scans a file the moment it is read or written holds it briefly ([WinError 32],
    [WinError 5], [Errno 13]: PermissionError): the step is tried again over about two seconds first."""
    for attempt in range(1, LOCK_TRIES + 1):
        try:
            return action(*args)
        except PermissionError:
            if attempt == LOCK_TRIES:
                raise
            time.sleep(LOCK_WAIT)


# ---- putting files in place -----------------------------------------------------------------------
# An import or a restore deleted the save's files first and then moved the new ones in: a file that would not move
# (an antivirus, a sync tool holding it) left half of one save and half of another. Now the files in use are moved
# aside first, into <saves folder>/save_replaced/<time>/ (renames on the same drive, outside savedata like the
# staging folder), then the new ones in; any error puts everything back as it was. The files moved aside are
# deleted only when every new one is in place (the backup made before holds them too).
def aside_folder(user_dir):
    """A new folder in save_replaced for one swap, never one an earlier swap left behind."""
    root = Path(user_dir) / REPLACED_DIR
    stamp = datetime.datetime.now().strftime('%Y-%m-%d %H.%M.%S')
    folder, number = root / stamp, 1
    while folder.exists():
        number += 1
        folder = root / f'{stamp} ({number})'
    folder.mkdir(parents=True)
    return folder


def swap_in(user_dir, parts):
    """Moves the files of each part (staging folder, save folder, every) into its save folder as one step. The
    files they replace go aside first; with `every`, all the save folder's own files (userdata, backup) go,
    also those the new save has not. Any error puts the files back as they were and is raised; when even that
    fails, the error names what is not as it was (stuck_text)."""
    aside = aside_folder(user_dir)
    moved, placed = [], []  # (file in use, where it went aside), (new file in staging, where it went)
    try:
        for staging, folder, every in parts:
            folder.mkdir(parents=True, exist_ok=True)
            names = {path.name for path in staging.iterdir()}
            kept = aside / staging.name
            kept.mkdir()
            for old in sorted(folder.iterdir()):
                if old.is_file() and (old.name in names or (every and SAVE_FILES.match(old.name))):
                    os.chmod(old, 0o666)  # a read-only file would stay in save_replaced
                    retried(os.replace, old, kept / old.name)
                    moved.append((old, kept / old.name))
        for staging, folder, _every in parts:
            for new in sorted(staging.iterdir()):
                retried(os.replace, new, folder / new.name)
                placed.append((new, folder / new.name))
    except OSError as error:
        left_new, left_old = put_back(moved, placed)
        if not left_old:
            remove_aside(aside)  # empty: every file from before is back
        if left_new or left_old:
            raise OSError(f'{error}; {stuck_text(left_new, left_old, aside)}') from error
        raise
    remove_aside(aside)


def put_back(moved, placed):
    """Undoes swap_in's moves so far: the new files back to staging, the files in use back in place. Returns
    what is not as it was: ([new files left in a save folder], [files from before left in the aside folder])."""
    left_new, left_old = [], []
    for new, place in reversed(placed):
        try:
            retried(os.replace, place, new)
        except OSError:
            left_new.append(place)
    for old, kept in reversed(moved):
        try:
            retried(os.replace, kept, old)
        except OSError:
            left_old.append(kept)
            continue
        if old in left_new:
            left_new.remove(old)  # the new file that would not move out was replaced by the old one
    return left_new, left_old


def stuck_text(left_new, left_old, aside):
    """What put_back could not undo, for the error: a new file left among the old ones (a slot of the other save
    beside the old profile) is named with its folder; the aside folder only while it holds files from before."""
    parts = []
    for folder in sorted({path.parent for path in left_new}):
        names = ', '.join(path.name for path in left_new if path.parent == folder)
        parts.append(f'{names} of the new save stayed in {folder}')
    if left_old:
        names = ', '.join(str(path.relative_to(aside)) for path in left_old)
        parts.append(f'the files from before that could not go back ({names}) are in {aside}')
    return '; '.join(parts)


def remove_aside(aside):
    """The folder of one swap gone, and save_replaced with it when nothing else is in there."""
    shutil.rmtree(aside, ignore_errors=True)
    try:
        aside.parent.rmdir()
    except OSError:
        pass


def import_set(save, user_dir, game_dir=''):
    """Copies `save` over this port's save (after a backup) and returns the backup's path."""
    if not save.complete:
        raise OSError('the save has no userdata0010 (the profile) or no character slot')
    user_dir = Path(user_dir)
    target = target_dir(user_dir, game_dir)
    archive = backup(user_dir, game_dir, reason='import', detail=save.source)
    staging = user_dir / 'save_import'  # outside savedata: the game takes every folder there for a save
    shutil.rmtree(staging, ignore_errors=True)
    (staging / 'save').mkdir(parents=True)
    try:
        for path in save.files:
            copy = staging / 'save' / path.name
            retried(shutil.copyfile, path, copy)
            os.chmod(copy, 0o666)
            if copy.stat().st_size != path.stat().st_size:
                raise OSError(f'{path.name} was not copied completely')
        swap_in(user_dir, [(staging / 'save', target, True)])
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    meta = target.with_name(SAVE_DIR + '.sce_sys')
    meta.mkdir(exist_ok=True)  # the game's metadata writes fail silently without it
    source_meta = [save.folder / 'sce_sys', save.folder.with_name(save.folder.name + '.sce_sys'), save.folder]
    if not (meta / 'param.bin').is_file():
        for folder in source_meta:
            if (folder / 'param.bin').is_file() or (folder / 'sce_param.bin').is_file():  # bbport
                shutil.copyfile(folder / ('param.bin' if (folder / 'param.bin').is_file() else 'sce_param.bin'),
                                meta / 'param.bin')
                break
            if (folder / 'param.sfo').is_file():  # shadPS4, Apollo
                data = param_from_sfo(folder / 'param.sfo')
                if data:
                    (meta / 'param.bin').write_bytes(data)
                break
    if not (meta / 'icon0.png').is_file():
        for folder in source_meta:
            if (folder / 'icon0.png').is_file():
                shutil.copyfile(folder / 'icon0.png', meta / 'icon0.png')
                break
    return archive


def saves_root(folder):
    """The saves folder a save lies in (<saves folder>/savedata/1/<title>/SPRJ0005), or None outside one."""
    parts = [part.lower() for part in Path(folder).parts]
    if 'savedata' not in parts:
        return None
    return Path(*Path(folder).parts[:len(parts) - 1 - parts[::-1].index('savedata')])


def bring_trophies(save, user_dir):
    """The achievements of the saves folder `save` lies in (another installation's trophies.log) added to this
    one's, so a character brought over keeps them; how many were new here. Saves from elsewhere (shadPS4,
    a backup) have none."""
    root = saves_root(save.folder)
    if root is None:
        return 0
    source, target = root / trophies.LOG_NAME, Path(user_dir) / trophies.LOG_NAME
    try:
        if not source.is_file() or source.resolve() == target.resolve():
            return 0
    except OSError:
        return 0
    return trophies.merge_log(source, target)


# ---- achievements of other installations ----------------------------------------------------------------------
# This port keeps them in <saves folder>/trophies.log; shadPS4 and its forks in the game's trophy list,
# <data>/game_data/<title>/TrophyFiles/trophy00/Xml/TROP.XML (older ones) or <data>/home/<user>/trophy/<NP id>/Xml/
# TROP.XML. They are found as scan() finds saves: the other versions' known folders, also those of the Windows
# before a new installation (Windows.old), and the folders beside this port and the game. A shadPS4 installation
# is one record, its Xml folder: it may keep the unlocks in each language's list (TROP_xx.XML) as well.
TROPHY_LISTS = ('game_data/*/TrophyFiles/*/Xml', 'home/*/trophy/*/Xml')
# Where shadPS4's data folder lies under a folder the player picks: the folder itself, in it (%APPDATA%), in a
# user's or a drive's AppData, also the Windows before (Windows.old). On a drive that is deeper than the walk goes.
TROPHY_DATA = ('', '*', 'Roaming/*', 'AppData/Roaming/*', 'Users/*/AppData/Roaming/*',
               'Windows.old/Users/*/AppData/Roaming/*')
# Not walked for them: Windows' and the programs' folders (on a drive the walk's limit goes to likely places, and
# AppData's shadPS4 is found by TROPHY_DATA), Seamless co-op's saves (run.py COOP_SAVES: this port's own co-op
# trophies, no other installation) and the game test's copy of the saves in %TEMP% (bbport_benchmark).
TROPHY_SKIP = {'appdata', 'programdata', 'program files (x86)', '$recycle.bin', 'system volume information',
               'recovery', 'perflogs', '$windows.~bt', '$windows.~ws', 'temp', 'seamless-coop', 'bbport-test'}


def trophy_lists(folder, places=TROPHY_DATA):
    """The Xml folders with shadPS4 trophy lists of the data folders in `places` under `folder`."""
    base, found = glob.escape(str(folder)), set()
    for place in places:
        for pattern in TROPHY_LISTS:
            for name in glob.glob(os.path.join(base, place, pattern)):
                try:
                    if any(trophies.TROPHY_LIST.match(entry) for entry in os.listdir(name)):
                        found.add(Path(name))
                except OSError:
                    continue
    return sorted(found)


def trophy_label(path):
    """Which installation a trophies.log or an Xml folder of trophy lists belongs to, from where it is."""
    path = Path(path)
    if path.name.lower() == trophies.LOG_NAME:
        return label_for(path.parent / 'savedata' / '1' / DEFAULT_TITLE / SAVE_DIR)
    parts = [part.lower() for part in path.parts]
    for anchor in ('game_data', 'home'):
        if anchor in parts:
            root = Path(*path.parts[:len(parts) - 1 - parts[::-1].index(anchor)])
            install = root.parent if root.name.lower() in ('user', 'data') else root  # a portable one: <install>/user
            return 'shadPS4' if install.name.lower() == 'shadps4' else f'shadPS4 ({install.name})'
    folder = next((q for q in path.parents if q.name.lower() not in ('xml', 'trophy00', 'trophyfiles')), path.parent)
    return f'Backup ({folder.name})'


def walk_trophies(roots, depth=9, limit=30000):
    """trophies.log files and Xml folders of trophy lists under `roots`, skipping the big folders of dumps, ports
    and Windows, as walk() does for saves. A shadPS4 data folder met on the way (a portable one) is looked into at
    once: its lists lie five folders further down."""
    found, seen = [], 0
    level = [Path(r) for r in roots if r and Path(r).is_dir()]
    for _ in range(depth + 1):
        following = []
        for folder in level:
            try:
                entries = list(os.scandir(folder))
            except OSError:
                continue
            data = False
            for entry in entries:
                name = entry.name.lower()
                try:
                    if entry.is_dir():
                        seen += 1
                        data = data or name in ('game_data', 'home')
                        if name not in SKIP and name not in OWN_COPIES and name not in TROPHY_SKIP and \
                                not name.endswith('.sce_sys'):
                            following.append(Path(entry.path))
                    elif name == trophies.LOG_NAME:
                        found.append(Path(entry.path))
                    elif folder.name.lower() == 'xml' and trophies.TROPHY_LIST.match(entry.name) and \
                            folder not in found:
                        found.append(folder)  # a copy of one elsewhere
                except OSError:
                    continue
            if data:
                found += trophy_lists(folder, ('',))
            if seen > limit:
                return found
        level = following
    return found


def trophy_records(port_dir, game_dir='', exclude=()):
    """[(where, path)] of the trophy records of other installations on this PC (see above), without `exclude`
    (this port's own trophies.log)."""
    paths = []
    for pattern in sources(port_dir, game_dir):
        roots = [saves_root(folder) for folder in glob.glob(pattern)]
        paths += [root / trophies.LOG_NAME for root in roots if root]
    if os.environ.get('APPDATA'):
        paths += trophy_lists(os.environ['APPDATA'], ('*',))
    paths += trophy_lists(os.environ.get('SystemDrive', 'C:') + os.sep, ('Windows.old/Users/*/AppData/Roaming/*',))
    paths += walk_trophies([Path(port_dir).parent] + ([Path(game_dir).parent] if game_dir else []))
    return unique_records(paths, exclude)


def trophy_records_in(root, exclude=()):
    """[(where, path)] of the trophy records at or under a folder the player picked (an old port folder, a shadPS4
    folder, the drive of an old PC): shadPS4's known places first (TROPHY_DATA), then the walk."""
    return unique_records(trophy_lists(root) + walk_trophies([root]), exclude)


def unique_records(paths, exclude=()):
    seen = set()
    for path in exclude:
        try:
            seen.add(os.path.normcase(str(Path(path).resolve())))
        except OSError:
            pass
    records = []
    for path in paths:
        try:
            key = os.path.normcase(str(Path(path).resolve()))
            if key in seen or not Path(path).exists():  # a trophies.log, or an Xml folder of trophy lists
                continue
        except OSError:
            continue
        seen.add(key)
        records.append((trophy_label(path), Path(path)))
    return records


def restore(archive, user_dir, game_dir=''):
    """Puts a backup from save_backups back; the current save is backed up first ('Before a
    restore'), which is returned. Only the game's own files are taken from the zip."""
    verify_backup(archive)
    files = archive_files(archive)
    item = Backup(archive)
    user_dir = Path(user_dir)
    before = backup(user_dir, game_dir, reason='restore',
                    detail=item.label or item.created.strftime('%Y-%m-%d %H.%M'))
    target = target_dir(user_dir, game_dir)
    meta = target.with_name(SAVE_DIR + '.sce_sys')
    staging = user_dir / 'save_import'  # outside savedata: the game takes every folder there for a save
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True)
    try:
        with zipfile.ZipFile(archive) as zipped:
            for kind in ('save', 'meta'):
                (staging / kind).mkdir()
                for name, member in files[kind].items():
                    data = zipped.read(member)
                    (staging / kind / name).write_bytes(data)
                    if (staging / kind / name).stat().st_size != len(data):
                        raise OSError(f'{name} was not written completely')
        # The metadata folder is made even when the backup has none: the game's metadata writes fail silently
        # without it.
        swap_in(user_dir, [(staging / 'save', target, True), (staging / 'meta', meta, False)])
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    return before


# ---- one character back -------------------------------------------------------------------------
# The profile holds a block of 0x192 bytes per slot from 0x1096, the character's name first: what the
# Load Game menu shows (level, play time, place, appearance, equipment). One character goes back with
# its slot file and its block; the other slots and the rest of the profile stay as they are.
PROFILE_SLOTS, PROFILE_SLOT_SIZE = 0x1096, 0x192


def profile_block(profile, slot):
    """(offset, bytes) of a slot's block in the profile."""
    start = PROFILE_SLOTS + SLOTS.index(slot) * PROFILE_SLOT_SIZE
    return start, bytes(profile[start:start + PROFILE_SLOT_SIZE])


def block_name(block):
    return block[:character.NAME_BYTES].decode('utf-16-le', errors='replace').split('\0')[0]


def restore_character(archive, slot, user_dir, game_dir=''):
    """Puts one character back as it is in a backup: its slot file and its block in the profile; the
    other characters stay. Only for the same character in the same slot, and only when the profile
    is laid out as expected (OSError otherwise). The current saves are backed up first ('Before a
    restore'), which is returned."""
    verify_backup(archive)
    files = archive_files(archive)
    if slot not in files['save']:
        raise OSError(f'the backup has no {slot}')
    with zipfile.ZipFile(archive) as zipped:
        old_slot, old_profile = zipped.read(files['save'][slot]), zipped.read(files['save'][PROFILE])
    user_dir = Path(user_dir)
    target = target_dir(user_dir, game_dir)
    profile = bytearray((target / PROFILE).read_bytes())
    then, now = character.read(old_slot), character.read_file(target / slot)
    if not then or not now or then.name != now.name:
        raise OSError('it is not the same character in this slot')
    start, block = profile_block(old_profile, slot)
    current = block_name(profile_block(profile, slot)[1])
    if len(profile) != len(old_profile) or block_name(block) != then.name or current != now.name:
        raise OSError('the profile is not laid out as expected')
    item = Backup(archive)
    before = backup(user_dir, game_dir, reason='restore',
                    detail=item.label or item.created.strftime('%Y-%m-%d %H.%M'))
    profile[start:start + PROFILE_SLOT_SIZE] = block
    staging = user_dir / 'save_import'  # outside savedata: the game takes every folder there for a save
    shutil.rmtree(staging, ignore_errors=True)
    (staging / 'save').mkdir(parents=True)
    try:
        for name, data in ((slot, old_slot), (PROFILE, bytes(profile))):
            (staging / 'save' / name).write_bytes(data)
            if (staging / 'save' / name).stat().st_size != len(data):
                raise OSError(f'{name} was not written completely')
        # The slot and the profile together: one without the other, and the Load Game menu shows another state
        # of the character than its slot holds.
        swap_in(user_dir, [(staging / 'save', target, False)])
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    return before
