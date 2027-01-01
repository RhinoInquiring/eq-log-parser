"""My items tab: what you hold, looted, saved from the ground or read with the item reader. Every item is on EQL Lookup.
Facts come from item_data.py and quest_catalog.py, which quest alerts, the item reader and sharing use too, and the site is built from."""
import difflib
import json
import queue
import re
import threading
import tkinter as tk
from datetime import datetime
from functools import cache
from tkinter import ttk

import catalog
from epic import CLASSES, item_key, where_text
from applog import log
from lookup import open_page
from mobdb import SPOT, split_plus

LIMIT = 500   # ponytail: rows shown at once, a Tk tree is slow to fill with thousands; page it if narrowing is not enough
ANY_SLOT, ANY_CLASS, MY_CLASSES = 'Any slot', 'Any class', 'My classes'
ALL, HELD, LOOTED, GROUND, READ, NEW = 'All my items', 'Items I hold', 'Items I looted', 'Ground items', 'Items I read', 'New data'
SLOTS = ('AMMO', 'ARMS', 'BACK', 'CHEST', 'EAR', 'FACE', 'FEET', 'FINGER', 'HANDS', 'HEAD', 'LEGS', 'NECK', 'PRIMARY', 'RANGE',
         'SECONDARY', 'SHOULDERS', 'WAIST', 'WRIST')
ATTRIBUTES = ('STR', 'STA', 'AGI', 'DEX', 'WIS', 'INT', 'CHA')   # the game shows their Amplification apart, as heroic
MAIN = (*ATTRIBUTES, 'AC', 'HP', 'MANA', 'END')
REGEN = ('HP REGEN', 'MANA REGEN', 'END REGEN')
TOP = 11   # highest +; it opens the Amplification slot
BONUS_LEVEL = 55   # character level the damage bonus is worked out for
NUMBER = re.compile(r"([A-Za-z][A-Za-z ']*?): *([+-]?\d+(?:\.\d+)?%?)(?= |$)")
LISTED = re.compile(r'(?:^| )(AC|HP|DMG|Atk Delay): *([+-]?\d+(?:\.\d+)?)')
TILES = {'DMG': 'DAMAGE', 'ATK DELAY': 'DELAY', 'DMG BON': 'DAMAGE BONUS', 'DMG BONUS': 'DAMAGE BONUS', 'EXPENDABLE CHARGES': 'CHARGES'}
SAME = {'BACKSTAB': 'BACKSTAB DMG'}   # the wiki has both, the game only the second
# no use comparing: worked out by rules, or (charges) only on the item's icon in the game, so the wiki's number stands
UNCHECKED = ('WEIGHT', 'RATIO', 'DAMAGE BONUS', 'ACCURACY', 'CHARGES', 'CAST TIME', 'SECONDS REQUIRED LEVEL')
ROLES = ('Reward', 'Hand in', 'Mentioned', 'Related')


def parse(item):
    """Adds what the list and its filters need: key, slots, classes, num (AC, HP, ...), text to search."""
    num, slots, classes = {}, [], None
    for s in item['stats']:
        k, _, v = s.partition(':')
        if k == 'Slot':
            words = v.upper().replace(',', ' ').split()
            slots = [x for x in SLOTS if any(w.rstrip('S') == x.rstrip('S') for w in words)]
        elif k == 'Class':
            classes = v.replace(',', ' ').split()
        else:
            num.update((k, float(v)) for k, v in LISTED.findall(s))
    num['Ratio'] = num['DMG'] / num['Atk Delay'] if num.get('DMG') and num.get('Atk Delay') else 0
    item.update(key=item_key(item['name']), slots=slots, classes=classes, num=num, text='\n'.join([
        item['name'], *(s for s in item['stats'] if s.startswith(('Effect', 'Focus', 'Click'))), *{f'{d[0]} {d[1]}' for d in item['drops']}]).lower())
    return item


def blank(name, **facts):
    return {'name': name, 'era': '', 'stats': [], 'value': '', 'drops': [], 'sold': [], 'made': [], 'used': [], 'quests': [],
            'forage': [], **facts}


@cache
def items():
    """[item] of the wiki by name. Read when the tab is first shown."""
    import item_data
    out = [parse(blank(**json.loads(ln))) for ln in item_data.DATA.strip().splitlines()]
    plain = {i['name'].lower() for i in out}
    for i in out:   # Bone Chips (Golin's) is not the Bone Chips you hold; Words of Collection (Azia) has no plain one
        if i['name'].lower() != i['key'] and i['key'] in plain:
            i['key'] = i['name'].lower()
    return out


@cache
def by_key():
    out = {}
    for i in items():
        out.setdefault(i['key'], []).append(i)
    return out


def known(name):
    """Does the wiki have it, as an item or in a quest?"""
    return item_key(name) in catalog.USES or item_key(name) in by_key()


def linked(said):
    """The items named in 'Helm of Rile +5 Rat Ear' (the log has a linked item as its plain name), or the text as it is."""
    if known(said):
        return [said]
    words, out, i = said.split(), [], 0
    while i < len(words):
        n = next((n for n in range(len(words) - i, 0, -1) if known(' '.join(words[i:i + n]).strip(',;'))), 0)
        if n:
            out.append(' '.join(words[i:i + n]).strip(',;'))
        i += n or 1
    return out or [said]


@cache
def rewards():
    """item key -> [quest] that gives it."""
    out = {}
    for q in catalog.CATALOG:
        for r in q['reward']:
            out.setdefault(item_key(re.sub(r'^(\d+ ?x? |an? (?=[A-Z]))', '', r)), []).append(q)
    return out


def usable(item, classes):
    """classes = full names, empty = any."""
    return not classes or bool(item['classes']) and ('ALL' in item['classes'] or any(CLASSES.get(a) in classes for a in item['classes']))


def search(pool, text='', classes=(), slot=None, keys=None):
    """Items with every word in their name, effect, or the mobs and zones they drop from; those with it in the name first.
    keys = only these item keys."""
    words = text.lower().split()
    found = [i for i in pool if all(w in i['text'] for w in words) and (not slot or slot in i['slots']) and usable(i, classes)
             and (keys is None or i['key'] in keys)]
    exact = ' '.join(words)
    return sorted(found, key=lambda i: (i['name'].lower() != exact, not all(w in i['name'].lower() for w in words))) if words else found


def grow(label, text, rank, amp=False):
    """('+31', 3): a stat as written ('+15', '36%') at +rank, and what a filled Amplification slot adds to it: a tenth of
    its +10 value. The rules are the wiki slider's, checked against item windows of two +11 weapons."""
    sign, base, unit = re.match(r'([+-]?)([\d.]+)(%?)$', text).groups()
    if '.' in base or label not in GROWS and not label.startswith('SV '):
        return text, 0
    base = int(base)

    def at(r):
        if label == 'DAMAGE':
            return base + base * r // 10
        if label.startswith('BACKSTAB'):
            return base + base * r // 20
        if label in REGEN or label in ('HASTE', 'SV VOID'):
            return base + r
        if label == 'RANGE':
            return base + 10 * r
        step = r if base <= 10 else base * r // 10
        return base + step if sign != '-' else max(0, base - step)
    bonus = 0
    if amp and rank == TOP and sign != '-' and base:
        bonus = 2 if label == 'SV VOID' else base // 5 if label.startswith('BACKSTAB') else at(10) // 10 if label in MAIN or \
            label == 'DAMAGE' or label.startswith('SV ') else 0
    n = at(rank) if base else 0
    return f'{sign if n else ""}{n}{unit}', bonus


