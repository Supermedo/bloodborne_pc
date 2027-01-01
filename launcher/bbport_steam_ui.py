# SPDX-License-Identifier: GPL-2.0-or-later
"""Add to Steam: a small window with the covers of the port's games, ticked as they stand in the Steam library, then the
change in the files of every account (bbport_steam). Seamless co-op's button adds its own game without the window.

Steam reads those files when it starts and writes them when it exits, so it is closed for the change and opened again."""
import os
import subprocess
import sys
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import ttk

from PIL import Image, ImageTk

import bbport_popup as popup
import bbport_steam as steam
import bbport_steam_art as art
import bbport_theme as theme
import bbport_two_play as two_play

L = None  # bbport_launcher_win, set by bind()


def bind(module):
    global L
    L = module


def _(*texts):
    return L._(*texts) if L else texts[0]


def game(name, label=None, switch=''):
    """What Play Bloodborne.exe starts with `switch`, as a game for the library. In a source tree that is the launcher's
    script with the windowless Python."""
    if L.FROZEN:
        program, options = L.PORT_DIR / 'Play Bloodborne.exe', switch
    else:
        program = Path(sys.executable).with_name('pythonw.exe')
        program = program if program.exists() else Path(sys.executable)
        options = f'"{Path(L.__file__).resolve()}" --play {switch}'.strip()
    return steam.Game(name, str(program), str(L.PORT_DIR), options, label)


def games():
    """{game: the button that starts the same}, the original's first; the BETA's only where the new engine is."""
    names = two_play.names()
    if not two_play.new_engine(L.PORT_DIR):
        return {game('Bloodborne'): ''}
    return {game('Bloodborne'): names[two_play.ORIGINAL], game('Bloodborne BETA', 'BETA', '--beta'): names[two_play.BETA]}


