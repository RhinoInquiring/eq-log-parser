"""The Raids tab: every raid boss, the difficulties you killed it at since the weekly reset, and your last kill.
And the raid bosses overlay: who is left in the raid you are in.

The bosses are those of the game's achievements export, the kills those of the database (mobdb.py). The log never states
a raid boss's lockout, so the week is worked out from the clock. The default, Tuesday 8:00 Pacific, is what players
report and not confirmed: it can be changed in the tab.
"""
import calendar
import re
import time
import tkinter as tk
from tkinter import ttk

from mobdb import MODE_SQL, TIERS, named_mobs
from helpdoc import open_help
from overlay import ACCENT, BOLD, CARD, DIM, FG, FONT, HEAD, HEAD_BG, HEAL, PAD, SMALL, Overlay, clip, load_cfg, save_cfg

DAY = 86400
DAYS = ('Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday')
# achievement -> the name it dies under, where they differ. The Looters are five mobs: the chest comes with the Scoundrel's death
ALIAS = {'innoruuk': 'innoruuktheprinceofhate', 'queenvelazudizok': 'queenvelazuldizok',
         'drolvarglooters': 'drolvargscoundrel'}
LOOTERS = {'drolvargbrute', 'drolvargmender', 'drolvargshocktrooper', 'drolvargtracker'}   # not bosses of their own
COMMAND = '/outputfile achievements'


def key(name):
    """The achievements and the log write the same boss with ' or `, with or without a capital."""
    k = re.sub('[^a-z]', '', name.lower())
    return ALIAS.get(k, k)


def pacific(t):
    """Seconds Pacific time is ahead of UTC. Windows has no time zone list that Python can read."""
    year = time.gmtime(t).tm_year
    sunday = lambda month, n: 1 + (6 - calendar.weekday(year, month, 1)) % 7 + 7 * (n - 1)
    summer = calendar.timegm((year, 3, sunday(3, 2), 10, 0, 0)) <= t < calendar.timegm((year, 11, sunday(11, 1), 9, 0, 0))
    return -(7 if summer else 8) * 3600


def week_start(now, reset=None):
    """The last weekly reset before now. reset = [weekday (0 = Monday), hour] in this computer's time, or None: the default."""
    if reset:
        t = time.localtime(now)
        at = lambda back: time.mktime((t.tm_year, t.tm_mon, t.tm_mday - back, reset[1], 0, 0, 0, 0, -1))
        back = (t.tm_wday - reset[0]) % 7
        return at(back) if at(back) <= now else at(back + 7)
    wall = now + pacific(now)
    s = wall - wall % DAY - (time.gmtime(wall).tm_wday - 1) % 7 * DAY + 8 * 3600
    if s > wall:
        s -= 7 * DAY
    return s - pacific(s + 8 * 3600)


def table(raids, kills, start):
    """raids: [(zone, [(boss, done)])]; kills: [(t, mob, tier, in an instance?)].
    -> [(zone, [{'name', 'done', 'week': {tier: first kill since start}, 'n', 'last'}])]"""
    by = {}
    for t, mob, tier, inst in sorted(kills):
        by.setdefault(key(mob), []).append((t, tier, inst))
    out = []
    for zone, bosses in raids:
        rows = []
        for name, done in bosses:
            ks, week = by.get(key(name), []), {}
            for t, tier, inst in ks:
                if inst and t >= start:   # the open world has no lockout
                    week.setdefault(tier, t)
            rows.append({'name': name, 'done': done, 'week': week, 'n': len(ks), 'last': ks[-1][0] if ks else None})
        out.append((zone, rows))
    return out


def kills(db, char):
    return db.execute("SELECT t, mob, tier, instance OR size != '' FROM kills JOIN visits ON visits.id = visit WHERE char = ?",
                      (char,)).fetchall()


