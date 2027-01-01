"""Quests tab pages 'Quests' (yours, all of them, those in your zone or for your classes) and 'Items you hold' (what in your inventory
export is named on a quest's page). What the quests are comes from EQL Lookup: see lookup.Data."""
import re
import tkinter as tk
import webbrowser
from datetime import datetime
from tkinter import ttk

from dbtab import fill
from epic import CLASSES, PLACES, item_key, where_text
from lookup import data, find, open_page, row, site, site_button, site_menu, zone_keys

MINE, EVERY, ZONE, CLASS = 'My quests', 'All quests', 'In my zone', 'For my classes'
ACCENT, GOOD = '#e0a84e', '#4fbf6a'


def can_do(q, classes):
    """No classes given, or none stated on the site, counts as yes."""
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
    for key, uses in data().uses.items():
        if counts.get(key):
            rows.append((item_name(key), counts[key], uses))
    return sorted(rows, key=lambda r: (len(r[2]), r[0].lower()))


def recent_loot(sessions, limit=30):
    """[(item key, when)] of the items you looted and kept that a quest names, newest first, each item once.
    sessions = Parser.sessions, oldest first."""
    out, uses = {}, data().uses
    for s in reversed(sessions):
        for t, item, _, _, kept in reversed(s.loot):
            key = item_key(item)
            if kept and key in uses and key not in out:
                out[key] = t
                if len(out) == limit:
                    return list(out.items())
    return list(out.items())


def item_name(key):
    return next(n for n in data().uses[key][0][0]['items'] if item_key(n) == key)


def open_list(kind):
    webbrowser.open(f'{site()}/{kind}')


def when(t, now=None):
    d, now = datetime.fromtimestamp(t), now or datetime.now()
    return d.strftime('%H:%M') if d.date() == now.date() else d.strftime('%b %d')


def use(n):
    return 'Mentioned' if not n else 'Hand in' + (f' ×{n}' if n > 1 else '')


