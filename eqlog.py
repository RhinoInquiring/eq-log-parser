"""EverQuest Legends log parser: fights (encounters) and play sessions."""
import os
import re
from bisect import bisect_left, bisect_right
from collections import deque
from datetime import datetime

FIGHT_GAP = 10       # out-of-combat countdown: fight ends 10 s after the last mob dies with no new damage
FIGHT_TIMEOUT = 30   # no kill since the last damage (mob fled, you ran): end after this much quiet
SESSION_GAP = 1800   # seconds without any log line that ends a session
CAST_LAND = 4        # your spell hit within this many s of beginning to cast it is that cast (they land in 0-3 s)
RUN_BACK = 3 * 3600  # back in the same zone within this many s = the same run of it
STEP = 5             # seconds per point in the DPS-over-time series

MONTHS = {m: i for i, m in enumerate(
    ('Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'), 1)}

_BASES = ('hit slash bash kick punch cleave bite crush pierce shoot smite claw slice smash '
          'strike backstab sting reave maul throw gore rend slam sweep').split()
VERBS = {'frenzy on': 'frenzy', 'frenzies on': 'frenzy'}
for _b in _BASES:
    VERBS[_b] = _b
    VERBS[_b + ('es' if _b.endswith(('sh', 'ch', 's', 'x')) else 's')] = _b
MELEE = set(VERBS.values())
_V = '|'.join(sorted(map(re.escape, VERBS), key=len, reverse=True))

RE_SPELL = re.compile(r'^(.+?) hit (.+?) for (\d+) points? of \w+ damage by (.+?)\.(?: \((.+)\))?$')
RE_MELEE = re.compile(rf'^(.+?) ({_V}) (.+?) for (\d+) points? of damage\.(?: \((.+)\))?$')
RE_AVOID = re.compile(rf'^(.+?) (?:tries|try) to (?:{_V}) (.+?), but (.+)!(?: \(.+\))?$')   # '... but misses! (Riposte)'
AVOID = ('miss', 'dodge', 'parry', 'block', 'riposte', 'absorb')
_OUTCOME = {'miss': 'miss', 'misses': 'miss', 'dodge': 'dodge', 'dodges': 'dodge', 'parry': 'parry',
            'parries': 'parry', 'block': 'block', 'blocks': 'block', 'riposte': 'riposte', 'ripostes': 'riposte'}


def outcome(text):
    """'YOU parry' -> 'parry', 'misses' -> 'miss', "x's magical skin absorbs the blow" -> 'absorb'."""
    if text.endswith('absorbs the blow'):
        return 'absorb'
    return _OUTCOME.get(text.rsplit(' ', 1)[-1].lower(), 'other')
RE_DOT = re.compile(r'^(.+?) (?:has|have) taken (\d+) damage (?:from your (.+?)|from (.+?) by (.+?)|by (.+?))\.(?: \((.+)\))?$')
SHIELD = 'Damage shield'
# 'a gnoll is tormented by YOUR frost for 12 points of non-melee damage.', "YOU are burned by x's flames for ..."
RE_SHIELD = re.compile(r"^(.+?) (?:is|are) \w+ by (YOUR|.+?)(?:'s?)? (\w+) for (\d+) points? of non-melee damage[.!]")
RE_HEAL = re.compile(r'^(.+?) healed (.+?)(?: over time)? for (\d+)(?: \((\d+)\))? hit points(?: by (.+?))?\.')   # healed (the heal's full size)
RE_CAST = re.compile(r'^(.+?) begins? casting (.+?)\.$')
RE_SLAIN_BY = re.compile(r'^(.+?) (?:has|have) been slain by (.+?)!$')
RE_YOU_SLEW = re.compile(r'^You have slain (.+?)!$')
RE_XP = re.compile(r'^You gain (?:party )?experience(?: \(with a bonus\))?!(?: \(([\d.]+)%\))?')
RE_LEVEL = re.compile(r'Welcome to level (\d+)!')
RE_COIN = re.compile(r'^You receive (.+?) (?:from the corpse|as your split)\.$')
RE_COINS = re.compile(r'(\d+) (platinum|gold|silver|copper)')
COPPER = {'platinum': 1000, 'gold': 100, 'silver': 10, 'copper': 1}
# '--You have looted a X from a gnoll's corpse.--' (kept), 'You looted 2 X from a gnoll's corpse and sold it for ...',
# '... and stored it in your currency', '... to create a X +1'; chests: 'from Chest .--', 'from Reward Chest and sold ...'
RE_LOOT = re.compile(r"^(--You have|You) looted (?:an? |(\d+) )?(.+?) from (.+?)(?:'s corpse)?\s*"
                     r"(?:\.--|and (?:sold|stored|merged) .*|to create .*)$")
RE_MADE = re.compile(r'(?:corpse|Chest) +to create (?:an? )?(.+)$')   # it went into the copy you hold
RE_MERGED = re.compile(r'^You have successfully merged two items together to create a new item: (.+)$')
RE_DESTROYED = re.compile(r'^You successfully destroyed (\d+) (.+)\.$')
RE_OFFERED = re.compile(r'^You offered (\d+) (.+) to (.+)\.$')   # not '1,000 Platinum'
RE_TRADED = re.compile(r'^You complete the trade with (.+)\.$')
RE_AA = re.compile(r'^You have gained (an|\d+) ability points?(?:\(s\))?!\s+You now have (\d+) ability point')
RE_AA_BUY = re.compile(r'^You have (?:improved (.+) (\d+)|gained the ability "(.+)") at a cost of (\d+) ability points?\.')
RE_AA_REFUND = re.compile(r'^You have been refunded (\d+) AA points? for the alternate ability (.+)\.$')
RE_AA_ROW = re.compile(r'^Ability #(\d+): (.+)$')   # '/alternateadv list': this, 'Description: ...' (some more lines), 'Cost per Level: 3'
RE_FACTION = re.compile(r'^Your faction standing with (.+?) (?:has been adjusted by (-?\d+)|could not possibly get any (better|worse))\.')
RE_WHO = re.compile(r'^\[\d+ ([A-Z]{3}(?:/[A-Z]{3})*)\] (\S+) ')   # /who: '[55 SHD/MNK/SHM] Name (Race) ...'
RE_STANCE = re.compile(r'^You assume an? (.+?) stance\.$')
RE_INVOKE = re.compile(r'^You begin reciting the (.+?) invocation\.$')   # no 'done' line: this is the switch
RE_ZONE = re.compile(r'^You have entered (?!an area)(.+?)\.$')

RE_INSTANCE = re.compile(r'^(?:Player \S+ creating instance (.+?) (\d+)|(\S+) has been added to (.+?))\.$')
VERSION = re.compile(r'(?: - (?:Solo|Group))?(?: \d+ \(\w+\))?$')   # what a raid, crawl or difficulty adds to a zone's name

RE_MY_PET = re.compile(r"^(\w+) told you, 'Attacking .+ Master\.'$")
RE_PET = re.compile(r'^([A-Z]\w+)`s (?:pet|warder|ward|familiar)$')   # 'Galen`s warder'
FAR = 'Not in your log (linked)'   # what a linked player did too far away, among their abilities
PET = 'Pet: '   # before what a pet did, in its owner's abilities
YOU = {'You', 'YOU', 'you', 'yourself', 'Yourself', 'YOUR', 'Your', 'your'}
SELF = {'himself', 'herself', 'itself'}


def player_from_path(path):
    m = re.match(r'eqlog_([^_]+)_', os.path.basename(path))
    return m.group(1) if m else 'You'


