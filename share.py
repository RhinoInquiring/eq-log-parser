"""Shares what your log saw with EQL Lookup (eql-lookup.eqllogparser.workers.dev): one report per finished visit to a zone, sent in the
background, never in a fight. On from the first start, which a window says, until you stop it. The site adds the reports of all senders up.

In a report: the zone and its version, the day, if you were in a group, and for each NPC how often it died, what it dropped (with the item's number in the game), its level, health and fights, the spells and skills it used,
faction changes, what it said (with players' names taken out), and where you said it spawns; then chests, and items you saved with /say ground. With "Only kills and loot" just the kills, the loot and its numbers.
Not in it: your character, other players, pets, chat, what you said to an NPC, your damage. The site can tell when a report was sent."""
import hashlib
import hmac
import json
import re
import secrets
import threading
import time
import tkinter as tk
import urllib.error
import urllib.request
from collections import Counter
from datetime import date
from tkinter import ttk

import itemtab
import lookup
import mobdb
from applog import log
from link import QUIET, _NoRedirect
from lookup import SITE
from helpdoc import open_help
from overlay import ACCENT, load_cfg, save_cfg

KEY = re.compile(r'[\w-]{20,100}', re.A)
PAUSE = 1                # seconds between two reports
LOOK = 5                 # seconds between two looks for something to send
RETRY = 60               # seconds until the next try when the site cannot be reached
LEAN = {'kill', 'loot', 'chest'}   # all that goes with "Only kills and loot", and the items' ids
OWN = 'app-'             # a key starting so was made by the app; the intake takes it without knowing it
TERMS = 3                # what the window says goes out: 2 added what NPCs say, their fights and where they spawn, 3 their spells and skills. Who agreed to less is asked again
MAX_FACTS = 2500         # of one report; the intake takes 3000 (intake/report.js of the site)
MAX_TEXT = 500           # of a line an NPC says, as there
SUMS = ('fights', 'secs', 'swings', 'melee', 'damage')   # of the fights with an NPC that count: how many, how long, its blows, their damage, all its damage
YEAR = 1767225600        # 2026-01-01: a report's rev is the seconds since then, so a later one always wins, even if this database is lost


# ---- one visit as a report ----
def private(db):
    """Lower-case names of players: the ones your log named, and your characters."""
    return {r[0].lower() for r in db.execute('SELECT name FROM players')} | {
        r[0].partition('_')[0].lower() for r in db.execute('SELECT DISTINCT char FROM visits')}


def is_npc(name, people):
    """What the site does not know can be a pet ("Galen`s warder") or, if it is one word, a player nobody named yet: it stays here."""
    k = name.lower()
    return k not in people and (lookup.plain(name) in lookup.data().npc_names or ' ' in k and '`s ' not in k and "'s " not in k and not k.endswith(' pet'))


def about(n):
    """Health with three digits that count: enough for the site, and far fewer different numbers to add up."""
    return int(float(f'{n:.3g}'))


def unnamed(text, me, people):
    """What an NPC says, without players: '{name}' for your characters (me), for people where a name can stand, and for any single word it calls
    somebody by ("Time to die, Bob."), so also for players nobody named."""
    text = re.sub(rf"\b(?:{'|'.join(map(re.escape, sorted(me)))})\b", '{name}', text, flags=re.I) if me else text
    text = re.sub(r"(?<=, )[A-Z][a-z]+(?=[.!?,]|$)", '{name}', text)
    starts = {m.end() for m in re.finditer(r"(?:^|[.!?'\"]\s+)['\"]?", text)}   # there a word has a capital anyway: a name only if a comma follows
    return re.sub(r'\b[A-Z][a-z]+\b', lambda m: '{name}' if m[0].lower() in people and (m.start() not in starts or text[m.end():m.end() + 1] == ',') else m[0], text)


