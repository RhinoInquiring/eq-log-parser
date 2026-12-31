"""Quests tab pages 'My quests' (those with a checklist, and those you completed) and 'Items you hold' (what in your inventory
export is named on a quest's page). All quests are on EQL Lookup. Facts come from quest_catalog.py."""
import re
import tkinter as tk
import webbrowser
from datetime import datetime
from tkinter import ttk
from urllib.parse import quote

from dbtab import fill
from epic import CLASSES, PLACES, item_key, where_text, zone_key
from lookup import SITE, open_page, open_quests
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


def open_list(kind):
    webbrowser.open(f'{SITE}/{kind}')


def when(t, now=None):
    d, now = datetime.fromtimestamp(t), now or datetime.now()
    return d.strftime('%H:%M') if d.date() == now.date() else d.strftime('%b %d')


def use(n):
    return 'Mentioned' if not n else 'Hand in' + (f' ×{n}' if n > 1 else '')


class CatalogPages:
    """Adds both pages to the Quests tab's notebook. The Quests tab puts its walkthrough pages in self.pages;
    status(quest title) -> None without a checklist, else {'done', 'total', 'achieved', 'tracked'}; on_show()
    is called when the quest shown changes. Call refresh() once those pages are there."""

    def __init__(self, nb, make_tree, status, on_show):
        self.nb, self.status, self.on_show, self.shown = nb, status, on_show, None
        self.classes, self.counts, self.icon = [], {}, lambda item: ''   # icon is set by the app
        self.where, self.places = {}, None   # item key -> {(place, spot): how many}; what the place buttons were drawn for
        self.open_item = lambda name: None   # shows it in the My items tab; set by the app
        self.open_quest = lambda title: None   # its checklist, or its page on EQL Lookup; set by the app
        self.completed = lambda title: ''   # how we know a quest is finished, or ''; set by the Quests tab
        self.complete = lambda title: None   # marks it as completed, or takes the mark off; set by the Quests tab
        self.loot, self.item = [], None   # recent_loot(); key of the item whose quests are shown
        self.here = None   # the zone you are in, as the log names it
        self.order, self.reverse, self._later = 'name', False, None
        self._mine(make_tree)
        self._held(make_tree)

    def _mine(self, make_tree):
        self.page = page = ttk.Frame(self.nb, padding=(8, 8, 8, 4))
        self.nb.add(page, text='My quests')
        bar = ttk.Frame(page)
        bar.pack(fill='x', pady=(0, 6))
        ttk.Label(bar, text='Search').pack(side='left', padx=(0, 6))
        self.text = tk.StringVar()
        ttk.Entry(bar, textvariable=self.text, width=26).pack(side='left')
        ttk.Button(bar, text='All quests on EQL Lookup', command=lambda: open_list('quests')).pack(side='left', padx=(10, 0))
        self.in_zone = ttk.Button(bar, text='Quests in my zone', state='disabled', command=lambda: open_quests(zone=self.here))
        self.in_zone.pack(side='left', padx=(6, 0))
        self.for_me = ttk.Button(bar, text='Quests for my classes', state='disabled', command=lambda: open_quests(classes=[a for a, c in CLASSES.items() if c in self.classes]))
        self.for_me.pack(side='left', padx=(6, 0))
        self.count = ttk.Label(bar, style='Status.TLabel')
        self.count.pack(side='right')
        self.text.trace_add('write', lambda *a: self._typed())

        pair = ttk.PanedWindow(page, orient='horizontal')
        pair.pack(fill='both', expand=True)
        fr, self.quests = make_tree(pair, ('Level', 'Zone', 'Held', 'Steps'), (45, 140, 45, 75), ('Quest', 240))
        pair.add(fr, weight=0)   # the walkthrough gives way, not the last column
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
        self.site = ttk.Button(self.btns, text='Open on EQL Lookup', command=lambda: open_page('quest', self.picked()))
        self.site.pack(side='left')
        self.reqs = ttk.Frame(right)   # filled by the Quests tab: achievements and faction needs, checked against yours
        self.reqs.pack(fill='x', pady=(0, 6))
        self.no_steps = ttk.Label(right, style='Status.TLabel', text='It has no checklist here: its page on EQL Lookup says how it goes.')
        self.pages = ttk.Notebook(right)
        self.pages.pack(fill='both', expand=True)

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
        self.uses.tag_configure('complete', foreground=GOOD)
        pair.add(fr, weight=2)
        self.recent.bind('<<TreeviewSelect>>', lambda e: self.pick_item(self.recent, self.bag))
        self.bag.bind('<<TreeviewSelect>>', lambda e: self.pick_item(self.bag, self.recent))
        self.recent.bind('<Double-1>', self._item_opened)
        self.bag.bind('<Double-1>', self._item_opened)
        self.uses.bind('<Double-1>', lambda e: self.uses.identify_row(e.y) and self.open_quest(self.uses.identify_row(e.y)))
        self.uses.bind('<Button-3>', self._uses_menu)

    def _item_opened(self, e):
        if iid := e.widget.identify_row(e.y):
            self.open_item(e.widget.item(iid, 'text').strip())

    def _uses_menu(self, e):
        if title := self.uses.identify_row(e.y):
            self.uses.selection_set(title)
            m = tk.Menu(self.uses, tearoff=0)
            m.add_command(label='Open on EQL Lookup', command=lambda: open_page('quest', title))
            if (how := self.completed(title)) in ('', 'you'):
                m.add_command(label='I have not completed it' if how else 'I completed it', command=lambda: (self.complete(title), self.show_uses()))
            m.tk_popup(e.x_root, e.y_root)

    # ---- data in ----
    def update(self, classes, counts, where=None):
        self.classes, self.counts, self.where = list(classes), counts, where or {}
        self.for_me.config(state='normal' if self.classes else 'disabled')
        self.refresh()

    def set_zone(self, zone):
        """Called every tick with the zone you are in."""
        if zone != self.here:
            self.here = zone
            self.in_zone.config(state='normal' if zone else 'disabled')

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
            'Green = you completed it. Double-click a quest or an item to open it. "Mentioned" can also mean a key, a reward of an earlier step or advice: '
            'check its page before you hand it in or sell it.') if self.counts else
            'Type /outputfile inventory in game to see which of your items quests use.')
        self.fill_bag()
        self.fill_recent()
        if not self.counts.get(self.item):   # nothing picked yet, or it left your bags
            self.item = next(iter([*self.recent.get_children(), *self.bag.get_children()]), None)
        self.show_uses()

    # ---- my quests ----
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
        words = self.text.get().lower().split()
        found, st, over = [], {}, set()
        for q in CATALOG:
            n = q['name']
            s, done = self.status(n), self.completed(n)
            if (s or done) and all(w in q['text'] for w in words):
                found.append(q)
                st[n] = s
                if done:
                    over.add(n)
        held = {q['name']: len(held_items(q, self.counts)) for q in found}
        part = {n: 2 if n in over else s['done'] / s['total'] for n, s in st.items()}
        found.sort(key={'held': lambda q: held[q['name']], 'steps': lambda q: part[q['name']], 'level': lambda q: q['level']}.get(
            self.order, lambda q: q[self.order].lower()), reverse=self.reverse)
        # on top whatever the column sorted by: the tracked quest, then quests for your classes
        found.sort(key=lambda q: (not (st[q['name']] and st[q['name']]['tracked']), not can_do(q, self.classes), class_rank(q, self.classes)))
        rows = []
        for q in found:
            s = st[q['name']]
            tag = 'complete' if q['name'] in over else 'tracked' if s['tracked'] else 'started' if s['done'] else ''
            rows.append((q['name'], '', ('▶ ' if s and s['tracked'] else '') + q['name'], (
                q['level'] or '', q['zone'], held[q['name']] or '', '✓ done' if q['name'] in over else f'{s["done"]}/{s["total"]}'), tag))
        fill(self.quests, rows)
        self.count.config(text=f'{len(found)} quests with a checklist or completed by you' + (', your classes first' if self.classes else ''))
        if found and not self.quests.selection():
            self.quests.selection_set(found[0]['name'])
        self.show()

    def picked(self):
        return next(iter(self.quests.selection()), None)

    def open(self, title):
        """Show one quest in 'My quests', whatever was searched for. False if it is not there."""
        self.text.set('')
        if self._later:
            self.page.after_cancel(self._later)
        self.fill_quests()
        if not self.quests.exists(title):
            return False
        self.quests.selection_set(title)
        self.quests.see(title)
        self.nb.select(self.page)
        self.show()
        return True

    def show(self):
        self.shown = self.picked()
        self.on_show()
        self.title.config(text=self.shown or 'No quest matches')
        self.site.config(state='normal' if self.shown else 'disabled')
        self.no_steps.pack_forget()
        self.pages.pack_forget()
        if self.shown and self.status(self.shown):
            self.pages.pack(fill='both', expand=True)
        elif self.shown:
            self.no_steps.pack(anchor='w', pady=8)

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
                          'complete' if self.completed(q['name']) else 'mine' if self.classes and can_do(q, self.classes) else '') for q, n in uses])


