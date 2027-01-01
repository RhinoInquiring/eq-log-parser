"""The quests you track: a copy of each one's page on EQL Lookup and what you ticked off, per character, in a file of their own; and the app's Quests tab."""
import glob
import json
import logging
import os
import queue
import re
import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk

import catalog
import lookup
from epic import item_key, where_text
from overlay import load_cfg

log = logging.getLogger('eqparser.quests')
FILE = os.path.join(os.path.expanduser('~'), '.eq-log-parser-quests.json')
COMMON = 10   # an item that more kinds of mob drop than this (or that is sold) says nothing about the step you are on
EPIC = ' Epic Quest'

# Faction cons by standing value (classic EQ thresholds; race/class/deity modifiers can shift what an NPC shows)
CONS = [(1100, 'Ally'), (750, 'Warmly'), (500, 'Kindly'), (100, 'Amiable'), (0, 'Indifferent'),
        (-100, 'Apprehensive'), (-500, 'Dubious'), (-750, 'Threatening'), (-10 ** 9, 'Scowls')]
CON_MIN = {name: v for v, name in CONS}
MAX = 2000   # top of the standing scale in the faction export
# faction a quest needs: quest -> [(faction as the export names it, minimum con or 'Max', why)], after their pages
FACTIONS = {
    "Crusader's Tests": [('Crusaders of Greenmist', 'Amiable', 'the Lords in Cabilis give the tests')],
    'Druid Epic Quest': [("Faydarks Champions", 'Amiable', 'Telin Darkforest and Faelin Bloodbriar (high amiable)'),
                   ('Keepers of the Art', 'Amiable', 'Alrik Farsight in Timorous Deep')],
    'Ranger Epic Quest': [("Faydarks Champions", 'Amiable', 'Telin Darkforest (halflings start too low)'),
                    ('Keepers of the Art', 'Amiable', 'Alrik Farsight; indifferent is not enough')],
    'Shaman Epic Quest': [('Truespirit', 'Max', 'the spirits give the Spear of Fate only at maximum faction')],
    'Wizard Epic Quest': [('Truespirit', 'Indifferent', 'the whole quest runs on Truespirit faction')],
    'Shadow Knight Epic Quest': [('Truespirit', 'Indifferent', 'turn-ins eat items below indifferent: hide / invis first')],
    "Zimel's Blades (SoulFire)": [('Knights of Truth', 'Warmly', 'Valeron Dushire takes the Testimony of Truth'),
                                  ('Priests of Life', 'Warmly', 'Brother Hayle in Splitpaw')],
    'The Fiery Avenger': [('Deepwater Knights', 'Warmly', 'Inte Akera; Kerra Isle mobs give +5 each')],
}


def con(value):
    return next(name for v, name in CONS if value >= v)


# quest -> the achievements that together mean it is finished, where the game has another name for it
ACHIEVEMENTS = {'Key to Charasis Quest': ['Key to Charasis'], "Sebilis and Veeshan's Peak Key Quest": ['Trakanon Idol', 'Key of Veeshan'],
                'Hate, Betrayal, and Trust': ['Be Our Guest']}


def epic_class(title):
    """'Druid' of 'Druid Epic Quest', '' of any other quest."""
    return title.removesuffix(EPIC) if title.endswith(EPIC) else ''


def achievement_names(title):
    """Achievement names the game uses for a quest's completion: any one of them for an epic, else all."""
    if not (c := epic_class(title)):
        return ACHIEVEMENTS.get(title, [])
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
        """Do your achievements say this quest is finished?"""
        if epic_class(title):
            return any(map(self.has, achievement_names(title)))
        return all(map(self.has, ACHIEVEMENTS.get(title, [title])))

    def requirements(self, title):
        """{'achievements': [(name, complete, objective)], 'factions': [(faction, need, value|None, ok|None, why)],
        'achieved': quest finished per the achievement export}."""
        ach = [(n, self.has(n), next(iter(self.achievements.get(n, (0, []))[1]), '')) for n in achievement_names(title)
               if n in self.achievements or n in self.logged]
        fac = []
        for name, need, why in FACTIONS.get(title, []):
            v = self.live.get(name)
            ok = None if v is None else v >= (MAX if need == 'Max' else CON_MIN[need])
            fac.append((name, need, v, ok, why))
        return {'achievements': ach, 'factions': fac, 'achieved': bool(ach) and (any if epic_class(title) else all)(done for _, done, _ in ach)}


def faction_text(name, need, v, ok):
    have = 'unknown' if v is None else ('max' if v >= MAX else f'{v:+d} {con(v)}')
    return f'{name}: {have}  -  need {need.lower()}'


# ---- a quest's page as a checklist
LINK = re.compile(r"(?:(\d+|two|three|four|five|six|seven|eight) )?(?:x ?)?(?:'{3})?\[\[([^|\[\]]*)\|/item/([^\]]*)\]\]", re.I)
NUMBERS = {'two': 2, 'three': 3, 'four': 4, 'five': 5, 'six': 6, 'seven': 7, 'eight': 8}
# where a step hands you an item: 'receive [[X]]', 'loot a [[X]]', 'Give her the note for the [[X]]', up to the end of that clause
OBTAIN = re.compile(r"\b(?:receive|receieve|loot|forage|make|acquire|obtain|buy|purchase|craft|get|for(?= (?:(?:the|an?|his|her|its) )?(?:'{3})?\[\[))\b(.*?)(?=[.;!(]| to | then |$)", re.I)
HAND = re.compile(r'\b(?:give|hand|return|bring|turn)\b', re.I)
LOC = re.compile(r'\{\{loc\|\s*([+-]?\d+(?:\.\d+)?)\s*,\s*([+-]?\d+(?:\.\d+)?)')
SAID = re.compile(r"\b[Ss]ay '''(.+?)'''")
SHOWN = {'where': 'Where', 'need': 'Needed', 'get': 'You get', 'note': 'Note', 'more': ''}   # blocks of a step shown under it; what NPCs say is on the site