def facts(db, v, named, edits, people, lean=False, spots=()):
    """[[what, who, thing, value, times]] of a visit (a mobdb.Visit with its rows); grouped() makes the report of them. spots: [(mob, a, b, z)] to send along."""
    n = Counter()
    ok = lambda name: is_npc(name, people)
    n.update(('kill', mob.lower(), '', 0) for _, mob in v.kills if ok(mob))
    n.update(('level', mob.lower(), '', lvl) for _, mob, lvl, _ in v.cons if ok(mob))
    n.update(('rare', mob.lower(), '', 0) for _, mob, _, rare in v.cons if rare and ok(mob))
    reward = {}
    for _, item, src, _ in v.loot:
        name, plus = mobdb.split_plus(item)
        if src == 'Reward Chest':
            reward[name] = max(plus, reward.get(name, 0))
        elif not src.endswith('Chest') and ok(src):
            n['loot', src.lower(), name, plus] += 1
    if reward:
        n['chest', 'crawl', '', 0] = 1
        n.update(('chest', 'crawl', name, plus) for name, plus in reward.items())
    for _, _, bosses, loot in mobdb._encounters(v, named, edits):
        who = '|'.join(b.lower() for b in bosses if ok(b)) or 'unknown'
        n['chest', who, '', 0] += 1
        best = {}   # an item counts once for a chest, with its highest +
        for item, _ in loot:
            name, plus = mobdb.split_plus(item)
            best[name] = max(plus, best.get(name, 0))
        n.update(('chest', who, name, plus) for name, plus in best.items())
    top = {}
    for mob, hp, hit, *sums in db.execute('SELECT mob, hp, top, 1, secs, hits, melee, dmg FROM stats WHERE visit=?', (v.id,)):
        if ok(mob):
            n.update({(what, mob.lower(), '', 0): x for what, x in zip(SUMS, sums) if x})
            n['hp', mob.lower(), '', about(hp)] += 1
            top[mob.lower()] = max(hit, top.get(mob.lower(), 0))
    n.update(('hit', mob, '', hit) for mob, hit in top.items() if hit)
    for faction, src, trade, up, points in db.execute('SELECT faction, src, trade, up, n FROM factions WHERE visit=?', (v.id,)):
        if ok(src):
            n['hand' if trade else 'faction', src.lower(), faction, (points or 0.5) * (1 if up else -1)] += 1   # half a point: how many is not known
    for said, a, b, z in db.execute('SELECT item, a, b, z FROM ground WHERE visit=?', (v.id,)):
        for item in itemtab.linked(said):
            if itemtab.known(item):   # else it is whatever you typed
                n['ground', f'{a:g}, {b:g}, {z:g}', mobdb.split_plus(item)[0], 0] += 1
    n.update(('spawn', mob.lower(), f'{a:g}, {b:g}, {z:g}', 0) for mob, a, b, z in spots if ok(mob))
    me = {r[0].partition('_')[0].lower() for r in db.execute('SELECT DISTINCT char FROM visits')}
    for npc, how, cue, said in db.execute('SELECT npc, how, cue, text FROM speech WHERE visit=?', (v.id,)):
        if ok(npc) and len(text := unnamed(said, me, people)) <= MAX_TEXT:
            gave = cue if how == 'gave' and all(re.sub(r'^\d+ ', '', x).lower() in lookup.data().names for x in cue.split(', ')) else ''   # what you said to it stays here
            n['say', npc.lower(), (how, gave, text), 0] += 1
    n.update(('use', mob, name, 0) for mob, name in db.execute('SELECT mob, name FROM uses WHERE visit=?', (v.id,)) if ok(mob))
    if lean:
        n = Counter({k: times for k, times in n.items() if k[0] in LEAN})
    rows = [[*k, min(times, 10 ** 7 if k[0] in SUMS else 10000)] for k, times in n.items() if len(k[1]) <= 100 and (k[0] == 'say' or len(k[2]) <= 100)]
    if len(rows) > MAX_FACTS:
        log.warning('Share: a visit with %d facts; the %d most frequent are sent', len(rows), MAX_FACTS)
        rows = sorted(rows, key=lambda r: -r[4])[:MAX_FACTS]
    return sorted(rows, key=lambda r: [str(x) for x in r[:3]] + r[3:])


def grouped(rows, item_id=lambda name: None):
    """The facts by NPC, then the chests and what lay on the ground. An item has its number in the game with it, if that is known for sure."""
    def item(name, **more):   # icons.py takes 'A Metal Pipe (Fi)' and '(Fo)' for one item, so those get none
        i = None if name.endswith(')') else item_id(name)
        return {'item': name, **({'id': i} if i else {}), **more}
    spot = lambda text: [float(x) for x in text.split(', ')]
    mobs, chests, ground = {}, {}, []
    for what, who, thing, value, n in rows:
        if what == 'chest':
            c = chests.setdefault(who, {'whose': who.split('|'), 'opened': 0, 'loot': []})
            if thing:
                c['loot'].append(item(thing, plus=value, n=n))
            else:
                c['opened'] = n
            continue
        if what == 'ground':
            ground.append(item(thing, at=spot(who), n=n))
            continue
        m = mobs.setdefault(who, {})
        if what == 'loot':
            m.setdefault('loot', []).append(item(thing, plus=value, n=n))
        elif what in ('faction', 'hand'):
            m.setdefault(what, []).append({'faction': thing, 'points': value, 'n': n})
        elif what in ('level', 'hp'):
            m.setdefault(what, {})[str(value)] = n
        elif what == 'say':
            m.setdefault('says', []).append({'when': thing[0], **({'gave': thing[1]} if thing[1] else {}), 'text': thing[2], 'n': n})
        elif what == 'use':
            m.setdefault('uses', {})[thing] = n
        elif what == 'spawn':
            m.setdefault('spawns', []).append(spot(thing))
        else:
            m[what] = value if what == 'hit' else n
    return {'mobs': mobs, 'chests': list(chests.values()), 'ground': ground}


