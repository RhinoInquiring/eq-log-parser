"""Faction standings kept current from the log: the game's export plus every change since. And the Factions tab.

A 'could not possibly get any better / worse' line means the end of the scale, so it gives the exact standing by itself.
What raises and lowers a faction is your own kills and hand-ins (mobdb) and the lists of its page on EQL Lookup.
"""
import queue
import re
import threading
import time
import tkinter as tk
from tkinter import ttk

import lookup
import mobdb
from applog import log
from lookup import data, open_page, site_button
from quests import CONS, MAX, con

ENDS = {'better': MAX, 'worse': -MAX}
TOP = 12             # rows of one kind shown before the rest is folded away
RECENT = 20          # changes in one direction the usual step is taken from
# the site's spelling -> the game's, as key() writes both
SAME = {'merchantsofogguk': 'merchantsofoggok', 'neriaktrolls': 'neriaktroll', 'oggukresidents': 'oggokresident',
        'shralockorcs': 'shralokorcs', 'templeofsolro': 'templeofsolusekro', 'citizensofqeynos': 'qeynoscitizens'}
MIN_HOURS = 1 / 12   # no per-hour rate in the first 5 minutes of a session


def key(name):
    """The same for the site's and the game's name of a faction."""
    k = re.sub(r'[^a-z0-9]', '', re.sub(r'\(.*?\)', '', name.lower()))
    return SAME.get(k, k)


def replay(export, exported, events):
    """{faction: standing or None (unknown)} from export {name: standing}, when it was made, and
    events [(t, faction, change or 'better' / 'worse')], oldest first."""
    out = dict(export)
    for t, name, d in events:
        if name in export and t <= exported:
            continue
        if d in ENDS:
            out[name] = ENDS[d]
        else:
            v = out.get(name)
            out[name] = None if v is None else max(-MAX, min(MAX, v + d))
    return out


def next_level(value, up):
    """(level name, points to it) in the direction you are going; None at the last level."""
    if up:
        ahead = [(v, name) for v, name in CONS if v > value]
        return (ahead[-1][1], ahead[-1][0] - value) if ahead else None
    i = next(i for i, (v, _) in enumerate(CONS) if value >= v)
    return (CONS[i + 1][1], value - CONS[i][0] + 1) if i + 1 < len(CONS) else None


