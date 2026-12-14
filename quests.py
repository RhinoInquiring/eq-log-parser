"""Quest walkthroughs (class epics, Crusader's Tests) from eqlwiki.com, with per-character progress,
and the app's Quests tab."""
import glob
import logging
import os
import tkinter as tk
import webbrowser
from tkinter import messagebox, ttk

from overlay import load_cfg, save_cfg
from quest_data import QUESTS

log = logging.getLogger('eqparser.quests')
BY_NAME = {q['name']: q for q in QUESTS}

# Faction cons by standing value (classic EQ thresholds; race/class/deity modifiers can shift what an NPC shows)
CONS = [(1100, 'Ally'), (750, 'Warmly'), (500, 'Kindly'), (100, 'Amiable'), (0, 'Indifferent'),
        (-100, 'Apprehensive'), (-500, 'Dubious'), (-750, 'Threatening'), (-10 ** 9, 'Scowls')]
CON_MIN = {name: v for v, name in CONS}
MAX = 2000   # top of the standing scale in the faction export
# faction a quest needs: quest -> [(faction as the export names it, minimum con or 'Max', why)], from the wiki pages
FACTIONS = {
    "Crusader's Tests": [('Crusaders of Greenmist', 'Amiable', 'the Lords in Cabilis give the tests')],
    'Druid Epic': [("Faydarks Champions", 'Amiable', 'Telin Darkforest and Faelin Bloodbriar (high amiable)'),
                   ('Keepers of the Art', 'Amiable', 'Alrik Farsight in Timorous Deep')],
    'Ranger Epic': [("Faydarks Champions", 'Amiable', 'Telin Darkforest (halflings start too low)'),
                    ('Keepers of the Art', 'Amiable', 'Alrik Farsight; indifferent is not enough')],
    'Shaman Epic': [('Truespirit', 'Max', 'the spirits give the Spear of Fate only at maximum faction')],
    'Wizard Epic': [('Truespirit', 'Indifferent', 'the whole quest runs on Truespirit faction')],
    'Shadow Knight Epic': [('Truespirit', 'Indifferent', 'turn-ins eat items below indifferent: hide / invis first')],
}


def con(value):
    return next(name for v, name in CONS if value >= v)


def achievement_names(q):
    """Achievement names the game uses for a quest's completion."""
    if q['free']:
        return []
    c = q['class']
    # the game writes 'Shadowknight Epic 1.0' but 'Collections: Shadow Knight Epic'
    return list(dict.fromkeys([f'{c} Epic 1.0', f'{c.replace(" ", "").capitalize()} Epic 1.0', f'Collections: {c} Epic']))