GROWS = {*MAIN, *REGEN, 'DAMAGE', 'HASTE', 'RANGE', 'BACKSTAB', 'BACKSTAB DMG'}


def damage_bonus(skill, damage, delay):
    """What the game adds to a main hand hit, or None: it follows from the weapon's kind, damage and delay."""
    hand = 8 if re.match(r'1H |Hand to Hand|Piercing', skill) else 11 if skill.startswith('2H ') else None
    return hand and hand * max(damage, 55) * min(delay, 50) * BONUS_LEVEL // 40000


def panel(stats, rank=None, amp=False):
    """What an item window says at +rank (None = as the wiki has it; 0 also names what a + will add) -> (flags, [(label, number, heroic part)] for the tiles, [(label, text)] below them)."""
    flags, tiles, rows, saves, size, skill = [], [], [], [], [], ''
    upgrades, rank = rank is not None, rank or 0
    for s in stats:
        s = re.sub(r' *@ *(lvl|level) *\d+', '', re.sub(r'\bSV\. *', 'SV ', s))
        if ':' not in s:
            flags.append(s)
            continue
        if re.match(r'(WT|Size):', s):
            size += [w + (v.capitalize() if k == 'Size' else weight(v, rank)) for k, w in (('WT', 'Weight '), ('Size', '')) if (
                v := next(iter(re.findall(rf'\b{k}: *(\S+)', s)), ''))]
            s = re.sub(r'\b(WT|Size): *\S+ *', '', s)
            if ':' not in s:
                continue
        if m := re.match(r'Skill: *(.+?) *Atk Delay: *(\d+)$', s):
            skill = re.sub(r'v\d$', '', m[1])
            rows.append(('Weapon', skill))
            tiles.append(('DELAY', m[2]))
            continue
        found = NUMBER.findall(s)
        if found and not NUMBER.sub('', s).strip():
            for k, v in found:
                k = k.strip()
                if k.upper().startswith('SV '):
                    saves.append((k.upper(), v))
                else:
                    tiles.append((TILES.get(k.upper(), k.upper()), v))
        else:
            k, _, v = s.partition(':')
            rows.append((k.strip(), v.strip()))
    several = sum(v.strip('+0%') != '' and v[0] != '-' for k, v in tiles + saves if k in MAIN + REGEN or k.startswith('SV ') and k != 'SV VOID') > 1
    if upgrades and several and 'SV VOID' not in dict(saves):   # an upgraded item with two or more stats resists the void
        saves.append(('SV VOID', '+0'))

    def grown(k, v):
        new, bonus = grow(k, v, rank, amp)
        if k == 'SV VOID' and v == '+0':
            new, bonus = f'+{rank}', 2 * (amp and rank == TOP)
        if bonus and k not in ATTRIBUTES:   # shown inside the number, as in the game
            m = re.match(r'(\D*)(\d+)(.*)', new)
            new, bonus = f'{m[1]}{int(m[2]) + bonus}{m[3]}', 0
        return k, new, bonus
    tiles, saves = [grown(*t) for t in tiles], [grown(*t) for t in saves]
    n = {k: v for k, v, _ in tiles}
    if n.get('DAMAGE') and n.get('DELAY') and float(n['DELAY']):
        damage, delay = float(n['DAMAGE']), float(n['DELAY'])
        extra = damage_bonus(skill, int(damage), int(delay)) if any(s.upper().startswith('SLOT:') and 'PRIMARY' in s.upper() for s in stats) else None
        tiles = [('DAMAGE', n['DAMAGE'], 0), ('DELAY', n['DELAY'], 0), ('RATIO', f'{damage / delay:.2f}', 0)] + (
            [('DAMAGE BONUS', str(extra), 0)] if extra else []) + ([('ACCURACY', f'+{2.5 * rank:g}%', 0)] if upgrades else []) + [
            t for t in tiles if t[0] not in ('DAMAGE', 'DELAY', 'ACCURACY', *(['DAMAGE BONUS'] if extra else []))]
    if saves:
        rows.insert(0, ('Resists', '  ·  '.join(f'{k[3:].capitalize()} {v}' for k, v, _ in saves)))
    order = ('Slot', 'Weapon', 'Resists', 'Effect', 'Class', 'Race')
    rows.sort(key=lambda r: order.index(r[0]) if r[0] in order[:4] else 9 if r[0] in order else 5)   # the rest before Class
    return ', '.join(flags), tiles, rows + ([('Size', ' · '.join(size))] if size else [])


def weight(text, rank):
    """9% lighter per +, rounded up to a tenth."""
    try:
        w = float(text)
    except ValueError:
        return text
    return f'{-(-round(w * 10) * (100 - 9 * rank) // 100) / 10 if rank and w > .1 else w:g}'


def read_at(item, reads, rank, amp):
    """(time, facts) of the item's window you read at that +, or None. reads = its rows of read_items()."""
    return next(((t, f) for r, a, t, f in reads if rank and r == rank and (r < TOP or bool(a) == bool(amp)) and f['name'].lower() == item['name'].lower()), None)


def best_panel(item, reads, rank, amp, base=None):
    """panel() without the flags (or base = site_panel()), but the numbers of the item's window where you read it at that +: the sites only work a + out by a formula."""
    tiles, rows = base or panel(item['stats'], rank, amp)[1:]
    if not (read := read_at(item, reads, rank, amp)):
        return tiles, rows
    stats, old = read[1]['stats'], {SAME.get(t[0], t[0]): t for t in tiles}
    signed = lambda k, v: f'+{v}' if v[0].isdigit() and (k in ATTRIBUTES or old.get(k, ('', ''))[1].startswith('+')) else v
    new = [(k, signed(k, stats[k][0]), stats[k][1]) if k in stats else t for k, t in old.items() if k in stats or k not in GROWS]   # else the window does not show it
    new += [(k, signed(k, v), h) for k, (v, h) in stats.items() if k not in old and k != 'WEIGHT' and not k.startswith('SV ')]
    saves = '  ·  '.join(f'{k[3:].capitalize()} {v if v[0] in "+-" else "+" + v}' for k, (v, _) in stats.items() if k.startswith('SV '))
    at = next((n for n, r in enumerate(rows) if r[0] not in ('Slot', 'Weapon')), len(rows))
    rest = [r for r in rows if r[0] != 'Resists']
    return new, rest[:at] + ([('Resists', saves)] if saves else []) + rest[at:]


