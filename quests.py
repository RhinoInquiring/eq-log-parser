"""Quest walkthroughs (class epics, Crusader's Tests) from eqlwiki.com, with per-character progress,
and the app's Quests tab."""
import glob
import logging
import os
import re
import tkinter as tk
import webbrowser
from tkinter import messagebox, ttk

import catalog
from overlay import load_cfg, save_cfg
from loc_data import LOCS
from quest_data import QUESTS

log = logging.getLogger('eqparser.quests')
BY_NAME = {q['name']: q for q in QUESTS}
TITLES = {q['url'].removeprefix(catalog.WIKI).replace('_', ' '): q['name'] for q in QUESTS}   # wiki page -> quest name here
for _q in catalog.CATALOG:   # quests from 'All quests' that have steps: tracked only when you pick them
    if _q['parts'] and _q['name'] not in TITLES:
        BY_NAME.setdefault(_q['name'], {
            'name': _q['name'], 'class': ', '.join(_q['classes']) if len(_q['classes']) < 3 else 'Several', 'epic': False,
            'free': _q['name'].endswith('Plane of Sky Tests'), 'for': None, 'url': catalog.url(_q['name']), 'parts': _q['parts']})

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
    "Zimel's Blades (SoulFire)": [('Knights of Truth', 'Warmly', 'Valeron Dushire takes the Testimony of Truth'),
                                  ('Priests of Life', 'Warmly', 'Brother Hayle in Splitpaw')],
    'The Fiery Avenger': [('Deepwater Knights', 'Warmly', 'Inte Akera; Kerra Isle mobs give +5 each')],
}


def con(value):
    return next(name for v, name in CONS if value >= v)


# wiki quest -> the achievements that together mean it is finished, where the game has another name for it
ACHIEVEMENTS = {'Key to Charasis Quest': ['Key to Charasis'], "Sebilis and Veeshan's Peak Key Quest": ['Trakanon Idol', 'Key of Veeshan'],
                'Hate, Betrayal, and Trust': ['Be Our Guest']}


def achievement_names(q):
    """Achievement names the game uses for a quest's completion: any one of them for an epic, else all."""
    if not q['epic']:
        return ACHIEVEMENTS.get(q['name'], [])
    c = q['class']
    # the game writes 'Shadowknight Epic 1.0' but 'Collections: Shadow Knight Epic'
    return list(dict.fromkeys([f'{c} Epic 1.0', f'{c.replace(" ", "").capitalize()} Epic 1.0', f'Collections: {c} Epic']))


class Exports:
    """The game's achievement and faction exports (/outputfile achievements, /outputfile faction); reread on change.
    achievements: name -> (complete, [objective texts]); factions: name -> standing value in the export;
    raids: [(zone, [(boss, beaten)])] of the raid achievements; live: the factions with the log's changes since;
    logged: achievements the log says you completed. Both set by the app."""

    def __init__(self, game_dir, name_server):
        self.ach_path = os.path.join(game_dir, f'{name_server}-Achievements.txt')
        self.fac_glob = os.path.join(game_dir, f'{name_server}-*-Factions.txt')   # one per class played
        self.achievements, self.factions, self.live, self.logged, self.raids = {}, {}, {}, set(), []
        self.ach_mtime = self.fac_mtime = None
        self._fac_file = None

    @property
    def stamp(self):
        """Changes when something a quest shows may have changed."""
        return self.ach_mtime, self.fac_mtime, len(self.logged), tuple(self.live.get(n) for fs in FACTIONS.values() for n, *_ in fs)

    def refresh(self):
        self._read_achievements()
        self._read_factions()

    def _read_achievements(self):
        try:
            m = os.path.getmtime(self.ach_path)
        except OSError:
            self.ach_mtime, self.achievements, self.raids = None, {}, []
            return
        if m == self.ach_mtime:
            return
        out, cur, raids, raid = {}, None, [], False
        try:
            with open(self.ach_path, encoding='latin-1') as fh:
                for ln in fh:
                    f = ln.rstrip('\r\n').split('\t')
                    if len(f) == 1:                       # 'EverQuest: Raids'
                        raid = f[0].endswith(': Raids')
                    elif len(f) == 2:                     # 'C|I <tab> name'
                        cur = out[f[1]] = (f[0] == 'C', [])
                        if raid:
                            raids.append((f[1].removeprefix('Conqueror of '), []))
                    elif len(f) >= 3 and cur and f[2]:    # 'C|I <tab><tab> objective [<tab> progress]'
                        cur[1].append(f[2])
                        if raid:
                            raids[-1][1].append((f[2], f[0] == 'C'))
        except OSError:
            log.exception('Cannot read achievements export %s', self.ach_path)
            return
        self.ach_mtime, self.achievements, self.raids = m, out, raids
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

    def has(self, achievement):
        return achievement in self.logged or self.achievements.get(achievement, (False,))[0]

    def completed(self, title):
        """Do your achievements say this wiki quest is finished?"""
        q = BY_NAME.get(TITLES.get(title, title))
        if q and q['epic']:
            return any(map(self.has, achievement_names(q)))
        return all(map(self.has, ACHIEVEMENTS.get(title, [title])))

    def requirements(self, q):
        """{'achievements': [(name, complete, objective)], 'factions': [(faction, need, value|None, ok|None, why)],
        'achieved': quest finished per the achievement export}."""
        ach = [(n, self.has(n), next(iter(self.achievements.get(n, (0, []))[1]), '')) for n in achievement_names(q)
               if n in self.achievements or n in self.logged]
        fac = []
        for name, need, why in FACTIONS.get(q['name'], []):
            v = self.live.get(name)
            ok = None if v is None else v >= (MAX if need == 'Max' else CON_MIN[need])
            fac.append((name, need, v, ok, why))
        return {'achievements': ach, 'factions': fac, 'achieved': bool(ach) and (any if q['epic'] else all)(done for _, done, _ in ach)}


