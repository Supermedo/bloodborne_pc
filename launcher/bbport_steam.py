"""The port in the Steam library as non-Steam games: their entries in userdata/<account>/config/shortcuts.vdf and their
pictures in the grid folder beside it (bbport_steam_art). bbport_steam_ui asks the player and closes Steam for it.

shortcuts.vdf holds every non-Steam game the player has. Only the bytes of our own entries ever change: every other entry
stays as it is, whatever program wrote it, and a file that is not understood to its last byte stays as it is (Unreadable).
It is Valve's binary KeyValues: a type byte, a NUL-terminated key, then the value; 8 ends a map. The file holds one map,
"shortcuts", whose entries are maps named "0", "1", ...
"""
import os
import struct
import zlib
from collections import namedtuple
from pathlib import Path

import bbport_steam_art as art
import bbport_textfile as textfile

MAP, STRING, INT32, END = 0, 1, 2, 8
SIZES = {INT32: 4, 3: 4, 4: 4, 6: 4, 7: 8, 10: 8}  # int32, float, pointer, colour, uint64, int64
EMPTY = b'\0shortcuts\0' + bytes([END, END])
PLAY = 'play bloodborne.exe'
SWITCHES = ('--seamless', '--beta')  # Play Bloodborne.exe with one of them starts Seamless co-op, the BETA

# A game of ours: its name in the library, what it starts (program, folder, options) and the word on its pictures.
Game = namedtuple('Game', 'name exe folder options label')


class Unreadable(ValueError):
    """A shortcuts.vdf that is cut off, or holds something this module does not know."""


# ---- reading it --------------------------------------------------------------------------------------------
def walk(data, at, depth=0):
    """The fields of the map whose first one is at `at`: [(type, key, start, value, end)], and where its END byte is."""
    fields = []
    while depth < 8:  # a file of zeros reads as maps in maps in maps
        start, kind = at, data[at] if at < len(data) else None
        if kind == END:
            return fields, at
        value = data.find(b'\0', at + 1) + 1
        if value and kind == MAP:
            at = walk(data, value, depth + 1)[1] + 1
        elif value and kind == STRING:
            at = data.find(b'\0', value) + 1
        elif value and kind in SIZES:
            at = value + SIZES[kind]
        if not start < at <= len(data):
            break
        fields.append((kind, data[start + 1:value - 1], start, value, at))
    raise Unreadable('shortcuts.vdf')


class Entry:
    """A non-Steam game in `data`: its bytes are data[start:end], its first field is at `value`."""

    def __init__(self, data, key, start, value, end):
        self.data, self.key, self.start, self.value, self.end = data, key, start, value, end
        self.fields = {field[1].lower(): field for field in reversed(walk(data, value)[0])}

    def text(self, key):
        kind, _key, _start, value, end = self.fields.get(key) or (None,) * 5
        return self.data[value:end - 1].decode('utf-8', errors='replace') if kind == STRING else ''

    @property
    def number(self):
        """The number Steam knows it by, which its pictures are named by; 0 when the file has none for it."""
        kind, _key, _start, value, _end = self.fields.get(b'appid') or (None,) * 5
        return struct.unpack_from('<I', self.data, value)[0] if kind == INT32 else 0


def entries(data):
    """The entries of a shortcuts.vdf, and where their map ends. Unreadable unless every byte has its place."""
    top, last = walk(data, 0)
    lists = [field for field in top if field[0] == MAP and field[1].lower() == b'shortcuts']
    if last + 1 != len(data) or len(lists) != 1:
        raise Unreadable('shortcuts.vdf')
    found, end = walk(data, lists[0][3])
    if any(kind != MAP or not key.isdigit() for kind, key, *_where in found):
        raise Unreadable('shortcuts.vdf')
    return [Entry(data, *where) for _kind, *where in found], end


# ---- which entries are ours --------------------------------------------------------------------------------
def way(options):
    """How launch options start the port: with one of SWITCHES, or '' (the normal game)."""
    words = options.split()
    return next((switch for switch in SWITCHES if switch in words), '')


def program(text):
    """The program an entry names, to compare: without quotation marks and what follows them."""
    text = text.strip()
    if text.startswith('"'):
        text = text[1:].partition('"')[0]
    return os.path.normcase(os.path.normpath(text))


def moved(path):
    """Whether this Play Bloodborne.exe is gone: its port folder was moved or deleted. Not while its drive is not there:
    that is another installation of the player's."""
    drive = os.path.splitdrive(path)[0] + os.sep
    return os.path.basename(path) == PLAY and os.path.isabs(path) and os.path.isdir(drive) and not os.path.exists(path)


def ours(data, game):
    """The entries that start `game`: its program, in its way. Without one, those a moved port folder left behind."""
    mine, words = program(game.exe), set(game.options.split())
    same = [entry for entry in entries(data)[0] if way(entry.text(b'launchoptions')) == way(game.options)]
    found = [entry for entry in same if program(entry.text(b'exe')) == mine
             and words <= set(entry.text(b'launchoptions').split())]
    if not found and os.path.basename(mine) == PLAY:
        found = [entry for entry in same if moved(program(entry.text(b'exe')))]
    return found


# ---- changing it -------------------------------------------------------------------------------------------
def field(key, value):
    kind = INT32 if isinstance(value, int) else STRING
    return bytes([kind]) + key + b'\0' + (struct.pack('<I', value) if kind == INT32 else value.encode('utf-8') + b'\0')


