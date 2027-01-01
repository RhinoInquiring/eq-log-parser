"""Keeps the big bank window (one_bank.py) fitted to your bank bags: refits it on every /outputfile inventory, and puts
it back when the game launcher has undone it (it restores the files of default and default_modern when it starts).

one_bank.py started as the script of https://github.com/RhinoInquiring/eq-legends-big-bank. This copy is newer: it also sizes
the window by resolution and survives the launcher, so do not overwrite it with the one from there.
"""
import re
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import ttk

import one_bank
from applog import log
from helpdoc import open_help

PROBLEMS = (ValueError, OSError, AssertionError)   # what one_bank raises when it leaves the old window in place

LOCK = threading.Lock()   # the watcher and the size menu write the same files


def usable(game):
    return (Path(game) / 'uifiles').is_dir()


def size(game):
    """Slot size of the big bank that is installed, 'auto' if there is none yet."""
    uifiles = Path(game) / 'uifiles'
    return next((one_bank.size_of(one_bank.current(uifiles, s)) for s in installed(game)), None) or 'auto'


def installed(game):
    return [s for s in one_bank.SKINS if one_bank.used(Path(game) / 'uifiles', s)]


def fit(game, px, **options):
    """Fit the big bank to the newest inventory export; px: 30, 40 or 'auto' (by the game's resolution)."""
    inv = one_bank.newest(Path(game))
    if not inv:
        raise ValueError('Type /outputfile inventory in game first, so that your bank bags are known.')
    with LOCK:
        one_bank.make(Path(game), inv, None, px, **options)


def look(game):
    """What a refit depends on: the newest inventory export and the windows the launcher has undone."""
    inv = one_bank.newest(game)
    if not inv:
        return None
    windows = [game / 'uifiles' / s / one_bank.FILE for s in installed(game)]
    undone = [w for w in windows if not one_bank.ours(w)]
    return [(p, p.stat().st_mtime_ns, p.stat().st_size) if p.is_file() else p for p in (inv, *undone)]


def install(game, px='auto', skins=one_bank.SKINS):
    """Put the big bank into these skins; each original stays beside it as EQUI_BankWnd.xml.stock."""
    fit(game, px, installed=skins, bags=None if installed(game) else 'joined')   # None: the layout it has now


def restore(game, skins=one_bank.SKINS):
    with LOCK:
        for skin in installed(game):
            if skin in skins:
                one_bank.remove(Path(game) / 'uifiles', skin)


def choose(game, px, skins):
    """Have the big bank in exactly these skins, and the original bank window in the others."""
    if new := [s for s in skins if s not in installed(game)]:   # first: if this fails, nothing has changed
        install(game, px, new)
    restore(game, [s for s in one_bank.SKINS if s not in skins])


def last_skin(game, char):
    """The skin this character (name_server) last saved, or None."""
    files = sorted(Path(game).glob(f'UI_{char}*.ini'), key=lambda p: p.stat().st_mtime, reverse=True)
    m = files and re.search(r'^UISkin=(\S+)', files[0].read_text('utf-8', 'replace'), re.M | re.I)
    return m[1].lower() if m else None