class CatalogPages:
    """Adds both pages to the Quests tab's notebook. The Quests tab puts its walkthrough pages in self.pages;
    status(quest title) -> None if you do not track it, else {'done', 'total', 'tracked': in the overlay?}; on_show()
    is called when the quest shown changes. Call refresh() once those pages are there."""

    def __init__(self, nb, make_tree, status, on_show):
        self.nb, self.status, self.on_show, self.shown = nb, status, on_show, None
        self.classes, self.counts, self.icon = [], {}, lambda item: ''   # icon is set by the app
        self.where, self.places = {}, None   # item key -> {(place, spot): how many}; what the place buttons were drawn for
        self.open_item = lambda name: None   # shows it in the My items tab; set by the app
        self.open_quest = lambda title: None   # shows it in the Quests page; set by the app
        self.page_of = lambda title: None   # your copy of a tracked quest's page; set by the app
        self.tracked = self.marked = lambda: ()   # titles of the quests you track, and of those you marked as completed; set by the Quests tab
        self.completed = lambda title: ''   # how we know a quest is finished, or ''; set by the Quests tab
        self.complete = lambda title: None   # marks it as completed, or takes the mark off; set by the Quests tab
        self.loot, self.item = [], None   # recent_loot(); key of the item whose quests are shown
        self.here = None   # the zone you are in, as the log names it
        self.order, self.reverse, self._later = 'name', False, None
        self._mine(make_tree)
        self._held(make_tree)

    def _mine(self, make_tree):
        self.page = page = ttk.Frame(self.nb, padding=(8, 8, 8, 4))
        self.nb.add(page, text='Quests')
        bar = ttk.Frame(page)
        bar.pack(fill='x', pady=(0, 6))
        ttk.Label(bar, text='Find any quest').pack(side='left', padx=(0, 6))
        self.text = tk.StringVar()
        ttk.Entry(bar, textvariable=self.text, width=26).pack(side='left')
        self.view, self.views = tk.StringVar(value=MINE), {}   # which quests the table has
        for n, v in enumerate((MINE, EVERY, ZONE, CLASS)):
            self.views[v] = w = ttk.Radiobutton(bar, text=v, value=v, variable=self.view, command=self._view)
            w.pack(side='left', padx=(6 if n else 14, 4))
        self.views[ZONE].config(state='disabled')
        self.views[CLASS].config(state='disabled')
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
        self.site = site_button(self.btns, lambda: ('quest', self.picked()))
        self.site.pack(side='left')
        self.reqs = ttk.Frame(right)   # filled by the Quests tab: achievements and faction needs, checked against yours
        self.reqs.pack(fill='x', pady=(0, 6))
        self.note_steps = ttk.Label(right, style='Status.TLabel')   # instead of the steps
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
            sub = tk.Menu(m, tearoff=0)
            site_menu(sub, lambda: ('quest', title))
            m.add_cascade(label='Open on', menu=sub)
            if (how := self.completed(title)) in ('', 'you'):
                m.add_command(label='I have not completed it' if how else 'I completed it', command=lambda: (self.complete(title), self.show_uses()))
            m.tk_popup(e.x_root, e.y_root)

    # ---- data in ----
    def update(self, classes, counts, where=None):
        self.classes, self.counts, self.where = list(classes), counts, where or {}
        self.views[CLASS].config(state='normal' if self.classes else 'disabled')
        self.refresh()

    def set_zone(self, zone):
        """Called every tick with the zone you are in."""
        if zone != self.here:
            self.here = zone
            self.views[ZONE].config(state='normal' if zone else 'disabled')
            if self.view.get() == ZONE:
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
            f'{len(rows)} items you hold are named on a quest\'s page on EQL Lookup. Orange = your classes can do it. '
            'Green = you completed it. Double-click a quest or an item to open it. "Mentioned" can also mean a key, a reward of an earlier step or advice: '
            'check its page before you hand it in or sell it.') if self.counts and data() else
            'EQL Lookup does not answer, trying again every minute: what quests use is not known without it.' if self.counts else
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

    def _view(self):
        self.quests.selection_set(())
        self.fill_quests()
        self.quests.yview_moveto(0)

    def sort(self, key):
        self.reverse = key == self.order and not self.reverse if key not in ('held', 'steps') else True
        self.order = key
        self.fill_quests()

    def fill_quests(self):
        self._later = None
        words, view, every = self.text.get().strip(), self.view.get(), data().quests
        st, over = {}, set()
        mine = {*self.tracked(), *self.marked()}
        pool = [every.get(n) or (row(page, '') if (page := self.page_of(n)) else {
            'name': n, 'text': n.lower(), 'zone': '', 'level': 0, 'classes': [], 'who': '', 'items': {}})   # without the site, or one it does not have
            for n in every.keys() | mine]
        for q in pool:
            st[q['name']] = self.status(q['name'])
            if self.completed(q['name']):
                over.add(q['name'])
        here = zone_keys(self.here or '')
        if view == ZONE:
            pool = [q for q in pool if here & q.get('zones', frozenset())]
        elif view == CLASS:
            pool = [q for q in pool if {*q['classes']} & {*self.classes}]
        elif view == MINE and not words:   # a search looks through all of them
            pool = [q for q in pool if st[q['name']] or q['name'] in over]
        pool.sort(key=lambda q: q['name'].lower())
        found, close = find(words, pool)
        held = {q['name']: len(held_items(q, self.counts)) for q in found}
        part = {n: 2 if n in over else s['done'] / max(1, s['total']) if s else -1 for n, s in st.items()}
        if not words or self.order != 'name' or self.reverse:   # else the best match first
            found.sort(key={'held': lambda q: held[q['name']], 'steps': lambda q: part[q['name']], 'level': lambda q: q['level']}.get(
                self.order, lambda q: q[self.order].lower()), reverse=self.reverse)
        # on top whatever the column sorted by: the quest in the overlay, the others you track, then, of your own, those for your classes
        found.sort(key=lambda q: (not (st[q['name']] and st[q['name']]['tracked']), not st[q['name']]) + (
            (not can_do(q, self.classes), class_rank(q, self.classes)) if view == MINE and not words else ()))
        rows = []
        for q in found:
            s = st[q['name']]
            tag = 'complete' if q['name'] in over else '' if not s else 'tracked' if s['tracked'] else 'started'
            rows.append((q['name'], '', ('▶ ' if s and s['tracked'] else '') + q['name'], (
                q['level'] or '', q['zone'], held[q['name']] or '', '✓ done' if q['name'] in over else f'{s["done"]}/{s["total"] or "?"}' if s else ''), tag))
        fill(self.quests, rows)
        self.count.config(text='EQL Lookup does not answer, trying again every minute' if not every and (words or view != MINE) else
                          f'{len(found)} quest{"s" * (len(found) != 1)}' + {ZONE: f' in {self.here}', CLASS: ' for your classes'}.get(view, '') + (
                              ' spelled nearly like that' if close and found else '') if words or view != MINE else
                          f'{sum(st[q["name"]] is not None for q in found)} tracked, {len(over)} completed' if found else
                          'No quest tracked yet: find one, then press Track')
        if found and not self.quests.selection():
            self.quests.selection_set(found[0]['name'])
        self.show()

    def picked(self):
        return next(iter(self.quests.selection()), None)

    def open(self, title):
        """Show one quest in the table, whatever was searched for. False if it is not there."""
        self.view.set(MINE)
        if self.status(title) or self.completed(title):
            self.text.set('')
        elif title in data().quests:
            self.text.set(title)
        else:
            return False
        if self._later:
            self.page.after_cancel(self._later)
        self.fill_quests()
        self.quests.selection_set(title)
        self.quests.see(title)
        self.nb.select(self.page)
        self.show()
        return True

    def show(self):
        self.shown = self.picked()
        self.title.config(text=self.shown or ('' if not data() and (self.text.get().strip() or self.view.get() != MINE) else 'No quest matches' if self.text.get().strip() or self.view.get() != MINE else 'Find a quest and press Track'))
        self.site.config(state='normal' if self.shown else 'disabled')
        self.on_show()

    def say(self, text):
        """A line in place of the steps, '' for the steps."""
        self.note_steps.pack_forget()
        self.pages.pack_forget()
        if text:
            self.note_steps.config(text=text)
            self.note_steps.pack(anchor='w', pady=8)
        elif self.shown:
            self.pages.pack(fill='both', expand=True)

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
        fill(self.recent, [(k, '', item_name(k), (self.counts[k], len(data().uses[k]), when(t)), 'item')
                           for k, t in self.loot if self.counts.get(k)], self.icon)

    def pick_item(self, tv, other):
        """One item is picked across both lists."""
        if tv.selection():
            other.selection_set(())
            self.item = tv.selection()[0]
            self.show_uses()

    def show_uses(self):
        self.uses.heading('#0', text=f'Quests: {item_name(self.item)}' if self.item in data().uses else 'Quests that name it')
        uses = sorted(data().uses.get(self.item, ()), key=lambda u: (not can_do(u[0], self.classes), not u[1], u[0]['name'].lower()))
        fill(self.uses, [(q['name'], '', q['name'], (use(n), q['level'] or '', q['zone'], q['who'] or ', '.join(q['classes'])),
                          'complete' if self.completed(q['name']) else 'mine' if self.classes and can_do(q, self.classes) else '') for q, n in uses])


