"""Keeps the big bank window (one_bank.py) fitted to your bank bags: refits it on every /outputfile inventory, and puts
it back when the game launcher has undone it (it restores the files of default and default_modern when it starts).

one_bank.py started as the script of https://github.com/RhinoInquiring/eq-legends-big-bank. This copy is newer: it also sizes
the window by resolution and survives the launcher, so do not overwrite it with the one from there.
"""
import threading
import time
from pathlib import Path

import one_bank
from applog import log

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


def install(game, px='auto'):
    """Put the big bank into the stock skins; each original stays beside it as EQUI_BankWnd.xml.stock."""
    fit(game, px, installed=one_bank.SKINS, bags='joined')


def restore(game):
    for skin in installed(game):
        one_bank.remove(Path(game) / 'uifiles', skin)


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
        w.halt()
        inv.write_text(bank(30))
        time.sleep(1.5)
        assert slots() == 20 and w.note == ''   # off: nothing changes
        window.write_text(stock)   # undone while off, then restored by hand
        restore(game)
        assert window.read_text() == stock and not installed(game)
        assert not (game / 'uifiles/default_light' / one_bank.FILE).exists()
    print('ok')