def numbers(item, rank, amp, reads=()):
    """AC, HP and Ratio at +rank, for the list."""
    tiles = {k: v for k, v, _ in best_panel(item, reads, rank, amp)[0]}
    return {k: float(tiles.get(k.upper(), 0)) for k in ('AC', 'HP', 'Ratio')}


def quests_of(item):
    """[(quest title, role, zone, level)]: what gives it first, then what takes it."""
    out = {}
    for q in rewards().get(item['key'], ()):
        out[q['name']] = ('Reward', 'Reward', q)
    for q, n in catalog.USES.get(item['key'], ()):
        out.setdefault(q['name'], ('Hand in' if n else 'Mentioned', catalog.use(n), q))
    for t in item['quests']:
        out.setdefault(t, ('Related', 'Related', catalog.BY_TITLE.get(t)))
    rows = [(ROLES.index(role), t, text, q['zone'] if q else '', (q['level'] or '') if q else '') for t, (role, text, q) in out.items()]
    return [r[1:] for r in sorted(rows, key=lambda r: (r[0], r[1].lower()))]


def looted(db):
    """{item key: {'name', 'times', 'last', 'src': {(mob, zone): times}}} from your log."""
    out = {}
    for name, src, zone, n, last in db.execute('SELECT l.item, l.src, v.base, COUNT(*), MAX(l.t) FROM loot l JOIN visits v ON v.id = l.visit '
                                               'GROUP BY l.item, l.src, v.base'):
        o = out.setdefault(item_key(name), {'name': split_plus(name)[0], 'times': 0, 'last': 0, 'src': {}})
        o['times'] += n
        o['last'] = max(o['last'], last)
        o['src'][src, zone] = o['src'].get((src, zone), 0) + n
    return out


def grounds(db):
    """{item key: {'name', 'spots': [(zone, a, b, times)]}} of what you saved with /say ground and /loc."""
    out = {}
    for said, zone, *at in db.execute('SELECT g.item, v.base, g.a, g.b, g.z FROM ground g JOIN visits v ON v.id = g.visit ORDER BY g.t'):
        for name in linked(said):
            o = out.setdefault(item_key(name), {'name': split_plus(name)[0], 'spots': []})
            s = next((s for s in o['spots'] if s[0] == zone and all(abs(x - y) < SPOT for x, y in zip(s[1], at))), None)
            if s:
                s[2] += 1
            else:
                o['spots'].append([zone, at, 1])
    return {k: {**o, 'spots': [(zone, at[0], at[1], n) for zone, at, n in o['spots']]} for k, o in out.items()}


def read_items(db):
    """{item key: [(+, amplified, time, facts)]} of the windows read by the item reader (itemread.py), lowest + first."""
    out, can = {}, upgradeable(db)
    for rank, amp, t, facts in db.execute('SELECT rank, amp, t, facts FROM item_reads ORDER BY rank, amp'):
        facts = json.loads(facts)
        if facts.get('fixed') and item_key(facts['name']) in can:
            facts['fixed'] = False
        out.setdefault(item_key(facts['name']), []).append((rank, amp, t, facts))
    return out


def upgradeable(db):
    """Keys of the items you read or looted with a +, or whose window said they can be upgraded. The window of an item you sell
    sometimes says it cannot be upgraded when it can, so one of these outweighs it."""
    return {item_key(name) for name, in db.execute('SELECT DISTINCT item FROM loot') if split_plus(name)[1]} | {
        item_key(name) for name, rank, facts in db.execute('SELECT name, rank, facts FROM item_reads') if rank or json.loads(facts).get('fixed') is False}


def read_lore(db):
    """{item key: (name, text)} of the Lore tabs read."""
    return {item_key(name): (name, text) for name, text in db.execute('SELECT name, text FROM item_lore')}


def _totals(tiles, rows):
    """{stat: number} of an item window's tiles and its Resists line."""
    out = {}
    saves = [s.rsplit(' ', 1) for s in dict(r[:2] for r in rows).get('Resists', '').split('  ·  ') if s]
    # 'Weight Reduction: 70% Capacity: 8 Size Capacity: LARGE' is one line of a container
    holds = [(k.strip().upper(), v, 0) for r in rows if r[0] in ('Weight Reduction', 'Capacity') for k, v in NUMBER.findall(f'{r[0]}: {r[1]}')]
    for k, v, h in holds + [(*t, 0)[:3] for t in tiles] + [('SV ' + k.upper(), v, 0) for k, v in saves]:
        try:
            out[SAME.get(k, k)] = float(v.strip('%')) + h
        except ValueError:   # not a number there either
            out[SAME.get(k, k)] = 0
    return out


def wiki_name(facts):
    """The wiki's name for an item whose window was read: it tells two of one name apart, 'Claw of the Savage Spirit (Claw 2)' is the one with these stats."""
    name, same = facts['name'], by_key().get(item_key(facts['name']), [])
    if len(same) < 2 or any(i['name'].lower() == name.lower() for i in same):
        return name
    off = lambda i: len(differences(_read(facts), {'wiki': wiki_stats(i['name'], facts['rank'], facts['amp']) or {}}))
    return min((i for i in same if item_key(i['name']) == item_key(name)), key=off, default={'name': name})['name']


def fixed(reads):
    """Did the item's window say it cannot be upgraded? reads = its rows of read_items(). Windows read before 0.10.0.8 do not say."""
    return any(facts.get('fixed') for *_, facts in reads) and not any(rank for rank, *_ in reads)


def _read(facts):
    return {k: float(v.strip('%')) + h for k, (v, h) in facts['stats'].items()}


def added(facts):
    """{kind: item} of the exaltations in the window that come from another item: their effect is not the item's own, and hides its own of that kind."""
    own, out = item_key(facts['name']), {}
    for kind, name in facts.get('exaltations', {}).items():
        k = item_key(name)   # a name nobody knows but nearly the item's is a misread one
        if k != own and (k in by_key() or difflib.SequenceMatcher(None, k, own).ratio() < .8):
            out[kind] = re.sub(r' *\(Exaltation\)$', '', name)
    return out


def wiki_stats(name, rank, amp=False):
    """{stat: number} on the wiki at that +; None if it has no such item."""
    same = by_key().get(item_key(name), [])
    item = next((i for i in same if i['name'].lower() == name.lower()), same[0] if len(same) == 1 else None)
    return _totals(*panel(item['stats'], rank, amp)[1:]) if item and item['stats'] else None


def site_stats(page, rank, amp=False):
    """The same on EQL Lookup, from the item's page (share.ask): it works out every + itself, and has corrections the wiki lacks."""
    if not page or not page['tiles'] and not page['rows']:
        return None
    plus = page['plus']
    if not plus:   # nothing you can upgrade
        return _totals(page['tiles'], page['rows'])
    n = rank + (amp and rank == TOP)
    return _totals([(k, *v) if isinstance(v, list) else (k, v) for k, v in zip(plus['labels'], plus['values'][n])], plus['rows'][n])


