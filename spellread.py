"""Spells for the item reader: a spell's window -> what it says, checked and compared with EQL Lookup.
The name of the caster, which a buff's window has, is never kept."""
import difflib
import json
import logging
import re
import time
from tkinter import ttk

from PIL import Image, ImageChops

import lookup
from epic import CLASSES
from itemread import INK, LOOKS, SIZES, Unreadable, lines, name_of, recognize
from overlay import ACCENT, DIM

log = logging.getLogger('eqparser.spellread')
# the lines of the window as eqgame.exe writes them; the longer name first, 'Cast' is how 'Cast as Level' begins
NUMBERS = ('Cast as Level', 'Min Range', 'Recovery', 'Level', 'Mana', 'Endurance', 'Cast', 'Timer', 'Reuse', 'Range', 'Radius')
# the game's word for a target -> the one on EQL Lookup, where that is another
TARGETS = {'pet': 'your pet', 'targeted ae': 'area around the target'}
TEXTS = ('Required reagent(s)', 'Required item(s)', 'Spell Line', 'Skill', 'Resist', 'Target', 'Reflectable')
ROMAN = ('', 'I', 'II', 'III', 'IV', 'V', 'VI', 'VII', 'VIII', 'IX', 'X', 'XI')
TITLE = re.compile(r'\W*(spell|discipline)\W+(?!line\b)(?=\w)', re.I)
VALUE = re.compile(r'(-?\d+(?:\.\d+)?)(?: ?sec)?(?: ?\((-?\d+(?:\.\d+)?)(?: ?sec)?\))?\W*$')


# ---- where it is ----
def find(reads, width, height):
    """(left, top, right, bottom, bottom of its text, top of its Duration line) of the spell window in the picture, or None."""
    for rows in map(lines, reads):
        hits = []
        for i, row in enumerate(rows):
            for n, w in enumerate(row):
                if TITLE.match(' '.join(x[4] for x in row[n:n + 2]) + ' ') and (d := next((
                        x for r in rows[i + 1:i + 5] for x in r if x[4].startswith('Dura') and abs(x[0] - w[0]) < 6), None)):
                    hits.append((i, w, d))
        if len(hits) > 1:
            raise Unreadable('Two spell windows in the frame: leave only one')
        if hits:
            i, w, d = hits[0]
            left, top = max(0, int(w[0]) - 6), max(0, int(w[1]) - 32)
            bar = [x for r in rows[:i] for x in r if w[1] - 32 < x[1] < w[1] - 10 and x[0] > left]   # its name once more, in the middle of the title bar
            right = max(left + 300, int(min(x[0] for x in bar) + max(x[0] + x[2] for x in bar)) - left + 10) if bar else left + 620
            ends = [x[1] + x[3] for r in rows[i:] for x in r if left <= x[0] < right and re.match(r'(Wears|Range|On|Tier|upgraded)', x[4])]
            return left, top, min(width, right), height, int(max(ends, default=d[1] + 100)) + 6, int(d[1])
    return None


def no_colons(im, top):
    """The picture with the colons after the first taken out of the line at top: '1:12:00' is left out by the text recognition, '11200' is not."""
    top, bottom = max(0, top - 1), min(im.height, top + 12)   # not the line above
    line = im.crop((0, top, im.width, bottom))
    r, g, b = line.split()
    ink = ImageChops.lighter(ImageChops.lighter(r, g), b).point(lambda v: 255 * (v > INK))
    out, x, at, first = Image.new('RGB', line.size, (12, 12, 12)), 0, 0, True
    while x < line.width:
        end = x
        while end < line.width and ink.crop((end, 0, end + 1, ink.height)).getbbox():
            end += 1
        if end == x:
            x, at = x + 1, at + 1
            continue
        box = ink.crop((x, 0, end, ink.height)).getbbox()
        high = ''.join(' x'[ink.crop((x, y, end, y + 1)).getbbox() is not None] for y in range(box[1], box[3])).split()
        if end - x <= 3 and len(high) == 2 and max(map(len, high)) <= 3:   # two dots
            if not first:
                x = end + 1
                continue
            first = False
        out.paste(line.crop((x, 0, end, line.height)), (at, 0))
        x, at = end, at + end - x
    im = im.copy()
    im.paste(out, (0, top))
    return im


