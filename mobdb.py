"""Mob / item / encounter database: every kill, loot and /con, per zone visit, kept in one SQLite file.

A Recorder reads the same lines as the Parser. A visit is keyed by character + the time you zoned in, and its rows are
rewritten when the log is read again, so re-reading a log never counts anything twice and visits whose log is long
deleted stay. What is a named, an encounter or a crawl is worked out when reading (view()), not stored.
"""
import os
import re
import sqlite3

from eqlog import RE_LOOT, RE_SLAIN_BY, RE_YOU_SLEW, RE_ZONE

DB = os.path.join(os.path.expanduser('~'), '.eq-log-parser.db')
TIERS = ('Normal', 'Awakened', 'Adaptive', 'Fused', 'Refined')
MODES = {'open': 'Open world', 'instance': 'Instance', 'crawl': 'Dungeon crawl', 'raid': 'Raid'}
CHAIN = 90          # s between two named kills of one encounter (Skyfire's dragons die 60-80 s apart)
NAMED_MAX = 3       # a proper name that dies more often than this in one visit is trash (Di`Zok royal guard)
REJOIN = 3 * 3600   # s within which zoning back into the same raid / difficulty is the same run (you died)
ALWAYS_MIN = 3      # visits before "always" is claimed

RE_VERSION = re.compile(r'^(.+?)(?: - (Solo|Group))?(?: \d+ \((' + '|'.join(TIERS) + r')\))?$')
RE_CON = re.compile(r'^(.+?)( - a rare creature -)? (?:scowls|glares|glowers|looks|regards|judges|kindly) .*\(Lvl: (\d+)\)$')
RE_INSTANCE = re.compile(r'^(?:Player \S+ creating instance (.+?) \d+|(\S+) has been added to (.+?))\.$')
RE_PLAYER = re.compile(r'^(?:\[(?:\d+ [A-Z/]+|ANONYMOUS)\] (\w+) |(\w+) tells (?:the |\w+:\d)|(\w+) has joined the (?:group|raid))')
RE_PLUS = re.compile(r' \+(\d+)$')

SCHEMA = """
CREATE TABLE IF NOT EXISTS visits (id INTEGER PRIMARY KEY, char TEXT, start REAL, end REAL, zone TEXT, base TEXT,
    size TEXT, tier INTEGER, instance INTEGER, crawl INTEGER DEFAULT 0, party INTEGER DEFAULT 0, tag TEXT,
    UNIQUE (char, start));
CREATE TABLE IF NOT EXISTS kills (visit INTEGER, t REAL, mob TEXT);
CREATE TABLE IF NOT EXISTS loot (visit INTEGER, t REAL, item TEXT, src TEXT, qty INTEGER);
CREATE TABLE IF NOT EXISTS cons (visit INTEGER, t REAL, mob TEXT, level INTEGER, rare INTEGER);
CREATE TABLE IF NOT EXISTS players (name TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS labels (mob TEXT PRIMARY KEY, named INTEGER);
CREATE TABLE IF NOT EXISTS encounters (key TEXT PRIMARY KEY, name TEXT, bosses TEXT);
CREATE INDEX IF NOT EXISTS kills_v ON kills (visit);
CREATE INDEX IF NOT EXISTS loot_v ON loot (visit);
CREATE INDEX IF NOT EXISTS cons_v ON cons (visit);
"""


def connect(path=DB):
    """One connection for the reader thread and the UI; the app only uses it under its lock."""
    db = sqlite3.connect(path, check_same_thread=False)
    db.executescript(SCHEMA)
    return db


def version(zone):
    """'Kedge Keep - Solo 1 (Awakened)' -> ('Kedge Keep', 'Solo', 1); 'Neriak - Commons' -> itself, '', 0."""
    m = RE_VERSION.match(zone)
    return m[1], m[2] or '', TIERS.index(m[3]) if m[3] else 0


def clean(name):
    name = name.strip().lstrip('*#')
    return name[0].lower() + name[1:] if re.match(r'An? ', name) else name


