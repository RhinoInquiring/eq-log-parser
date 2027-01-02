"""Mob / item / encounter database: every kill, loot and /con, per zone visit, kept in one SQLite file.

A Recorder reads the same lines as the Parser. A visit is keyed by character + the time you zoned in, and its rows are
rewritten when the log is read again, so re-reading a log never counts anything twice and visits whose log is long
deleted stay. What is a named, an encounter or a crawl is worked out when reading (view()), not stored.
"""
import os
import re
import sqlite3
from statistics import median

from eqlog import FIGHT_TIMEOUT, MELEE, RE_CAST, RE_FACTION, RE_INSTANCE, RE_LOOT, RE_SLAIN_BY, RE_YOU_SLEW, RE_ZONE, SHIELD

DB = os.path.join(os.path.expanduser('~'), '.eq-log-parser.db')
TIERS = ('Normal', 'Awakened', 'Adaptive', 'Fused', 'Refined')
MODES = {'open': 'Open world', 'instance': 'Instance', 'crawl': 'Dungeon crawl', 'raid': 'Raid'}
CHAIN = 90          # s between two named kills of one encounter (Skyfire's dragons die 60-80 s apart)
NAMED_MAX = 3       # a proper name that dies more often than this in one visit is trash (Di`Zok royal guard)
REJOIN = 3 * 3600   # s within which zoning back into the same raid / difficulty is the same run (you died)
LEAVES = {'Venril Sathir': 'take my leave'}   # bosses that go away beaten instead of dying -> words of their goodbye
ALONE = 8           # s without a sign of a second mob of the same name, before and after a kill, for its stats to count
ALWAYS_MIN = 3      # visits before "always" is claimed

RE_VERSION = re.compile(r'^(.+?)(?: - (Solo|Group))?(?: \d+ \((' + '|'.join(TIERS) + r')\))?$')
RE_CON = re.compile(r'^(.+?)( - a rare creature -)? (?:scowls|glares|glowers|looks|regards|judges|kindly) .*\(Lvl: (\d+)\)(?: \(loot locked\))?$')
RE_PLAYER = re.compile(r'^(?:\[(?:\d+ [A-Z/]+|ANONYMOUS)\] (\w+) |(\w+) tells (?:the |\w+:\d)|(\w+) has joined the (?:group|raid))')
RE_TRADE = re.compile(r'^You complete the trade with (.+)\.$')
RE_SPEECH = re.compile(r"^(.+?) (?:says|shouts|whispers|tells you)(?:,? in [\w ]+)?,? '(.+)'[^']*$")
RE_SAY = re.compile(r"^You say(?:,? in [\w ]+)?, '(.+)'$")
RE_LOOKUP = re.compile(r"^You say(?:,? in [\w ]+)?, '\s*lookup\b[\s:,]*(\S.*)'$", re.I)   # for questalert.py, not said to an NPC
RE_GROUND = re.compile(r"^You say(?:,? in [\w ]+)?, '\s*ground\b[\s:,]*(\S.*?)\s*'$", re.I)   # 'ground Rat Ear', then /loc: where it lies
RE_LOC = re.compile(r'^Your Location is (-?[\d.]+), (-?[\d.]+), (-?[\d.]+)$')
RE_OFFER = re.compile(r'^You offered (\d+) (.+) to (.+)\.$')
# pets and shopkeepers' sales talk
RE_CHATTER = re.compile(r"\b[Mm]aster[.!,]|oh great one|my shop,|^(?:Hi there|Hello there|Greetings), \w+\. (?:Just browsing|How about a nice|You look like you could use)|"
                        r"I'll give you .* (?:for|per) |That'll be |not interested in (?:trading|buying)|have your own merchants\?|own lands\. Now get lost|much less sell to")
RE_ACTING = re.compile(r'(?: [a-z]+ly)? [a-z]+s(?: \w+)* and$')   # 'Abe suddenly gasps and says'
PLACE = 120         # s after /say ground, or a kill, in which a /loc is the spot of that item or mob
SPOT = 20           # two /loc closer than this are the same place
ANSWER = 3          # s within which an NPC answers what you said or gave it
AGGRO = 10          # s from its threat to the first blow
HOWS = ('said', 'gave', 'attack', 'fight', 'death', '')   # what set a line off; '' = not known
SKILLS = {'bash', 'kick', 'cleave', 'frenzy', 'backstab'}   # the blows that are a skill; slash, bite and so on are how it hits anyway
TWICE = 2           # a spell or skill is kept this often per mob and visit: enough to know it was no accident
LANDS = 10          # s in which a spell lands after its cast, so both lines are one use
TICKS = 12          # s without damage over time from a spell before more of it is another use
RE_RESIST = re.compile(r'^(.+) resisted your (.+)!$')
RE_LANDED = re.compile(r'^You hit (.+?) for \d+ points? of (\w+) damage by (.+?)\.(?: \(.+\))?$')
RE_PLUS = re.compile(r' \+(\d+)$')