# ---- words -> facts ----
def roman(text):
    """'Spirit Ill' -> 'Spirit III'."""
    return re.sub(r'(?<=\s)(?=\S*[IVX])[IVXl1|]+(?=\W*$)', lambda m: re.sub(r'[l1|]', 'I', m[0]), text)


def seconds(digits):
    """'11200' -> 4320: the colons of 1:12:00 were taken out."""
    digits = re.sub(r'\D', '', digits.translate(LOOKS)).zfill(6)
    h, m, s = int(digits[:-4]), int(digits[-4:-2]), int(digits[-2:])
    return h * 3600 + m * 60 + s if m < 60 and s < 60 else None


def values(text):
    """'1.5 sec (1.2 sec)' -> (1.5, 1.2): without and with your rank and bonuses. None if it is no such thing."""
    if text.lower().startswith('inst'):
        return (0.0,)
    m = VALUE.match(re.sub(r'(?<![\w.])[lI|](?= ?sec)', '1', re.sub(r'(\d) ?\. ?(?=\d)', r'\1.', text)))
    return tuple(float(v) for v in m.groups() if v) if m else None


def parse(read):
    """One read of the window -> {field: what it says}; 'effects': [(y, text)]. {} if its name was not found."""
    rows, out, effects, about, part, before = lines(read), {}, [], [], 'head', None
    start = next((i for i, r in enumerate(rows) if TITLE.match(' '.join(w[4] for w in r)) and any(
        re.match('Dura', w[4]) and abs(w[0] - r[0][0]) < 6 for x in rows[i + 1:i + 5] for w in x)), None)   # not the title bar
    if start is None:
        return {}
    left = rows[start][0][0]
    out['name'] = roman(TITLE.sub('', ' '.join(w[4] for w in rows[start]), 1).strip())
    for row in rows[start + 1:]:
        row = [w for w in row if w[0] > left - 5]
        if not row:
            continue
        t, y = ' '.join(w[4] for w in row), row[0][1]
        if part == 'effects' and (y - before > 21 or re.match(r'(On (You|Other)|Wears)\b', t)):
            part = None
        if m := re.search(r'\bTier\W*([\dOIl]+)', t):
            out['tier'] = int(re.sub(r'\D', '', m[1].translate(LOOKS)) or 0)
        elif part == 'effects':
            if row[0][0] < left + 4 and effects:   # the rest of a long line
                effects[-1] = effects[-1][0], f'{effects[-1][1]} {t}'
            else:
                effects.append((y, t))
            before = y
        elif part == 'head' and re.search(r'\bfollowing effects\b|\beffects to\b', t):
            part, before, out['to'] = 'effects', y, ' '.join([a for _, a in about] + [t]).rstrip(' .:')   # can take two lines
            about = []
        elif part == 'head':
            if m := re.match(r'Duration\W*(.+)', t):
                d = re.match(r'([\dOIl: ]+)(?:\(([\dOIl: ]+)\W*)?$', m[1])
                got = tuple(seconds(v) for v in d.groups() if v) if d else (0,) if m[1].startswith('Inst') else 'Permanent' if m[1].startswith('Perm') else None
                if got and None not in got:
                    out['Duration'] = got
            elif 'Duration' not in out and (found := re.findall(r'\b([A-Z]{3})\W*\((\d+)\)(?: ?\((\d+)\))?', t)):   # more classes than fit go on the next line
                out |= {f'class {c}': tuple(int(n) for n in at if n) for c, *at in found if c in CLASSES}
            elif label := next((k for k in NUMBERS + TEXTS if re.match(re.escape(k) + r'(?!\w)', t, re.I)), None):
                rest = re.sub(r'^[^\w(-]+', '', t[len(label):])
                if about and label in TEXTS and not label.startswith('Required') or label in NUMBERS and values(rest) is None and about:
                    about[-1] = about[-1][0], f'{about[-1][1]} {t}'   # a line of the sentence that begins with such a word
                elif (v := values(rest) if label in NUMBERS else rest) is not None:
                    out[label] = v
            elif about and y - before < 18:
                about[-1] = about[-1][0], f'{about[-1][1]} {t}'
            elif not about and 'Target' in out and t.count(' ') > 1 and not re.match(r'(This spell|On (You|Other)|Wears)\b', t):
                about = [(y, t)]   # a pet, a portal: no list of effects but a sentence
            before = y
    out['effects'] = effects or about
    out['about'] = bool(about) and not effects
    return out


