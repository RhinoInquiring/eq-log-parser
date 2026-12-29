"""Quests tab pages 'All quests' (every quest on the wiki, filtered) and 'Items you hold' (what in your inventory
export is named on a quest's page). Facts come from quest_catalog.py."""
import re
import tkinter as tk
import webbrowser
from datetime import datetime
from tkinter import font as tkfont, ttk
from urllib.parse import quote

from dbtab import fill
from epic import PLACES, item_key, where_text, zone_key
from quest_catalog import CATALOG

WIKI = 'https://eqlwiki.com/'
ACCENT, GOOD = '#e0a84e', '#4fbf6a'
# other names the wiki has for a zone -> the game's (as zone_key writes them); a city's bare name = each of its zones
ZONE_ALIASES = {
    'kelethin': 'greater faydark', 'crushbone': 'clan crushbone', 'kerra island': 'kerra isle', 'thurgadin': 'city of thurgadin', 'charasis': 'howling stones',
    'qeynos aqueducts': 'qeynos aqueduct system', 'neriak commons': 'neriak - commons', 'old sebilis': 'ruins of sebilis',
    'neriak foreign quarter': 'neriak - foreign quarter', 'mistmoore castle': 'castle of mistmoore', 'unrest': 'estate of unrest',
    'northern karana': 'northern plains of karana', 'north karana': 'northern plains of karana',
    'southern karana': 'southern plains of karana', 'west karana': 'western plains of karana',
    'eastern karana': 'eastern plains of karana', "beholder's maze": 'gorge of king xorbb', 'dalnir': 'crypt of dalnir',
    'clan runnyeye': 'liberated citadel of runnyeye', 'runnyeye citadel': 'liberated citadel of runnyeye',
    'cazic thule': 'temple of cazic-thule', 'west cabilis': 'cabilis', 'cabilis west': 'cabilis', 'highpass': 'highpass hold',
    'commonlands': 'east commonlands', 'burning wood': 'burning woods', 'wakening lands': 'wakening land',
    'northern ro': 'northern desert of ro', 'south ro': 'southern desert of ro', "solusek's eye (sol a)": "solusek's eye",
    'qeynos': 'south qeynos|north qeynos', 'freeport': 'north freeport|west freeport|east freeport',
    'felwithe': 'northern felwithe|southern felwithe', 'kaladim': 'northern kaladim|south kaladim',
    'neriak': 'neriak - commons|neriak - foreign quarter|neriak - third gate',
}


def zone_keys(names):
    """Keys of the zones in 'Halas, West Karana', the same for the wiki's and the game's names."""
    keys = (zone_key(z).removeprefix('reinforced ') for z in re.split(r', ?| \| | and | or ', names) if z)
    return {k for z in keys for k in ZONE_ALIASES.get(z, z).split('|')}


BY_TITLE = {q['name']: q for q in CATALOG}
USES = {}   # item key -> [(quest, how many you hand in, 0 = only mentioned)]
for _q in CATALOG:
    for _name, _n in _q['items'].items():
        USES.setdefault(item_key(_name), []).append((_q, _n))
    _q['at'] = zone_keys(_q['zone']) | zone_keys(_q['zones'])   # where it starts and where it sends you
    _q['text'] = '\n'.join([_q['name'], _q['zone'], _q['giver'], *_q['reward'], *_q['items']]).lower()
MINE, ANY_CLASS, ANY_ZONE, ANY_LEVEL = 'My classes', 'Any class', 'Any zone', 'Any level'
MY_ZONE = 'In my zone'
LEVELS = {ANY_LEVEL: (0, 999), **{f'Level {a}-{a + 9}': (a, a + 9) for a in range(1, 60, 10)}}


def url(title):
    return WIKI + quote(title.replace(' ', '_'))


def say(phrase):
    """The command to paste in chat for what you tell an NPC."""
    return f'/say {phrase}'


def can_do(q, classes):
    """No classes given, or none stated on the wiki, counts as yes."""
    return not classes or not q['classes'] or any(c in q['classes'] for c in classes)