if __name__ == '__main__':
    assert len(BY_TITLE) == len(CATALOG) > 800
    q = BY_TITLE['Honey Mead for Trumpy']
    assert q['items'] == {'Honey Mead': 4} and use(4) == 'Hand in ×4' and use(1) == 'Hand in' and use(0) == 'Mentioned'
    sky = BY_TITLE['Bard Plane of Sky Tests']
    assert can_do(sky, ['Bard']) and not can_do(sky, ['Monk']) and held_items(sky, {'wind rune meda': 1}) and not held_items(sky, {'torch': 1})
    rows = held_rows({'bone chips': 9, 'undead dragon sinew': 1, 'no such item': 1})
    assert [r[:2] for r in rows] == [('Undead Dragon Sinew', 1), ('Bone Chips', 9)] and len(rows[1][2]) > 5
    at = {'bone chips': {('Bags', 'Bag 1'): 2, ('Bank', 'Bank 1'): 4, ('Bank', 'Bank 3'): 5}, 'pearl': {('Worn', 'Worn'): 1}}
    assert held_in(at, 'Bank') == {'bone chips': 9} and held_in(at, 'Worn') == {'pearl': 1} and not held_in(at, 'Key ring')
    assert [class_rank(sky, c) for c in (['Bard'], ['Bard', 'Monk'], ['Monk'], [])] == [0, 0, 2, 2] and class_rank(q, ['Bard']) == 2
    assert class_rank(BY_TITLE['The Torrid Corruptor'], ['Paladin']) == 1   # Paladin, Shadowknight
    assert not any(class_rank(x, ['Warrior']) < 2 for x in CATALOG if x['who'].lower().startswith('all except'))
    assert zone_keys('Kelethin') == zone_keys('The Greater Faydark') and zone_keys('West Karana') == zone_keys('The Western Plains of Karana')
    assert zone_keys('Halas, The Feerrott') == {'halas', 'feerrott'} and zone_keys('Kaladim') > zone_keys('South Kaladim')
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