def vote(said, what):
    """What most reads say, or Unreadable."""
    best = max(said, key=said.count)
    if said.count(best) < 2 or said.count(best) * 2 <= len(said):
        raise Unreadable(f'Not sure of {what}: read as ' + ' or '.join(sorted({str(s[0] if isinstance(s, tuple) and len(s) == 1 else s) for s in said})))
    return best


def likeliest(said):
    return max(said, key=lambda t: sum(difflib.SequenceMatcher(None, t, o).ratio() for o in said))


def understand(reads, known):
    """recognize()'s words -> the spell's facts, None if no spell window is there, or Unreadable. known: {lower-case name: name}."""
    reads = [p for p in map(parse, reads) if p]
    if len(reads) < 2:
        return None
    if sum(bool(p['effects']) for p in reads) < 2:
        raise Unreadable('Its effects are not in sight: make the spell window taller')
    fields = {}
    for p in reads:
        for k, v in p.items():
            if k not in ('name', 'effects', 'about', 'tier', 'to'):
                fields.setdefault(k, []).append(v)
    out = {k: vote(v, k.replace('class ', 'the level of ')) for k, v in fields.items() if k not in TEXTS and len(v) * 2 > len(reads)}
    out |= {k: likeliest(v) for k, v in fields.items() if k in TEXTS and len(v) * 2 > len(reads)}
    if 'Resist' in out:   # 'Magic -350'
        out['Resist'] = (out['Resist'].split()[0], vote([int(m[0]) if (m := re.search(r'-?\d+$', r.replace(' ', ''))) else 0 for r in fields['Resist']], 'Resist'))
    if 'Duration' not in out:
        raise Unreadable('Could not read its duration')
    spots = []   # what each read says about one line of its effects
    for p in reads:
        for y, t in p['effects']:
            s = next((s for s in spots if abs(s[0][0] - y) < 6), None)
            s.append((y, t)) if s else spots.append([(y, t)])
    effects = []
    for s in sorted(spots, key=lambda s: s[0][0]):
        if len(s) * 2 > len(reads):
            amounts = vote([tuple(re.findall(r'\d+(?:\.\d+)?', t.replace(',', ''))) for _, t in s], 'an effect')
            effects.append(re.sub(r'^\W+|(?<=\bof)(?=(the|your) )', lambda m: '' if m[0] else ' ', roman(likeliest([t for _, t in s if tuple(re.findall(r'\d+(?:\.\d+)?', t.replace(',', ''))) == amounts]))))
    if not effects:
        raise Unreadable('Could not read its effects')
    about = vote([p['about'] for p in reads if p['effects']], 'its effects')
    names, tiers = [p['name'] for p in reads], [p['tier'] for p in reads if 'tier' in p]
    tail = lambda n: ROMAN.index(n.split()[-1]) if n.split()[-1] in ROMAN else 0
    rank = vote([tail(n) for n in names], 'its rank')
    bare = [n.rsplit(' ', 1)[0] if tail(n) else n for n in names]
    whole, plain = (any(n.lower() in known for n in of) for of in (names, bare))
    if len(tiers) * 2 > len(reads):
        tier = vote(tiers, 'its Tier')
        if tier and tier != rank:
            raise Unreadable(f'Not sure of its rank: the name says {ROMAN[rank] or "none"}, Tier says {tier}')
        rank = tier   # Tier 0 of Clarity II: the II is its name
    elif rank and whole and plain:
        raise Unreadable(f'{names[0]} can be a spell or a rank of {bare[0]}: open it from your spell book')
    elif whole:
        rank = 0
    name, _, listed = name_of(bare if rank else names, known)
    return {'name': name, 'rank': rank, 'listed': listed, 'classes': {k[6:]: v for k, v in out.items() if k.startswith('class ')},
            'lines': {k: v for k, v in out.items() if not k.startswith('class ')}, 'to': 'What it does' if about else likeliest([p['to'] for p in reads if 'to' in p]), 'about': about, 'effects': effects}