def faction_text(name, need, v, ok):
    have = 'unknown' if v is None else ('max' if v >= MAX else f'{v:+d} {con(v)}')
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


# where a step hands you an item: 'receive X', 'loot a X', 'forage X', 'to make X'... up to the end of that clause
OBTAIN = re.compile(r'\b(?:receive|receieve|loot|forage|make|acquire|obtain|buy|purchase|craft|get)\b(.*?)(?=[.;!(]| to | then |$)',
                    re.I)
NUMBERS = {'a': 1, 'an': 1, 'two': 2, 'three': 3, 'four': 4, 'five': 5, 'six': 6, 'seven': 7, 'eight': 8}
COPY = '⧉'   # marks a click-to-copy waypoint
VERB = re.compile(r'\s*(give|hand|turn|return|bring|take|speak|talk|hail|say|combine|kill|slay|go|travel)\b', re.I)
EPICS = [q for q in QUESTS if q['epic']]   # class epics; not the quests that make an item for one


def obtained(q, names):
    """Items from names (item key -> name) a quest's steps hand you: {step key: {item key: how many}}.
    A sub-step under 'Forage the following four items' / 'Acquire ...' counts as obtaining what it names."""
    if not names:
        return {}
    alt = '|'.join(re.escape(n) for n in sorted(names.values(), key=len, reverse=True))
    # an entry of the clause's list must start with the item: 'the Chunk of Tundra', '3 Pearls', not 'Enchanted Diamond'
    item = re.compile(rf'\s*(?:(?:the|some|of|(\d+|{"|".join(NUMBERS)}))\s+)*(?:x\s*)?({alt})(?:e?s)?(?![\w\'])', re.I)
    by_name = {n.lower(): k for k, n in names.items()}
    out = {}
    for key, pi, text, depth in steps(q):
        text = re.split(r'\bNOTE\b', text, flags=re.I)[0]   # 'NOTE: if you forage a Rose first...' is advice
        parts = [m.group(1) for m in OBTAIN.finditer(text)]
        up = parent(q, key)
        if up and OBTAIN.search(up) and not VERB.match(text):
            parts.append(text.split('.')[0])          # 'Chilled Tundra Root from Everfrost.' under 'Forage the following...'
        hits = {}
        for seg in parts:
            for entry in re.split(r',|\band\b|&', seg):
                m = item.match(entry)
                if m:
                    n, k = m.group(1), by_name[m.group(2).lower()]
                    hits[k] = hits.get(k, 0) + (int(n) if n and n.isdigit() else NUMBERS.get((n or 'a').lower(), 1))
        if hits:
            out[key] = hits
    return out


def bags(counts, names):
    """Epic steps whose item you hold. {quest: {step key: [(name, held, needed by this quest,
    needed by every epic, [(other quest, how many)])]}}."""
    per = {q['name']: obtained(q, names) for q in EPICS}
    need = {}   # item key -> {quest: how many}
    for qn, st in per.items():
        for hits in st.values():
            for k, n in hits.items():
                need.setdefault(k, {})[qn] = need.setdefault(k, {}).get(qn, 0) + n
    return {qn: {key: [(names[k], counts.get(k, 0), need[k][qn], sum(need[k].values()),
                        [(o, n) for o, n in need[k].items() if o != qn]) for k in hits]
                 for key, hits in st.items()}
            for qn, st in per.items() if st}


def bag_text(items, where=None):
    """'You have: Chunk of Tundra [Bank 2]  ·  also Ranger  (1/2 held)' for one step; where: item key -> its places."""
    from epic import item_key, where_text
    out = []
    for name, held, this, total, others in items:
        t = name + (f' ×{held}' if held > 1 else '')
        at = where_text((where or {}).get(item_key(name)))
        t += f'  [{at}]' if at else ''
        if others:
            t += '  ·  also ' + ', '.join(o.replace(' Epic', '') + (f' ×{n}' if n > 1 else '') for o, n in others)
            t += f'  ({min(held, total)}/{total} held)'
        elif this > 1:
            t += f'  ({min(held, this)}/{this})'
        out.append(t)
    return 'You have: ' + ';  '.join(out)


def bag_short(items):
    return ', '.join(f'{n} {min(h, t)}/{t}' if t > 1 else n for n, h, _, t, _ in items)


INLINE = re.compile(r'\(\s*([+-]?\d+)\s*,\s*([+-]?\d+)(?:\s*,\s*[+-]?\d+)?\s*(?:\)|in\b|,)')   # '(-2300, -930 in East Karana)'