SCHEMA = """
CREATE TABLE IF NOT EXISTS visits (id INTEGER PRIMARY KEY, char TEXT, start REAL, end REAL, zone TEXT, base TEXT,
    size TEXT, tier INTEGER, instance INTEGER, crawl INTEGER DEFAULT 0, party INTEGER DEFAULT 0, tag TEXT,
    UNIQUE (char, start));
CREATE TABLE IF NOT EXISTS kills (visit INTEGER, t REAL, mob TEXT);
CREATE TABLE IF NOT EXISTS loot (visit INTEGER, t REAL, item TEXT, src TEXT, qty INTEGER);
CREATE TABLE IF NOT EXISTS cons (visit INTEGER, t REAL, mob TEXT, level INTEGER, rare INTEGER);
CREATE TABLE IF NOT EXISTS stats (visit INTEGER, t REAL, mob TEXT, hp INTEGER, secs INTEGER, hits INTEGER, melee INTEGER,
    top INTEGER, dmg INTEGER);
CREATE TABLE IF NOT EXISTS factions (visit INTEGER, t REAL, faction TEXT, src TEXT, trade INTEGER, up INTEGER, n INTEGER);
CREATE TABLE IF NOT EXISTS speech (visit INTEGER, t REAL, npc TEXT, how TEXT, cue TEXT, text TEXT);
CREATE TABLE IF NOT EXISTS resists (visit INTEGER, t REAL, mob TEXT, spell TEXT, school TEXT, resisted INTEGER);
CREATE TABLE IF NOT EXISTS uses (visit INTEGER, t REAL, mob TEXT, name TEXT);
CREATE TABLE IF NOT EXISTS ground (visit INTEGER, t REAL, item TEXT, a REAL, b REAL, z REAL);
CREATE TABLE IF NOT EXISTS spawns (zone TEXT, mob TEXT COLLATE NOCASE, a REAL, b REAL, z REAL);
CREATE TABLE IF NOT EXISTS item_reads (name TEXT COLLATE NOCASE, rank INTEGER, amp INTEGER, t REAL, facts TEXT, PRIMARY KEY (name, rank, amp));
CREATE TABLE IF NOT EXISTS item_lore (name TEXT COLLATE NOCASE PRIMARY KEY, t REAL, text TEXT);
CREATE TABLE IF NOT EXISTS spell_reads (name TEXT COLLATE NOCASE, rank INTEGER, t REAL, facts TEXT, PRIMARY KEY (name, rank));
CREATE TABLE IF NOT EXISTS players (name TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS resume (char TEXT PRIMARY KEY, token TEXT);
CREATE TABLE IF NOT EXISTS labels (mob TEXT PRIMARY KEY, named INTEGER);
CREATE TABLE IF NOT EXISTS encounters (key TEXT PRIMARY KEY, name TEXT, bosses TEXT);
CREATE INDEX IF NOT EXISTS kills_v ON kills (visit);
CREATE INDEX IF NOT EXISTS loot_v ON loot (visit);
CREATE INDEX IF NOT EXISTS cons_v ON cons (visit);
CREATE INDEX IF NOT EXISTS stats_v ON stats (visit);
CREATE INDEX IF NOT EXISTS factions_v ON factions (visit);
CREATE INDEX IF NOT EXISTS speech_v ON speech (visit);
CREATE INDEX IF NOT EXISTS resists_v ON resists (visit);
CREATE INDEX IF NOT EXISTS uses_v ON uses (visit);
"""


def connect(path=DB):
    """One connection for the reader thread and the UI; the app only uses it under its lock."""
    db = sqlite3.connect(path, check_same_thread=False)
    db.executescript(SCHEMA)
    backfill(db)
    db.commit()
    return db