def load_visit(db, i):
    """A mobdb.Visit with its rows, or None."""
    row = db.execute('SELECT id, start, end, zone, base, size, tier, instance, crawl, party, tag FROM visits WHERE id=?', (i,)).fetchone()
    if not row:
        return None
    v = mobdb.Visit(row)
    for table in ('kills', 'loot', 'cons'):
        getattr(v, table).extend(r[1:] for r in db.execute(f'SELECT * FROM {table} WHERE visit=? ORDER BY t', (i,)))
    return v


def report(db, v, secret, char, item_id, *more):
    """What goes out for a visit, but for its rev. Its id is always the same, and says nothing without the secret."""
    return {'v': 2, 'id': hmac.new(secret.encode(), f'{char}|{v.start}'.encode(), hashlib.sha256).hexdigest()[:32], 'zone': v.base, 'mode': v.mode,
            'tier': v.tier or 0, 'group': int(bool(v.party)), 'day': date.fromtimestamp(v.start).isoformat(), **grouped(facts(db, v, *more), item_id)}


def mark(r, key, site):
    """What was sent, by whom and where: another key or site gets everything again. The items' ids do not count: they come from other files than the log."""
    bare = lambda x: {k: bare(y) for k, y in x.items() if k != 'id' or 'item' not in x} if isinstance(x, dict) else [bare(y) for y in x] if isinstance(x, list) else x
    return hashlib.sha256(json.dumps([bare(r), key, site]).encode()).hexdigest()[:16]


# ---- which visits still have to go: the table sent is the queue's memory ----
def init(db):
    db.execute('CREATE TABLE IF NOT EXISTS sent (char TEXT, start REAL, mark TEXT, PRIMARY KEY (char, start))')