def gives(act, line, blocks):
    """({item: how many} a step hands you, is it done once you hold them?): not if it then sends you to hand them over."""
    found = list(OBTAIN.finditer(line))
    parts = [b[-1] for b in blocks if b[0] == 'get'] + [m[1] for m in found]
    if act == 'get' and not parts and (m := LINK.search(line)):   # '[[Sapphire]] can be found on Ekeros'
        parts.append(m[0])
    out = {}
    for n, name, _ in (x for p in parts for x in LINK.findall(p)):
        out[name] = max(out.get(name, 0), int(n) if n.isdigit() else NUMBERS.get(n.lower(), 1))
    return out, not HAND.search(line[found[0].start() if found else 0:] if found or act == 'get' else '')


def walkthrough(page):
    """A quest page's steps: {'name', 'free': parts in any order?, 'parts': [{'title', 'steps': [{'text', 'more': [(heading, text)],
    'ways': ['/way ...' or '/say ...'], 'gives': {item: how many}, 'held': done once you hold them?}]}]}. A step's key is 'part.step'."""
    parts = []
    for title, steps, _ in page['plan']:
        rows = []
        for act, line, blocks in steps:
            items, over = gives(act, line, blocks)
            shown = [(SHOWN[b[0]], b[-1]) for b in blocks if b[0] in SHOWN]
            ways = [f'/say {lookup.text(x)}' for x in SAID.findall(line)] + [f'/say {b[1]}' for b in blocks if b[0] == 'you'] + [
                f'/way {a}, {b}' for x in (line, *(x for _, x in shown)) for a, b in LOC.findall(x)]
            rows.append({'text': lookup.text(line), 'more': [(h, lookup.text(x)) for h, x in shown], 'ways': list(dict.fromkeys(ways)), 'gives': items, 'held': over})
        if rows:
            parts.append({'title': lookup.text(title), 'steps': rows})
    return {'name': page['name'], 'free': page['name'].endswith('Plane of Sky Tests') and len(parts) > 1, 'parts': parts}


def steps(q, part=None):
    """[(key, part index, step)] in walkthrough order; only one part if part is given."""
    return [(f'{pi}.{si}', pi, s) for pi, p in enumerate(q['parts']) if part is None or pi == part for si, s in enumerate(p['steps'])]


# ---- what you hold for them
def bags(tracked, counts, epics=()):
    """Steps of the quests you track whose item you hold. tracked = [walkthrough()], epics = lookup.Data.epics.
    {quest: {step key: [(name, held, needed by this quest, needed by all, [(other quest, how many)])]}}"""
    need = {}   # item key -> {quest: how many}
    for q in tracked:
        for _, _, s in steps(q):
            for name, n in s['gives'].items():
                per = need.setdefault(item_key(name), {})
                per[q['name']] = per.get(q['name'], 0) + n
    for r in epics:   # an epic's item counts for the epics you do not track too: you may play more than one class
        if any(epic_class(t) for t in need.get(r['key'], ())):
            for c in r['classes']:
                need[r['key']].setdefault(c + EPIC, quantity(r))
    out = {}
    for q in tracked:
        for key, _, s in steps(q):
            rows = []
            for name in s['gives']:
                per = need[item_key(name)]
                rows.append((name, counts.get(item_key(name), 0), per[q['name']], sum(per.values()), [(o, n) for o, n in per.items() if o != q['name']]))
            if any(r[1] for r in rows):
                out.setdefault(q['name'], {})[key] = rows
    return out


def bag_text(items, where=None):
    """'You have: Chunk of Tundra [Bank 2]  ·  also Ranger  (1/2 held)' for one step; where: item key -> its places."""
    out = []
    for name, held, this, total, others in items:
        if not held:
            continue
        t = name + (f' ×{held}' if held > 1 else '')
        at = where_text((where or {}).get(item_key(name)))
        t += f'  [{at}]' if at else ''
        if others:
            t += '  ·  also ' + ', '.join(o.removesuffix(EPIC) + (f' ×{n}' if n > 1 else '') for o, n in others)
            t += f'  ({min(held, total)}/{total} held)'
        elif this > 1:
            t += f'  ({min(held, this)}/{this})'
        out.append(t)
    return 'You have: ' + ';  '.join(out)


def quantity(r):
    return int(m[1]) if (m := re.search(r'\(x(\d+)\)', r['how'])) else 1


def item_zone(r):
    """Zone for an epic checklist row; 'N/A' for an item from another quest or with no stated source."""
    return 'N/A' if r['how'].lower().startswith(('prerequisite quest', 'source not stated')) else r['zone']


def item_rows(title, counts, epics, page=None):
    """The items of a class epic, one row each: [(first checklist row, held, needed here, [(other class, n)])]. page: the quest's, for how many it takes."""
    if not (mine := epic_class(title)):
        return []
    need = {}   # item key -> {class: how many}
    for r in epics:
        for c in r['classes']:
            need.setdefault(r['key'], {})[c] = need.setdefault(r['key'], {}).get(c, 0) + quantity(r)
    for name, _, n in page['items'] if page else ():
        if mine in (per := need.get(item_key(name), {})):
            per[mine] = max(per[mine], n)
    out, seen = [], set()
    for r in epics:
        if mine in r['classes'] and r['key'] not in seen:
            seen.add(r['key'])
            per = need[r['key']]
            out.append((r, counts.get(r['key'], 0), per[mine], [(c, k) for c, k in per.items() if c != mine]))
    return out