class Recorder:
    def __init__(self, db, parser, char):
        self.db, self.parser, self.char = db, parser, char
        self.visit = self.zone = None
        self.runs = {}         # raid / difficulty zone name -> visit id, until a new instance of it is made
        self.pending = set()   # base zones an instance was just made for
        self.players = {r[0] for r in db.execute('SELECT name FROM players')}
        self.changes = 0       # goes up with every change, so the UI knows when to redraw

    def feed(self, line):
        """Call right after Parser.feed(line)."""
        if len(line) < 28 or line[0] != '[' or line[25] != ']':
            return
        t, msg = self.parser._t, line[27:].rstrip('\r\n')
        if msg.startswith('You have entered '):
            if m := RE_ZONE.match(msg):
                self._enter(t, m[1])
        elif ' instance ' in msg and msg.startswith('Player ') or ' been added to ' in msg:
            m = RE_INSTANCE.match(msg)
            if m and (m[1] or m[2] == self.parser.me):
                base = version(m[1] or m[3])[0]
                self.pending.add(base)
                self.runs = {z: v for z, v in self.runs.items() if version(z)[0] != base}
        elif m := RE_PLAYER.match(msg):
            name = m[1] or m[2] or m[3]
            if name not in self.players:
                self.players.add(name)
                self.db.execute('INSERT OR IGNORE INTO players VALUES (?)', (name,))
        # ponytail: lines before the first zone line are skipped (which zone is unknown)
        elif self.visit is None:
            return
        elif ' slain ' in msg:
            m = RE_YOU_SLEW.match(msg)
            if not m:
                m = RE_SLAIN_BY.match(msg)
                if not m or not (m[2] in self.players or self.parser.is_friendly(m[2])):
                    return
            self._kill(t, clean(m[1]))
        elif ' looted ' in msg and (m := RE_LOOT.match(msg)):
            self._add('loot', t, m[3], clean(m[4]), int(m[2] or 1))
        elif '(Lvl: ' in msg and (m := RE_CON.match(msg)):
            self._add('cons', t, clean(m[1]), int(m[3]), bool(m[2]))
        elif msg.startswith('You have completed the Dungeon Crawl'):
            self._flag('crawl')
        elif msg.startswith('You gain party experience'):
            self._flag('party')

    def _enter(self, t, zone):
        base, size, tier = version(zone)
        special = size or tier
        if zone == self.zone and base not in self.pending and special:
            return
        self._close(t)
        self.zone = zone
        old = self.runs.get(zone)
        if old and t - old[1] < REJOIN:   # back in after a death
            self.visit = old[0]
            self.end = t
            return
        # ponytail: a Normal instance has the open world's zone name, so zoning back into one counts as open world
        inst = bool(special) or base in self.pending
        self.pending.discard(base)
        db = self.db
        db.execute('INSERT INTO visits (char, start, end, zone, base, size, tier, instance) VALUES (?,?,?,?,?,?,?,?) '
                   'ON CONFLICT (char, start) DO UPDATE SET end=excluded.end, zone=excluded.zone, base=excluded.base, '
                   'size=excluded.size, tier=excluded.tier, instance=excluded.instance, crawl=0, party=0',
                   (self.char, t, t, zone, base, size, tier, inst))
        self.visit = db.execute('SELECT id FROM visits WHERE char=? AND start=?', (self.char, t)).fetchone()[0]
        for table in ('kills', 'loot', 'cons'):
            db.execute(f'DELETE FROM {table} WHERE visit=?', (self.visit,))
        if special:
            self.runs[zone] = [self.visit, t]
        self.flags = set()
        self.changes += 1

    def _close(self, t):
        if self.visit is not None:
            self.db.execute('UPDATE visits SET end=? WHERE id=?', (t, self.visit))
            if self.zone in self.runs:
                self.runs[self.zone][1] = t

    def _kill(self, t, mob):
        if mob.endswith(' pet') or mob in self.players:
            return
        # 'Froglok raider has been slain by X!': the capital is only the start of the sentence if the fight's other
        # lines write it in lower case
        low = mob[0].lower() + mob[1:]
        f = self.parser.fight
        if low != mob and f and any(tgt == low for _, tgt, _ in f.edges):
            mob = low
        self._add('kills', t, mob)

    def _add(self, table, t, *row):
        self.db.execute(f'INSERT INTO {table} VALUES (?,?{",?" * len(row)})', (self.visit, t, *row))
        self.changes += 1

    def _flag(self, col):
        if (self.visit, col) not in self.flags:
            self.flags.add((self.visit, col))
            self.db.execute(f'UPDATE visits SET {col}=1 WHERE id=?', (self.visit,))
            self.changes += 1


