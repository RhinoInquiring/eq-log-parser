"""Quest alerts: a small window over the game that shows up when you /con a mob, or loot an item, that a quest needs,
and when you /say lookup with an item linked. It also asks if a mob spawns where you typed /loc after killing it."""
import re
import time
import tkinter as tk
import webbrowser
from functools import cache

import catalog
import itemtab
from alerts import SOUNDS, play
from dbtab import lookup_url
from eqlog import RE_LOOT
from epic import item_key, plain_name
from itemtab import linked
from mobdb import RE_CON, RE_GROUND, RE_LOOKUP, clean
from overlay import (ACCENT, BG, BOLD, CARD, DIM, FG, FONT, HEAD, HEAD_BG, HEAL, LINE_DIM, PAD, SMALL, Overlay, clip)

COMMON = 10      # an item that more kinds of mob drop than this (Bone Chips, Star Ruby) says nothing about the mob
QUIET = 600      # s before the same mob is shown again
ASK = 30         # s a question stays, at least
STARTS, DROPS, STEP, LOOT, GIVES, NAMED = 'starts', 'drops', 'step', 'loot', 'gives', 'named'


def watch(msg):
    """('mob', name) of a /con line, ('item', name) of an item you looted and kept,
    ('lookup', text) of a /say lookup, ('ground', text) of a /say ground, else None."""
    if '(Lvl: ' in msg and (m := RE_CON.match(msg)):
        return 'mob', clean(m[1])
    if msg.startswith('--You have looted ') and (m := RE_LOOT.match(msg)):
        return 'item', m[3]
    if m := RE_LOOKUP.match(msg):
        return 'lookup', m[1].strip()
    if m := RE_GROUND.match(msg):
        return 'ground', m[1]
    return None


def people(giver):
    """'Shakrn Meadowgreen, Ulan Meadowgreen' -> both; without the '(loc: ...)' some pages have."""
    names = re.sub(r'\s*\(?\bloc\b.*$', '', giver, flags=re.I).split(',')
    return [clean(n).lower() for n in names if n.strip()]


@cache
def index():
    """(lower-case mob -> [(zone keys or None, item)], lower-case NPC -> [quest it starts], item key -> kinds of mob that drop it).
    Takes a moment: the app calls it ahead in a worker thread."""
    drops, givers, kinds = {}, {}, {}
    for i in itemtab.items():
        kinds[i['key']] = kinds.get(i['key'], set()) | {d[1].lower() for d in i['drops']}
        if any(n for _, n in catalog.USES.get(i['key'], ())):
            for zone, mob, *_ in i['drops']:
                drops.setdefault(clean(mob).lower(), []).append((catalog.zone_keys(zone) if zone else None, i['name']))
    for q in catalog.CATALOG:
        for who in people(q['giver']):
            givers.setdefault(who, []).append(q)
    return drops, givers, {k: len(v) for k, v in kinds.items()}


@cache
def _steps():
    """[(quest, [its steps], {names of the NPCs you say something to})]."""
    return [(q, [s[0].replace('`', "'") for p in q['parts'] for s in p['steps']], {who.replace('`', "'").lower() for who, _ in q['say']})
            for q in catalog.CATALOG if q['parts'] or q['say']]


@cache
def named_in(mob):
    """[(quest, the first step that names this mob, '' if you only talk to it)]."""
    name = mob.replace('`', "'")
    bare = re.sub(r'^(an?|the) ', '', name, flags=re.I)
    if ' ' in bare:
        step = re.compile(rf'(?<![\w\']){re.escape(bare)}(?!\w)', re.I)
    elif bare == name and name[:1].isupper():   # one word: a player can be called Deep, and there is a Timorous Deep
        step = re.compile(rf'\b(?i:kill|slay|to|from|spawns?|find|hail|off|of|attack|give|or) {re.escape(bare)}(?!\w|\'| [A-Z])')
    else:   # 'a skeleton' says nothing
        step = re.compile(r'(?!)')
    out = []
    for q, steps, talk in _steps():
        line = next((s for s in steps if step.search(s)), None)
        if line or name.lower() in talk:
            out.append((q, line or ''))
    return out


def _uses(item, counts, classes, skip, common):
    """[(quest, how many it needs)] an item is handed in for, without the quests you hold enough of it for."""
    key = item_key(item)
    if not common and index()[2].get(key, 0) > COMMON:
        return []
    held = counts.get(key, 0)
    return [(q, n) for q, n in catalog.USES.get(key, ()) if n and n > held and catalog.can_do(q, classes) and q['name'] not in skip]


def _order(rows, classes, first):
    """Your tracked quest, then the ones for your classes."""
    q = lambda r: catalog.BY_TITLE[r['quest']]
    return sorted(rows, key=lambda r: (r['quest'] != first, not catalog.can_do(q(r), classes), catalog.class_rank(q(r), classes)))


