"""The Raids tab: every raid boss, the difficulties you killed it at since the weekly reset, and your last kill.

The bosses are those of the game's achievements export, the kills those of the database (mobdb.py). The log never states
a raid boss's lockout, so the week is worked out from the clock. The default, Tuesday 8:00 Pacific, is what players
report and not confirmed: it can be changed in the tab.
"""
import calendar
import re
import time
import tkinter as tk
from tkinter import ttk

from mobdb import TIERS
from overlay import load_cfg, save_cfg

DAY = 86400
DAYS = ('Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday')
# achievement -> the name it dies under, where they differ. The Looters are five mobs: the chest comes with the Scoundrel's death
ALIAS = {'innoruuk': 'innoruuktheprinceofhate', 'queenvelazudizok': 'queenvelazuldizok',
         'drolvarglooters': 'drolvargscoundrel'}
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
    print('ok')