class Progress:
    """The quests each character tracks. In FILE: {'pages': {title: its page as EQL Lookup had it}, 'chars': {character: {'active': the quest in the
    overlay, 'complete': [titles you marked], 'quests': {title: {'done': [step keys], 'auto': [keys ticked for you], 'part': n}}}}}.
    Nothing else of the site is saved, so a page that did not come yet is missing: see missing()."""

    def __init__(self, path=FILE):
        self.path, self.data, self._read = path, {'pages': {}, 'chars': {}}, {}   # _read: title -> its walkthrough()
        try:
            with open(path, encoding='utf-8') as fh:
                got = json.load(fh)
            self.data = {'pages': dict(got['pages']), 'chars': dict(got['chars'])}
        except FileNotFoundError:
            if old := load_cfg().get('quests'):
                self.bring_over(old)
                self.save()
        except (OSError, ValueError, LookupError, TypeError):
            log.exception('Cannot read %s: kept as .bad, starting without tracked quests', path)
            try:
                os.replace(path, path + '.bad')
            except OSError:
                log.exception('Cannot rename it')

    def bring_over(self, old):
        """From the settings file of 0.11.0 and before, whose checklists were others: what you finished stays finished, what you ticked some of by hand
        or showed in the overlay is tracked from its first step."""
        from oldsteps import DATA
        names = {name: (title or name, int(n)) for name, title, n in (ln.split('\t') for ln in DATA.splitlines())}
        for char, d in old.items():
            over, tracked = set(d.get('complete', ())), {}
            for name, p in {**({d['active']: {}} if d.get('active') else {}), **d.get('quests', {})}.items():
                title, n = names.get(name, (name, 0))
                done = set(p.get('done', ()))
                if n and len(done) >= n:
                    over.add(title)
                elif done - set(p.get('auto', ())) or name == d.get('active') or not done:
                    tracked[title] = {}
            active = names.get(d.get('active'), (None,))[0]
            self.data['chars'][char] = {'active': active if active in tracked else next(iter(tracked), None), 'complete': sorted(over), 'quests': {
                t: p for t, p in tracked.items() if t not in over or t == active}}

    def save(self):
        used = {t for d in self.data['chars'].values() for t in d.get('quests', ())}
        for t in [t for t in self.data['pages'] if t not in used]:
            del self.data['pages'][t]
            self._read.pop(t, None)
        try:   # never half a file
            with open(self.path + '.new', 'w', encoding='utf-8') as fh:
                json.dump(self.data, fh, ensure_ascii=False, separators=(',', ':'))
            for wait in (0.05, 0.1, 0.2, None):
                try:
                    os.replace(self.path + '.new', self.path)
                    break
                except PermissionError:   # a virus scanner or backup has it open for a moment
                    if wait is None:
                        raise
                    time.sleep(wait)
        except OSError:
            log.exception('Cannot save your quests to %s', self.path)

    def _char(self, char):
        return self.data['chars'].setdefault(char, {})

    def _q(self, char, title):
        return self.data['chars'].get(char, {}).get('quests', {}).get(title, {})

    # ---- the quests
    def tracked(self, char):
        return sorted(self.data['chars'].get(char, {}).get('quests', ()), key=str.lower)

    def page(self, title):
        return self.data['pages'].get(title)

    def quest(self, title):
        """walkthrough() of a quest you track, or None if its page did not come yet."""
        if title not in self._read and (page := self.page(title)):
            self._read[title] = walkthrough(page)
        return self._read.get(title)

    def quests(self, char):
        return [q for t in self.tracked(char) if (q := self.quest(t))]

    def track(self, char, title, page=None):
        d = self._char(char)
        d.setdefault('quests', {}).setdefault(title, {})
        d['active'] = title
        if page and title not in self.data['pages']:
            self.data['pages'][title] = page
        self.save()

    def untrack(self, char, title):
        """Forgets its steps; a quest with every step ticked stays completed."""
        d = self._char(char)
        if self.finished(char, title):
            d['complete'] = sorted({*d.get('complete', ()), title})
        d.get('quests', {}).pop(title, None)
        if d.get('active') == title:
            d['active'] = next(iter(self.tracked(char)), None)
        self.save()

    def missing(self):
        """Tracked quests whose page is not here yet."""
        return sorted({t for d in self.data['chars'].values() for t in d.get('quests', ())} - self.data['pages'].keys())

    def arrived(self, title, page):
        """The quest's page as it is on the site now, None if it has none. Steps that read the same keep their ticks. True if anything changed."""
        old = self.quest(title)
        if page is None:
            if old:   # it was there once: your copy is all there is
                return False
            log.warning('EQL Lookup has no quest %s: not tracked any more', title)
            for char in self.data['chars']:
                if title in self.tracked(char):
                    self.untrack(char, title)
            return True
        if page == self.page(title):
            return False
        self._read.pop(title, None)
        self.data['pages'][title] = page
        if old:
            at = {}   # text -> its keys now, for steps that read the same in several parts
            for key, _, s in steps(self.quest(title)):
                at.setdefault(s['text'], []).append(key)
            now = {key: at[s['text']].pop(0) for key, _, s in steps(old) if at.get(s['text'])}
            for d in self.data['chars'].values():
                q = d.get('quests', {}).get(title, {})
                for k in ('done', 'auto'):
                    if k in q:
                        q[k] = sorted(now[x] for x in q[k] if x in now)
        self.save()
        return True

    # ---- steps
    def done(self, char, title):
        return set(self._q(char, title).get('done', ()))

    def count(self, char, title):
        """(steps done, steps)"""
        q = self.quest(title)
        return len(self.done(char, title)), sum(len(p['steps']) for p in q['parts']) if q else 0

    def finished(self, char, title):
        n, total = self.count(char, title)
        return title in self.tracked(char) and bool(total) and n >= total

    def set_done(self, char, title, keys, on):
        if title in self.tracked(char):
            d = self.done(char, title)
            self._q(char, title)['done'] = sorted(d | set(keys) if on else d - set(keys))
            self.save()

    def toggle(self, char, title, key):
        self.set_done(char, title, [key], key not in self.done(char, title))

    def reset(self, char, title):
        if title in self.tracked(char):
            self._q(char, title).clear()
            self.save()

    def mark_held(self, char, bag):
        """Tick off steps whose items you hold enough of, once each, so unticking one later sticks. bag = bags() output. True if anything changed."""
        changed = False
        for title, st in bag.items():
            page, q = self.page(title), self._q(char, title)
            at = {item_key(i[0]): page['from'].get(i[1], {}) for i in page['items']}
            says = lambda name: not (w := at.get(item_key(name), {})).get('sells') and w.get('n', 0) <= COMMON
            done_by = {k for k, _, s in steps(self.quest(title)) if s['held']}
            keys = {k for k, items in st.items() if k in done_by and all(held >= this and says(name) for name, held, this, _, _ in items)}
            if new := keys - set(q.get('auto', ())):
                q['auto'] = sorted({*q.get('auto', ()), *new})
                q['done'] = sorted({*q.get('done', ()), *new})
                changed = True
                log.info('Ticked off %d steps of %s from items in bags', len(new), title)
        if changed:
            self.save()
        return changed

    def complete(self, char):
        return self.data['chars'].get(char, {}).get('complete', [])

    def set_complete(self, char, title, on):
        self._char(char)['complete'] = sorted({*self.complete(char), title} if on else set(self.complete(char)) - {title})
        self.save()

    def part(self, char, title):
        """Chosen test (part index) for a quest whose parts can be done in any order, or None."""
        return self._q(char, title).get('part')

    def set_part(self, char, title, part):
        if title in self.tracked(char):
            self._q(char, title)['part'] = part
            self.save()

    def active(self, char):
        """The quest in the overlay, or None."""
        t = self.data['chars'].get(char, {}).get('active')
        return t if t in self.tracked(char) else None

    def set_active(self, char, title):
        self._char(char)['active'] = title
        self.save()

    def focus(self, char, title):
        """(part shown, [steps]) for 'current and next': a free-order quest uses the chosen test, else
        the first test not finished; a normal quest walks all its steps."""
        q, done = self.quest(title), self.done(char, title)
        if not q['free']:
            return None, steps(q)
        part = self.part(char, title)
        if part is None or part >= len(q['parts']):
            part = next((pi for pi in range(len(q['parts'])) if any(k not in done for k, *_ in steps(q, pi))), 0)
        return part, steps(q, part)

    def now_next(self, char, title):
        """(part, current step, next step): the first two steps not done, each (key, pi, step) or None."""
        part, todo = self.focus(char, title)
        done = self.done(char, title)
        left = [s for s in todo if s[0] not in done]
        return part, (left[0] if left else None), (left[1] if len(left) > 1 else None)