class Fight:
    __slots__ = ('start', 'end', 'last_dmg', 'last_kill', 'edges', 'heals', 'kills', 'target', 'xp',
                 'misses', 'avoid', 'series', 'sess', 'active', 'stances', 'invokes', 'uncast', 'me_series',
                 'visit', 'mine', 'far', 'run')

    def __init__(self, t):
        self.start = self.end = self.last_dmg = t
        self.last_kill = 0
        self.xp = 0.0         # % experience gained during this fight
        self.target = None    # last enemy a friendly damaged
        self.edges = {}       # (src, tgt, ability) -> [total, hits, max, crits]
        self.heals = {}       # (src, tgt, spell) -> [total, count, overheal]
        self.misses = {}      # src -> melee swings that missed / were avoided
        self.avoid = {}       # (attacker, defender, outcome) -> count; outcome in AVOID or 'other'
        self.series = {}      # STEP-second bucket -> friendly damage
        self.me_series = {}   # STEP-second bucket -> your own damage (no pets)
        self.mine = {}        # (STEP-second bucket, mob) -> damage by you and your pets; what linked meters get
        self.far = {}         # (linked player, mob or '') -> their damage your log did not see; see link.py
        self.run = None       # Parser.run as this fight began
        self.kills = []
        self.sess = -1        # index into Parser.sessions
        self.active = None    # combined combat seconds, for a merged session view
        self.stances, self.invokes = [], []   # your stance / invocation, in order, while this fight ran
        self.uncast = {}      # spell -> your hits with it that no cast of yours led to (procs)
        self.visit = -1       # index into its session's visits (zone it started in); -1 = before any zone line

    @property
    def duration(self):
        return self.active if self.active is not None else max(1, self.end - self.start + 1)

    @property
    def mobs(self):
        """Mobs in this fight: the ones killed, plus the one still being fought."""
        return len(self.kills) + (self.last_dmg > self.last_kill)

    def over(self, t):
        """True once combat has ended at time t (see FIGHT_GAP / FIGHT_TIMEOUT)."""
        all_dead = self.last_kill >= self.last_dmg
        return t - self.end > (FIGHT_GAP if all_dead else FIGHT_TIMEOUT)


def merge(fights):
    """One Fight holding the sum of several (a session view). DPS uses combined combat time."""
    m = Fight(fights[0].start if fights else 0)
    m.active = 0
    for f in fights:
        m.active += f.duration
        m.end, m.xp, m.target = max(m.end, f.end), m.xp + f.xp, f.target
        m.kills += f.kills
        m.stances += [x for x in f.stances if x not in m.stances]
        m.invokes += [x for x in f.invokes if x not in m.invokes]
        for k, n in f.uncast.items():
            m.uncast[k] = m.uncast.get(k, 0) + n
        for k, e in f.edges.items():
            g = m.edges.get(k)
            if g is None:
                m.edges[k] = list(e)
            else:
                g[0] += e[0]; g[1] += e[1]; g[3] += e[3]
                if e[2] > g[2]:
                    g[2] = e[2]
        for k, h in f.heals.items():
            g = m.heals.setdefault(k, [0, 0, 0])
            g[0] += h[0]; g[1] += h[1]; g[2] += h[2]
        for k, n in f.misses.items():
            m.misses[k] = m.misses.get(k, 0) + n
        for k, n in f.avoid.items():
            m.avoid[k] = m.avoid.get(k, 0) + n
        for k, n in f.far.items():
            m.far[k] = m.far.get(k, 0) + n
    m.active = max(1, m.active)
    return m


class Session:
    def __init__(self, t):
        self.start = self.end = t
        self.zones, self.levels, self.loot, self.fights = [], [], [], []
        self.visits = []      # [zone, entered at]: one per zone-in, a re-entry later is a new visit
        self.kills = self.copper = 0
        self.xp = 0.0


