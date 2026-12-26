"""Respawn timers for named mobs, worked out from the gaps between your own kills in the mob database.

The gap from one kill of a mob to the next is never shorter than its respawn time, so the shortest gap seen is the best
estimate, and it can only come down as you kill the mob again. Only for the open world and private zones: nothing comes
back in a raid or a dungeon crawl.
"""
import statistics
import tkinter as tk
from tkinter import simpledialog

import mobdb
from overlay import (ACCENT, BOLD, CARD, DIM, FG, FONT, HEAD, HEAD_BG, HEAL, HEAL_DIM, PAD, SMALL, Overlay, clip)

MIN_GAP = 180         # s; kills closer together than this are two different spawns of one name
MAX_GAP = 6 * 3600    # s; longer gaps say nothing about the respawn
CLUSTER = 2 / 3       # a name whose gaps are mostly under MIN_GAP is trash with many spawns (Di`Zok royal guard)
KEEP = 30 * 60        # s an overdue timer stays listed
KEEP_UNKNOWN = 2 * 3600
MODES = ('open', 'instance')   # mobdb modes where mobs respawn


def kill_rows(db, base):
    """[(mob, t, visit, 0 open world / 1 instance / 2 no respawns, zone name)] of one base zone, oldest first.
    Raids and crawls (2) give no times, but do show which names are trash."""
    return db.execute(f'SELECT k.mob, k.t, k.visit, CASE WHEN {mobdb.MODE_SQL} IN (?, ?) THEN v.instance ELSE 2 END, v.zone FROM kills k JOIN visits v ON v.id = k.visit '
                      'WHERE v.base = ? ORDER BY k.t', (*MODES, base)).fetchall()


def estimates(rows):
    """({mob: (seconds, seen)}, zone guess, {trash mobs}) from kill_rows.
    seen = measured inside one visit; else the gap spans visits, which only says 'no longer than this'.
    The guess is the usual time of the zone's measured mobs (most zones share one), None below two of them."""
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
    inside = {k: g for k, g in inside.items() if k not in trash}
    guess = statistics.median(inside.values()) if len(inside) > 1 else None
    est = {k: (g, False) for k, g in across.items() if k not in trash and not (guess and guess < g)}
    est.update((k, (g, True)) for k, g in inside.items())
    return est, guess, trash