def backfill(db):
    """Goodbyes recorded before they counted as kills."""
    for mob, bye in LEAVES.items():
        db.execute('INSERT INTO kills SELECT visit, t, npc FROM speech s WHERE npc = ? AND instr(text, ?) AND NOT EXISTS '
                   '(SELECT 1 FROM kills k WHERE k.visit = s.visit AND k.t = s.t AND k.mob = s.npc)', (mob, bye))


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
        self.seen = {}         # lower-case mob -> [first, last line, damage taken, melee hits, their sum, biggest, all damage done]
        self.died = {}         # lower-case mob -> [last death, rowid of its stats]
        self.placed = None     # (what you said, a, b) of a ground item just saved, for the app to take
        self.spotted = None    # (base zone, mob, a, b, z) of a /loc after a kill: the app asks if it spawns there
        self.changes = 0       # goes up with every change, so the UI knows when to redraw
        self.loot_changes = 0  # the same for loot alone
        self.fac_changes = 0   # and for factions
        self.talk_changes = 0  # and for what NPCs say
        self._quiet()
        self.standing = []     # [(t, faction, up?, points or None at the end of the scale)] whose kill or trade comes next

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
            if m and (m[1] or m[3] == self.parser.me):
                base = version(m[1] or m[4])[0]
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
        if self.waiting and t - self.waiting[0][0] > AGGRO:
            self._settle(t)
        if msg.startswith('You say') and (m := RE_GROUND.match(msg)):
            self.ground = t, m[1]
        elif msg.startswith('Your Location is ') and (m := RE_LOC.match(msg)):
            if t - self.ground[0] <= PLACE:
                self._add('ground', t, self.ground[1], *map(float, m.groups()))
                self.placed = self.ground[1], float(m[1]), float(m[2])
                self.ground = 0, ''
            elif t - self.corpse[0] <= PLACE:
                self.spotted = version(self.zone)[0], self.corpse[1], *map(float, m.groups())
                self.corpse = 0, ''   # one question per kill
        elif " '" in msg and (m := RE_SAY.match(msg)) and not RE_LOOKUP.match(msg):
            self.said = t, m[1]
        elif " '" in msg and (m := RE_SPEECH.match(msg)):
            self._speech(t, m[1], m[2].strip())
        elif msg.startswith('You offered ') and (m := RE_OFFER.match(msg)):
            who, item = clean(m[3]).lower(), m[2] if m[1] == '1' else f'{m[1]} {m[2]}'
            old = self.gave[2] if self.gave[1] == who and t - self.gave[0] <= 1 else []
            self.gave = t, who, old + [item] * (item not in old)
        elif msg.startswith('Your faction standing') and (m := RE_FACTION.match(msg)):
            up = m[3] == 'better' if m[3] else int(m[2]) > 0
            self.standing.append((t, m[1], up, abs(int(m[2])) if m[2] else None))
        elif self.standing and (m := RE_TRADE.match(msg)):   # several hand-ins can be waiting for the one trade
            self._standing(clean(m[1]), 1)
        elif self.parser.hit:
            self._hit(t, *self.parser.hit)
            if self.parser.hit[3] > 0:   # not a heal: the game credits your lifetap to the mob it hit
                self._use(t, self.parser.hit[0], self.parser.hit[2], ' taken ' in msg)
            if msg.startswith('You hit ') and (m := RE_LANDED.match(msg)):
                self._cast(t, m[1], m[3], m[2], 0)
        elif ' casting ' in msg and (m := RE_CAST.match(msg)):
            self._use(t, m[1], m[2], cast=True)
        elif ' resisted your ' in msg and (m := RE_RESIST.match(msg)):
            self._cast(t, m[1], m[2], '', 1)
        elif ' slain ' in msg:
            m = RE_YOU_SLEW.match(msg)
            if dead := m or RE_SLAIN_BY.match(msg):
                self.fell = t, clean(dead[1]).lower()
            if self.standing and (who := m or RE_SLAIN_BY.match(msg)):
                self.standing = [s for s in self.standing if t - s[0] <= 1]
                self._standing(clean(who[1]), 0)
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

    def _cast(self, t, mob, spell, school, resisted):
        """A spell of yours that hit or was resisted. No redraw for these: the kill that follows does it."""
        self.db.execute('INSERT INTO resists VALUES (?,?,?,?,?,?)', (self.visit, t, clean(mob).lower(), spell, school, resisted))

    def _use(self, t, mob, name, ticks=False, cast=False):
        """A spell or skill of somebody else, from its cast or from what it did. Players nobody named yet get in too; share.py leaves them out."""
        if name in MELEE:
            if name not in SKILLS:
                return
            name = name.capitalize()
        if not mob or name == 'heal' or name.startswith(SHIELD) or mob in ('You', self.parser.me) or mob in self.players:
            return
        u = self.used.setdefault((clean(mob).lower(), name), [0, 0, 0])   # times, last cast, last sign of it
        new = cast or (t - u[2] > TICKS if ticks else t > u[2] and t - u[1] > LANDS)
        u[0] += new
        if new and u[0] <= TWICE:
            self.db.execute('INSERT INTO uses VALUES (?,?,?,?)', (self.visit, t, clean(mob).lower(), name))
        u[1:] = t if cast else u[1], t

    def _enter(self, t, zone):
        base, size, tier = version(zone)
        special = size or tier
        if zone == self.zone and base not in self.pending and special:
            return
        self._close(t)
        self._settle(t, True)
        self._quiet()
        self.seen, self.died, self.standing = {}, {}, []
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
        for table in ('kills', 'loot', 'cons', 'stats', 'factions', 'speech', 'resists', 'uses', 'ground'):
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

    def _hit(self, t, src, tgt, ability, n):
        """Damage or a heal (n < 0). The log never says a mob's HP, but the damage it took until it died, less what it
        was healed for, is it: the last hit is cut to the HP that was left."""
        for name, took in (tgt, True), (src, False):
            k = name.lstrip('*#').lower()
            if not k or not took and n < 0:
                continue
            self.fought[k] = t
            if self.waiting:
                self._settle(t)
            dead = self.died.get(k)
            if dead and dead[1] and dead[0] < t <= dead[0] + ALONE:   # another one was alive: damage was shared
                self.db.execute('DELETE FROM stats WHERE rowid=?', (dead[1],))
                dead[1] = None
            s = self.seen.get(k)
            if s is None or t - s[1] > FIGHT_TIMEOUT:
                if n < 0:
                    continue
                s = self.seen[k] = [t, t, 0, 0, 0, 0, 0]
            s[1] = t
            if took:
                s[2] += n
            else:
                s[6] += n
                if ability in MELEE:
                    s[3] += 1
                    s[4] += n
                    s[5] = max(s[5], n)

    def _stats(self, t, mob):
        k = mob.lower()
        s, dead = self.seen.pop(k, None), self.died.get(k)
        row = None
        if s and s[2] > 0 and t - s[1] <= FIGHT_TIMEOUT and (not dead or s[0] > dead[0] + ALONE):
            row = self.db.execute('INSERT INTO stats VALUES (?,?,?,?,?,?,?,?,?)',
                                  (self.visit, t, k, s[2], max(1, t - s[0]), *s[3:])).lastrowid
        self.died[k] = [t, row]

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
        self._stats(t, mob)

    def _add(self, table, t, *row):
        self.db.execute(f'INSERT INTO {table} VALUES (?,?{",?" * len(row)})', (self.visit, t, *row))
        if table == 'kills':
            self.corpse = t, row[0]
        self.changes += 1
        self.loot_changes += table in ('loot', 'ground')
        self.fac_changes += table == 'factions'
        self.talk_changes += table == 'speech'

    def _quiet(self):
        self.used = {}        # (lower-case mob, spell or skill) -> see _use
        self.ground = 0, ''   # (when, item) of a /say ground that waits for its /loc
        self.corpse = 0, ''   # (when, mob) of the last kill, for a /loc after it
        self.said, self.gave, self.fell = (0, ''), (0, '', []), (0, '')   # (when, what you said), (when, to whom, [items]), (when, who died)
        self.fought, self.spoke = {}, {}   # lower-case name -> last blow given or taken; -> (when, how, cue) of its last answer to you
        self.waiting = []   # [(t, npc, text)] with no trigger so far: a threat, if a fight with it starts

    def _speech(self, t, npc, text):
        """The log does not say why an NPC speaks: it is taken from what happened just before (or, for a threat, after)."""
        npc = clean(RE_ACTING.sub('', npc)).removesuffix("'s corpse")
        k = npc.lower()
        if npc in LEAVES and LEAVES[npc] in text:
            self._add('kills', t, npc)   # not _stats: he leaves with health left
        if npc in self.players or npc == self.parser.me or '.' in npc or RE_CHATTER.search(text):
            return
        how = cue = ''
        hail = re.match(r'hail, *(.+)$', self.said[1], re.I)
        last = self.spoke.get(k)
        if self.gave[1] == k and t - self.gave[0] <= ANSWER:
            how, cue = 'gave', ', '.join(self.gave[2])
        elif t - self.said[0] <= ANSWER and (not hail or hail[1].strip().lower().lstrip('*#') == k):
            how, cue = 'said', self.said[1]
        elif last and t - last[0] <= 2 * ANSWER:   # still talking
            how, cue = last[1:]
        if how:
            self.spoke[k] = t, how, cue
            # ponytail: a player answering you nearby within 3 s would pass for an NPC, unless a channel, /who or tell named them before
            if how == 'gave' or hail or not self.parser.is_friendly(npc):
                self._add('speech', t, npc, how, cue, text)
        elif self.parser.is_friendly(npc) and k not in self.fought:
            self.waiting.append((t, npc, text))   # one plain word: a player or a pet, unless a fight shows it is a mob
        elif self.fell[1] == k and t - self.fell[0] <= 1:
            self._add('speech', t, npc, 'death', '', text)
        elif t - self.fought.get(k, 0) <= FIGHT_TIMEOUT:
            if not self.parser.is_friendly(npc):
                self._add('speech', t, npc, 'fight', '', text)
        else:
            self.waiting.append((t, npc, text))

    def _settle(self, t, close=False):
        """Lines that waited: a fight with the speaker began, or none did in AGGRO seconds."""
        left = []
        for s, npc, text in self.waiting:
            fight = self.fought.get(npc.lower(), 0) >= s
            if not fight and not close and t - s <= AGGRO:
                left.append((s, npc, text))
            elif npc not in self.players and not self.parser.is_friendly(npc):
                self._add('speech', s, npc, 'attack' if fight else '', '', text)
        self.waiting = left

    def _standing(self, src, trade):
        for t, faction, up, n in self.standing:
            self._add('factions', t, faction, src, trade, up, n)
        self.standing = []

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
    for mob, named in name_marks(db).items():
        (out.add if named else out.discard)(mob)
    return out


