# SPDX-License-Identifier: GPL-2.0-or-later
"""A small window of the launcher's own that asks something: dark, in the middle of the launcher, on the monitor it is on."""
import tkinter as tk

import bbport_theme as theme
from bbport_fsr41_ui import popup_titlebar


def window(app):
    """(the window, not shown yet, and the frame for what goes into it)."""
    win = tk.Toplevel(app.root)
    win.withdraw()
    win.title('Bloodborne')
    win.configure(bg=theme.BG)
    win.transient(app.root)
    popup_titlebar(win)  # black, as the launcher's other windows
    win.resizable(False, False)
    body = tk.Frame(win, bg=theme.BG, padx=app.px(28), pady=app.px(22))
    body.pack(fill='both', expand=True)
    return win, body


def ask(app, win, focus, back, enter=lambda: None):
    """Shows `win`, with the keyboard on its widget `focus`, and waits until it is closed. Escape and its X are `back`.
    Neither that key nor Enter goes on to the setup guide behind it, whose pages turn with them (bind_all)."""
    def key(does):
        return lambda _e: (does(), 'break')[1]
    win.protocol('WM_DELETE_WINDOW', back)
    win.bind('<Escape>', key(back))
    win.bind('<Return>', key(enter))
    win.update_idletasks()
    root = app.root
    x = root.winfo_rootx() + (root.winfo_width() - win.winfo_reqwidth()) // 2
    y = root.winfo_rooty() + max(0, (root.winfo_height() - win.winfo_reqheight()) // 2)
    win.geometry(f'+{x}+{y}')
    win.deiconify()
    focus.focus_set()
    win.grab_set()
    root.wait_window(win)