class Share:
    """Sends from its own thread while on. app: gives .db, .lock, .icons, .parser, .recorder and .now()."""
    def __init__(self, app):
        self.app, self.stop, self.secret = app, None, None
        self.note, self.failed, self.sent, self.left = '', False, 0, None   # for the window; left: None until it has looked

    @property
    def on(self):
        return self.stop is not None

    def start(self, key, since=0, site=SITE, lean=False):
        """Send visits that began at `since` or later. False if that is no key or no site to send it to."""
        if not (KEY.fullmatch(key) and re.fullmatch(r'https://[\w.-]+|http://(?:localhost|127\.0\.0\.1):\d+', site) and self.app.db):
            return False
        self.halt()
        self.secret = own_secret()   # here, not in the thread: two threads writing the settings file lose settings
        self.stop, self.note, self.failed, self.sent, self.left = threading.Event(), 'Looking for finished visits…', False, 0, None
        threading.Thread(target=self.run, args=(key, since, site, lean, self.stop), name='share', daemon=True).start()
        return True

    def halt(self):
        if self.stop:
            self.stop.set()
        self.stop, self.note, self.failed = None, '', False

    def waiting(self, key, since=0, site=SITE, lean=False, stop=None):
        """[(report, char, start)] of finished visits that were not sent as they are now, oldest first. Takes the lock for one visit at a
        time, so the log reader and the window never wait long. Set .secret first, in the window's thread. OSError if the site does not answer: a name
        is only sent if it is an NPC's."""
        lookup.load()
        app, out, secret = self.app, [], self.secret
        item_id = app.icons.item_id if app.icons else lambda name: None
        with app.lock:
            db = app.db
            init(db)
            here = app.recorder and app.recorder.visit   # you are still in it
            named, people = mobdb.named_mobs(db), private(db)
            edits = {k: (n, b) for k, n, b in db.execute('SELECT key, name, bosses FROM encounters')}
            sent = {(c, s): m for c, s, m in db.execute('SELECT char, start, mark FROM sent')}
            ids = db.execute('SELECT id, char, start, base FROM visits WHERE start >= ? ORDER BY start', (since,)).fetchall()
            spots = {}   # base zone -> where you said what spawns; goes with the first visit to it
            for zone, *at in db.execute('SELECT zone, mob, a, b, z FROM spawns'):
                spots.setdefault(zone, []).append(at)
        for i, char, start, base in ids:
            here_spawn = spots.pop(base, ()) if i != here else ()
            if stop and stop.is_set():
                break
            with app.lock:
                v = i != here and load_visit(db, i)
                r = v and report(db, v, secret, char, item_id, named, edits, people, lean, here_spawn)
            if r and (r['mobs'] or r['chests'] or r['ground'] or (char, start) in sent) and sent.get((char, start)) != mark(r, key, site):
                out.append((r, char, start))
        return out

    def _busy(self):
        """In a fight, or the log is still being read."""
        p = self.app.parser
        return not p or not p.live or bool(p.fight and self.app.now() - p.fight.end < QUIET)

    def _say(self, stop, note, failed=False, left=None, sent=0):
        if stop is self.stop:   # not turned off or started anew meanwhile
            self.note, self.failed, self.sent = note, failed, self.sent + sent
            self.left = self.left if left is None else left

    def run(self, key, since, site, lean, stop):
        opener, seen, queue, wait = urllib.request.build_opener(_NoRedirect), None, [], 0
        while not stop.wait(wait):
            wait = LOOK
            try:
                with self.app.lock:
                    busy, now = self._busy(), (id(self.app.recorder), self.app.recorder and self.app.recorder.visit)
                if busy:
                    continue
                if now != seen:   # you left a zone, or opened another log
                    queue, seen = self.waiting(key, since, site, lean, stop), now
                    self._say(stop, self.note, self.failed, len(queue))
                if stop.is_set():
                    return
                if not queue:
                    self._say(stop, '', left=0)
                    continue
                r, char, start = queue[0]
                body = json.dumps({**r, 'rev': int(time.time()) - YEAR}).encode()
                req = urllib.request.Request(site + '/api/reports', body, headers={
                    'User-Agent': 'eq-log-parser', 'Content-Type': 'application/json', 'Authorization': f'Bearer {key}'})
                try:
                    with opener.open(req, timeout=20) as a:
                        taken = a.status in (200, 202) and json.loads(a.read(1000)).get('ok') is True
                    if not taken:
                        raise ValueError('not an answer of the site')
                except urllib.error.HTTPError as e:
                    if e.code not in (400, 413):
                        raise
                    log.warning('Share: the site refused a report (%d): %s', e.code, e.read(300).decode('utf-8', 'replace'))   # and always would
                    taken = False
                queue.pop(0)
                wait = PAUSE
                with self.app.lock:   # saved with what the log reader saves next, or by this
                    self.app.db.execute('INSERT OR REPLACE INTO sent VALUES (?,?,?)', (char, start, mark(r, key, site)))
                    self.app.db.commit()
                self._say(stop, '', left=len(queue), sent=taken)
            except urllib.error.HTTPError as e:
                note, wait = {401: ('The site does not know this key.', 3600), 403: ('The site takes no new senders now.', 3600), 429: ('Enough for today; the rest goes tomorrow.', 3600),
                                   404: ('The site does not take reports yet.', 3600), 405: ('The site does not take reports yet.', 3600)}.get(
                                       e.code, (f'The site answered with error {e.code}; trying again.', 300))
                self._say(stop, note, True)
            except (OSError, ValueError) as e:
                if not self.failed:   # never the key: logs get shared
                    log.warning('Share: cannot reach the site (%s)', type(e).__name__)
                wait = RETRY
                self._say(stop, 'Cannot reach the site; trying again.', True)
            except Exception:
                wait = 300
                self._say(stop, 'Something went wrong; see the app logs.', True)
                log.exception('Sharing failed')


# ---- window ----
def settings():
    return load_cfg().get('share', {})


def save(**kw):
    cfg = load_cfg()
    cfg.setdefault('share', {}).update(kw)
    save_cfg(cfg)


def own_secret():
    """Made once for this install, so nobody can work out from a report's id who sent it or when."""
    if not (s := settings().get('secret')):
        save(secret=(s := secrets.token_hex(16)))
    return s


def new_key():
    return OWN + secrets.token_urlsafe(24)


def own_key():
    """The key the app made before, so an emptied box does not make you another sender."""
    key = settings().get('key', '')
    return key if key.startswith(OWN) else new_key()


def agreed(c):
    return c.get('lean', True) or c.get('terms') == TERMS


def begin(share):
    """At the start of the app: go on unless you stopped it. True when the window has something to tell: it is on for the first time
    (only visits from now on go, so nothing is sent before you read it), or more would go out than you agreed to."""
    c = settings()
    if 'on' not in c:
        key, since = c.get('key') or new_key(), time.time()
        if not share.start(key, since, c.get('site', SITE)):
            return False
        save(key=key, on=True, since=since, lean=False, terms=TERMS)
        return True
    save()   # an older version kept no second copy
    if c['on'] and agreed(c):
        share.start(c.get('key', ''), c.get('since', 0), c.get('site', SITE), c.get('lean', True))
    return bool(c['on'] and not agreed(c))