def raid_kills(db, base):
    """([(visit, its start, t, mob)] of every raid in this zone, oldest first, {lower-case named mobs})."""
    return db.execute(f"SELECT v.id, v.start, k.t, k.mob FROM kills k JOIN visits v ON v.id = k.visit WHERE v.base = ? "
                      f"AND {MODE_SQL} = 'raid' ORDER BY v.start, k.t", (base,)).fetchall(), named_mobs(db)


def bosses_left(bosses, rows, named, visit, skip=(), gone=()):
    """(rows of the bosses still up, how many there are) in this visit. bosses: the names the achievements list for the
    zone; the other named mobs are known from the raids you did there before, so a first raid shows only the former.
    skip: keys that are no boss, gone: keys dead without a kill in the log. A row: {'key', 'name', 'left', 'maybe' (not
    there in every raid)}, in the order you killed them last time."""
    names, runs, now = {key(b): b for b in bosses}, {}, {}
    wanted = set(names)
    for v, start, t, mob in rows:
        k = key(mob)
        if k in wanted or mob.lower() in named and k not in LOOTERS:
            names.setdefault(k, mob[0].upper() + mob[1:])
            if v == visit:
                now[k] = now.get(k, 0) + 1
            else:
                runs.setdefault(v, {}).setdefault(k, []).append(t - start)
    need, order = dict.fromkeys(names, 1), {}
    for run in runs.values():
        order.update((k, ts[0]) for k, ts in run.items())
    for k in set(names) - wanted:
        need[k] = min((len(run[k]) for run in runs.values() if k in run), default=1)
    full = [run for run in runs.values() if wanted <= set(run)]   # raids you finished
    names = {k: n for k, n in names.items() if k not in skip}
    out = [{'key': k, 'name': n, 'left': need[k] - now.get(k, 0), 'maybe': k not in wanted and any(k not in run for run in full)}
           for k, n in names.items() if k not in gone and now.get(k, 0) < need[k]]
    return sorted(out, key=lambda r: order.get(r['key'], 1e9)), len(names)