def site_panel(page, rank, amp=False):
    """panel() without the flags, from the item's page on EQL Lookup."""
    plus, rows = page['plus'], [(k, v) for k, v, *_ in page['rows']]
    if not plus or rank is None:
        return [(*t, 0)[:3] for t in page['tiles']], rows
    n = rank + (amp and rank == TOP)
    new = dict(plus['rows'][n])
    rows = [(k, new.get(k, v)) for k, v in rows]
    if new.get('Resists') and 'Resists' not in dict(rows):
        rows.insert(next((n for n, r in enumerate(rows) if r[0] not in ('Slot', 'Weapon')), len(rows)), ('Resists', new['Resists']))
    return [(k, *v) if isinstance(v, list) else (k, v, 0) for k, v in zip(plus['labels'], plus['values'][n])], rows


def differences(ours, others):
    """{'AC': 'AC 9 (wiki 7, EQL Lookup 8)'} = where one of the others {who: {stat: number}} has something else than ours."""
    out = {}
    for k in dict.fromkeys(k for stats in (ours, *others.values()) for k in stats):
        n = ours.get(k, 0)
        if k not in UNCHECKED and (wrong := [f'{who} {v:g}' for who, stats in others.items() if (v := stats.get(k, 0)) != n]):
            out[k] = f'{k} {n:g} ({", ".join(wrong)})'
    return out


def compare(facts):
    """What the wiki and EQL Lookup say about an item window that was read -> (do they all agree, a line about it).
    From +1 on the window is right: both only work it out by a formula. What still counts as wrong: a stat only one side has, and a number
    outside of what the formula gives from this + to the next, for then their number at +0 is wrong, or the window was misread.
    facts['site'] = its site_stats(), missing if the site did not answer."""
    ours, name, more = _read(facts), wiki_name(facts), added(facts)
    found = {'wiki': wiki_stats(name, facts['rank'], facts['amp']), **({'EQL Lookup': facts['site']} if 'site' in facts else {})}
    having = {who: stats for who, stats in found.items() if stats is not None}
    wrong = {who: differences(ours, {who: stats}) for who, stats in having.items()}
    off = differences(ours, having)
    after = wiki_stats(name, facts['rank'] + 1, facts['amp']) or {}
    near = lambda k, s: bool(s.get(k)) == bool(ours.get(k)) and min(s[k], after.get(k, s[k])) <= ours[k] <= max(s[k], after.get(k, s[k]))
    formula = [k for k in off if facts['rank'] and (k == 'SV VOID' or all(near(k, s) for s in having.values()))]
    the = lambda names, last=' and ': last.join('the wiki' if n == 'wiki' else n for n in names)
    same, lacking = the(w for w in wrong if not wrong[w]), the((w for w in found if w not in having), ' or ')
    said = ['Cannot be upgraded' if facts.get('fixed') else '', ', '.join(off[k] for k in off if k not in formula), 'From the game: ' + ', '.join(off[k] for k in formula) if formula else ''] + [f'Same as {same}' if same else '', f'No stats on {lacking}' if lacking else '',
                                                     '' if 'site' in facts else 'EQL Lookup not checked yet',
                                                     'Added: ' + ', '.join(f'{k} from {v}' for k, v in more.items()) if more else '']
    # an Amplification is always the item's own: another name there means one of the two was misread
    return not lacking and len(formula) == len(off) and 'Amplification' not in more, '  ·  '.join(filter(None, said))


def is_new(facts):
    """Did the window show stats that the wiki or EQL Lookup have otherwise, or not at all?"""
    name = wiki_name(facts)
    wiki, site = wiki_stats(name, facts['rank'], facts['amp']), facts.get('site')
    return wiki is None and not site or any(differences(_read(facts), {'': stats}) for stats in (wiki, site) if stats is not None)


def looked_up(name, rank, page, read=None):
    """The line about an item's stats for /say lookup. page = its page on EQL Lookup or None; read = facts of its window at that +, if you read it."""
    if read:
        return 'Your item window: ' + compare({**read, 'site': site_stats(page, rank, read['amp'])})[1]
    wiki, site = wiki_stats(name, rank), site_stats(page, rank)
    if wiki is None or site is None:
        return 'Stats: ' + ('neither the wiki nor EQL Lookup has them' if wiki == site else f'only on {"EQL Lookup" if wiki is None else "the wiki"}')
    return 'Stats on EQL Lookup' + (f', worked out for +{rank}' if rank else '') + ': ' + (', '.join(differences(site, {'wiki': wiki}).values()) or 'same as the wiki')


def fold(rows, n):
    """The first n rows; the others under a closed row."""
    return rows if len(rows) <= n + 1 else rows[:n] + [(f'{len(rows) - n} more', '', '', '', None, rows[n:])]


def sections(own, ground=None, reads=(), lore=None):
    """[(heading, [(text, detail, level, chance, action, [child rows])])]; action = ('way', command) or None: what your own game knows of an item."""
    way = lambda at: at and ('way', f'/way {at[0]}, {at[1]}')
    out = []
    if ground:
        out.append(('On the ground  ·  saved by you', fold([(zone, f'{n}×' if n > 1 else '', '', '', way((round(a), round(b))), [])
                                                           for zone, a, b, n in ground['spots']], 10)))
    if lore:
        out.append(('Lore', [(t, '', '', '', None, []) for t in lore[1].split('\n')]))
    if reads:
        rows = []
        for rank, amp, t, facts in reads:
            kids = [(k.capitalize() if len(k) > 3 and k[:3] != 'SV ' else k, v + (f' +{h}' if h else '')) for k, (v, h) in facts['stats'].items()]
            more = added(facts)
            kids += [(f'{k} effect', v + (f'  ·  added, from {more[x]}' if (x := 'Proc' if k == 'Combat' else k) in more else '')) for k, v in facts['effects'].items()] + [(f'{k} Exaltation', v) for k, v in facts['exaltations'].items()]
            kids += [('Holds up to', facts['holds'])] if facts.get('holds') else []
            kids += [(k.capitalize(), facts[k]) for k in ('skill', 'size', 'slots', 'class', 'race', 'flags') if facts[k]]
            rows.append((f'{"Cannot be upgraded" if facts.get("fixed") else f"+{rank}"}{", amplified" if amp else ""}  ·  {datetime.fromtimestamp(t).strftime("%b %d")}', compare(facts)[1], '', '', None, [(k, v, '', '', None, []) for k, v in kids]))
        out.append(('Read from the item window', rows))
    if own:
        rows = sorted(own['src'].items(), key=lambda r: (-r[1], r[0]))
        when = datetime.fromtimestamp(own['last']).strftime('%b %d')
        out.append((f'Looted by you  ·  {own["times"]}×, last {when}', fold([
            (src or 'Unknown', f'{zone}  ·  {n}×', '', '', None, []) for (src, zone), n in rows], 6)))
    return out


def put(w, **options):
    """Configure only what differs: an unchanged label is not drawn again."""
    if new := {k: v for k, v in options.items() if str(w.cget(k)) != str(v)}:
        w.config(**new)