class BankWindow:
    """Pick the skins that get the big bank window."""

    def __init__(self, app, char, copy):
        """char: name_server; copy(command, button) puts it on the clipboard."""
        self.app = app
        self.top = t = tk.Toplevel(app.root, bg='#1b1d23')
        t.title('Big bank window')
        t.resizable(False, False)
        b = ttk.Frame(t, padding=16)
        b.pack()
        ttk.Label(b, text='All your bank bags in one window. Tick the themes you want it in.\n'
                  'Untick one to put its original bank window back.', justify='left').pack(anchor='w')
        grid = ttk.Frame(b)
        grid.pack(fill='x', pady=12)
        grid.columnconfigure(1, weight=1)
        have, mine = installed(app.game_dir), last_skin(app.game_dir, char)
        self.picked, self.rows = {}, {}
        self.all = tk.BooleanVar()
        ttk.Checkbutton(grid, text='All themes', variable=self.all, command=self.pick_all).grid(row=0, column=0, sticky='w', pady=(0, 6))
        for i, skin in enumerate(one_bank.SKINS, 1):
            v = self.picked[skin] = tk.BooleanVar(value=skin in have or not have and skin == mine)
            ttk.Checkbutton(grid, text=skin + ('  (you used this one last)' if skin == mine else ''), variable=v,
                            command=self.count).grid(row=i, column=0, sticky='w', padx=(18, 0), pady=2)
            state = ttk.Label(grid, foreground='#7fc98f')
            state.grid(row=i, column=1, sticky='w', padx=14)
            button = ttk.Button(grid, text=f'Copy /loadskin {skin} 1')
            button.config(command=lambda c=f'/loadskin {skin} 1', b=button: copy(c, b))
            button.grid(row=i, column=2, sticky='ew', pady=2)
            self.rows[skin] = state
        self.hint = ttk.Label(b, foreground='#8a909c', wraplength=460, justify='left')
        self.hint.pack(anchor='w')
        row = ttk.Frame(b)
        row.pack(anchor='w', pady=(12, 0))
        ttk.Button(row, text='Apply', command=self.apply).pack(side='left')
        ttk.Button(row, text='Close', command=t.destroy).pack(side='left', padx=6)
        ttk.Button(row, text='Help', command=lambda: open_help('tools.html#bank')).pack(side='left', padx=(0, 6))
        if not one_bank.newest(Path(app.game_dir)):
            cmd = ttk.Button(row, text='Copy /outputfile inventory')
            cmd.config(command=lambda: copy('/outputfile inventory', cmd))
            cmd.pack(side='left')
            self.hint.config(text='First type /outputfile inventory in game: the window is built for the bags you have.')
        self.count()
        self.show()

    def pick_all(self):
        for v in self.picked.values():
            v.set(self.all.get())

    def count(self):
        self.all.set(all(v.get() for v in self.picked.values()))

    def show(self):
        have = installed(self.app.game_dir)
        for skin, state in self.rows.items():
            state.config(text='installed' if skin in have else '')

    def apply(self):
        game, skins = self.app.game_dir, [s for s, v in self.picked.items() if v.get()]
        before = installed(game)
        try:
            choose(game, self.app.bank_px(), skins)
        except PROBLEMS as e:
            log.warning('Big bank not changed: %s', e)
            text = f'Not done. {e}'
        else:
            if bool(skins) != bool(before):
                self.app.set_bank(bool(skins))
            text = ('No change.' if skins == before else 'Done. In game, load your theme again with its command above.' if skins else
                    'Done. The original bank window is back: load your theme again in game.')
            if skins and skins != before:
                text += '\nAfter changing a bank bag, type /outputfile inventory, wait a few seconds, then load the theme again.'
        self.hint.config(text=text)
        self.show()


class Watch:
    """A thread of its own: the hotkey waits 4 s for the new window, and the dashboard's tick can be slower than that."""

    def __init__(self):
        self.stop, self.note, self.px = None, '', 'auto'   # note: for the status bar

    def start(self, game):
        self.halt()
        self.stop = threading.Event()
        threading.Thread(target=self.run, args=(Path(game), self.stop), name='bank', daemon=True).start()

    def halt(self):
        if self.stop:
            self.stop.set()
        self.stop, self.note = None, ''

    def run(self, game, stop):
        built = last = None
        while not stop.wait(0.5):
            try:
                now = look(game)
            except OSError:   # the game is replacing a file
                continue
            if now and now == last and now != built:   # two equal looks in a row: the game or its launcher has finished writing
                built = now
                if not installed(game):
                    note = 'big bank not installed'
                else:
                    try:
                        fit(game, self.px)
                        note = f'bank fitted {time.strftime("%H:%M")}'
                        log.info('Bank window fitted to %s', now[0][0].name)
                        built = now[:1]   # nothing undone any more
                    except PROBLEMS:
                        note = 'bank not fitted'
                        log.exception('Bank window not refitted, the previous one stays')
                if not stop.is_set():
                    self.note = note
            last = now