def new_number(exe, name, every):
    """A number for an entry without one: CRC32 of the quoted program and the name with the top bit set, the rule for
    non-Steam games. The next one that is free where another entry has it: the two would share their pictures."""
    number, taken = zlib.crc32((exe + name).encode('utf-8')) | 0x80000000, {entry.number for entry in every}
    while number in taken:
        number = (number + 1) & 0xffffffff | 0x80000000
    return number


def put_in(data, game):
    """`data` with `game` in the library, and its number. An entry that is there already keeps what Steam and the player
    gave it (name, number, play time, tags, options); only a program that was moved is put right."""
    every, end = entries(data)
    quoted, found = f'"{game.exe}"', ours(data, game)
    if not found:
        number = new_number(quoted, game.name, every)
        index = max((int(entry.key) for entry in every), default=-1) + 1
        new = b'\0%d\0' % index + b''.join(field(key, value) for key, value in (
            (b'appid', number), (b'AppName', game.name), (b'Exe', quoted), (b'StartDir', f'"{game.folder}"'),
            (b'icon', game.exe), (b'ShortcutPath', ''), (b'LaunchOptions', game.options), (b'IsHidden', 0),
            (b'AllowDesktopConfig', 1), (b'AllowOverlay', 1), (b'OpenVR', 0), (b'Devkit', 0), (b'DevkitGameID', ''),
            (b'DevkitOverrideAppID', 0), (b'LastPlayTime', 0), (b'FlatpakAppID', ''))) + b'\0tags\0' + bytes([END, END])
        return data[:end] + new + data[end:], number
    entry = found[0]
    number, changes = entry.number, []
    if program(entry.text(b'exe')) != program(game.exe):
        changes += [(b'Exe', quoted), (b'StartDir', f'"{game.folder}"')]
    icon = entry.text(b'icon')
    if not icon or moved(program(icon)):  # an icon the player chose stays
        changes.append((b'icon', game.exe))
    if not number:
        number = new_number(quoted, entry.text(b'appname'), every)
        changes.append((b'appid', number))
    places = []
    for key, value in changes:
        _kind, old, start, _value, stop = entry.fields.get(key.lower()) or (None, key, entry.value, None, entry.value)
        places.append((start, stop, field(old, value)))
    for start, stop, new in sorted(places, key=lambda place: place[:2], reverse=True):
        data = data[:start] + new + data[stop:]
    return data, number


def take_out(data, game):
    """`data` without the entries that start `game`, and their numbers. The entries behind one that goes move up, as Steam
    numbers them itself (0, 1, 2, ...); in a file numbered otherwise they keep their places."""
    every, _end = entries(data)
    found = ours(data, game)
    going, counted = {entry.start for entry in found}, all(entry.key == b'%d' % n for n, entry in enumerate(every))
    new, at, index = bytearray(), 0, 0
    for entry in every:
        new += data[at:entry.start]
        at = entry.end
        if entry.start not in going:
            key = b'%d' % index if counted else entry.key
            new += b'\0' + key + b'\0' + data[entry.value:entry.end]
            index += 1
    return bytes(new + data[at:]), [entry.number for entry in found]


# ---- one account -------------------------------------------------------------------------------------------
def vdf(config):
    return Path(config) / 'shortcuts.vdf'


def read(config):
    path = vdf(config)
    return (path.read_bytes() if path.exists() else b'') or EMPTY


def in_library(configs, game):
    """Whether one of the accounts has `game` in its library."""
    for config in configs:
        try:
            if ours(read(config), game):
                return True
        except (OSError, Unreadable):
            pass
    return False


class Change:
    """What one account's `config` folder needs for `wanted` ({Game: in the library or not}); done by make()."""

    def __init__(self, config, wanted):
        self.vdf, self.grid = vdf(config), Path(config) / 'grid'
        self.old = self.new = read(config)
        self.pictures, self.leaving = {}, []
        for game, there in wanted.items():
            if there:
                self.new, number = put_in(self.new, game)
                self.pictures[number] = game.label
            else:
                self.new, numbers = take_out(self.new, game)
                self.leaving += numbers

    def needed(self):
        return self.new != self.old or any(art.missing(self.grid, number) for number in self.pictures)

    def make(self):
        """The pictures first: when they cannot be written, the library stays as it was. Then the list, whole or not at
        all, with the old one beside it: .bak each time, .first.bak from before the first time."""
        for number, label in self.pictures.items():
            art.put(self.grid, number, label)
        if self.new != self.old:
            if self.vdf.exists():
                for name in ('.first.bak', '.bak'):
                    copy = self.vdf.with_name(self.vdf.name + name)
                    if name == '.bak' or not copy.exists():
                        textfile.write_bytes(copy, self.old)
            self.vdf.parent.mkdir(parents=True, exist_ok=True)
            textfile.write_bytes(self.vdf, self.new)
        for number in self.leaving:
            art.remove(self.grid, number)


# ---- Steam itself ------------------------------------------------------------------------------------------
def steam_folder():
    """Steam's install folder from the registry, or None."""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r'Software\Valve\Steam') as key:
            path = Path(winreg.QueryValueEx(key, 'SteamPath')[0])
    except OSError:
        return None
    return path if path.is_dir() else None


def user_configs(steam):
    """userdata/<account>/config folders of the accounts that used Steam on this PC."""
    users = Path(steam) / 'userdata'
    return [d / 'config' for d in sorted(users.iterdir()) if d.is_dir() and d.name.isdigit() and d.name != '0'] \
        if users.is_dir() else []


def steam_running():
    import subprocess
    result = subprocess.run(['tasklist', '/FI', 'IMAGENAME eq steam.exe', '/NH'], capture_output=True,
                            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    return b'steam.exe' in result.stdout.lower()