class Parser:
    def __init__(self, me):
        self.me = me
        self.fights, self.sessions = [], []
        self.fight = self.session = None
        self.my_pets = set()     # names of your pets, past ones too
        self.linked_pets = {}    # pet -> its owner, a linked player
        self.run = None          # the zone you are in as (zone, entered at, raid / crawl / instance?, instance number or '')
        self._made, self._left, self._relog = {}, {}, False   # zone an instance was made for -> number; zone -> (run, when you left)
        self.died = deque(maxlen=80)   # (t, mob) of kills
        self.mob_names = set()   # single-word names seen dying to a friendly
        self.casts = set()       # (caster, spell) seen with a "begins casting" line
        self.lines = 0
        self.live = False        # set by the reader once it reaches end of file
        self.last_t = 0
        self.classes = []        # e.g. ['SHD', 'MNK', 'SHM'] from the player's latest /who line
        self.stance = self.invocation = None   # yours, from the latest switch; None until the log shows one
        self.zone = None         # zone you are in, carried into a new session until the next zone line
        self.bag = []            # (t, item, what, how many) of changes to your bags, oldest first; see epic.Inventory.live
        self.aa_gains = []       # (t, points, unspent points then), oldest first
        self.aa_buys = []        # (t, ability, rank, cost); rank 0 = refunded; ability None = every one was reset
        self.aa_unspent = None   # points not spent; None = not known: no gain in the log yet, or all were reset since
        self.aa_list, self.aa_list_t, self.aa_list_classes = [], 0, []   # [id, ability, what it does, cost] of the latest list
        self._aa_row = None      # the row of that list still being read
        self.used = set()        # abilities you activated
        self.xp_bare, self.xp_stated = [], []   # when XP lines gave no % (at the level cap) / gave one
        self._offers = []        # (to whom, item, how many) in the trade window, until it completes or is cancelled
        self.achieved = set()    # achievements the log says you completed
        self.factions = []       # (t, faction, change, or 'better' / 'worse' = already at that end), oldest first
        self._fac_end = {}       # faction -> the end its last line said it is at
        self._pending = {}       # spell -> when you began casting it, until it lands or is interrupted
        self.spell_hits = {}     # spell -> [your hits, hits that landed as a cast of yours]
        self._skill_t, self.skill_hits = {}, {}   # your melee skill -> last hit time / how many hits
        self.with_skill = {}     # (spell, skill) -> uncast hits of spell in the same second as a hit of skill
        self.hit = None          # (source, target, ability, amount) of the line just read; a heal's amount is negative
        self._ts, self._t = None, 0

    # ponytail: "friendly" = you or any single-word name (players + pets); a single-word
    # name killed by a friendly is a mob. Charmed multi-word pets count as mobs.
    def owner(self, name):
        """Whose pet this is, or None. The log does not say it for other players' pets with a name of their own;
        linked players tell it."""
        if name in self.my_pets:
            return self.me
        if name in self.linked_pets:
            return self.linked_pets[name]
        m = '`' in name and RE_PET.match(name)
        return m[1] if m and self.is_friendly(m[1]) else None

    def is_friendly(self, name):
        if '`' in name and (m := RE_PET.match(name)):
            return m[1] not in self.mob_names
        return name == self.me or (name[:1].isupper() and ' ' not in name and '`' not in name
                                   and name not in self.mob_names)

    def _norm(self, name):
        if name in YOU:
            return self.me
        if name[:2] == 'A ' or name[:3] == 'An ':
            return name[0].lower() + name[1:]
        return name

    def feed(self, line):
        self.hit = None
        line = line.rstrip('\r\n')
        if len(line) < 28 or line[0] != '[' or line[25] != ']':
            if self._aa_row:   # a description's further lines have no time
                self._aa_row[2] += '\n' + line
            return
        self.lines += 1
        ts = line[1:25]
        if ts != self._ts:
            self._ts = ts
            try:
                self._t = datetime(int(ts[20:24]), MONTHS[ts[4:7]], int(ts[8:10]), int(ts[11:13]),
                                   int(ts[14:16]), int(ts[17:19])).timestamp()
            except (KeyError, ValueError):
                return
        t, msg = self._t, line[27:]
        self.last_t = t

        s = self.session
        if s is None or t - s.end > SESSION_GAP or msg.startswith('Welcome to EverQuest'):
            self._close_fight()
            self._relog = self._relog or msg.startswith('Welcome to EverQuest')
            s = self.session = Session(t)
            self.sessions.append(s)
            if self.zone:
                s.visits.append([self.zone, t])
        s.end = t

        if self._aa_row or msg.startswith('Ability #'):
            if self._aa_line(t, msg):
                return
        if msg[:1] == '[' and (m := RE_WHO.match(msg)) and m[2] == self.me:
            self.classes = m[1].split('/')
            return
        if msg.startswith('You have completed achievement: '):
            self.achieved.add(msg[32:].strip())
            return
        if " told you, 'Attacking " in msg and (m := RE_MY_PET.match(msg)):
            self.my_pets.add(m[1])
            return
        if msg.startswith('Your faction standing'):
            if m := RE_FACTION.match(msg):
                if m[2]:
                    self._fac_end.pop(m[1], None)
                    self.factions.append((t, m[1], int(m[2])))
                elif self._fac_end.get(m[1]) != m[3]:   # said again with every kill; once is enough
                    self._fac_end[m[1]] = m[3]
                    self.factions.append((t, m[1], m[3]))
            return
        if ' damage' in msg:
            if ' hit ' in msg and (m := RE_SPELL.match(msg)):
                self._dmg(t, m[1], m[2], m[4], int(m[3]), m[5])
                if m[1] == 'You':
                    self._my_spell(t, m[4])
                return
            if 'of damage.' in msg and (m := RE_MELEE.match(msg)):
                if m[1] == 'You':
                    sk = VERBS[m[2]]
                    self._skill_t[sk] = t
                    self.skill_hits[sk] = self.skill_hits.get(sk, 0) + 1
                return self._dmg(t, m[1], m[3], VERBS[m[2]], int(m[4]), m[5])
            if 'taken ' in msg and (m := RE_DOT.match(msg)):
                if m[3]:
                    return self._dmg(t, 'You', m[1], m[3], int(m[2]), m[7])
                if m[4]:
                    return self._dmg(t, m[5], m[1], m[4], int(m[2]), m[7])
                return self._dmg(t, '', m[1], m[6], int(m[2]), m[7])
            if 'non-melee' in msg and (m := RE_SHIELD.match(msg)):
                return self._dmg(t, m[2], m[1], f'{SHIELD} ({m[3]})', int(m[4]), None)
        elif ', but ' in msg:
            f = self.fight
            if f and not f.over(t) and (m := RE_AVOID.match(msg)):
                src, key = self._norm(m[1]), (self._norm(m[1]), self._norm(m[2]), outcome(m[3]))
                f.misses[src] = f.misses.get(src, 0) + 1
                f.avoid[key] = f.avoid.get(key, 0) + 1
        elif ' casting ' in msg:
            if m := RE_CAST.match(msg):
                self.casts.add((self._norm(m[1]), m[2]))
                if m[1] == 'You':
                    self._pending[m[2]] = t
        elif msg.endswith(' spell is interrupted.') and msg.startswith('Your '):
            self._pending.pop(msg[5:-22], None)
        elif ' healed ' in msg:
            if m := RE_HEAL.match(msg):
                f = self.fight
                src = self._norm(m[1])
                tgt = src if m[2] in SELF else self._norm(m[2])
                self.hit = src, tgt, m[5] or 'heal', -int(m[3])
                if f and not f.over(t):
                    h = f.heals.setdefault((src, tgt, m[5] or 'heal'), [0, 0, 0])
                    h[0] += int(m[3]); h[1] += 1; h[2] += int(m[4]) - int(m[3]) if m[4] else 0
        elif 'slain' in msg:
            if m := RE_YOU_SLEW.match(msg):
                self._kill(t, self._norm(m[1]), self.me)
            elif m := RE_SLAIN_BY.match(msg):
                self._kill(t, self._norm(m[1]), self._norm(m[2]))
        elif 'experience' in msg:
            m = RE_XP.match(msg)
            if m:
                (self.xp_stated if m[1] else self.xp_bare).append(t)
            if m and m[1]:
                s.xp += float(m[1])
                if self.fight and not self.fight.over(t):
                    self.fight.xp += float(m[1])
        elif 'Welcome to level' in msg:
            if m := RE_LEVEL.search(msg):
                s.levels.append(int(m[1]))
        elif msg.startswith('You receive'):
            if m := RE_COIN.match(msg):
                s.copper += sum(int(n) * COPPER[c] for n, c in RE_COINS.findall(m[1]))
        elif msg.startswith(('--You have looted', 'You looted')):
            if m := RE_LOOT.match(msg):   # kept = you hold it: not auto-sold, or stored (also merged) in your collections
                n, made = int(m[2] or 1), None if 'in your collections' in msg else RE_MADE.search(msg)
                s.loot.append((t, m[3], m[4], n, m[1] != 'You' or bool(made)))
                if made:
                    self.bag.append((t, made[1], 'into', 1))
                elif m[1] != 'You':
                    self.bag.append((t, m[3], 'loot', n))
        elif msg.startswith('You have successfully merged'):
            if m := RE_MERGED.match(msg):
                self.bag.append((t, m[1], 'merge', 1))
        elif msg.startswith('You successfully destroyed'):
            if m := RE_DESTROYED.match(msg):
                self.bag.append((t, m[2], 'gone', int(m[1])))
        elif msg.startswith('You activate '):
            self.used.add(msg[13:].rstrip('.'))
        elif 'ability point' in msg:
            if m := RE_AA.match(msg):
                self.aa_gains.append((t, 1 if m[1] == 'an' else int(m[1]), int(m[2])))
                self.aa_unspent = int(m[2])
            elif m := RE_AA_BUY.match(msg):
                self._aa_buy(t, m[1] or m[3], int(m[2] or 1), int(m[4]))
        elif msg.startswith('You have been refunded'):
            if m := RE_AA_REFUND.match(msg):
                self._aa_buy(t, m[2], 0, -int(m[1]))
        elif msg.startswith("Your AA's have been reset"):
            self._aa_buy(t, None, 0, 0)
        elif msg.startswith('You offered '):
            if m := RE_OFFERED.match(msg):
                self._offers = [o for o in self._offers if o[0] == m[3]] + [(m[3], m[2], int(m[1]))]
        elif msg.startswith('You complete the trade'):
            if m := RE_TRADED.match(msg):
                self.bag += [(t, item, 'gone', n) for who, item, n in self._offers if who == m[1]]
                self._offers = []
        elif msg == 'You have cancelled the trade.':
            self._offers = []
        elif msg.startswith('You assume a'):
            if m := RE_STANCE.match(msg):
                self.stance = m[1].capitalize()
                self._setup('stances', self.stance, t)
        elif msg.startswith('You begin reciting'):
            if m := RE_INVOKE.match(msg):
                self.invocation = m[1].capitalize()
                self._setup('invokes', self.invocation, t)
        elif ' been added to ' in msg or ' creating instance ' in msg:
            m = RE_INSTANCE.match(msg)
            if m and (m[1] or m[3] == self.me):
                base = m[1] or VERSION.sub('', m[4])
                self._made[base] = m[2] or ''
                self._left = {z: v for z, v in self._left.items() if VERSION.sub('', z) != base}
        elif msg.startswith('You have entered '):
            self._offers = []
            if m := RE_ZONE.match(msg):
                self._enter(t, m[1])
                self.zone = m[1]
                if not s.zones or s.zones[-1] != m[1]:
                    s.zones.append(m[1])
                if not s.visits or s.visits[-1][0] != m[1]:   # same zone again (death, /camp) = same visit
                    s.visits.append([m[1], t])

    def _enter(self, t, zone):
        """Which run of the zone this is: a new one, or the one you were in before (you died, or logged out)."""
        old, back, self._relog = self.run, self._relog, False
        base = VERSION.sub('', zone)
        made = self._made.pop(base, None)
        if old:
            self._left[old[0]] = old, t
        if made is None:
            if old and old[0] == zone:   # the same name twice is the open world <-> a normal instance, unless you logged in
                if back or base != zone:
                    return
            elif zone in self._left and t - self._left[zone][1] < RUN_BACK:
                self.run = self._left[zone][0]
                return
        self.run = zone, t, base != zone or made is not None, made or ''

    def _aa_buy(self, t, name, rank, cost):
        self.aa_buys.append((t, name, rank, cost))
        if not rank:
            self.used -= {name} if name else self.used.copy()
        self.aa_unspent = None if name is None or self.aa_unspent is None else self.aa_unspent - cost

    def _aa_line(self, t, msg):
        """A line of '/alternateadv list'. False: it is something else, printed in between."""
        if m := RE_AA_ROW.match(msg):
            if t - self.aa_list_t > 5:   # typed again: a new list
                self.aa_list, self.aa_list_classes = [], self.classes[:]
            self.aa_list_t = t
            self._aa_row = [int(m[1]), m[2].strip(), '', 0]
            self.aa_list.append(self._aa_row)
        elif msg.startswith('Description:') and self._aa_row:
            self._aa_row[2] = msg[12:].strip()
        elif msg.startswith('Cost per Level:') and self._aa_row:
            self._aa_row[3] = int(re.sub(r'\D', '', msg) or 0)
            self._aa_row[2] = self._aa_row[2].strip()
            self._aa_row = None
        elif self._aa_row and t - self.aa_list_t <= 5:
            return False
        else:
            self._aa_row = None
            return False
        return True

    def aa_in(self, spans):
        """AA points gained within [(from, to)]."""
        g, at = self.aa_gains, lambda e: e[0]
        return sum(x[1] for a, b in spans for x in g[bisect_left(g, a, key=at):bisect_right(g, b, key=at)])

    def no_percent(self, spans):
        """True if most experience within [(from, to)] came without a %, as it does at the level cap."""
        n = lambda ts: sum(bisect_right(ts, b) - bisect_left(ts, a) for a, b in spans)
        return n(self.xp_bare) > n(self.xp_stated)

    def _dmg(self, t, src, tgt, ability, n, mod):
        src, tgt = self._norm(src) if src else '', self._norm(tgt)
        self.hit = src, tgt, ability, n
        f = self.fight
        if f is None or f.over(t):
            self._close_fight()
            f = self.fight = Fight(t)
            f.sess = len(self.sessions) - 1
            f.visit = len(self.sessions[-1].visits) - 1
            f.run = self.run
            f.stances = [self.stance] if self.stance else []
            f.invokes = [self.invocation] if self.invocation else []
        f.end = f.last_dmg = t
        if self.is_friendly(src) and not self.is_friendly(tgt):
            f.target = tgt
            k = int(t - f.start) // STEP
            f.series[k] = f.series.get(k, 0) + n
            if src == self.me:
                f.me_series[k] = f.me_series.get(k, 0) + n
            if src == self.me or self.owner(src) == self.me:
                f.mine[k, tgt] = f.mine.get((k, tgt), 0) + n
        crit = 1 if mod and 'Critical' in mod else 0
        e = f.edges.get((src, tgt, ability))
        if e is None:
            f.edges[(src, tgt, ability)] = [n, 1, n, crit]
        else:
            e[0] += n; e[1] += 1; e[3] += crit
            if n > e[2]:
                e[2] = n

    def _my_spell(self, t, spell):
        """Your spell hit: a cast of yours if you began casting it in the last CAST_LAND s, else a proc."""
        h = self.spell_hits.setdefault(spell, [0, 0])
        h[0] += 1
        if t - self._pending.pop(spell, -1e9) <= CAST_LAND:
            h[1] += 1
        else:
            u = self.fight.uncast
            u[spell] = u.get(spell, 0) + 1
            for sk, ts in self._skill_t.items():
                if ts == t:
                    self.with_skill[(spell, sk)] = self.with_skill.get((spell, sk), 0) + 1

    def ability_spells(self):
        """Spells that are part of one of your melee abilities, not procs: the magic half of Reave (Reaving Strike)
        lands in the same second as almost every reave (90%+ of its hits), about as often as you reave (80%+).
        A proc off your auto-attack lands with it too, but on only a few of its hits."""
        out = set()
        for (sp, sk), n in self.with_skill.items():
            uncast = self.spell_hits[sp][0] - self.spell_hits[sp][1]
            if n >= 0.9 * uncast and n >= 0.8 * self.skill_hits.get(sk, 0) and n >= 5:
                out.add(sp)
        return out

    def spellblade_spells(self, fights):
        """Spells whose uncast hits are Spellblade procs: ones you nuke with (at least 10% of their hits land as
        your casts) that proc far less (under a fifth as often per melee hit) when Spellblade is not your
        invocation. A buff that procs on hits (Vampiric Embrace) or a spell that also procs from a weapon / AA
        (Spirit Tap) stays a weapon / buff proc. Judged within `fights`: your gem-1 spell changes over time."""
        procs, hits = {}, [0, 0]   # spell -> [uncast hits with Spellblade on, off]; your melee hits on, off
        for f in fights:
            if not f.invokes:
                continue
            i = 0 if f.invokes == ['Spellblade'] else 1 if 'Spellblade' not in f.invokes else None
            if i is None:
                continue
            hits[i] += sum(e[1] for (s, _, a), e in f.edges.items() if s == self.me and a in MELEE)
            for sp, n in f.uncast.items():
                procs.setdefault(sp, [0, 0])[i] += n
        rate = lambda sp, i: procs.get(sp, [0, 0])[i] / max(1, hits[i])
        return {sp for sp, (n, cast) in self.spell_hits.items() if cast >= 0.1 * n and rate(sp, 1) < 0.2 * rate(sp, 0)}

    def _setup(self, attr, value, t):
        """A stance / invocation switch during the open fight is added to it."""
        f = self.fight
        if f and not f.over(t) and value not in getattr(f, attr):
            getattr(f, attr).append(value)

    def _kill(self, t, victim, killer):
        if not self.is_friendly(killer):
            return
        if ' ' not in victim and victim != self.me:
            self.mob_names.add(victim)
        self.session.kills += 1
        self.died.append((t, victim))
        f = self.fight
        if f and not f.over(t):
            f.kills.append(victim)
            f.end = f.last_kill = t   # starts the out-of-combat countdown

    def _close_fight(self):
        if self.fight:
            self.fights.append(self.fight)
            if 0 <= self.fight.sess < len(self.sessions):
                self.sessions[self.fight.sess].fights.append(self.fight)
            self.fight = None

    # ---- views ----
    def visit_zone(self, si, vi):
        return self.sessions[si].visits[vi][0] if si >= 0 and vi >= 0 else 'Unknown zone'

    def visit_span(self, si, vi):
        """(entered, left) of a zone visit: until the next zone-in or the session's end."""
        s = self.sessions[si]
        v = s.visits
        return (v[vi][1] if vi >= 0 else s.start), (v[vi + 1][1] if vi + 1 < len(v) else s.end)

    def visit_fights(self, si, vi):
        return [f for f in self.session_fights(si) if f.visit == vi]

    def zone_visits(self):
        """{zone: [(session, visit)]} for every visit with a fight in it, oldest first."""
        out = {}
        for f in self.fights + ([self.fight] if self.fight else []):
            if f.sess >= 0:
                v = out.setdefault(self.visit_zone(f.sess, f.visit), [])
                if (f.sess, f.visit) not in v:
                    v.append((f.sess, f.visit))
        return out

    def session_fights(self, i):
        """Fights of session i, including the one still open."""
        out = list(self.sessions[i].fights)
        if self.fight and self.fight.sess == i:
            out.append(self.fight)
        return out

    def fight_table(self, f):
        """[(name, damage, dps, pct, healing, taken)] for friendlies, most damage first.
        A pet's damage and healing are its owner's."""
        fr = self.is_friendly
        rows = {}
        for (s, t, _), e in f.edges.items():
            fs, ft = fr(s), fr(t)
            if fs and not ft:
                rows.setdefault(self.owner(s) or s, [0, 0, 0])[0] += e[0]
            elif ft and not fs:
                rows.setdefault(t, [0, 0, 0])[2] += e[0]
        for (s, _, _), h in f.heals.items():
            if fr(s):
                rows.setdefault(self.owner(s) or s, [0, 0, 0])[1] += h[0]
        for (s, _), n in f.far.items():
            rows.setdefault(s, [0, 0, 0])[0] += n
        total = sum(r[0] for r in rows.values()) or 1
        d = f.duration
        return sorted(((n, r[0], r[0] / d, 100 * r[0] / total, r[1], r[2]) for n, r in rows.items()),
                      key=lambda x: (-x[1], -x[4]))

    def is_proc(self, name, ability):
        """A non-melee damage ability `name` never cast is a proc (weapon, buff or AA), unless it is the spell half
        of one of your melee abilities (Reaving Strike from Reave) or a damage shield."""
        return (ability not in MELEE and not ability.startswith(PET) and not ability.startswith(SHIELD) and (name, ability) not in self.casts
                and not (name == self.me and ability in self.ability_spells()))

    def _fr(self):
        """is_friendly, memoized for one pass over a fight's edges."""
        memo, fr = {}, self.is_friendly
        return lambda n: memo[n] if n in memo else memo.setdefault(n, fr(n))

    def swings(self, f, name):
        return f.misses.get(name, 0) + sum(e[1] for (s, _, a), e in f.edges.items()
                                           if s == name and a in MELEE)

    def all_abilities(self, f):
        """{name: fight_abilities(f, name)} for every friendly, in one pass over the fight."""
        fr = self._fr()
        agg, by_tgt, melee = {}, {}, {}
        for (s, t, a), e in f.edges.items():
            if fr(s) and not fr(t):
                if o := self.owner(s):
                    s, a = o, PET + a
                g = agg.setdefault(s, {}).setdefault(a, [0, 0, 0, 0])
                g[0] += e[0]; g[1] += e[1]; g[3] += e[3]
                if e[2] > g[2]:
                    g[2] = e[2]
                b = by_tgt.setdefault((s, a), {}).setdefault(t, [0, 0, 0])   # two pets can share an ability
                b[0] += e[0]; b[1] += e[1]; b[2] = max(b[2], e[2])
                if a in MELEE:
                    melee[s] = melee.get(s, 0) + e[1]
        far = {}
        for (n, mob), x in f.far.items():
            far.setdefault(n, []).append((mob or 'Mob not known', x, 0, 0))
        far = {n: (FAR, sum(x[1] for x in r), 0, 0, 0, 0, None, sorted(r, key=lambda x: -x[1])) for n, r in far.items()}
        heals = {}
        for (s, _, sp), h in f.heals.items():
            if o := self.owner(s):
                s, sp = o, PET + sp
            g = heals.setdefault(s, {}).setdefault(sp, [0, 0])
            g[0] += h[0]; g[1] += h[1]
        out = {}
        for name in agg.keys() | heals.keys() | far.keys():
            sw = f.misses.get(name, 0) + melee.get(name, 0)
            rows = sorted(((a, g[0], g[1], g[2], 100 * g[3] / g[1], g[0] / g[1],
                            100 * g[1] / sw if sw and self.is_proc(name, a) else None,
                            sorted(((t, *b) for t, b in by_tgt[(name, a)].items()), key=lambda x: -x[1])) for a, g in agg.get(name, {}).items()),
                          key=lambda x: -x[1])
            if name in far:
                rows = sorted(rows + [far[name]], key=lambda x: -x[1])
            rows += sorted((('Heal: ' + sp, g[0], g[1], 0, 0, g[0] / g[1], None, [])
                            for sp, g in heals.get(name, {}).items()), key=lambda x: -x[1])
            out[name] = rows
        return out

    def fight_abilities(self, f, name):
        """[(ability, total, hits, max, crit_pct, avg, proc_pct|None, [(target, total, hits, max)])]
        that `name` used on enemies, then heals as ('Heal: spell', total, casts, 0, 0, avg, None, [])."""
        return self.all_abilities(f).get(name, [])

    def procs(self, f, name):
        """[(ability, proc_pct)] for `name`, most frequent first."""
        return [(a[0], a[6]) for a in sorted(self.fight_abilities(f, name), key=lambda a: -a[2])
                if a[6] is not None]

    def all_avoidance(self, f):
        """{name: (incoming, outgoing)} avoidance counts (see avoidance) for every friendly, in one pass."""
        fr = self._fr()
        blank = lambda: dict.fromkeys(('swings', 'hits', *AVOID, 'other'), 0)
        out = {}
        for (s, t, a), e in f.edges.items():
            if a in MELEE:
                fs, ft = fr(s), fr(t)
                if ft and not fs:
                    out.setdefault(t, (blank(), blank()))[0]['hits'] += e[1]
                elif fs and not ft:
                    out.setdefault(s, (blank(), blank()))[1]['hits'] += e[1]
        for (s, t, k), n in f.avoid.items():
            fs, ft = fr(s), fr(t)
            if ft and not fs:
                out.setdefault(t, (blank(), blank()))[0][k] += n
            elif fs and not ft:
                out.setdefault(s, (blank(), blank()))[1][k] += n
        for pair in out.values():
            for d in pair:
                d['swings'] = d['hits'] + sum(d[k] for k in (*AVOID, 'other'))
        return out

    def avoidance(self, f, name, incoming=True):
        """Enemy melee at `name` (incoming) or `name`'s melee at enemies (outgoing):
        {'swings', 'hits', 'miss', 'dodge', 'parry', 'block', 'riposte', 'absorb', 'other'} counts."""
        fr = self.is_friendly
        out = dict.fromkeys(('swings', 'hits', *AVOID, 'other'), 0)
        for (s, t, a), e in f.edges.items():
            if a in MELEE and ((t == name and not fr(s)) if incoming else (s == name and not fr(t))):
                out['hits'] += e[1]
        for (s, t, k), n in f.avoid.items():
            if (t == name and not fr(s)) if incoming else (s == name and not fr(t)):
                out[k] += n
        out['swings'] = out['hits'] + sum(out[k] for k in (*AVOID, 'other'))
        return out

    def healing_detail(self, f, name):
        """(healing `name` did: [(spell, total, casts, overheal, [(target, total, casts, overheal)])],
        healing `name` got: [(healer, total, casts, overheal, [(spell, total, casts, overheal)])]), biggest first."""
        done, got = {}, {}
        for (s, t, sp), h in f.heals.items():
            for side, who, key in ((done, s, (sp, t)), (got, t, (s, sp))):
                if who == name:
                    g = side.setdefault(key[0], [0, 0, 0, {}])
                    b = g[3].setdefault(key[1], [0, 0, 0])
                    for i in range(3):
                        g[i] += h[i]
                        b[i] += h[i]
        order = lambda d: sorted(((k, *g[:3], sorted(((x, *v) for x, v in g[3].items()), key=lambda r: -r[1]))
                                  for k, g in d.items()), key=lambda r: -r[1])
        return order(done), order(got)

    def damage_taken(self, f, name):
        """Damage enemies did to `name`: [(mob, total, hits, max, avoided, [(ability, total, hits, max)])],
        most damage first. avoided = that mob's melee swings at `name` that missed / were avoided."""
        fr = self.is_friendly
        agg = {}
        for (s, t, a), e in f.edges.items():
            if t == name and not fr(s):
                g = agg.setdefault(s or '(unknown source)', [0, 0, 0, 0, {}])
                g[0] += e[0]; g[1] += e[1]; g[2] = max(g[2], e[2])
                b = g[4].setdefault(a, [0, 0, 0])
                b[0] += e[0]; b[1] += e[1]; b[2] = max(b[2], e[2])
        for (s, t, _), n in f.avoid.items():
            if t == name and not fr(s):
                agg.setdefault(s, [0, 0, 0, 0, {}])[3] += n
        return sorted(((m, g[0], g[1], g[2], g[3], sorted(((a, *b) for a, b in g[4].items()), key=lambda x: -x[1]))
                       for m, g in agg.items()), key=lambda x: (-x[1], -x[4]))

    def enemies(self, f):
        """Enemy names in a fight, most damage dealt to them first."""
        fr = self.is_friendly
        dmg = {}
        for (s, t, _), e in f.edges.items():
            if fr(s) and not fr(t):
                dmg[t] = dmg.get(t, 0) + e[0]
            elif fr(t) and s and not fr(s):
                dmg.setdefault(s, 0)
        for (_, mob), n in f.far.items():
            if mob:
                dmg[mob] = dmg.get(mob, 0) + n
        return sorted(dmg, key=lambda m: -dmg[m])

    @staticmethod
    def has_mob(f, mob):
        return any(mob in k[:2] for k in f.edges) or any(k[1] == mob for k in f.far)

    def only_mob(self, fights, mob):
        """Fights `mob` was in, merged and cut down to what happened between it and friendlies. Healing is
        kept whole (it can't be tied to one mob); time is the length of those fights."""
        m = merge([f for f in fights if self.has_mob(f, mob)])
        m.edges = {k: e for k, e in m.edges.items() if mob in k[:2]}
        m.avoid = {k: n for k, n in m.avoid.items() if mob in k[:2]}
        m.far = {k: n for k, n in m.far.items() if k[1] == mob}
        m.misses = {}
        for (s, _, _), n in m.avoid.items():
            m.misses[s] = m.misses.get(s, 0) + n
        m.kills = [k for k in m.kills if k == mob]
        m.target = mob
        return m

    @staticmethod
    def gem1(f, blade):
        """The spell in your gem 1 during fight f: the Spellblade spell (of `blade`) that procced most in it.
        None if Spellblade was not on or nothing procced (gem 1 may hold a spell that does no damage)."""
        if 'Spellblade' not in f.invokes:
            return None
        procs = [(n, sp) for sp, n in f.uncast.items() if sp in blade]
        return max(procs)[1] if procs else None

    def gems1(self, fights, blade=None):
        """Gem 1 for each of `fights` (in order): what its procs show, else the last one seen earlier in the same
        session (a Spellblade fight can roll no proc). None until a session's first Spellblade proc."""
        blade = self.spellblade_spells(fights) if blade is None else blade
        out, last = [], {}
        for f in fights:
            g = self.gem1(f, blade) or last.get(f.sess)
            last[f.sess] = g
            out.append(g)
        return out

    def current_gem1(self, fights):
        """Gem 1 as of the last of `fights` (a session's), or None."""
        return (self.gems1(fights) or [None])[-1]

    @staticmethod
    def setup(f):
        """('Striker', 'Spellblade') for a fight; a switch mid-fight reads 'Striker → Balanced'; '?' = not in the log."""
        return ' → '.join(f.stances) or '?', ' → '.join(f.invokes) or '?'

    def by_setup(self, fights, name):
        """`name`'s numbers per (stance, invocation) the fights ran in:
        [(stance, invocation, fights, seconds, damage, taken, swings at name, avoided,
          melee hits by name, Spellblade procs, weapon / buff procs, {proc spell: hits})], most combat time first.
        A fight with a switch in it counts as 'switched mid-fight'. Procs are only known for you. Spellblade is split
        by the gem-1 spell its procs show: 'Spellblade · Drain Spirit X', or 'Spellblade · no proc seen'."""
        fr, agg, blade, ability = self._fr(), {}, self.spellblade_spells(fights), self.ability_spells()
        one = lambda xs: xs[0] if len(xs) == 1 else 'switched mid-fight' if xs else '?'
        for f, gem in zip(fights, self.gems1(fights, blade)):
            inv = one(f.invokes)
            if inv == 'Spellblade':
                inv += ' · ' + (gem or 'no proc seen')
            g = agg.setdefault((one(f.stances), inv), [0] * 9 + [{}])
            g[0] += 1; g[1] += f.duration
            if name == self.me:
                for sp, n in f.uncast.items():
                    if sp in ability:
                        continue
                    g[7 if sp in blade else 8] += n
                    g[9][sp] = g[9].get(sp, 0) + n
            for (s, t, a), e in f.edges.items():
                if s == name and not fr(t):
                    g[2] += e[0]
                    if a in MELEE:
                        g[6] += e[1]
                elif t == name and not fr(s):
                    g[3] += e[0]
                    if a in MELEE:
                        g[4] += e[1]
            for (s, t, _), n in f.avoid.items():
                if t == name and not fr(s):
                    g[4] += n; g[5] += n
        return sorted(((*k, *g) for k, g in agg.items()), key=lambda x: -x[3])

    def top_hit(self, f, target=None):
        """Biggest single friendly hit: (amount, source, ability), optionally on one target name."""
        fr = self.is_friendly
        best = None
        for (s, t, a), e in f.edges.items():
            if (target is None or t == target) and fr(s) and not fr(t) and (best is None or e[2] > best[0]):
                best = (e[2], s, a)
        return best

    def healing(self, f):
        """(your healing, group healing)."""
        fr = self.is_friendly
        mine = sum(h[0] for (s, _, _), h in f.heals.items() if s == self.me)
        return mine, sum(h[0] for (s, _, _), h in f.heals.items() if fr(s))

    def overheal(self, f, name):
        """% of `name`'s healing that went over full health, or None without heals."""
        got, over = (sum(h[i] for (s, _, _), h in f.heals.items() if s == name) for i in (0, 2))
        return 100 * over / (got + over) if got + over else None

    def fight_damage(self, f):
        fr = self.is_friendly
        return sum(f.far.values()) + sum(e[0] for (s, t, _), e in f.edges.items() if fr(s) and not fr(t))

    def dps_series(self, f):
        """Group DPS per STEP seconds across the fight."""
        n = int(f.duration) // STEP + 1
        return [f.series.get(i, 0) / STEP for i in range(n)]

    def my_series(self, f):
        """Your own DPS (no pets) per STEP seconds, aligned with dps_series."""
        n = int(f.duration) // STEP + 1
        return [f.me_series.get(i, 0) / STEP for i in range(n)]

    def my_damage(self, f):
        """Your own damage to enemies in f (no pets)."""
        fr = self._fr()
        return sum(e[0] for (s, t, _), e in f.edges.items() if s == self.me and not fr(t))

    def fight_title(self, f):
        if f.kills:
            names = list(dict.fromkeys(f.kills))
            more = len(f.kills) - 1
            return names[0] + (f' (+{more})' if more else '')
        fr = self.is_friendly
        taken = {}
        for (s, t, _), e in f.edges.items():
            if fr(s) and not fr(t):
                taken[t] = taken.get(t, 0) + e[0]
            elif fr(t) and not fr(s) and s:
                taken.setdefault(s, 0)
        return max(taken, key=taken.get) if taken else '?'