# ---- reading ----
# Visit.mode in SQL
MODE_SQL = "COALESCE(tag, CASE WHEN size != '' THEN 'raid' WHEN crawl THEN 'crawl' WHEN instance THEN 'instance' ELSE 'open' END)"


class Visit:
    __slots__ = ('id', 'start', 'end', 'zone', 'base', 'size', 'tier', 'mode', 'crawl', 'party', 'tag', 'kills', 'loot',
                 'cons')

    def __init__(self, row):
        (self.id, self.start, self.end, self.zone, self.base, self.size, self.tier, inst, self.crawl, self.party,
         self.tag) = row
        self.mode = self.tag or ('raid' if self.size else 'crawl' if self.crawl else 'instance' if inst else 'open')
        self.kills, self.loot, self.cons = [], [], []

    @property
    def key(self):
        """The version of the zone: raids are kept apart by size, everything but the open world by difficulty."""
        return self.mode, self.size, self.tier


def version_name(key):
    mode, size, tier = key
    return ' · '.join([MODES[mode]] + [size] * bool(size)
                      + (['all difficulties'] if tier is None else [TIERS[tier]] if mode != 'open' else []))


def split_plus(item):
    """'Runed Bolster Belt +1' -> ('Runed Bolster Belt', 1)."""
    m = RE_PLUS.search(item)
    return (item[:m.start()], int(m[1])) if m else (item, 0)


def visits(db, base=None):
    """Visits with a kill, loot or /con in them, oldest first; of one base zone or all."""
    out = {r[0]: Visit(r) for r in db.execute(
        'SELECT id, start, end, zone, base, size, tier, instance, crawl, party, tag FROM visits '
        'WHERE ? IS NULL OR base=? ORDER BY start', (base, base))}
    for table in ('kills', 'loot', 'cons'):
        for v, *row in db.execute(f'SELECT * FROM {table} ORDER BY t'):
            if v in out:
                getattr(out[v], table).append(row)
    return [v for v in out.values() if v.kills or v.loot or v.cons]


def zones(db):
    """{base zone: {version key: [visits, kills]}}, only visits with a kill."""
    out = {}
    for v in visits(db):
        if v.kills:
            n = out.setdefault(v.base, {}).setdefault(v.key, [0, 0])
            n[0] += 1
            n[1] += len(v.kills)
    return out


def named_mobs(db):
    """Lower-case names that are named mobs. Your own label wins; then the game's 'a rare creature'; then a proper name
    (no a / an, never written in lower case) that never dies more than NAMED_MAX times in a visit."""
    out, lower, most = set(), set(), {}
    for mob, n in db.execute('SELECT mob, COUNT(*) FROM kills GROUP BY visit, mob'):
        k = mob.lower()
        if mob[0].islower():
            lower.add(k)
        most[k] = max(n, most.get(k, 0))
    out = {k for k, n in most.items() if k not in lower and n <= NAMED_MAX}
    out |= {m.lower() for m, in db.execute('SELECT DISTINCT mob FROM cons WHERE rare')}
    for mob, named in db.execute('SELECT mob, named FROM labels'):
        (out.add if named else out.discard)(mob)
    return out