if __name__ == '__main__':
    import tempfile
    piece = '<{t} item="{n}">\n<Location>\n<X>0</X>\n<Y>0</Y>\n</Location>\n<Size>\n<CX>1</CX>\n<CY>1</CY>\n</Size>\n{e}</{t}>\n'
    stock = '<XML>\n' + ''.join(
        piece.format(t='InvSlot', n=n, e=f'<EQType>inventory/Bank {n[11:]}</EQType>\n') if n.startswith('BW_BankSlot') else
        piece.format(t='Button', n=n, e='') for n in one_bank.PANEL) + (
        '\t<Screen item="BankWnd">\n<Size>\n<CX>9</CX>\n<CY>9</CY>\n</Size>\n<Style_Sizable>false</Style_Sizable>\n'
        + ''.join(f'<Pieces>{n}</Pieces>\n' for n in one_bank.PANEL) + '\t</Screen>\n</XML>\n')

    def bank(slots):
        return f'Bank1\tBag\t5\t1\t{slots}\n' + ''.join(f'Bank1-Slot{i}\tEmpty\t0\t0\t0\n' for i in range(1, slots + 1))

    def until(done):
        end = time.time() + 5
        while not done():
            assert time.time() < end, 'the watcher did not react'
            time.sleep(0.05)

    with tempfile.TemporaryDirectory() as d:
        game, inv = Path(d), Path(d) / 'Hero_x-Inventory.txt'
        for skin in one_bank.SKINS:
            (game / 'uifiles' / skin).mkdir(parents=True)
        for skin in ('default', 'default_modern'):   # default_light has no bank window of its own
            (game / 'uifiles' / skin / one_bank.FILE).write_text(stock)
        window = game / 'uifiles/default' / one_bank.FILE
        slots = lambda: window.read_text().count('<InvSlot item="OB_')
        try:
            install(game)
            raise SystemExit('installed without an inventory export')
        except ValueError:
            assert not installed(game)
        inv.write_text(bank(8))
        install(game)
        assert installed(game) == one_bank.SKINS and slots() == 8 and one_bank.JOINED in window.read_text()
        w = Watch()
        w.start(game)
        until(lambda: w.note)
        inv.write_text(bank(20))
        until(lambda: slots() == 20)
        until(lambda: one_bank.size_of(window))
        window.write_text(stock)   # the launcher undoes it
        until(lambda: one_bank.ours(window))
        assert slots() == 20 and one_bank.JOINED in window.read_text()
        px = lambda: one_bank.size_of(window)
        assert px() == 30 and size(game) == 30   # no eqclient.ini: small screen assumed
        (game / 'eqclient.ini').write_text('[VideoMode]\nWidth=3440\nHeight=1440\nWindowedWidth=1024\nWindowedHeight=768\nFullscreen=1\n')
        fit(game, 'auto')
        assert px() == 40
        fit(game, 30)
        assert px() == 30
        choose(game, 30, ['default_light'])   # the others get their original back
        assert installed(game) == ['default_light'] and window.read_text() == stock
        choose(game, 30, ['default', 'default_light'])
        assert installed(game) == ['default', 'default_light'] and one_bank.JOINED in window.read_text()
        assert last_skin(game, 'Hero_x') is None
        (game / 'UI_Hero_x_LO1.ini').write_text('[Main]\nUISkin=Default_Modern\n')
        assert last_skin(game, 'Hero_x') == 'default_modern'
        w.halt()
        inv.write_text(bank(30))
        time.sleep(1.5)
        assert slots() == 20 and w.note == ''   # off: nothing changes
        window.write_text(stock)   # undone while off, then restored by hand
        restore(game)
        assert window.read_text() == stock and not installed(game)
        assert not (game / 'uifiles/default_light' / one_bank.FILE).exists()
    print('ok')
