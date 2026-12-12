"""EverQuest Legends log parser: fights (encounters) and play sessions."""
import os
import re
from datetime import datetime

FIGHT_GAP = 10       # out-of-combat countdown: fight ends 10 s after the last mob dies with no new damage
FIGHT_TIMEOUT = 30   # no kill since the last damage (mob fled, you ran): end after this much quiet
SESSION_GAP = 1800   # seconds without any log line that ends a session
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
RE_AVOID = re.compile(rf'^(.+?) (?:tries|try) to (?:{_V}) (.+?), but (.+)!$')
AVOID = ('miss', 'dodge', 'parry', 'block', 'riposte', 'absorb')
_OUTCOME = {'miss': 'miss', 'misses': 'miss', 'dodge': 'dodge', 'dodges': 'dodge', 'parry': 'parry',
            'parries': 'parry', 'block': 'block', 'blocks': 'block', 'riposte': 'riposte', 'ripostes': 'riposte'}


def outcome(text):
    """'YOU parry' -> 'parry', 'misses' -> 'miss', "x's magical skin absorbs the blow" -> 'absorb'."""
    if text.endswith('absorbs the blow'):
        return 'absorb'
    return _OUTCOME.get(text.rsplit(' ', 1)[-1].lower(), 'other')
RE_DOT = re.compile(r'^(.+?) (?:has|have) taken (\d+) damage (?:from your (.+?)|from (.+?) by (.+?)|by (.+?))\.(?: \((.+)\))?$')
RE_HEAL = re.compile(r'^(.+?) healed (.+?)(?: over time)? for (\d+)(?: \(\d+\))? hit points(?: by (.+?))?\.')
RE_CAST = re.compile(r'^(.+?) begins? casting (.+?)\.$')
RE_SLAIN_BY = re.compile(r'^(.+?) (?:has|have) been slain by (.+?)!$')
RE_YOU_SLEW = re.compile(r'^You have slain (.+?)!$')
RE_XP = re.compile(r'^You gain (?:party )?experience(?: \(with a bonus\))?!(?: \(([\d.]+)%\))?')
RE_LEVEL = re.compile(r'Welcome to level (\d+)!')
RE_COIN = re.compile(r'^You receive (.+?) (?:from the corpse|as your split)\.$')
RE_COINS = re.compile(r'(\d+) (platinum|gold|silver|copper)')
COPPER = {'platinum': 1000, 'gold': 100, 'silver': 10, 'copper': 1}
RE_LOOT = re.compile(r"^--You have looted (?:an? |\d+ )?(.+?) from (.+?)'s corpse\.--$")
RE_WHO = re.compile(r'^\[\d+ ([A-Z]{3}(?:/[A-Z]{3})*)\] (\S+) ')   # /who: '[55 SHD/MNK/SHM] Name (Race) ...'
RE_ZONE = re.compile(r'^You have entered (?!an area)(.+?)\.$')

YOU = {'You', 'YOU', 'you', 'yourself', 'Yourself', 'YOUR', 'Your', 'your'}
SELF = {'himself', 'herself', 'itself'}


def player_from_path(path):
    m = re.match(r'eqlog_([^_]+)_', os.path.basename(path))
    return m.group(1) if m else 'You'


class Fight:
    __slots__ = ('start', 'end', 'last_dmg', 'last_kill', 'edges', 'heals', 'kills', 'target', 'xp',
                 'misses', 'avoid', 'series', 'sess', 'active')

    def __init__(self, t):
        self.start = self.end = self.last_dmg = t
        self.last_kill = 0
        self.xp = 0.0         # % experience gained during this fight
        self.target = None    # last enemy a friendly damaged
        self.edges = {}       # (src, tgt, ability) -> [total, hits, max, crits]
        self.heals = {}       # (src, tgt, spell) -> [total, count]
        self.misses = {}      # src -> melee swings that missed / were avoided
        self.avoid = {}       # (attacker, defender, outcome) -> count; outcome in AVOID or 'other'
        self.series = {}      # STEP-second bucket -> friendly damage
        self.kills = []
        self.sess = -1        # index into Parser.sessions
        self.active = None    # combined combat seconds, for a merged session view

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
        for k, e in f.edges.items():
            g = m.edges.get(k)
            if g is None:
                m.edges[k] = list(e)
            else:
                g[0] += e[0]; g[1] += e[1]; g[3] += e[3]
                if e[2] > g[2]:
                    g[2] = e[2]
        for k, h in f.heals.items():
            g = m.heals.setdefault(k, [0, 0])
            g[0] += h[0]; g[1] += h[1]
        for k, n in f.misses.items():
            m.misses[k] = m.misses.get(k, 0) + n
        for k, n in f.avoid.items():
            m.avoid[k] = m.avoid.get(k, 0) + n
    m.active = max(1, m.active)
    return m