COPY = '⧉'   # marks a click-to-copy waypoint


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
    button per /way and /say, and what you hold for it. Click a step to tick it off; click a heading to pick that
    part (free-order quests)."""
    BOX = 28   # px; hanging indent past the checkbox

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
        t.tag_configure('step', lmargin1=6, lmargin2=self.BOX)
        t.tag_configure('under', lmargin1=self.BOX, lmargin2=self.BOX, foreground='#a3a9b5')   # its details and in-bags line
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
        for cmd in ways:
            btn = ttk.Button(t, text=f'{COPY}  {cmd.removeprefix("/say ")}', style='Cell.TButton', takefocus=False)
            btn.configure(command=lambda cmd=cmd, btn=btn: self.on_copy(cmd, btn))
            t.insert('end', ' ', tags)
            t.window_create('end', window=btn, align='center', padx=2)
            for tag in tags:                 # keeps the step's indent when the button wraps
                t.tag_add(tag, 'end-2c')
            self.buttons.append(btn)

    def fill(self, q, done, now, part, bag, where):
        """q: walkthrough(); now: key of the step to do now; part: chosen part of a free-order quest; bag: bags() of this quest."""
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
            t.insert('end', '\n', ('part', f'p:{pi}'))
            for si, s in enumerate(p['steps']):
                key = f'{pi}.{si}'
                tags = ('step', f'k:{key}') + (('done',) if key in done else ('now',) if key == now else ())
                t.insert('end', '☑' if key in done else '☐', tags + ('box',))
                t.insert('end', ' ', tags)
                for name in s['gives']:
                    img = self.icon(name)
                    if img:
                        t.image_create('end', image=img, align='center', padx=1)
                        for tag in tags:
                            t.tag_add(tag, 'end-2c')
                t.insert('end', ' ' + s['text'], tags)
                self._copies(s['ways'][:6], tags)
                t.insert('end', '\n', tags)   # tagging the newline carries the 'now' highlight to the edge
                for head, text in s['more']:
                    t.insert('end', (f'{head}: ' if head else '') + text + '\n', ('under', f'k:{key}') + tags[2:])
                held = bag.get(key)
                if held:
                    short = any(h and (h < total or others) for _, h, _, total, others in held)
                    t.insert('end', '🎒 ' + bag_text(held, where) + '\n', ('under', f'k:{key}', 'short' if short else 'held'))
        t.configure(state='disabled')
        t.yview(top)


class QuestTab:
    """Quests tab. catalog.py lists the quests; this adds the walkthrough of the one picked, as a checklist once you track it, and, for class epics,
    the items it needs."""

    def __init__(self, parent_nb, progress, on_change, make_tree):
        self.progress, self.on_change = progress, on_change
        self.char, self.classes = '', []
        self.exports = None   # set by the app once a log is open
        self.where = {}   # item key -> {(place, spot): how many}
        self.bag, self.counts = {}, {}   # bags() output and item key -> how many held, from the inventory export
        self.want = 0         # page of the right side last clicked: kept from quest to quest where there is one
        self.seen, self.came, self._asking = {}, queue.Queue(), set()   # title -> its page this run, None = the site has none, '' = no answer; on their way
        self.frame = f = ttk.Frame(parent_nb)
        self.nb = ttk.Notebook(f)   # Quests | Items you hold
        self.nb.pack(fill='both', expand=True)
        self.catalog = c = catalog.CatalogPages(self.nb, make_tree, self.status, self.show)
        c.complete, c.completed = self.mark_complete, self.completed
        c.tracked, c.marked, c.page_of = lambda: progress.tracked(self.char), lambda: progress.complete(self.char), progress.page
        self.reqs, self.pages = c.reqs, c.pages
        self.track_btn = ttk.Button(c.btns, text='Track', command=self.track)
        self.show_btn = ttk.Button(c.btns, text='Show in overlay', command=self.show_in_overlay)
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
        self.icon = lambda item, size=18: ''   # set by the app once the game's icons are found
        self.steps = StepList(walk, self.toggle, self.pick_part, self.copy_way, lambda item: self.icon(item))

        items = ttk.Frame(self.pages)
        self.pages.add(items, text='Epic items')
        ttk.Label(items, text='Epic items by zone, counted from your /outputfile inventory export. '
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

    # ---- pages from the site
    def ask(self, title):
        """Gets a quest's page in the background; it shows when it came."""
        if title in self._asking:
            return
        self._asking.add(title)
        q = lookup.data().quests.get(title)

        def work():
            try:
                page = lookup.page('quest', q['slug'] if q else lookup.slug(title))
            except (OSError, ValueError) as e:
                log.warning('EQL Lookup did not answer about %s: %s', title, e)
                page = ''
            self.came.put((title, page))
        threading.Thread(target=work, daemon=True).start()
        if len(self._asking) == 1:
            self.frame.after(50, self._arrived)

    def _arrived(self):
        changed = False
        while not self.came.empty():
            title, page = self.came.get()
            self._asking.discard(title)
            self.seen[title] = page
            if page != '' and any(title in d.get('quests', ()) for d in self.progress.data['chars'].values()):
                changed |= self.progress.arrived(title, page)
            if title == self.catalog.picked():
                self.show()
        if changed:
            self.changed()
        if self._asking:
            self.frame.after(50, self._arrived)

    def renew(self):
        """Once the site is there: the pages of every quest you track, in case they are better now."""
        for title in {t for d in self.progress.data['chars'].values() for t in d.get('quests', ())}:
            self.ask(title)

    def quest(self):
        """(title, walkthrough or None) of the quest picked."""
        title = self.catalog.picked()
        if title in self.progress.tracked(self.char):
            return title, self.progress.quest(title)
        return title, walkthrough(page) if (page := self.seen.get(title)) else None

    def status(self, title):
        """What the quest list shows of a quest you track, None if you do not: see CatalogPages."""
        if title not in self.progress.tracked(self.char):
            return None
        done, total = self.progress.count(self.char, title)
        return {'done': done, 'total': total, 'tracked': title == self.progress.active(self.char)}

    def completed(self, title):
        """How we know a quest is finished: 'achievement', 'you' (marked it), 'steps' (all ticked off), or ''."""
        if self.exports and self.exports.completed(title):
            return 'achievement'
        if title in self.progress.complete(self.char):
            return 'you'
        return 'steps' if self.progress.finished(self.char, title) else ''

    def mark_complete(self, title=None):
        """Mark a quest as completed, or take the mark off again; without a title the picked one."""
        if title := title or self.catalog.picked():
            self.progress.set_complete(self.char, title, title not in self.progress.complete(self.char))
            self.fill_list()

    def set_char(self, char, classes, exports=None, bag=None, counts=None, bag_stamp=None, where=None):
        stamp = (exports and exports.stamp, bag_stamp, bool(lookup.data()))
        if (char, classes, stamp) != (self.char, self.classes, getattr(self, '_stamp', None)):
            self.bag, self.counts, self.where = bag or {}, counts or {}, where or {}
            first = (char, classes) != (self.char, self.classes)
            self.char, self.classes, self.exports, self._stamp = char, classes, exports, stamp
            self.catalog.update(classes, self.counts, self.where)
            title = self.progress.active(char)
            if first and title and self.catalog.quests.exists(title):
                self.catalog.quests.selection_set(title)
                self.catalog.quests.yview_moveto(0)   # the tracked quest is the first row

    def fill_list(self):
        """Redraw after progress changed here or in the overlay."""
        self.catalog.fill_quests()

    def show(self):
        """Fill the right side for the picked quest."""
        title, q = self.quest()
        for w in self.reqs.winfo_children():
            w.destroy()
        self.reqs.config(height=1)   # an emptied frame keeps its old height otherwise
        for i, there in ((0, bool(q)), (1, bool(q and epic_class(title)))):
            self.pages.tab(i, state='normal' if there else 'hidden')
        if q:
            self.pages.select(self.want if self.pages.tab(self.want, 'state') == 'normal' else 0)
        for b in (self.track_btn, self.show_btn, self.reset_btn):
            b.pack_forget()
        how = self.completed(title) if title else ''
        self.done_btn.config(state='normal' if title and how in ('', 'you') else 'disabled', text={
            '': 'Mark as completed', 'you': '✓ Completed  ·  undo', 'steps': '✓ Every step done', 'achievement': '✓ Completed (achievement)'}[how])
        mine = title in self.progress.tracked(self.char)
        if title and not q and title not in self._asking and title not in self.seen:   # not for every quest you scroll past
            self.frame.after(200, lambda: title == self.catalog.picked() and title not in self.seen and self.ask(title))
        self.catalog.say('' if q or not title else 'EQL Lookup has no page for it.' if self.seen.get(title, '') is None else
                         'Getting its steps from EQL Lookup…' if title in self._asking or title not in self.seen else 'EQL Lookup does not answer. Pick it again later; the quests you track are here without it.')
        if title and self.seen.get(title) == '' and title not in self._asking:
            del self.seen[title]   # asked again when it is picked again
        if title and (q or mine):
            self.track_btn.config(text='Stop tracking' if mine else 'Track')
            self.track_btn.pack(side='left', padx=(0, 6), before=self.catalog.site)
        if not q:
            return
        part = now = None
        if mine:
            self.reset_btn.pack(side='left', padx=(6, 0))
            if title != self.progress.active(self.char):
                self.show_btn.pack(side='left', padx=(0, 6), before=self.catalog.site)
            part, now, _ = self.progress.now_next(self.char, title)
        self.test_btn.pack_forget()
        if not mine:
            self.hint.config(text='Press Track to tick off its steps and show it in the overlay. Your PC keeps a copy, so it works without the site too.')
        elif q['free']:
            self.test_btn.pack(side='left', padx=(0, 10), before=self.hint)
            self.hint.config(text=f'Any order. Doing: {q["parts"][part]["title"]}  ·  click a test\'s heading to switch  ·  click a step to tick it off')
        else:
            self.hint.config(text='Click a step to tick it off. The overlay shows the first step not done and the one after it.')
        self.show_reqs(title)
        self.steps.fill(q, self.progress.done(self.char, title), now and now[0], part, self.bag.get(title, {}), self.where)
        self.show_items(title)

    def show_reqs(self, title):
        GOOD, BAD, DIM = '#4fbf6a', '#e06c5a', '#8a909c'
        rows = []
        if self.exports:
            r = self.exports.requirements(title)
            for name, done, obj in r['achievements']:
                rows.append(('Achievement', ('✓ ' if done else '○ ') + name + (f'  -  {obj}' if obj else ''),
                             GOOD if done else DIM))
            for name, need, v, ok, why in r['factions']:
                rows.append(('Faction', ('✓ ' if ok else '✗ ' if ok is False else '? ') + faction_text(name, need, v, ok)
                             + f'   ({why})', GOOD if ok else BAD if ok is False else DIM))
            missing = [c for c, have in (('achievements', self.exports.ach_mtime), ('faction', self.exports.fac_mtime))
                       if not have]
            if missing and (achievement_names(title) or title in FACTIONS):
                rows.append(('Export', 'Type ' + ' and '.join(f'/outputfile {m}' for m in missing)
                             + ' in game to check these', DIM))
        for i, (kind, text, color) in enumerate(rows):
            ttk.Label(self.reqs, text=kind, style='Status.TLabel').grid(row=i, column=0, sticky='nw', padx=(0, 10))
            ttk.Label(self.reqs, text=text, foreground=color, wraplength=600, justify='left').grid(
                row=i, column=1, sticky='w')

    def show_items(self, title):
        self.items.delete(*self.items.get_children())
        page = self.progress.page(title) or self.seen.get(title)
        rows = item_rows(title, self.counts, lookup.data().epics, page)
        if not rows:
            self.item_btns.later()
            return
        have = 0
        for r, held, need, others in sorted(rows, key=lambda x: (x[1] >= x[2], x[0]['item'])):
            total = need + sum(n for _, n in others)
            have += held >= need
            tag = ('short',) if others and held < total else ('held',) if held >= need else ()
            also = ', '.join(c + (f' ×{n}' if n > 1 else '') for c, n in others)
            ways = [c for _, c in r['ways']]
            self.items.insert('', 'end', iid=r['key'], tags=tag, text=('✓  ' if held >= need else '○  ') + r['item'],
                              image=self.icon(r['item']),
                              values=(f'{held}/{total if others else need}', where_text(self.where.get(r['key'])), item_zone(r), r['how'],
                                      ways[0] + (f'  (+{len(ways) - 1} more)' if len(ways) > 1 else '') if ways else '', also))
        self.pages.tab(1, text=f'Epic items  {have}/{len(rows)}')
        self.item_btns.later()

    def ways_of(self, key):
        return next((r['ways'] for r in lookup.data().epics if r['key'] == key), [])

    def item_selected(self):
        self.item_where.config(text=self.where_text())
        sel = self.items.selection()
        self._way_buttons(self.item_ways, self.ways_of(sel[0]) if sel else [])

    def _way_buttons(self, bar, ways):
        """One 'Copy /way' button per waypoint (first 4), each with where it points."""
        for w in bar.winfo_children():
            w.destroy()
        for t, cmd in ways[:4]:
            b = ttk.Button(bar, text=f'{COPY}  Copy {cmd}', style='Cell.TButton')
            b.configure(command=lambda cmd=cmd, b=b: self.copy_way(cmd, b))
            b.pack(side='left', ipady=3)
            ttk.Label(bar, text=t, style='Status.TLabel').pack(side='left', padx=(6, 14))

    def item_cmd(self, key=None):
        key = key or (self.items.selection() or [None])[0]
        return next((c for _, c in self.ways_of(key)), None)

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
        if (title := self.catalog.picked()) in self.progress.tracked(self.char):
            self.progress.toggle(self.char, title, key)
            self.changed()

    def pick_part(self, pi):
        title, q = self.quest()
        if q and q['free']:
            self.progress.set_part(self.char, title, pi)
            self.changed()

    def track(self):
        """Track the quest picked, or stop."""
        title = self.catalog.picked()
        if title not in self.progress.tracked(self.char):
            self.progress.track(self.char, title, self.seen.get(title))
        elif not self.progress.done(self.char, title) or messagebox.askyesno(
                'Stop tracking', f'Stop tracking {title}? The steps you ticked off are forgotten.', parent=self.frame):
            self.progress.untrack(self.char, title)
        self.changed()

    def show_in_overlay(self):
        self.progress.set_active(self.char, self.catalog.picked())
        self.changed()

    def pick_test(self):
        """'Do this test': the test of the heading or step clicked last."""
        if self.steps.part is not None:
            self.pick_part(self.steps.part)

    def reset(self):
        title = self.catalog.picked()
        if messagebox.askyesno('Reset progress', f'Untick every step of {title} for this character?', parent=self.frame):
            self.progress.reset(self.char, title)
            self.changed()

    def changed(self):
        self.fill_list()
        self.on_change()