def mob_rows(mob, zone, counts, classes=(), skip=(), own=(), common=False, first=None, others=False):
    """[{'quest', 'kind', 'item', 'need', 'held', 'where'}] for a mob you /con. own = items your log says it dropped.
    others: quests of classes you do not have too, last and with 'for' = whose they are."""
    mine, classes = classes, () if others else classes
    drops, givers, _ = index()
    here, k, rows = catalog.zone_keys(zone or ''), mob.lower(), []
    for q in givers.get(k, ()):
        if catalog.can_do(q, classes) and q['name'] not in skip:
            rows.append({'quest': q['name'], 'kind': STARTS, 'item': '', 'need': 0, 'held': 0, 'where': ''})
    items = {item_key(name): name for at, name in drops.get(k, ()) if not at or not here or at & here}
    for name in own:
        items.setdefault(item_key(name), catalog.item_name(item_key(name)) if item_key(name) in catalog.USES else name)
    for key, name in items.items():
        for q, n in _uses(name, counts, classes, skip, common):
            rows.append({'quest': q['name'], 'kind': DROPS, 'item': name, 'need': n, 'held': counts.get(key, 0), 'where': ''})
    trash = not re.search(r' (?!of |the |from )[A-Z]', re.sub('^(An?|The) ', '', mob, flags=re.I)) and ' ' in mob   # a kind of mob, not a name
    have = {r['quest'] for r in rows}
    for q, line in named_in(mob):
        if q['name'] not in have and q['name'] not in skip and catalog.can_do(q, classes) and (
                not trash or not here or here & q['at'] or 'various' in q['at']):
            rows.append({'quest': q['name'], 'kind': STEP, 'item': '', 'need': 0, 'held': 0, 'where': line})
    for r in rows:
        if not catalog.can_do(q := catalog.BY_TITLE[r['quest']], mine):
            r['for'] = q['who'] if len(q['who']) <= 24 else 'Other classes'
    return _order(rows, mine, first)


def _where(q):
    return f'to {q["giver"]}' + (f', {q["zone"]}' if q['zone'] else '') if q['giver'] else f'in {q["zone"]}' if q['zone'] else ''


def item_rows(item, counts, classes=(), skip=(), common=False, first=None):
    """The same for an item you just looted; counts already has it."""
    key = item_key(item)
    before = {**counts, key: max(0, counts.get(key, 0) - 1)}   # the one that makes it enough still counts
    return _order([{'quest': q['name'], 'kind': LOOT, 'item': item, 'need': n, 'held': max(1, counts.get(key, 0)),
                    'where': _where(q)}
                   for q, n in _uses(item, before, classes, skip, common)], classes, first)


def lookup_rows(item, counts, classes=(), first=None):
    """Every quest an item belongs to, for any class: what takes it, then what gives it, then what only names it."""
    key, rows = item_key(item), {}
    row = lambda q, kind, n=0: rows.setdefault(q['name'], {'quest': q['name'], 'kind': kind, 'item': item, 'need': n,
                                                           'held': counts.get(key, 0), 'where': _where(q)})
    for q, n in catalog.USES.get(key, ()):
        if n:
            row(q, LOOT, n)
    for q in itemtab.rewards().get(key, ()):
        row(q, GIVES)
    for q, _ in catalog.USES.get(key, ()):
        row(q, NAMED)
    for title in (t for i in itemtab.by_key().get(key, ()) for t in i['quests'] if t in catalog.BY_TITLE):
        row(catalog.BY_TITLE[title], NAMED)
    return sorted(_order(list(rows.values()), classes, first), key=lambda r: (LOOT, GIVES, NAMED).index(r['kind']))