def name_marks(db):
    """{lower-case mob: named?} from what is known for sure: the game's 'a rare creature', then your own label."""
    marks = {m.lower(): True for m, in db.execute('SELECT DISTINCT mob FROM cons WHERE rare')}
    marks.update((mob, bool(named)) for mob, named in db.execute('SELECT mob, named FROM labels'))
    return marks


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


def mob_stats(rows):
    """[(hp, secs, hits, melee, top, dmg)], one per kill -> what the NPC tab shows. The lowest and highest tenth of
    the HP values are left out: a mob fought partly out of range of your log reads low."""
    if not rows:
        return None
    hp = sorted(r[0] for r in rows)
    cut = len(hp) // 10
    hits, dmg, secs = (sum(r[i] for r in rows) for i in (2, 5, 1))
    return {'kills': len(rows), 'hp': int(median(hp)), 'low': hp[cut], 'high': hp[-1 - cut],
            'secs': int(median(r[1] for r in rows)), 'top': max(r[4] for r in rows),
            'avg': sum(r[3] for r in rows) / hits if hits else 0, 'dps': dmg / secs}


def resists(db, ids, base):
    """{lower-case mob: [(spell, damage type or '', times resisted, tries or None)]} in these visits of a zone, most resisted first.
    Spells nothing ever resisted are left out. One that does no direct damage leaves no line when it lands: no tries."""
    school = {s: x for s, x, n in db.execute('SELECT spell, MAX(school), SUM(resisted) FROM resists GROUP BY spell') if n}
    sums = {}
    for v, mob, spell, n, tries in db.execute('SELECT visit, mob, spell, SUM(resisted), COUNT(*) FROM resists WHERE visit IN '
                                              '(SELECT id FROM visits WHERE base=?) GROUP BY visit, mob, spell', (base,)):
        if v in ids and spell in school:
            r = sums.setdefault(mob, {}).setdefault(spell, [0, 0])
            r[0] += n
            r[1] += tries
    return {mob: sorted(((s, school[s], n, tries if school[s] else None) for s, (n, tries) in d.items()),
                        key=lambda r: (-r[2], -(r[3] or 0), r[0])) for mob, d in sums.items()}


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
    """Everything the NPC tab shows for a zone (key None) or one version of it (its tier None: any difficulty)."""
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
    mobs, chests, encs, stats = {}, {}, {}, {}
    ids = {v.id for v in vs}
    for v, mob, *row in db.execute('SELECT visit, mob, hp, secs, hits, melee, top, dmg FROM stats WHERE visit IN '
                                   '(SELECT id FROM visits WHERE base=?)', (base,)):
        if v in ids:
            stats.setdefault(mob, []).append(row)

    held = resists(db, ids, base)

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
    spots = {}
    for mob, *at in db.execute('SELECT mob, a, b, z FROM spawns WHERE zone=? ORDER BY rowid', (base,)):
        spots.setdefault(mob.lower(), []).append(tuple(at))
    rows = []
    for k, m in mobs.items():
        lv = levels.get(k, ())
        seen = [v for v in m['seen'] if v in counted]
        rows.append({'name': m['name'], 'named': k in named, 'kills': m['kills'],
                     'level': f'{min(lv)}–{max(lv)}' if len(lv) > 1 else str(*lv),
                     # over every version at once a count says nothing: each has its own mobs
                     'spawn': spawn_label(seen, counted, k in named, crawl) if key and counted and m['kills'] else '',
                     'stats': mob_stats(stats.get(k)), 'resists': held.get(k, []), 'drops': drops(m['loot']), 'spawns': spots.get(k, [])})
    rows.sort(key=lambda r: (not r['kills'], not r['named'], -r['kills'], r['name'].lower()))
    return {'visits': vs, 'mobs': rows,
            'encounters': [{**e, 'loot': sorted(([d[0], len(d[1]), *d[2:]] for d in e['loot'].values()),
                                                key=lambda d: (-d[1], d[0]))}
                           for e in sorted(encs.values(), key=lambda e: -e['clears'])],
            'chests': {src: drops(r) for src, r in sorted(chests.items())}}


