"""Respawn timers for named mobs, worked out from the gaps between your own kills in the mob database.

The gap from one kill of a mob to the next is never shorter than its respawn time, so the shortest gap seen is the best
estimate, and it can only come down as you kill the mob again. Only for the open world and private zones: nothing comes
back in a raid or a dungeon crawl.

Camping: every mob you kill gets a row, and as all kills come from one spot, mobs that share a name can be timed too.
"""
import statistics
import tkinter as tk
from tkinter import simpledialog

import mobdb
from helpdoc import open_help
from overlay import (ACCENT, BG, BOLD, CARD, DIM, FG, FONT, HEAD, HEAD_BG, HEAL, HEAL_DIM, PAD, SMALL, Overlay, clip)

MIN_GAP = 180         # s; kills closer together than this are two different spawns of one name
MAX_GAP = 6 * 3600    # s; longer gaps say nothing about the respawn
CLUSTER = 2 / 3       # a name whose gaps are mostly under MIN_GAP is trash with many spawns (Di`Zok royal guard)
KEEP = 30 * 60        # s an overdue timer stays listed
KEEP_UNKNOWN = 2 * 3600
STEADY = 0.6          # camping: the shortest of the gaps between kills of one spawn is at least this much of the usual one
CAMP_GAP = 300, 3600  # s; camping: a respawn time worked out from your kills lies between these
SPAWNS = 12           # camping: most mobs of one name
MODES = ('open', 'instance')   # mobdb modes where mobs respawn


def kill_rows(db, base):
    """[(mob, t, visit, 0 open world / 1 instance / 2 no respawns, zone name)] of one base zone, oldest first.
    Raids and crawls (2) give no times, but do show which names are trash."""
    return db.execute(f'SELECT k.mob, k.t, k.visit, CASE WHEN {mobdb.MODE_SQL} IN (?, ?) THEN v.instance ELSE 2 END, v.zone FROM kills k JOIN visits v ON v.id = k.visit '
                      'WHERE v.base = ? ORDER BY k.t', (*MODES, base)).fetchall()


def estimates(rows, marks=None):
    """({mob: (seconds, seen)}, zone guess, {trash mobs}) from kill_rows.
    seen = measured inside one visit; else the gap spans visits, which only says 'no longer than this'.
    The guess is the usual time of the zone's measured mobs (most zones share one), None below two of them.
    marks = {mob: named?} known for sure, from mobdb.name_marks."""
    last, inside, across, count = {}, {}, {}, {}
    trash = {m.lower() for m, *_ in rows if m[:1].islower()}
    for mob, t, visit, inst, zone in rows:
        k = mob.lower()
        if k in last:
            t0, visit0, inst0, zone0 = last[k]
            gap, same = t - t0, visit == visit0
            if same and (inst < 2 or gap < MIN_GAP):
                n = count.setdefault(k, [0, 0])
                n[0] += 1
                n[1] += gap < MIN_GAP
            # a new instance starts with every mob up, so only the open world carries over between visits
            if MIN_GAP <= gap <= MAX_GAP and (same and inst < 2 or not (inst or inst0) and zone == zone0):
                d = inside if same else across
                d[k] = min(gap, d.get(k, gap))
        last[k] = (t, visit, inst, zone)
    trash |= {k for k, (n, short) in count.items() if short > n * CLUSTER}
    for k, named in (marks or {}).items():
        (trash.discard if named else trash.add)(k)
    inside = {k: g for k, g in inside.items() if k not in trash}
    guess = statistics.median(inside.values()) if len(inside) > 1 else None
    est = {k: (g, False) for k, g in across.items() if k not in trash and not (guess and guess < g)}
    est.update((k, (g, True)) for k, g in inside.items())
    return est, guess, trash