class BossOverlay(Overlay):
    """The bosses left in the raid you are in."""
    KEY = 'boss_overlay'
    ROW_H = 22

    def __init__(self, root, on_close):
        super().__init__(root, '', on_close)
        self.auto = True
        self.skip = self.cfg.get('skip', {})                    # base zone -> [keys you said are no boss]
        self.gone = self.cfg.get('gone', {'visit': None, 'keys': []})   # dead, but the log missed it; this raid only
        self._rows = []

    def _state(self):
        return {'skip': self.skip, 'gone': self.gone}

    def _drop(self, row, for_good):
        if not self.data:   # you left while the menu was open
            return
        if for_good:
            self.skip.setdefault(self.data['base'], []).append(row['key'])
        else:
            if self.gone['visit'] != self.data['visit']:
                self.gone = {'visit': self.data['visit'], 'keys': []}
            self.gone['keys'].append(row['key'])
        self._set()

    def _restore(self):
        self.skip.pop(self.data['base'], None)
        self.gone = {'visit': None, 'keys': []}
        self._set()

    def _menu(self, e):
        m = tk.Menu(self.top, tearoff=0)
        d = self.data or {}
        if row := next((r for y, r in self._rows if y <= e.y < y + self.ROW_H), None):
            m.add_command(label=f'{row["name"]} is dead (this raid)', command=lambda: self._drop(row, False))
            m.add_command(label=f'{row["name"]} is not a boss: never show it here', command=lambda: self._drop(row, True))
            m.add_separator()
        if d and (self.skip.get(d['base']) or self.gone['visit'] == d['visit']):
            m.add_command(label='Bring back the ones I removed', command=self._restore)
            m.add_separator()
        sub = tk.Menu(m, tearoff=0)
        for a in (1.0, 0.85, 0.7, 0.55, 0.4):
            sub.add_command(label=f'{a:.0%}' + ('  ✓' if self.alpha == a else ''), command=lambda a=a: self._set(alpha=a))
        m.add_cascade(label='Opacity', menu=sub)
        m.add_command(label='Click-through (undo in main window)', command=lambda: self.set_click_through(True))
        m.add_command(label='Help', command=lambda: open_help('overlays.html#bosses'))
        m.add_command(label='Close raid bosses', command=self.close)
        m.tk_popup(e.x_root, e.y_root)

    def redraw(self):
        """data = {'zone', 'base', 'visit', 'bosses', 'rows', 'named'} (see bosses_left), or None outside a raid."""
        c, d = self.c, self.data
        w, h = c.winfo_width(), c.winfo_height()
        if w < 100:
            return
        c.delete('all')
        self._rows = []
        rows, total = bosses_left(d['bosses'], d['rows'], d['named'], d['visit'], self.skip.get(d['base'], ()),
                                  self.gone['keys'] if self.gone['visit'] == d['visit'] else ()) if d else ([], 0)
        c.create_rectangle(0, 0, w, HEAD, fill=HEAD_BG, outline='')
        right = w - PAD
        if total:
            right = c.bbox(c.create_text(right, HEAD / 2, anchor='e', fill=FG if rows else HEAL, font=BOLD,
                                         text=f'{len(rows)} of {total} left' if rows else 'All dead'))[0]
        c.create_text(PAD, HEAD / 2, anchor='w', fill=ACCENT, font=BOLD, text=clip(f'BOSSES  ·  {d["zone"]}' if d else 'RAID BOSSES', right - PAD - 6, 7))
        y, x0, x1 = HEAD + 3, PAD / 2 + 2, w - PAD / 2 - 2
        for r in rows:
            c.create_rectangle(x0, y, x1, y + self.ROW_H - 2, fill=CARD, outline='')
            note = '  '.join([f'×{r["left"]}'] * (r['left'] > 1) + ['not always here'] * r['maybe'])
            t = c.create_text(x1 - 6, y + self.ROW_H / 2 - 1, anchor='e', text=note, fill=DIM, font=SMALL)
            c.create_text(x0 + 6, y + self.ROW_H / 2 - 1, anchor='w', fill=DIM if r['maybe'] else FG, font=FONT,
                          text=clip(r['name'], (c.bbox(t)[0] if note else x1) - x0 - 12))
            self._rows.append((y, r))
            y += self.ROW_H
        note = ('Shows up once you are in a raid.' if not d else '' if rows else 'Every boss known here is dead.' if total else
                f'No boss known here yet. Type {COMMAND} once.')
        if note:
            c.create_text(PAD + 2, y + 9, anchor='w', text=clip(note, w - 2 * PAD, 5), fill=DIM, font=SMALL)
            y += 18
        if abs(h - (y + 4)) > 1:
            self.top.geometry(f'{w}x{int(y + 4)}')


