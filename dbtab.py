"""NPC tab (under Database): zone -> version (raid, dungeon crawl, instance, open world; difficulty) -> mobs + drops, encounters."""
import re
import time
import tkinter as tk
import webbrowser
from datetime import datetime
from tkinter import messagebox, simpledialog, ttk
from urllib.parse import quote_plus

import mobdb
from lookup import open_page

# by name: these number items their own way, not by the game's item ids as Lucy does
SITES = {'EQ Legends wiki': 'https://eqlwiki.com/index.php?search=', 'Allakhazam': 'https://everquest.allakhazam.com/db/search?q='}
LUCY = 'https://lucy.allakhazam.com/item.html?id='
LEGENDS_IDS = 150000   # ids from here up look like items made for Legends, which Lucy (original EverQuest) lacks
REDRAW = 5   # s between redraws while you play, so rows do not jump around during a fight


def fill(tv, rows, icon=None):
    """Replace a tree's rows, keeping what was open, selected and scrolled to. rows: (iid, parent, text, values, tag);
    icon(text) -> image for rows tagged 'item'."""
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
        img = icon(text) if icon and tag == 'item' else ''
        tv.insert(parent, 'end', iid=iid, text=f' {text}' if img else text, image=img, values=values, tags=(tag,),
                  open=iid in old)
    keep = [i for i in sel if tv.exists(i)]
    if keep:
        tv.selection_set(keep)
    tv.yview_moveto(top)


def lookup_url(site, name):
    """Search address for an item or mob; a mob's leading a / an is left out."""
    return SITES[site] + quote_plus(re.sub(r'^an? ', '', name))


def hp_text(s):
    """'~1,780', or '1,050–4,300' when the kills differ a lot (mob levels, difficulties)."""
    if not s:
        return ''
    if s['high'] - s['low'] > 0.25 * s['hp']:
        return f'{s["low"]:,}–{s["high"]:,}'
    return f'~{s["hp"]:,}'


def stat_tiles(s):
    """[(label, value, note)] above a mob's drops."""
    n = s['kills']
    dps = '< 1' if 0 < s['dps'] < 1 else f'{s["dps"]:,.0f}'
    return [('HP', f'~{s["hp"]:,}', f'{s["low"]:,} to {s["high"]:,}' if s['high'] > s['low'] else f'from {n} kill{"s" * (n != 1)}'),
            ('TIME TO KILL', f'{s["secs"] // 60}:{s["secs"] % 60:02d}', f'over {n} kill{"s" * (n != 1)}'),
            ('ITS DAMAGE', dps, 'per second'),
            ('ITS MELEE HITS', f'{s["avg"]:,.0f}' if s['top'] else '-', f'average, {s["top"]:,} at most' if s['top'] else 'none seen')]


def resist_rows(rows):
    """mobdb.resists() of one mob -> [(spell, (type, resisted))]."""
    return [(s, (school.title(), f'{100 * n / tries:.0f}% of {tries:,}' if tries else f'{n:,}x')) for s, school, n, tries in rows]


def plus(lo, hi):
    return '' if not hi else f'+{lo}' if lo == hi else f'+{lo} to +{hi}'


CUES = {'attack': 'When it attacks', 'fight': 'During a fight', 'death': 'When it dies', '': 'Not known what set it off'}


def talk_rows(talk, zone=None, find=''):
    """The speakers of mobdb.speech() in a zone (None = anywhere) with the searched text in their name, a line or its cue."""
    find = find.strip().lower()
    return sorted((p for p in talk.values() if (zone is None or zone in p['zones']) and (
        find in p['name'].lower() or any(find in x.lower() for ln in p['lines'] for x in (ln['text'], *ln['cues'])))),
        key=lambda p: (all(ln['how'] not in ('said', 'gave') for ln in p['lines']), p['name'].lower().removeprefix('a ').removeprefix('an ')))


