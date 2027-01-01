# SPDX-License-Identifier: GPL-2.0-or-later
"""PLAY BETA and PLAY ORIGINAL: two engines in one launcher. The BETA is the new engine (bin-new-engine\\bb-probe.exe),
ORIGINAL the port's own (bin\\bb-probe.exe), started as the one PLAY always started it. Only where the new engine lies
beside bin (new_engine); without it the launcher has its one PLAY and nothing here is used.

Every start without these two buttons is ORIGINAL: the setup guide's PLAY, Play Bloodborne.exe, Steam, the shortcuts. Only
"Bloodborne BETA" in the Steam library (Play Bloodborne.exe --beta) is the BETA. The choice belongs to one start: it goes into
that start's environment (choose) and is never saved. Nothing in bin is written."""
import os
import re
import subprocess
import sys
from pathlib import Path
import tkinter as tk
from tkinter import font as tkfont, ttk

import bbport_display as display
import bbport_saves as saves
import bbport_theme as theme

L = None  # bbport_launcher_win, set by bind()


def bind(module):
    global L
    L = module


def _(*texts):
    return L._(*texts) if L else texts[0]


BETA, ORIGINAL = 'beta', 'original'
FOLDER = 'bin-new-engine'
CACHE = 'cache-new-engine'  # the new engine's shader cache, beside the original's cache folder
WINDOW = 'bb-engine.exe'  # the program that has the new engine's window (started by the one in FOLDER)
# The buttons from left to right (ORIGINAL where the one PLAY is), the name after the launcher's own word for PLAY.
BUTTONS = ((BETA, 'BETA'), (ORIGINAL, 'ORIGINAL'))
BAR_HEIGHT = 90  # of the bar they stand on (80 with one PLAY): room for the small line under each
PAUSE = 900  # ms: the second click of a double click does nothing (stop, start again, OK in ask())
# The first line of a BETA's log, which tells the BB Report Tool whose log it is.
LOG_LINE = f'PLAY BETA: {FOLDER}\\bb-probe.exe'
OUTPUT = 'new engine: '  # what the first line of the new engine begins with
TOLD = 77  # its end code when this PC cannot run it: it has said so itself, in a window that names PLAY ORIGINAL
# What the new engine writes for a file of the game that is cut off (a copy that stopped halfway): the file, its size
# and the size it should have. The Help page has the way out (bbport_help.TOPICS).
CUT_OFF = r"the game's file (.+?) is cut off: it has (\d+) bytes of (\d+)"
# The folders in out that run.py fills with changed files of the game and lays under the player's mods, all for the
# original engine: the rows and pages in the game's menus (Quit to Desktop, PC Settings), which it fills and hides, Rebirth
# at the Doll, the names of Seamless co-op's items, the menus widened for its wide picture, the cameras with the player's
# field of view. The new engine makes its own rows, Rebirth, wide menus and field of view from the same settings and the
# game's own files: with these its brightness page had empty pages lying over it, and the view would be widened twice.
PACKS = ('quit_text', 'rebirth', 'bbsc_items', 'hud_layout', 'fov')


def names():
    """The buttons' names in the launcher's language, for the buttons and for the texts that name them."""
    word = _('PLAY', 'ИГРАТЬ')
    return {**{engine: f'{word} {name}' for engine, name in BUTTONS}, 'report': _('Report')}


def program(port_dir):
    return Path(port_dir) / FOLDER / 'bb-probe.exe'


def new_engine(port_dir):
    """The new engine's program beside bin, or None where there is only the one engine."""
    path = program(port_dir)
    return path if path.is_file() else None


def is_new_engine(value, port_dir):
    """Whether BB_PROBE's `value` names this installation's new engine."""
    return bool(value) and os.path.normcase(os.path.abspath(value)) == os.path.normcase(os.path.abspath(program(port_dir)))


# ---- one start -------------------------------------------------------------------------------------------
def choose(env, engine, port_dir):
    """`env` for a start of `engine`. BB_PROBE names the program run.py starts in place of bin\\bb-probe.exe: the BETA
    has the new engine's. For ORIGINAL that one goes when it was set by hand (Extra variables); anything else there
    stays, as in a start without an `engine` (one PLAY, a start without the window)."""
    named = [name for name in env if name.upper() == 'BB_PROBE']
    for name in named:
        if engine == BETA or (engine == ORIGINAL and is_new_engine(env[name], port_dir)):
            del env[name]
    if engine == BETA:
        env['BB_PROBE'] = str(program(port_dir))
    return env