def sources(item, own=(), zone='', ground=(), site=()):
    """(heading, [(who, the rest)]): the mobs that drop an item, the ones you got it from first, then the ones in your zone;
    without any, where else it comes from. own = {(mob, zone): times} from your log.
    ground = [(zone, a, b, times)] you saved with /say ground: they come first. site = the drops on the item's EQL Lookup page."""
    if ground:
        head, rest = sources(item, own, zone, site=site)
        return 'Found', [('On the ground', f'{a:.0f}, {b:.0f}  ·  {at}') for at, a, b, _ in ground] + [
            (who, x) if head == 'Dropped by' else (f'{head}: {who}', x) for who, x in rest]
    of, here = itemtab.by_key().get(item_key(item), ()), catalog.zone_keys(zone or '')
    rows = []   # [mob, zone, level, how rare, times you got it]
    for at, mob, lvl, rare, _ in (d for i in of for d in i['drops']):
        if [mob, at] not in [r[:2] for r in rows]:
            rows.append([mob, at, lvl, rare, 0])
    listed = lambda mob, at: next((r for r in rows if clean(r[0]).lower() == clean(mob).lower() and (
        not r[1] or not at or catalog.zone_keys(r[1]) & catalog.zone_keys(at))), None)
    for mob, _, at, lvl, rare, *_ in site:
        if not listed(mob, at[0]):
            rows.append([mob, at[0], lvl, '  ·  '.join(x for x in (rare, 'only on EQL Lookup') if x), 0])
    for (mob, at), n in dict(own).items():
        hit = listed(mob, at)
        if hit:
            hit[4] += n
        elif mob:
            rows.append([clean(mob), at, '', '', n])
    rows.sort(key=lambda r: (-r[4], not (here and here & catalog.zone_keys(r[1]))))
    if rows:
        return 'Dropped by', [(r[0][0].upper() + r[0][1:], '  ·  '.join(x for x in (
            f'you got {r[4]}' if r[4] else '', r[1], f'level {r[2]}' if r[2] else '', r[3]) if x)) for r in rows]
    for head, found in (('Sold by', [(who, at) for i in of for at, who, _ in i['sold']]), ('Foraged in', [(at, '') for i in of for at in i['forage']]),
                        ('Made with', [(skill, ', '.join(parts)) for i in of for skill, _, _, parts in i['made']])):
        if found:
            return head, found
    return 'Dropped by', []


def text(r):
    """The line under a quest's name."""
    if r.get('over'):
        return '✓ Completed  ·  ' + text({**r, 'over': False})
    if r.get('for'):
        return f'{r["for"]}  ·  ' + text({**r, 'for': ''})
    if r['kind'] == STARTS:
        return 'Starts this quest'
    if r['kind'] == STEP:
        return r['where'] or 'You talk to them for this quest'
    if r['kind'] == GIVES:
        return 'You get it from this quest'
    if r['kind'] == NAMED:
        return "Named on the quest's page"
    if r['kind'] == DROPS:
        return f'Drops {r["item"]}' + (f'  ·  you have {r["held"]} of {r["need"]}' if r['held'] or r['need'] > 1 else '')
    done = 'you have enough' if r['held'] >= r['need'] else f'you have {r["held"]} of {r["need"]}'
    return (f'{done}  ·  ' if r['need'] > 1 or r['held'] < r['need'] else '') + (f'Hand in {r["where"]}' if r['where'] else 'Hand it in')


def pages(quest):
    """[(button, address)]: the quest's wiki page, and a search because Allakhazam has its own names for some."""
    return [('Wiki', catalog.url(quest)), ('Alla', lookup_url('Allakhazam', re.sub(r'\s*\([^)]*\)$', '', quest)))]


def name_pages(name):
    """The same for an item or mob: without its '+5', and a spell scroll's wiki page is the spell's."""
    name = plain_name(name)
    page = re.sub(r'^(Spell|Song): ', '', name)
    return [('Wiki', catalog.url(page[0].upper() + page[1:])), ('Alla', lookup_url('Allakhazam', name))]