def class_rank(q, classes):
    """0 = only for these classes, 1 = names one of them among others, 2 = open to all ('All except Bard' too)."""
    if not any(c in q['classes'] for c in classes) or re.match(r'(all|any)\b', q['who'], re.I):
        return 2
    return 0 if set(q['classes']) <= set(classes) else 1


def held_items(q, counts):
    return [n for n in q['items'] if counts.get(item_key(n))]


def search(text='', classes=(), zone=None, levels=(0, 999), counts=None, here=None):
    """Quests that match; zone = where it starts, here = zone_keys() it starts in or sends you to; counts = item key -> how many held, to keep only quests you hold an item for."""
    words = text.lower().split()
    return [q for q in CATALOG if all(w in q['text'] for w in words) and can_do(q, classes)
            and (not zone or q['zone'] == zone) and (here is None or here & q['at']) and levels[0] <= q['level'] <= levels[1]
            and (counts is None or held_items(q, counts))]


def held_in(where, place):
    """{item key: how many} in one of epic.PLACES, from {item key: {(place, spot): how many}}."""
    out = {k: sum(n for (p, _), n in at.items() if p == place) for k, at in where.items()}
    return {k: n for k, n in out.items() if n}


def held_rows(counts):
    """[(item name, held, [(quest, hand in)])] for each held item a quest names: items of few quests first, so
    Bone Chips and Water Flasks end up at the bottom."""
    rows = []
    for key, uses in USES.items():
        if counts.get(key):
            rows.append((item_name(key), counts[key], uses))
    return sorted(rows, key=lambda r: (len(r[2]), r[0].lower()))


def recent_loot(sessions, limit=30):
    """[(item key, when)] of the items you looted and kept that a quest names, newest first, each item once.
    sessions = Parser.sessions, oldest first."""
    out = {}
    for s in reversed(sessions):
        for t, item, _, _, kept in reversed(s.loot):
            key = item_key(item)
            if kept and key in USES and key not in out:
                out[key] = t
                if len(out) == limit:
                    return list(out.items())
    return list(out.items())


def item_name(key):
    return next(n for n in USES[key][0][0]['items'] if item_key(n) == key)


def when(t, now=None):
    d, now = datetime.fromtimestamp(t), now or datetime.now()
    return d.strftime('%H:%M') if d.date() == now.date() else d.strftime('%b %d')


def use(n):
    return 'Mentioned' if not n else 'Hand in' + (f' ×{n}' if n > 1 else '')