def way(a, b):
    return f'/way {a}, {b}'


SAY = re.compile(r'\b(?:say|saying|ask|asks|tell)\b(.*)', re.I)
QUOTED = re.compile(r'''["\u201c]([^"\u201d]+)["\u201d]|(?<!\w)'([^"]+?)'(?!\w)''')   # "what beast" or 'What prophecy?'


def step_says(text):
    """['/say what beast', ...]: what a step tells you to say, in quotes on the wiki."""
    m = SAY.search(text)
    return [catalog.say((a or b).strip(' ,')) for a, b in QUOTED.findall(m[1])] if m else []


def _srcs(key):
    """item_ways() rows' (source, zone, point), same order."""
    return [(src, zone, p) for src, zone, pts in LOCS.get(key, ()) for p in (pts or [None])]


def item_ways(key):
    """[(text, /way command or None)] for an epic item: each source with its coordinates."""
    out = []
    for src, zone, pts in LOCS.get(key, ()):
        if not pts:
            out.append((f'{src} · {zone}', None))
        for a, b, note in pts:
            out.append((f'{src} · {zone}' + (f' ({note})' if note else ''), way(a, b)))
    return out


def _step_ways():
    """({quest: {step key: [(text, /way)]}}, {quest: {checklist item key: how many its steps hand you}},
    {quest: {step key: [checklist item names it hands you]}}).
    Waypoints: coordinates written in the step, then where the items it hands you come from."""
    import epic
    names = {r['key']: r['item'] for r in epic.ITEMS}
    out, need, items = {}, {}, {}
    for q in EPICS:
        got = obtained(q, names)
        items[q['name']] = {key: [names[k] for k in hits] for key, hits in got.items()}
        for key, pi, text, depth in steps(q):
            w = [('in the step', way(*m.groups())) for m in INLINE.finditer(text)]
            low = text.lower()
            for k in got.get(key, ()):
                ws = [(src, zone, t, c) for (src, zone, _), (t, c) in zip(_srcs(k), item_ways(k)) if c]
                named = [x for x in ws if x[0].lower() in low or epic.zone_key(x[1]) in epic.zone_key(low)]
                w += [(f'{names[k]}: {t}', c) for _, _, t, c in named]   # skip sources the step doesn't name
            if w:
                out.setdefault(q['name'], {})[key] = list(dict.fromkeys(w))
            for k, n in got.get(key, {}).items():
                need.setdefault(q['name'], {})[k] = need.setdefault(q['name'], {}).get(k, 0) + n
    for q in BY_NAME.values():   # a part's title has the phrase of a Plane of Sky test: under the part's own key
        for key, text in [(k, t) for k, _, t, _ in steps(q)] + [(str(pi), p['title'] or '') for pi, p in enumerate(q['parts'])]:
            if said := step_says(text):
                out.setdefault(q['name'], {}).setdefault(key, []).extend(('in the step', c) for c in said)
    return out, need, items


def item_zone(r):
    """Zone for an epic checklist row; 'N/A' for an item from another quest or with no stated source."""
    return 'N/A' if r['how'].lower().startswith(('prerequisite quest', 'source not stated')) else r['zone']


def item_rows(q, counts):
    """The epic zone checklist's items for a quest's class, one row per item:
    [(first checklist row, held, needed here, [(other class, n)])]."""
    import epic
    if not q['epic']:
        return []
    qty = lambda r: int(m.group(1)) if (m := re.search(r'\(x(\d+)\)', r['how'])) else 1
    need = {}   # item key -> {class: how many}: the checklist, or the walkthrough steps when they ask for more
    for r in epic.ITEMS:
        for c in r['classes']:
            need.setdefault(r['key'], {})[c] = need.setdefault(r['key'], {}).get(c, 0) + qty(r)
    for qn, st in STEP_NEED.items():
        for k, n in st.items():
            c = BY_NAME[qn]['class']
            need[k][c] = max(need[k].get(c, 0), n)
    out, seen = [], set()
    for r in epic.ITEMS:
        if q['class'] in r['classes'] and r['key'] not in seen:
            seen.add(r['key'])
            n = need[r['key']]
            out.append((r, counts.get(r['key'], 0), n[q['class']], [(c, k) for c, k in n.items() if c != q['class']]))
    return out


WAYS, STEP_NEED, STEP_ITEMS = _step_ways()


