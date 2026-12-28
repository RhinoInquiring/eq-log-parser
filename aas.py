"""The AAs tab: abilities from the game's own list, points gained per hour and what you bought.

The game has no AA export. '/alternateadv list' prints every ability to the log without its rank: one with a next rank
is there twice (the rank you own, then the next), one that is maxed or not bought at all is there once. Only a purchase
or a use in the log tells those two apart.
"""
import time
import tkinter as tk
from tkinter import ttk

MIN_HOURS = 0.1   # no per-hour rate before that, like the dashboard's
KINDS = [('next', 'Owned, with a next rank'), ('owned', 'Owned, no next rank listed'),
         ('either', 'Maxed or not bought (the game lists both the same way)'), ('reborn', 'Reincarnation')]


def rate(points, seconds):
    """Points per hour, or None when the time is too short to say."""
    return points / (seconds / 3600) if seconds >= MIN_HOURS * 3600 else None


def table(listed, listed_t, buys, used):
    """[{'name', 'kind' (see KINDS), 'rank' or None, 'cost' of the next rank or None, 'since' the list bought?, 'text'}] in the list's order."""
    rank, since = {}, set()
    for t, name, n, _ in buys:
        if name is None:
            rank.clear()
        elif n:
            rank[name] = n
        else:
            rank.pop(name, None)
        if t > listed_t:
            since |= {name} if name else {r[1] for r in listed}
    by = {}
    for _, name, text, cost in listed:
        by.setdefault(name, []).append((text, cost))
    out = []
    for name, rows in by.items():
        kind = ('reborn' if 'Reincarnation' in name else 'next' if len(rows) > 1
                else 'owned' if name in rank or name in used else 'either')
        text = rows[0][0] + (f'\n\nNext rank:\n{rows[-1][0]}' if len(rows) > 1 else '')
        out.append({'name': name, 'kind': kind, 'rank': rank.get(name), 'since': name in since, 'text': text,
                    'cost': rows[-1][1] if kind == 'next' and name not in since else None})
    return out