class Exports:
    """The game's achievement and faction exports (/outputfile achievements, /outputfile faction); reread on change.
    achievements: name -> (complete, [objective texts]); factions: name -> standing value."""

    def __init__(self, game_dir, name_server):
        self.ach_path = os.path.join(game_dir, f'{name_server}-Achievements.txt')
        self.fac_glob = os.path.join(game_dir, f'{name_server}-*-Factions.txt')   # one per class played
        self.achievements, self.factions = {}, {}
        self.ach_mtime = self.fac_mtime = None
        self._fac_file = None

    def refresh(self):
        self._read_achievements()
        self._read_factions()

    def _read_achievements(self):
        try:
            m = os.path.getmtime(self.ach_path)
        except OSError:
            self.ach_mtime, self.achievements = None, {}
            return
        if m == self.ach_mtime:
            return
        out, cur = {}, None
        try:
            with open(self.ach_path, encoding='latin-1') as fh:
                for ln in fh:
                    f = ln.rstrip('\r\n').split('\t')
                    if len(f) == 2:                       # 'C|I <tab> name'
                        cur = out[f[1]] = (f[0] == 'C', [])
                    elif len(f) >= 3 and cur and f[2]:    # 'C|I <tab><tab> objective [<tab> progress]'
                        cur[1].append(f[2])
        except OSError:
            log.exception('Cannot read achievements export %s', self.ach_path)
            return
        self.ach_mtime, self.achievements = m, out
        log.info('Achievements export read: %d achievements, %d complete', len(out), sum(c for c, _ in out.values()))

    def _read_factions(self):
        files = glob.glob(self.fac_glob)
        if not files:
            self.fac_mtime, self.factions = None, {}
            return
        path = max(files, key=os.path.getmtime)
        m = os.path.getmtime(path)
        if (path, m) == (self._fac_file, self.fac_mtime):
            return
        out = {}
        try:
            with open(path, encoding='latin-1') as fh:
                next(fh, None)                                # ID  Name  StandingValue  PointsToMax
                for ln in fh:
                    f = ln.rstrip('\r\n').split('\t')
                    if len(f) >= 3 and f[2].lstrip('-').isdigit():
                        out[f[1]] = int(f[2])
        except OSError:
            log.exception('Cannot read faction export %s', path)
            return
        self._fac_file, self.fac_mtime, self.factions = path, m, out
        log.info('Faction export read: %d factions from %s', len(out), os.path.basename(path))

    def requirements(self, q):
        """{'achievements': [(name, complete, objective)], 'factions': [(faction, need, value|None, ok|None, why)],
        'achieved': quest finished per the achievement export}."""
        ach = [(n, *self.achievements[n]) for n in achievement_names(q) if n in self.achievements]
        ach = [(n, done, objs[0] if objs else '') for n, done, objs in ach]
        fac = []
        for name, need, why in FACTIONS.get(q['name'], []):
            v = self.factions.get(name)
            ok = None if v is None else v >= (MAX if need == 'Max' else CON_MIN[need])
            fac.append((name, need, v, ok, why))
        return {'achievements': ach, 'factions': fac, 'achieved': any(done for _, done, _ in ach)}


def faction_text(name, need, v, ok):
    have = 'not in export' if v is None else ('max' if v >= MAX else f'{v:+d} {con(v)}')
    return f'{name}: {have}  -  need {need.lower()}'


def steps(q, part=None):
    """[(key, part index, text, depth)] in walkthrough order; only one part if part is given."""
    return [(f'{pi}.{si}', pi, text, depth)
            for pi, p in enumerate(q['parts']) if part is None or pi == part
            for si, (text, depth) in enumerate(p['steps'])]


def parent(q, key):
    """Text of the step a sub-step belongs to, or None."""
    pi, si = map(int, key.split('.'))
    p = q['parts'][pi]['steps']
    depth = p[si][1]
    for text, d in reversed(p[:si]):
        if d < depth:
            return text
    return None


class Progress:
    """Steps done, the quest being tracked and the chosen test, per character. Kept in the settings
    file under 'quests': {char: {'active': quest name, 'quests': {name: {'done': [keys], 'part': i}}}}."""

    def __init__(self):
        self.data = load_cfg().get('quests', {})

    def save(self):
        cfg = load_cfg()
        cfg['quests'] = self.data
        save_cfg(cfg)

    def _q(self, char, name):
        return self.data.setdefault(char, {}).setdefault('quests', {}).setdefault(name, {})

    def done(self, char, name):
        return set(self.data.get(char, {}).get('quests', {}).get(name, {}).get('done', ()))

    def set_done(self, char, name, keys, on):
        q = self._q(char, name)
        d = set(q.get('done', ()))
        q['done'] = sorted(d | set(keys) if on else d - set(keys))
        self.save()

    def toggle(self, char, name, key):
        self.set_done(char, name, [key], key not in self.done(char, name))

    def reset(self, char, name):
        self.data.get(char, {}).get('quests', {}).pop(name, None)
        self.save()

    def part(self, char, name):
        """Chosen test (part index) for a quest whose parts can be done in any order, or None."""
        return self.data.get(char, {}).get('quests', {}).get(name, {}).get('part')

    def set_part(self, char, name, part):
        self._q(char, name)['part'] = part
        self.save()

    def active(self, char, classes=()):
        """Quest being tracked: the one picked, else the epic of the first of your classes."""
        name = self.data.get(char, {}).get('active')
        if name in BY_NAME:
            return name
        return next((q['name'] for c in classes for q in QUESTS if q['class'] == c and not q['free']), QUESTS[0]['name'])

    def set_active(self, char, name):
        self.data.setdefault(char, {})['active'] = name
        self.save()

    def focus(self, char, name):
        """(part shown, [steps]) for 'current and next': a free-order quest uses the chosen test, else
        the first test not finished; a normal quest walks all its steps."""
        q, done = BY_NAME[name], self.done(char, name)
        if not q['free']:
            return None, steps(q)
        part = self.part(char, name)
        if part is None or part >= len(q['parts']):
            part = next((pi for pi in range(len(q['parts'])) if any(k not in done for k, *_ in steps(q, pi))), 0)
        return part, steps(q, part)

    def now_next(self, char, name):
        """(part, current step, next step): the first two steps not done, each (key, pi, text, depth) or None."""
        part, todo = self.focus(char, name)
        done = self.done(char, name)
        left = [s for s in todo if s[0] not in done]
        return part, (left[0] if left else None), (left[1] if len(left) > 1 else None)