def faction_sources(db):
    """[(faction, src, handed in?, raises it?, zone, times, least, most points or None, last time)]: what your kills and hand-ins did.
    A change at the end of the scale has no points, so its amount is unknown until it happens away from it."""
    return db.execute('SELECT faction, MIN(src), trade, up, base, COUNT(*), MIN(n), MAX(n), MAX(t) FROM factions JOIN visits ON id = visit '
                      'GROUP BY faction, LOWER(src), trade, up, base').fetchall()


def speech(db, me=''):
    """What NPCs said to or near you: {lower-case name: {'name', 'zones': {base}, 'n', 'last', 'lines': [{'text', 'n', 'how', 'cues': [..], 'zones'}]}},
    the lines in the order first heard. A line's how is what set it off most often; your name in it is written as 'you'."""
    out, players = {}, {r[0] for r in db.execute('SELECT name FROM players')}
    for npc, how, cue, text, t, base in db.execute('SELECT npc, how, cue, text, t, base FROM speech JOIN visits ON id = visit ORDER BY t'):
        if npc in players:   # known as a player only later in the log
            continue
        k = npc.lower()
        if me:
            text = re.sub(rf'\b{re.escape(me)}\b', 'you', text)
        text = re.sub(r'(?<=, )([A-Z][a-z]+)(?=[.!?,]|$)', lambda m: '(player)' if m[1] in players and m[1].lower() != k else m[1], text)
        p = out.setdefault(k, {'name': npc, 'zones': set(), 'n': 0, 'last': 0, 'lines': {}})
        ln = p['lines'].setdefault(text, {'text': text, 'n': 0, 'hows': {}, 'cues': {}, 'zones': set()})
        for x in (p, ln):
            x['n'] += 1
            x['zones'].add(base)
        p['last'] = t
        ln['hows'][how] = ln['hows'].get(how, 0) + 1
        if cue:
            c = ln['cues'].setdefault(cue.lower(), [cue, 0, how])
            c[1] += 1
    for p in out.values():
        p['lines'] = list(p['lines'].values())
        for ln in p['lines']:
            known = {h: n for h, n in ln['hows'].items() if h} or ln['hows']   # one seen trigger says more than ten unknown
            ln['how'] = max(HOWS, key=lambda h: known.get(h, 0))
            ln['cues'] = [c[0] for c in sorted(ln['cues'].values(), key=lambda c: -c[1]) if c[2] == ln['how']]
    return out