def _encounters(v, named, edits):
    """[(key, bosses, loot rows)] of one visit: each chest goes to the named kills chained before it."""
    out, used, last, chest = [], -1.0, None, None
    for t, item, src, qty in v.loot:
        if src != 'Chest':
            continue
        kills = [(kt, m) for kt, m in v.kills if used < kt <= t and m.lower() in named]
        if kills or chest is None:   # else: more loot from the chest already open
            group = []
            for kt, m in reversed(kills):
                if group and last - kt > CHAIN:
                    break
                group.append(m)
                last = kt
            used = t
            bosses = sorted(set(group), key=str.lower)
            chest = ('|'.join(bosses).lower(), bosses, [])
            out.append(chest)
        chest[2].append((item, qty))
    res = []
    for key, bosses, loot in out:
        name, changed = edits.get(f'{v.base}|{key}', (None, None))
        bosses = changed.split('|') if changed else bosses
        res.append((key, name or ' + '.join(bosses) or 'Chest (no named kill before it)', bosses, loot))
    return res


def drops(rows):
    """[(item, qty)] -> [[item, times looted, items, lowest +, highest +]], most often first."""
    out = {}
    for item, qty in rows:
        name, plus = split_plus(item)
        d = out.setdefault(name, [name, 0, 0, plus, plus])
        d[1] += 1
        d[2] += qty
        d[3], d[4] = min(d[3], plus), max(d[4], plus)
    return sorted(out.values(), key=lambda d: (-d[1], d[0]))


def spawn_label(seen, vs, named, crawl):
    """How sure we can be that a mob is always there: seen = the visits it was killed or conned in, of vs."""
    n, total = len(seen), len(vs)
    if not named:
        return f'Seen in {n} of {total}'
    if n == total:
        return f'Always so far ({n} of {n})' if n >= ALWAYS_MIN else f'{n} of {n}'
    # A crawl only completes once every rare is dead, so one missing from a solo crawl was not there. In a group it may
    # have died out of range of your log; other visits can be left early.
    if crawl:
        unsure = sum(bool(v.party) for v in vs if v not in seen)
        return f'Sometimes ({n} of {total})' if not unsure else f'{n} of {total}, {unsure} unknown (group)'
    return f'{n} of {total}'


def view(db, base, key=None):
    """Everything the Database tab shows for a zone (key None) or one version of it (its tier None: any difficulty)."""
    named = named_mobs(db)
    players = {r[0].lower() for r in db.execute('SELECT name FROM players')}
    edits = {k: (n, b) for k, n, b in db.execute('SELECT key, name, bosses FROM encounters')}
    every = visits(db, base)
    levels = {}
    for v in every:
        for _, mob, lvl, _ in v.cons:
            levels.setdefault(mob.lower(), set()).add(lvl)
    vs = [v for v in every if key is None or v.key[:2] == key[:2] and key[2] in (None, v.tier)]
    # spawn counts: visits you killed something in; a crawl only once completed (one you tagged by hand was not)
    counted = [v for v in vs if v.kills and (v.mode != 'crawl' or v.crawl)]
    mobs, chests, encs = {}, {}, {}

    def mob_row(name):
        m = mobs.setdefault(name.lower(), {'name': name, 'kills': 0, 'loot': [], 'seen': []})
        if name[0].islower():
            m['name'] = name
        return m
    for v in vs:
        for _, name in v.kills:
            if name.lower() in players:   # a player killed by a one-word mob reads like a mob killed by a player
                continue
            m = mob_row(name)
            m['kills'] += 1
            if v not in m['seen']:
                m['seen'].append(v)
        for _, name, _, _ in v.cons:
            if name.lower() not in players:
                m = mob_row(name)
                if v not in m['seen']:
                    m['seen'].append(v)
        for _, item, src, qty in v.loot:
            (chests.setdefault(src, []) if src.endswith('Chest') else mob_row(src)['loot']).append((item, qty))
        for k, name, bosses, loot in _encounters(v, named, edits):
            e = encs.setdefault(tuple(b.lower() for b in bosses) or k,
                                {'keys': set(), 'name': name, 'bosses': bosses, 'clears': 0, 'loot': {}})
            e['keys'].add(k)
            e['clears'] += 1
            for item, plus, qty in ((*split_plus(i), q) for i, q in loot):
                d = e['loot'].setdefault(item, [item, set(), 0, plus, plus])
                d[1].add(e['clears'])
                d[2] += qty
                d[3], d[4] = min(d[3], plus), max(d[4], plus)
    crawl = bool(key) and key[0] == 'crawl'
    rows = []
    for k, m in mobs.items():
        lv = levels.get(k, ())
        seen = [v for v in m['seen'] if v in counted]
        rows.append({'name': m['name'], 'named': k in named, 'kills': m['kills'],
                     'level': f'{min(lv)}–{max(lv)}' if len(lv) > 1 else str(*lv),
                     # over every version at once a count says nothing: each has its own mobs
                     'spawn': spawn_label(seen, counted, k in named, crawl) if key and counted and m['kills'] else '',
                     'drops': drops(m['loot'])})
    rows.sort(key=lambda r: (not r['kills'], not r['named'], -r['kills'], r['name'].lower()))
    return {'visits': vs, 'mobs': rows,
            'encounters': [{**e, 'loot': sorted(([d[0], len(d[1]), *d[2:]] for d in e['loot'].values()),
                                                key=lambda d: (-d[1], d[0]))}
                           for e in sorted(encs.values(), key=lambda e: -e['clears'])],
            'chests': {src: drops(r) for src, r in sorted(chests.items())}}