class QuestTab:
    """Quests tab: quest list on the left, the walkthrough as a checklist on the right."""

    def __init__(self, parent_nb, progress, on_change):
        self.progress, self.on_change = progress, on_change
        self.char, self.classes = '', []
        self.exports = None   # set by the app once a log is open
        self.frame = f = ttk.Frame(parent_nb)
        body = ttk.PanedWindow(f, orient='horizontal')
        body.pack(fill='both', expand=True)

        left = ttk.Frame(body, padding=(8, 8, 0, 8))
        body.add(left, weight=0)
        ttk.Label(left, text='Choose a quest', style='Title.TLabel').pack(anchor='w')
        ttk.Label(left, text='▶ = shown in the quest tracker · double-click to track', style='Status.TLabel').pack(anchor='w', pady=(0, 6))
        self.list = ttk.Treeview(left, columns=('cls', 'done'), selectmode='browse', height=20)
        self.list.heading('#0', text='Quest', anchor='w')
        self.list.heading('cls', text='Class', anchor='w')
        self.list.heading('done', text='Progress', anchor='e')
        self.list.column('#0', width=220)
        self.list.column('cls', width=110)
        self.list.column('done', width=90, anchor='e')
        self.list.tag_configure('group', foreground='#8a909c', font=('Segoe UI', 9, 'bold'))
        self.list.tag_configure('mine', foreground='#e0a84e')
        self.list.tag_configure('complete', foreground='#4fbf6a')
        self.list.tag_configure('tracked', font=('Segoe UI', 10, 'bold'))
        self.list.pack(fill='both', expand=True)
        self.list.bind('<Double-1>', lambda e: self.track())
        self.list.bind('<<TreeviewSelect>>', lambda e: self.show())

        right = ttk.Frame(body, padding=(10, 0, 0, 0))
        body.add(right, weight=1)
        bar = ttk.Frame(right)
        bar.pack(fill='x', pady=(0, 6))
        self.title = ttk.Label(bar, style='Title.TLabel')
        self.title.pack(side='left')
        self.track_btn = ttk.Button(bar, text='Track in overlay', command=self.track)
        self.track_btn.pack(side='left', padx=(12, 0))
        self.test_btn = ttk.Button(bar, text='Do this test', command=self.pick_test)
        ttk.Button(bar, text='Open wiki page', command=lambda: webbrowser.open(self.quest()['url'])).pack(side='right')
        ttk.Button(bar, text='Reset progress', command=self.reset).pack(side='right', padx=(0, 6))
        self.hint = ttk.Label(right, style='Status.TLabel')
        self.hint.pack(anchor='w', pady=(0, 6))
        self.reqs = ttk.Frame(right)   # achievements + faction needs, rebuilt in show()
        self.reqs.pack(fill='x', pady=(0, 6))
        self.tree = ttk.Treeview(right, columns=(), selectmode='browse')
        self.tree.heading('#0', text='Step', anchor='w')
        self.tree.tag_configure('part', foreground='#e0a84e', font=('Segoe UI', 10, 'bold'))
        self.tree.tag_configure('done', foreground='#5c616c')
        self.tree.tag_configure('now', background='#3a4152')
        sb = ttk.Scrollbar(right, orient='vertical', command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        sb.pack(side='right', fill='y')
        self.full = ttk.Label(right, style='Status.TLabel', wraplength=900, justify='left')
        self.full.pack(side='bottom', fill='x', pady=(6, 0))
        self.tree.pack(fill='both', expand=True)
        self.full.bind('<Configure>', lambda e: self.full.config(wraplength=max(200, e.width - 10)))
        self.tree.bind('<<TreeviewSelect>>', lambda e: self.full.config(text=self.step_text()))
        self.tree.bind('<ButtonRelease-1>', self.click)
        self.tree.bind('<Double-1>', lambda e: self.pick_test())
        self.fill_list()

    def quest(self):
        sel = self.list.selection()
        if sel and sel[0] in BY_NAME:
            self._last = sel[0]
        return BY_NAME.get(getattr(self, '_last', None), QUESTS[0])

    def set_char(self, char, classes, exports=None):
        stamp = exports and (exports.ach_mtime, exports.fac_mtime)
        if (char, classes, stamp) != (self.char, self.classes, getattr(self, '_stamp', None)):
            first = (char, classes) != (self.char, self.classes)
            self.char, self.classes, self.exports, self._stamp = char, classes, exports, stamp
            self.fill_list(select=self.progress.active(char, classes) if first else None)

    def fill_list(self, select=None):
        keep = select or (self.quest()['name'] if self.list.get_children() else None)
        self.list.delete(*self.list.get_children())
        active = self.progress.active(self.char, self.classes)
        groups = [('YOUR CLASSES', [q for q in QUESTS if q['class'] in self.classes]),
                  ('OTHER CLASSES', [q for q in QUESTS if q['class'] not in self.classes])]
        for label, qs in groups:
            if not qs:
                continue
            g = self.list.insert('', 'end', text=label, open=True, tags=('group',))
            for q in qs:
                total = sum(len(p['steps']) for p in q['parts'])
                done = len(self.progress.done(self.char, q['name']))
                achieved = bool(self.exports) and self.exports.requirements(q)['achieved']
                tags = ('complete',) if achieved or done >= total else ('mine',) if q['class'] in self.classes else ()
                self.list.insert(g, 'end', iid=q['name'], text=('▶ ' if q['name'] == active else '   ') + q['name'],
                                 values=(q['class'], '✓ achieved' if achieved else f'{done}/{total}  {100 * done // total}%'),
                                 tags=tags + (('tracked',) if q['name'] == active else ()))
        self.list.selection_set(keep or active)
        self.list.see(keep or active)
        self.show()

    def show(self):
        q = self.quest()
        done = self.progress.done(self.char, q['name'])
        part, now, nxt = self.progress.now_next(self.char, q['name'])
        self.title.config(text=q['name'])
        if q['free']:
            self.test_btn.pack(side='left', padx=(6, 0))
            self.hint.config(text=f'Any order. Doing: {q["parts"][part]["title"]}  ·  double-click a test to switch  ·  '
                                  'click a step to check it off')
        else:
            self.test_btn.pack_forget()
            self.hint.config(text='Click a step to check it off. The overlay shows the first step not done '
                                  'and the one after it.')
        self.show_reqs(q)
        y = self.tree.yview()[0]
        self.tree.delete(*self.tree.get_children())
        for pi, p in enumerate(q['parts']):
            keys = [f'{pi}.{si}' for si in range(len(p['steps']))]
            n = sum(k in done for k in keys)
            title = p['title'] or q['name']
            mark = '▶ ' if q['free'] and pi == part else ''
            self.tree.insert('', 'end', iid=f'p{pi}', text=f'{mark}{title}   ({n}/{len(keys)})', open=True, tags=('part',))
            for si, (text, depth) in enumerate(p['steps']):
                key = f'{pi}.{si}'
                tags = ('done',) if key in done else ('now',) if now and key == now[0] else ()
                self.tree.insert(f'p{pi}', 'end', iid=key, tags=tags,
                                 text=('      ' * depth) + ('☑  ' if key in done else '☐  ') + text)
        self.tree.yview_moveto(y)
        self.track_btn.config(text='Tracked in overlay' if q['name'] == self.progress.active(self.char, self.classes)
                              else 'Track in overlay')

    def show_reqs(self, q):
        for wdg in self.reqs.winfo_children():
            wdg.destroy()
        GOOD, BAD, DIM = '#4fbf6a', '#e06c5a', '#8a909c'
        rows = []
        if self.exports:
            r = self.exports.requirements(q)
            for name, done, obj in r['achievements']:
                rows.append(('Achievement', ('✓ ' if done else '○ ') + name + (f'  -  {obj}' if obj else ''),
                             GOOD if done else DIM))
            for name, need, v, ok, why in r['factions']:
                rows.append(('Faction', ('✓ ' if ok else '✗ ' if ok is False else '? ') + faction_text(name, need, v, ok)
                             + f'   ({why})', GOOD if ok else BAD if ok is False else DIM))
            missing = [c for c, have in (('achievements', self.exports.ach_mtime), ('faction', self.exports.fac_mtime))
                       if not have]
            if missing and (achievement_names(q) or q['name'] in FACTIONS):
                rows.append(('Export', 'Type ' + ' and '.join(f'/outputfile {m}' for m in missing)
                             + ' in game to check these', DIM))
        for i, (kind, text, color) in enumerate(rows):
            ttk.Label(self.reqs, text=kind, style='Status.TLabel').grid(row=i, column=0, sticky='nw', padx=(0, 10))
            ttk.Label(self.reqs, text=text, foreground=color, wraplength=900, justify='left').grid(
                row=i, column=1, sticky='w')

    def step_text(self):
        """Full text of the selected step (the list cuts long ones off)."""
        sel = self.tree.selection()
        if not sel or sel[0].startswith('p'):
            return ''
        pi, si = map(int, sel[0].split('.'))
        return self.quest()['parts'][pi]['steps'][si][0]

    def click(self, e):
        key = self.tree.identify_row(e.y)
        if key and not key.startswith('p'):
            self.progress.toggle(self.char, self.quest()['name'], key)
            self.changed()

    def track(self):
        self.progress.set_active(self.char, self.quest()['name'])
        self.changed()

    def pick_test(self):
        q, sel = self.quest(), self.tree.selection()
        if not q['free'] or not sel:
            return
        pi = int(sel[0][1:] if sel[0].startswith('p') else sel[0].split('.')[0])
        self.progress.set_part(self.char, q['name'], pi)
        self.changed()

    def reset(self):
        q = self.quest()
        if messagebox.askyesno('Reset progress', f'Uncheck every step of {q["name"]} for this character?',
                               parent=self.frame):
            self.progress.reset(self.char, q['name'])
            self.changed()

    def changed(self):
        self.fill_list()
        self.on_change()


if __name__ == '__main__':   # self-test on a throwaway character
    pr = Progress.__new__(Progress)
    pr.data, pr.save = {}, lambda: None
    sk = 'Shadow Knight Epic'
    assert pr.active('x', ['Monk', 'Shadow Knight']) == 'Monk Epic'
    _, now, nxt = pr.now_next('x', sk)
    assert now[0] == '0.0' and nxt[0] == '0.1'
    pr.toggle('x', sk, '0.0')
    assert pr.now_next('x', sk)[1][0] == '0.1'
    ct = "Crusader's Tests"
    assert pr.now_next('x', ct)[0] == 0          # no test picked: first unfinished
    pr.set_part('x', ct, 2)
    part, now, _ = pr.now_next('x', ct)
    assert part == 2 and now[0] == '2.0', now
    assert all(q['parts'] and all(p['steps'] for p in q['parts']) for q in QUESTS)
    assert parent(BY_NAME[ct], '2.2') == 'Kill Froglok Raiders in Swamp of No Hope'
    print('ok')