class PlusSlider:
    """0 to TOP: a round handle on a line with numbered stops. Drag it, click a number or use the mouse wheel."""
    PAD, STEP = 14, 27

    def __init__(self, parent, var, on_change):
        self.var, self.on_change = var, on_change
        self.c = c = tk.Canvas(parent, width=2 * self.PAD + TOP * self.STEP, height=40, bg=ttk.Style().lookup('.', 'background') or '#1b1d23',
                               highlightthickness=0, cursor='hand2')
        c.create_line(self.PAD, 13, self.PAD + TOP * self.STEP, 13, fill='#3a4152', width=6, capstyle='round')
        self.done = c.create_line(self.PAD, 13, self.PAD, 13, fill=catalog.ACCENT, width=6, capstyle='round')
        self.marks = []
        for n in range(TOP + 1):
            x = self.PAD + n * self.STEP
            c.create_oval(x - 2, 11, x + 2, 15, fill='#8a909c', outline='')
            self.marks.append(c.create_text(x, 32, text=str(n), fill='#8a909c', font=('Segoe UI', 9)))
        self.knob = c.create_oval(0, 0, 0, 0, fill='#ffffff', outline=catalog.ACCENT, width=3)
        for event in ('<Button-1>', '<B1-Motion>'):
            c.bind(event, lambda e: self.set(round((e.x - self.PAD) / self.STEP)))
        c.bind('<MouseWheel>', lambda e: self.set(self.var.get() + (1 if e.delta > 0 else -1)))
        self.set(0, tell=False)

    def set(self, n, tell=True):
        n = min(TOP, max(0, n))
        changed = n != self.var.get()
        self.var.set(n)
        x = self.PAD + n * self.STEP
        self.c.coords(self.done, self.PAD, 13, x, 13)
        self.c.coords(self.knob, x - 9, 4, x + 9, 22)
        for i, mark in enumerate(self.marks):
            self.c.itemconfig(mark, fill=catalog.ACCENT if i == n else '#8a909c')
        if tell and changed:
            self.on_change()