def camp_times(ts, own=None, hint=None, count=None):
    """(seconds or None, how, spawns) for one name from its kill times at one camp.
    With n spawns, a kill and the one n kills later are the same spawn, so those gaps are the respawn time plus the wait
    for the pull: some long ones, but none much shorter than the usual. The middle one is the estimate.
    own = seconds set by hand, hint = what the zone suggests, count = spawns set by hand."""
    def gaps(n):
        return [b - a for a, b in zip(ts, ts[n:])]

    def window(secs):   # one spawn cannot die twice within its respawn time
        return min(SPAWNS, max(sum(t <= x < t + secs * .9 for x in ts) for t in ts))
    if own:
        return own, 'set', count or window(own)
    good = {}
    for n in [count] if count else range(1, min(SPAWNS, len(ts) - 1) + 1):
        if g := gaps(n):
            mid = statistics.median(g)
            near = not hint or STEADY <= mid / hint <= 1 / STEADY
            if CAMP_GAP[0] <= mid <= CAMP_GAP[1] and min(g) >= STEADY * mid and near:
                good[n] = mid, len(g)
    sure = [n for n, (_, k) in good.items() if k >= max(2, n)]   # two rounds; many spawns fit a few kills by chance
    if sure:
        n = min(sure, key=lambda n: abs(good[n][0] - hint)) if hint else sure[0]
        return good[n][0], 'seen', n
    if hint:
        return hint, 'guess', count or window(hint)
    if good:   # not two rounds yet: a first guess
        n = min(good)
        return good[n][0], 'guess', n
    return None, '', count or 1


def camp_rows(rows, visit, camp, now, est, guess, trash, own, up):
    """Rows like timers() for every mob killed since the camp began, plus 'spawns', 'ready' (how many are due), 'kills',
    'every' (s between kills, once the respawn is known), 'named'. 'killed' is the kill the next one comes from."""
    kills = {}
    for mob, t, v, *_ in rows:
        if v == visit and t >= camp['since']:
            kills.setdefault(mob.lower(), (mob, []))[1].append(t)
    out = []
    for k, (mob, ts) in kills.items():
        named = k not in trash
        secs, how, n = camp_times(ts, (own if named else camp['times']).get(k), est[k][0] if k in est else guess,
                                  camp['counts'].get(k))
        open_ = ts[-n:]   # the last kill of each spawn
        if n == 1 and up.get(k, 0) > ts[-1]:
            continue
        if secs:   # long overdue: a wanderer, or it moved on
            open_ = [t for t in open_ if now - t - secs <= KEEP]
        elif now - ts[-1] > KEEP_UNKNOWN:
            open_ = []
        if open_:
            out.append({'mob': mob, 'killed': open_[0] if secs else ts[-1], 'due': secs and open_[0] + secs, 'how': how,
                        'spawns': n, 'ready': sum(t + secs <= now for t in open_) if secs else 0, 'kills': len(ts),
                        'every': (ts[-1] - ts[0]) / (len(ts) - 1) if how == 'seen' else None, 'named': named})
    return out, set(kills)


def new_camp(visit, now):
    return {'visit': visit, 'since': now, 'times': {}, 'counts': {}}


def timers(rows, visit, here, now, own=None, up=(), marks=None, camp=None):
    """here = (in an instance, zone name) of the visit you are in. [{'mob', 'killed', 'due' (None = unknown), 'how'}], soonest first.
    own = {mob: seconds} you set by hand; up = {mob: last time it was seen alive}. how: 'set', 'seen', 'most' (no
    longer than this), 'guess' (from the zone's other mobs) or ''. camp = new_camp() of this visit: adds camp_rows()."""
    own, up = own or {}, dict(up)
    est, guess, trash = estimates(rows, marks)
    last = {}
    for mob, t, v, inst, zone in rows:
        if v == visit or not (inst or here[0]) and zone == here[1]:
            last[mob.lower()] = (mob, t)
    out, camped = camp_rows(rows, visit, camp, now, est, guess, trash, own, up) if camp else ([], ())
    for k, (mob, t) in last.items():
        if k in camped or k in trash and k not in own or up.get(k, 0) > t:
            continue
        secs, how = ((own[k], 'set') if k in own else (est[k][0], 'seen' if est[k][1] else 'most') if k in est
                     else (guess, 'guess') if guess else (None, ''))
        due = t + secs if secs else None
        if now - (due or t) <= (KEEP if due else KEEP_UNKNOWN):
            out.append({'mob': mob, 'killed': t, 'due': due, 'how': how})
    return sorted(out, key=lambda r: (r['due'] is None, r['due'] or -r['killed']))