# ---- the window --------------------------------------------------------------------------------------------
def card(win, px, picture, on):
    """A game's card with its cover, in a golden frame while it is ticked."""
    size = px(242), px(262)
    image = theme.solid(theme.rounded(size, px(12), theme.CARD, theme.GOLD_LIGHT if on else theme.BORDER_STRONG, px(1)),
                        theme.BG)
    if picture:
        image.paste(picture, ((size[0] - picture.width) // 2, px(14)))
    return ImageTk.PhotoImage(image, master=win)


def ask(app, there, closes):
    """The window. `there`: {game: whether it is in the library}; `closes`: Steam runs. Returns the same with the
    player's ticks, or None (Back)."""
    px, bg = app.px, theme.BG
    win, body = popup.window(app)
    tk.Label(body, text=_('Add to Steam'), bg=bg, fg=theme.GOLD_LIGHT, font=(theme.HEAD_BOLD, 16), bd=0,
             padx=0).pack(anchor='w')
    tk.Label(body, text=_('Choose what is in your Steam library:'), bg=bg, fg=theme.TEXT_STRONG, font=(theme.BODY, 10),
             bd=0, padx=0).pack(anchor='w', pady=(px(8), px(12)))
    row = tk.Frame(body, bg=bg)
    row.pack(anchor='w')
    ticks, button = {}, games()
    for number, one in enumerate(there):
        # Nothing of the port there yet: the game is ticked, the BETA is the player's own wish.
        tick = ticks[one] = tk.BooleanVar(win, there[one] or (number == 0 and not any(there.values())))
        picture = art.picture('p', one.label)
        picture = picture and picture.convert('RGB').resize((px(128), px(192)), Image.LANCZOS)
        looks = {on: card(win, px, picture, on) for on in (False, True)}
        panel = tk.Frame(row, bg=bg, width=looks[True].width(), height=looks[True].height())
        panel.grid(row=0, column=number, padx=(px(20) if number else 0, 0))
        front = tk.Label(panel, image=looks[tick.get()], bg=bg, bd=0, cursor='hand2')
        front.looks = looks  # Tk keeps no reference to them
        front.place(x=0, y=0)
        tick.trace_add('write', lambda *_a, front=front, tick=tick: front.configure(image=front.looks[tick.get()]))
        words = [front]
        if button[one]:
            words.append(tk.Label(panel, text=button[one], bg=theme.CARD, fg=theme.MUTED, font=(theme.BODY, 9), bd=0,
                                  pady=0, cursor='hand2'))
            words[1].place(x=px(64), y=px(237))
        ttk.Checkbutton(panel, text=one.name, variable=tick, style='Card.TCheckbutton').place(
            x=px(18), y=px(211 if button[one] else 218))
        for widget in words:
            widget.bind('<Button-1>', lambda _e, tick=tick: tick.set(not tick.get()))
    notes = [_('Steam closes for a moment and opens again.')] * closes + \
        [_('To take a game out of the library, turn its switch off.')] * any(there.values())
    if notes:
        tk.Label(body, text=' '.join(notes), bg=bg, fg=theme.MUTED, font=(theme.BODY, 9), justify='left', bd=0, padx=0,
                 wraplength=px(504 if len(ticks) > 1 else 340)).pack(anchor='w', pady=(px(14), 0))
    win.ticks, answer = ticks, []

    def done(ok):
        answer.append({one: tick.get() for one, tick in ticks.items()} if ok else None)
        win.destroy()
    buttons = tk.Frame(body, bg=bg)
    buttons.pack(fill='x', pady=(px(20), 0))
    win.ok = ttk.Button(buttons, text='OK', style='Accent.TButton', command=lambda: done(True))
    win.ok.pack(side='right')
    win.back = ttk.Button(buttons, text=_('Back', 'Назад'), command=lambda: done(False))
    win.back.pack(side='right', padx=(0, px(8)))
    popup.ask(app, win, win.ok, lambda: done(False),
              enter=lambda: (win.back if win.focus_lastfor() is win.back else win.ok).invoke())
    return answer[0]


# ---- the change --------------------------------------------------------------------------------------------
def change(configs, wanted, make=False):
    """(whether something is not as `wanted` says, what went wrong), each account by itself; with `make` it is changed."""
    needed, problems = False, []
    for config in configs:
        try:
            one = steam.Change(config, wanted)
            if one.needed():
                needed = True
                if make:
                    one.make()
        except steam.Unreadable:
            problems.append(_('Steam account {}: its list of games could not be read, so nothing was changed there.').format(
                Path(config).parent.name))
        except Exception as error:  # the button always answers
            problems.append(_('Could not add the game to Steam: {}').format(L.error_text(error)))
    return needed, problems


def close_steam(folder):
    """Tells Steam to close. True when it is gone, False when it has not within half a minute."""
    subprocess.Popen([str(folder / 'steam.exe'), '-shutdown'], creationflags=L.NO_WINDOW)
    for _i in range(60):
        time.sleep(0.5)
        if not steam.steam_running():
            time.sleep(1)  # Steam writes its files as it exits
            return not steam.steam_running()
    return False


def result(configs, before):
    """What the library has now, for the player: a line for each game in it, and for each one taken out."""
    texts = {'Bloodborne': _('Bloodborne is in your Steam library. It starts with the settings saved in this launcher.'),
             'Bloodborne BETA': _('Bloodborne BETA is in your Steam library. It starts with the settings saved in this '
                                  'launcher.'),
             'Bloodborne Seamless co-op': _('Bloodborne Seamless co-op is in your Steam library. It starts with the '
                                            'settings saved in this launcher.')}
    now = {one: steam.in_library(configs, one) for one in before}
    return [texts[one.name] for one in now if now[one]] + \
        [_('Taken out of your Steam library: {}.').format(one.name) for one in now if before[one] and not now[one]]


def add(app, seamless=False):
    """The button. The wait for Steam to close (up to half a minute) and the writing run in a helper thread, as the
    launcher's window froze while it waited on the Tk thread. Closed meanwhile, that window only hides until it is done
    (Launcher.close)."""
    if getattr(app, 'steam_adding', False):  # a second click while the first one waits for Steam
        app.messagebox.showinfo('Bloodborne', _('Bloodborne is still being added to Steam: Steam closes for it first, '
                                                'which can take up to half a minute.'))
        return
    folder = steam.steam_folder()
    configs = steam.user_configs(folder) if folder else []
    if not configs:
        app.messagebox.showerror('Bloodborne', _('Steam was not found on this PC (or nobody has signed in to it yet).'))
        return
    if seamless:
        if not app.seamless_saves_said():
            return
        together = game('Bloodborne Seamless co-op', 'SEAMLESS CO-OP', '--seamless')
        before, wanted, told = {together: False}, {together: True}, False
    else:
        before, told = {one: steam.in_library(configs, one) for one in games()}, steam.steam_running()
        wanted = ask(app, before, told)
        if wanted is None:
            return
    app.collect()  # Play Bloodborne.exe starts the game with the saved settings
    needed, problems = change(configs, wanted)
    running = needed and steam.steam_running()
    if running and not told and not app.messagebox.askyesno('Bloodborne', _(
            'Steam has to close while the game is added; it starts again afterwards. Close Steam now?')):
        return
    closed = False

    def say(closing=False):
        lines = result(configs, before)
        if problems:
            app.messagebox.showerror('Bloodborne', '\n\n'.join(lines + problems))
        elif lines and not closing:  # the launcher was closed: Steam's library with the game is the answer
            app.messagebox.showinfo('Bloodborne', '\n\n'.join(lines))

    def done():
        app.steam_adding = False
        closing = app.__dict__.pop('close_after_steam', False)  # the window was closed while it waited
        if closed:
            try:
                os.startfile('steam://open/games')
            except OSError:
                pass
        say(closing)
        if closing:
            app.close()

    def work():
        nonlocal closed, problems
        try:
            closed = running and close_steam(folder)
            if running and not closed:
                problems = [_('Steam did not close. Close it yourself and try again.')]
            else:
                problems = change(configs, wanted, make=True)[1]  # the files as Steam has left them
        except Exception as error:
            problems = [_('Could not add the game to Steam: {}').format(L.error_text(error))]
        finally:
            app.ui_calls.put(done)
    if needed:
        app.steam_adding = True
        threading.Thread(target=work, daemon=True).start()
    else:
        say()