class Progress:
    """Steps done, the quest being tracked and the chosen test, per character. Kept in the settings
    file under 'quests': {char: {'active': quest name, 'complete': [wiki titles you marked], 'quests': {name: {'done': [keys], 'part': i}}}}."""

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

    def complete(self, char):
        return self.data.get(char, {}).get('complete', [])

    def set_complete(self, char, title, on):
        self.data.setdefault(char, {})['complete'] = sorted(set(self.complete(char)) | {title} if on else set(self.complete(char)) - {title})
        self.save()

    def set_done(self, char, name, keys, on):
        q = self._q(char, name)
        d = set(q.get('done', ()))
        q['done'] = sorted(d | set(keys) if on else d - set(keys))
        self.save()

    def mark_held(self, char, bag):
        """Check off epic steps whose item you hold enough of, once each, so unchecking one later sticks.
        bag = bags() output. Returns True if anything changed."""
        changed = False
        for name, st in bag.items():
            keys = {k for k, items in st.items() if all(held >= this for _, held, this, _, _ in items)}
            q = self.data.get(char, {}).get('quests', {}).get(name, {})
            new = keys - set(q.get('auto', ()))
            if new:
                q = self._q(char, name)
                q['auto'] = sorted(set(q.get('auto', ())) | new)
                q['done'] = sorted(set(q.get('done', ())) | new)
                changed = True
                log.info('Checked off %d %s steps from items in bags', len(new), name)
        if changed:
            self.save()
        return changed

    def toggle(self, char, name, key):
        self.set_done(char, name, [key], key not in self.done(char, name))

    def reset(self, char, name):
        self.data.get(char, {}).get('quests', {}).pop(name, None)
        self.save()

    def add(self, char, name):
        self._q(char, name)
        self.set_active(char, name)

    def added(self, char):
        """Quests picked from 'All quests', until their progress is reset."""
        d, own = self.data.get(char, {}), {q['name'] for q in QUESTS}
        return [BY_NAME[n] for n in sorted({*d.get('quests', ()), d.get('active')} - {None}) if n in BY_NAME and n not in own]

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
        return next((q['name'] for c in classes for q in QUESTS if q['class'] == c and q['epic']), QUESTS[0]['name'])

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


class CellButtons:
    """Real buttons laid over one column's cells of a Treeview (a Treeview can't hold widgets): one per
    shown row whose cell has text, moved whenever the list scrolls, resizes, opens or closes."""

    def __init__(self, tv, col, scrollbar, command):
        self.tv, self.col, self.command, self.pool, self._pending = tv, col, command, [], False
        tv.configure(yscrollcommand=lambda *a: (scrollbar.set(*a), self.later()))
        for ev in ('<Configure>', '<<TreeviewOpen>>', '<<TreeviewClose>>'):
            tv.bind(ev, lambda e: self.later(), add='+')

    def later(self):
        if not self._pending:
            self._pending = True
            self.tv.after_idle(self.place)

    def _rows(self, parent=''):
        for iid in self.tv.get_children(parent):
            yield iid
            if self.tv.item(iid, 'open'):
                yield from self._rows(iid)

    def place(self):
        self._pending = False
        tv, n = self.tv, 0
        for iid in self._rows():
            text = tv.set(iid, self.col)
            bb = text and tv.bbox(iid, self.col)
            if not bb:
                continue
            if n == len(self.pool):
                self.pool.append(ttk.Button(tv, style='Cell.TButton', takefocus=False))
            b = self.pool[n]
            n += 1
            b.configure(text=f'{COPY}  {text.split("  (")[0]}', command=lambda iid=iid, b=b: self.command(iid, b))
            b.place(x=bb[0] + 2, y=bb[1] + 1, width=bb[2] - 4, height=bb[3] - 2)
        for b in self.pool[n:]:
            b.place_forget()