# ---- your corrections (kept when a log is read again) ----
def spawns(db, zone, mob):
    """[(a, b, z)] where you said a mob spawns in a base zone."""
    return db.execute('SELECT a, b, z FROM spawns WHERE zone=? AND mob=? ORDER BY rowid', (zone, mob)).fetchall()


def spawn_known(db, zone, mob, *at):
    return any(all(abs(x - y) < SPOT for x, y in zip(s, at)) for s in spawns(db, zone, mob))


def add_spawn(db, zone, mob, *at):
    if not spawn_known(db, zone, mob, *at):
        db.execute('INSERT INTO spawns VALUES (?,?,?,?,?)', (zone, mob, *at))
        db.commit()


def drop_spawn(db, zone, mob, *at):
    db.execute('DELETE FROM spawns WHERE zone=? AND mob=? AND a=? AND b=? AND z=?', (zone, mob, *at))
    db.commit()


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
    # a cast and its hit are one use, so are the ticks of one spell; plain blows, heals, shields, you and known players are none
    p = Parser('Hero')
    rec = Recorder(udb := connect(':memory:'), p, 'Hero_server')
    for s, x in ((0, "Isolde tells the group, 'hi'"), (1, 'You have entered Fen.'), (2, 'A bog shaman begins casting Frost.'), (4, 'a bog shaman hit you for 9 points of cold damage by Frost.'),
                 (5, 'You have taken 5 damage from Rot by a bog shaman.'), (11, 'You have taken 5 damage from Rot by a bog shaman.'), (20, 'A bog shaman kicks YOU for 3 points of damage.'), (20, 'A bog shaman kicks Isolde for 3 points of damage.'),
                 (21, 'A bog shaman slashes YOU for 3 points of damage.'), (22, 'a bog shaman healed you for 5 hit points by Drain.'), (23, 'Isolde begins casting Heal.'), (23, 'You begin casting Zap.'),
                 (24, "YOU are pierced by a bog shaman's thorns for 2 points of non-melee damage!"), (30, 'A bog shaman kicks YOU for 3 points of damage.'), (31, 'A bog shaman kicks YOU for 3 points of damage.'), (40, 'You have taken 5 damage from Rot by a bog shaman.')):
        for part in (p, rec):
            part.feed(f'[Mon Dec 21 10:00:{s:02} 2026] {x}')
    assert udb.execute('SELECT mob, name, COUNT(*) FROM uses GROUP BY 1, 2').fetchall() == [('a bog shaman', 'Frost', 1), ('a bog shaman', 'Kick', 2), ('a bog shaman', 'Rot', 2)], udb.execute('SELECT * FROM uses').fetchall()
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

    # ground items: the /loc after a /say ground, in the same zone and soon after
    for _ in range(2):
        p = Parser('Hero')
        rec = Recorder(db, p, 'Hero_server')
        for ln in '''\
00:00 You have entered Fen.
00:10 Your Location is 1.00, 2.00, 3.00
00:20 You say, 'ground Rat Ear +1 '
00:30 Your Location is 143.93, -513.69, 27.25
00:40 Your Location is 5.00, 5.00, 5.00
01:00 You say, 'Ground: Bone Chips'
04:00 Your Location is 6.00, 6.00, 6.00
05:00 Galen says, 'ground Rat Ear'
05:01 You say, 'underground Rat Ear'
05:02 Your Location is 7.00, 7.00, 7.00
06:00 You say, 'ground Rat Ear'
06:05 You have entered Town.
06:10 Your Location is 8.00, 8.00, 8.00'''.splitlines():
            ln = f'[Tue Dec 22 08:{ln[:5]} 2026] {ln[6:]}'
            p.feed(ln)
            rec.feed(ln)
    assert db.execute('SELECT item, a, b, z FROM ground').fetchall() == [('Rat Ear +1', 143.93, -513.69, 27.25)]
    assert rec.placed == ('Rat Ear +1', 143.93, -513.69)

    # spawn points: the first /loc after a kill is only a question; what you confirm stays when the log is read again
    for _ in range(2):
        p, asked = Parser('Hero'), []
        rec = Recorder(db, p, 'Hero_server')
        for ln in '''\
00:00 You have entered Fen 2 (Refined).
00:10 Your Location is 1.00, 2.00, 3.00
00:20 You have slain a fen rat!
00:25 You have slain a fen snake!
00:30 Your Location is 10.50, -20.00, 3.00
00:31 Your Location is 11.00, -20.00, 3.00
01:00 You have slain a fen rat!
01:01 You say, 'ground Rat Tail'
01:02 Your Location is 5.00, 5.00, 5.00
01:03 Your Location is 6.00, 6.00, 6.00
02:00 You have slain a fen rat!
04:01 Your Location is 7.00, 7.00, 7.00
05:00 You have slain a fen rat!
05:01 You have entered Town.
05:02 Your Location is 8.00, 8.00, 8.00'''.splitlines():
            ln = f'[Tue Dec 22 09:{ln[:5]} 2026] {ln[6:]}'
            p.feed(ln)
            rec.feed(ln)
            if rec.spotted:
                asked.append(rec.spotted)
                rec.spotted = None
        assert asked == [('Fen', 'a fen snake', 10.5, -20, 3), ('Fen', 'a fen rat', 6, 6, 6)], asked
        for q in asked:
            add_spawn(db, *q)
    add_spawn(db, 'Fen', 'A fen snake', 90, 0, 3)
    assert spawns(db, 'Fen', 'a fen snake') == [(10.5, -20, 3), (90, 0, 3)] and spawn_known(db, 'Fen', 'a fen snake', 0, -10, 3)
    drop_spawn(db, 'Fen', 'a fen snake', 10.5, -20, 3)
    assert spawns(db, 'Fen', 'a fen snake') == [(90, 0, 3)] and not spawns(db, 'Town', 'a fen snake')

    # HP and hits: damage shields count, heals come off, and two of one name at once are left out
    lines = '''\
00:00 You have entered Cave.
01:00 A bat bites YOU for 5 points of damage.
01:01 You slash a bat for 60 points of damage.
01:02 A bat is tormented by YOUR frost for 10 points of non-melee damage.
01:03 A bat healed itself for 20 hit points by Mend.
01:04 A bat bites YOU for 9 points of damage.
01:05 a bat has taken 50 damage from your Bane.
01:10 You have slain a bat!
02:00 You slash a bat for 100 points of damage.
02:01 You have slain a bat!
02:04 A bat bites YOU for 30 points of damage.
02:05 You slash a bat for 70 points of damage.
02:06 You have slain a bat!
03:00 You slash a bat for 102 points of damage.
03:04 You have slain a bat!'''
    for _ in range(2):
        p = Parser('Hero')
        rec = Recorder(db, p, 'Hero_server')
        for ln in lines.splitlines():
            ln = f'[Tue Dec 22 10:{ln[:5]} 2026] {ln[6:]}'
            p.feed(ln)
            rec.feed(ln)
    bat, = view(db, 'Cave')['mobs']
    db2 = connect(':memory:')
    p = Parser('Hero')
    rec = Recorder(db2, p, 'Hero_x')
    for ln in ('You have entered Crypt.', 'You hit a crypt bat for 9 points of fire damage by Zap II.', 'You hit a crypt bat for 9 points of fire damage by Zap II. (Critical)',
               'A crypt bat resisted your Zap II!', 'A crypt bat resisted your Slow!', 'You hit a crypt bat for 9 points of magic damage by Never Fails.',
               "Bob tells the group, 'a crypt bat resisted your Zap II!'", 'You have slain a crypt bat!'):
        p.feed('[Mon Dec 21 09:00:00 2026] ' + ln)
        rec.feed('[Mon Dec 21 09:00:00 2026] ' + ln)
    assert view(db2, 'Crypt')['mobs'][0]['resists'] == [('Zap II', 'fire', 1, 3), ('Slow', '', 1, None)], view(db2, 'Crypt')['mobs']
    assert bat['kills'] == 4 and bat['stats'] == {'kills': 2, 'hp': 101, 'low': 100, 'high': 102, 'secs': 7, 'top': 9,
                                                  'avg': 7, 'dps': 1}, bat

    # a faction change belongs to the kill or the trade right after it
    lines = '''\
00:00 You have entered Hill.
01:00 Your faction standing with Orcs has been adjusted by -5.
01:00 Your faction standing with Elves could not possibly get any better.
01:00 You receive 3 gold from the corpse.
01:00 An orc pawn has been slain by Isolde!
01:01 Your faction standing with Orcs has been adjusted by -8.
01:01 You have slain an orc pawn!
02:00 Your faction standing with Elves has been adjusted by 11.
02:00 You receive 5 copper from Elder Fay.
02:00 Your faction standing with Elves has been adjusted by 11.
02:01 You complete the trade with Elder Fay.
03:00 Your faction standing with Orcs has been adjusted by -99.
03:09 You have slain a bat!'''
    for _ in range(2):
        p = Parser('Hero')
        rec = Recorder(db, p, 'Hero_server')
        for ln in lines.splitlines():
            ln = f'[Wed Dec 23 10:{ln[:5]} 2026] {ln[6:]}'
            p.feed(ln)
            rec.feed(ln)
    assert sorted((r[:8] for r in faction_sources(db)), key=str) == [
        ('Elves', 'Elder Fay', 1, 1, 'Hill', 2, 11, 11), ('Elves', 'an orc pawn', 0, 1, 'Hill', 1, None, None),
        ('Orcs', 'an orc pawn', 0, 0, 'Hill', 2, 5, 8)], faction_sources(db)

    # what set a line off is what happened just before it, or the fight that follows
    lines = '''\
00:00 You have entered Dock.
00:01 Isolde tells the group, 'hi'
00:10 You say, 'Hail, Elder Fay'
00:11 Elder Fay says, 'Hello there, Hero.  Do you want a [task]?'
00:12 Isolde says, 'Hail, Elder Fay'
00:16 Elder Fay says, 'Or [another one]?'
01:00 You offered 1 Rat Ear to Elder Fay.
01:00 You offered 1 Rat Tail to Elder Fay.
01:01 Elder Fay says 'Thanks, Hero!'
02:00 A smuggler says, 'Time to die, Isolde.'
02:04 A smuggler hits YOU for 5 points of damage.
02:06 A smuggler says, 'Time to die, Hero.'
02:20 You have slain a smuggler!
02:20 A smuggler says, 'Argh!'
03:00 Klok Fay says, 'Welcome to my shop, Hero. You would probably find a Coin handy.'
03:01 Fluffy says, 'Attacking a rat Master.'
03:02 Stranger says, 'anyone selling?'
04:00 Old Tom suddenly gasps and says, 'It's gone!'
05:00 You have entered Town.'''
    for _ in range(2):
        p = Parser('Hero')
        rec = Recorder(db, p, 'Hero_server')
        for ln in lines.splitlines():
            ln = f'[Thu Dec 24 10:{ln[:5]} 2026] {ln[6:]}'
            p.feed(ln)
            rec.feed(ln)
    d = speech(db, 'Hero')
    assert set(d) == {'elder fay', 'a smuggler', 'old tom'}, set(d)
    assert [(x['text'], x['how'], x['cues']) for x in d['elder fay']['lines']] == [
        ('Hello there, you.  Do you want a [task]?', 'said', ['Hail, Elder Fay']), ('Or [another one]?', 'said', ['Hail, Elder Fay']),
        ('Thanks, you!', 'gave', ['Rat Ear, Rat Tail'])], d['elder fay']
    assert [(x['text'], x['how'], x['n']) for x in d['a smuggler']['lines']] == [
        ('Time to die, (player).', 'attack', 1), ('Time to die, you.', 'fight', 1), ('Argh!', 'death', 1)], d['a smuggler']
    assert d['old tom']['lines'][0]['text'] == "It's gone!" and d['old tom']['lines'][0]['how'] == '' and d['old tom']['zones'] == {'Dock'}

    # a boss that leaves counts as killed, also in a database written before that
    db.execute("INSERT INTO speech VALUES (999, 5, 'Venril Sathir', 'fight', '', 'I take my leave.')")
    rec._speech(p._t, 'Venril Sathir', "ENOUGH!  It's time I take my leave.")
    rec._speech(p._t, 'Venril Sathir', 'You will not evade me, Hero!')
    left = lambda: db.execute("SELECT COUNT(*) FROM kills WHERE mob = 'Venril Sathir'").fetchone()[0]
    assert left() == 1, left()
    for _ in range(2):
        backfill(db)
    assert left() == 2, left()

    class V:
        def __init__(self, party): self.party = party
    a, b, c, g = V(0), V(0), V(0), V(1)
    assert spawn_label([a, b, c], [a, b, c], True, True) == 'Always so far (3 of 3)'
    assert spawn_label([a, b], [a, b, c], True, True) == 'Sometimes (2 of 3)'
    assert spawn_label([a, b], [a, b, g], True, True) == '2 of 3, 1 unknown (group)'
    assert spawn_label([a, b], [a, b, c], False, True) == 'Seen in 2 of 3'
    print('ok')