class QuestAlert(Overlay):
    """Hidden = fully transparent and click-through: showing a withdrawn window on Windows takes the keyboard away from the game."""
    KEY = 'quest_alert'
    ROW_H, MAX_ROWS, MAX_LOOKUP, MAX_FROM, MAX = 38, 5, 10, 6, 3   # rows per alert, per lookup, of who drops it; alerts at once

    def __init__(self, root, on_open, on_close, sample=True):
        """on_open(quest title) shows it in the app. sample: say where alerts will show up."""
        self.shown, self._rows, self._buttons, self._last, self._thru = [], [], [], {}, None   # shown = [{'key', 'title', 'rows', 'until'}], newest first
        super().__init__(root, '', on_close)
        self.on_open = on_open
        self.completed = lambda quest: ''      # set by the app: how we know a quest is finished ('you' = marked), or ''
        self.on_spawn = lambda spot: None       # set by the app: saves (zone, mob, a, b, z) as a spawn point
        self.on_complete = lambda quest: None   # set by the app: marks a quest as completed, or takes the mark off
        if 'geometry' not in self.cfg:
            self.top.geometry(f'340x100+{self.top.winfo_screenwidth() // 2 - 170}+{self.top.winfo_screenheight() // 4}')
        self.c.bind('<ButtonRelease-1>', self._release)
        self.top.attributes('-alpha', 0.0)
        if sample:
            self.shown = [{'key': 'sample', 'title': 'Quest alerts are on', 'rows': [], 'until': time.time() + 15}]
        self._visible()

    def _load(self, cfg):
        self.alpha, self.auto = cfg.get('alpha', 0.92), True
        self.seconds, self.sound = cfg.get('seconds', 12), cfg.get('sound', 'Notify')
        self.mobs, self.items, self.common = cfg.get('mobs', True), cfg.get('items', True), cfg.get('common', False)
        self.others = cfg.get('others', True)        # mobs: quests of classes you do not have too
        self.spawns = cfg.get('spawns', True)        # ask if a mob spawns where you /loc after its kill
        self.finished = cfg.get('finished', False)   # alerts for quests you completed too
        self.skip = list(cfg.get('skip', ()))   # quests you do not want alerts for

    def _state(self):
        return {'seconds': self.seconds, 'sound': self.sound, 'mobs': self.mobs, 'items': self.items, 'common': self.common,
                'others': self.others, 'finished': self.finished, 'spawns': self.spawns, 'skip': self.skip}

    def _set(self, **kw):
        for k, v in kw.items():
            setattr(self, k, v)
        self.save()
        self._visible(True)

    def wants(self, kind, name, now=None):
        """Is this one to be looked up? Not switched off, and not a mob shown a moment ago."""
        now = now or time.time()
        return self.mobs and now - self._last.get(name.lower(), 0) > QUIET if kind == 'mob' else kind in ('lookup', 'ground') or self.items

    def alert(self, kind, name, rows, now=None, source=None, note=None):
        """source = sources() of an item you looked up or found on the ground; note = shown when there are no rows."""
        asked = kind in ('lookup', 'ground')
        rows = [{**r, 'over': bool(self.completed(r['quest']))} for r in rows]
        if not asked and not self.finished:
            rows = [r for r in rows if not r['over']]
        if not rows and not asked:
            return
        now = now or time.time()
        if kind == 'mob':
            self._last[name.lower()] = now
        links = name_pages(name)
        name = name[0].upper() + name[1:]
        self._put({'key': (kind, name), 'title': {'mob': name, 'item': f'Looted: {name}', 'lookup': f'Lookup: {name}',
                                                             'ground': f'Ground: {name}'}[kind],
                       'links': links, 'source': source, 'note': note or f'No quest on the wiki names {name}.', 'max': self.MAX_LOOKUP if asked else self.MAX_ROWS, 'rows': rows, 'until': now + self.seconds})
        play(self.sound)

    def answer(self, name, source, stats, links):
        """What EQL Lookup said about an item you looked up, if its alert is still there."""
        for a in self.shown:
            if a['key'] == ('lookup', name[0].upper() + name[1:]):
                a.update(source=source, stats=stats, links=a['links'] + links)
                a['until'] = max(a['until'], time.time() + self.seconds)
                self._visible(True)

    def _put(self, new):
        """On top, in place of an older one of the same key; the oldest go, but never an open question."""
        old = [a for a in self.shown if a['key'] not in (new['key'], 'sample')]
        keep = [a['key'] for a in old if not a.get('ask')][:self.MAX - 1]
        self.shown = [new] + [a for a in old if a.get('ask') or a['key'] in keep]
        self._visible(True)

    def ask_spawn(self, spot, known=False, now=None):
        """spot = (zone, mob, a, b, z) of a /loc after a kill: saved only if you click Yes. known: it is saved already."""
        zone, mob, a, b, _ = spot
        where = f'{a:.0f}, {b:.0f} in {zone}'
        self._spawn(mob, f'Already saved: it spawns at {where}.' if known else
                    f'Does it spawn here, at {where}? If you pulled it somewhere else first, say no.', None if known else spot, now)
        play(self.sound)

    def _spawn(self, mob, note, ask=None, now=None):
        self._put({'key': ('spawn', mob), 'title': f'Spawn point: {mob[0].upper()}{mob[1:]}', 'rows': [], 'note': note, 'ask': ask,
                       'until': (now or time.time()) + (max(ASK, self.seconds) if ask else 5)})

    def _answer(self, a, yes):
        if yes:
            self.on_spawn(a['ask'])
            return self._spawn(a['ask'][1], 'Saved. Database → NPC shows it with a /way to copy.')
        self.shown = [x for x in self.shown if x is not a]
        self._visible(True)

    def tick(self, now=None):
        """Called often: takes away what has been up long enough, unless the mouse is on it."""
        if not self.shown:
            return
        now, t = now or time.time(), self.top
        x, y = t.winfo_pointerxy()
        if not self.click_through and t.winfo_x() <= x < t.winfo_x() + t.winfo_width() and t.winfo_y() <= y < t.winfo_y() + t.winfo_height():
            for a in self.shown:
                a['until'] = max(a['until'], now + 2)
        left = [a for a in self.shown if a['until'] > now]
        if len(left) != len(self.shown):
            self.shown = left
            self._visible(True)

    def _visible(self, redraw=False):
        on, keep = bool(self.shown), self.click_through
        thru = not on or keep and not any(a.get('ask') for a in self.shown)   # a question can always be clicked
        if thru != self._thru:
            self._thru = thru
            Overlay.set_click_through(self, thru)
            self.click_through = keep
        if on and redraw:
            self.redraw()
        self.top.attributes('-topmost', True)
        self.top.attributes('-alpha', self.alpha if on else 0.0)

    def set_click_through(self, on):
        self.click_through, self._thru = on, None
        self._visible()

    def _row_at(self, e):
        return next((what for y0, y1, what in self._rows if y0 <= e.y < y1), None)

    def _release(self, e):
        x0, y0 = self._start[:2]
        if self._resize or abs(e.x_root - x0) > 3 or abs(e.y_root - y0) > 3:
            return self.save()
        if e.y < HEAD and e.x > self.top.winfo_width() - 24:   # the x
            self.shown = []
            return self._visible()
        for x0, y0, x1, y1, page in self._buttons:
            if x0 <= e.x < x1 and y0 <= e.y < y1:
                return page() if callable(page) else webbrowser.open(page)
        if quest := self._row_at(e):
            self.on_open(quest)

    def _drop(self, quest):
        """Takes a quest out of the alerts on screen; what you looked up stays."""
        mine = lambda a: a['key'][0] in ('lookup', 'ground', 'spawn')
        for a in self.shown:
            if not mine(a):
                a['rows'] = [r for r in a['rows'] if r['quest'] != quest]
        self.shown = [a for a in self.shown if a['rows'] or mine(a)]

    def _skip(self, quest):
        self.skip.append(quest)
        self._drop(quest)
        self._set()

    def _complete(self, quest):
        self.on_complete(quest)
        over = bool(self.completed(quest))
        for r in (r for a in self.shown for r in a['rows'] if r['quest'] == quest):
            r['over'] = over
        if over and not self.finished:
            self._drop(quest)
        self._visible(True)

    def _menu(self, e):
        m = tk.Menu(self.top, tearoff=0)
        tick = lambda on, label: ('✓  ' if on else '     ') + label
        if quest := self._row_at(e):
            m.add_command(label=f'Open {quest}', command=lambda: self.on_open(quest))
            if (how := self.completed(quest)) in ('', 'you'):
                m.add_command(label=f'I have not completed {quest}' if how else f'I completed {quest}', command=lambda: self._complete(quest))
            m.add_command(label=f'No more alerts for {quest}', command=lambda: self._skip(quest))
            m.add_separator()
        m.add_command(label=tick(self.mobs, 'Mobs you /con'), command=lambda: self._set(mobs=not self.mobs))
        m.add_command(label=tick(self.items, 'Items you loot'), command=lambda: self._set(items=not self.items))
        m.add_command(label=tick(self.common, 'Common items too (Bone Chips, gems…)'), command=lambda: self._set(common=not self.common))
        m.add_command(label=tick(self.others, 'Mobs: quests of other classes too'), command=lambda: self._set(others=not self.others))
        m.add_command(label=tick(self.finished, 'Quests you completed too'), command=lambda: self._set(finished=not self.finished))
        m.add_command(label=tick(self.spawns, 'Ask for spawn points (/loc after a kill)'), command=lambda: self._set(spawns=not self.spawns))
        if self.skip:
            m.add_command(label=f'Bring back alerts for {len(self.skip)} quest{"s" * (len(self.skip) != 1)} you turned off', command=lambda: self._set(skip=[]))
        m.add_separator()
        for label, attr, options in (('Stay on screen', 'seconds', [(s, f'{s} seconds') for s in (6, 12, 20, 40)]),
                                     ('Opacity', 'alpha', [(a, f'{a:.0%}') for a in (1.0, 0.92, 0.85, 0.7, 0.55)])):
            sub = tk.Menu(m, tearoff=0)
            for v, t in options:
                sub.add_command(label=t + ('  ✓' if getattr(self, attr) == v else ''), command=lambda attr=attr, v=v: self._set(**{attr: v}))
            m.add_cascade(label=label, menu=sub)
        sub = tk.Menu(m, tearoff=0)
        for s in SOUNDS:
            sub.add_command(label=s + ('  ✓' if s == self.sound else ''), command=lambda s=s: (self._set(sound=s), play(s)))
        m.add_cascade(label='Sound', menu=sub)
        m.add_command(label='Click-through (undo in main window)', command=lambda: self.set_click_through(True))
        m.add_command(label='Turn quest alerts off', command=self.close)
        m.tk_popup(e.x_root, e.y_root)

    def _draw_source(self, head, found, w, y):
        c = self.c
        for i, (who, rest) in enumerate(found[:self.MAX_FROM] or [('nothing the wiki or your log knows of', '')]):
            if not i:
                c.create_text(PAD + 2, y + 8, anchor='w', text=head, fill=DIM, font=SMALL)
            t = c.create_text(PAD + 70, y + 8, anchor='w', text=clip(who, w - PAD - 74, 6), fill=FG if found else DIM, font=SMALL)
            x = c.bbox(t)[2] + 6
            c.create_text(x, y + 8, anchor='w', text=clip(rest, w - PAD - x, 5.6), fill=DIM, font=SMALL)
            y += 16
        if len(found) > self.MAX_FROM:
            c.create_text(PAD + 70, y + 8, anchor='w', text=f'+{len(found) - self.MAX_FROM} more', fill=DIM, font=SMALL)
            y += 16
        return y + 4

    def _links(self, links, x, y, h):
        """Buttons for [(label, address or what to call)], the last one ending at x; returns the x left of them."""
        c = self.c
        for label, page in reversed(links):
            c.create_rectangle(x - 36, y, x, y + h, fill=HEAD_BG, outline=ACCENT)
            c.create_text(x - 18, y + h / 2, text=label, fill=FG, font=SMALL)
            self._buttons.append((x - 36, y, x + 1, y + h + 1, page))
            x -= 41
        return x

    def redraw(self):
        c = self.c
        w, h = c.winfo_width(), c.winfo_height()
        if w < 100 or not self.shown:
            return
        c.delete('all')
        self._rows, self._buttons, y = [], [], 0
        for n, a in enumerate(self.shown):
            c.create_rectangle(0, y, w, y + HEAD, fill=HEAD_BG, outline='')
            x = self._links(a.get('links', ()), w - 26, y + 3, HEAD - 6)
            c.create_text(PAD, y + HEAD / 2, anchor='w', text=clip(a['title'], x - PAD - 6, 7), fill=ACCENT, font=BOLD)
            if not n:
                c.create_text(w - 12, HEAD / 2, text='✕', fill=DIM, font=BOLD)
            y += HEAD + 3
            if a.get('source'):
                y = self._draw_source(*a['source'], w, y)
            if a.get('stats'):
                t = c.create_text(PAD + 2, y, anchor='nw', width=w - 2 * PAD - 4, fill=FG, font=SMALL, text=a['stats'])
                y = c.bbox(t)[3] + 6
            if not a['rows']:
                c.create_text(PAD + 2, y + 2, anchor='nw', width=w - 2 * PAD - 4, fill=FG, font=FONT,
                              text=a.get('note') or 'They show up here when you /con a mob or loot an item a quest needs, or /say lookup and link an item. /say ground, an item and then /loc saves where it lies; /loc after a kill, where that mob spawns. Drag this where you want them; right-click for options.')
                y = c.bbox('all')[3] + 6
                if a.get('ask'):
                    self._links([('Yes', lambda a=a: self._answer(a, True)), ('No', lambda a=a: self._answer(a, False))], w - PAD - 2, y, 22)
                    y += 28
            for r in a['rows'][:a.get('max')]:
                c.create_rectangle(PAD / 2 + 2, y, w - PAD / 2 - 2, y + self.ROW_H - 2, fill=CARD, outline='')
                x = self._links(pages(r['quest']), w - PAD - 2, y + 8, 20)
                c.create_text(PAD + 4, y + 10, anchor='w', text=clip(r['quest'], x - PAD - 6, 7), fill=FG, font=BOLD)
                c.create_text(PAD + 4, y + 26, anchor='w', text=clip(text(r), x - PAD - 6, 5.6), font=SMALL,
                              fill=HEAL if r['kind'] == LOOT else DIM)
                self._rows.append((y, y + self.ROW_H, r['quest']))
                y += self.ROW_H
            if a['rows'] and len(a['rows']) > a['max']:
                c.create_text(PAD + 4, y + 8, anchor='w', text=f'+{len(a["rows"]) - a["max"]} more', fill=DIM, font=SMALL)
                y += 18
        c.create_rectangle(0, 0, w - 1, y + 2, outline=LINE_DIM)
        if abs(h - (y + 4)) > 1:
            self.top.geometry(f'{w}x{int(y + 4)}')