def clock(s):
    s = max(0, int(s))
    return f'{s // 3600}:{s // 60 % 60:02}:{s % 60:02}' if s >= 3600 else f'{s // 60}:{s % 60:02}'


def parse_minutes(text):
    """'23', '23.5' or '23:30' -> seconds; None if it is not a time."""
    try:
        m, _, s = text.strip().partition(':')
        secs = round(float(m) * 60 + float(s or 0))
        return secs if 0 < secs <= 7 * 86400 else None
    except (ValueError, OverflowError):
        return None


class TimerOverlay(Overlay):
    """Countdown per named mob killed in the zone you are in, or per mob of your camp."""
    KEY = 'timer_overlay'
    LIMIT = 15
    ROW_H = 24
    CAMP_H = 38

    def __init__(self, root, on_close):
        super().__init__(root, '', on_close)
        self.auto = True
        self.times = self.cfg.get('times', {})   # base zone -> {mob: seconds}, set by hand
        self.on_crawl = None                     # set by the app: marks this visit as a crawl (True) or undoes it
        self.hidden = set()                      # (mob, killed) removed by hand
        self._rows = []
        self.camp = self.cfg.get('camp')         # new_camp() while camping
        self.camp_alerts = self.cfg.get('camp_alerts', False)
        self._button = None                      # (x0, x1) of the Camp button in the title
        self.c.bind('<ButtonRelease-1>', self._release)

    def _state(self):
        return {'times': self.times, 'camp': self.camp, 'camp_alerts': self.camp_alerts}

    def _release(self, e):
        x0, y0 = self._start[:2]
        click = abs(e.x_root - x0) <= 3 and abs(e.y_root - y0) <= 3 and not self._resize
        if click and self._button and e.y < HEAD and self._button[0] <= e.x <= self._button[1]:
            self.toggle_camp()
        else:
            self.save()

    def toggle_camp(self):
        d = self.data or {}
        if self.camp:
            self.camp = None
        elif d.get('mode') in MODES:
            self.camp = new_camp(d['visit'], d['now'])
        d['rows'] = [r for r in d.get('rows', ()) if r.get('named', True)]   # until the next update
        self._set()

    def _shown(self):
        return [r for r in (self.data or {}).get('rows', ()) if (r['mob'], r['killed']) not in self.hidden]

    def _set_time(self, row):
        mob = row['mob']
        # trash is only timed for this camp; the zone has more of it elsewhere
        times = self.times.setdefault(self.data['base'], {}) if row.get('named', True) or not self.camp else self.camp['times']
        old = times.get(mob.lower())
        text = simpledialog.askstring('Respawn time', f'Respawn time of {mob}, in minutes (23 or 23:30).\n'
                                      'Leave it empty to go back to the measured time.', parent=self.top,
                                      initialvalue=clock(old) if old and old < 3600 else f'{old / 60:g}' if old else '')
        if text is None:
            return
        secs = parse_minutes(text)
        if secs:
            times[mob.lower()] = secs
        elif not text.strip():
            times.pop(mob.lower(), None)
        self.save()

    def _set_count(self, mob, n):
        if self.camp:
            if n:
                self.camp['counts'][mob.lower()] = n
            else:
                self.camp['counts'].pop(mob.lower(), None)
            self.save()

    def _menu(self, e):
        m = tk.Menu(self.top, tearoff=0)
        row = next((r for y0, y1, r in self._rows if y0 <= e.y < y1), None)
        if row:
            m.add_command(label=f'Set respawn time of {row["mob"]}…', command=lambda: self._set_time(row))
            if self.camp and 'spawns' in row:
                sub = tk.Menu(m, tearoff=0)
                have = self.camp['counts'].get(row['mob'].lower())
                for n in (None, *range(1, SPAWNS + 1)):
                    sub.add_command(label=(str(n) if n else 'Work it out from my kills') + ('  ✓' if n == have else ''),
                                    command=lambda n=n: self._set_count(row['mob'], n))
                m.add_cascade(label=f'How many {row["mob"]} spawn here', menu=sub)
            m.add_command(label=f'Remove {row["mob"]} until its next kill', command=lambda: (
                self.hidden.add((row['mob'], row['killed'])), self.redraw()))
            m.add_separator()
        mode = (self.data or {}).get('mode')
        if self.camp or mode in MODES:
            m.add_command(label='Stop camping' if self.camp else 'Camp here (time every mob you kill)', command=self.toggle_camp)
        m.add_command(label=('✓  ' if self.camp_alerts else '') + 'Alerts for all camp mobs, not only named',
                      command=lambda: self._set(camp_alerts=not self.camp_alerts))
        if mode and mode != 'raid':
            m.add_command(label=('✓  ' if mode == 'crawl' else '') + 'This is a dungeon crawl (no respawns)',
                          command=lambda: self.on_crawl(mode != 'crawl'))
        sub = tk.Menu(m, tearoff=0)
        for a in (1.0, 0.85, 0.7, 0.55, 0.4):
            sub.add_command(label=f'{a:.0%}' + ('  ✓' if self.alpha == a else ''), command=lambda a=a: self._set(alpha=a))
        m.add_cascade(label='Opacity', menu=sub)
        m.add_command(label='Click-through (undo in main window)', command=lambda: self.set_click_through(True))
        m.add_command(label='Help', command=lambda: open_help('overlays.html#timers'))
        m.add_command(label='Close respawn timers', command=self.close)
        m.tk_popup(e.x_root, e.y_root)

    def redraw(self):
        """data = {'zone', 'base', 'mode', 'visit', 'now', 'rows': timers()} or None."""
        c = self.c
        w, h = c.winfo_width(), c.winfo_height()
        if w < 100:
            return
        c.delete('all')
        self._rows = []
        d = self.data or {}
        c.create_rectangle(0, 0, w, HEAD, fill=HEAD_BG, outline='')
        right, self._button = w, None
        if self.camp or d.get('mode') in MODES:
            t = c.create_text(w - PAD - 5, HEAD / 2, anchor='e', font=BOLD, fill=BG if self.camp else FG,
                              text=f'Camping {clock(d["now"] - self.camp["since"])}' if self.camp and 'now' in d else 'Camp')
            right = c.bbox(t)[0] - 6
            c.tag_raise(t, c.create_rectangle(right, 3, w - PAD + 1, HEAD - 3, fill=ACCENT if self.camp else CARD, outline=ACCENT))
            self._button = right, w - PAD + 1
        c.create_text(PAD, HEAD / 2, anchor='w', fill=ACCENT, font=BOLD, text=clip(
            ('' if self.camp else 'RESPAWNS  ·  ') + d['zone'] if d.get('zone') else 'RESPAWNS — waiting for a zone', right - 12))
        y = HEAD + 3
        rows = self._shown()
        x0, x1 = PAD / 2 + 2, w - PAD / 2 - 2
        for r in rows[:self.LIMIT]:
            row_h = self.CAMP_H if 'spawns' in r else self.ROW_H
            c.create_rectangle(x0, y, x1, y + row_h - 2, fill=CARD, outline='')
            left = r['due'] - d['now'] if r['due'] else None
            if left is None:
                text, color = f'killed {clock(d["now"] - r["killed"])} ago', DIM
            elif left <= 0:
                ready = f'{r["ready"]} ' if r.get('ready', 0) > 1 else ''
                text, color = f'{"~" if r["how"] == "guess" else ""}{ready}due  +{clock(-left)}', HEAL
                c.create_rectangle(x0, y, x1, y + row_h - 2, fill=HEAL_DIM, outline='')
            else:
                text = {'guess': '~', 'most': '≤ '}.get(r['how'], '') + clock(left)
                color = ACCENT if left <= 60 else FG
                c.create_rectangle(x0, y, x0 + (x1 - x0) * left / (r['due'] - r['killed']), y + row_h - 2,
                                   fill='#7a5a20' if left <= 60 else '#2f4d7d', outline='')
            cy = y + self.ROW_H / 2 - 1
            t = c.create_text(x1 - 6, cy, anchor='e', text=text, fill=color, font=BOLD)
            many = f'  ×{r["spawns"]}' if r.get('spawns', 1) > 1 else ''
            c.create_text(x0 + 6, cy, anchor='w', text=clip(r['mob'], c.bbox(t)[0] - x0 - 12 - 7 * len(many)) + many,
                          fill=FG, font=FONT)
            if 'spawns' in r:
                sub = [f'{r["kills"]} killed']
                if r['due']:
                    sub.append(f'respawn {"~" if r["how"] == "guess" else ""}{clock(r["due"] - r["killed"])}')
                if r['every']:
                    sub.append(f'one every {clock(r["every"])}')
                c.create_text(x0 + 6, y + 28, anchor='w', text=clip('  ·  '.join(sub), x1 - x0 - 12, 5), fill=DIM, font=SMALL)
            self._rows.append((y, y + row_h, r))
            y += row_h
        note = (f'No respawns in a {"raid" if d["mode"] == "raid" else "dungeon crawl"}.' if d.get('mode', 'open') not in MODES else
                f'+{len(rows) - self.LIMIT} more' if len(rows) > self.LIMIT else
                '~ = a first guess, until your kills show the real time' if any(r['how'] == 'guess' for r in rows) else
                'Right-click a mob to set its time' if rows else 'Every mob you kill at this camp shows up here.' if self.camp else 'Named mobs you kill here show up with a countdown.')
        c.create_text(PAD + 2, y + 9, anchor='w', text=clip(note, w - 2 * PAD, 5), fill=DIM, font=SMALL)
        y += 18
        if abs(h - (y + 4)) > 1:
            self.top.geometry(f'{w}x{int(y + 4)}')