def table(values, events, start, now):
    """[{'name', 'value', 'gain' (since start), 'rate' per hour, 'next': (level, points, changes needed or None), 'last'}],
    last changed first, then by name."""
    changes = {}
    for t, name, d in events:
        changes.setdefault(name, []).append((t, d))
    hours, rows = (now - start) / 3600, []
    for name in values.keys() | changes.keys():
        ev, value = changes.get(name, []), values.get(name)
        now_ev = [d for t, d in ev if t >= start and d not in ENDS]
        gain = sum(now_ev)
        nxt = None
        if value is not None:
            up = gain >= 0
            if not (value >= MAX if up else value <= -MAX) and (n := next_level(value, up)):
                steps = [abs(d) for d in now_ev if (d > 0) == up][-RECENT:]
                nxt = *n, -(-n[1] * len(steps) // sum(steps)) if steps else None
        rows.append({'name': name, 'value': value, 'gain': gain if now_ev else None, 'next': nxt,
                     'rate': gain / hours if now_ev and hours >= MIN_HOURS else None, 'last': ev[-1][0] if ev else 0})
    return sorted(rows, key=lambda r: (-r['last'], r['name']))


def pages():
    """{key(name): the address of its page on EQL Lookup}."""
    return {key(name): at for at, name in data().factions.items()}


def yours(rows, name):
    """mobdb.faction_sources() -> {True (raises it) / False: [{'src', 'trade', 'times', 'low', 'high', 'zones'}]}, biggest change first."""
    out = {True: {}, False: {}}
    for faction, src, trade, up, zone, times, low, high, _ in rows:
        if faction == name:
            r = out[bool(up)].setdefault((src.lower(), trade), {'src': src, 'trade': trade, 'times': 0, 'low': None, 'high': None, 'zones': []})
            r['times'] += times
            if low is not None:
                r['low'], r['high'] = min(low, r['low'] or low), max(high, r['high'] or high)
            if zone not in r['zones']:
                r['zones'].append(zone)
    return {up: sorted(d.values(), key=lambda r: (-(r['high'] or 0), -r['times'], r['src'].lower())) for up, d in out.items()}


def sources(name, rows, value, page=None):
    """What changes a faction -> {'raise' / 'lower': [(heading, open at first?, [(text, points, times to the next level, level, details, action)])]}: what your
    log shows with the real points, then quests and mobs of its page on EQL Lookup, which only knows the direction.
    action = ('quest', title) or ('npc', name, zone)."""
    known, own, out = page or {}, yours(rows, name), {}
    seen = {r['src'].lower() for d in own.values() for r in d}   # your log is right where the site says otherwise
    for way, up in (('raise', True), ('lower', False)):
        groups, mine = [], []
        ahead = next_level(value, True) if up and value is not None and value < MAX else None
        for r in own[up]:
            sign = '+' if up else '-'
            points = f'{sign}?' if r['low'] is None else f'{sign}{r["low"]}' + (f' to {sign}{r["high"]}' if r['high'] > r['low'] else '')
            detail = f'{r["times"]:,}x  ·  {", ".join(r["zones"][:2])}' + (f' +{len(r["zones"]) - 2}' if len(r['zones']) > 2 else '')
            if r['low'] is None:
                detail += '  ·  you were at the limit'
            more = f'~{-(-ahead[1] * 2 // (r["low"] + r["high"])):,}x' if ahead and r['high'] else ''
            mine.append(('Hand-in to ' * r['trade'] + r['src'], points, more, '', detail, None))
        if mine:
            groups.append(('Seen in your log', True, mine[:TOP]))
        if mine[TOP:]:
            groups.append((f'Seen in your log: {len(mine) - TOP} more', False, mine[TOP:]))
        if quests := known.get(way + '_quests'):
            groups.append((f'Quests  ·  {len(quests)}', len(quests) <= TOP, [(q[0], '', '', '', '', ('quest', q[0])) for q in quests]))
        zones = {}
        for at, *_ in known.get(way, ()):
            mob, zone, level = data().npcs.get(at, (at.replace('-', ' '), '', ''))
            if mob.lower() not in seen:
                zones.setdefault(zone or 'Zone not known', []).append((mob, '', '', level, '', ('npc', mob, zone)))
        for zone, mobs in sorted(zones.items()):
            groups.append((f'{zone}  ·  {len(mobs)} mob{"s" * (len(mobs) > 1)}', len(zones) == 1, mobs))
        out[way] = groups
    return out


class FactionTab:
    SHOW = [('all', 'All'), ('session', 'Changed this session'), ('log', 'Changed in this log')]
    COLORS = {'good': '#7fc98f', 'bad': '#e07a6a', 'dim': '#8a909c'}

    def __init__(self, parent, make_tree, lock, open_quest, copy):
        """open_quest(title) shows its checklist or its page on EQL Lookup; copy(command, button) puts it on the clipboard."""
        self.lock, self.open_quest, self.copy = lock, open_quest, copy
        self.stamp = self.data = self.shown = self.db_stamp = None
        self.found, self.came, self._asking = {}, queue.Queue(), set()   # address -> its page, None = the site has none, '' = no answer
        self.src, self.actions, self.rows = [], {}, {}   # faction_sources(); row -> what it does; faction -> its table() row
        self.order, self.reverse = None, False   # None: last changed first, or by name when all are shown
        self.frame = f = ttk.Frame(parent, padding=(12, 8))
        head = ttk.Frame(f)
        head.pack(fill='x')
        ttk.Label(head, style='Title.TLabel', text='Factions').pack(side='left', padx=(0, 14))
        self.show, self.find = tk.StringVar(value='all'), tk.StringVar()
        for value, text in self.SHOW:
            ttk.Radiobutton(head, text=text, value=value, variable=self.show, command=self.redraw).pack(side='left', padx=(0, 10))
        ttk.Entry(head, textvariable=self.find, width=24).pack(side='right')
        ttk.Label(head, text='Find a faction or mob', style='Status.TLabel').pack(side='right', padx=(0, 6))
        self.find.trace_add('write', lambda *_: self.redraw())
        self.sub = ttk.Label(f, style='Status.TLabel')
        self.sub.pack(anchor='w', pady=(4, 8))
        pair = ttk.PanedWindow(f, orient='horizontal')
        pair.pack(fill='both', expand=True)
        fr, self.tree = make_tree(pair, ('Standing', 'Level', 'Session', 'Next level'), (70, 95, 70, 160), ('Faction', 160))
        self.tree.heading('Level', anchor='w')
        self.tree.column('Level', anchor='w')
        pair.add(fr, weight=1)
        for col, by in (('#0', 'name'), ('Standing', 'value'), ('Level', 'value'), ('Session', 'gain'), ('Next level', 'next')):
            self.tree.heading(col, command=lambda by=by: self.sort(by))
        for tag, color in self.COLORS.items():
            self.tree.tag_configure(tag, foreground=color)
        self.tree.bind('<<TreeviewSelect>>', lambda e: self.pick())
        right = ttk.Frame(pair, padding=(16, 0, 0, 0))
        pair.add(right, weight=1)
        head = ttk.Frame(right)
        head.pack(fill='x')
        names = ttk.Frame(head)
        names.pack(side='left', fill='x', expand=True)
        self.title = ttk.Label(names, style='Title.TLabel', text='Pick a faction')
        self.title.pack(anchor='w')
        self.info = ttk.Label(names, style='Status.TLabel')
        self.info.pack(anchor='w')
        self.wiki = site_button(head, lambda: ('faction', data().factions[pages()[key(self.shown)]]))
        act = ttk.Frame(right)
        act.pack(fill='x', pady=(10, 6))
        self.act = ttk.Button(act, style='Cell.TButton', takefocus=False, text='Open this quest', command=self.do)
        self.act_npc = site_button(act, lambda: ('npc', *self.actions[self.what.selection()[0]][1:]))
        self.hint = ttk.Label(act, style='Status.TLabel')
        self.hint.pack(side='left')
        fr, self.what = make_tree(right, ('Points', 'To next', 'Level', 'Details'), (85, 60, 50, 130), ('What changes it', 235))
        self.what.configure(style='Roomy.Treeview')
        self.what.tag_configure('go', foreground='#7fb2ff')
        for tag, color in self.COLORS.items():
            self.what.tag_configure(tag, foreground=color)
        self.what.tag_configure('raise', foreground=self.COLORS['good'], font=('Segoe UI', 10, 'bold'))
        self.what.tag_configure('lower', foreground=self.COLORS['bad'], font=('Segoe UI', 10, 'bold'))
        fr.pack(fill='both', expand=True)
        self.what.bind('<<TreeviewSelect>>', lambda e: self.picked())
        self.what.bind('<Double-1>', lambda e: self.what.identify_row(e.y) and self.do())

    def update(self, events, values, exported, start, log_start, now, db=None, changes=0):
        """Called every tick; redraws when a faction changed or a minute passed, if the tab is on screen."""
        stamp = (len(events), exported, start, int(now // 60), changes, bool(data()))
        if self.frame.winfo_viewable() and stamp != self.stamp:
            self.stamp, self.data = stamp, (events, values, exported, start, log_start, now)
            if db is not None and (id(db), changes) != self.db_stamp:
                self.db_stamp = id(db), changes
                with self.lock:
                    self.src = mobdb.faction_sources(db)
            self.redraw()

    def sort(self, by):
        self.reverse = not self.reverse if by == self.order else by in ('value', 'gain')   # numbers: highest first
        self.order = by
        self.redraw()

    def redraw(self):
        if not self.data:
            return
        events, values, exported, start, log_start, now = self.data
        show, find = self.show.get(), self.find.get().strip().lower()
        every = dict(values)
        for name in {r[0] for r in self.src} | (set() if exported else set(data().factions.values())):   # the export lists them all
            every.setdefault(name, None)
        rows = table(every, events, start, now)
        self.rows = {r['name']: r for r in rows}
        hit = set()   # factions a mob you look for changed in your log
        if len(find) > 2:
            hit = {key(r[0]) for r in self.src if find in r[1].lower()}
        shown = [r for r in rows if (find in r['name'].lower() or key(r['name']) in hit) and (
            find or show == 'all' or r['last'] and (show == 'log' or r['gain'] is not None))]
        if self.order or show == 'all':
            order = self.order or 'name'
            get = {'name': lambda r: r['name'].lower(), 'next': lambda r: r['next'] and r['next'][1]}.get(order, lambda r: r[order])
            known = sorted((r for r in shown if get(r) is not None), key=get, reverse=self.reverse)
            shown = known + [r for r in shown if get(r) is None]   # unknown ones last, either way round
        when = lambda t: time.strftime('%b %d %H:%M', time.localtime(t))
        if not exported:
            text = 'Type /outputfile faction in game once to see your standings; the log only has the changes.'
        else:
            text = f'Your export of {when(exported)} plus the {sum(t > exported for t, *_ in events):,} changes since.'
            if exported < log_start:
                text += '  It is older than this log: type /outputfile faction in game to be exact.'
        self.sub.config(text=f'{len(shown)} factions.  {text}' if shown else text + '  Nothing to show here yet.')
        tv, top, was = self.tree, self.tree.yview()[0], self.shown
        tv.delete(*tv.get_children())
        for r in shown:
            v, n = r['value'], r['next']
            nxt = ('' if v is None else 'At the top' if v >= MAX else 'At the bottom' if v <= -MAX else
                   f'{MAX - v:,} to the top' if v > 0 else f'{v + MAX:,} to the bottom') if not n else (
                f'{n[0]} in {n[1]:,}' + (f'  (about {n[2]:,} more)' if n[2] else ''))
            tag = 'dim' if v is None else 'good' if v >= 100 else 'bad' if v < 0 else ''
            tv.insert('', 'end', iid=r['name'], text=' ' + r['name'], tags=(tag,), values=(
                '?' if v is None else f'{v:+,}', '' if v is None else con(v), '' if r['gain'] is None else f'{r["gain"]:+,}', nxt))
        tv.yview_moveto(top)
        if was in self.rows and tv.exists(was):
            tv.selection_set(was)
        elif shown:
            tv.selection_set(shown[0]['name'])
        self.pick(True)

    def pick(self, again=False):
        """Show what changes the faction picked; again = the data may have changed."""
        name = next(iter(self.tree.selection()), None)
        if name is None or name == self.shown and not again:
            return
        fresh, self.shown, r = name != self.shown, name, self.rows[name]
        self.title.config(text=name)
        v = r['value']
        bits = ['Standing not known' if v is None else f'{con(v)} ({v:+,})']
        if r['gain'] is not None:
            bits.append(f'{r["gain"]:+,} this session' + ('' if r['rate'] is None else f', {r["rate"]:+,.{int(abs(r["rate"]) < 10)}f} per hour'))
        if r['last']:
            bits.append('last change ' + time.strftime('%b %d %H:%M', time.localtime(r['last'])))
        self.info.config(text='  ·  '.join(bits))
        self.wiki.pack_forget()
        at = pages().get(key(name))
        if at:
            self.wiki.pack(side='right', anchor='n')
            if at not in self.found or fresh and self.found[at] == '':
                self.ask(at)
        page = self.found.get(at)
        tv, found = self.what, sources(name, self.src, v, page)
        opened = {} if fresh else {i: tv.item(i, 'open') for top in tv.get_children() for i in (top, *tv.get_children(top))}
        top, sel = 0 if fresh else tv.yview()[0], () if fresh else tv.selection()
        tv.delete(*tv.get_children())
        self.actions = {}
        for way, text in (('raise', 'Raises it'), ('lower', 'Lowers it')):
            tv.insert('', 'end', iid=way, text=text if found[way] else text + (': getting the list from EQL Lookup…' if at in self._asking else ': EQL Lookup does not answer' if page == '' or not data() else ': nothing known yet'), open=opened.get(way, True), tags=(way,))
            for heading, is_open, rows in found[way]:
                g = f'{way}|{heading.split("  ·  ")[0]}'
                tv.insert(way, 'end', iid=g, text=heading, open=bool(opened.get(g, is_open)), tags=('visit',))
                for n, (text_, points, more, level, detail, action) in enumerate(rows):
                    iid = f'{g}|{n}|{text_}'
                    tv.insert(g, 'end', iid=iid, text=text_, values=(points, more, level, detail), tags=('go',) if action else ())
                    if action:
                        self.actions[iid] = action
        tv.selection_set([i for i in sel if tv.exists(i)])
        tv.yview_moveto(top)
        self.picked()

    def ask(self, at):
        """Gets a faction's page in the background; it shows when it came."""
        if at in self._asking:
            return
        self._asking.add(at)

        def work():
            try:
                page = lookup.page('faction', at)
            except (OSError, ValueError) as e:
                log.warning('EQL Lookup did not answer about %s: %s', at, e)
                page = ''
            self.came.put((at, page))
        threading.Thread(target=work, daemon=True).start()
        if len(self._asking) == 1:
            self.frame.after(50, self._arrived)

    def _arrived(self):
        while not self.came.empty():
            at, page = self.came.get()
            self._asking.discard(at)
            self.found[at] = page
            if self.shown and pages().get(key(self.shown)) == at:
                self.pick(True)
        if self._asking:
            self.frame.after(50, self._arrived)

    def picked(self):
        kind = self.actions.get(next(iter(self.what.selection()), None), (None,))[0]
        self.act.pack_forget()
        self.act_npc.pack_forget()
        if kind:
            (self.act_npc if kind == 'npc' else self.act).pack(side='left', padx=(0, 10), before=self.hint)
        self.hint.config(text='or double-click the row for EQL Lookup' if kind == 'npc' else 'or double-click the row' if kind else 'Points are from your own log. Pick a mob or a quest to open it.')

    def do(self):
        kind, *what = self.actions.get(next(iter(self.what.selection()), None), (None,))
        if kind == 'npc':
            open_page('npc', *what)
        elif kind:
            self.open_quest(*what)


if __name__ == '__main__':
    E = [(1, 'Orcs', -5), (5, 'Orcs', -5), (6, 'Orcs', 8), (7, 'Elves', 5), (8, 'Elves', 'better'), (9, 'Elves', -3),
         (10, 'Cats', 5), (11, 'Trolls', -30)]
    v = replay({'Orcs': 100, 'Cats': 1998, 'Gnomes': 0}, 1, E)
    assert v == {'Orcs': 103, 'Cats': MAX, 'Gnomes': 0, 'Elves': MAX - 3, 'Trolls': None}, v
    assert next_level(103, True) == ('Kindly', 397) and next_level(103, False) == ('Indifferent', 4)
    assert next_level(-2000, True) == ('Threatening', 1250) and next_level(1200, True) is None
    assert next_level(-800, False) is None and next_level(0, False) == ('Apprehensive', 1)
    for x in range(-MAX, MAX):   # the points named really do change the level, and one fewer does not
        for up in (True, False):
            if n := next_level(x, up):
                s = 1 if up else -1
                assert con(x + s * n[1]) == n[0] and con(x + s * (n[1] - 1)) == con(x), (x, up, n)
    t = {r['name']: r for r in table(v, E, 5, 5 + 7200)}
    assert t['Orcs']['gain'] == 3 and t['Orcs']['rate'] == 1.5 and t['Orcs']['next'] == ('Kindly', 397, 50)
    assert t['Cats']['next'] is None and t['Gnomes']['gain'] is None and t['Gnomes']['next'] == ('Amiable', 100, None)
    assert t['Elves']['gain'] == 2 and t['Elves']['next'] is None and t['Trolls']['gain'] == -30 and t['Trolls']['next'] is None
    assert table(v, E, 5, 65)[0]['rate'] is None and table(v, E, 5, 65)[0]['name'] == 'Trolls'
    src = [('Orcs', 'Elder Fay', 1, 1, 'Hill', 2, 11, 11, 9), ('Orcs', 'a bat', 0, 0, 'Hill', 3, 5, 8, 9), ('Orcs', 'a bat', 0, 0, 'Cave', 1, None, None, 9)]
    s = sources('Orcs', src, 103)
    assert s['raise'] == [('Seen in your log', True, [('Hand-in to Elder Fay', '+11', '~37x', '', '2x  ·  Hill', None)])], s
    assert s['lower'] == [('Seen in your log', True, [('a bat', '-5 to -8', '', '', '4x  ·  Hill, Cave', None)])], s
    lookup.sample()
    page = lookup.page('faction', pages()[key('Crushbone Orcs')])
    s = sources('Crushbone Orcs', [('Crushbone Orcs', 'Orc Pawn', 0, 0, 'Crushbone', 1, None, None, 9)], None, page)
    assert s['lower'][0][2] == [('Orc Pawn', '-?', '', '', '1x  ·  Crushbone  ·  you were at the limit', None)] and s['lower'][1][0].startswith('Quests'), s
    assert any(a[-1] and a[-1][0] == 'npc' and a[-1][2] for _, _, rows in s['raise'] for a in rows) and not any(m[0].lower() == 'orc pawn' for h, _, rows in s['lower'][1:] for m in rows)
    assert sources('No Such Faction', [], 0) == {'raise': [], 'lower': []} and key('Temple Of Sol Ro') == key('Temple of Solusek Ro')
    print('ok')