class RaidTab:
    def __init__(self, parent, make_tree, lock, copy):
        """copy(command, button) puts it on the clipboard."""
        self.lock, self.stamp, self.rows, self.args = lock, None, [], None
        self.frame = f = ttk.Frame(parent, padding=(12, 8))
        head = ttk.Frame(f)
        head.pack(fill='x')
        self.title = ttk.Label(head, style='Title.TLabel', text='Raids')
        self.title.pack(side='left')
        self.show = tk.StringVar(value='all')
        for text, value in (('Not killed this week', 'open'), ('All bosses', 'all')):
            ttk.Radiobutton(head, text=text, value=value, variable=self.show, command=self.redraw, takefocus=False,
                            style='Version.Toolbutton').pack(side='right', padx=(4, 0))
        line = ttk.Frame(f)
        line.pack(fill='x', pady=(4, 8))
        self.sub = ttk.Label(line, style='Status.TLabel')
        self.sub.pack(side='left', padx=(0, 10))
        self.reset = ttk.Menubutton(line, text='Change reset…', takefocus=False)
        self.reset.pack(side='left')
        m = tk.Menu(self.reset, tearoff=False)
        for d, day in enumerate(DAYS):
            hours = tk.Menu(m, tearoff=False)
            for h in range(24):
                hours.add_command(label=f'{h % 12 or 12}:00 {"AM" if h < 12 else "PM"}', command=lambda r=[d, h]: self.set_reset(r))
            m.add_cascade(label=day, menu=hours)
        m.add_separator()
        m.add_command(label='Default (Tuesday 8:00 AM Pacific)', command=lambda: self.set_reset(None))
        self.reset['menu'] = m
        self.cmd = ttk.Button(line, text='Copy ' + COMMAND, takefocus=False, command=lambda: copy(COMMAND, self.cmd))
        ttk.Label(f, style='Status.TLabel', text='A day = killed in an instance of that difficulty this week. '
                  '"done" = the game says you beat it, but your log has no kill.').pack(side='bottom', anchor='w', pady=(6, 0))
        fr, self.tree = make_tree(f, (*TIERS, 'Kills', 'Last kill'), (90,) * 5 + (60, 90), ('Boss', 260))
        fr.pack(fill='both', expand=True)
        for c in self.tree['columns']:
            self.tree.heading(c, anchor='center')
            self.tree.column(c, anchor='center', stretch=True)
        self.tree.tag_configure('full', foreground='#7fc98f')
        self.tree.tag_configure('none', foreground='#8a909c')

    def set_reset(self, reset):
        cfg = load_cfg()
        cfg.pop('raid_reset', None)
        if reset:
            cfg['raid_reset'] = reset
        save_cfg(cfg)
        self.stamp = None
        if self.args:
            self.update(*self.args)

    def update(self, db, changes, char, raids, exported, now):
        """Called every tick; redraws when something was added or a minute passed, if the tab is on screen."""
        self.args = db, changes, char, raids, exported, now
        stamp = id(db), changes, char, exported, int(now // 60)
        if db is None or not self.frame.winfo_viewable() or stamp == self.stamp:
            return
        self.stamp = stamp
        reset = load_cfg().get('raid_reset')
        start = week_start(now, reset)
        with self.lock:
            ks = kills(db, char) if raids else []
        self.rows = table(raids, ks, start)
        self.cmd.pack_forget()
        if raids:
            left = int(week_start(start + 8 * DAY, reset) - now) // 60
            days, hours = left // 1440, left // 60 % 24
            when = time.strftime('%a %b %d, %I:%M %p', time.localtime(start)).replace(', 0', ', ')
            self.sub.config(text=f'Week started {when}.  Resets in ' + (f'{days} d {hours} h.' if days else f'{hours} h {left % 60} m.'))
            bosses = [r for _, rows in self.rows for r in rows]
            self.title.config(text=f'{sum(bool(r["week"]) for r in bosses)} of {len(bosses)} raid bosses killed this week')
        else:
            self.title.config(text='Raids')
            self.sub.config(text='Type it in game once: the raid bosses come from that file.')
            self.cmd.pack(side='left', padx=(10, 0))
        self.redraw()

    def redraw(self):
        tv = self.tree
        shut, sel, top = {i for i in tv.get_children() if not tv.item(i, 'open')}, tv.selection(), tv.yview()[0]
        tv.delete(*tv.get_children())
        for zone, rows in self.rows:
            shown = [r for r in rows if self.show.get() == 'all' or not r['week']]
            if not shown:
                continue
            tv.insert('', 'end', iid=zone, text=' ' + zone, tags=('actor',), open=zone not in shut,
                      values=('',) * 6 + (f'{sum(bool(r["week"]) for r in rows)} of {len(rows)}',))
            for r in shown:
                days = [time.strftime('%a', time.localtime(r['week'][i])) if i in r['week'] else '·' for i in range(len(TIERS))]
                last = time.strftime('%b %d', time.localtime(r['last'])) if r['last'] else 'done' if r['done'] else 'never'
                tv.insert(zone, 'end', iid=f'{zone}|{r["name"]}', text=r['name'], values=(*days, r['n'] or '', last),
                          tags=('full',) if len(r['week']) == len(TIERS) else () if r['week'] else ('none',))
        tv.selection_set([i for i in sel if tv.exists(i)])
        tv.yview_moveto(top)


if __name__ == '__main__':
    utc = lambda *a: calendar.timegm((*a, 0, 0)[:6])
    # winter: 8:00 PST is 16:00 UTC; summer: 15:00 UTC; and the weeks in which the clocks change
    assert week_start(utc(2026, 12, 29, 3)) == utc(2026, 12, 22, 16) and week_start(utc(2026, 12, 29, 16)) == utc(2026, 12, 29, 16)
    assert week_start(utc(2026, 12, 29, 15)) == utc(2026, 12, 22, 16) and week_start(utc(2026, 7, 8, 0)) == utc(2026, 7, 7, 15)
    assert week_start(utc(2026, 3, 9, 0)) == utc(2026, 3, 3, 16) and week_start(utc(2026, 3, 11, 0)) == utc(2026, 3, 10, 15)
    assert week_start(utc(2026, 11, 2, 0)) == utc(2026, 10, 27, 15) and week_start(utc(2026, 11, 4, 0)) == utc(2026, 11, 3, 16)
    local = lambda *a: time.mktime((*a, 0, 0, 0, 0, -1))
    assert week_start(local(2026, 12, 28, 20), [3, 21]) == local(2026, 12, 24, 21)
    assert week_start(local(2026, 12, 24, 20), [3, 21]) == local(2026, 12, 17, 21)   # the day itself, an hour before
    r = table([('Hate', [('Innoruuk', True), ('Maestro', False)]), ("Karnor", [("Venril's Hand", True)])],
              [(5, 'Innoruuk, the Prince of Hate', 0, 1), (20, 'Innoruuk, the Prince of Hate', 1, 1), (30, 'Innoruuk, the Prince of Hate', 1, 1),
               (40, 'Venril`s Hand', 0, 0)], 10)
    assert r[0][1] == [{'name': 'Innoruuk', 'done': True, 'week': {1: 20}, 'n': 3, 'last': 30},
                       {'name': 'Maestro', 'done': False, 'week': {}, 'n': 0, 'last': None}], r
    assert r[1][1][0]['week'] == {} and r[1][1][0]['n'] == 1   # the open world does not count for the week
    assert table([('Peak', [('Drolvarg Looters', True)])], [(20, 'Drolvarg Scoundrel', 1, 1), (19, 'Drolvarg Mender', 1, 1)], 10)[0][1][0]['week'] == {1: 20}

    # the overlay: Boss A is listed by the achievements; the rest is known from two raids before this one (3)
    R = [(1, 0, 10, 'Guard Captain'), (1, 0, 20, 'Twin'), (1, 0, 21, 'Twin'), (1, 0, 30, 'a rat'), (1, 0, 40, 'Boss A'),
         (2, 100, 105, 'Twin'), (2, 100, 106, 'Twin'), (2, 100, 107, 'Drolvarg Brute'), (2, 100, 150, 'Boss A')]
    N = {'guard captain', 'twin', 'drolvarg brute', 'boss a'}
    left = lambda now, **kw: (lambda r: ([(x['name'], x['left'], x['maybe']) for x in r[0]], r[1]))(bosses_left(['Boss A'], R + now, N, 3, **kw))
    assert left([]) == ([('Twin', 2, False), ('Guard Captain', 1, True), ('Boss A', 1, False)], 3), left([])
    assert left([(3, 200, 210, 'Twin'), (3, 200, 211, 'Boss A')]) == ([('Twin', 1, False), ('Guard Captain', 1, True)], 3)
    assert left([(3, 200, 210, 'Boss A')], skip=['twin'], gone=['guardcaptain']) == ([], 2)
    print('ok')