if __name__ == '__main__':
    M = 60
    R = [(m, t * M, v, i, z) for m, t, v, i, z in (
        ('Baron Yosig', 0, 1, 1, 'Seb 4 (Refined)'), ('a rat', 1, 1, 1, 'Seb 4 (Refined)'),
        ('Emperor Chottal', 2, 1, 1, 'Seb 4 (Refined)'), ('Royal guard', 3, 1, 1, 'Seb 4 (Refined)'),
        ('Royal guard', 4, 1, 1, 'Seb 4 (Refined)'), ('Royal guard', 5, 1, 1, 'Seb 4 (Refined)'),
        ('Froggy', 20, 1, 1, 'Seb 4 (Refined)'), ('Baron Yosig', 23, 1, 1, 'Seb 4 (Refined)'),
        ('Emperor Chottal', 27, 1, 1, 'Seb 4 (Refined)'), ('Baron Yosig', 50, 1, 1, 'Seb 4 (Refined)'),
        ('Emperor Chottal', 55, 2, 1, 'Seb 4 (Refined)'),      # new instance 28 min later: not a respawn
        ('Emperor Chottal', 60, 2, 1, 'Seb 4 (Refined)'))]
    est, guess, trash = estimates(R[:-1])
    assert est == {'baron yosig': (23 * M, True), 'emperor chottal': (25 * M, True)}, est
    assert guess == 24 * M and trash == {'a rat', 'royal guard'}
    assert estimates(R)[0]['emperor chottal'] == (5 * M, True)       # a shorter gap always wins
    H = (1, 'Seb 4 (Refined)')
    got = [(r['mob'], (r['due'] or 0) / M, r['how']) for r in timers(R[:-2], 1, H, 51 * M)]
    assert got == [('Froggy', 44, 'guess'), ('Emperor Chottal', 52, 'seen'), ('Baron Yosig', 73, 'seen')], got
    assert [r['mob'] for r in timers(R[:-2], 1, H, 51 * M, up={'froggy': 45 * M})] == ['Emperor Chottal', 'Baron Yosig']
    assert [r['mob'] for r in timers(R[:-2], 1, H, 80 * M)] == ['Emperor Chottal', 'Baron Yosig']    # Froggy 36 min overdue
    assert [r['due'] for r in timers(R[:-2], 1, H, 51 * M, own={'baron yosig': 60}) if r['how'] == 'set'] == [51 * M]
    assert timers(R, 9, H, 61 * M) == []   # a new instance has no timers yet
    # open world: kills of earlier visits count, but only as an upper limit
    O = [('King Gragnar', 0, 5, 0, 'The Warrens'), ('King Gragnar', 57 * M, 6, 0, 'The Warrens')]
    assert estimates(O) == ({'king gragnar': (57 * M, False)}, None, set())
    assert timers(O, 7, (0, 'The Warrens'), 60 * M)[0]['how'] == 'most'   # just zoned back in
    # marks: what the game or you said wins over the guess
    T = [('a dark rider', 0, 1, 0, 'Z'), ('a dark rider', 20 * M, 1, 0, 'Z'), ('Froggy', 0, 1, 0, 'Z')]
    assert [r['mob'] for r in timers(T, 1, (0, 'Z'), 21 * M)] == ['Froggy']
    assert [(r['mob'], r['due']) for r in timers(T, 1, (0, 'Z'), 21 * M, marks={'a dark rider': True, 'froggy': False})] == [
        ('a dark rider', 40 * M)]

    def ct(*ts, **kw):
        s, how, n = camp_times([t * M for t in ts], **kw)
        return s and round(s / M, 1), how, n
    assert ct(0, 1, 2) == (None, '', 1)                                # one round: nothing known yet
    assert ct(0, 1, 2, 20) == (20, 'guess', 3)                         # first one back
    assert ct(0, 1, 2, 20, 21, 23, 41, 43, 44) == (21, 'seen', 3)
    assert ct(0, 1, 2, 20, 21, 23, 55, 56, 57) == (27.5, 'seen', 3)    # a slow round does not break the count
    assert ct(0, 20, 41, 90) == (21, 'seen', 1)                        # nor does a break
    assert ct(0, 7, 14, 21, 28, 35) == (7, 'seen', 1)                  # evenly spread: one every 7 min either way ...
    assert ct(0, 7, 14, 21, 28, 35, hint=22 * M) == (21, 'seen', 3)    # ... and the zone's usual time tells which
    assert ct(0, 1, 2, hint=22 * M) == (22, 'guess', 3) and ct(0, 1, own=9 * M) == (9, 'set', 2)
    assert ct(0, 1, 20, 21, 40, count=4) == (40, 'guess', 4)
    assert ct(0, 60, 120, hint=22 * M) == (22, 'guess', 1)             # kills an hour apart in a 22 min zone
    K = [('a rat', t * M, 1, 0, 'Z') for t in (5, 10, 11, 12, 30, 31, 33)] + [('Froggy', 7 * M, 1, 0, 'Z')]
    got = timers(sorted(K, key=lambda r: r[1]), 1, (0, 'Z'), 51 * M, camp=new_camp(1, 10 * M))
    assert [(r['mob'], r.get('spawns'), r.get('ready'), r.get('kills')) for r in got] == [('a rat', 3, 2, 6), ('Froggy', None, None, None)], got
    assert got[0]['due'] == 50 * M and got[0]['every'] == 23 * M / 5 and not got[0]['named']
    # raids and crawls neither give times nor get timers
    import sqlite3
    db = sqlite3.connect(':memory:')
    db.executescript('CREATE TABLE visits (id, base, zone, size, crawl, instance, tag); CREATE TABLE kills (visit, t, mob);')
    for i, (size, crawl, inst, tag) in enumerate((('', 0, 0, None), ('', 0, 1, None), ('Solo', 0, 1, None), ('', 1, 1, None),
                                                  ('', 0, 1, 'crawl'), ('', 1, 1, 'instance'))):
        db.execute('INSERT INTO visits VALUES (?,?,?,?,?,?,?)', (i, 'Crypt', 'Crypt', size, crawl, inst, tag))
        db.execute('INSERT INTO kills VALUES (?,?,?)', (i, i, 'Froggy'))
    assert [r[3] for r in kill_rows(db, 'Crypt')] == [0, 1, 2, 2, 2, 1]
    C = [('Guard', t * M, 3, 2, 'Crypt') for t in (0, 1, 2, 3)] + [('Froggy', t * M, 3, 2, 'Crypt') for t in (4, 30)]
    assert estimates(C + [('Guard', t * M, 4, 1, 'Crypt') for t in (90, 95)]) == ({}, None, {'guard'})
    assert [parse_minutes(x) for x in ('23', '23:30', '1.5', '', 'x', '-1')] == [1380, 1410, 90, None, None, None]
    assert clock(83) == '1:23' and clock(3725) == '1:02:05'
    print('ok')