if __name__ == '__main__':
    import lookup
    assert held_rows({'bone chips': 9}) == [] == recent_loot([])   # the site did not answer yet
    d = lookup.sample()
    q = d.quests['Honey Mead for Trumpy']
    assert q['items'] == {'Honey Mead': 4} and use(4) == 'Hand in ×4' and use(1) == 'Hand in' and use(0) == 'Mentioned'
    sky = d.quests['Monk Plane of Sky Tests']
    assert can_do(sky, ['Monk']) and not can_do(sky, ['Bard']) and held_items(sky, {'wind rune caza': 1}) and not held_items(sky, {'torch': 1})
    rows = held_rows({'bone chips': 9, 'fleshbound tome': 1, 'no such item': 1})
    assert [r[:2] for r in rows] == [('Fleshbound Tome', 1), ('Bone Chips', 9)] and len(rows[1][2]) > 1, rows
    at = {'bone chips': {('Bags', 'Bag 1'): 2, ('Bank', 'Bank 1'): 4, ('Bank', 'Bank 3'): 5}, 'pearl': {('Worn', 'Worn'): 1}}
    assert held_in(at, 'Bank') == {'bone chips': 9} and held_in(at, 'Worn') == {'pearl': 1} and not held_in(at, 'Key ring')
    assert [class_rank(sky, c) for c in (['Monk'], ['Bard', 'Monk'], ['Bard'], [])] == [0, 0, 2, 2] and class_rank(q, ['Bard']) == 2
    class S:
        def __init__(self, *loot): self.loot = loot
    old, new = S((1, 'Fleshbound Tome', 'x', 1, True), (2, 'Bone Chips', 'x', 2, True)), S((3, 'Pearl', 'x', 1, False), (4, 'No Such', 'x', 1, True),
                                                                               (5, 'Honey Mead +2', 'x', 1, True), (6, 'Bone Chips', 'x', 1, True))
    assert recent_loot([old, new]) == [('bone chips', 6), ('honey mead', 5), ('fleshbound tome', 1)]   # sold / no quest: left out
    assert recent_loot([old, new], 1) == [('bone chips', 6)]
    day = datetime(2026, 12, 22, 21, 5)
    assert when(day.timestamp(), day) == '21:05' and when(day.timestamp(), datetime(2026, 12, 23)) == 'Dec 22'
    print('ok')