if __name__ == '__main__':
    assert watch('*Froggy scowls at you, ready to attack -- looks like quite a gamble. (Lvl: 55) (loot locked)') == ('mob', 'Froggy')
    assert watch('A gnoll regards you indifferently -- You could probably win this fight. (Lvl: 28)') == ('mob', 'a gnoll')
    assert watch("--You have looted a Rat Ear from a rat's corpse.--") == ('item', 'Rat Ear')
    assert watch("You looted a Rat Ear from a rat's corpse and sold it for 2 copper.") is None and watch("Hero says, 'hi'") is None
    assert people('Shakrn Meadowgreen, Ulan Meadowgreen') == ['shakrn meadowgreen', 'ulan meadowgreen']
    assert people('Marlyn McMerin Loc: -3813, 1668, -102') == people('Marlyn McMerin (loc: 59, 350)') == ['marlyn mcmerin']
    drops, givers, kinds = index()
    assert len(drops) > 2000 and len(givers) > 600 and kinds['bone chips'] > COMMON
    SEB, KEY = 'The Ruins of Sebilis 4 (Refined)', "Sebilis and Veeshan's Peak Key Quest"
    zone = next(z for z, i in drops['drusella sathir'] if i == 'Blackened Crystal Heart')
    got = [(r['quest'], r['kind'], r['item']) for r in mob_rows('Drusella Sathir', next(iter(zone)), {})]
    assert (KEY, DROPS, 'Blackened Crystal Heart') in got, got
    assert not any(r['item'] == 'Blackened Crystal Heart' for r in mob_rows('Drusella Sathir', next(iter(zone)), {'blackened crystal heart': 1}))   # you have it
    assert KEY not in [r['quest'] for r in mob_rows('Drusella Sathir', next(iter(zone)), {}, skip=[KEY])]
    assert not [r for r in mob_rows('Drusella Sathir', 'Halas', {}) if r['kind'] == DROPS]   # a mob of that name in another zone
    assert mob_rows('Drusella Sathir', next(iter(zone)), {}, first=KEY)[0]['quest'] == KEY
    assert mob_rows('skeletal champion', SEB, {}) == [] != mob_rows('skeletal champion', SEB, {}, common=True)
    # named in a step, without starting the quest or dropping a thing for it
    got = mob_rows('Natasha Whitewater', 'Timorous Deep', {}, ['Cleric'])
    assert [(r['quest'], r['kind']) for r in got] == [('Cleric Epic Quest', STEP)] and 'Natasha' in text(got[0]) and 'for' not in got[0], got
    assert mob_rows('Natasha Whitewater', 'Timorous Deep', {}, ['Monk']) == []
    assert text(mob_rows('Natasha Whitewater', 'Timorous Deep', {}, ['Monk'], others=True)[0]).startswith('Cleric  ·  ')
    assert named_in('Deep') == named_in('Galen') == [] == mob_rows('a skeleton', SEB, {})
    assert mob_rows('Basher Nanrum', 'Grobb', {})[0]['kind'] == STARTS
    assert [r['item'] for r in mob_rows('a made up mob', SEB, {}, own=['Left Goblin Ear'])] and mob_rows('a made up mob', SEB, {}, own=['Rusty Dagger']) == []
    ear = next(n for q, n in catalog.USES['left goblin ear'] if n)
    assert item_rows('Left Goblin Ear', {'left goblin ear': ear}) and not item_rows('Left Goblin Ear', {'left goblin ear': ear + 1})   # up to the last one needed
    assert item_rows('Bone Chips', {'bone chips': 1}) == [] and item_rows('Rusty Dagger', {}) == []
    head, found = sources('Spirit Wracked Urn', {}, 'Howling Stones')
    assert head == 'Dropped by' and ('Drusella Sathir', True) in [(w, 'Howling Stones' in r) for w, r in found], found
    n = len(found)
    more = [['drusella sathir', 's', ['Howling Stones', 'howling-stones'], '60', '', None], ['a new mob', 's', ['Halas', 'halas'], '9', 'Rare', None]]
    assert sources('Spirit Wracked Urn', {}, 'Howling Stones', site=more)[1] == found + [('A new mob', 'Halas  ·  level 9  ·  Rare  ·  only on EQL Lookup')]
    head, found = sources('Spirit Wracked Urn', {('*Drusella Sathir', 'Howling Stones'): 2, ('a made up mob', 'Halas'): 1}, 'Halas')
    assert found[0][0] == 'Drusella Sathir' and found[0][1].startswith('you got 2') and found[1] == ('A made up mob', 'you got 1  ·  Halas') and len(found) == n + 1
    assert sources('Some Made Up Thing') == ('Dropped by', [])
    assert {sources(i['name'])[0] for i in itemtab.items()} == {'Dropped by', 'Sold by', 'Foraged in', 'Made with'}
    r = {'quest': 'Q', 'kind': LOOT, 'item': 'Ear', 'need': 4, 'held': 2, 'where': 'to Bosec, Hold'}
    assert text(r) == 'you have 2 of 4  ·  Hand in to Bosec, Hold' and text({**r, 'held': 4}).startswith('you have enough')
    assert text({**r, 'over': True}) == '✓ Completed  ·  you have 2 of 4  ·  Hand in to Bosec, Hold'
    assert text({**r, 'need': 1}) == 'Hand in to Bosec, Hold' and text({**r, 'kind': DROPS}) == 'Drops Ear  ·  you have 2 of 4'
    assert watch("You say, 'lookup Helm of Rile +5'") == watch("You say, 'Lookup: Helm of Rile +5 '") == ('lookup', 'Helm of Rile +5')
    assert watch("Galen says, 'lookup Rat Ear'") is watch("You say, 'look up there'") is watch("You say, 'lookup'") is None
    assert watch("You say, 'ground Rat Ear'") == ('ground', 'Rat Ear') and watch("You say, 'ground'") is None
    head, found = sources('Spirit Wracked Urn', ground=[('Halas', 143.9, -513.7, 1)])
    assert head == 'Found' and found[0] == ('On the ground', '144, -514  ·  Halas') and ('Drusella Sathir' in [w for w, _ in found])
    assert sources('Some Made Up Thing', ground=[('Halas', 1, 2, 1)]) == ('Found', [('On the ground', '1, 2  ·  Halas')])
    assert linked('Left Goblin Ear +2') == ['Left Goblin Ear +2'] and linked('please Bone Chips, Left Goblin Ear') == ['Bone Chips', 'Left Goblin Ear']
    assert linked('Some Made Up Thing') == ['Some Made Up Thing'] and lookup_rows('Some Made Up Thing', {}) == []
    got = lookup_rows('Bone Chips', {}, ['Monk'])
    assert len(got) >= 9 and got[0]['kind'] == LOOT and got[-1]['kind'] == NAMED and len({r['quest'] for r in got}) == len(got)
    assert ('A Job for Nanrum', GIVES) in [(r['quest'], r['kind']) for r in lookup_rows('Hematite', {})]
    assert [p for _, p in name_pages('Helm of Rile +5')] == ['https://eqlwiki.com/Helm_of_Rile', lookup_url('Allakhazam', 'Helm of Rile')]
    assert [p for _, p in name_pages('a gnoll')] == ['https://eqlwiki.com/A_gnoll', lookup_url('Allakhazam', 'gnoll')]
    assert name_pages('Spell: Gate')[0][1] == 'https://eqlwiki.com/Gate'
    assert [p for _, p in pages('Bone Chips (Kaladim)')] == ['https://eqlwiki.com/Bone_Chips_%28Kaladim%29', lookup_url('Allakhazam', 'Bone Chips')]

    # the question about a spawn point, in a window nobody sees
    import overlay
    overlay.load_cfg, overlay.save_cfg = lambda: {QuestAlert.KEY: {'alpha': 0.0, 'sound': 'No sound'}}, lambda cfg: None
    root = tk.Tk()
    root.withdraw()
    al, saved = QuestAlert(root, None, None, False), []
    al.on_spawn, spot = saved.append, ('Fen', 'a fen rat', 1.5, -20.0, 3.0)
    root.update()
    al.set_click_through(True)
    press = lambda label: next(b for b, name in zip(al._buttons, ('No', 'Yes')) if name == label)[4]()   # drawn from the right
    al.ask_spawn(spot)
    texts = [al.c.itemcget(i, 'text') for i in al.c.find_all() if al.c.type(i) == 'text']
    assert texts[-2:] == ['No', 'Yes'] and '2, -20 in Fen' in texts[-3] and not al._thru and al.click_through, texts
    press('No')
    assert not al.shown and not saved and al._thru
    al.ask_spawn(spot)
    for i in range(5):   # newer alerts do not push it out
        al.alert('lookup', f'Thing {i}', [])
    assert [a['key'][1] for a in al.shown] == ['Thing 4', 'Thing 3', 'Thing 2', 'a fen rat'], al.shown
    al.answer('thing 4', ('Dropped by', []), 'Stats on EQL Lookup: same as the wiki', [('EQL', 'x')])
    assert any('same as the wiki' in al.c.itemcget(i, 'text') for i in al.c.find_all() if al.c.type(i) == 'text')
    al.answer('Gone', None, 'x', [])   # its alert went away: nothing happens
    al.shown = al.shown[-1:]
    al.redraw()
    press('Yes')
    assert saved == [spot] and 'Saved' in al.shown[0]['note'] and not al._buttons and al._thru
    al.ask_spawn(spot, known=True)
    assert 'Already' in al.shown[0]['note'] and not al._buttons
    al.ask_spawn(spot, now=time.time() - ASK - 1)
    al.tick()
    assert not al.shown and len(saved) == 1   # no answer saves nothing
    root.destroy()
    print('ok')