def as_text(r):
    """A report as it is sent, by NPC."""
    return json.dumps(r, ensure_ascii=False, indent=2)


class ShareWindow:
    def __init__(self, root, share, first=False):
        self.share = share
        self.top = t = tk.Toplevel(root, bg='#1b1d23')
        t.title('Share with EQL Lookup')
        t.resizable(False, False)
        b = ttk.Frame(t, padding=16)
        b.pack()
        say = lambda text, dim=False, pad=(0, 0): ttk.Label(b, text=text, justify='left', wraplength=560,
                                                             **({'foreground': '#8a909c'} if dim else {})).pack(anchor='w', pady=pad)
        if first:
            say('Sharing is on. To turn it off, click Stop sharing below; it then stays off.', pad=(0, 8))
        say('Help fill the database at EQL Lookup with what your log sees. One report goes out for each visit, after you leave the zone and are out of combat.')
        say('Sent: the zone and its version, the day, if you were in a group, kills, and loot (with the game\'s item IDs). '
            'Unless you tick "Only kills and loot", also: levels, health, fights, spells, skills and faction changes of NPCs, where you said they spawn, items you saved with /say ground, '
            'and what NPCs say, with players\' names replaced by {name}. A name nobody could recognise can be left in such a line. '
            'Never sent: your name, other players, pets, chat, what you say, your damage. The site can tell when a report was sent. '
            'Click Preview to see every report before it goes.', True, (6, 10))
        row = ttk.Frame(b)
        row.pack(anchor='w')
        ttk.Label(row, text='Your key ').pack(side='left')
        self.entry = ttk.Entry(row, width=44, show='•')
        self.entry.pack(side='left')
        c = settings()
        self.entry.insert(0, c.get('key', ''))
        self.locked = ttk.Label(b, foreground=ACCENT)
        self.locked.pack(anchor='w', pady=(10, 0))
        self.past = tk.BooleanVar(value=c.get('since', 1) == 0)
        self.past_box = ttk.Checkbutton(b, text='Also send my past visits', variable=self.past)
        self.past_box.pack(anchor='w', pady=(4, 0))
        self.lean = tk.BooleanVar(value=c.get('lean', False))
        self.lean_box = ttk.Checkbutton(b, text='Only kills and loot', variable=self.lean)
        self.lean_box.pack(anchor='w', pady=(4, 0))
        row = ttk.Frame(b)
        row.pack(anchor='w', pady=(10, 0))
        self.go = ttk.Button(row, command=self.switch)
        self.go.pack(side='left')
        ttk.Button(row, text='Preview', command=self.preview).pack(side='left', padx=6)
        ttk.Button(row, text='What is collected', command=lambda: open_help('data.html')).pack(side='left')
        self.state = ttk.Label(b, justify='left', wraplength=560)
        self.state.pack(anchor='w', pady=(12, 0))
        self.hint = '' if share.on or not c.get('on') or agreed(c) else 'Reports now hold more than when you turned this on: read above what goes out, then start again.'
        self.show()

    def switch(self):
        if self.share.on:
            self.share.halt()
            save(on=False)
            self.hint = ''
        else:
            key, site = self.entry.get().strip() or own_key(), settings().get('site', SITE)
            since = 0 if self.past.get() else settings().get('since') or time.time()   # turned off and on again: what you did meanwhile goes too
            if self.share.start(key, since, site, self.lean.get()):
                save(key=key, on=True, since=since, lean=self.lean.get(), terms=TERMS)
                self.entry.delete(0, 'end')
                self.entry.insert(0, key)
                self.hint = ''
            else:
                self.hint = 'That is not a key. Leave it empty and the app makes one.' if self.share.app.db else 'The database cannot be used; see the app logs.'
        self.show()

    def preview(self):
        """Works without a key. With nothing new to send yet, your past visits show what it will look like."""
        if self.share.app.db:
            c = settings()
            since = 0 if self.past.get() else c.get('since', 0)
            Preview(self.top, self.share, self.entry.get().strip(), since, c.get('site', SITE), self.lean.get(), not since and not self.past.get())

    def show(self):
        """Also called every second by the app."""
        s = self.share
        self.go.config(text='Stop sharing' if s.on else 'Start sharing')
        self.locked.config(text='To change the key or these two boxes, click Stop sharing first, then Start sharing again.' if s.on else
                           'Set these before you click Start sharing:')
        for w in (self.entry, self.past_box, self.lean_box):
            w.config(state='disabled' if s.on else 'normal')
        left = '' if s.left is None else f'{s.sent} sent since the app started, {s.left} waiting.'
        self.state.config(text='\n'.join(filter(None, (self.hint, s.note, left))) if s.on or self.hint else 'Off. Nothing is sent.')