class ItemTab:
    def __init__(self, parent, make_tree, lock, copy):
        """copy(command, button) puts it on the clipboard."""
        self.lock, self.copy = lock, copy
        self.ask = lambda name: None   # its page on EQL Lookup or None, OSError or ValueError if that does not answer; slow. Set by the app
        self.page, self.came, self._asking = None, queue.Queue(), None   # page: a dict, None = not there yet, False = none, '' = no answer
        self.icon = lambda name, size=18: ''   # set by the app once the game's folder is known
        self.classes, self.counts, self.where, self.names, self.own, self.ground, self.reads, self.lore = [], {}, {}, {}, {}, {}, {}, {}
        self.best, self.mine = {}, {}   # item key -> (your +, amplified?); item name -> its numbers at that +
        self.stamp = self.shown = self._later = None
        self.pool, self.actions = [], {}
        self.order, self.reverse = 'name', False
        self.frame = f = ttk.Frame(parent, padding=(12, 8))
        bar = ttk.Frame(f)
        bar.pack(fill='x', pady=(0, 8))
        ttk.Label(bar, text='Search').pack(side='left', padx=(0, 6))
        self.text, self.show_var = tk.StringVar(), tk.StringVar(value=ALL)
        self.slot, self.cls = tk.StringVar(value=ANY_SLOT), tk.StringVar(value=ANY_CLASS)
        ttk.Entry(bar, textvariable=self.text, width=30).pack(side='left')
        for var, values, w in ((self.show_var, [ALL, HELD, LOOTED, GROUND, READ, NEW], 14), (self.slot, [ANY_SLOT, *(s.capitalize() for s in SLOTS)], 12),
                               (self.cls, [ANY_CLASS, MY_CLASSES, *sorted(CLASSES.values())], 14)):
            box = ttk.Combobox(bar, textvariable=var, values=values, width=w, state='readonly')
            box.pack(side='left', padx=(8, 0))
            box.bind('<<ComboboxSelected>>', lambda e: (e.widget.selection_clear(), self.fill()))
        ttk.Button(bar, text='All items on EQL Lookup', command=lambda: catalog.open_list('items')).pack(side='left', padx=(10, 0))
        self.count = ttk.Label(bar, style='Status.TLabel')
        self.count.pack(side='right')
        self.text.trace_add('write', lambda *_: self._typed())

        pair = ttk.PanedWindow(f, orient='horizontal')
        pair.pack(fill='both', expand=True)
        fr, self.list = make_tree(pair, ('AC', 'HP', 'Ratio', 'Held', 'Slot'), (45, 45, 50, 45, 120), ('Item', 250))
        pair.add(fr, weight=2)
        for col, key in (('#0', 'name'), ('Slot', 'slot'), ('AC', 'AC'), ('HP', 'HP'), ('Ratio', 'Ratio'), ('Held', 'held')):
            self.list.heading(col, command=lambda key=key: self.sort(key))
        self.list.tag_configure('held', foreground=catalog.GOOD)
        self.list.bind('<<TreeviewSelect>>', lambda e: self.show())
        right = ttk.Frame(pair, padding=(16, 0, 0, 0))
        pair.add(right, weight=3)
        head = ttk.Frame(right)
        head.pack(fill='x')
        self.pic = ttk.Label(head)
        self.pic.pack(side='left', padx=(0, 10))
        names = ttk.Frame(head)
        names.pack(side='left', fill='x', expand=True)
        self.title = ttk.Label(names, style='Title.TLabel', text='Pick an item')
        self.title.pack(anchor='w')
        self.sub = ttk.Label(names, style='Status.TLabel')
        self.sub.pack(anchor='w')
        self.site = ttk.Button(head, text='Open on EQL Lookup', command=self.open_site, state='disabled')
        self.site.pack(side='right', anchor='n')
        self.up = ttk.Frame(right)   # the + to show the stats at
        self.rank, self.amp = tk.IntVar(), tk.BooleanVar()
        row = ttk.Frame(self.up)
        row.pack(fill='x', pady=(0, 4))
        ttk.Label(row, style='Section.TLabel', text='UPGRADE LEVEL  ·  drag the slider to see the stats at another +').pack(side='left')
        self.up_note = ttk.Label(row, foreground=catalog.GOOD)
        self.up_note.pack(side='left', padx=(16, 0))
        row = ttk.Frame(self.up)
        row.pack(fill='x')
        self.up_text = ttk.Label(row, width=4, style='Title.TLabel')
        self.up_text.pack(side='left')
        self.slider = PlusSlider(row, self.rank, self.draw_stats)
        for text, step in (('\u2212', -1), ('+', 1)):
            b = ttk.Button(row, text=text, width=2, takefocus=False, command=lambda step=step: self.slider.set(self.rank.get() + step))
            b.pack(side='left', padx=(0, 6) if step < 0 else (6, 0))
            if step < 0:
                self.slider.c.pack(side='left')
        self.amp_box = ttk.Checkbutton(row, text='Amplified (+11 only)', variable=self.amp, command=self.draw_stats)
        self.amp_box.pack(side='left', padx=(16, 0))
        self.note = ttk.Label(right, style='Status.TLabel')
        self.note.pack(anchor='w', pady=(8, 0))
        self.tile_pool, self.fact_pool = [], []   # widgets kept and reused, so the numbers change without flashing
        self.tiles = ttk.Frame(right)
        self.tiles.pack(fill='x', pady=(10, 0))
        self.tiles.columnconfigure(tuple(range(7)), minsize=104)   # so boxes stay put when a number gets longer
        self.facts = ttk.Frame(right)
        self.facts.pack(fill='x', pady=(8, 10))
        self.facts.columnconfigure(1, weight=1)
        act = ttk.Frame(right)
        act.pack(fill='x', pady=(0, 6))
        self.act = ttk.Button(act, style='Cell.TButton', takefocus=False, command=self.do)
        self.hint = ttk.Label(act, style='Status.TLabel')
        self.hint.pack(side='left')
        fr, self.src = make_tree(right, ('Details',), (370,), ('What your own game says', 300))
        self.src.configure(style='Roomy.Treeview')
        fr.pack(fill='both', expand=True)
        self.src.bind('<<TreeviewSelect>>', lambda e: self.picked())
        self.src.bind('<Double-1>', lambda e: self.src.identify_row(e.y) and self.do())
        self.frame.bind('<Configure>', lambda e: self._wrap())

    # ---- data in ----
    def update(self, db, stamp, bag_stamp, counts, names, where, best, classes):
        """Called every tick; redraws when your bags or loot changed and the tab is on screen."""
        stamp = (db, stamp, bag_stamp, tuple(classes))
        if not self.frame.winfo_viewable() or stamp == self.stamp:
            return
        self.stamp, self.counts, self.names, self.where, self.classes, self.best = stamp, counts, names, where, list(classes), best
        if db is not None:
            with self.lock:
                self.own, self.ground, self.reads, self.lore = looted(db), grounds(db), read_items(db), read_lore(db)
        known = by_key()
        mine = {k: r[0] for k, r in self.lore.items()} | {k: r[0][3]['name'] for k, r in self.reads.items()} | {k: o['name'] for k, o in (self.ground | self.own).items()} | names
        self.pool = sorted((i for k, n in mine.items() for i in known.get(k) or [parse(blank(n))]), key=lambda i: i['name'].lower())
        self.by_name = {i['name']: i for i in self.pool}
        self.mine = {i['name']: numbers(i, *best[i['key']], self.reads.get(i['key'], ())) for i in self.pool if i['key'] in best and i['slots']}
        self.fill()
        self.show(True)

    def _typed(self):
        if self._later:
            self.frame.after_cancel(self._later)
        self._later = self.frame.after(200, self.fill)

    def sort(self, key):
        self.reverse = not self.reverse if key == self.order else key in ('AC', 'HP', 'Ratio', 'held')   # numbers: best first
        self.order = key
        self.fill()

    def fill(self):
        self._later = None
        if not self.pool:
            return
        cls, slot = self.cls.get(), self.slot.get()
        found = search(self.pool, self.text.get(), self.classes if cls == MY_CLASSES else () if cls == ANY_CLASS else [cls],
                       None if slot == ANY_SLOT else slot.upper(),
                       {HELD: self.counts, LOOTED: self.own, GROUND: self.ground, READ: self.reads | self.lore,
                        NEW: {k for k, rows in self.reads.items() if any(is_new(r[3]) for r in rows)} if self.show_var.get() == NEW else ()}.get(self.show_var.get()))
        num = lambda i: self.mine.get(i['name'], i['num'])   # what you hold counts at its own +
        if self.order != 'name' or self.reverse:
            found.sort(key={'name': lambda i: i['name'].lower(), 'slot': lambda i: i['slots'], 'held': lambda i: self.counts.get(i['key'], 0)}.get(
                self.order, lambda i: num(i).get(self.order, 0)), reverse=self.reverse)
        n = lambda i, k: f'{num(i)[k]:g}' if num(i).get(k) else ''
        plus = lambda i: f' +{self.best[i["key"]][0]}' if i['name'] in self.mine else ''
        catalog.fill(self.list, [(i['name'], '', i['name'] + plus(i), (n(i, 'AC'), n(i, 'HP'), f'{num(i)["Ratio"]:.2f}' if num(i)['Ratio'] else '',
                                  self.counts.get(i['key'], ''), ' '.join(s.capitalize() for s in i['slots'])), 'item')
                                 for i in found[:LIMIT]], self.icon)
        for i in found[:LIMIT]:
            if i['key'] in self.counts:
                self.list.item(i['name'], tags=('item', 'held'))
        self.count.config(text=f'{len(found):,} item{"s" * (len(found) != 1)}' + (f', first {LIMIT} shown: search or filter to narrow it' if len(found) > LIMIT else ''))
        if found and not self.list.selection():
            self.list.selection_set(found[0]['name'])

    def open(self, name):
        """Show one of your items, whatever the filters were. False if it is not one of them."""
        self.frame.update_idletasks()
        find = lambda test: next((i for i in self.pool if test(i)), None)
        item = find(lambda i: i['name'].lower() == name.lower()) or find(lambda i: i['key'] == item_key(name))
        if not item:
            return False
        for var, v in ((self.show_var, ALL), (self.slot, ANY_SLOT), (self.cls, ANY_CLASS), (self.text, item['name'])):
            var.set(v)
        if self._later:
            self.frame.after_cancel(self._later)
        self.list.selection_set(())
        self.fill()
        if self.list.exists(item['name']):
            self.list.selection_set(item['name'])
            self.list.see(item['name'])
        return True

    # ---- one item ----
    def _wrap(self):
        w = max(200, self.facts.winfo_width() - 110)
        for _, x in self.fact_pool:
            put(x, wraplength=w)

    def show(self, again=False):
        """The item picked in the list; again = its own data may have changed."""
        name = next(iter(self.list.selection()), None)
        if name is None or name == self.shown and not again:
            return
        fresh, self.shown = name != self.shown, name
        item = self.by_name[name]
        held, best = self.counts.get(item['key']), self.best.get(item['key'])
        self.pic.config(image=self.icon(name, 40))
        self.title.config(text=name + (f' +{best[0]}' if best and best[0] else ''))
        self.sub.config(text='  ·  '.join(filter(None, (f'You hold {held}: {where_text(self.where.get(item["key"]))}' if held else '', 'Amplified' if best and best[1] else '',
                                                        'Cannot be upgraded' if fixed(self.reads.get(item['key'], ())) else ''))))
        self.site.config(state='normal')
        if fresh:
            self.slider.set(best[0] if best else 0, tell=False)
            self.amp.set(bool(best and best[1]))
            self.page = None
            if self._asking:
                self.frame.after_cancel(self._asking)
            self._asking = self.frame.after(250, self._fetch, name)   # not for every item you scroll past
        self.draw_stats()
        self.draw_sources(item, fresh)

    def _fetch(self, name):
        def work():
            try:
                page = self.ask(name) or False
            except (OSError, ValueError) as e:
                log.warning('EQL Lookup did not answer about %s: %s', name, e)
                page = ''
            self.came.put((name, page))
        threading.Thread(target=work, daemon=True).start()
        self._asking = self.frame.after(50, self._arrived)

    def _arrived(self):
        while not self.came.empty():
            name, page = self.came.get()
            if name == self.shown:
                self.page, self._asking = page, None
                return self.draw_stats()
        self._asking = self.frame.after(50, self._arrived)

    def draw_stats(self):
        """The numbers of the item shown, at the + of the slider: EQL Lookup's, or the app's own list without them."""
        item, page = self.by_name.get(self.shown), self.page
        if not item:
            return
        reads, tiles, rows, note = self.reads.get(item['key'], ()), [], [], ''
        can = (bool(page['plus']) if page else bool(item['slots'])) and not fixed(reads)
        rank, amp = self.rank.get() if can else None, self.amp.get()
        read = read_at(item, reads, rank, amp)
        if (up := can and page is not None) != bool(self.up.winfo_manager()):   # only when it changes, so it does not flash while you drag
            self.up.pack(fill='x', pady=(10, 0), before=self.tiles) if up else self.up.pack_forget()
        if page is None:
            note = 'Getting its stats from EQL Lookup…'
        else:
            tiles, rows = best_panel(item, reads, rank, amp, site_panel(page, rank, amp) if page else None)
            tiles, rows = list(tiles), list(rows)
            if value := page['value'] if page else item['value']:
                rows.append(('Sells for', value))
            note = '' if page else 'EQL Lookup did not answer: these numbers are the app\'s own.' if page == '' else 'EQL Lookup has no page for it.'
        put(self.note, text=note)
        self.up_text.config(text=f'+{rank or 0}')
        self.amp_box.state(['!disabled' if rank == TOP else 'disabled'])
        yours = self.best.get(item['key'])
        put(self.up_note, text='  ·  '.join(filter(None, (f'Yours is +{yours[0]}' + (', amplified' if yours[1] else '') if yours else '',
                                                          f'read in the game {datetime.fromtimestamp(read[0]):%b %d}' if read else 'worked out by a formula' if rank else ''))))
        for n, (label, value, heroic) in enumerate(tiles):
            if n == len(self.tile_pool):
                box = ttk.Frame(self.tiles, style='Tile.TFrame', padding=(10, 5))
                box.grid(row=n // 7, column=n % 7, sticky='nsew', padx=(0, 6), pady=(0, 6))
                name, number, gold = (ttk.Label(box, style=f'Tile{x}.TLabel') for x in ('Label', 'Value', 'Value'))
                name.pack(anchor='w')
                number.pack(side='left')
                gold.config(foreground=catalog.ACCENT)
                gold.pack(side='left')
                self.tile_pool.append((box, name, number, gold))
            box, name, number, gold = self.tile_pool[n]
            for w, text in ((name, label), (number, value), (gold, f' +{heroic}' if heroic else '')):
                put(w, text=text)
            box.grid()
        for n, (label, value) in enumerate(rows):
            color = catalog.GOOD if label == 'You hold' else catalog.ACCENT if label in ('Effect', 'Focus Effect', 'Click Effect') or (
                label == 'Class' and self.classes and usable(item, self.classes)) else '#d7dae0'
            if n == len(self.fact_pool):
                name, text = ttk.Label(self.facts, style='Status.TLabel'), ttk.Label(self.facts, justify='left')
                name.grid(row=n, column=0, sticky='nw', padx=(0, 18), pady=2)
                text.grid(row=n, column=1, sticky='w', pady=2)
                self.fact_pool.append((name, text))
            name, text = self.fact_pool[n]
            put(name, text=label)
            put(text, text=value, foreground=color)
            name.grid()
            text.grid()
        for used, pool, frame in ((tiles, self.tile_pool, self.tiles), (rows, self.fact_pool, self.facts)):
            for x in pool[len(used):]:
                for w in x[:1] if pool is self.tile_pool else x:
                    w.grid_remove()
            if not used:   # a frame keeps its height when its last child goes
                frame.config(height=1)
        self._wrap()

    def draw_sources(self, item, fresh):
        top = 0 if fresh else self.src.yview()[0]
        self.src.delete(*self.src.get_children())
        self.actions = {}

        def add(parent, row, opened):
            text, detail, _, _, action, kids = row
            iid = self.src.insert(parent, 'end', text=text, values=(action[1] if action and action[0] == 'way' and not detail else
                                  f'{detail}   {action[1]}' if action and action[0] == 'way' else detail,), open=opened,
                                  tags=('visit',) if kids else ())
            if action:
                self.actions[iid] = action
            for k in kids:
                add(iid, k, False)
        found = sections(self.own.get(item['key']), self.ground.get(item['key']), self.reads.get(item['key'], ()), self.lore.get(item['key']))
        for head, rows in found:
            top_row = self.src.insert('', 'end', text=head, open=True, tags=('session',))
            for r in rows:
                add(top_row, r, bool(r[5]) and not r[0].endswith(' more'))
        if not found:
            self.src.insert('', 'end', text='You hold it, but your log does not say where it came from', tags=('target',))
        self.src.yview_moveto(top)
        self.picked()

    def picked(self):
        way = self.actions.get(next(iter(self.src.selection()), None))
        self.act.pack_forget()
        if way:
            self.act.config(text=f'Copy {way[1]}')
            self.act.pack(side='left', padx=(0, 10), before=self.hint)
        self.hint.config(text='or double-click the row' if way else 'Drops, quests and recipes are on its EQL Lookup page.')

    def do(self):
        if way := self.actions.get(next(iter(self.src.selection()), None)):
            self.copy(way[1], self.act)

    def open_site(self):
        if self.shown:   # at the + of the slider
            open_page('item', self.shown, plus=(self.rank.get(), self.amp.get()))


if __name__ == '__main__':
    import sqlite3
    flags, tiles, rows = panel(['MAGIC ITEM, No Trade', 'Slot: PRIMARY SECONDARY', 'Skill: 1H Slashing Atk Delay: 20', 'DMG: 10 AC: 5', 'STR: +5 HP: +50',
                                'SV FIRE: +5 SV COLD: -5', 'Effect: Haste (Combat, Casting Time: Instant) at Level 20', 'WT: 9.5 Size: LARGE', 'Class: PAL SHD', 'Race: ALL'])
    assert flags == 'MAGIC ITEM, No Trade' and [t[:2] for t in tiles] == [('DAMAGE', '10'), ('DELAY', '20'), ('RATIO', '0.50'), ('DAMAGE BONUS', '12'), ('AC', '5'),
                                                                        ('STR', '+5'), ('HP', '+50')], tiles
    assert rows == [('Slot', 'PRIMARY SECONDARY'), ('Weapon', '1H Slashing'), ('Resists', 'Fire +5  ·  Cold -5'),
                    ('Effect', 'Haste (Combat, Casting Time: Instant) at Level 20'), ('Class', 'PAL SHD'), ('Race', 'ALL'), ('Size', 'Weight 9.5 · Large')], rows
    assert panel(['Size: TINY WT: 0.1 Range: 50']) == ('', [('RANGE', '50', 0)], [('Size', 'Weight 0.1 · Tiny')])
    # two +11 weapons as the game shows them, without and with the Amplification slot filled
    def window(name, amp):
        _, tiles, rows = panel(by_key()[name][0]['stats'], 11, amp)
        got = {k: (v, h) if h else v for k, v, h in tiles} | {k: v for k, v in rows}
        return got, dict(x.rsplit(' ', 1) for x in got['Resists'].split('  ·  '))
    for amp, damage, ratio, bonus, hp, mana, half, magic, fire, disease, void in ((False, '84', '1.87', '57', '+126', '+84', 0, '+31', '+21', '+16', '+11'),
                                                                                (True, '92', '2.04', '62', '+138', '+92', 3, '+34', '+23', '+17', '+13')):
        got, saves = window("innoruuk's curse", amp)
        assert [got[k] for k in ('DAMAGE', 'RATIO', 'DAMAGE BONUS', 'HP', 'MANA', 'ACCURACY')] == [damage, ratio, bonus, hp, mana, '+27.5%'], got
        assert got['STR'] == (('+42', 4) if amp else '+42') and got['DEX'] == (('+31', half) if amp else '+31') and got['Size'] == 'Weight 0.1 · Small', got
        assert saves == {'Fire': fire, 'Disease': disease, 'Cold': fire, 'Magic': magic, 'Poison': disease, 'Void': void}, saves
        got, saves = window("blood's unity", amp)
        assert [got[k] for k in ('DAMAGE', 'DAMAGE BONUS', 'CHA')] == (['25', '12', ('+31', 3)] if amp else ['23', '12', '+31']) and saves['Cold'] == magic, got
        # ponytail: the game says 41 and 43; the wiki has Void 25 at +0, which +1 per rank does not reach. Few items list Void.
        assert saves['Void'] == ('+38' if amp else '+36')
    assert grow('STR', '-12', 5) == ('-6', 0) and grow('HASTE', '+36%', 5) == ('+41%', 0) and grow('AC', '25', 6) == ('40', 0) and grow('CHARGES', '5', 9) == ('5', 0)
    assert weight('9.5', 5) == '5.3' and weight('9.5', 0) == '9.5' and weight('?', 3) == '?'
    page = {'tiles': [['AC', '5']], 'rows': [['Slot', 'HEAD'], ['Effect', 'Haste', 'haste', 1], ['Size', 'Weight 2']], 'value': '', 'plus': {
        'labels': ['AC', 'STR'], 'values': [['5', '+1']] * 12 + [['20', ['+9', 3]]], 'rows': [[['Size', 'Weight 2']]] * 12 + [[['Size', 'Weight 0.1'], ['Resists', 'Void +1']]]}}
    assert site_panel(page, 11, True) == ([('AC', '20', 0), ('STR', '+9', 3)], [('Slot', 'HEAD'), ('Resists', 'Void +1'), ('Effect', 'Haste'), ('Size', 'Weight 0.1')])
    assert site_panel(page, 11)[0][0][1] == '5' and site_panel({**page, 'plus': None}, 3) == ([('AC', '5', 0)], [('Slot', 'HEAD'), ('Effect', 'Haste'), ('Size', 'Weight 2')])
    pool = items()
    labels = lambda rank: [t[0] for t in panel(by_key()['ghoulbane'][0]['stats'], rank)[1]]
    assert labels(0) == labels(11) and 'ACCURACY' not in labels(None)   # boxes do not come and go while you drag
    for r, a in ((0, False), (7, False), (11, True)):
        for i in pool:
            panel(i['stats'], r, a)
    assert len(pool) > 10000 and not any(len(v) > 60 for i in pool for _, v, _ in panel(i['stats'])[1])
    g = by_key()['ghoulbane'][0]
    assert g['slots'] == ['PRIMARY'] and g['classes'] == ['PAL'] and usable(g, ['Paladin']) and not usable(g, ['Monk']) and usable(g, [])
    assert abs(g['num']['Ratio'] - 15 / 34) < .001 and g in search(pool, 'upper guk', ['Paladin'], 'PRIMARY') and g not in search(pool, slot='HEAD')
    assert search(pool, 'cloak of flames')[0]['name'] == 'Cloak of Flames' and [i['key'] for i in search(pool, keys={'ghoulbane'})] == ['ghoulbane']
    assert ('Gauntlets of Dragon Slaying' in {r for q in rewards()['gauntlets of dragon slaying'] for r in q['reward']})
    assert quests_of(by_key()["yelinak's head"][0])[0][1] == 'Hand in'
    db = sqlite3.connect(':memory:')
    db.executescript("CREATE TABLE visits (id, base); CREATE TABLE loot (visit, t, item, src, qty); INSERT INTO visits VALUES (1, 'Guk');"
                     "INSERT INTO loot VALUES (1, 5, 'Ghoulbane +2', 'a frog', 1), (1, 9, 'Ghoulbane', 'a frog', 1), (1, 7, 'Odd Thing', 'Chest', 1);")
    own = looted(db)
    assert own['ghoulbane'] == {'name': 'Ghoulbane', 'times': 2, 'last': 9, 'src': {('a frog', 'Guk'): 2}} and own['odd thing']['name'] == 'Odd Thing'
    db.executescript("CREATE TABLE ground (visit, t, item, a, b, z); INSERT INTO ground VALUES (1, 1, 'Ghoulbane +1 Left Goblin Ear', 143.9, -513.7, 27), "
                     "(1, 2, 'ghoulbane', 140, -510, 27), (1, 3, 'ghoulbane', 140, -510, 90), (1, 4, 'Zqx', 1, 2, 3);")
    lie = grounds(db)
    assert known('Left Goblin Ear +1') and known('ghoulbane') and not known('zqx')
    assert set(lie) == {'ghoulbane', 'left goblin ear', 'zqx'} and lie['ghoulbane']['spots'] == [('Guk', 143.9, -513.7, 2), ('Guk', 140, -510, 1)], lie
    assert sections(None, lie['ghoulbane'])[0][1][0] == ('Guk', '2×', '', '', ('way', '/way 144, -514'), [])
    s = {h.split('  ')[0]: r for h, r in sections(own['ghoulbane'])}
    assert list(s) == ['Looted by you'] and s['Looted by you'][0][1] == 'Guk  ·  2×', s
    assert sections(None) == [] and len(fold([0] * 7, 6)) == 7 == len(fold([0] * 90, 6)) and fold([0] * 9, 6)[6][0] == '3 more'
    assert by_key()['bone chips'][0]['name'] == 'Bone Chips' and [i['name'] for i in by_key()["bone chips (golin's)"]] == ["Bone Chips (Golin's)"]
    assert search(pool, 'ghoulbane')[0] is g and len(by_key()['words of collection']) == 3
    print('ok')