def timers(rows, visit, here, now, own=None, up=()):
    """here = (in an instance, zone name) of the visit you are in. [{'mob', 'killed', 'due' (None = unknown), 'how'}], soonest first.
    own = {mob: seconds} you set by hand; up = {mob: last time it was seen alive}. how: 'set', 'seen', 'most' (no
    longer than this), 'guess' (from the zone's other mobs) or ''."""
    own, up = own or {}, dict(up)
    est, guess, trash = estimates(rows)
    last = {}
    for mob, t, v, inst, zone in rows:
        if v == visit or not (inst or here[0]) and zone == here[1]:
            last[mob.lower()] = (mob, t)
    out = []
    for k, (mob, t) in last.items():
        if k in trash and k not in own or up.get(k, 0) > t:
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
    """Countdown per named mob killed in the zone you are in."""
    KEY = 'timer_overlay'
    LIMIT = 15
    ROW_H = 24

    def __init__(self, root, on_close):
        super().__init__(root, '', on_close)
        self.auto = True
        self.times = self.cfg.get('times', {})   # base zone -> {mob: seconds}, set by hand
        self.on_crawl = None                     # set by the app: marks this visit as a crawl (True) or undoes it
        self.hidden = set()                      # (mob, killed) removed by hand
        self._rows = []

    def _state(self):
        return {'times': self.times}

    def _shown(self):
        return [r for r in (self.data or {}).get('rows', ()) if (r['mob'], r['killed']) not in self.hidden]

    def _set_time(self, mob):
        base = self.data['base']
        old = self.times.get(base, {}).get(mob.lower())
        text = simpledialog.askstring('Respawn time', f'Respawn time of {mob}, in minutes (23 or 23:30).\n'
                                      'Leave it empty to go back to the measured time.', parent=self.top,
                                      initialvalue=clock(old) if old and old < 3600 else f'{old / 60:g}' if old else '')
        if text is None:
            return
        secs = parse_minutes(text)
        if secs:
            self.times.setdefault(base, {})[mob.lower()] = secs
        elif not text.strip():
            self.times.get(base, {}).pop(mob.lower(), None)
        self.save()

    def _menu(self, e):
        m = tk.Menu(self.top, tearoff=0)
        row = next((r for y0, y1, r in self._rows if y0 <= e.y < y1), None)
        if row:
            m.add_command(label=f'Set respawn time of {row["mob"]}…', command=lambda: self._set_time(row['mob']))
            m.add_command(label=f'Remove {row["mob"]} until its next kill', command=lambda: (
                self.hidden.add((row['mob'], row['killed'])), self.redraw()))
            m.add_separator()
        mode = (self.data or {}).get('mode')
        if mode and mode != 'raid':
            m.add_command(label=('✓  ' if mode == 'crawl' else '') + 'This is a dungeon crawl (no respawns)',
                          command=lambda: self.on_crawl(mode != 'crawl'))
        sub = tk.Menu(m, tearoff=0)
        for a in (1.0, 0.85, 0.7, 0.55, 0.4):
            sub.add_command(label=f'{a:.0%}' + ('  ✓' if self.alpha == a else ''), command=lambda a=a: self._set(alpha=a))
        m.add_cascade(label='Opacity', menu=sub)
        m.add_command(label='Click-through (undo in main window)', command=lambda: self.set_click_through(True))
        m.add_command(label='Close respawn timers', command=self.close)
        m.tk_popup(e.x_root, e.y_root)

    def redraw(self):
        """data = {'zone', 'base', 'mode', 'now', 'rows': timers()} or None."""
        c = self.c
        w, h = c.winfo_width(), c.winfo_height()
        if w < 100:
            return
        c.delete('all')
        self._rows = []
        d = self.data or {}
        c.create_rectangle(0, 0, w, HEAD, fill=HEAD_BG, outline='')
        c.create_text(PAD, HEAD / 2, anchor='w', fill=ACCENT, font=BOLD,
                      text=clip('RESPAWNS  ·  ' + d['zone'] if d.get('zone') else 'RESPAWNS — waiting for a zone', w - 12))
        y = HEAD + 3
        rows = self._shown()
        x0, x1 = PAD / 2 + 2, w - PAD / 2 - 2
        for r in rows[:self.LIMIT]:
            c.create_rectangle(x0, y, x1, y + self.ROW_H - 2, fill=CARD, outline='')
            left = r['due'] - d['now'] if r['due'] else None
            if left is None:
                text, color = f'killed {clock(d["now"] - r["killed"])} ago', DIM
            elif left <= 0:
                text, color = f'{"~" if r["how"] == "guess" else ""}due  +{clock(-left)}', HEAL
                c.create_rectangle(x0, y, x1, y + self.ROW_H - 2, fill=HEAL_DIM, outline='')
            else:
                text = {'guess': '~', 'most': '≤ '}.get(r['how'], '') + clock(left)
                color = ACCENT if left <= 60 else FG
                c.create_rectangle(x0, y, x0 + (x1 - x0) * left / (r['due'] - r['killed']), y + self.ROW_H - 2,
                                   fill='#7a5a20' if left <= 60 else '#2f4d7d', outline='')
            cy = y + self.ROW_H / 2 - 1
            t = c.create_text(x1 - 6, cy, anchor='e', text=text, fill=color, font=BOLD)
            c.create_text(x0 + 6, cy, anchor='w', text=clip(r['mob'], c.bbox(t)[0] - x0 - 12), fill=FG, font=FONT)
            self._rows.append((y, y + self.ROW_H, r))
            y += self.ROW_H
        note = (f'No respawns in a {"raid" if d["mode"] == "raid" else "dungeon crawl"}.' if d.get('mode', 'open') not in MODES else
                f'+{len(rows) - self.LIMIT} more' if len(rows) > self.LIMIT else
                '~ = guessed from the zone\'s other mobs' if any(r['how'] == 'guess' for r in rows) else
                'Right-click a mob to set its time' if rows else 'Named mobs you kill here show up with a countdown.')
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