def read(im, found, box, known):
    """understand() for the spell window find() found in the picture."""
    left, top, right, bottom, _, duration = box
    im = im.crop((left, top, right, bottom)).convert('RGB')
    return understand(recognize(no_colons(im, duration - top), SIZES), known)


def known():
    """{lower-case name: name} of every spell on EQL Lookup."""
    return {s[0].lower(): s[0] for s in (lookup.data().index or {}).get('spells', ())}


# ---- compared ----
def address(name):
    return next((e['address'] for e in lookup.data().everything if e['kind'] == 'spell' and e['name'].lower() == name.lower()), None)


def title(facts):
    return f'{facts["name"]} {ROMAN[facts["rank"]]}'.strip()


def compare(facts, page):
    """What the window has and the site has otherwise, as text. Not mana, cast time and duration at your rank: those have your own bonuses in them;
    nor how much an effect does, which goes with the caster's level: how much your rank adds to it."""
    say, rank, plus = [], facts['rank'], page.get('plus') or {}

    def differs(what, here, site):
        say.append(f'{what} {here} (EQL Lookup {site})')
    at = lookup.data().index['classes'] if lookup.data() else []
    levels = {at[c][0]: n for c, n in page['levels']} if at else {}
    for c, (base, *now) in facts['classes'].items():
        if levels.get(c) != base:
            differs(f'{c} level', base, levels.get(c, 'none'))
        elif now and now[0] != base - rank // 2:
            differs(f'{c} level at {ROMAN[rank]}', now[0], base - rank // 2)
    for label, key, off in (('Mana', 'mana', .5), ('Cast', 'cast', .006), ('Recovery', 'recovery', .06), ('Range', 'range', .5), ('Radius', 'area', .5), ('Timer', 'timer', .5)):
        if label in facts['lines'] and abs(facts['lines'][label][0] - (page.get(key) or 0)) > off:
            differs(label, f'{facts["lines"][label][0]:g}', f'{page.get(key) or 0:g}')
    reuse, recovery = facts['lines'].get('Reuse', ()), facts['lines'].get('Recovery', ())
    if reuse and reuse[0] != int(page.get('recast') or 0):   # the window cuts it to whole seconds
        differs('Reuse', f'{reuse[0]:g}', f'{page.get("recast") or 0:g}')
    for label, key, here, near in (('Reuse', 'recast', reuse, lambda a, b: a == int(b + 1e-6)), ('Recovery', 'recovery', recovery, lambda a, b: abs(a - b) < .06)):
        if len(here) > 1 and len(plus.get(key) or ()) > rank and not near(here[1], plus[key][rank]):
            differs(f'{label} at {ROMAN[rank]}', f'{here[1]:g}', f'{plus[key][rank]:g}')
    for label, key in (('Skill', 'school'), ('Target', 'target')):
        here = facts['lines'].get(label)
        if here and page.get(key) and page[key].lower() not in (here.lower(), TARGETS.get(here.lower())):
            differs(label, here, page[key])
    if 'Resist' in facts['lines'] and (page.get('resist') or 'Unresistable') != facts['lines']['Resist'][0]:
        differs('Resist', facts['lines']['Resist'][0], page.get('resist') or 'none')
    bare = lambda t: re.sub(r'\W+', ' ', re.sub(r'\([^()]*\)|[\d,.]+%?|\bregeneration\b', '', t, flags=re.I)).strip().lower()
    number = lambda t: float(m[0].replace(',', '')) if (m := re.search(r'\d[\d,]*(\.\d+)?', t)) else None
    site = {bare(t): (t, (plus.get('effects') or {}).get(t) or []) for t in page.get('effects', ())}
    for t in () if facts.get('about') else facts['effects']:   # the site has no such sentences
        if 'trigger' in t.lower():   # the spell it names has the rank in its name
            want = next((more[rank] if len(more) > rank else e for e, more in site.values() if 'trigger' in e.lower()), None)
            if not want or bare(want) != bare(t):
                differs(t.rstrip('.'), '', 'another' if want else 'none')
            continue
        if not (hit := site.get(bare(t))):
            say.append(f'{t} (not on EQL Lookup)')
            continue
        base, now, (was, more) = number(t), re.search(r'\((\d[\d,]*(?:\.\d+)?)%?\)', t), hit
        if base and now and len(more) > rank and number(was):
            want, got = base * number(more[rank]) / number(was), float(now[1].replace(',', ''))
            if abs(got - want) > 1.01:
                differs(t, '', f'{want:.0f}')
    return '  ·  '.join(re.sub(r' {2,}', ' ', s) for s in say)


def ask_site(facts):
    """Adds 'site': what differs on EQL Lookup, '' = nothing, None = it has no such spell. Nothing added if it does not answer."""
    try:
        where = address(facts['name'])
        page = lookup.page('spell', where.rsplit('/', 1)[1]) if where else None
        if where or lookup.data():
            facts['site'] = compare(facts, page) if page else None
    except (OSError, ValueError) as e:
        log.warning('EQL Lookup did not answer about %s: %s', facts['name'], e)


def verdict(facts):
    """(nothing to tell?, in words)"""
    if 'site' not in facts:
        return True, 'EQL Lookup not checked'
    return (False, 'Not on EQL Lookup') if facts['site'] is None else (not facts['site'], facts['site'] or 'Same as EQL Lookup')


def save(db, facts):
    db.execute('INSERT OR REPLACE INTO spell_reads VALUES (?,?,?,?)', (facts['name'], facts['rank'], time.time(), json.dumps(facts)))
    db.commit()


def check_again(db, lock):
    """Compares the spells read earlier with EQL Lookup as it is now."""
    if not db or not lookup.data():
        return
    with lock:
        rows = db.execute('SELECT name, rank, t, facts FROM spell_reads').fetchall()
    for name, rank, t, old in rows:
        facts = json.loads(old)
        ask_site(facts)
        if facts != json.loads(old):
            with lock:   # t: not if it was read again meanwhile. A bit later, so that the tab is drawn again
                db.execute('UPDATE spell_reads SET facts=?, t=? WHERE name=? AND rank=? AND t=?', (json.dumps(facts), t + .001, name, rank, t))
                db.commit()
        time.sleep(.1)


# ---- the tab ----
def shown(label, v):
    """(4320, 8094) of Duration -> '1:12:00 (2:14:54)'."""
    clock = lambda s: f'{s // 3600}:{s // 60 % 60:02}:{s % 60:02}' if s >= 3600 else f'{s // 60}:{s % 60:02}' if s else 'Instant'
    if isinstance(v, str):
        return v
    if label == 'Resist':
        return f'{v[0]} {v[1]}' if v[1] else v[0]
    one = clock if label == 'Duration' else lambda n: f'{n:g}' + (' sec' if label in ('Cast', 'Recovery', 'Reuse') else '')
    return one(v[0]) + (f' ({one(v[1])})' if len(v) > 1 else '')


class SpellTab:
    """The spells you read with the item reader."""

    def __init__(self, nb, make_tree, lock):
        self.lock, self.stamp = lock, None
        self.frame = ttk.Frame(nb, padding=(8, 8, 8, 4))
        self.note = ttk.Label(self.frame, style='Status.TLabel')
        self.note.pack(anchor='w', pady=(0, 6))
        fr, self.tree = make_tree(self.frame, ('What the window says', 'EQL Lookup'), (380, 420), ('Spell', 260))
        fr.pack(fill='both', expand=True)
        self.tree.tag_configure('new', foreground=ACCENT)
        self.tree.tag_configure('line', foreground=DIM)
        self.tree.bind('<Double-1>', self.open)

    def open(self, e):
        iid = self.tree.identify_row(e.y)
        spell = self.tree.parent(iid) or iid
        if spell and (where := address(spell.rsplit('|', 1)[0])):
            lookup.open_url(where)
            return 'break'

    def update(self, db):
        """Called every tick."""
        with self.lock:
            stamp = db.execute('SELECT COUNT(*), SUM(t) FROM spell_reads').fetchone()
            if stamp == self.stamp:
                return
            rows = db.execute('SELECT name, rank, t, facts FROM spell_reads ORDER BY name, rank').fetchall()
        self.stamp = stamp
        opened = {i for i in self.tree.get_children() if self.tree.item(i, 'open')}
        self.tree.delete(*self.tree.get_children())
        for name, rank, t, facts in rows:
            facts, iid = json.loads(facts), f'{name}|{rank}'
            same, other = verdict(facts)
            self.tree.insert('', 'end', iid=iid, text=title(facts), values=('; '.join(facts['effects']), other), tags=('' if same else 'new',), open=iid in opened)
            own = [('Level', '  '.join(f'{c} {v[0]}' + (f' ({v[1]})' if len(v) > 1 else '') for c, v in facts['classes'].items()))] if facts['classes'] else []
            for label, text in own + [(k, shown(k, v)) for k, v in facts['lines'].items() if k != 'Level'] + [(facts['to'] if not n else '', e) for n, e in enumerate(facts['effects'])] + [
                    ('Read', time.strftime('%b %d %H:%M', time.localtime(t)))]:
                self.tree.insert(iid, 'end', text=label, values=(text, ''), tags=('line',))
        self.note.config(text=f'{len(rows)} spells read. Numbers in brackets are at your rank, with your own bonuses. Double-click opens the spell on EQL Lookup.' if rows else
                         'Overlays → Item reader, then drag the window of a spell into the frame.')


if __name__ == '__main__':
    import sqlite3
    from mobdb import SCHEMA

    def words(text):
        """'x word word' per line, 14 pixels apart as in the game; an empty line is a gap."""
        out = []
        for n, ln in enumerate(text.strip('\n').split('\n')):
            x, *ws = ln.split() or [0]
            x = float(x)
            for w in ws:
                out.append((x, n * 14, 6 * len(w), 10, w))
                x += 6 * len(w) + 4
        return out
    # as Windows read them from a real window, mistakes included; the colons of the times are taken out before, see no_colons
    spirit = """
144 S ell: Hamessin of S irit Ill
21 Spell: Hamessing of Spirit Ill
21 SHM(46) (45)
21 Duration: 11200 (21454)
21 Level: 45
21 Skill: Alteration
21 Cast as Level: 50
21 Mana: 425 (306)
21 Cast 10 sec (4.4)
21 Recovery. 1.5 sec (1.4 sec)
21 Reuse: 7 sec (7 sec)
21 Caster. Somebody
21 Spell Line: Dire Focusing
21 Target Single Friendly (or Self)
21 Range: 100

21 Grants the following effects to the target
27 Increases Max Health by 251 (326)
27 Increases Strength by 67 (71)

21 On You: You feel tough.
21 On Other. Soandso looks tougher"""
    names = {n.lower(): n for n in ('Harnessing of Spirit', 'Clarity', 'Clarity II', 'Avatar')}
    f = understand([words(spirit)] * 3, names)
    assert (f['name'], f['rank'], f['classes']) == ('Harnessing of Spirit', 3, {'SHM': (46, 45)}), f
    assert f['lines'] == {'Duration': (4320, 8094), 'Level': (45,), 'Cast as Level': (50,), 'Mana': (425, 306), 'Cast': (10, 4.4), 'Recovery': (1.5, 1.4), 'Reuse': (7, 7),
                          'Range': (100,), 'Skill': 'Alteration', 'Spell Line': 'Dire Focusing', 'Target': 'Single Friendly (or Self)'}, f
    assert f['effects'] == ['Increases Max Health by 251 (326)', 'Increases Strength by 67 (71)'] and 'Somebody' not in json.dumps(f), f

    def fails(*texts):
        try:
            return understand([words(t) for t in texts], names) and 'saved'
        except Unreadable as e:
            return str(e)
    assert fails(spirit, spirit, spirit.replace('425', '426')) == 'saved'   # two of three
    assert fails(spirit, spirit.replace('425', '426'), spirit.replace('425', '428')).startswith('Not sure of Mana')
    assert fails(spirit, spirit.replace('(326)', '(328)'), spirit.replace('(326)', '(325)')).startswith('Not sure of an effect')
    assert fails(*[spirit.split('21 Grants')[0]] * 3).startswith('Its effects are not in sight')
    assert fails(*['100 Backpack\n120 Description\n10 Size: LARGE'] * 3) is None
    gate = spirit.split('21 Grants')[0].rstrip() + '''
21 Opens a mystical portal that transports your group to the
21 Level Plains. The
21 target must be near.

21 On You: You fade away.'''
    f2 = understand([words(gate)] * 3, names)
    assert f2['effects'] == ['Opens a mystical portal that transports your group to the Level Plains. The target must be near.'] and f2['about'] and f2['lines'] == f['lines'], f2
    assert 'Somebody' not in json.dumps(f2) and not f['about']
    storm = understand([words(spirit.replace('21 Grants the', '21 Creates a storm at the targets location causing up to 3 waves or 12\n21 total hits, whichever is less, of the'))] * 3, names)
    assert storm['to'].startswith('Creates a storm') and storm['effects'] == f['effects'] and not storm['about'], storm
    clarity = spirit.replace('Hamessing of Spirit Ill', 'Clarity II')
    assert fails(*[clarity] * 3).startswith('Clarity II can be a spell or a rank of Clarity')
    tier = lambda n, text=clarity: understand([words(f'{text}\n120 Tier {n} 0/1')] * 3, names)
    assert [tier(0)[k] for k in ('name', 'rank')] == ['Clarity II', 0] and [tier(2)[k] for k in ('name', 'rank')] == ['Clarity', 2]
    drain = understand([words(spirit.replace('11200 (21454)', 'Instant').replace('SHM(46) (45)', 'SHD(60) (55) NEC(48) (43)').replace('Range: 100', 'Resist Magic -350\n21 Reuse: 1 sec(l sec)'))] * 3, names)
    assert drain['classes'] == {'SHD': (60, 55), 'NEC': (48, 43)} and drain['lines']['Duration'] == (0,) and drain['lines']['Resist'] == ('Magic', -350), drain
    assert values('1 sec(l sec)') == (1, 1) and values('3.75 sec (2.85)') == (3.75, 2.85) and values('Instant') == (0,) and values('x 3') is None
    assert seconds('024') == 24 and seconds('1812') == 1092 and seconds('11200') == 4320 and seconds('199') is None
    assert roman('Puma Maw lV') == 'Puma Maw IV' and roman('Harvest') == 'Harvest' and roman('Increases Mana by 1') == 'Increases Mana by 1'
    at = find([words(spirit)], 462, 533)
    assert at[0] == 15 and at[2] > 320 and at[5] == 42, at
    try:
        assert not find([words(spirit) + [(x + 500, *rest) for x, *rest in words(spirit)]], 1000, 533)
    except Unreadable as e:
        assert 'Two spell windows' in str(e)
    im = Image.new('RGB', (60, 20))   # 'i : i : i', the i one pixel wide
    for x in (5, 25, 45):
        im.paste((255, 255, 255), (x, 5, x + 2, 14))
    for x in (15, 35):
        for y in (7, 13):
            im.paste((255, 255, 255), (x, y, x + 2, y + 1))
    row = no_colons(im, 5).crop((0, 13, 60, 14)).convert('L').tobytes()
    assert [x for x in range(60) if row[x] > 200] == [5, 6, 15, 16, 25, 26, 42, 43], row   # the second is gone, the rest moved up

    lookup._data.index = {'classes': [['SHM', 'Shaman']]}
    page = {'levels': [[0, 46]], 'mana': 425, 'cast': 10.0, 'recovery': 1.5, 'recast': 7.5, 'range': 100, 'area': 0, 'timer': 0, 'school': 'Alteration', 'target': 'Single Friendly (or Self)', 'resist': '',
            'effects': ['Increases Max Health by 251', 'Increases Strength by 67'], 'plus': {'recovery': [1.5, 1.47, 1.44, 1.41], 'recast': [7.5, 7.35, 7.2, 7.05], 'effects': {
                'Increases Max Health by 251': ['', '', '', 'Increases Max Health by 326'], 'Increases Strength by 67': ['', '', '', 'Increases Strength by 71']}}}
    assert compare(f, page) == '', compare(f, page)
    assert compare(f2, page) == '' and compare({**f, 'lines': {**f['lines'], 'Target': 'Pet'}}, {**page, 'target': 'Your pet'}) == ''
    assert compare({**f, 'lines': {**f['lines'], 'Resist': ('Unresistable', 0)}}, page) == ''
    low = {**f, 'effects': ['Increases Max Health by 151 (196)', 'Increases Strength by 67 (71)']}   # a caster of a lower level
    assert compare(low, page) == '', compare(low, page)
    assert compare(f, {**page, 'mana': 400, 'levels': [[0, 44]]}) == 'SHM level 46 (EQL Lookup 44)  ·  Mana 425 (EQL Lookup 400)', compare(f, {**page, 'mana': 400, 'levels': [[0, 44]]})
    assert compare({**f, 'effects': ['Increases Max Health by 251 (350)', 'Increases Agility by 5']}, page) == (
        'Increases Max Health by 251 (350) (EQL Lookup 326)  ·  Increases Agility by 5 (not on EQL Lookup)'), compare({**f, 'effects': ['Increases Max Health by 251 (350)', 'Increases Agility by 5']}, page)
    assert 'Reuse 9 (EQL Lookup 7.5)' in compare({**f, 'lines': {**f['lines'], 'Reuse': (9, 9)}}, page)
    puma = {**f, 'effects': ['Melee attacks may trigger Puma Maw V.']}
    said = {**page, 'effects': ['Melee attacks may trigger Puma Maw (decreases Health by 154).'], 'plus': {'effects': {
        'Melee attacks may trigger Puma Maw (decreases Health by 154).': ['', '', '', 'Melee attacks may trigger Puma Maw V (decreases Health by 200).']}}}
    assert compare(puma, said) == '' and compare(puma, page) != ''
    assert verdict({**f, 'site': ''}) == (True, 'Same as EQL Lookup') and verdict({**f, 'site': None})[0] is False and verdict(f)[0]
    assert shown('Duration', (4320, 8094)) == '1:12:00 (2:14:54)' and shown('Cast', (3.0, .9)) == '3 sec (0.9 sec)' and shown('Resist', ['Magic', -350]) == 'Magic -350'
    db = sqlite3.connect(':memory:')
    db.executescript(SCHEMA)
    save(db, f)
    save(db, f)
    (kept,), = db.execute('SELECT facts FROM spell_reads')
    assert title(json.loads(kept)) == 'Harnessing of Spirit III'
    import threading
    lookup._data.__dict__['everything'] = [{'kind': 'spell', 'name': 'Harnessing of Spirit', 'address': '/spell/harnessing-of-spirit'}]
    lookup.page = lambda kind, at: {**page, 'mana': 400}
    check_again(db, threading.Lock())
    (kept,), = db.execute('SELECT facts FROM spell_reads')
    assert json.loads(kept)['site'] == 'Mana 425 (EQL Lookup 400)'
    print('ok')