if __name__ == '__main__':
    sample = """\
[Fri Dec 11 16:00:50 2026] Welcome to EverQuest Legends!
[Fri Dec 11 16:00:50 2026] You have entered The Hole.
[Fri Dec 11 16:00:51 2026] A drolvarg sentry smashes Galen for 68 points of damage.
[Fri Dec 11 16:00:51 2026] Galen slashes a drolvarg sentry for 94 points of damage.
[Fri Dec 11 16:00:52 2026] Galen begins casting Ice Spear.
[Fri Dec 11 16:00:53 2026] Galen hit a drolvarg sentry for 207 points of cold damage by Ice Spear.
[Fri Dec 11 16:00:55 2026] You try to slash a drolvarg sentry, but miss!
[Fri Dec 11 16:00:55 2026] A drolvarg sentry tries to smash YOU, but YOU parry!
[Fri Dec 11 16:00:55 2026] A drolvarg sentry tries to smash YOU, but YOU riposte!
[Fri Dec 11 16:00:55 2026] A drolvarg sentry tries to smash Galen, but Galen's magical skin absorbs the blow!
[Fri Dec 11 16:00:56 2026] You hit a drolvarg sentry for 248 points of magic damage by Vampiric Embrace IV.
[Fri Dec 11 16:00:56 2026] You healed Hero for 40 (248) hit points by Vampiric Embrace.
[Fri Dec 11 16:00:57 2026] A drolvarg sentry has taken 162 damage from your Plague.
[Fri Dec 11 16:00:57 2026] You have taken 12 damage from Choking by a drolvarg sentry.
[Fri Dec 11 16:00:58 2026] You slash a drolvarg sentry for 482 points of damage. (Critical)
[Fri Dec 11 16:00:58 2026] You gain experience! (0.208%)
[Fri Dec 11 16:00:58 2026] You receive 4 platinum, 9 gold, 6 silver and 6 copper from the corpse.
[Fri Dec 11 16:00:58 2026] You have slain a drolvarg sentry!
[Fri Dec 11 16:00:59 2026] --You have looted a Drolvarg Pelt from a drolvarg sentry's corpse.--
[Fri Dec 11 16:00:59 2026] [55 SHD/MNK/SHM] Hero (Iksar)  ZONE: The Hole (hole)  
[Fri Dec 11 16:00:59 2026] [50 WAR] Somebody (Ogre)  ZONE: The Hole (hole)  
[Fri Dec 11 16:01:00 2026] You have gained a level! Welcome to level 50!
[Fri Dec 11 16:01:30 2026] Galen hits a gnoll for 5 points of damage.
"""
    p = Parser('Hero')
    p.casts.add(('Hero', 'Plague'))
    for ln in sample.splitlines():
        p.feed(ln)
    p._close_fight()
    assert len(p.fights) == 2, len(p.fights)
    f = p.fights[0]
    rows = {r[0]: r for r in p.fight_table(f)}
    assert rows['Hero'][1] == 248 + 162 + 482 and rows['Hero'][4] == 40, rows
    assert rows['Hero'][5] == 12 and rows['Galen'][1] == 301 and rows['Galen'][5] == 68, rows
    assert f.duration == 8 and p.fight_title(f) == 'a drolvarg sentry', p.fight_title(f)
    assert f.target == 'a drolvarg sentry' and p.fights[1].target == 'a gnoll', (f.target, p.fights[1].target)
    ab = {a[0]: a for a in p.fight_abilities(f, 'Hero')}
    assert ab['slash'][4] == 100 and ab['Heal: Vampiric Embrace'][1] == 40, ab
    # 1 slash hit + 1 miss = 2 swings; Vampiric Embrace IV never cast -> proc 1/2; Plague was cast -> not a proc
    assert f.misses['Hero'] == 1 and ab['Vampiric Embrace IV'][6] == 50 and ab['Plague'][6] is None, ab
    assert ab['slash'][7] == [('a drolvarg sentry', 482, 1, 482)]
    inc, out_, pet = p.avoidance(f, 'Hero'), p.avoidance(f, 'Hero', False), p.avoidance(f, 'Galen')
    assert (inc['swings'], inc['parry'], inc['riposte'], inc['hits']) == (2, 1, 1, 0), inc
    assert (out_['swings'], out_['hits'], out_['miss']) == (2, 1, 1), out_
    assert (pet['swings'], pet['hits'], pet['absorb']) == (2, 1, 1), pet
    assert outcome('a drolvarg sentry blocks') == 'block' and outcome('misses') == 'miss'
    assert p.procs(f, 'Galen') == [] and p.top_hit(f) == (482, 'Hero', 'slash')
    assert p.top_hit(f, 'a gnoll') is None and p.healing(f) == (40, 40)
    assert p.dps_series(f) == [(94 + 207) / 5, (248 + 162 + 482) / 5]
    s = p.sessions[0]
    assert (s.zones, s.kills, s.xp, s.copper, s.levels, len(s.fights)) == (['The Hole'], 1, 0.208, 4966, [50], 2)
    assert s.loot[0][1:] == ('Drolvarg Pelt', 'a drolvarg sentry', 1, True)
    for ln, want in (
            ("You looted 2 Wax Flower from froglok dar knight's corpse and sold it for 2 gold.", ('2', 'Wax Flower', 'froglok dar knight')),
            ("You looted a Mote of Major Potential from a rat's corpse and stored it in your currency", (None, 'Mote of Major Potential', 'a rat')),
            ("You looted a Nautilus Shield from Amygdalan warrior's corpse to create a Nautilus Shield +3", (None, 'Nautilus Shield', 'Amygdalan warrior')),
            ('--You have looted 2 Dragon Meat from Chest .--', ('2', 'Dragon Meat', 'Chest')),
            ("You looted a Sha's Rod from Reward Chest and sold it for free.", (None, "Sha's Rod", 'Reward Chest'))):
        assert RE_LOOT.match(ln).groups()[1:] == want, (ln, RE_LOOT.match(ln).groups())
    for tail in ('', ' (Riposte)', ' (Riposte Strikethrough)'):
        assert RE_AVOID.match('A rock golem tries to hit YOU, but misses!' + tail).groups() == ('A rock golem', 'YOU', 'misses'), tail
    b = Parser('Hero')
    for ln in ("--You have looted 3 Pearl from Chest .--", "You looted a Hat +1 from a rat's corpse to create a Hat +2",
               "You looted a Cap +1 from a rat's corpse and merged it in your collections to create a Cap +2",
               "You looted a Rag from a rat's corpse and sold it for free.",
               'You have successfully merged two items together to create a new item: Axe +3', 'You successfully destroyed 2 Pearl.'):
        b.feed('[Mon Dec 28 01:00:00 2026] ' + ln)
    assert [e[1:] for e in b.bag] == [('Pearl', 'loot', 3), ('Hat +2', 'into', 1), ('Axe +3', 'merge', 1), ('Pearl', 'gone', 2)], b.bag
    assert [x[4] for x in b.sessions[0].loot] == [True, True, False, False]
    b.feed('[Mon Dec 28 01:00:01 2026] You gain experience!')
    for ln in ('Ability #9: Quick Hands', 'Description: Faster by 5%.', 'Cost per Level: 2', 'Ability #21: Long Spells',
               'Description: Lasts 50% longer.', None, 'Cost per Level: 8', "Hero says, 'hi'", 'You have gained an ability point!  You now have 4 ability points.',
               'You have improved Quick Damage 4 at a cost of 3 ability points.', 'You have gained the ability "Hop" at a cost of 0 ability points.',
               'You have been refunded 3 AA points for the alternate ability Quick Damage.', "Your AA's have been reset and you have been refunded all points."):
        b.feed('[Mon Dec 28 01:00:05 2026] ' + ln if ln else 'Songs do not.')
    assert b.aa_list == [[9, 'Quick Hands', 'Faster by 5%.', 2], [21, 'Long Spells', 'Lasts 50% longer.\nSongs do not.', 8]], b.aa_list
    assert [x[1:] for x in b.aa_gains] == [(1, 4)] and [x[1:] for x in b.aa_buys] == [
        ('Quick Damage', 4, 3), ('Hop', 1, 0), ('Quick Damage', 0, -3), (None, 0, 0)], b.aa_buys
    now = b.last_t
    assert b.aa_in([(now, now)]) == 1 and b.aa_in([(0, now - 1)]) == 0 and b.no_percent([(0, now)]) and not b.no_percent([(now, now)])
    assert b.aa_unspent is None   # reset
    b.feed('[Mon Dec 28 01:02:05 2026] Ability #9: Quick Hands')
    assert len(b.aa_list) == 1   # typed again
    b.bag.clear()
    for ln in ('You offered 1 Quill to Anson.', 'You have cancelled the trade.', 'You offered 1 Eye to Vira.',
               'You offered 1 Note to Marl to Marl Kastane.', 'You offered 2 Hat +2 to Marl Kastane.', 'You offered 1,000 Platinum to Marl Kastane.',
               'You complete the trade with Marl Kastane.', 'You complete the trade with Marl Kastane.'):
        b.feed('[Mon Dec 28 01:00:09 2026] ' + ln)
    assert [e[1:] for e in b.bag] == [('Note to Marl', 'gone', 1), ('Hat +2', 'gone', 2)], b.bag   # not the cancelled or abandoned ones
    assert [f.visit for f in s.fights] == [0, 0] and p.zone_visits() == {'The Hole': [(0, 0)]}
    assert p.classes == ['SHD', 'MNK', 'SHM'], p.classes
    m = merge(s.fights)
    assert m.duration == 9 and p.fight_damage(m) == 1193 + 5 and p.top_hit(m)[0] == 482
    # damage taken per mob, and one mob's slice of a session
    av = p.all_avoidance(f)
    assert av['Hero'] == (inc, out_) and av['Galen'][0] == pet
    assert p.all_abilities(f)['Hero'] == p.fight_abilities(f, 'Hero') == list(ab.values())
    assert round(p.overheal(f, 'Hero')) == 84 and merge([f, f]).heals['Hero', 'Hero', 'Vampiric Embrace'][2] == 416 and p.overheal(f, 'Nobody') is None
    assert p.healing_detail(f, 'Hero') == ([('Vampiric Embrace', 40, 1, 208, [('Hero', 40, 1, 208)])],
                                           [('Hero', 40, 1, 208, [('Vampiric Embrace', 40, 1, 208)])])
    assert p.damage_taken(f, 'Hero') == [('a drolvarg sentry', 12, 1, 12, 2, [('Choking', 12, 1, 12)])]
    assert p.damage_taken(f, 'Galen')[0][:5] == ('a drolvarg sentry', 68, 1, 68, 1)
    assert p.enemies(m) == ['a drolvarg sentry', 'a gnoll']
    g = p.only_mob(s.fights, 'a gnoll')
    assert p.fight_damage(g) == 5 and g.duration == 1 and not g.avoid and g.kills == []
    d = p.only_mob(s.fights, 'a drolvarg sentry')
    assert p.fight_damage(d) == 1193 and d.duration == 8 and d.kills == ['a drolvarg sentry'] and d.misses['Hero'] == 1

    # runs: a raid you die in stays one, a new instance is a new one, logging in changes nothing
    p, seen = Parser('Hero'), []
    for h, x in enumerate(['You have entered Town.', 'Galen has been added to Fen - Group.', 'Hero has been added to Fen - Group.', 'You have entered Fen - Group.',
                           'You have entered Town.', 'You have entered Fen - Group.', 'You have entered Fen - Group.', 'You have entered Fen.',
                           'Player Hero creating instance Fen 12.', 'You have entered Fen.', 'Welcome to EverQuest Legends!', 'You have entered Fen.',
                           'You have entered Fen.', 'Hero has been added to Fen - Group.', 'You have entered Fen - Group.', 'You have entered Fen 2 (Adaptive).']):
        p.feed(f'[Fri Dec 11 17:{h:02}:00 2026] {x}')
        if 'entered' in x:
            seen.append((int(p.run[1] - p.sessions[0].start) // 60, *p.run[2:]))
    assert seen == [(0, False, ''), (3, True, ''), (0, False, ''), (3, True, ''), (3, True, ''), (7, False, ''), (9, True, '12'), (9, True, '12'),
                    (12, False, ''), (14, True, ''), (15, True, '')], seen

    # fight boundaries: 15 s lull with a mob alive stays one fight; a mob added 9 s after a kill
    # joins it; 11 s after the last kill starts a new fight.
    p = Parser('Hero')
    for ln in """\
[Fri Dec 11 17:00:00 2026] You slash a gnoll for 10 points of damage.
[Fri Dec 11 17:00:15 2026] You slash a gnoll for 10 points of damage.
[Fri Dec 11 17:00:16 2026] You have slain a gnoll!
[Fri Dec 11 17:00:16 2026] You gain party experience (with a bonus)! (1.5%)
[Fri Dec 11 17:00:25 2026] You slash a gnoll pup for 10 points of damage.
[Fri Dec 11 17:00:26 2026] You have slain a gnoll pup!
[Fri Dec 11 17:00:37 2026] You slash a kobold for 10 points of damage.""".splitlines():
        p.feed(ln)
    assert len(p.fights) == 1 and p.fights[0].kills == ['a gnoll', 'a gnoll pup'], p.fights
    assert p.fights[0].duration == 27 and p.fight.target == 'a kobold'
    assert p.fights[0].xp == 1.5 and p.sessions[0].xp == 1.5
    assert p.fights[0].mobs == 2 and p.fight.mobs == 1, (p.fights[0].mobs, p.fight.mobs)
    assert len(p.session_fights(0)) == 2

    # stance / invocation: carried into the next fight, a switch mid-fight is added to it
    p = Parser('Hero')
    for ln in """\
[Fri Dec 11 18:00:00 2026] You begin to change your stance.
[Fri Dec 11 18:00:00 2026] You assume a striker stance.
[Fri Dec 11 18:00:01 2026] You begin reciting the spellblade invocation.
[Fri Dec 11 18:00:02 2026] You slash a gnoll for 10 points of damage.
[Fri Dec 11 18:00:03 2026] A gnoll hits YOU for 4 points of damage.
[Fri Dec 11 18:00:03 2026] A gnoll tries to hit YOU, but misses!
[Fri Dec 11 18:00:04 2026] You assume a weapon affinity stance.
[Fri Dec 11 18:00:05 2026] You slash a gnoll for 10 points of damage.
[Fri Dec 11 18:00:06 2026] You have slain a gnoll!
[Fri Dec 11 18:01:00 2026] You slash a kobold for 7 points of damage.
[Fri Dec 11 18:01:00 2026] You hit a kobold for 50 points of magic damage by Drain Spirit X.
[Fri Dec 11 18:01:01 2026] You begin casting Drain Spirit X.
[Fri Dec 11 18:01:03 2026] You hit a kobold for 50 points of magic damage by Drain Spirit X.
[Fri Dec 11 18:01:04 2026] You begin casting Drain Spirit X.
[Fri Dec 11 18:01:05 2026] Your Drain Spirit X spell is interrupted.
[Fri Dec 11 18:01:06 2026] You hit a kobold for 50 points of magic damage by Drain Spirit X.
[Fri Dec 11 18:01:07 2026] You hit a kobold for 9 points of magic damage by Vampiric Embrace.""".splitlines() + [
            f'[Fri Dec 11 18:01:{10 + i} 2026] ' + x for i in range(6) for x in (
                'You reave a kobold for 30 points of damage.', 'You hit a kobold for 40 points of magic damage by Reaving Strike.')]:
        p.feed(ln)
    assert p.stance == 'Weapon affinity' and p.invocation == 'Spellblade'
    assert p.setup(p.fights[0]) == ('Striker → Weapon affinity', 'Spellblade') and p.setup(p.fight) == ('Weapon affinity', 'Spellblade')
    rows = p.by_setup(p.fights + [p.fight], 'Hero')
    rows = {r[0]: r for r in rows}
    assert rows['switched mid-fight'] == ('switched mid-fight', 'Spellblade · no proc seen', 1, 5, 20, 4, 2, 1, 2, 0, 0, {}), rows
    assert rows['Weapon affinity'] == ('Weapon affinity', 'Spellblade · Drain Spirit X', 1, 16, 586, 0, 0, 0, 7, 2, 1,
                                       {'Drain Spirit X': 2, 'Vampiric Embrace': 1}), rows   # 2 blade procs, 1 VE proc
    assert p.current_gem1(p.fights + [p.fight]) == 'Drain Spirit X'
    assert p.ability_spells() == {'Reaving Strike'}   # Reave's magic half: not a proc
    q = Parser('Hero')
    for msg in ('You slash a gnoll for 50 points of damage.',
                'A gnoll is tormented by YOUR frost for 12 points of non-melee damage.',
                "A gnoll is pierced by Galen's thorns for 7 points of non-melee damage.",
                "YOU are burned by a gnoll's flames for 9 points of non-melee damage!"):
        q.feed(f'[Mon Dec 21 10:00:00 2026] {msg}')
    assert {(n, d, tk) for n, d, _, _, _, tk in q.fight_table(q.fight)} == {('Hero', 62, 9), ('Galen', 7, 0)}
    assert not q.is_proc('Hero', 'Damage shield (frost)') and not q.procs(q.fight, 'Hero')
    assert not p.is_proc(p.me, 'Reaving Strike') and p.is_proc(p.me, 'Vampiric Embrace')   # overlay / Proc % column
    later = Fight(0); later.sess, later.invokes = p.fight.sess, ['Spellblade']   # no proc: gem 1 carries forward
    assert p.gems1(p.fights + [p.fight, later]) == [None, 'Drain Spirit X', 'Drain Spirit X']
    assert p.spell_hits == {'Drain Spirit X': [3, 1], 'Vampiric Embrace': [1, 0], 'Reaving Strike': [6, 0]}
    assert merge(p.fights + [p.fight]).stances == ['Striker', 'Weapon affinity']
    # zone visits: Sebilis, Cabilis, Sebilis again = 3 visits; dying and zoning back in is the same visit
    z = Parser('Hero')
    for ln in ['[Tue Dec 15 19:00:00 2026] You have entered The Ruins of Sebilis.',
               '[Tue Dec 15 19:01:00 2026] You slash a froglok for 10 points of damage.',
               '[Tue Dec 15 19:05:00 2026] You have entered The Ruins of Sebilis.',
               '[Tue Dec 15 19:06:00 2026] You slash a froglok for 10 points of damage.',
               '[Tue Dec 15 19:10:00 2026] You have entered Cabilis.',
               '[Tue Dec 15 19:20:00 2026] You have entered The Ruins of Sebilis.',
               '[Tue Dec 15 19:21:00 2026] You slash a froglok for 10 points of damage.',
               '[Tue Dec 15 19:30:00 2026] You slash a froglok for 10 points of damage.']:
        z.feed(ln)
    assert [v[0] for v in z.sessions[0].visits] == ['The Ruins of Sebilis', 'Cabilis', 'The Ruins of Sebilis']
    assert [f.visit for f in z.session_fights(0)] == [0, 0, 2, 2]
    assert z.zone_visits() == {'The Ruins of Sebilis': [(0, 0), (0, 2)]}
    assert z.visit_span(0, 0)[1] - z.visit_span(0, 0)[0] == 600 and len(z.visit_fights(0, 2)) == 2
    for x in ('has been adjusted by -5', 'could not possibly get any worse', 'could not possibly get any worse', 'has been adjusted by 8'):
        z.feed(f'[Tue Dec 15 19:31:00 2026] Your faction standing with Frogloks of Guk {x}.')
    # pets count for their owner
    y = Parser('Hero')
    for x in ('You have entered Rat Hill.', 'You slash a rat for 10 points of damage.', 'Jobab slashes a rat for 5 points of damage.',
              'Galen slashes a rat for 7 points of damage.', 'Galen`s warder bites a rat for 4 points of damage.', 'Galen`s pet bites a rat for 2 points of damage.',
              'A rat bites Jobab for 3 points of damage.', 'Xobab slashes a rat for 1 point of damage.', "Jobab told you, 'Attacking a rat Master.'"):
        y.feed('[Mon Dec 28 15:57:59 2026] ' + x)
    got = {r[0]: (r[1], r[5]) for r in y.fight_table(y.fight)}
    assert got == {'Hero': (15, 0), 'Galen': (13, 0), 'Xobab': (1, 0), 'Jobab': (0, 3)}, got
    assert [(a[0], a[1], a[6]) for a in y.fight_abilities(y.fight, 'Galen')] == [('slash', 7, None), ('Pet: bite', 6, None)]
    assert sum(a[1] for a in y.fight_abilities(y.fight, 'Hero')) == 15 and y.my_damage(y.fight) == 10
    z.feed('[Mon Dec 28 15:57:59 2026] You have completed achievement: Collections: Cleric Epic')
    z.feed('[Mon Dec 28 15:57:59 2026] Galen has completed achievement: Get Stupid')
    assert z.achieved == {'Collections: Cleric Epic'}
    assert [x[1:] for x in z.factions] == [('Frogloks of Guk', -5), ('Frogloks of Guk', 'worse'), ('Frogloks of Guk', 8)]
    z.feed('[Wed Dec 16 19:00:00 2026] You slash a froglok for 10 points of damage.')   # new session, same zone
    assert z.sessions[1].visits[0][0] == 'The Ruins of Sebilis' and z.fight.visit == 0
    print('ok')
