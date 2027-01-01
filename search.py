"""The EQL Lookup search overlay: type a name over the game, click what it finds to open its page."""
import ctypes
import tkinter as tk
from tkinter import ttk
from urllib.parse import quote_plus

from helpdoc import open_help
from lookup import data, find, open_url
from overlay import ACCENT, BOLD, DIM, F, HEAD, HEAD_BG, LINE, PAD, SMALL, Overlay


class SearchOverlay(Overlay):
    """A search box for EQL Lookup with what it finds below; a click opens the page in your browser."""
    KEY = 'search_overlay'
    LIMIT = 8   # rows of a kind; the line under them opens the site's own search
    NAMES = {'zone': 'Zones', 'item': 'Items', 'npc': 'NPCs', 'quest': 'Quests', 'spell': 'Spells', 'faction': 'Factions'}

    def __init__(self, root, on_close):
        self.game = self._later = None   # the window to give the keyboard back to
        self.loaded, self.note = bool(data()), ''
        super().__init__(root, '', on_close)
        if 'geometry' not in self.cfg:
            self.top.geometry('400x440+80+80')
        self.text = tk.StringVar()
        self.box = ttk.Entry(self.top, textvariable=self.text, font=(F, 10))
        self.box.place(x=PAD, y=HEAD + 4, relwidth=1, width=-2 * PAD, height=26)
        self.found = tv = ttk.Treeview(self.top, columns=('info',), show='tree', selectmode='browse')
        tv.column('#0', width=190)
        tv.column('info', width=130)
        tv.tag_configure('kind', foreground=ACCENT, font=BOLD)
        tv.tag_configure('more', foreground=DIM)
        tv.place(x=PAD, y=HEAD + 34, relwidth=1, width=-2 * PAD, relheight=1, height=-(HEAD + 34 + LINE))
        self.text.trace_add('write', lambda *a: self._typed())
        self.box.bind('<Return>', lambda e: self.open(next((i for i in tv.get_children() if i[0] == '/'), None)))
        self.top.bind('<Escape>', lambda e: self.leave())
        self.top.bind('<Enter>', lambda e: self._remember())
        self.box.bind('<Button-1>', lambda e: self.box.focus_force())   # a window without a title bar does not get the keyboard by itself
        tv.bind('<ButtonRelease-1>', lambda e: self.open(tv.identify_row(e.y)))
        tv.bind('<Motion>', lambda e: tv.config(cursor='hand2' if tv.identify_row(e.y)[:1] == '/' else ''))

    def _load(self, cfg):
        self.alpha, self.auto = cfg.get('alpha', 0.95), False

    def _state(self):
        return {}

    def _remember(self):
        """The mouse comes in, before a click takes the keyboard: which window has it?"""
        u32 = ctypes.windll.user32
        u32.GetForegroundWindow.restype = ctypes.c_void_p
        if not self.top.focus_get():
            self.game = u32.GetForegroundWindow()

    def leave(self):
        """Esc: the keyboard goes back to the game."""
        if self.game:
            ctypes.windll.user32.SetForegroundWindow(ctypes.c_void_p(self.game))

    def update(self, _=None):
        self.top.attributes('-topmost', True)
        if bool(data()) != self.loaded:
            self.loaded = bool(data())
            self.search()

    def _typed(self):
        if self._later:
            self.top.after_cancel(self._later)
        self._later = self.top.after(200, self.search)

    def search(self):
        self._later = None
        words, tv = self.text.get().strip(), self.found
        rows, close = find(words, data().everything) if words else ([], False)
        kinds = {}
        for r in rows:   # the kind of the best match first
            kinds.setdefault(r['kind'], []).append(r)
        tv.delete(*tv.get_children())
        for kind, of in kinds.items():
            tv.insert('', 'end', iid=f'kind {kind}', text=f'{self.NAMES[kind]}  {len(of):,}', tags=('kind',))
            for r in of[:self.LIMIT]:
                tv.insert('', 'end', iid=r['address'], text=r['name'], values=(r['info'],))
            if len(of) > self.LIMIT:
                tv.insert('', 'end', iid=f'/search?q={quote_plus(words)}#{kind}', text=f'{len(of) - self.LIMIT:,} more on EQL Lookup', tags=('more',))
        self.note = '' if not words else 'EQL Lookup does not answer, trying again every minute' if not self.loaded else (
            'Nothing found' if not rows else 'Spelled nearly like that' if close else '')
        self.redraw()

    def open(self, path):
        if path and path[0] == '/':
            open_url(path.split('#')[0])

    def redraw(self):
        c, w, h = self.c, self.c.winfo_width(), self.c.winfo_height()
        c.delete('all')
        c.create_rectangle(0, 0, w, HEAD, fill=HEAD_BG, outline='')
        c.create_text(PAD, HEAD / 2, anchor='w', text='EQL Lookup', fill=ACCENT, font=BOLD)
        c.create_text(PAD, h - LINE / 2, anchor='w', text=self.note or 'Click opens the page  ·  Esc: back to the game', fill=DIM, font=SMALL)
        for k in (4, 8, 12):   # resize grip
            c.create_line(w - k, h - 1, w - 1, h - k, fill=DIM)

    def _drag(self, e):
        super()._drag(e)
        if self._resize:   # room for the box and a few rows
            x0, y0, _, _, w, h = self._start
            self.top.geometry(f'{max(220, w + e.x_root - x0)}x{max(160, h + e.y_root - y0)}')

    def _menu(self, e):
        m = tk.Menu(self.top, tearoff=0)
        for a in (1.0, 0.95, 0.85, 0.7, 0.55):
            m.add_command(label=f'Opacity {a:.0%}' + ('  ✓' if a == self.alpha else ''), command=lambda a=a: self._set(alpha=a))
        m.add_separator()
        m.add_command(label='Help', command=lambda: open_help('overlays.html#search'))
        m.add_command(label='Close search', command=self.close)
        m.tk_popup(e.x_root, e.y_root)


if __name__ == '__main__':
    import lookup
    import overlay
    opened = []
    open_url = opened.append
    overlay.load_cfg, overlay.save_cfg = dict, lambda cfg: None
    root = tk.Tk()
    root.withdraw()
    ov = SearchOverlay(root, lambda: None)
    shown = lambda: [ov.found.item(i, 'text') for i in ov.found.get_children()]

    def look(text):
        ov.text.set(text)
        ov.search()
        return shown()
    assert look('slave') == [] and 'does not answer' in ov.note
    lookup.sample()
    ov.update()   # the site answered: what you typed is looked up now
    assert 'Slave Keys' in shown() and ov.note == ''
    assert look('ghoulbane')[:2] == ['Items  1', 'Ghoulbane']
    ov.box.event_generate('<Return>')
    ov.open('/quest/slave-keys')
    ov.open('/search?q=bone#item')
    ov.open('kind item')   # a heading is no page
    ov.open('')
    assert opened[-2:] == ['/quest/slave-keys', '/search?q=bone'], opened
    assert 'Slave Keys' in look('slvae kesy') and ov.note == 'Spelled nearly like that'
    assert look('zzzzzz') == [] and ov.note == 'Nothing found' and look('  ') == [] and ov.note == ''
    assert any('more on EQL Lookup' in x for x in look('a')) and len(shown()) <= 6 * (ov.LIMIT + 2)
    ov.close()
    print('ok')