class Preview:
    """Every report that would go out now, word for word."""
    def __init__(self, root, share, key, since, site, lean, only_show):
        self.only_show, self.failed = only_show, False
        self.top = t = tk.Toplevel(root, bg='#1b1d23')
        t.title('Preview: nothing is sent from here')
        t.geometry('900x560')
        self.head = ttk.Label(t, text='Looking…', padding=(12, 10), justify='left', wraplength=870)
        self.head.pack(anchor='w')
        b = ttk.Frame(t, padding=(12, 0, 12, 12))
        b.pack(fill='both', expand=True)
        self.list = ttk.Treeview(b, show='tree', selectmode='browse')
        self.list.column('#0', width=270)
        bar = ttk.Scrollbar(b, command=self.list.yview)
        self.list.config(yscrollcommand=bar.set)
        self.list.pack(side='left', fill='y')
        bar.pack(side='left', fill='y', padx=(0, 10))
        self.text = tk.Text(b, bg='#14161b', fg='#d7dae0', font=('Consolas', 10), wrap='word', relief='flat', padx=10, pady=8, state='disabled')
        self.text.pack(side='left', fill='both', expand=True)
        self.list.bind('<<TreeviewSelect>>', self.pick)
        self.stop, self.found = threading.Event(), None
        share.secret = own_secret()
        t.bind('<Destroy>', lambda e: e.widget is t and self.stop.set())
        threading.Thread(target=self.look, args=(share, key, since, site, lean), name='share preview', daemon=True).start()
        t.after(100, self.fill)

    def look(self, share, key, since, site, lean):
        try:
            self.found = [r for r, *_ in share.waiting(key, since, site, lean, self.stop)][::-1]
        except Exception:
            log.exception('Share preview failed')
            self.failed, self.found = True, []

    def fill(self):
        if self.found is None:
            self.top.after(100, self.fill)
            return
        n = len(self.found)
        reports = f'{n} report{"s" * (n != 1)}'
        self.head.config(text='Cannot make a report: EQL Lookup does not answer.' if self.failed else 'Nothing to send: no finished visit that the site does not have.' if not n else
                         (f'What a report looks like, from your past visits ({reports}). These stay here: only visits after you start are sent.' if self.only_show else
                          f'{reports} would be sent, newest first.') + ' This is all that is in one, plus a number for when it is sent.')
        for i, r in enumerate(self.found):
            self.list.insert('', 'end', iid=str(i), text=f'{r["day"]}  {r["zone"]}  ({len(r["mobs"])} NPCs)')
        if n:
            self.list.selection_set('0')

    def pick(self, _=None):
        if sel := self.list.selection():
            self.text.config(state='normal')
            self.text.delete('1.0', 'end')
            self.text.insert('1.0', as_text(self.found[int(sel[0])]))
            self.text.config(state='disabled')