# ---- your corrections (kept when a log is read again) ----
def tag_visit(db, visit, mode):
    db.execute('UPDATE visits SET tag=? WHERE id=?', (mode, visit))
    db.commit()


def label_mob(db, mob, named):
    db.execute('INSERT OR REPLACE INTO labels VALUES (?,?)', (mob.lower(), named))
    db.commit()


def edit_encounter(db, base, keys, name, bosses):
    """Rename an encounter and / or set its bosses. Two encounters given the same bosses become one."""
    db.executemany('INSERT OR REPLACE INTO encounters VALUES (?,?,?)',
                   [(f'{base}|{k}', name or None, '|'.join(sorted(bosses, key=str.lower)) or None) for k in keys])
    db.commit()


if __name__ == '__main__':
    from eqlog import Parser

    assert version('Kedge Keep - Solo 1 (Awakened)') == ('Kedge Keep', 'Solo', 1)
    assert version('The Ruins of Sebilis 4 (Refined)') == ('The Ruins of Sebilis', '', 4)
    assert version('Chardok - Group') == ('Chardok', 'Group', 0) and version('Neriak - Commons') == ('Neriak - Commons', '', 0)

    def raid(h):
        return f"""\
[Mon Dec 21 {h}:00:00 2026] Hero has been added to Drake Hall - Group.
[Mon Dec 21 {h}:00:10 2026] You have entered Drake Hall - Group.
[Mon Dec 21 {h}:00:20 2026] Eldrak scowls at you, ready to attack -- looks tough! (Lvl: 60)
[Mon Dec 21 {h}:01:00 2026] You slash a hall guard for 10 points of damage.
[Mon Dec 21 {h}:01:01 2026] A hall guard has been slain by Isolde!
[Mon Dec 21 {h}:01:02 2026] You looted a Rusty Key from a hall guard's corpse and sold it for free.
[Mon Dec 21 {h}:01:03 2026] You slash frost drake for 10 points of damage.
[Mon Dec 21 {h}:01:04 2026] Frost drake has been slain by Isolde!
[Mon Dec 21 {h}:02:00 2026] You have slain Early Boss!
[Mon Dec 21 {h}:05:00 2026] You have slain Eldrak!
[Mon Dec 21 {h}:05:01 2026] Eldrak pet has been slain by Isolde!
[Mon Dec 21 {h}:06:10 2026] Isolde has been slain by Tazrin!
[Mon Dec 21 {h}:06:20 2026] Tazrin has been slain by Isolde!
[Mon Dec 21 {h}:06:21 2026] You gain party experience!
[Mon Dec 21 {h}:09:00 2026] --You have looted a Drake Scale from Chest .--
[Mon Dec 21 {h}:09:01 2026] You looted 2 Drake Meat +1 from Chest  and sold it for free.
[Mon Dec 21 {h}:09:30 2026] You have entered Town.
"""
    text = '[Mon Dec 21 09:00:00 2026] Isolde tells the group, \'hi\'\n' + raid(10) + raid(12) + """\
[Mon Dec 21 13:00:00 2026] You have entered Drake Hall - Group.
[Mon Dec 21 13:00:01 2026] You have slain a hall guard!
[Mon Dec 21 13:00:02 2026] You have entered Town.
[Mon Dec 21 14:00:00 2026] Player Hero creating instance Crypt 12.
[Mon Dec 21 14:00:10 2026] You have entered Crypt.
[Mon Dec 21 14:01:00 2026] You have slain Bone Lord!
[Mon Dec 21 14:01:01 2026] You have completed the Dungeon Crawl and earned reward loot!
[Mon Dec 21 14:30:00 2026] You have entered Crypt.
[Mon Dec 21 14:30:10 2026] a crypt rat - a rare creature - scowls at you, ready to attack -- easy. (Lvl: 5)
[Mon Dec 21 14:30:20 2026] You have slain a crypt rat!
"""
    db = connect(':memory:')
    for _ in range(2):   # reading the log twice must not count anything twice
        p = Parser('Hero')
        rec = Recorder(db, p, 'Hero_server')
        for ln in text.splitlines():
            p.feed(ln)
            rec.feed(ln)
    z = zones(db)
    assert z == {'Drake Hall': {('raid', 'Group', 0): [2, 11]},   # the 13:00 zone-in rejoined the second raid
                 'Crypt': {('crawl', '', 0): [1, 1], ('open', '', 0): [1, 1]}}, z
    d = view(db, 'Drake Hall', ('raid', 'Group', 0))
    m = {r['name']: r for r in d['mobs']}
    assert set(m) == {'a hall guard', 'frost drake', 'Early Boss', 'Eldrak', 'Tazrin'}, m   # no player, no pet
    assert {n for n, r in m.items() if r['named']} == {'Early Boss', 'Eldrak', 'Tazrin'}
    assert m['a hall guard']['kills'] == 3 and m['a hall guard']['drops'] == [['Rusty Key', 2, 2, 0, 0]]
    assert m['Eldrak']['level'] == '60' and m['Eldrak']['spawn'] == '2 of 2' and not m['Eldrak']['drops']
    assert d['chests'] == {'Chest': [['Drake Meat', 2, 4, 1, 1], ['Drake Scale', 2, 2, 0, 0]]}, d['chests']
    e, = d['encounters']   # Early Boss died 3 min before: not part of it
    assert e['bosses'] == ['Eldrak', 'Tazrin'] and e['clears'] == 2, e
    assert e['loot'] == [['Drake Meat', 2, 4, 1, 1], ['Drake Scale', 2, 2, 0, 0]], e['loot']
    edit_encounter(db, 'Drake Hall', e['keys'], 'The Drakes', ['Tazrin', 'Eldrak', 'Early Boss'])
    e, = view(db, 'Drake Hall', ('raid', 'Group', None))['encounters']
    assert e['name'] == 'The Drakes' and e['bosses'] == ['Early Boss', 'Eldrak', 'Tazrin']
    assert [r['name'] for r in view(db, 'Crypt')['mobs'] if r['named']] == ['a crypt rat', 'Bone Lord']
    label_mob(db, 'a crypt rat', False)
    assert [r['name'] for r in view(db, 'Crypt')['mobs'] if r['named']] == ['Bone Lord']

    class V:
        def __init__(self, party): self.party = party
    a, b, c, g = V(0), V(0), V(0), V(1)
    assert spawn_label([a, b, c], [a, b, c], True, True) == 'Always so far (3 of 3)'
    assert spawn_label([a, b], [a, b, c], True, True) == 'Sometimes (2 of 3)'
    assert spawn_label([a, b], [a, b, g], True, True) == '2 of 3, 1 unknown (group)'
    assert spawn_label([a, b], [a, b, c], False, True) == 'Seen in 2 of 3'
    print('ok')