class AATab:
    def __init__(self, parent, make_tree, lock, copy):
        """copy(command, button) puts it on the clipboard."""
        self.lock, self.stamp, self.rows, self.unspent = lock, None, [], None
        self.frame = f = ttk.Frame(parent, padding=(12, 8))
        head = ttk.Frame(f)
        head.pack(fill='x')
        ttk.Label(head, style='Title.TLabel', text='AAs').pack(side='left', padx=(0, 14))
        self.points = ttk.Label(head)
        self.points.pack(side='left')
        self.find = tk.StringVar()
        ttk.Entry(head, textvariable=self.find, width=24).pack(side='right')
        ttk.Label(head, text='Find an ability', style='Status.TLabel').pack(side='right', padx=(0, 6))
        self.find.trace_add('write', lambda *_: self.redraw())
        line = ttk.Frame(f)
        line.pack(fill='x', pady=(4, 8))
        cmd = ttk.Button(line, text='Copy /alternateadv list', takefocus=False, command=lambda: copy('/alternateadv list', cmd))
        cmd.pack(side='left', padx=(0, 10))
        self.sub = ttk.Label(line, style='Status.TLabel')
        self.sub.pack(side='left')
        pair = ttk.PanedWindow(f, orient='horizontal')
        pair.pack(fill='both', expand=True)
        fr, self.tree = make_tree(pair, ('Rank', 'Next costs'), (70, 90), ('Ability', 330))
        pair.add(fr, weight=1)
        self.tree.tag_configure('can', foreground='#7fc98f')
        self.tree.bind('<<TreeviewSelect>>', lambda e: self.pick())
        right = ttk.Frame(pair, padding=(16, 0, 0, 0))
        pair.add(right, weight=1)
        self.title = ttk.Label(right, style='Title.TLabel', text='Pick an ability')
        self.title.pack(anchor='w')
        self.text = ttk.Label(right, justify='left')
        self.text.pack(anchor='w', fill='x', pady=(4, 12))
        right.bind('<Configure>', lambda e: self.text.config(wraplength=max(200, e.width - 24)))
        ttk.Label(right, style='Section.TLabel', text='POINTS PER SESSION').pack(anchor='w')
        fr, self.sess = make_tree(right, ('Played', 'AAs', 'AA / hour'), (80, 60, 80), ('Session', 170))
        fr.pack(fill='both', expand=True, pady=(2, 12))
        ttk.Label(right, style='Section.TLabel', text='BOUGHT').pack(anchor='w')
        fr, self.bought = make_tree(right, ('Rank', 'Cost', 'When'), (55, 55, 105), ('Ability', 170))
        fr.pack(fill='both', expand=True, pady=(2, 0))

    def update(self, p, now):
        """Called every tick; redraws when something changed or a minute passed, if the tab is on screen."""
        stamp = (id(p), len(p.aa_gains), len(p.aa_buys), p.aa_list_t, len(p.aa_list), len(p.used), p.classes, int(now // 60))
        if not self.frame.winfo_ismapped() or stamp == self.stamp:
            return
        self.stamp = stamp
        with self.lock:
            self.rows = table(p.aa_list, p.aa_list_t, p.aa_buys, p.used)
            self.unspent, buys, listed = p.aa_unspent, p.aa_buys[:], p.aa_list_t
            other = p.aa_list_classes != p.classes
            total = sum(g[1] for g in p.aa_gains)
            spans = [(s.start, s.end, p.aa_in([(s.start, s.end)])) for s in p.sessions]
        when = lambda t: time.strftime('%b %d %H:%M', time.localtime(t))
        a, b, got = spans[-1] if spans else (0, 0, 0)
        r = rate(got, b - a)
        self.points.config(text='  ·  '.join([
            'Unspent: not known yet' if self.unspent is None else f'{self.unspent:,} unspent',
            f'{got:,} this session' + ('' if r is None else f' ({r:.1f} per hour)'), f'{total:,} in this log']))
        if not listed:
            text = 'Type it in game once: the log then has every ability, its text and its cost.'
        else:
            text = f'Your list of {when(listed)}.'
            if other:
                text += '  Your classes have changed since: type it again.'
            elif any(x['since'] for x in self.rows):
                text += '  You bought some since: type it again for their next cost.'
        self.sub.config(text=text)
        self.sess.delete(*self.sess.get_children())
        for a, b, n in reversed(spans):
            if n:
                r = rate(n, b - a)
                m = int(b - a) // 60
                self.sess.insert('', 'end', text=' ' + when(a), values=(f'{m // 60}h {m % 60:02}m', f'{n:,}', '—' if r is None else f'{r:.1f}'))
        self.bought.delete(*self.bought.get_children())
        for t, name, n, cost in reversed(buys):
            self.bought.insert('', 'end', text=' ' + (name or 'All abilities'),
                               values=(n or ('refunded' if name else 'reset'), cost if name else '', when(t)))
        self.redraw()

    def redraw(self):
        tv, find = self.tree, self.find.get().strip().lower()
        opened, sel, top = {k: tv.item(k, 'open') for k in tv.get_children()}, tv.selection(), tv.yview()[0]
        tv.delete(*tv.get_children())
        for kind, label in KINDS:
            rows = [r for r in self.rows if r['kind'] == kind and (find in r['name'].lower() or find in r['text'].lower())]
            if rows:
                tv.insert('', 'end', iid=kind, text=f' {label}  ·  {len(rows)}', tags=('visit',),
                          open=bool(find or opened.get(kind, kind != 'reborn')))
            for r in sorted(rows, key=lambda r: r['name']):
                can = r['cost'] and r['cost'] <= (self.unspent or 0)   # what costs 0 points comes some other way
                tv.insert(kind, 'end', iid='a:' + r['name'], text=r['name'], tags=('can',) if can else (),
                          values=(r['rank'] or '', '' if r['cost'] is None else r['cost']))
        tv.selection_set([i for i in sel if tv.exists(i)])
        tv.yview_moveto(top)
        self.pick()

    def pick(self):
        name = next(iter(self.tree.selection()), '')[2:]
        r = next((r for r in self.rows if r['name'] == name), None)
        self.title.config(text=r['name'] if r else 'Pick an ability')
        self.text.config(text=r['text'] if r else 'Green: you have the points for its next rank. Ranks show once you buy one with the log on.')


if __name__ == '__main__':
    L = [[1, 'Might', 'By 5%.', 3], [1, 'Might', 'By 7%.', 4], [2, 'Hop', 'Hops.', 2], [3, 'Smithing', 'Fewer fails.', 2],
         [4, 'Call', 'Calls.', 0], [5, 'Class Reincarnation: Bard', 'Bard.', 0]]
    T = lambda buys, used=(): {r['name']: (r['kind'], r['rank'], r['cost'], r['since']) for r in table(L, 10, buys, used)}
    t = T([(1, 'Might', 2, 3), (2, 'Hop', 1, 2)], {'Call'})
    assert t == {'Might': ('next', 2, 4, False), 'Hop': ('owned', 1, None, False), 'Smithing': ('either', None, None, False),
                 'Call': ('owned', None, None, False), 'Class Reincarnation: Bard': ('reborn', None, None, False)}, t
    assert T([(11, 'Might', 3, 4)])['Might'] == ('next', 3, None, True)   # bought after the list: its next cost is not known
    assert T([(1, 'Hop', 1, 2), (2, 'Hop', 0, -2)])['Hop'] == ('either', None, None, False)
    assert T([(1, 'Hop', 1, 2), (12, None, 0, 0)])['Hop'] == ('either', None, None, True)
    assert table(L, 10, [], ())[0]['text'] == 'By 5%.\n\nNext rank:\nBy 7%.' and rate(3, 7200) == 1.5 and rate(1, 60) is None
    print('ok')
