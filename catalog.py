"""Quests tab pages 'All quests' (every quest on the wiki, filtered) and 'Items you hold' (what in your inventory
export is named on a quest's page). Facts come from quest_catalog.py."""
import tkinter as tk
import webbrowser
from tkinter import ttk
from urllib.parse import quote

from dbtab import fill
from epic import item_key
from quest_catalog import CATALOG

WIKI = 'https://eqlwiki.com/'
ACCENT, GOOD = '#e0a84e', '#4fbf6a'
BY_TITLE = {q['name']: q for q in CATALOG}
USES = {}   # item key -> [(quest, how many you hand in, 0 = only mentioned)]
for _q in CATALOG:
    for _name, _n in _q['items'].items():
        USES.setdefault(item_key(_name), []).append((_q, _n))
    _q['text'] = '\n'.join([_q['name'], _q['zone'], _q['giver'], *_q['reward'], *_q['items']]).lower()
MINE, ANY_CLASS, ANY_ZONE, ANY_LEVEL = 'My classes', 'Any class', 'Any zone', 'Any level'
LEVELS = {ANY_LEVEL: (0, 999), **{f'Level {a}-{a + 9}': (a, a + 9) for a in range(1, 60, 10)}}


def url(title):
    return WIKI + quote(title.replace(' ', '_'))


def can_do(q, classes):
    """No classes given, or none stated on the wiki, counts as yes."""
    return not classes or not q['classes'] or any(c in q['classes'] for c in classes)


def held_items(q, counts):
    return [n for n in q['items'] if counts.get(item_key(n))]


def search(text='', classes=(), zone=None, levels=(0, 999), counts=None):
    """Quests that match; counts = item key -> how many held, to keep only quests you hold an item for."""
    words = text.lower().split()
    return [q for q in CATALOG if all(w in q['text'] for w in words) and can_do(q, classes)
            and (not zone or q['zone'] == zone) and levels[0] <= q['level'] <= levels[1]
            and (counts is None or held_items(q, counts))]


def held_rows(counts):
    """[(item name, held, [(quest, hand in)])] for each held item a quest names: items of few quests first, so
    Bone Chips and Water Flasks end up at the bottom."""
    rows = []
    for key, uses in USES.items():
        if counts.get(key):
            name = next(n for n in uses[0][0]['items'] if item_key(n) == key)
            rows.append((name, counts[key], uses))
    return sorted(rows, key=lambda r: (len(r[2]), r[0].lower()))


def use(n):
    return 'Mentioned' if not n else 'Hand in' + (f' ×{n}' if n > 1 else '')