class TalkPage:
    """What NPCs said, and what set it off: speakers on the left, the picked one's lines on the right."""

    def __init__(self, nb, make_tree, copy):
        self.copy, self.talk, self.zone, self.shown, self.buttons = copy, {}, None, None, []
        self.page = f = ttk.Frame(nb, padding=(0, 8, 0, 0))
        nb.add(f, text='What they say')
        bar = ttk.Frame(f)
        bar.pack(fill='x', pady=(0, 8))
        ttk.Label(bar, text='Search').pack(side='left', padx=(0, 6))
        self.text, self.all = tk.StringVar(), tk.BooleanVar()
        ttk.Entry(bar, textvariable=self.text, width=28).pack(side='left')
        self.text.trace_add('write', lambda *_: self.fill())
        ttk.Checkbutton(bar, text='Every zone', variable=self.all, command=self.fill).pack(side='left', padx=(12, 0))
        self.count = ttk.Label(bar, style='Status.TLabel')
        self.count.pack(side='right')
        pair = ttk.PanedWindow(f, orient='horizontal')
        pair.pack(fill='both', expand=True)
        fr, self.who = make_tree(pair, ('Lines', 'Heard'), (50, 55), ('Who', 200))
        pair.add(fr, weight=1)
        self.who.tag_configure('answers', foreground='#7fb2ff')
        self.who.bind('<<TreeviewSelect>>', lambda e: self.show())
        side = ttk.Frame(pair, padding=(14, 0, 0, 0))
        pair.add(side, weight=2)
        self.title = ttk.Label(side, style='Title.TLabel')
        self.title.pack(anchor='w')
        self.sub = ttk.Label(side, style='Status.TLabel')
        self.sub.pack(anchor='w', pady=(2, 8))
        box = ttk.Frame(side)
        box.pack(fill='both', expand=True)
        self.t = t = tk.Text(box, wrap='word', bg='#23262e', fg='#d7dae0', relief='flat', borderwidth=0, highlightthickness=0, width=40, height=10,
                             font=('Segoe UI', 10), padx=14, pady=8, cursor='arrow', state='disabled')
        sb = ttk.Scrollbar(box, orient='vertical', command=t.yview)
        t.configure(yscrollcommand=sb.set)
        sb.pack(side='right', fill='y')
        t.pack(side='left', fill='both', expand=True)
        t.tag_configure('cue', foreground='#e0a84e', spacing1=14, spacing3=4)
        t.tag_configure('text', lmargin1=16, lmargin2=16, spacing1=4, spacing2=3)
        t.tag_configure('dim', foreground='#8a909c')
        t.tag_configure('hit', background='#4a4326')

    def update(self, talk, zone):
        self.talk, self.zone = talk, zone
        self.fill(True)

    def open(self, name):
        self.all.set(True)
        self.text.set('')
        iid = name.lower()
        if self.who.exists(iid):
            self.who.selection_set(iid)
            self.who.see(iid)

    def fill(self, again=False):
        rows = talk_rows(self.talk, None if self.all.get() else self.zone, self.text.get())
        fill(self.who, [(p['name'].lower(), '', p['name'][0].upper() + p['name'][1:], (len(p['lines']), f'{p["n"]:,}x'),
                         'answers' if any(ln['how'] in ('said', 'gave') for ln in p['lines']) else '') for p in rows])
        self.count.config(text=f'{len(rows)} speaker{"s" * (len(rows) != 1)}, {sum(len(p["lines"]) for p in rows)} different lines')
        if rows and not self.who.selection():
            self.who.selection_set(rows[0]['name'].lower())
        self.show(again)

    def show(self, again=False):
        p, find = self.talk.get(next(iter(self.who.selection()), None)), self.text.get().strip().lower()
        now = p and (p['name'], p['n'], find)
        if now == self.shown:
            return
        top = self.t.yview()[0] if again and self.shown and now and now[0] == self.shown[0] else 0
        self.shown, t = now, self.t
        self.title.config(text=p['name'][0].upper() + p['name'][1:] if p else '')
        self.sub.config(text=', '.join(sorted(p['zones'])) + '  ·  last heard ' + datetime.fromtimestamp(p['last']).strftime('%b %d %H:%M') if p else
                        'Nothing heard here yet. Tick Every zone, or hail someone in game.')
        t.configure(state='normal')
        t.delete('1.0', 'end')
        for b in self.buttons:
            b.destroy()
        self.buttons = []
        cue = None
        for ln in p['lines'] if p else ():
            head = ln['how'], ln['cues'][:3]
            if head != cue:
                cue = head
                if ln['how'] == 'said':
                    t.insert('end', 'You say  ', 'cue')
                    for i, c in enumerate(ln['cues'][:3]):
                        t.insert('end', ' or ' * bool(i), 'cue')
                        self._button(c, 'cue')
                    t.insert('end', '\n', 'cue')
                else:
                    t.insert('end', (f'You hand in {" or ".join(ln["cues"][:3])}' if ln['how'] == 'gave' else CUES[ln['how']]) + '\n', 'cue')
            for part in re.split(r'(\[[^\]]+\])', ln['text']):
                if part[:1] == '[':
                    self._button(part[1:-1], 'text')
                else:
                    t.insert('end', part, 'text')
            t.insert('end', f'   {ln["n"]:,}x\n' if ln['n'] > 1 else '\n', ('text', 'dim'))
        at = '1.0'
        while find and (at := t.search(find, at, 'end', nocase=True)):
            t.tag_add('hit', at, f'{at}+{len(find)}c')
            at = f'{at}+{len(find)}c'
        t.configure(state='disabled')
        t.yview_moveto(top)

    def _button(self, phrase, tag):
        """A button that copies the /say command for a phrase."""
        t = self.t
        b = ttk.Button(t, text=phrase if len(phrase) <= 60 else phrase[:57] + '...', style='Cell.TButton', takefocus=False, width=-1)
        b.configure(command=lambda: self.copy(f'/say {phrase}', b))
        b.bind('<MouseWheel>', lambda e: t.yview_scroll(-e.delta // 120 * 2, 'units'))
        t.window_create('end', window=b, align='center', padx=2)
        t.tag_add(tag, 'end-2c')
        self.buttons.append(b)


class DatabaseTab:
    def __init__(self, parent, make_tree, lock):
        self.db, self.lock, self.make_tree = None, lock, make_tree
        self.zone = self.key = self.data = None
        self.stamp, self.drawn = None, 0
        self.group = None    # (mode, size) button chosen, kept from zone to zone; None = every version
        self.versions = {}   # base zone -> {version key: [visits, kills]}
        self.buttons = None  # what the version buttons were drawn for
        self.icon = lambda item: ''   # these two are set by the app once the game's folder is known
        self.item_id = lambda item: None
        self.open_item = lambda item: None   # shows it in My items; set by the app
        self.copy, self.me = lambda cmd, button: None, ''   # puts a command on the clipboard; your character's name; set by the app
        self.frame = ttk.Frame(parent)
        body = ttk.PanedWindow(self.frame, orient='horizontal')
        body.pack(fill='both', expand=True)
        fr, self.zones = make_tree(body, ('Visits', 'Kills'), (50, 55), ('Zones', 230))
        body.add(fr, weight=0)
        right = ttk.Frame(body, padding=(12, 6))
        body.add(right, weight=1)
        head = ttk.Frame(right)   # zone name, then a button per version of it
        head.pack(fill='x')
        self.title = ttk.Label(head, style='Title.TLabel', text='Pick a zone')
        self.title.pack(side='left', padx=(0, 14))
        self.group_bar = ttk.Frame(head)
        self.group_bar.pack(side='left')
        self.tier_bar = ttk.Frame(right)   # difficulties, only shown when there is a choice
        self.group_var, self.tier_var = tk.StringVar(), tk.StringVar()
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
        fr, self.mobs = tree(pair, ('Type', 'Level', 'HP', 'Kills', 'Spawns'), (55, 50, 105, 40, 130), ('Mob', 190))
        pair.add(fr, weight=1)
        side = ttk.Frame(pair, padding=(14, 8, 2, 0))
        self.mob = ttk.Label(side, style='Title.TLabel')
        self.mob.pack(anchor='w')
        self.mob_sub = ttk.Label(side, style='Status.TLabel', justify='left')
        self.mob_sub.pack(fill='x', pady=(2, 10))
        self.tiles = ttk.Frame(side)   # HP, time to kill, damage, melee hits: two by two
        self.tiles.pack(fill='x', pady=(0, 6))
        self.tiles.columnconfigure((0, 1), weight=1, uniform='tile')
        self.tile_text = []
        for i in range(4):
            box = ttk.Frame(self.tiles, style='Tile.TFrame', padding=(12, 8))
            box.grid(row=i // 2, column=i % 2, sticky='nsew', padx=(0, 8) if i % 2 == 0 else 0, pady=(0, 8))
            labels = [ttk.Label(box, style=f'Tile{x}.TLabel') for x in ('Label', 'Value', 'Sub')]
            for x in labels:
                x.pack(anchor='w')
            self.tile_text.append(labels)
        self.spots = ttk.Frame(side)   # where you said it spawns
        side.bind('<Configure>', lambda e: [w.config(wraplength=max(100, e.width - 24)) for w in (self.mob, self.mob_sub)])
        fr, self.items = tree(side, ('Looted', 'Per kill'), (50, 58), ('Items dropped', 135))
        self.items.configure(style='Roomy.Treeview')
        fr.pack(fill='both', expand=True)
        self.res_box, self.resists = tree(side, ('Type', 'Resisted'), (62, 84), ('Your spells it resists', 120))
        self.resists.configure(height=5)
        pair.add(side, weight=1)
        self.encs = page('Encounters', ('Clears', 'Looted', 'Upgrade'), (80, 110, 100), ('Encounter', 420))
        self.visits = page('Visits', ('Version', 'Length', 'Kills', 'Looted', 'Counted as'), (230, 70, 60, 60, 140),
                           ('Entered', 180))
        self.talk = TalkPage(nb, make_tree, lambda cmd, button: self.copy(cmd, button))
        self.nb = nb
        self.zones.bind('<<TreeviewSelect>>', lambda e: self.pick())
        self.mobs.bind('<<TreeviewSelect>>', lambda e: self.show_items())
        self.mobs.bind('<Button-3>', self.mob_menu)
        self.items.bind('<Button-3>', self.item_menu)
        for tv in (self.items, self.encs):
            tv.bind('<Double-1>', self.item_opened, add=True)
        self.encs.bind('<Button-3>', self.enc_menu)
        self.visits.bind('<Button-3>', self.visit_menu)
        ttk.Label(right, style='Status.TLabel', text='Double-click an item for its stats and quests. Right-click to look up or correct a row. '
                  'Only your own loot is in the log, so group drop rates read low.').pack(anchor='w', pady=(4, 0))

    # ---- drawing ----
    def update(self, db, stamp):
        """Called every tick; redraws when something was added and the tab is on screen."""
        if db is None or not self.frame.winfo_viewable() or (db, stamp) == self.stamp:
            return
        if self.stamp and self.stamp[0] is db and time.time() - self.drawn < REDRAW:
            return
        self.db, self.stamp, self.drawn = db, (db, stamp), time.time()
        self.redraw()

    def redraw(self):
        with self.lock:
            zones = mobdb.zones(self.db)
            said = mobdb.speech(self.db, self.me)
        self.versions = zones
        self.talk.update(said, self.zone)
        for p in said.values():   # towns: no kills, but people to talk to
            for z in p['zones']:
                zones.setdefault(z, {})
        fill(self.zones, [(z, '', z, [sum(n[i] for n in vs.values()) for i in (0, 1)], '')
                          for z, vs in sorted(zones.items(), key=lambda z: z[0].removeprefix('The ').lower())])
        if self.zone:   # the version shown may be gone after a correction
            self.choose(self.zone, self.group, self.key and self.key[2])

    def pick(self):
        sel = self.zones.selection()
        if sel and sel[0] != self.zone:
            self.choose(sel[0], self.group)

    def choose(self, zone, group, tier=None):
        """Show a zone, one version of it (mode, size), or one difficulty of that version."""
        self.zone = zone
        self.talk.update(self.talk.talk, zone)
        if not self.versions.get(zone):
            self.nb.select(self.talk.page)
        tiers = sorted(k[2] for k in self.versions.get(zone, ()) if k[:2] == group)
        self.group = group if tiers else None
        self.key = (*group, tier if tier in tiers else None if len(tiers) > 1 else tiers[0]) if tiers else None
        self.show()

    def draw_buttons(self):
        """One button per version this zone has been seen in; below them its difficulties, if there are several."""
        groups = {}
        for mode, size, tier in self.versions.get(self.zone, ()):
            groups.setdefault((mode, size), []).append(tier)
        order = list(mobdb.MODES)
        groups = {g: sorted(groups[g]) for g in sorted(groups, key=lambda g: (order.index(g[0]), g[1]))}
        group = self.key and self.key[:2]
        if (self.zone, groups, group) != self.buttons:
            self.buttons = (self.zone, groups, group)
            zone = self.zone

            def row(bar, var, choices):
                for w in bar.winfo_children():
                    w.destroy()
                for text, value, cmd in choices:
                    ttk.Radiobutton(bar, text=text, value=str(value), variable=var, command=cmd, takefocus=False,
                                    style='Version.Toolbutton').pack(side='left', padx=(0, 4))
            row(self.group_bar, self.group_var, [('All', None, lambda: self.choose(zone, None))] + [
                (' '.join([mobdb.MODES[g[0]], g[1]]).strip(), g, lambda g=g: self.choose(zone, g)) for g in groups])
            tiers = groups.get(group, [])
            if len(tiers) > 1:
                row(self.tier_bar, self.tier_var, [('Any difficulty', None, lambda: self.choose(zone, group))] + [
                    (mobdb.TIERS[t], t, lambda t=t: self.choose(zone, group, t)) for t in tiers])
                self.tier_bar.pack(anchor='w', pady=(4, 0), before=self.sub)
            else:
                self.tier_bar.pack_forget()
        self.group_var.set(str(group))
        self.tier_var.set(str(self.key and self.key[2]))

    def show(self):
        if not self.zone or self.db is None:
            return
        with self.lock:
            d = self.data = mobdb.view(self.db, self.zone, self.key)
        self.title.config(text=self.zone)
        self.draw_buttons()
        items = {x[0] for rows in (*(m['drops'] for m in d['mobs']), *d['chests'].values()) for x in rows}
        visits = sum(bool(v.kills) for v in d['visits'])
        killed = [m for m in d['mobs'] if m['kills']]
        self.sub.config(text=f'{mobdb.version_name(self.key) if self.key else "Every version"}  ·  '
                             f'{visits} visit{"s" * (visits != 1)} with kills  ·  {len(killed)} kinds of mob, '
                             f'{sum(m["named"] for m in killed)} named  ·  {len(items)} items')
        rows = []
        for src in d['chests']:   # loot no mob can be named for
            rows.append(('c' + src, '', src, ('',) * 5, 'target'))
        for m in d['mobs']:
            if not m['kills'] and not m['drops']:
                if not any(r[0] == 'seen' for r in rows):
                    rows.append(('seen', '', 'Seen, not killed', ('',) * 5, 'target'))
                parent = 'seen'
            else:
                parent = ''
            rows.append(('m' + m['name'].lower(), parent, m['name'], (
                'Named' if m['named'] else '', m['level'], hp_text(m['stats']), m['kills'] or '', m['spawn']), 'named' if m['named'] else ''))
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
                rows.append((f'{iid}|i{name}', iid, name, ('', f'{times} of {e["clears"]} clears', plus(lo, hi)), 'item'))
        fill(self.encs, rows, self.icon)
        fill(self.visits, [(f'v{v.id}', '', datetime.fromtimestamp(v.start).strftime('%Y-%m-%d  %H:%M'), (
            mobdb.version_name(v.key), f'{int(v.end - v.start) // 60} min', len(v.kills), len(v.loot),
            'tagged by you' if v.tag else ''), '') for v in reversed(d['visits'])])

    def show_items(self):
        """The drops of the mob (or chest) picked on the left."""
        iid = next(iter(self.mobs.selection()), '')
        m = next((m for m in self.data['mobs'] if 'm' + m['name'].lower() == iid), None)
        kills = m['kills'] if m else 0
        drops = m['drops'] if m else self.data['chests'].get(iid[1:], [])
        self.mob.config(text=(m['name'][0].upper() + m['name'][1:]) if m else self.mobs.item(iid, 'text') if iid else '')
        s = kills and m['stats']
        about = [f'Level {m["level"]}' if m['level'] else '', 'Named' if m['named'] else '',
                 f'{kills:,} kill{"s" * (kills != 1)}' if kills else 'Not killed yet'] if m else []
        self.mob_sub.config(text='  ·  '.join(x for x in about if x) + (
            '\nNo HP yet: needs a kill with no second mob of the same name in the fight.' if kills and not s else ''))
        if s:
            for labels, texts in zip(self.tile_text, stat_tiles(s)):
                for w, text in zip(labels, texts):
                    w.config(text=text)
            self.tiles.pack(fill='x', pady=(0, 6), after=self.mob_sub)
        else:
            self.tiles.pack_forget()
        for w in self.spots.winfo_children():
            w.destroy()
        if at := m['spawns'] if m else ():
            ttk.Label(self.spots, text='Spawns at', style='Status.TLabel').pack(side='left', padx=(0, 6))
            for a, b, _ in at[:4]:
                w = ttk.Button(self.spots, text=f'/way {a:.0f}, {b:.0f}', style='Cell.TButton', takefocus=False)
                w.configure(command=lambda w=w, cmd=w['text']: self.copy(cmd, w))
                w.pack(side='left', padx=(0, 4))
            if len(at) > 4:
                ttk.Label(self.spots, text=f'+{len(at) - 4}', style='Status.TLabel').pack(side='left')
            self.spots.pack(fill='x', pady=(0, 8), before=self.items.master)
        else:
            self.spots.pack_forget()
        self.items.heading('#0', text='Items dropped')
        self.res_box.pack_forget()
        if held := resist_rows(m['resists'] if m else ()):
            fill(self.resists, [(spell, '', spell, values, '') for spell, values in held])
            self.res_box.pack(fill='x', pady=(8, 0), side='bottom', before=self.items.master)
        fill(self.items, [(name, '', name, (times, f'{100 * times / kills:.0f}%' if kills else ''), 'item')
                          for name, times, qty, lo, hi in drops]
             or [('none', '', 'Nothing looted by you yet', ('',) * 2, 'target')], self.icon)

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

    @staticmethod
    def _links(menu, kind, name, zone=''):
        menu.add_command(label='Open on EQL Lookup', command=lambda: open_page(kind, name, zone))
        for site in SITES:
            menu.add_command(label=f'Look up on {site}', command=lambda site=site: webbrowser.open(lookup_url(site, name)))

    def item_opened(self, e):
        iid = e.widget.identify_row(e.y)
        if iid and e.widget.tag_has('item', iid):
            self.open_item(e.widget.item(iid, 'text').strip())

    def _item_links(self, menu, name):
        menu.add_command(label='Show in My items', command=lambda: self.open_item(name))
        self._links(menu, 'item', mobdb.split_plus(name)[0])
        n = self.item_id(name)
        if n and n < LEGENDS_IDS:
            menu.add_command(label='Open on Lucy', command=lambda: webbrowser.open(f'{LUCY}{n}'))

    def item_menu(self, e):
        def build(iid, menu):
            if self.items.tag_has('item', iid):
                self._item_links(menu, iid)
        self._menu(self.items, e, build)

    def mob_menu(self, e):
        def build(iid, menu):
            m = next((m for m in self.data['mobs'] if 'm' + m['name'].lower() == iid), None)
            if m:
                if m['name'].lower() in self.talk.talk:
                    menu.add_command(label='What it says', command=lambda: (self.nb.select(self.talk.page), self.talk.open(m['name'])))
                self._links(menu, 'npc', m['name'], self.zone)
                menu.add_separator()
                for at in m['spawns']:
                    menu.add_command(label=f'Copy spawn point /way {at[0]:.0f}, {at[1]:.0f}', command=lambda at=at: self.copy(f'/way {at[0]:.0f}, {at[1]:.0f}', None))
                    menu.add_command(label=f'Remove spawn point {at[0]:.0f}, {at[1]:.0f}', command=lambda at=at: self._change(mobdb.drop_spawn, self.zone, m['name'], *at))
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
            if self.encs.tag_has('item', iid):
                return self._item_links(menu, self.encs.item(iid, 'text').strip())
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