def window(env, settings, graphics):
    """Where a BETA opens its window, into its `env`. The launcher puts the original's in its place once it is there
    (bbport_display.Placer); the new engine makes its own from these. One typed by hand (Extra variables) stays."""
    chosen = display.monitor(settings.get('game_monitor'))
    if chosen and not chosen.primary:
        env.setdefault('BB_BETA_MONITOR', ','.join(map(str, (*chosen.rect[:2], *chosen.size))))
    if display.borderless(settings):
        env.setdefault('BB_BETA_BORDERLESS', '1')
    elif not settings.get('fullscreen'):
        size = display.window_target(settings, display.parse_size(graphics.get('output_res')) or (1920, 1080))
        if size:  # not for "as the game opens it"
            env.setdefault('BB_BETA_WINDOW', display.size_text(display.window_fit(size, chosen)))


def asks(settings):
    """Whether PLAY BETA has something to ask or to say before it starts with `settings`: a start without the launcher's
    window then opens it and presses the button there. Not where the new engine is gone: the start says so (steer)."""
    return bool(new_engine(L.PORT_DIR)) and (not settings.get('beta_told') or L.needs_sign_in(settings) or
                                             bool(refusal(settings.get('game_dir'))))


def without_packs(command):
    """A command of run.py's as a start of the BETA has it: None for a script that would fill one of PACKS (--out), and
    without them for mods.py, which lays them under the player's mods (--layer). Any other one is as it was."""
    kept = []
    for word in command:
        option = kept[-1] if kept else None
        if option in ('--out', '--layer') and Path(str(word)).name in PACKS:
            if option == '--out':
                return None
            kept.pop()
        else:
            kept.append(word)
    return kept


def steer(port_dir):
    """In the process that runs run.py, before it. run.py looks for the port's libraries and helpers beside the
    program BB_PROBE names, and those are in bin only. So a BETA is prepared as ORIGINAL is, for bin\\bb-probe.exe, but
    without PACKS (whatever an ORIGINAL left in out), and at the end the new engine's program is started in its place,
    with BB_PROBE again (an in-game restart stays with the BETA). True for such a start; any other one is left alone."""
    named = os.environ.get('BB_PROBE')
    if not is_new_engine(named, port_dir):
        return False
    if not program(port_dir).is_file():  # run.py's own words for it, which the Help page knows
        print(f'bb-probe.exe is missing from {program(port_dir).parent}: an antivirus has probably moved it to its '
              "quarantine. Restore it there and add the port folder to the antivirus's exclusions, or extract the port's "
              'zip again.', file=sys.stderr)
        sys.exit(1)
    del os.environ['BB_PROBE']

    class Start(subprocess.Popen):
        def __init__(self, args, *rest, **options):
            if isinstance(args, (list, tuple)) and Path(str(args[0])).name.lower() == 'bb-probe.exe':
                os.environ['BB_PROBE'] = named
                args = [str(program(port_dir)), *args[1:]]
            super().__init__(args, *rest, **options)
    run = subprocess.run

    def run_without_packs(args, *rest, **options):
        command = without_packs(args) if isinstance(args, (list, tuple)) else args
        if command is None:  # for run.py a script that did its work: a failure would change the start and the log
            return subprocess.CompletedProcess(args, 0, b'', b'')
        return run(command, *rest, **options)
    subprocess.Popen, subprocess.run = Start, run_without_packs  # run uses Popen too
    return True