class StepList:
    """The walkthrough as word-wrapped text: part headings, then each step with its checkbox, a copy
    button per /way and what you hold for it. Click a step to check it off; click a heading to pick that
    part (free-order quests)."""
    INDENT, BOX = 24, 22   # px per depth level; hanging indent past the checkbox

    def __init__(self, parent, on_toggle, on_part, on_copy, icon):
        self.on_toggle, self.on_part, self.on_copy, self.icon = on_toggle, on_part, on_copy, icon   # icon(item) -> image
        self.buttons, self.part = [], None   # embedded buttons; last heading/step part clicked
        self.t = t = tk.Text(parent, wrap='word', bg='#23262e', fg='#d7dae0', relief='flat', borderwidth=0,
                             highlightthickness=0, font=('Segoe UI', 10), padx=8, pady=6, cursor='arrow',
                             spacing1=2, spacing3=2)
        sb = ttk.Scrollbar(parent, orient='vertical', command=t.yview)
        t.configure(yscrollcommand=sb.set)
        sb.pack(side='right', fill='y')
        t.pack(fill='both', expand=True)
        t.tag_configure('part', foreground='#e0a84e', font=('Segoe UI', 10, 'bold'), spacing1=10, spacing3=4)
        for d in range(5):
            x = 6 + self.INDENT * d
            t.tag_configure(f'd{d}', lmargin1=x, lmargin2=x + self.BOX)          # step: hang past the box
            t.tag_configure(f'b{d}', lmargin1=x + self.BOX, lmargin2=x + self.BOX)  # its in-bags line
        t.tag_configure('done', foreground='#5c616c')
        t.tag_configure('now', background='#3a4152')
        t.tag_configure('held', foreground='#4fbf6a', font=('Segoe UI', 9))
        t.tag_configure('short', foreground='#e0a84e', font=('Segoe UI', 9))
        t.tag_configure('box', font=('Segoe UI Symbol', 10))
        t.bind('<Button-1>', self._click)
        t.bind('<Motion>', lambda e: t.configure(cursor='hand2' if self._at(e) else 'arrow'))
        t.bind('<MouseWheel>', lambda e: t.yview_scroll(-e.delta // 120 * 3, 'units') or 'break')
        t.configure(state='disabled')

    def _at(self, e):
        """('k', step key) or ('p', part index) under the mouse, or None."""
        for tag in self.t.tag_names(self.t.index(f'@{e.x},{e.y}')):
            if tag[:2] in ('k:', 'p:'):
                return tag[0], tag[2:]
        return None

    def _click(self, e):
        hit = self._at(e)
        if hit:
            kind, v = hit
            self.part = int(v) if kind == 'p' else int(v.split('.')[0])
            (self.on_part(self.part) if kind == 'p' else self.on_toggle(v))
        return 'break'   # no text selection / cursor

    def _copies(self, ways, tags):
        """A copy button per /way or /say, at the end of the line being written."""
        t = self.t
        for _, cmd in ways:
            btn = ttk.Button(t, text=f'{COPY}  {cmd.removeprefix("/say ")}', style='Cell.TButton', takefocus=False)
            btn.configure(command=lambda cmd=cmd, btn=btn: self.on_copy(cmd, btn))
            t.insert('end', ' ', tags)
            t.window_create('end', window=btn, align='center', padx=2)
            for tag in tags:                 # keeps the step's indent when the button wraps
                t.tag_add(tag, 'end-2c')
            self.buttons.append(btn)

    def fill(self, q, done, now, part, bag, ways, items, where):
        """now: key of the step to do now; part: chosen part of a free-order quest; bag / ways / items (item names
        the step hands you, shown as icons): per step key."""
        t = self.t
        # keep the line at the top (a fraction drifts: buttons and icons change line heights after layout)
        top = t.index('@0,0') if q['name'] == getattr(self, '_quest', None) else '1.0'
        self._quest = q['name']
        t.configure(state='normal')
        t.delete('1.0', 'end')
        for b in self.buttons:
            b.destroy()
        self.buttons = []
        for pi, p in enumerate(q['parts']):
            n = sum(f'{pi}.{si}' in done for si in range(len(p['steps'])))
            mark = '▶ ' if q['free'] and pi == part else ''
            t.insert('end', f'{mark}{p["title"] or q["name"]}   ({n}/{len(p["steps"])})', ('part', f'p:{pi}'))
            self._copies(ways.get(str(pi), []), ('part',))
            t.insert('end', '\n', ('part', f'p:{pi}'))
            for si, (text, depth) in enumerate(p['steps']):
                key = f'{pi}.{si}'
                d = min(depth, 4)
                tags = (f'd{d}', f'k:{key}') + (('done',) if key in done else ('now',) if key == now else ())
                t.insert('end', '☑' if key in done else '☐', tags + ('box',))
                t.insert('end', ' ', tags)
                for name in items.get(key, []):
                    img = self.icon(name)
                    if img:
                        t.image_create('end', image=img, align='center', padx=1)
                        for tag in tags:
                            t.tag_add(tag, 'end-2c')
                t.insert('end', ' ' + text, tags)
                self._copies(ways.get(key, [])[:4], tags)
                t.insert('end', '\n', tags)   # tagging the newline carries the 'now' highlight to the edge
                held = bag.get(key)
                if held:
                    short = any(h < total or others for _, h, _, total, others in held)
                    t.insert('end', '🎒 ' + bag_text(held, where) + '\n', (f'b{d}', f'k:{key}', 'short' if short else 'held'))
        t.configure(state='disabled')
        t.yview(top)


class QuestTab:
    """Quests tab. catalog.py lists the quests and shows their details; this adds the pages for quests with steps:
    the walkthrough as a checklist and, for class epics, the items it needs."""

    def __init__(self, parent_nb, progress, on_change, make_tree):
        self.progress, self.on_change = progress, on_change
        self.char, self.classes = '', []
        self.exports = None   # set by the app once a log is open
        self.where = {}   # item key -> {(place, spot): how many}
        self.bag, self.counts = {}, {}   # bags() output and item key -> how many held, from the inventory export
        self.want = 0         # page of the right side last clicked: kept from quest to quest where there is one
        self.frame = f = ttk.Frame(parent_nb)
        self.nb = ttk.Notebook(f)   # All quests | Items you hold
        self.nb.pack(fill='both', expand=True)
        self.catalog = c = catalog.CatalogPages(self.nb, make_tree, self.status, self.show)
        c.copy, c.completed = self.copy_way, self.completed
        self.reqs, self.pages = c.reqs, c.pages
        self.track_btn = ttk.Button(c.btns, text='Track in overlay', command=self.track)
        self.reset_btn = ttk.Button(c.btns, text='Reset progress', command=self.reset)
        self.done_btn = ttk.Button(c.btns, command=self.mark_complete)
        self.done_btn.pack(side='left', padx=(6, 0))
        self.pages.bind('<ButtonRelease-1>', lambda e: setattr(self, 'want', self.pages.index('current')))
        walk = ttk.Frame(self.pages, padding=(0, 8, 0, 0))
        self.pages.add(walk, text='Walkthrough')
        bar = ttk.Frame(walk)
        bar.pack(fill='x', pady=(0, 6))
        self.test_btn = ttk.Button(bar, text='Do this test', command=self.pick_test)
        self.hint = ttk.Label(bar, style='Status.TLabel', wraplength=600, justify='left')
        self.hint.pack(side='left')
        st = ttk.Style(self.frame)
        st.configure('Cell.TButton', background='#2f4466', foreground='#dbe7ff', padding=(6, 0), font=('Segoe UI', 9),
                     borderwidth=0, anchor='w')
        st.map('Cell.TButton', background=[('active', '#3d5a86'), ('pressed', '#4a6ea3')])
        self.item_icon = lambda icon_id, size=18: ''   # set by the app once the game's icons are found
        self.steps = StepList(walk, self.toggle, self.pick_part, self.copy_way, self.icon)

        items = ttk.Frame(self.pages)
        self.pages.add(items, text='Epic items')
        ttk.Label(items, text='Epic items from the wiki zone checklist, counted from your /outputfile inventory export. '
                              'Orange = another epic needs it too, so keep enough for both. '
                              'The waypoint buttons copy a /way to paste in game.',
                  style='Status.TLabel', wraplength=700, justify='left').pack(anchor='w', pady=(6, 4))
        self.items = ttk.Treeview(items, columns=('held', 'where', 'zone', 'how', 'way', 'also'), selectmode='browse')
        for col, text, w, anchor in (('#0', 'Item', 175, 'w'), ('held', 'Held', 45, 'center'), ('where', 'Where it is', 90, 'w'),
                                     ('zone', 'Zone', 110, 'w'),
                                     ('how', 'How to get it', 115, 'w'), ('way', 'Waypoint', 145, 'w'),
                                     ('also', 'Also needed for', 110, 'w')):
            self.items.heading(col, text=text, anchor=anchor)
            self.items.column(col, width=w, minwidth=w * 3 // 4, anchor=anchor, stretch=col in ('#0', 'how'))
        self.items.tag_configure('held', foreground='#4fbf6a')
        self.items.tag_configure('short', foreground='#e0a84e')
        sb = ttk.Scrollbar(items, orient='vertical', command=self.items.yview)
        self.item_btns = CellButtons(self.items, 'way', sb, lambda iid, b: self.copy_way(self.item_cmd(iid), b))
        sb.pack(side='right', fill='y')
        self.item_ways = ttk.Frame(items)              # copy buttons for the selected item's waypoints
        self.item_ways.pack(side='bottom', fill='x', pady=(4, 0))
        self.item_where = ttk.Label(items, style='Status.TLabel', wraplength=700, justify='left')
        self.item_where.pack(side='bottom', fill='x', pady=(6, 0))
        self.items.pack(fill='both', expand=True)
        self.items.bind('<<TreeviewSelect>>', lambda e: self.item_selected())
        self.catalog.refresh()

    def quest(self):
        """The picked quest's walkthrough, or None."""
        title = self.catalog.picked()
        return BY_NAME.get(TITLES.get(title, title))

    def status(self, title):
        """What the quest list shows of a walkthrough: see CatalogPages."""
        q = BY_NAME.get(TITLES.get(title, title))
        return q and {'done': len(self.progress.done(self.char, q['name'])), 'total': sum(len(p['steps']) for p in q['parts']),
                      'achieved': bool(self.exports) and self.exports.requirements(q)['achieved'],
                      'tracked': q['name'] == self.progress.active(self.char, self.classes)}

    def completed(self, title):
        """How we know a quest is finished: 'achievement', 'you' (marked it), 'steps' (all checked off), or ''."""
        if self.exports and self.exports.completed(title):
            return 'achievement'
        if title in self.progress.complete(self.char):
            return 'you'
        s = self.status(title)
        return 'steps' if s and s['total'] and s['done'] >= s['total'] else ''

    def mark_complete(self, title=None):
        """Mark a quest as completed, or take the mark off again; without a title the picked one."""
        if title := title or self.catalog.picked():
            self.progress.set_complete(self.char, title, title not in self.progress.complete(self.char))
            self.fill_list()

    def set_char(self, char, classes, exports=None, bag=None, counts=None, bag_stamp=None, where=None):
        stamp = (exports and exports.stamp, bag_stamp)
        if (char, classes, stamp) != (self.char, self.classes, getattr(self, '_stamp', None)):
            self.bag, self.counts, self.where = bag or {}, counts or {}, where or {}
            first = (char, classes) != (self.char, self.classes)
            self.char, self.classes, self.exports, self._stamp = char, classes, exports, stamp
            self.catalog.update(classes, self.counts, self.where)
            title = next((t for t in catalog.BY_TITLE if TITLES.get(t, t) == self.progress.active(char, classes)), None)
            if first and self.catalog.quests.exists(title):
                self.catalog.quests.selection_set(title)
                self.catalog.quests.yview_moveto(0)   # the tracked quest is the first row

    def fill_list(self):
        """Redraw after progress changed here or in the overlay."""
        self.catalog.fill_quests()

    def show(self):
        """Fill the walkthrough pages for the picked quest, or hide them if it has none."""
        q = self.quest()
        for w in self.reqs.winfo_children():
            w.destroy()
        self.reqs.config(height=1)   # an emptied frame keeps its old height otherwise
        for i, there in ((1, bool(q)), (2, bool(q and q['epic']))):
            self.pages.tab(i, state='normal' if there else 'hidden')
        self.pages.select(self.want if self.pages.tab(self.want, 'state') == 'normal' else 1 if q and self.want else 0)
        self.track_btn.pack_forget()
        self.reset_btn.pack_forget()
        title = self.catalog.picked()
        how = self.completed(title) if title else ''
        self.done_btn.config(state='normal' if title and how in ('', 'you') else 'disabled', text={
            '': 'Mark as completed', 'you': '✓ Completed  ·  undo', 'steps': '✓ Every step done', 'achievement': '✓ Completed (achievement)'}[how])
        if not q:
            return
        self.track_btn.pack(side='left', padx=(0, 6), before=self.catalog.wiki)
        self.reset_btn.pack(side='left', padx=(6, 0))
        done = self.progress.done(self.char, q['name'])
        part, now, nxt = self.progress.now_next(self.char, q['name'])
        if q['free']:
            self.test_btn.pack(side='left', padx=(0, 10), before=self.hint)
            self.hint.config(text=f'Any order. Doing: {q["parts"][part]["title"]}  ·  click a test\'s heading to switch  ·  '
                                  'click a step to check it off')
        else:
            self.test_btn.pack_forget()
            self.hint.config(text='Click a step to check it off. The overlay shows the first step not done '
                                  'and the one after it.')
        self.show_reqs(q)
        self.steps.fill(q, done, now and now[0], part, self.bag.get(q['name'], {}), WAYS.get(q['name'], {}),
                        STEP_ITEMS.get(q['name'], {}), self.where)
        self.show_items(q)
        self.track_btn.config(text='Tracked in overlay' if q['name'] == self.progress.active(self.char, self.classes)
                              else 'Track in overlay')

    def show_reqs(self, q):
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
            ttk.Label(self.reqs, text=text, foreground=color, wraplength=600, justify='left').grid(
                row=i, column=1, sticky='w')

    def show_items(self, q):
        self.items.delete(*self.items.get_children())
        from epic import where_text
        rows = item_rows(q, self.counts)
        if not rows:
            self.item_btns.later()
            return
        have = 0
        for r, held, need, others in sorted(rows, key=lambda x: (x[1] >= x[2], x[0]['item'])):
            total = need + sum(n for _, n in others)
            have += held >= need
            tag = ('short',) if others and held < total else ('held',) if held >= need else ()
            also = ', '.join(c + (f' ×{n}' if n > 1 else '') for c, n in others)
            ways = [c for _, c in item_ways(r['key']) if c]
            self.items.insert('', 'end', iid=r['key'], tags=tag, text=('✓  ' if held >= need else '○  ') + r['item'],
                              image=self.icon(r['item']),
                              values=(f'{held}/{total if others else need}', where_text(self.where.get(r['key'])), item_zone(r), r['how'],
                                      ways[0] + (f'  (+{len(ways) - 1} more)' if len(ways) > 1 else '') if ways else '', also))
        self.pages.tab(2, text=f'Epic items  {have}/{len(rows)}')
        self.item_btns.later()

    def icon(self, item):
        """Item icon from the epic checklist's icon numbers, or ''."""
        import epic
        n = epic.ICON.get(item)
        return self.item_icon(n, 18) if n else ''

    def item_selected(self):
        self.item_where.config(text=self.where_text())
        sel = self.items.selection()
        self._way_buttons(self.item_ways, [(t, c) for t, c in item_ways(sel[0]) if c] if sel else [])

    def _way_buttons(self, bar, ways):
        """One 'Copy /way' button per waypoint (first 4), each with where it points."""
        for w in bar.winfo_children():
            w.destroy()
        for t, cmd in ways[:4]:
            b = ttk.Button(bar, text=f'{COPY}  Copy {cmd}', style='Cell.TButton')
            b.configure(command=lambda cmd=cmd, b=b: self.copy_way(cmd, b))
            b.pack(side='left', ipady=3)
            if t != 'in the step':
                ttk.Label(bar, text=t, style='Status.TLabel').pack(side='left', padx=(6, 14))
            else:
                ttk.Frame(bar, width=10).pack(side='left')

    def item_cmd(self, key=None):
        key = key or (self.items.selection() or [None])[0]
        ways = key and [c for _, c in item_ways(key) if c]
        return ways[0] if ways else None

    def copy_way(self, cmd, button=None):
        """Put a /way or /say command on the clipboard, to paste into the game's chat; the button shows 'Copied' a moment."""
        if not cmd:
            return
        self.frame.clipboard_clear()
        self.frame.clipboard_append(cmd)
        if button:
            text = button.cget('text')
            button.configure(text='✓  Copied')
            button.after(900, lambda: button.winfo_exists() and button.cget('text') == '✓  Copied'
                         and button.configure(text=text))
        self.hint.config(text=f'Copied  {cmd}  - paste it into the game chat (Ctrl+V).')

    def toggle(self, key):
        self.progress.toggle(self.char, self.quest()['name'], key)
        self.changed()

    def pick_part(self, pi):
        if self.quest()['free']:
            self.progress.set_part(self.char, self.quest()['name'], pi)
            self.changed()

    def track(self):
        self.progress.add(self.char, self.quest()['name'])
        self.changed()

    def pick_test(self):
        """'Do this test': the test of the heading or step clicked last."""
        if self.steps.part is not None:
            self.pick_part(self.steps.part)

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
    # items in bags: obtain steps only, plural / numbered, sub-steps under 'Forage the following...'
    names = {'chilled tundra root': 'Chilled Tundra Root', 'diamond': 'Diamond', 'pearlescent fragment': 'Pearlescent Fragment'}
    b = bags({'chilled tundra root': 1, 'diamond': 5, 'pearlescent fragment': 1}, names)
    assert b['Druid Epic']['1.1'] == [('Chilled Tundra Root', 1, 1, 2, [('Ranger Epic', 1)])], b['Druid Epic']
    assert b['Cleric Epic']['2.2'][0][2] == 4                  # 'get 4 Pearlescent Fragments'
    assert 'Enchanter Epic' not in b                           # 'to get the Enchanted Diamond' is not a Diamond
    assert bag_text([('Diamond', 5, 1, 1, [])], {'diamond': {('Bank', 'Bank 2'): 5}}) == 'You have: Diamond ×5  [Bank 2]'
    assert bag_text([('Diamond', 1, 1, 1, [])]) == 'You have: Diamond'
    pr.mark_held('x', b)
    assert '2.2' not in pr.done('x', 'Cleric Epic') and '1.1' in pr.done('x', 'Druid Epic')   # 1 of 4 is not enough
    pr.toggle('x', 'Druid Epic', '1.1')
    pr.mark_held('x', b)
    assert '1.1' not in pr.done('x', 'Druid Epic')             # unchecking an auto-checked step sticks
    w = {r[0]['item']: r for r in item_rows(BY_NAME['Warrior Epic'], {'diamond': 1})}
    assert w['Diamond'][1:3] == (1, 2) and len(w) == len({x[0]['key'] for x in w.values()})
    d = {r[0]['item']: r for r in item_rows(BY_NAME['Druid Epic'], {})}
    assert ('Ranger', 1) in d['Pulsing Green Stone'][3]        # the Ranger walkthrough needs it too
    assert step_says('Hail X and say \'I have the will\' and \'What prophecy?\' to get a Seal') == ['/say I have the will', '/say What prophecy?']
    assert step_says('Tell her "Do you have Jark\'s Dinner?" Receive') == ["/say Do you have Jark's Dinner?"] and not step_says("Kill 'em")
    assert ('in the step', '/say strength') in WAYS['Monk Plane of Sky Tests']['0']
    assert WAYS['Druid Epic']['0.6'] == [('in the step', '/way -2300, -930')]
    p = {r[0]['item']: item_zone(r[0]) for r in item_rows(BY_NAME['Paladin Epic'], {})}
    assert p['SoulFire'] == p['Fiery Avenger'] == 'N/A' and p['Mark of Atonement'] == 'Plane of Hate'
    fa = BY_NAME['The Fiery Avenger']
    assert fa['for'] == 'Paladin Epic' and not fa['epic'] and fa not in EPICS and item_rows(fa, {}) == []
    assert achievement_names(fa) == [] and len(EPICS) == 16
    # finished quests: from achievements (export or log), or marked
    ex = Exports('nowhere', 'x')
    key = "Sebilis and Veeshan's Peak Key Quest"
    ex.achievements = {'Trakanon Idol': (True, []), 'Key of Veeshan': (False, []), 'Monk Epic 1.0': (True, ['Obtain x']), 'Collections: Bard Epic': (False, [])}
    assert [ex.completed(t) for t in ('Monk Epic Quest', 'Bard Epic Quest', key, 'Slave Keys')] == [True, False, False, False]
    ex.logged = {'Key of Veeshan', 'Collections: Bard Epic', 'The Tragic Tale of House Everling'}
    assert all(map(ex.completed, ('Bard Epic Quest', key, 'The Tragic Tale of House Everling')))
    assert ex.requirements(BY_NAME['Bard Epic'])['achieved'] and all(t in catalog.BY_TITLE for t in ACHIEVEMENTS)
    pr.set_complete('x', 'Slave Keys', True)
    assert pr.complete('x') == ['Slave Keys'] and pr.complete('y') == []
    pr.set_complete('x', 'Slave Keys', False)
    assert pr.complete('x') == []
    m = {r[0]['item']: item_zone(r[0]) for r in item_rows(BY_NAME['Monk Epic'], {})}
    assert m['Silk Swatch'] == m['Spell: Gather Shadows'] == 'N/A'
    # quests added from 'All quests'
    assert 'Bard Epic Quest' in TITLES and 'Bard Epic Quest' not in BY_NAME and not pr.added('y')
    sky = 'Monk Plane of Sky Tests'
    pr.add('y', sky)
    assert pr.active('y') == sky and [q['name'] for q in pr.added('y')] == [sky] and pr.now_next('y', sky)[1][0] == '0.0'
    pr.set_active('y', sk)
    assert len(pr.added('y')) == 1                             # stays listed when another quest is tracked
    pr.reset('y', sky)
    assert not pr.added('y')
    print('ok')