if __name__ == '__main__':   # self-test
    import http.server
    import types
    from eqlog import Parser

    lookup.sample()
    clock = lambda s: time.strftime('[%a %b %d %H:%M:%S %Y] ', time.localtime(1_790_000_000 + s))
    app = types.SimpleNamespace(db=mobdb.connect(':memory:'), lock=threading.Lock(), parser=Parser('Hero'), now=lambda: 2e9,
                                icons=types.SimpleNamespace(item_id={'Bronze Sword': 5023, 'Orb': 7, 'Pipe (Fi)': 8}.get))
    app.recorder = mobdb.Recorder(app.db, app.parser, 'Hero_someserver')

    def play(*lines):
        for s, x in lines:
            for part in (app.parser, app.recorder):
                part.feed(clock(s) + x)
        app.db.commit()
    play((0, 'You have entered Crushbone.'), (1, 'an orc pawn - a rare creature - scowls at you, ready to attack. (Lvl: 3)'), (2, 'You slash an orc pawn for 1234 points of damage.'),
         (3, 'An orc pawn hits YOU for 9 points of damage.'), (3, 'An orc pawn begins casting Fear.'), (3, 'Stranger begins casting Fear.'), (4, 'Your faction standing with Crushbone Orcs has been adjusted by -5.'),
         (4, 'Your faction standing with Emerald Warriors could not possibly get any better.'), (4, 'You have slain an orc pawn!'),
         (5, "--You have looted a Bronze Sword +2 from an orc pawn's corpse.--"), (6, "Friend tells the group, 'hello there'"),
         (7, "You say, 'ground Rat Ears'"), (8, 'Your Location is 1.50, -2.00, 3.00'), (9, "You say, 'ground meet me here Friend'"), (10, 'Your Location is 9.00, 9.00, 9.00'))
    v = app.recorder.visit
    app.db.executemany('INSERT INTO kills VALUES (?,?,?)', [(v, 1.79e9, x) for x in ('Friend', 'Hero', 'Stranger', 'Friend`s warder', 'Friend pet', 'Emperor Crush')])
    app.db.executemany('INSERT INTO loot VALUES (?,?,?,?,1)', [
        (v, 1.79e9 + 50, 'Crown +1', 'Chest'), (v, 1.79e9 + 50, 'Crown +1', 'Chest'), (v, 1.79e9 + 60, 'Orb', 'Reward Chest'), (v, 1.79e9 + 60, 'Pipe (Fi)', 'Reward Chest'), (v, 1.79e9 + 60, 'Ring', 'Stranger')])
    app.db.executemany('INSERT INTO speech VALUES (?,1,?,?,?,?)', [(v, 'an orc pawn', 'fight', '', 'Time to die, Hero.'), (v, 'An orc pawn', 'fight', '', 'Time to die, Unheard.'),
                       (v, 'an orc pawn', 'said', 'my private question', 'What do you want?'), (v, 'Stranger', 'said', 'x', 'psst'), (v, 'Friend', '', '', 'psst')])
    mobdb.add_spawn(app.db, 'Crushbone', 'an orc pawn', 4.5, -6, 7)
    cfg = {}

    def load_cfg():
        assert threading.current_thread() is threading.main_thread()   # the sending thread stays out of the settings file
        return json.loads(json.dumps(cfg))
    save_cfg = cfg.update
    s, K = Share(app), 'k' * 30
    s.secret = own_secret()
    assert not s.on and s.waiting(K) == []   # nothing goes while you are still in the zone
    assert begin(s) and s.on and cfg['share']['on'] and re.fullmatch(r'app-[\w-]{32}', cfg['share']['key']) and KEY.fullmatch(cfg['share']['key'])   # on by itself, and says so
    assert time.time() - cfg['share']['since'] < 60 and s.waiting(cfg['share']['key'], cfg['share']['since']) == []   # past visits stay here
    s.halt()
    key = cfg['share']['key']
    assert not begin(s) and s.on and cfg['share']['key'] == key == own_key()   # the next start: the same key, and no window
    s.halt()
    save(lean=False, terms=1)
    assert begin(s) and not s.on         # agreed to less: asked first
    save(on=False, terms=TERMS)
    assert not begin(s) and not s.on     # stopped stays stopped
    play((20, 'You have entered Rat Hole.'))
    (r, *_), = s.waiting(K)
    pawn = r['mobs']['an orc pawn']
    assert r['mobs'] == {'emperor crush': {'kill': 1}, 'an orc pawn': {
        'kill': 1, 'level': {'3': 1}, 'rare': 1, 'hp': {'1230': 1}, 'hit': 9, **{k: pawn[k] for k in SUMS}, 'loot': [{'item': 'Bronze Sword', 'id': 5023, 'plus': 2, 'n': 1}],
        'faction': [{'faction': 'Crushbone Orcs', 'points': -5, 'n': 1}, {'faction': 'Emerald Warriors', 'points': 0.5, 'n': 1}], 'uses': {'Fear': 1}, 'spawns': [[4.5, -6, 7]],
        'says': [{'when': 'fight', 'text': 'Time to die, {name}.', 'n': 2}, {'when': 'said', 'text': 'What do you want?', 'n': 1}]}}, r['mobs']
    assert [pawn[k] for k in ('fights', 'swings', 'melee', 'damage')] == [1, 1, 9, 9]
    assert sorted(r['chests'], key=str) == sorted([{'whose': ['crawl'], 'opened': 1, 'loot': [{'item': 'Orb', 'id': 7, 'plus': 0, 'n': 1}, {'item': 'Pipe (Fi)', 'plus': 0, 'n': 1}]},
                                                  {'whose': ['an orc pawn', 'emperor crush'], 'opened': 1, 'loot': [{'item': 'Crown', 'plus': 1, 'n': 1}]}], key=str), r['chests']
    assert r['ground'] == [{'item': 'Rat Ears', 'at': [1.5, -2, 3], 'n': 1}]
    who = {'hero'}, {'hero', 'bob', 'will', 'friend'}
    for said, want in (('HERO! Begone, hero.', '{name}! Begone, {name}.'), ('You will not evade me, Unheard!', 'You will not evade me, {name}!'), ('Bob, run! I told Bob so.', '{name}, run! I told {name} so.'),
                       ('Will you help? So, you know Kargek.', 'Will you help? So, you know Kargek.'), ("It's Iksars like you, fool!", "It's Iksars like you, fool!")):
        assert unnamed(said, *who) == want, unnamed(said, *who)
    assert (r['zone'], r['mode'], r['tier'], r['group'], len(r['id'])) == ('Crushbone', 'open', 0, 0, 32) and json.loads(as_text(r)) == r
    assert not re.search('hero|friend|stranger|someserver|hello|17900|private|psst|unheard', json.dumps(r).lower())
    few = s.waiting(K, lean=True)[0][0]
    assert few['mobs'] == {'an orc pawn': {k: pawn[k] for k in ('kill', 'loot')}, 'emperor crush': {'kill': 1}} and (few['chests'], few['ground'], few['id']) == (r['chests'], [], r['id'])
    assert [agreed(c) for c in ({'lean': True}, {}, {'lean': False}, {'lean': False, 'terms': TERMS})] == [True, True, False, True]
    assert s.waiting(K)[0][0]['id'] == r['id'] and s.waiting(K, 1.8e9) == []

    got, codes = [], []

    class Site(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            code = codes.pop(0) if codes else 202
            got.append((code, self.path, self.headers['Authorization'], json.loads(self.rfile.read(int(self.headers['Content-Length'])))))
            self.send_response(code)
            if code == 302:
                self.send_header('Location', '/elsewhere')
            self.end_headers()
            self.wfile.write(b'{"ok": true}' if code in (200, 202) else b'{"error": "no"}')

        def log_message(self, *a):
            pass
    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Site)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url, LOOK, PAUSE = f'http://127.0.0.1:{server.server_port}', 0.02, 0.01

    def until(ok):
        end = time.time() + 5
        while not ok():
            assert time.time() < end, (s.note, s.left, s.sent, got)
            time.sleep(0.01)
    assert not any(s.start(*x) for x in (('short', 0, url), (K + '\n', 0, url), (K, 0, 'http://example.com'), (K, 0, url + '/x')))
    assert s.start(K, 0, url)
    time.sleep(0.1)
    assert got == []                                                     # the log is still being read
    app.parser.live, app.now = True, lambda: app.parser.fight.end + 5
    time.sleep(0.1)
    assert got == []                                                     # in a fight
    app.now = lambda: 2e9
    until(lambda: s.left == 0 and s.sent == 1)
    code, path, auth, body = got.pop()
    assert (path, auth) == ('/api/reports', 'Bearer ' + K) and {k: x for k, x in body.items() if k != 'rev'} == r and body['rev'] > 0
    s.halt()
    assert s.waiting(K, 0, url) == [] and len(s.waiting(K)) == 1         # once per site
    app.icons = None
    assert s.waiting(K, 0, url) == []                                    # an id that comes or goes later sends nothing again
    app.db.execute("INSERT INTO players VALUES ('Emperor Crush')")       # a visit that reads differently later goes again, as the same visit
    s.start(K, 0, url)
    until(lambda: s.sent == 1 and s.left == 0)
    assert got[-1][3]['id'] == r['id'] and 'emperor' not in json.dumps(got.pop()) and not got

    def again(*c):
        s.halt()
        app.db.execute('DELETE FROM sent')
        got.clear()
        codes[:] = c
        s.start(K, 0, url)
    for code, note in ((401, 'know this key'), (429, 'tomorrow'), (404, 'not take reports'), (500, 'error 500'), (302, 'error 302')):
        again(code)
        until(lambda: s.failed)
        assert note in s.note and len(got) == 1 and s.left != 0 and s.waiting(K, 0, url), (code, s.note)   # it stays in the queue
    again(400)
    until(lambda: s.left == 0 and got)
    assert s.sent == 0 and s.waiting(K, 0, url) == []                    # one the site never takes does not hold up the others
    server.shutdown()
    server.server_close()
    RETRY = 0.05
    again()
    until(lambda: s.failed)
    assert 'Cannot reach' in s.note and s.left and s.waiting(K, 0, url)
    server = http.server.ThreadingHTTPServer(('127.0.0.1', server.server_port), Site)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    until(lambda: s.sent == 1 and not s.failed)                          # back: it goes by itself
    s.halt()
    assert not s.on and s.note == ''
    # where something spawns goes with the first visit to its zone only; a new spot sends that one again
    again()
    until(lambda: s.sent == 1)
    s.halt()
    play((30, 'You have entered Crushbone.'), (31, 'You have slain an orc pawn!'), (40, 'You have entered Rat Hole.'))
    (new, *_), = s.waiting(K, 0, url)
    assert new['mobs'] == {'an orc pawn': {'kill': 1}}
    mobdb.add_spawn(app.db, 'Crushbone', 'emperor crush', 90, 90, 9)
    app.db.execute('DELETE FROM players')
    assert [x['mobs'].get('emperor crush', {}).get('spawns') for x, *_ in s.waiting(K, 0, url)] == [[[90, 90, 9]], None]
    print('ok')