class CatalogPages:
    """Adds both pages to the Quests tab's notebook. on_track(quest title) opens a quest's steps in the tracker."""

    def __init__(self, nb, make_tree, on_track):
        self.nb, self.on_track = nb, on_track
        self.classes, self.counts, self.icon = [], {}, lambda item: ''   # icon is set by the app
        self.order, self.reverse, self._later = 'name', False, None
        self._browser(make_tree)
        self._held(make_tree)
        self.refresh()

    def _browser(self, make_tree):
        self.page = page = ttk.Frame(self.nb, padding=(8, 8, 8, 4))
        self.nb.add(page, text='All quests')
        bar = ttk.Frame(page)
        bar.pack(fill='x', pady=(0, 6))
        ttk.Label(bar, text='Search').pack(side='left', padx=(0, 6))
        self.text, self.cls = tk.StringVar(), tk.StringVar(value=MINE)
        self.zone, self.level = tk.StringVar(value=ANY_ZONE), tk.StringVar(value=ANY_LEVEL)
        self.only_held = tk.BooleanVar()
        ttk.Entry(bar, textvariable=self.text, width=26).pack(side='left')
        classes = sorted({c for q in CATALOG for c in q['classes']})
        zones = sorted({q['zone'] for q in CATALOG if q['zone']}, key=lambda z: z.removeprefix('The '))
        for var, values, w in ((self.cls, [MINE, ANY_CLASS, *classes], 14), (self.zone, [ANY_ZONE, *zones], 23),
                               (self.level, list(LEVELS), 12)):
            box = ttk.Combobox(bar, textvariable=var, values=values, width=w, state='readonly')
            box.pack(side='left', padx=(8, 0))
            box.bind('<<ComboboxSelected>>', lambda e: (e.widget.selection_clear(), self.fill_quests()))
        ttk.Checkbutton(bar, text='I hold an item for it', variable=self.only_held, command=self.fill_quests).pack(
            side='left', padx=(10, 0))
        self.count = ttk.Label(bar, style='Status.TLabel')
        self.count.pack(side='right')
        self.text.trace_add('write', lambda *a: self._typed())

        pair = ttk.PanedWindow(page, orient='horizontal')
        pair.pack(fill='both', expand=True)
        fr, self.quests = make_tree(pair, ('Level', 'Zone', 'Held'), (50, 150, 45), ('Quest', 250))
        pair.add(fr, weight=1)
        for col, key in (('#0', 'name'), ('Level', 'level'), ('Zone', 'zone'), ('Held', 'held')):
            self.quests.heading(col, command=lambda key=key: self.sort(key))
        self.quests.bind('<<TreeviewSelect>>', lambda e: self.show())
        right = ttk.Frame(pair, padding=(12, 0, 0, 0))
        pair.add(right, weight=1)
        self.title = ttk.Label(right, style='Title.TLabel', wraplength=520, justify='left')
        self.title.pack(anchor='w')
        btns = ttk.Frame(right)
        btns.pack(anchor='w', pady=(4, 6))
        self.track = ttk.Button(btns, command=lambda: self.on_track(self.picked()))
        self.wiki = ttk.Button(btns, text='Open wiki page', command=lambda: webbrowser.open(url(self.picked())))
        self.wiki.pack(side='left')
        self.facts = ttk.Frame(right)
        self.facts.pack(fill='x', pady=(0, 6))
        fr, self.items = make_tree(right, ('Use', 'Held'), (120, 55), ("Items on the quest's page", 260))
        self.items.tag_configure('held', foreground=GOOD)
        fr.pack(fill='both', expand=True)

    def _held(self, make_tree):
        page = ttk.Frame(self.nb, padding=(8, 8, 8, 4))
        self.nb.add(page, text='Items you hold')
        self.note = ttk.Label(page, style='Status.TLabel', wraplength=1000, justify='left')
        self.note.pack(anchor='w', pady=(0, 6))
        pair = ttk.PanedWindow(page, orient='horizontal')
        pair.pack(fill='both', expand=True)
        fr, self.bag = make_tree(pair, ('Held', 'Quests'), (50, 60), ('Item', 260))
        pair.add(fr, weight=1)
        fr, self.uses = make_tree(pair, ('Use', 'Level', 'Zone', 'Classes'), (120, 50, 150, 180), ('Quests that name it', 250))
        self.uses.tag_configure('mine', foreground=ACCENT)
        pair.add(fr, weight=2)
        self.bag.bind('<<TreeviewSelect>>', lambda e: self.show_uses())
        self.uses.bind('<Double-1>', lambda e: self.uses.identify_row(e.y) and self.open(self.uses.identify_row(e.y)))

    # ---- data in ----
    def update(self, classes, counts):
        self.classes, self.counts = list(classes), counts
        self.refresh()

    def refresh(self):
        self.fill_quests()
        rows = held_rows(self.counts)
        self.note.config(text=(
            f'{len(rows)} items you hold are named on a quest\'s page on the wiki. Orange = your classes can do it. '
            'Double-click a quest to open it. "Mentioned" can also mean a key, a reward of an earlier step or advice: '
            'check the wiki page before you hand it in or sell it.') if self.counts else
            'Type /outputfile inventory in game to see which of your items quests use.')
        fill(self.bag, [(item_key(n), '', n, (held, len(uses)), 'item') for n, held, uses in rows], self.icon)
        if rows and not self.bag.selection():
            self.bag.selection_set(item_key(rows[0][0]))
        self.show_uses()

    # ---- all quests ----
    def _typed(self):
        if self._later:
            self.page.after_cancel(self._later)
        self._later = self.page.after(200, self.fill_quests)

    def sort(self, key):
        self.reverse = key == self.order and not self.reverse if key != 'held' else True
        self.order = key
        self.fill_quests()

    def fill_quests(self):
        self._later = None
        cls = {MINE: self.classes, ANY_CLASS: []}.get(self.cls.get(), [self.cls.get()])
        found = search(self.text.get(), cls, None if self.zone.get() == ANY_ZONE else self.zone.get(),
                       LEVELS[self.level.get()], self.counts if self.only_held.get() else None)
        held = {q['name']: len(held_items(q, self.counts)) for q in found}
        found.sort(key=lambda q: held[q['name']] if self.order == 'held' else
                   q[self.order].lower() if self.order != 'level' else q['level'], reverse=self.reverse)
        fill(self.quests, [(q['name'], '', q['name'], (q['level'] or '', q['zone'], held[q['name']] or ''), '') for q in found])
        self.count.config(text=f'{len(found)} of {len(CATALOG)} quests')
        if found and not self.quests.selection():
            self.quests.selection_set(found[0]['name'])
        self.show()

    def picked(self):
        return next(iter(self.quests.selection()), None)

    def open(self, title):
        """Show one quest in 'All quests', whatever the filters were."""
        for var, v in ((self.cls, ANY_CLASS), (self.zone, ANY_ZONE), (self.level, ANY_LEVEL), (self.only_held, False),
                       (self.text, '')):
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
        self.track.pack_forget()
        q = BY_TITLE.get(self.picked())
        self.title.config(text=q['name'] if q else 'No quest matches')
        self.wiki.config(state='normal' if q else 'disabled')
        if not q:
            return fill(self.items, [])
        steps = sum(len(p['steps']) for p in q['parts'])
        if steps:
            self.track.config(text=f'Track its {steps} steps' if steps > 1 else 'Track its step')
            self.track.pack(side='left', padx=(0, 6), before=self.wiki)
        rows = [('Quest giver', ' · '.join(x for x in (q['giver'], q['zone']) if x)), ('Level', str(q['level'] or '')),
                ('Classes', q['who'] or ', '.join(q['classes'])), ('Faction', q['faction']), ('Other zones', q['zones']),
                ('Reward', '\n'.join(q['reward'])), ('Era', q['era']),
                ('Steps', '' if steps else 'No checklist on the wiki: open its page for the walkthrough.')]
        for i, (k, v) in enumerate((k, v) for k, v in rows if v):
            ttk.Label(self.facts, text=k, style='Status.TLabel').grid(row=i, column=0, sticky='nw', padx=(0, 12))
            ttk.Label(self.facts, text=v, wraplength=430, justify='left').grid(row=i, column=1, sticky='w')
        items = sorted(q['items'].items(), key=lambda x: (not self.counts.get(item_key(x[0])), not x[1], x[0].lower()))
        fill(self.items, [(n, '', n, (use(k), self.counts.get(item_key(n), '')), 'item') for n, k in items], self.icon)
        for n in held_items(q, self.counts):
            self.items.item(n, tags=('item', 'held'))

    # ---- items you hold ----
    def show_uses(self):
        key = next(iter(self.bag.selection()), None)
        uses = sorted(USES.get(key, ()), key=lambda u: (not can_do(u[0], self.classes), not u[1], u[0]['name'].lower()))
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
    assert url("Unsar's Glory") == "https://eqlwiki.com/Unsar%27s_Glory"
    print('ok')