if __name__ == '__main__':   # self-test on a throwaway file
    import tempfile
    d, tmp, DRUID = lookup.sample(), tempfile.mkdtemp(), 'Druid Epic Quest'
    path, read = os.path.join(tmp, 'q.json'), lambda: json.load(open(path, encoding='utf-8'))
    load_cfg = dict
    page_of = lambda title: lookup.page('quest', d.quests[title]['slug'])
    # a page as a checklist
    w = {t: walkthrough(page_of(t)) for t in d.quests}
    assert all(q['parts'] and all(p['steps'] for p in q['parts']) for q in w.values())
    at = {t: {k: s for k, _, s in steps(q)} for t, q in w.items()}
    assert at[DRUID]['0.0']['gives'] == {'Worn Note': 1} and at[DRUID]['0.0']['ways'][0] == '/say I will take action', at[DRUID]['0.0']
    assert at[DRUID]['1.2']['gives'] == {'Fleshbound Tome': 1} and at[DRUID]['2.0']['gives'] == {'Shiny Tin Bowl': 1} and not at[DRUID]['3.1']['gives']
    assert not any('[[' in t or '{{' in t for q in at.values() for s in q.values() for t in (s['text'], *(x for _, x in s['more']), *s['ways'], *s['gives']))
    give = lambda act, line, *blocks: gives(act, line, blocks)
    assert give('kill', 'Loot 4 [[Pearls|/item/p]] and a [[Rat Ear|/item/r]], then give them to X') == ({'Pearls': 4, 'Rat Ear': 1}, False)   # not done with the looting
    assert give('give', 'Give the [[Rat Ear|/item/r]] to X for the [[Crown|/item/c]].') == ({'Crown': 1}, True) and give('give', 'Give X the [[Rat Ear|/item/r]].')[0] == {}
    assert give('give', 'Hand it in.', ['get', "You receive the '''[[Crown|/item/c]]'''"]) == ({'Crown': 1}, True) and give('get', '[[Sapphire|/item/s]] can be found') == ({'Sapphire': 1}, True)
    # tracking
    pr = Progress(path)
    assert not os.path.exists(path) and pr.active('x') is None and pr.tracked('x') == [] and not pr.set_done('x', DRUID, ['0.0'], True)
    pr.track('x', DRUID)   # without the site
    assert pr.active('x') == DRUID and pr.quest(DRUID) is None and pr.quests('x') == [] and pr.count('x', DRUID) == (0, 0) and not pr.finished('x', DRUID) and pr.missing() == [DRUID]
    assert pr.arrived(DRUID, page_of(DRUID)) and not pr.arrived(DRUID, page_of(DRUID)) and pr.missing() == []
    _, now, nxt = pr.now_next('x', DRUID)
    assert now[0] == '0.0' and nxt[0] == '0.1'
    pr.toggle('x', DRUID, '0.0')
    assert pr.now_next('x', DRUID)[1][0] == '0.1' and pr.done('y', DRUID) == set()
    assert list(read()['pages']) == [DRUID] and read()['pages'][DRUID] == page_of(DRUID) and Progress(path).done('x', DRUID) == {'0.0'}   # only it, as the site has it
    # several at once; a free-order quest
    sky = 'Monk Plane of Sky Tests'
    pr.track('x', sky, page_of(sky))
    assert pr.tracked('x') == [DRUID, sky] and pr.active('x') == sky and pr.now_next('x', sky)[0] == 0
    pr.set_part('x', sky, 2)
    part, now, nxt = pr.now_next('x', sky)
    assert part == 2 and now[0] == '2.0' and nxt is None
    pr.set_active('x', DRUID)
    pr.untrack('x', DRUID)
    assert pr.tracked('x') == [sky] and pr.active('x') == sky and list(read()['pages']) == [sky] and pr.complete('x') == []
    pr.set_done('x', sky, [k for k, *_ in steps(w[sky])], True)
    assert pr.finished('x', sky)
    pr.untrack('x', sky)
    assert pr.complete('x') == [sky] and pr.active('x') is None and read()['pages'] == {}   # every step ticked: it stays completed
    pr.set_complete('x', sky, False)
    assert pr.complete('x') == []
    # the site changed a page: ticks stay with their steps
    pr.track('x', DRUID, page_of(DRUID))
    pr.set_done('x', DRUID, ['0.0', '0.1', '1.2'], True)
    new = json.loads(json.dumps(page_of(DRUID)))
    new['plan'][0][1].insert(0, ['read', 'Something new.', []])
    new['plan'][1][1][2][1] = 'Reworded.'
    assert pr.arrived(DRUID, new) and pr.done('x', DRUID) == {'0.1', '0.2'} and not pr.arrived(DRUID, None) and pr.page(DRUID) == new
    pr.reset('x', DRUID)
    assert pr.done('x', DRUID) == set() and pr.tracked('x') == [DRUID]
    pr.track('x', 'No Such Quest')
    assert pr.arrived('No Such Quest', None) and pr.tracked('x') == [DRUID]
    # items you hold
    pr.arrived(DRUID, page_of(DRUID))
    b = bags(pr.quests('x'), {'fleshbound tome': 1, 'shiny tin bowl': 1}, d.epics)
    assert b[DRUID]['1.2'] == [('Fleshbound Tome', 1, 1, 1, [])] and b[DRUID]['2.0'][0][0] == 'Shiny Tin Bowl', b
    assert pr.mark_held('x', b) and pr.done('x', DRUID) == {'2.0'} and not pr.mark_held('x', b)   # the tome is still to be handed in
    pr.toggle('x', DRUID, '2.0')
    pr.mark_held('x', b)
    assert pr.done('x', DRUID) == set()   # unticking one ticked for you sticks
    bones = {'name': 'Q', 'free': False, 'parts': [{'title': '', 'steps': [{'text': '', 'more': [], 'ways': [], 'gives': {'Bone Chips': 4}}]}]}
    assert bags([bones], {'bone chips': 5}) == {'Q': {'0.0': [('Bone Chips', 5, 4, 4, [])]}} and bags([bones], {}) == {}
    plan = [['', [['get', 'Get 4 [[Bone Chips|/item/bone-chips]].', []]], False]]
    pr.track('z', 'Q', {**page_of('Bone Chips (Kaladim)'), 'name': 'Q', 'plan': plan})
    assert pr.mark_held('z', bags(pr.quests('z'), {'bone chips': 5})) is False   # everything drops them
    assert bag_text([('Diamond', 5, 1, 1, [])], {'diamond': {('Bank', 'Bank 2'): 5}}) == 'You have: Diamond ×5  [Bank 2]'
    assert bag_text([('Diamond', 1, 1, 1, [])]) == 'You have: Diamond' and bag_text([('Diamond', 1, 1, 2, [('Ranger Epic Quest', 1)])]) == 'You have: Diamond  ·  also Ranger  (1/2 held)'
    # the epics' items
    i = {r[0]['item']: r for r in item_rows(DRUID, {'chilled tundra root': 1}, d.epics, page_of(DRUID))}
    assert i['Chilled Tundra Root'][1] == 1 and 'Ranger' in dict(i['Chilled Tundra Root'][3]) and len(i) == len({x[0]['key'] for x in i.values()}), i.keys()
    p = {r[0]['item']: item_zone(r[0]) for r in item_rows('Paladin Epic Quest', {}, d.epics)}
    assert p['SoulFire'] == p['Fiery Avenger'] == 'N/A' and p['Mark of Atonement'] == 'Plane of Hate' and item_rows('The Fiery Avenger', {}, d.epics) == []
    # finished quests: from achievements (export or log), or marked
    ex = Exports('nowhere', 'x')
    key = "Sebilis and Veeshan's Peak Key Quest"
    ex.achievements = {'Trakanon Idol': (True, []), 'Key of Veeshan': (False, []), 'Monk Epic 1.0': (True, ['Obtain x']), 'Collections: Bard Epic': (False, [])}
    assert [ex.completed(t) for t in ('Monk Epic Quest', 'Bard Epic Quest', key, 'Slave Keys')] == [True, False, False, False]
    ex.logged = {'Key of Veeshan', 'Collections: Bard Epic', 'The Tragic Tale of House Everling'}
    assert all(map(ex.completed, ('Bard Epic Quest', key, 'The Tragic Tale of House Everling')))
    assert ex.requirements('Bard Epic Quest')['achieved'] and all(t in d.quests for t in ACHIEVEMENTS) and achievement_names('The Fiery Avenger') == []
    assert achievement_names('Shadow Knight Epic Quest')[1] == 'Shadowknight Epic 1.0'
    # the settings file of 0.11.0
    cts = [str(n) for n in range(73)]
    old = {'a': {'active': 'Druid Epic', 'complete': ['Slave Keys'], 'quests': {
        "Crusader's Tests": {'done': cts}, 'Cleric Epic': {'done': ['0.0', '0.1'], 'auto': ['0.0']}, 'Bard Epic': {'done': ['0.0'], 'auto': ['0.0']}, 'Monk Plane of Sky Tests': {}}}, 'b': {}}
    load_cfg = lambda: {'quests': json.loads(json.dumps(old))}
    os.remove(path)
    pr = Progress(path)
    assert pr.complete('a') == ["Crusader's Tests", 'Slave Keys'] and pr.tracked('a') == ['Cleric Epic Quest', DRUID, sky] and pr.active('a') == DRUID
    assert not pr.done('a', 'Cleric Epic Quest') and pr.tracked('b') == [] and len(pr.missing()) == 3 and load_cfg()['quests'] == old
    pr.untrack('a', sky)
    assert Progress(path).tracked('a') == ['Cleric Epic Quest', DRUID]   # brought over once
    fh = open(path)   # somebody reads it just then
    threading.Timer(0.1, fh.close).start()
    pr.set_complete('a', sky, True)
    assert sky in Progress(path).complete('a')
    with open(path, 'w') as fh:
        fh.write('{"pages": ')
    logging.disable()
    assert Progress(path).tracked('a') == [] and open(path + '.bad').read() == '{"pages": '   # not overwritten
    import shutil
    shutil.rmtree(tmp)
    print('ok')