class Session:
    def __init__(self, t):
        self.start = self.end = t
        self.zones, self.levels, self.loot, self.fights = [], [], [], []
        self.kills = self.copper = 0
        self.xp = 0.0


class Parser:
    def __init__(self, me):
        self.me = me
        self.fights, self.sessions = [], []
        self.fight = self.session = None
        self.mob_names = set()   # single-word names seen dying to a friendly
        self.casts = set()       # (caster, spell) seen with a "begins casting" line
        self.lines = 0
        self.live = False        # set by the reader once it reaches end of file
        self.last_t = 0
        self.classes = []        # e.g. ['SHD', 'MNK', 'SHM'] from the player's latest /who line
        self._ts, self._t = None, 0

    # ponytail: "friendly" = you or any single-word name (players + pets); a single-word
    # name killed by a friendly is a mob. Charmed multi-word pets count as mobs.
    def is_friendly(self, name):
        return name == self.me or (name[:1].isupper() and ' ' not in name and '`' not in name
                                   and name not in self.mob_names)

    def _norm(self, name):
        if name in YOU:
            return self.me
        if name[:2] == 'A ' or name[:3] == 'An ':
            return name[0].lower() + name[1:]
        return name

    def feed(self, line):
        line = line.rstrip('\r\n')
        if len(line) < 28 or line[0] != '[' or line[25] != ']':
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
            s = self.session = Session(t)
            self.sessions.append(s)
        s.end = t

        if msg[:1] == '[' and (m := RE_WHO.match(msg)) and m[2] == self.me:
            self.classes = m[1].split('/')
            return
        if ' damage' in msg:
            if ' hit ' in msg and (m := RE_SPELL.match(msg)):
                return self._dmg(t, m[1], m[2], m[4], int(m[3]), m[5])
            if 'of damage.' in msg and (m := RE_MELEE.match(msg)):
                return self._dmg(t, m[1], m[3], VERBS[m[2]], int(m[4]), m[5])
            if 'taken ' in msg and (m := RE_DOT.match(msg)):
                if m[3]:
                    return self._dmg(t, 'You', m[1], m[3], int(m[2]), m[7])
                if m[4]:
                    return self._dmg(t, m[5], m[1], m[4], int(m[2]), m[7])
                return self._dmg(t, '', m[1], m[6], int(m[2]), m[7])
        elif ', but ' in msg:
            f = self.fight
            if f and not f.over(t) and (m := RE_AVOID.match(msg)):
                src, key = self._norm(m[1]), (self._norm(m[1]), self._norm(m[2]), outcome(m[3]))
                f.misses[src] = f.misses.get(src, 0) + 1
                f.avoid[key] = f.avoid.get(key, 0) + 1
        elif ' casting ' in msg:
            if m := RE_CAST.match(msg):
                self.casts.add((self._norm(m[1]), m[2]))
        elif ' healed ' in msg:
            if m := RE_HEAL.match(msg):
                f = self.fight
                if f and not f.over(t):
                    src = self._norm(m[1])
                    tgt = src if m[2] in SELF else self._norm(m[2])
                    key = (src, tgt, m[4] or 'heal')
                    h = f.heals.get(key)
                    if h:
                        h[0] += int(m[3]); h[1] += 1
                    else:
                        f.heals[key] = [int(m[3]), 1]
        elif 'slain' in msg:
            if m := RE_YOU_SLEW.match(msg):
                self._kill(t, self._norm(m[1]), self.me)
            elif m := RE_SLAIN_BY.match(msg):
                self._kill(t, self._norm(m[1]), self._norm(m[2]))
        elif 'experience' in msg:
            if (m := RE_XP.match(msg)) and m[1]:
                s.xp += float(m[1])
                if self.fight and not self.fight.over(t):
                    self.fight.xp += float(m[1])
        elif 'Welcome to level' in msg:
            if m := RE_LEVEL.search(msg):
                s.levels.append(int(m[1]))
        elif msg.startswith('You receive'):
            if m := RE_COIN.match(msg):
                s.copper += sum(int(n) * COPPER[c] for n, c in RE_COINS.findall(m[1]))
        elif msg.startswith('--You have looted'):
            if m := RE_LOOT.match(msg):
                s.loot.append((t, m[1], m[2]))
        elif msg.startswith('You have entered '):
            if (m := RE_ZONE.match(msg)) and (not s.zones or s.zones[-1] != m[1]):
                s.zones.append(m[1])

    def _dmg(self, t, src, tgt, ability, n, mod):
        src, tgt = self._norm(src) if src else '', self._norm(tgt)
        f = self.fight
        if f is None or f.over(t):
            self._close_fight()
            f = self.fight = Fight(t)
            f.sess = len(self.sessions) - 1
        f.end = f.last_dmg = t
        if self.is_friendly(src) and not self.is_friendly(tgt):
            f.target = tgt
            k = int(t - f.start) // STEP
            f.series[k] = f.series.get(k, 0) + n
        crit = 1 if mod and 'Critical' in mod else 0
        e = f.edges.get((src, tgt, ability))
        if e is None:
            f.edges[(src, tgt, ability)] = [n, 1, n, crit]
        else:
            e[0] += n; e[1] += 1; e[3] += crit
            if n > e[2]:
                e[2] = n

    def _kill(self, t, victim, killer):
        if not self.is_friendly(killer):
            return
        if ' ' not in victim and victim != self.me:
            self.mob_names.add(victim)
        self.session.kills += 1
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
    def session_fights(self, i):
        """Fights of session i, including the one still open."""
        out = list(self.sessions[i].fights)
        if self.fight and self.fight.sess == i:
            out.append(self.fight)
        return out

    def fight_table(self, f):
        """[(name, damage, dps, pct, healing, taken)] for friendlies, most damage first."""
        fr = self.is_friendly
        rows = {}
        for (s, t, _), e in f.edges.items():
            fs, ft = fr(s), fr(t)
            if fs and not ft:
                rows.setdefault(s, [0, 0, 0])[0] += e[0]
            elif ft and not fs:
                rows.setdefault(t, [0, 0, 0])[2] += e[0]
        for (s, _, _), h in f.heals.items():
            if fr(s):
                rows.setdefault(s, [0, 0, 0])[1] += h[0]
        total = sum(r[0] for r in rows.values()) or 1
        d = f.duration
        return sorted(((n, r[0], r[0] / d, 100 * r[0] / total, r[1], r[2]) for n, r in rows.items()),
                      key=lambda x: (-x[1], -x[4]))

    def is_proc(self, name, ability):
        """A non-melee damage ability `name` never cast is a proc (weapon, buff or AA)."""
        return ability not in MELEE and (name, ability) not in self.casts

    def swings(self, f, name):
        return f.misses.get(name, 0) + sum(e[1] for (s, _, a), e in f.edges.items()
                                           if s == name and a in MELEE)

    def fight_abilities(self, f, name):
        """[(ability, total, hits, max, crit_pct, avg, proc_pct|None, [(target, total, hits, max)])]
        that `name` used on enemies, then heals as ('Heal: spell', total, casts, 0, 0, avg, None, [])."""
        fr = self.is_friendly
        agg, by_tgt = {}, {}
        for (s, t, a), e in f.edges.items():
            if s == name and not fr(t):
                g = agg.setdefault(a, [0, 0, 0, 0])
                g[0] += e[0]; g[1] += e[1]; g[3] += e[3]
                g[2] = max(g[2], e[2])
                by_tgt.setdefault(a, []).append((t, e[0], e[1], e[2]))
        sw = self.swings(f, name)
        out = sorted(((a, g[0], g[1], g[2], 100 * g[3] / g[1], g[0] / g[1],
                       100 * g[1] / sw if sw and self.is_proc(name, a) else None,
                       sorted(by_tgt[a], key=lambda x: -x[1])) for a, g in agg.items()),
                     key=lambda x: -x[1])
        heals = {}
        for (s, _, sp), h in f.heals.items():
            if s == name:
                g = heals.setdefault(sp, [0, 0])
                g[0] += h[0]; g[1] += h[1]
        out += sorted((('Heal: ' + sp, g[0], g[1], 0, 0, g[0] / g[1], None, []) for sp, g in heals.items()),
                      key=lambda x: -x[1])
        return out

    def procs(self, f, name):
        """[(ability, proc_pct)] for `name`, most frequent first."""
        return [(a[0], a[6]) for a in sorted(self.fight_abilities(f, name), key=lambda a: -a[2])
                if a[6] is not None]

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

    def fight_damage(self, f):
        fr = self.is_friendly
        return sum(e[0] for (s, t, _), e in f.edges.items() if fr(s) and not fr(t))

    def dps_series(self, f):
        """Group DPS per STEP seconds across the fight."""
        n = int(f.duration) // STEP + 1
        return [f.series.get(i, 0) / STEP for i in range(n)]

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
    assert s.loot[0][1:] == ('Drolvarg Pelt', 'a drolvarg sentry')
    assert p.classes == ['SHD', 'MNK', 'SHM'], p.classes
    m = merge(s.fights)
    assert m.duration == 9 and p.fight_damage(m) == 1193 + 5 and p.top_hit(m)[0] == 482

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
    print('ok')
