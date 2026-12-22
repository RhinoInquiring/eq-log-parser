"""Database tab: zone -> version (raid, dungeon crawl, instance, open world; difficulty) -> mobs + drops, encounters."""
import time
import tkinter as tk
from datetime import datetime
from tkinter import messagebox, simpledialog, ttk

import mobdb

REDRAW = 5   # s between redraws while you play, so rows do not jump around during a fight


def fill(tv, rows):
    """Replace a tree's rows, keeping what was open, selected and scrolled to. rows: (iid, parent, text, values, tag)."""
    old = set()
    todo = list(tv.get_children())
    while todo:
        i = todo.pop()
        kids = tv.get_children(i)
        todo += kids
        if kids and tv.item(i, 'open'):
            old.add(i)
    sel, top = tv.selection(), tv.yview()[0]
    tv.delete(*tv.get_children())
    for iid, parent, text, values, tag in rows:
        tv.insert(parent, 'end', iid=iid, text=text, values=values, tags=(tag,), open=iid in old)
    keep = [i for i in sel if tv.exists(i)]
    if keep:
        tv.selection_set(keep)
    tv.yview_moveto(top)


def plus(lo, hi):
    return '' if not hi else f'+{lo}' if lo == hi else f'+{lo} to +{hi}'


class DatabaseTab:
    def __init__(self, parent, make_tree, lock):
        self.db, self.lock, self.make_tree = None, lock, make_tree
        self.zone = self.key = self.data = None
        self.stamp, self.drawn = None, 0
        self.ids = {}        # zone tree iid -> (base zone, version key or None)
        self.frame = ttk.Frame(parent)
        body = ttk.PanedWindow(self.frame, orient='horizontal')
        body.pack(fill='both', expand=True)
        fr, self.zones = make_tree(body, ('Visits', 'Kills'), (50, 55), ('Zones', 300))
        body.add(fr, weight=0)
        right = ttk.Frame(body, padding=(12, 6))
        body.add(right, weight=1)
        self.title = ttk.Label(right, style='Title.TLabel', text='Pick a zone')
        self.title.pack(anchor='w')
        self.sub = ttk.Label(right, style='Status.TLabel',
                             text='Every kill, loot and /con in your log, by zone and version. It fills itself as you play.')
        self.sub.pack(anchor='w', pady=(0, 8))
        nb = ttk.Notebook(right)
        nb.pack(fill='both', expand=True)

        def tree(parent, *args):
            fr, tv = make_tree(parent, *args)
            tv.tag_configure('named', foreground='#e0a84e')
            return fr, tv

        def page(text, *args):
            fr, tv = tree(nb, *args)
            nb.add(fr, text=text)
            return tv
        pair = ttk.PanedWindow(nb, orient='horizontal')   # mobs | what the picked one dropped
        nb.add(pair, text='Mobs & items')
        fr, self.mobs = tree(pair, ('Type', 'Level', 'Kills', 'Spawns'), (60, 55, 45, 160), ('Mob', 200))
        pair.add(fr, weight=1)
        fr, self.items = tree(pair, ('Upgrade', 'Looted', 'Per kill'), (80, 55, 60), ('Items dropped', 180))
        pair.add(fr, weight=1)
        self.encs = page('Encounters', ('Clears', 'Looted', 'Upgrade'), (80, 110, 100), ('Encounter', 420))
        self.visits = page('Visits', ('Version', 'Length', 'Kills', 'Looted', 'Counted as'), (230, 70, 60, 60, 140),
                           ('Entered', 180))
        self.zones.bind('<<TreeviewSelect>>', lambda e: self.pick())
        self.mobs.bind('<<TreeviewSelect>>', lambda e: self.show_items())
        self.mobs.bind('<Button-3>', self.mob_menu)
        self.encs.bind('<Button-3>', self.enc_menu)
        self.visits.bind('<Button-3>', self.visit_menu)
        ttk.Label(right, style='Status.TLabel', text='Right-click a mob, encounter or visit to correct it. '
                  'Only your own loot is in the log, so group drop rates read low.').pack(anchor='w', pady=(4, 0))

    # ---- drawing ----
    def update(self, db, stamp):
        """Called every tick; redraws when something was added and the tab is on screen."""
        if db is None or not self.frame.winfo_ismapped() or (db, stamp) == self.stamp:
            return
        if self.stamp and self.stamp[0] is db and time.time() - self.drawn < REDRAW:
            return
        self.db, self.stamp, self.drawn = db, (db, stamp), time.time()
        self.redraw()

    def redraw(self):
        with self.lock:
            zones = mobdb.zones(self.db)
        rows, self.ids = [], {}
        total = lambda vs, i: sum(n[i] for n in vs.values())

        def add(parent, zone, key, text, n, tag=''):
            iid = f'{zone}|{key}'
            self.ids[iid] = (zone, key)
            rows.append((iid, parent, text, n, tag))
            return iid
        for zone, vs in sorted(zones.items(), key=lambda z: z[0].removeprefix('The ').lower()):
            top = add('', zone, None, zone, (total(vs, 0), total(vs, 1)), 'visit')
            groups = {}
            for key, n in vs.items():
                groups.setdefault(key[:2], {})[key] = n
            order = list(mobdb.MODES)
            for (mode, size), g in sorted(groups.items(), key=lambda x: (order.index(x[0][0]), x[0][1])):
                parent = top
                if len(g) > 1:   # one row for all its difficulties: the same mobs spawn at each
                    parent = add(top, zone, (mode, size, None), mobdb.version_name((mode, size, None)), (total(g, 0), total(g, 1)))
                for key in sorted(g, key=lambda k: k[2]):
                    add(parent, zone, key, mobdb.version_name(key), g[key])
        fill(self.zones, rows)
        self.show()

    def pick(self):
        sel = self.zones.selection()
        if sel and self.ids.get(sel[0]) not in (None, (self.zone, self.key)):
            self.zone, self.key = self.ids[sel[0]]
            self.show()

    def show(self):
        if not self.zone or self.db is None:
            return
        with self.lock:
            d = self.data = mobdb.view(self.db, self.zone, self.key)
        self.title.config(text=self.zone)
        items = {x[0] for rows in (*(m['drops'] for m in d['mobs']), *d['chests'].values()) for x in rows}
        killed = [m for m in d['mobs'] if m['kills']]
        self.sub.config(text=f'{mobdb.version_name(self.key) if self.key else "Every version"}  ·  '
                             f'{sum(bool(v.kills) for v in d["visits"])} visits with kills  ·  {len(killed)} kinds of mob, '
                             f'{sum(m["named"] for m in killed)} named  ·  {len(items)} items')
        rows = []
        for src in d['chests']:   # loot no mob can be named for
            rows.append(('c' + src, '', src, ('',) * 4, 'target'))
        for m in d['mobs']:
            if not m['kills'] and not m['drops']:
                if not any(r[0] == 'seen' for r in rows):
                    rows.append(('seen', '', 'Seen, not killed', ('',) * 4, 'target'))
                parent = 'seen'
            else:
                parent = ''
            rows.append(('m' + m['name'].lower(), parent, m['name'], (
                'Named' if m['named'] else '', m['level'], m['kills'] or '', m['spawn']), 'named' if m['named'] else ''))
        rows.sort(key=lambda r: r[0][0] == 'c')   # chests last
        fill(self.mobs, rows)
        if not self.mobs.selection() and rows:
            self.mobs.selection_set(rows[0][0])
        self.show_items()
        rows = []
        for e in d['encounters']:
            iid = 'e' + '|'.join(sorted(e['keys']))
            rows.append((iid, '', e['name'], (e['clears'], '', ''), 'named'))
            if e['name'] != ' + '.join(e['bosses']):
                rows.append((iid + '|b', iid, ' + '.join(e['bosses']), ('', '', ''), 'target'))
            for name, times, qty, lo, hi in e['loot']:
                rows.append((f'{iid}|i{name}', iid, name, ('', f'{times} of {e["clears"]} clears', plus(lo, hi)), 'target'))
        fill(self.encs, rows)
        fill(self.visits, [(f'v{v.id}', '', datetime.fromtimestamp(v.start).strftime('%Y-%m-%d  %H:%M'), (
            mobdb.version_name(v.key), f'{int(v.end - v.start) // 60} min', len(v.kills), len(v.loot),
            'tagged by you' if v.tag else ''), '') for v in reversed(d['visits'])])

    def show_items(self):
        """The drops of the mob (or chest) picked on the left."""
        iid = next(iter(self.mobs.selection()), '')
        m = next((m for m in self.data['mobs'] if 'm' + m['name'].lower() == iid), None)
        kills = m['kills'] if m else 0
        drops = m['drops'] if m else self.data['chests'].get(iid[1:], [])
        self.items.heading('#0', text=f'Items dropped by {self.mobs.item(iid, "text")}' if iid else 'Items dropped')
        fill(self.items, [(name, '', name, (plus(lo, hi), times, f'{100 * times / kills:.0f}%' if kills else ''), '')
                          for name, times, qty, lo, hi in drops]
             or [('none', '', 'Nothing looted by you yet', ('',) * 3, 'target')])

    # ---- corrections ----
    def _menu(self, tv, e, build):
        iid = tv.identify_row(e.y)
        if not iid:
            return
        tv.selection_set(iid)
        menu = tk.Menu(tv, tearoff=0)
        build(iid, menu)
        if menu.index('end') is not None:
            menu.tk_popup(e.x_root, e.y_root)

    def _change(self, fn, *args):
        with self.lock:
            fn(self.db, *args)
        self.redraw()

    def mob_menu(self, e):
        def build(iid, menu):
            m = next((m for m in self.data['mobs'] if 'm' + m['name'].lower() == iid), None)
            if m:
                menu.add_command(label='Mark as not named' if m['named'] else 'Mark as named',
                                 command=lambda: self._change(mobdb.label_mob, m['name'], not m['named']))
        self._menu(self.mobs, e, build)

    def visit_menu(self, e):
        def build(iid, menu):
            for mode, text in mobdb.MODES.items():
                menu.add_command(label=f'This was: {text}' + (' (not finished)' if mode == 'crawl' else ''),
                                 command=lambda mode=mode: self._change(mobdb.tag_visit, int(iid[1:]), mode))
            menu.add_separator()
            menu.add_command(label='Detect it from the log', command=lambda: self._change(mobdb.tag_visit, int(iid[1:]), None))
        self._menu(self.visits, e, build)

    def enc_menu(self, e):
        def build(iid, menu):
            enc = next((x for x in self.data['encounters'] if iid == 'e' + '|'.join(sorted(x['keys']))), None)
            if enc:
                menu.add_command(label='Rename…', command=lambda: self.rename(enc))
                menu.add_command(label='Change bosses…', command=lambda: self.rebosses(enc))
        self._menu(self.encs, e, build)

    def rename(self, enc):
        name = simpledialog.askstring('Rename encounter', 'Name (empty = the names of its bosses):', parent=self.frame,
                                      initialvalue=enc['name'])
        if name is not None:
            self._change(mobdb.edit_encounter, self.zone, enc['keys'], name.strip(), enc['bosses'])

    def rebosses(self, enc):
        text = simpledialog.askstring('Change bosses', 'Bosses in this encounter, with a comma between each.\n'
                                      'Encounters with the same bosses become one.', parent=self.frame,
                                      initialvalue=', '.join(enc['bosses']))
        if text is None:
            return
        bosses = [b.strip() for b in text.split(',') if b.strip()]
        if not bosses:
            messagebox.showinfo('Change bosses', 'Enter at least one boss.', parent=self.frame)
            return
        auto = enc['name'] == ' + '.join(enc['bosses'])
        self._change(mobdb.edit_encounter, self.zone, enc['keys'], '' if auto else enc['name'], bosses)