class SayList:
    """What you say to each NPC, in order: a line per NPC with a copy button per phrase, wrapped to fit."""
    LINES = 5   # taller than this it scrolls

    def __init__(self, parent, on_copy):
        self.on_copy, self.buttons = on_copy, []
        self.frame = ttk.Frame(parent)
        self.t = t = tk.Text(self.frame, wrap='word', bg='#23262e', fg='#d7dae0', relief='flat', borderwidth=0, height=1,
                             highlightthickness=0, font=('Segoe UI', 10), padx=10, pady=6, cursor='arrow')
        self.sb = ttk.Scrollbar(self.frame, orient='vertical', command=t.yview)
        t.configure(yscrollcommand=self.sb.set, state='disabled')
        t.pack(side='left', fill='both', expand=True)
        t.tag_configure('who', foreground='#8a909c')
        t.tag_configure('row', lmargin1=0, lmargin2=16, spacing1=3, spacing3=3)
        t.bind('<MouseWheel>', self._wheel)
        t.bind('<Configure>', lambda e: t.after_idle(self.fit))

    def _wheel(self, e):
        self.t.yview_scroll(-e.delta // 120 * 2, 'units')
        return 'break'

    def fill(self, says):
        t = self.t
        t.configure(state='normal')
        t.delete('1.0', 'end')
        for b in self.buttons:
            b.destroy()
        self.buttons = []
        for i, (who, phrases) in enumerate(says):
            t.insert('end', ('\n' if i else '') + (who or 'Not stated on the wiki') + '  ', ('row', 'who'))
            for p in phrases:
                b = ttk.Button(t, text=p if len(p) <= 60 else p[:57] + '...', style='Cell.TButton', takefocus=False)
                b.configure(command=lambda p=p, b=b: self.on_copy(say(p), b))
                b.bind('<MouseWheel>', self._wheel)
                t.window_create('end', window=b, align='center', padx=3, pady=2)
                t.tag_add('row', 'end-2c')
                self.buttons.append(b)
        t.configure(state='disabled')
        t.yview_moveto(0)
        self.fit()

    def fit(self):
        """As tall as its text, up to LINES rows of buttons."""
        t = self.t
        t.update_idletasks()
        px = (t.count('1.0', 'end', 'update', 'ypixels') or (0,))
        px = px[0] if isinstance(px, tuple) else px
        line = tkfont.Font(font=t['font']).metrics('linespace')
        want = max(1, -(-px // line))
        full = self.LINES * 30 // line
        if int(t['height']) != min(want, full):
            t.configure(height=min(want, full))
        if want > full:
            self.sb.pack(side='right', fill='y', before=t)
        else:
            self.sb.pack_forget()


class CatalogPages:
    """Adds both pages to the Quests tab's notebook. The Quests tab puts its walkthrough pages in self.pages, beside
    Details; status(quest title) -> None without a walkthrough, else {'done', 'total', 'achieved', 'tracked'}; on_show()
    is called when the quest shown changes. Call refresh() once those pages are there."""

    def __init__(self, nb, make_tree, status, on_show):
        self.nb, self.status, self.on_show, self.shown = nb, status, on_show, None
        self.classes, self.counts, self.icon = [], {}, lambda item: ''   # icon is set by the app
        self.where, self.places = {}, None   # item key -> {(place, spot): how many}; what the place buttons were drawn for
        self.open_item = lambda name: None   # shows it in the Items tab; set by the app
        self.completed = lambda title: ''   # how we know a quest is finished, or ''; set by the Quests tab
        self.copy = lambda cmd, button: None   # puts a command on the clipboard; set by the Quests tab
        self.loot, self.item = [], None   # recent_loot(); key of the item whose quests are shown
        self.here = None   # the zone you are in, as the log names it
        self.order, self.reverse, self._later = 'name', False, None
        self._browser(make_tree)
        self._held(make_tree)

    def _browser(self, make_tree):
        self.page = page = ttk.Frame(self.nb, padding=(8, 8, 8, 4))
        self.nb.add(page, text='All quests')
        bar = ttk.Frame(page)
        bar.pack(fill='x', pady=(0, 6))
        ttk.Label(bar, text='Search').pack(side='left', padx=(0, 6))
        self.text, self.cls = tk.StringVar(), tk.StringVar(value=MINE)
        self.zone, self.level = tk.StringVar(value=ANY_ZONE), tk.StringVar(value=ANY_LEVEL)
        self.only_held, self.only_steps = tk.BooleanVar(), tk.BooleanVar()
        ttk.Entry(bar, textvariable=self.text, width=26).pack(side='left')
        classes = sorted({c for q in CATALOG for c in q['classes']})
        zones = sorted({q['zone'] for q in CATALOG if q['zone']}, key=lambda z: z.removeprefix('The '))
        for var, values, w in ((self.cls, [MINE, ANY_CLASS, *classes], 14), (self.zone, [ANY_ZONE, MY_ZONE, *zones], 23),
                               (self.level, list(LEVELS), 12)):
            box = ttk.Combobox(bar, textvariable=var, values=values, width=w, state='readonly')
            box.pack(side='left', padx=(8, 0))
            box.bind('<<ComboboxSelected>>', lambda e: (e.widget.selection_clear(), self.fill_quests()))
        for text, var in (('Has walkthrough', self.only_steps), ('I hold an item for it', self.only_held)):
            ttk.Checkbutton(bar, text=text, variable=var, command=self.fill_quests).pack(side='left', padx=(10, 0))
        self.count = ttk.Label(bar, style='Status.TLabel')
        self.count.pack(side='right')
        self.text.trace_add('write', lambda *a: self._typed())

        pair = ttk.PanedWindow(page, orient='horizontal')
        pair.pack(fill='both', expand=True)
        fr, self.quests = make_tree(pair, ('Level', 'Zone', 'Held', 'Steps'), (45, 140, 45, 75), ('Quest', 240))
        pair.add(fr, weight=1)
        for col, key in (('#0', 'name'), ('Level', 'level'), ('Zone', 'zone'), ('Held', 'held'), ('Steps', 'steps')):
            self.quests.heading(col, command=lambda key=key: self.sort(key))
        self.quests.tag_configure('tracked', foreground=ACCENT, font=('Segoe UI', 10, 'bold'))
        self.quests.tag_configure('started', foreground=ACCENT)
        self.quests.tag_configure('complete', foreground=GOOD)
        self.quests.bind('<<TreeviewSelect>>', lambda e: self.picked() != self.shown and self.show())
        right = ttk.Frame(pair, padding=(12, 0, 0, 0))
        pair.add(right, weight=2)
        self.title = ttk.Label(right, style='Title.TLabel', wraplength=700, justify='left')
        self.title.pack(anchor='w')
        self.btns = ttk.Frame(right)
        self.btns.pack(anchor='w', pady=(4, 6))
        self.wiki = ttk.Button(self.btns, text='Open wiki page', command=lambda: webbrowser.open(url(self.picked())))
        self.wiki.pack(side='left')
        self.pages = ttk.Notebook(right)
        self.pages.pack(fill='both', expand=True)
        details = ttk.Frame(self.pages, padding=(12, 10, 12, 8))
        self.pages.add(details, text='Details')
        self.facts = ttk.Frame(details)
        self.facts.pack(fill='x', pady=(4, 10))
        self.say_head = ttk.Label(details, text='WHAT TO SAY  ·  click to copy, then paste in game chat', style='Section.TLabel')
        self.says = SayList(details, lambda cmd, b: self.copy(cmd, b))
        self.reqs = ttk.Frame(details)   # filled by the Quests tab: achievements and faction needs, checked against yours
        self.reqs.pack(fill='x', pady=(0, 8))
        fr, self.items = make_tree(details, ('Use', 'Held', 'Where it is'), (120, 55, 160), ("Items on the quest's page", 260))
        self.items.configure(style='Roomy.Treeview')
        self.items.tag_configure('held', foreground=GOOD)
        self.items.bind('<Double-1>', self._item_opened)
        fr.pack(fill='both', expand=True)

    def _held(self, make_tree):
        page = ttk.Frame(self.nb, padding=(8, 8, 8, 4))
        self.nb.add(page, text='Items you hold')
        self.note = ttk.Label(page, style='Status.TLabel', wraplength=1000, justify='left')
        self.note.pack(anchor='w', pady=(0, 6))
        pair = ttk.PanedWindow(page, orient='horizontal')
        pair.pack(fill='both', expand=True)
        left = ttk.PanedWindow(pair, orient='vertical')
        pair.add(left, weight=1)
        fr, self.recent = make_tree(left, ('Held', 'Quests', 'Looted'), (50, 60, 65), ('Just looted', 230))
        self.recent.configure(height=8)
        left.add(fr, weight=0)
        low = ttk.Frame(left)
        self.place = tk.StringVar(value='All')
        self.place_bar = ttk.Frame(low)   # a button per place that holds something
        self.place_bar.pack(anchor='w', pady=(8, 4))
        fr, self.bag = make_tree(low, ('Held', 'Quests', 'Where it is'), (45, 55, 140), ('All items', 220))
        fr.pack(fill='both', expand=True)
        left.add(low, weight=1)
        fr, self.uses = make_tree(pair, ('Use', 'Level', 'Zone', 'Classes'), (120, 50, 150, 180), ('Quests that name it', 250))
        self.uses.tag_configure('mine', foreground=ACCENT)
        pair.add(fr, weight=2)
        self.recent.bind('<<TreeviewSelect>>', lambda e: self.pick_item(self.recent, self.bag))
        self.bag.bind('<<TreeviewSelect>>', lambda e: self.pick_item(self.bag, self.recent))
        self.recent.bind('<Double-1>', self._item_opened)
        self.bag.bind('<Double-1>', self._item_opened)
        self.uses.bind('<Double-1>', lambda e: self.uses.identify_row(e.y) and self.open(self.uses.identify_row(e.y)))

    def _item_opened(self, e):
        if iid := e.widget.identify_row(e.y):
            self.open_item(e.widget.item(iid, 'text').strip())

    # ---- data in ----
    def update(self, classes, counts, where=None):
        self.classes, self.counts, self.where = list(classes), counts, where or {}
        self.refresh()

    def set_zone(self, zone):
        """Called every tick with the zone you are in; the list follows you when 'In my zone' is picked."""
        if zone != self.here:
            self.here = zone
            if self.zone.get() == MY_ZONE:
                self.fill_quests()

    def set_loot(self, loot):
        """Called every tick with recent_loot()."""
        if loot != self.loot:
            self.loot = loot
            self.fill_recent()

    def refresh(self):
        self.fill_quests()
        rows = held_rows(self.counts)
        self.note.config(text=(
            f'{len(rows)} items you hold are named on a quest\'s page on the wiki. Orange = your classes can do it. '
            'Double-click a quest or an item to open it. "Mentioned" can also mean a key, a reward of an earlier step or advice: '
            'check the wiki page before you hand it in or sell it.') if self.counts else
            'Type /outputfile inventory in game to see which of your items quests use.')
        self.fill_bag()
        self.fill_recent()
        if not self.counts.get(self.item):   # nothing picked yet, or it left your bags
            self.item = next(iter([*self.recent.get_children(), *self.bag.get_children()]), None)
        self.show_uses()

    # ---- all quests ----
    def _typed(self):
        if self._later:
            self.page.after_cancel(self._later)
        self._later = self.page.after(200, self.fill_quests)

    def sort(self, key):
        self.reverse = key == self.order and not self.reverse if key not in ('held', 'steps') else True
        self.order = key
        self.fill_quests()

    def fill_quests(self):
        self._later = None
        cls = {MINE: self.classes, ANY_CLASS: []}.get(self.cls.get(), [self.cls.get()])
        pick = self.zone.get()
        found = search(self.text.get(), cls, None if pick in (ANY_ZONE, MY_ZONE) else pick, LEVELS[self.level.get()],
                       self.counts if self.only_held.get() else None, zone_keys(self.here or '') if pick == MY_ZONE else None)
        held = {q['name']: len(held_items(q, self.counts)) for q in found}
        st = {q['name']: self.status(q['name']) for q in found}
        over = {n for n in st if self.completed(n)}
        if self.only_steps.get():
            found = [q for q in found if st[q['name']]]
        part = {n: 2 if n in over else s['done'] / s['total'] if s else -1 for n, s in st.items()}   # no walkthrough sorts below 0 steps done
        found.sort(key={'held': lambda q: held[q['name']], 'steps': lambda q: part[q['name']], 'level': lambda q: q['level']}.get(
            self.order, lambda q: q[self.order].lower()), reverse=self.reverse)
        # on top whatever the column sorted by: the tracked quest, then quests for the class filtered by
        found.sort(key=lambda q: (not (st[q['name']] and st[q['name']]['tracked']), class_rank(q, cls)))
        rows = []
        for q in found:
            s = st[q['name']]
            tag = 'complete' if q['name'] in over else '' if not s else 'tracked' if s['tracked'] else \
                'started' if s['done'] else ''
            rows.append((q['name'], '', ('▶ ' if s and s['tracked'] else '') + q['name'], (
                q['level'] or '', q['zone'], held[q['name']] or '',
                '✓ done' if q['name'] in over else '' if not s else f'{s["done"]}/{s["total"]}'), tag))
        fill(self.quests, rows)
        where = '' if pick != MY_ZONE else f'{self.here}  ·  ' if self.here else 'No zone in your log yet  ·  '
        named = sum(class_rank(q, cls) < 2 for q in found)
        self.count.config(text=f'{where}{len(found)} of {len(CATALOG)} quests' + (f', {named} class quests first' if named else ''))
        if found and not self.quests.selection():
            self.quests.selection_set(found[0]['name'])
        self.show()

    def picked(self):
        return next(iter(self.quests.selection()), None)

    def open(self, title):
        """Show one quest in 'All quests', whatever the filters were."""
        for var, v in ((self.cls, ANY_CLASS), (self.zone, ANY_ZONE), (self.level, ANY_LEVEL), (self.only_held, False),
                       (self.only_steps, False), (self.text, '')):
            var.set(v)
        if self._later:
            self.page.after_cancel(self._later)
        self.fill_quests()
        self.quests.selection_set(title)
        self.quests.see(title)
        self.nb.select(self.page)
        self.show()

    def show(self):
        for w in self.facts.winfo_children():
            w.destroy()
        self.shown = self.picked()
        q = BY_TITLE.get(self.shown)
        self.on_show()
        self.title.config(text=q['name'] if q else 'No quest matches')
        self.wiki.config(state='normal' if q else 'disabled')
        if not q:
            self.says.frame.pack_forget()
            self.say_head.pack_forget()
            return fill(self.items, [])
        rows = [('Quest giver', ' · '.join(x for x in (q['giver'], q['zone']) if x)), ('Level', '  ·  '.join(x for x in (str(q['level'] or ''), q['era']) if x)),
                ('Classes', q['who'] or ', '.join(q['classes'])), ('Faction', q['faction']), ('Other zones', q['zones']),
                ('Reward', '\n'.join(q['reward'])),
                ('Steps', '' if self.status(q['name']) else 'No checklist on the wiki: open its page to read how it goes.')]
        for i, (k, v) in enumerate((k, v) for k, v in rows if v):
            ttk.Label(self.facts, text=k, style='Status.TLabel').grid(row=i, column=0, sticky='nw', padx=(0, 20), pady=4)
            ttk.Label(self.facts, text=v, wraplength=480, justify='left', font=('Segoe UI', 11 if k == 'Quest giver' else 10),
                      foreground=ACCENT if k == 'Reward' else '#d7dae0').grid(row=i, column=1, sticky='w', pady=4)
        self.say_head.pack_forget()
        self.says.frame.pack_forget()
        if q['say']:
            self.say_head.pack(anchor='w', pady=(0, 4), after=self.reqs)
            self.says.frame.pack(fill='x', pady=(0, 12), after=self.say_head)
            self.says.fill(q['say'])
        items = sorted(q['items'].items(), key=lambda x: (not self.counts.get(item_key(x[0])), not x[1], x[0].lower()))
        fill(self.items, [(n, '', n, (use(k), self.counts.get(item_key(n), ''),
                                       where_text(self.where.get(item_key(n)))), 'item') for n, k in items], self.icon)
        for n in held_items(q, self.counts):
            self.items.item(n, tags=('item', 'held'))

    # ---- items you hold ----
    def fill_bag(self):
        """The items in the place picked, with a button per place that holds any a quest names."""
        found = {p: held_rows(held_in(self.where, p)) for p in PLACES}
        rows = held_rows(self.counts)
        places = [('All', len(rows))] + [(p, len(r)) for p, r in found.items() if r]
        if self.place.get() not in dict(places):   # its last item is gone
            self.place.set('All')
        if places != self.places:
            self.places = places
            for w in self.place_bar.winfo_children():
                w.destroy()
            for p, n in places:
                ttk.Radiobutton(self.place_bar, text=f'{p}  {n}', value=p, variable=self.place, command=self.fill_bag,
                                takefocus=False, style='Version.Toolbutton').pack(side='left', padx=(0, 4))
        pick = self.place.get()
        only = None if pick == 'All' else pick
        self.bag.heading('#0', text='All items' if not only else pick)
        fill(self.bag, [(item_key(n), '', n, (held, len(uses), where_text(self.where.get(item_key(n)), only)), 'item')
                        for n, held, uses in (found[only] if only else rows)], self.icon)

    def fill_recent(self):
        """The loot you still hold; what you are reading on the right stays when something new drops."""
        fill(self.recent, [(k, '', item_name(k), (self.counts[k], len(USES[k]), when(t)), 'item')
                           for k, t in self.loot if self.counts.get(k)], self.icon)

    def pick_item(self, tv, other):
        """One item is picked across both lists."""
        if tv.selection():
            other.selection_set(())
            self.item = tv.selection()[0]
            self.show_uses()

    def show_uses(self):
        self.uses.heading('#0', text=f'Quests: {item_name(self.item)}' if self.item in USES else 'Quests that name it')
        uses = sorted(USES.get(self.item, ()), key=lambda u: (not can_do(u[0], self.classes), not u[1], u[0]['name'].lower()))
        fill(self.uses, [(q['name'], '', q['name'], (use(n), q['level'] or '', q['zone'], q['who'] or ', '.join(q['classes'])),
                          'mine' if self.classes and can_do(q, self.classes) else '') for q, n in uses])


if __name__ == '__main__':
    assert len(BY_TITLE) == len(CATALOG) > 800
    q = BY_TITLE['Honey Mead for Trumpy']
    assert q['items'] == {'Honey Mead': 4} and use(4) == 'Hand in ×4' and use(1) == 'Hand in' and use(0) == 'Mentioned'
    assert q in search('trumpy MEAD', ['Wizard'], 'South Qeynos', (1, 10)) and not search('trumpy mead', levels=(20, 30))
    sky = BY_TITLE['Bard Plane of Sky Tests']
    assert sky in search(classes=['Bard']) and sky not in search(classes=['Monk'])
    assert sky in search(counts={'wind rune meda': 1}) and sky not in search(counts={'torch': 1})
    rows = held_rows({'bone chips': 9, 'undead dragon sinew': 1, 'no such item': 1})
    assert [r[:2] for r in rows] == [('Undead Dragon Sinew', 1), ('Bone Chips', 9)] and len(rows[1][2]) > 5
    at = {'bone chips': {('Bags', 'Bag 1'): 2, ('Bank', 'Bank 1'): 4, ('Bank', 'Bank 3'): 5}, 'pearl': {('Worn', 'Worn'): 1}}
    assert held_in(at, 'Bank') == {'bone chips': 9} and held_in(at, 'Worn') == {'pearl': 1} and not held_in(at, 'Key ring')
    assert [class_rank(sky, c) for c in (['Bard'], ['Bard', 'Monk'], ['Monk'], [])] == [0, 0, 2, 2] and class_rank(q, ['Bard']) == 2
    assert class_rank(BY_TITLE['The Torrid Corruptor'], ['Paladin']) == 1   # Paladin, Shadowknight
    assert not any(class_rank(x, ['Warrior']) < 2 for x in CATALOG if x['who'].lower().startswith('all except'))
    assert zone_keys('Kelethin') == zone_keys('The Greater Faydark') and zone_keys('West Karana') == zone_keys('The Western Plains of Karana')
    assert zone_keys('Halas, The Feerrott') == {'halas', 'feerrott'} and zone_keys('Kaladim') > zone_keys('South Kaladim')
    here = {q['name'] for q in search(here=zone_keys('The Ruins of Sebilis - Solo 2 (Adaptive)'))}
    assert here and 'Bone Chips (Kaladim)' in {q['name'] for q in search(here=zone_keys('North Kaladim'))} - here
    assert not search(here=zone_keys('')) and search(here=zone_keys('Clan Crushbone'))
    class S:
        def __init__(self, *loot): self.loot = loot
    old, new = S((1, 'Puppet Strings', 'x', 1, True), (2, 'Bone Chips', 'x', 2, True)), S((3, 'Pearl', 'x', 1, False), (4, 'No Such', 'x', 1, True),
                                                                               (5, 'Undead Dragon Sinew +2', 'x', 1, True), (6, 'Bone Chips', 'x', 1, True))
    assert recent_loot([old, new]) == [('bone chips', 6), ('undead dragon sinew', 5), ('puppet strings', 1)]   # sold / no quest: left out
    assert recent_loot([old, new], 1) == [('bone chips', 6)]
    day = datetime(2026, 12, 22, 21, 5)
    assert when(day.timestamp(), day) == '21:05' and when(day.timestamp(), datetime(2026, 12, 23)) == 'Dec 22'
    assert url("Unsar's Glory") == "https://eqlwiki.com/Unsar%27s_Glory"
    print('ok')