def complete_save(user_dir, game_dir=''):
    """Before a start of the original engine, once the BETA was used. The original keeps a save's two small files
    (param.bin, icon0.png) in SPRJ0005.sce_sys beside the save; the new engine writes them into sce_sys inside the save
    only. What is missing beside it is filled with a copy, as an import of a save does it (bbport_saves.import_set);
    what is there stays as it is, and userdata* and backup* are never opened. Returns the files added (for the log)."""
    save = saves.target_dir(user_dir, game_dir)
    if not any(save.glob('userdata*')):
        return []  # no save yet: the engine makes its own with everything
    inside, beside = save / 'sce_sys', save.with_name(save.name + '.sce_sys')
    beside.mkdir(exist_ok=True)  # the engine's writes there fail without the folder
    added = []
    for name in ('param.bin', 'icon0.png'):
        target = beside / name
        if target.exists():
            continue
        source = inside / name
        if source.is_file():
            data = saves.retried(source.read_bytes)
        elif name == 'param.bin' and (inside / 'param.sfo').is_file():  # an imported save's
            source = inside / 'param.sfo'
            data = saves.param_from_sfo(source)
        else:
            data = None
        if not data or (name == 'param.bin' and len(data) != 1328):  # SceSaveDataParam
            continue
        fresh = beside / (name + '.new')
        try:
            fresh.write_bytes(data)
            stamp = source.stat()
            os.utime(fresh, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
            os.rename(fresh, target)  # whole or not at all; never over a file (Windows)
        finally:
            fresh.unlink(missing_ok=True)
        added.append(name)
    return added


def completed_save(user_dir, game_dir=''):
    """complete_save, never in the way of a start: its line for the log, or None."""
    try:
        added = complete_save(user_dir, game_dir)
    except OSError as error:
        return f'Saves: the small files for the original engine could not be added: {error}'
    return f'Saves: {", ".join(added)} added beside the save for the original engine' if added else None


# ---- its log -----------------------------------------------------------------------------------------------
def before_it(log):
    """What the launcher and run.py wrote into the BETA's log `log` before the new engine started, for the hints on the
    Help page: they know the original engine's messages, not the new one's."""
    lines = []
    try:
        with open(log, encoding='utf-8', errors='replace') as file:
            for line in file:
                if line.startswith(OUTPUT):
                    break
                lines.append(line)
    except OSError:
        pass
    return ''.join(lines)


def topics(log):
    """The Help topics for what the new engine itself says in its log `log`."""
    try:
        with open(log, encoding='utf-8', errors='replace') as file:
            return ['game_files'] if any(re.search(CUT_OFF, line) for line in file) else []
    except OSError:
        return []


# ---- the window --------------------------------------------------------------------------------------------
class PlayButtons(tk.Frame):
    """PLAY BETA and PLAY ORIGINAL side by side in PLAY's place, the same size, with a small line under each.
    configure(state=...) sets both, as it did the one button. While a game started here runs (running), its button is
    Stop and the other one waits for the end (ended)."""

    def __init__(self, parent, px, play, stop=None, bg=theme.DEEP):
        super().__init__(parent, bg=bg)
        self.stop_word, self.play, self.stop = _('Stop', 'Остановить').upper(), play, stop
        self.wanted, self.engine, self.pausing = 'normal', None, None
        self.words = {engine: names()[engine] for engine, _name in BUTTONS}
        # A long word for PLAY (German, Russian, Chinese) gets a smaller size: both buttons fit a narrow window.
        size = next((size for size in (14, 13, 12, 11, 10) if self.widest(size) <= px(162)), 9)
        ttk.Style(self).configure('Two.Play.TButton', padding=(px(12), px(9)), font=(theme.HEAD_BOLD, size))
        lines = {BETA: _('New engine (beta)'), ORIGINAL: _('The port you know')}
        self.buttons = {}
        for column, (engine, _name) in enumerate(BUTTONS):
            gap = (0, px(5)) if column == 0 else (px(5), 0)
            button = ttk.Button(self, text=self.words[engine], style='Two.Play.TButton',
                                command=lambda engine=engine: self.press(engine))
            button.grid(row=0, column=column, sticky='we', padx=gap)
            tk.Label(self, text=lines[engine], bg=bg, fg=theme.MUTED, font=(theme.BODY, 8), bd=0, pady=0).grid(
                row=1, column=column, padx=gap, pady=(px(2), 0))
            self.buttons[engine] = button
        # The same width for both, also while one of them says Stop.
        width = max([button.winfo_reqwidth() for button in self.buttons.values()] + [px(190)]) + px(5)
        for column in range(len(BUTTONS)):
            self.columnconfigure(column, uniform='play', minsize=width)

    def widest(self, size):
        measure = tkfont.Font(self, font=(theme.HEAD_BOLD, size)).measure
        return max(measure(word) for word in [*self.words.values(), self.stop_word])

    def configure(self, cnf=None, **options):
        if 'state' in options:
            self.wanted = str(options.pop('state'))
            self.paint()
            if not cnf and not options:
                return None
        return super().configure(cnf, **options)

    config = configure

    def press(self, engine):
        if self.engine is None:
            self.play(engine)
        elif self.engine == engine and self.stop:
            self.stop()

    def running(self, engine):
        """A game was started with `engine`'s button."""
        self.engine = engine
        self.buttons[engine].configure(text=self.stop_word)
        self.pause()

    def ended(self):
        """That game is over: PLAY on both again, free as configure(state=...) last said."""
        if self.engine:
            self.buttons[self.engine].configure(text=self.words[self.engine])
            self.engine = None
            self.pause()

    def pause(self):
        if self.pausing:
            self.after_cancel(self.pausing)
        self.pausing = self.after(PAUSE, self.pause_over)
        self.paint()

    def pause_over(self):
        self.pausing = None
        self.paint()

    def paint(self):
        for engine, button in self.buttons.items():
            free = self.engine == engine if self.engine else self.wanted != 'disabled'
            button.configure(state='normal' if free and not self.pausing else 'disabled')


def about():
    """The information window's texts."""
    words = names()
    return [text.format(**words) for text in (
        _('{beta} starts a new engine for the game. It is a beta: it is still being tested, and things can go wrong.'),
        _('On our weakest test PC it was about 12 % faster than {original} (measured against version 1.9.8.8). Other PCs '
          'can differ.'),
        _('The first start prepares the graphics once. That can take one to three minutes.'),
        _('Online messages, bloodstains, ghosts and chalice dungeons work.'),
        _('Co-op and invasions work, also together with players of {original}.'),
        _('Seamless co-op and frame generation do not work in it yet. They are in {original}.'),
        _('Both use the same saves. The launcher backs them up before every start.'),
        _('If anything goes wrong: play with {original}, and tell us with the {report} button.'))]


def refusal(game_dir):
    """What PLAY BETA says in place of a start when the game is another version than 1.09, the one the new engine is
    made for; else None. Only a version the launcher has read: no game there, or a param.sfo it cannot read, is for the
    start itself to say."""
    info = L.game_info(game_dir)
    if info and info[1] != L.PATCH_VERSION and re.fullmatch(r'\d\d\.\d\d', info[1]):
        return _('The new engine needs version 1.09 of the game. Please use {original}.').format(**names())
    return None


def ask(app):
    """Before the first start of the BETA: what it is, what it cannot do yet and where to go when something goes
    wrong. True: OK, start it. False: back to the launcher, and asked again next time."""
    import bbport_popup as popup
    px, bg = app.px, theme.BG
    win, body = popup.window(app)
    tk.Label(body, text=names()[BETA], bg=bg, fg=theme.GOLD_LIGHT, font=(theme.HEAD_BOLD, 16)).pack(anchor='w')
    first, *rest = about()
    tk.Label(body, text=first, bg=bg, fg=theme.TEXT_STRONG, font=(theme.BODY_SEMI, 10), justify='left',
             wraplength=px(540)).pack(anchor='w', pady=(px(8), px(6)))
    for text in rest:
        row = tk.Frame(body, bg=bg)
        row.pack(fill='x', pady=(px(7), 0))
        tk.Label(row, text='•', bg=bg, fg=theme.GOLD, font=(theme.BODY, 10)).pack(side='left', anchor='n', padx=(0, px(8)))
        tk.Label(row, text=text, bg=bg, fg=theme.TEXT, font=(theme.BODY, 10), justify='left',
                 wraplength=px(522)).pack(side='left', anchor='w')
    answer = [False]

    def done(value):
        answer[0] = value
        if win.winfo_exists():
            win.destroy()
    buttons = tk.Frame(body, bg=bg)
    buttons.pack(fill='x', pady=(px(22), 0))
    # Not Enter, and not for a moment: neither a habit nor the second click of a double click starts the BETA.
    ok = win.ok = ttk.Button(buttons, text='OK', style='Accent.TButton', state='disabled', command=lambda: done(True))
    ok.pack(side='right')
    win.after(PAUSE, lambda: ok.winfo_exists() and ok.configure(state='normal'))
    back = win.back = ttk.Button(buttons, text=_('Back', 'Назад'), command=lambda: done(False))
    back.pack(side='right', padx=(0, px(8)))
    popup.ask(app, win, back, lambda: done(False))
    return answer[0]
