"""Linked damage meters: every app in a room sends its own damage to a small relay (see relay/) and gets the others'.
The room code is the random part of the relay's address; '-anything' after it makes another room on the same relay.
Totals are encrypted with a key made from the code. That keeps out who does not have it, but not who runs the relay.
So only what the others may see anyway is sent."""
import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
import tkinter as tk
import urllib.error
import urllib.request
import zlib
from collections import deque
from tkinter import ttk

from applog import log
from eqlog import STEP, VERSION
from helpdoc import open_help
from overlay import load_cfg, save_cfg

EVERY, IDLE = 3, 15      # seconds between two exchanges: while anybody fights / otherwise (the relay's free plan has a daily limit)
BACK = 300               # seconds of damage each message holds, so a lost one does no harm
QUIET = 60               # seconds after a fight before it counts as idle
MAX_REPLY = 200_000
MAX_DATA = 8000          # characters of one message; the relay takes 8192 with what is around it
GONE = 40                # seconds without a word after which a player no longer counts as here
SETTLE = 10              # seconds nobody new must have come before you are asked about the run
LATE = 2                 # seconds a message may take
SAME_DEATH = 6           # seconds between two logs' lines about one death
RUN_ID = re.compile(r'[0-9a-f]{12}')
RELAY = 'hub-{}.eqllogparser.workers.dev'   # {} = the room code; useless without one
CODE = re.compile(r'(?:([0-9a-f]{10})|https://((?=.{4,200}$)[a-z0-9-]+(?:\.[a-z0-9-]+)+)/?)(-[a-z0-9]{1,20})?')   # or your own relay's address
NAME = re.compile(r'[A-Z][a-z]{2,20}')


# ---- room code and encryption ----
def read_code(code):
    """(relay host, secret) of a room code, or None if it is none."""
    m = CODE.fullmatch(''.join(code.split()).lower())
    if not m:
        return None
    host = RELAY.format(m[1]) if m[1] else m[2]
    return host, hashlib.sha256(f'eq-log-parser {host} {m[3] or ""}'.encode()).digest()


ROOM = re.compile(r'\b[0-9a-f]{10}-[a-z0-9]{6}\b')   # as new_room() makes them
INVITE = re.compile(r"^([A-Z][a-z]+) tells (?:you|the (?:group|raid|guild|fellowship)), +'(.*)'$")


def new_room(code):
    """A code for a new room on the same relay as this room code, or None if it is none."""
    m = CODE.fullmatch(''.join(code.split()).lower())
    if not m:
        return None
    return (m[1] or f'https://{m[2]}/') + '-' + ''.join(secrets.choice('abcdefghjkmnpqrstuvwxyz23456789') for _ in range(6))


def invited(msg):
    """(who, room code) if this log line is another player's chat with a room code in it, else None. Not from /say
    or the public channels: anybody could write there."""
    m = INVITE.match(msg) if '-' in msg else None
    code = m and ROOM.search(m[2])
    return (m[1], code[0]) if code else None


def _key(secret, use):
    return hmac.digest(secret, use, 'sha256')


def _mix(secret, nonce, data):
    """data xor a key stream only the secret and nonce give (SHAKE-256)."""
    pad = hashlib.shake_256(_key(secret, b'encrypt') + nonce).digest(len(data))
    return bytes(a ^ b for a, b in zip(data, pad))


def seal(secret, obj):
    nonce = secrets.token_bytes(16)
    body = nonce + _mix(secret, nonce, zlib.compress(json.dumps(obj, separators=(',', ':')).encode()))
    return base64.b64encode(body + _key(secret, b'sign' + body)).decode()


def unseal(secret, text):
    """What seal() was given; ValueError if it was not made with this secret or is too big."""
    raw = base64.b64decode(text, validate=True)
    body, sign = raw[:-32], raw[-32:]
    if len(raw) < 48 or not hmac.compare_digest(sign, _key(secret, b'sign' + body)):
        raise ValueError('not from this room')
    z = zlib.decompressobj()
    try:
        data = z.decompress(_mix(secret, body[:16], body[16:]), MAX_REPLY)
    except zlib.error as e:
        raise ValueError(str(e))
    if z.unconsumed_tail:
        raise ValueError('too big')
    return json.loads(data)


# ---- what is sent, and what is done with it ----
def recent(p, now):
    """The fights of the last BACK seconds, newest first, the one still going included."""
    return [f for f in ([p.fight] if p.fight and p.fight not in p.fights[-1:] else []) + p.fights[:-41:-1] if now - f.end <= BACK]


def run_id(p, run):
    """What names one run of a zone (Parser.run). Apps whose logs show the same instance number get the same one."""
    zone, t, _, number = run
    return hashlib.sha256((f'{VERSION.sub("", zone)} {number}' if number else f'{p.me} {t} {zone}').encode()).hexdigest()[:12]


def pack(p, now, room=None, back=BACK):
    """Your damage of the last `back` seconds, pets included. Times are 'seconds ago': no two clocks need to agree.
    fights: [[id, zone, seconds since its start, [[step, damage], ...]], ...], all that v0.9 and older read
    more: runs [[id, zone, raid / crawl / instance?, [ids known to be the same run]]], the run you are in,
          hits [[fight id, seconds since its start, run id, mob, [[step, damage], ...]]] and dead [[mob, seconds ago]]"""
    fights, hits, runs = [], [], [p.run] if p.run else []
    for f in recent(p, now)[:20]:
        ago, steps, mobs = round(now - f.start, 1), {}, {}
        for (k, mob), n in f.mine.items():
            if k >= (now - back - f.start) // STEP:
                steps[k] = steps.get(k, 0) + n
                mobs.setdefault(mob, []).append([k, n])
        if steps:
            fights.append([int(f.start), p.visit_zone(f.sess, f.visit), ago, [list(s) for s in steps.items()]])
            if f.run:
                hits += [[int(f.start), ago, run_id(p, f.run), mob, s] for mob, s in mobs.items()]
                if f.run not in runs:
                    runs.append(f.run)
    ids = [(run_id(p, r), r) for r in runs]
    return {'name': p.me, 'pets': sorted(p.my_pets)[-20:], 'fights': fights, 'more': {
        'run': ids[0][0] if p.run else '', 'hits': hits, 'dead': [[m, round(now - t, 1)] for t, m in p.died if now - t <= back],
        'runs': [[i, r[0], r[2], sorted((room.same.get(i, {i}) if room else {i}) - {i})[:30]] for i, r in ids]}}


def message(secret, p, now, room):
    """pack() sealed; of less time if it would not fit the relay's limit."""
    for back in (BACK, 120, 45, 15):
        data = seal(secret, pack(p, now, room, back))
        if len(data) < MAX_DATA:
            break
    return data


class Room:
    """The damage the others in the room reported, and who is in the same run of a zone as you."""
    def __init__(self):
        self.steps = {}   # name -> {(fight id, step, mob): [when, damage, zone, run id]}; mob None = an older app, which does not say
        self.peers = {}   # name -> {'runs': {id: (zone, special, ids)}, 'run': id, 'dead': [(when, mob)], 'heard': when}
        self.same = {}    # id of a run of yours -> all ids known to be that run
        self.no, self.asked, self.met = set(), set(), {}   # their run ids: not yours, asked about; run id -> when first met

    def take(self, p, msg, age, now):
        """Keep what a message says. Returns its sender's name, or None for junk or yourself."""
        try:
            name, pets, fights, more, peer = msg['name'], msg['pets'], msg['fights'], msg.get('more'), None
            if not NAME.fullmatch(name) or name == p.me:
                return None
            at = lambda ago, k: now - age - float(ago) + int(k) * STEP
            dmg = lambda n: max(0, min(int(n), 10 ** 8))
            if more:
                got = {(int(i), int(k), str(mob)[:64]): [at(ago, k), dmg(n), '', str(run)]
                       for i, ago, run, mob, steps in more['hits'][:400] for k, n in steps[:BACK]}
                peer = {'run': str(more['run']), 'heard': now - age, 'dead': [(at(ago, 0), str(m)) for m, ago in more['dead'][:80]],
                        'runs': {str(i): (str(zone)[:80], bool(special), {str(i), *(x for x in ids[:30] if RUN_ID.fullmatch(x))})
                                 for i, zone, special, ids in more['runs'][:21]}}
                for v in got.values():
                    v[2] = peer['runs'][v[3]][0]
            else:
                got = {(int(i), int(k), None): [at(ago, k), dmg(n), str(zone)[:80], '']
                       for i, zone, ago, steps in fights[:20] for k, n in steps[:BACK]}
            pets = {x for x in pets[:20] if NAME.fullmatch(x)}
        except (TypeError, ValueError, KeyError, OverflowError, AttributeError):
            return None
        mine = self.steps.setdefault(name, {})
        for k, v in got.items():
            if k in mine:
                mine[k][1] = v[1]   # when: as first heard, so it does not wander with the network
            else:
                mine[k] = v
        if peer:
            old = self.peers.get(name, {}).get('runs', {})
            peer['runs'] = dict(list({**old, **peer['runs']}.items())[-40:])
            self.peers[name] = peer
            for run in {p.run, *(f.run for f in recent(p, now))} - {None}:
                self.ids(p, run)
            for ids in self.same.values():   # somebody found out for us
                for _, _, theirs in peer['runs'].values():
                    if ids & theirs:
                        ids |= theirs
        p.linked_pets.update((x, name) for x in pets if x != p.me)
        return name

    def ids(self, p, run):
        i = run_id(p, run)
        return self.same.setdefault(i, {i})

    def here(self, p, now):
        """[(name, their run id, special?, synced?)] of those in a zone of the same name as yours right now."""
        out = []
        for name, peer in self.peers.items():
            zone, special, ids = peer['runs'].get(peer['run'], ('', False, set()))
            if p.run and zone == p.run[0] and now - peer['heard'] <= GONE:
                out.append((name, peer['run'], special, peer['run'] not in self.no and bool(ids & self.ids(p, p.run))))
        return sorted(out)

    def question(self, p, now):
        """Names to ask about: 'the same run as theirs?', or []. Only in a raid, crawl or instance, once for each run of theirs,
        and not when you are synced with somebody in it already: whoever comes later is asked by their own app."""
        here = self.here(p, now)
        if any(h[3] for h in here):
            return []
        new = [h for h in here if (h[2] or p.run[2]) and h[1] not in self.no | self.asked]
        if not new or now - max(self.met.setdefault(h[1], now) for h in new) < SETTLE:   # the others may still be zoning in
            return []
        return [(h[0], h[1]) for h in new]

    def answer(self, p, run, theirs, yes):
        """theirs = [their run id]; run = yours when you were asked."""
        if not yes:
            self.no |= set(theirs)
            return
        self.no -= set(theirs)
        mine = self.ids(p, run)
        for peer in self.peers.values():
            for i in set(theirs) & peer['runs'].keys():
                mine |= peer['runs'][i][2]

    def _other(self, p, peer, mob, when):
        """Was it another mob of this name? Yes if theirs died, but none did here then, though yours died too."""
        theirs = min((t for t, m in peer['dead'] if m == mob and t >= when - STEP), default=None)
        mine = [t for t, m in p.died if m == mob and t >= when - STEP]
        return theirs is not None and bool(mine) and all(abs(t - theirs) > SAME_DEATH for t in mine)

    def apply(self, p, now):
        """Credit the recent fights with what the others did in them and your log did not see. In the same run that is
        everything; else what they did to a mob of a name you fight, in a zone of the same name."""
        fights = recent(p, now)
        keep = min([now - 2 * BACK, *(f.start - STEP for f in fights)])
        for name in self.steps:
            self.steps[name] = {k: v for k, v in self.steps[name].items() if v[0] >= keep}
        for f in fights:
            zone, far = p.visit_zone(f.sess, f.visit), {}
            ids = self.ids(p, f.run) if f.run else set()
            seen, fought = {}, set()
            for (s, t, _), e in f.edges.items():
                a, b = p.is_friendly(s), p.is_friendly(t)
                if a and not b:
                    o = p.owner(s) or s
                    seen[o, t] = seen.get((o, t), 0) + e[0]
                    seen[o, None] = seen.get((o, None), 0) + e[0]
                    fought.add(t)
                elif b and not a:
                    fought.add(s)
            for name, steps in self.steps.items():
                peer, total = self.peers.get(name), {}
                for (_, _, mob), (when, n, z, run) in steps.items():
                    if not f.start - STEP < when <= f.end + LATE or run in self.no:
                        continue
                    if not (mob is not None and ids & peer['runs'].get(run, ('', False, set()))[2]):
                        if z != zone and 'Unknown zone' not in (z, zone):
                            continue
                        if mob is not None and (mob not in fought or self._other(p, peer, mob, when)):
                            continue
                    total[mob] = total.get(mob, 0) + n
                for mob, n in total.items():
                    if n > seen.get((name, mob), 0):
                        far[name, mob or ''] = n - seen.get((name, mob), 0)
            # ponytail: replaced each time, so what a player who is no longer in the room did stays only while the app runs
            if self.steps:
                f.far = far


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a):
        return None


class Link:
    """Talks to the relay from its own thread while on. app: gives .parser, .lock and .now()."""
    def __init__(self, app):
        self.app, self.stop, self.code = app, None, ''
        self.invites, self.asked = deque(maxlen=5), set()   # from the reader thread; codes already asked about
        self.room = None   # of the running thread; use it under the app's lock
        self.note, self.heard, self.failed = '', {}, False   # for the window: state; name -> when last heard

    @property
    def on(self):
        return self.stop is not None

    def start(self, code):
        """Join the room of this code. False if it is no room code."""
        got = read_code(code)
        if not got:
            return False
        self.halt()
        self.code, self.stop, self.heard = ''.join(code.split()).lower(), threading.Event(), {}
        self.note, self.failed = 'Connecting…', False
        threading.Thread(target=self.run, args=(*got, self.stop), daemon=True).start()
        return True

    def check(self, msg):
        """A new line of the live log: is it an invite?"""
        got = invited(msg)
        if got and got[1] not in self.asked and got[1] != self.code * self.on:
            self.asked.add(got[1])
            self.invites.append(got)

    def halt(self):
        if self.stop:
            self.stop.set()
        self.stop, self.note, self.heard, self.room = None, '', {}, None

    def question(self):
        """(your run, [(name, their run id)]) to ask 'the same run?' about now, or None. Each is given once. Needs the lock."""
        p = self.app.parser
        if not (self.on and self.room and p and p.run and p.live):
            return None
        who = self.room.question(p, self.app.now())
        self.room.asked |= {i for _, i in who}
        return (p.run, who) if who else None

    def answer(self, run, who, yes):
        """Needs the lock."""
        if self.room and self.app.parser:
            self.room.answer(self.app.parser, run, [i for _, i in who], yes)
            self.room.apply(self.app.parser, self.app.now())

    def pause(self, stop, wait):
        """Wait this many seconds; an idle app stops waiting once you fight. True when the link was stopped."""
        end = time.monotonic() + wait
        while (left := end - time.monotonic()) > 0 and not stop.wait(min(left, 1)):
            f = self.app.parser and self.app.parser.fight
            if f and not self.failed and wait == IDLE and self.app.now() - f.end < EVERY:
                break
        return stop.is_set()

    def run(self, host, secret, stop):
        me, room = secrets.token_hex(8), Room()
        url = f'https://{host}/{_key(secret, b"room")[:16].hex()}'
        opener, wait, parser, log_on = urllib.request.build_opener(_NoRedirect), 0, None, True
        while not self.pause(stop, wait):
            app, note, failed = self.app, '', True
            try:
                with app.lock:
                    p = app.parser
                    if not (p and p.live):
                        wait = 1
                        continue
                    if p is not parser:   # another log was opened
                        parser, room = p, Room()
                    if not stop.is_set():
                        self.room = room
                    now = app.now()
                    data = message(secret, p, now, room)
                    busy = any(now - f.end < QUIET for f in recent(p, now))
                req = urllib.request.Request(url, json.dumps({'id': me, 'data': data}).encode(),
                                             headers={'User-Agent': 'eq-log-parser', 'Content-Type': 'application/json'})
                with opener.open(req, timeout=10) as r:
                    others = json.loads(r.read(MAX_REPLY))
                heard = {}
                with app.lock:
                    if stop.is_set() or app.parser is not p:
                        continue
                    now = app.now()
                    for o in others:
                        try:
                            msg = unseal(secret, o['data'])
                            name = room.take(p, msg, o['age'] / 1000, now)
                        except (ValueError, TypeError, KeyError):
                            continue
                        if name:
                            heard[name] = time.time() - o['age'] / 1000
                            busy = busy or any(f[2] - f[3][-1][0] * STEP < QUIET for f in msg['fights'] if f[3])
                    room.apply(p, now)
                self.heard, wait, failed = heard, EVERY if busy else IDLE, False
            except urllib.error.HTTPError as e:
                wait = 60
                note = ('This room is full.' if e.code == 409 else
                        'The relay\'s free limit for today may be used up; trying again.' if e.code in (429, 503, 1027) else
                        f'The relay answered with error {e.code}; trying again.')
            except (OSError, ValueError, TypeError) as e:
                wait, note = 15, 'Cannot reach the relay; trying again.'
                if log_on:   # never the address or code: logs get shared
                    log.warning('Linked meters: cannot reach the relay (%s)', type(e).__name__)
            except Exception:
                wait, note = 60, 'Something went wrong; see the app logs.'
                log.exception('Linked meters failed')
            log_on = not failed
            if not stop.is_set():
                self.note, self.failed = note, failed


# ---- window ----
def save(**kw):
    cfg = load_cfg()
    cfg.setdefault('link', {}).update(kw)
    save_cfg(cfg)


class Popup:
    """A question over the game, with two buttons. Goes away by itself."""
    STAY = 60

    def __init__(self, root, title, text, yes, no, on_yes, on_no=lambda: None):
        self.top = t = tk.Toplevel(root, bg='#e0a84e')
        t.overrideredirect(True)
        t.attributes('-topmost', True)
        b = tk.Frame(t, bg='#1b1d23', padx=16, pady=12)
        b.pack(padx=2, pady=2)
        tk.Label(b, text=title, bg='#1b1d23', fg='#e0a84e', font=('Segoe UI', 12, 'bold'), wraplength=460).pack()
        tk.Label(b, text=text, bg='#1b1d23', fg='#8a909c', font=('Segoe UI', 9), wraplength=460).pack(pady=(2, 8))
        row = tk.Frame(b, bg='#1b1d23')
        row.pack()
        for label, do in ((yes, on_yes), (no, on_no)):
            ttk.Button(row, text=label, command=lambda do=do: (t.destroy(), do())).pack(side='left', padx=4)
        t.update_idletasks()
        t.geometry(f'+{(t.winfo_screenwidth() - t.winfo_reqwidth()) // 2}+120')
        t.after(self.STAY * 1000, t.destroy)


def invite_popup(root, who, on_join):
    return Popup(root, f'{who} invites you to link damage meters', 'The room sees your name, pets, zone, damage and the mobs you fight.',
                 'Join', 'No', on_join)


def run_popup(root, zone, who, answer):
    names = [n for n, _ in who]
    names = ' and '.join([', '.join(names[:-1])] * (len(names) > 1) + names[-1:])
    return Popup(root, f'{zone}: same run as {names}?', 'Sync counts everything they fight in there. No leaves their damage out.',
                 'Sync', 'No', lambda: answer(True), lambda: answer(False))


class LinkWindow:
    def __init__(self, root, link):
        self.link = link
        self.top = t = tk.Toplevel(root, bg='#1b1d23')
        t.title('Link players')
        t.resizable(False, False)
        b = ttk.Frame(t, padding=16)
        b.pack()
        ttk.Label(b, text='See the damage of players too far away for your log.\nEverybody who enters the same room code is linked.',
                  justify='left').pack(anchor='w')
        self.entry = ttk.Entry(b, width=58)
        self.entry.pack(fill='x', pady=(12, 4))
        self.entry.bind('<Return>', lambda e: self.join())
        self.hint = ttk.Label(b, text='', foreground='#8a909c', wraplength=430, justify='left')
        self.hint.pack(anchor='w')
        row = ttk.Frame(b)
        row.pack(anchor='w', pady=(12, 0))
        self.go = ttk.Button(row, text='Join', command=self.join)
        self.new = ttk.Button(row, text='New room', command=self.create)
        self.copy = ttk.Button(row, text='Copy group invite', command=self.to_clipboard)
        self.leave = ttk.Button(row, text='Stop', command=self.halt)
        self.sync = ttk.Button(row, text='Sync this run', command=self.sync_run)
        ttk.Button(b, text='Help', command=lambda: open_help('tools.html#link')).pack(side='bottom', anchor='e', pady=(8, 0))
        self.state = ttk.Label(b, text='', justify='left', wraplength=430)
        self.state.pack(anchor='w', pady=(12, 0))
        ttk.Label(b, text='Sent, encrypted: your character\'s name, its pets\' names, the zone, your damage and the mobs you fight. Nothing else. '
                          'The app joins this room again each time it starts, until you click Stop.',
                  foreground='#8a909c', wraplength=430, justify='left').pack(anchor='w', pady=(12, 0))
        if not link.on:
            self.entry.insert(0, load_cfg().get('link', {}).get('code', ''))
        self.shown = None
        self.show()
        self.entry.focus_set()

    def join(self):
        text = self.entry.get()
        found = ROOM.search(text)   # a whole chat line with the code in it is fine too
        if self.link.start(found[0] if found and not text.strip().startswith('https') else text):
            save(code=self.link.code, on=True)
            self.show()
        else:
            self.hint.config(text='That is not a room code. It looks like 0a1b2c3d4e-k7m2p9')

    def create(self):
        code = new_room(self.link.code if self.link.on else self.entry.get())
        if not code:
            self.hint.config(text='Enter your relay\'s code first (10 letters and digits); the app then makes new rooms from it.')
            return
        self.link.start(code)
        save(code=code, on=True)
        self.shown = None
        self.show()
        self.to_clipboard()

    def to_clipboard(self):
        self.top.clipboard_clear()
        self.top.clipboard_append(f'/gsay Link damage meters: {self.link.code}')
        self.hint.config(text='Invite copied. Paste it into the game\'s chat; those with the app get asked to join. '
                              'Or give them the code above.')

    def halt(self):
        save(on=False)
        code = self.link.code
        self.link.halt()
        self.show()
        self.entry.delete(0, 'end')
        self.entry.insert(0, code)

    def _here(self):
        app, room = self.link.app, self.link.room
        with app.lock:
            return room.here(app.parser, app.now()) if room and app.parser and app.parser.run else []

    def sync_run(self):
        """For runs nobody was asked about (no log says it is an instance), or after a wrong No."""
        who = [(h[0], h[1]) for h in self._here() if not h[3]]
        with self.link.app.lock:
            if who and self.link.app.parser.run:
                self.link.answer(self.link.app.parser.run, who, True)
        self.show()

    def show(self):
        """Also called every second by the app."""
        on = self.link.on
        if self.shown != on:
            self.shown = on
            for w in (self.go, self.new, self.copy, self.leave, self.sync):
                w.pack_forget()
            self.entry.config(state='normal')
            if on:
                self.entry.delete(0, 'end')
                self.entry.insert(0, self.link.code)
                self.entry.config(state='disabled')
                self.hint.config(text='')
            else:
                self.hint.config(text='Paste a room code to join it, or click New room to make a fresh one to invite others to.')
            for w in (self.copy, self.new, self.leave) if on else (self.go, self.new):
                w.pack(side='left', padx=(0, 6))
        here = self._here() if on else []
        apart = [h[0] for h in here if not h[3]]
        if bool(apart) != bool(self.sync.winfo_manager()):
            self.sync.pack(side='left', padx=(0, 6)) if apart else self.sync.pack_forget()
        text = '' if not on else self.link.note or (
            'Linked with: ' + ', '.join(sorted(self.link.heard)) if self.link.heard else
            'Connected. Nobody else is in the room yet.')
        if synced := [h[0] for h in here if h[3]]:
            text += '\nSame run, all damage counts: ' + ', '.join(synced)
        if apart:
            text += '\nSame zone, only mobs you fight too: ' + ', '.join(apart)
        self.state.config(text=text)


if __name__ == '__main__':   # self-test
    from eqlog import Parser, merge
    host, secret = read_code(' 0A1b2c3d4e\n')
    assert host == RELAY.format('0a1b2c3d4e') and len(secret) == 32 and read_code(f'https://{host}/') == (host, secret)
    assert read_code('0a1b2c3d4e-raid')[0] == host and read_code('0a1b2c3d4e-raid')[1] != secret and read_code('https://x.example.dev')[0] == 'x.example.dev'
    assert not any(map(read_code, ('', 'hello', '0a1b2c3d4', '0a1b2c3d4e5', '0a1b2c3d4e-', '0a1b2c3d4é', 'http://a.b', 'https://a.b/c?d', '0a1b2c3d4e.evil.com')))
    r = new_room('0a1b2c3d4e-raid')
    assert r != new_room(r) and r[:11] == '0a1b2c3d4e-' and ROOM.fullmatch(r) and read_code(r)[0] == host and not new_room('hello')
    assert read_code(new_room('https://x.example.dev'))[0] == 'x.example.dev'
    assert [invited(f"Galen tells {to}, 'Link damage meters: {r}'") for to in ('the group', 'you', 'the raid')] == [('Galen', r)] * 3
    assert not any(map(invited, (f"You tell your party, '{r}'", f"Galen tells General:1, '{r}'", f"Galen says, '{r}'", "Galen tells the group, 'half-asleep'")))
    k = Link(None)
    for _ in range(2):
        k.check(f"Galen tells the group, '{r}'")
    assert list(k.invites) == [('Galen', r)]
    box = seal(secret, {'a': 1})
    assert unseal(secret, box) == {'a': 1} and box != seal(secret, {'a': 1})
    for bad in (seal(b'x' * 16, {'a': 1}), box[:-8] + 'AAAAAAA=', '', 'é', seal(secret, 'x' * (MAX_REPLY + 5))):
        try:
            unseal(secret, bad)
            raise SystemExit('accepted a bad message')
        except ValueError:
            pass

    def play(me, lines):
        p = Parser(me)
        for s, x in lines:
            p.feed(f'[Mon Dec 28 15:{s // 60:02}:{s % 60:02} 2026] {x}')
        return p
    # Galen is far away: Hero's log has none of it but one hit of Galen and one of Galen's pet Jobab
    hero = play('Hero', [(0, 'You have entered Rat Hill.'), (60, 'You slash a rat for 100 points of damage.'), (61, 'Galen slashes a rat for 5 points of damage.'),
                         (62, 'Jobab slashes a rat for 5 points of damage.'), (80, 'You slash a rat for 100 points of damage.')])
    galen = play('Galen', [(0, 'You have entered Rat Hill.'), (30, 'You slash a rat for 9 points of damage.'), (50, "Jobab told you, 'Attacking a rat Master.'"),
                           (61, 'You slash a rat for 5 points of damage.'), (62, 'Jobab slashes a rat for 5 points of damage.'), (70, 'You slash a rat for 40 points of damage.')])
    other = play('Mira', [(0, 'You have entered Bat Hill.'), (70, 'You slash a bat for 70 points of damage.')])
    room, now, f = Room(), hero.last_t, hero.fight
    for p, age, off in ((galen, 2, 5000), (other, 1, -90)):   # off: that PC's clock is wrong
        late = pack(p, p.last_t + (now - age - p.last_t))
        assert room.take(hero, unseal(secret, seal(secret, late)), age, now) == p.me
    for _ in range(2):   # doing it again changes nothing
        room.apply(hero, now)
    got = {r[0]: r[1] for r in hero.fight_table(f)}
    assert got == {'Hero': 200, 'Galen': 50}, got   # not the 9 from before Hero's fight, nor Mira's in another zone
    assert hero.fight_damage(f) == 250 and hero.fight_damage(merge([f, f])) == 500 and hero.owner('Jobab') == 'Galen'
    assert sum(a[1] for a in hero.fight_abilities(f, 'Galen')) == 50
    assert {r[0]: r[1] for r in hero.fight_table(hero.only_mob([f], 'a rat'))} == {'Hero': 200, 'Galen': 50}
    for junk in ({}, [], None, {'name': 'Hero', 'pets': [], 'fights': []}, {'name': 'x y', 'pets': [], 'fights': []}, {'name': 'Bob', 'pets': [], 'fights': [[1]]},
                 {'name': 'Bob', 'pets': 5, 'fights': []}, {'name': 'Bob', 'pets': [], 'fights': [[1, 'z', 1e999, [[1, 1e999]]]]}):
        assert room.take(hero, junk, 0, now) is None, junk
    assert list(room.steps) == ['Galen', 'Mira']
    for more in ({}, 5, {'run': '', 'hits': [[1, 1, 'nope', 'a rat', [[1, 1]]]], 'dead': [], 'runs': []}, {'run': '', 'hits': [], 'dead': [], 'runs': [['a', 'z', 1, [5]]]}):
        assert room.take(hero, {'name': 'Bob', 'pets': [], 'fights': [], 'more': more}, 0, now) == ('Bob' if not more else None), more
    # an app that does not say which mob: zone and time, as before
    room = Room()
    old = {k: v for k, v in pack(galen, now).items() if k != 'more'}
    assert room.take(hero, old, 0, now) == 'Galen'
    room.apply(hero, now)
    assert f.far == {('Galen', ''): 40}

    def meet(zone, mine, theirs, *people):
        '''Hero and others in one zone: (Hero's parser, room, time, {name: their parser}).'''
        ps = {me: play(me, [(t, x.replace('ME', me)) for t, x in zone] + lines) for me, lines in (('Hero', mine), ('Galen', theirs), *people)}
        room, now = Room(), max(p.last_t for p in ps.values())
        for p in ps.values():
            room.take(ps['Hero'], unseal(secret, message(secret, p, now, None)), 0, now)
        room.apply(ps['Hero'], now)
        return ps['Hero'], room, now, ps
    FEN = [(0, 'You have entered Fen.')]
    RAID = [(0, 'ME has been added to Fen - Group.'), (1, 'You have entered Fen - Group.')]
    mine = [(60, 'You slash a rat for 100 points of damage.'), (70, 'You have slain a rat!'), (72, 'You slash a rat for 1 points of damage.')]
    theirs = [(61, 'You slash a rat for 30 points of damage.'), (62, 'You slash a big bat for 7 points of damage.')]
    # open world: the same mob counts, another one does not, and nobody is asked
    h, room, now, _ = meet(FEN, mine, theirs)
    assert h.fight.far == {('Galen', 'a rat'): 30} and not room.question(h, now) and not room.question(h, now + 30)
    # a rat that died when none did here was another rat; one whose death both logs have is the same
    h, *_ = meet(FEN, mine, theirs + [(63, 'You have slain a big bat!'), (64, 'You have slain a rat!')])
    assert h.fight.far == {('Galen', 'a rat'): 30}   # 6 s apart
    h, *_ = meet(FEN, mine, [(60, 'You slash a rat for 30 points of damage.'), (62, 'You have slain a rat!')])
    assert h.fight.far == {}
    # a raid: asked once, some seconds after the last one came; until then as in the open world
    h, room, now, ps = meet(RAID, mine, theirs, ('Mira', [(63, 'You slash a bat for 9 points of damage.')]))
    assert h.fight.far == {('Galen', 'a rat'): 30} and not room.question(h, now)
    who = room.question(h, now + SETTLE)
    assert [n for n, _ in who] == ['Galen', 'Mira'] and [x[2:] for x in room.here(h, now)] == [(True, False)] * 2
    room.asked |= {i for _, i in who}
    assert not room.question(h, now + SETTLE)
    room.answer(h, h.run, [i for _, i in who], True)
    room.apply(h, now)
    assert h.fight.far == {('Galen', 'a rat'): 30, ('Galen', 'a big bat'): 7, ('Mira', 'a bat'): 9} and h.fight_damage(h.fight) == 147
    assert set(h.enemies(h.fight)) == {'a rat', 'a big bat', 'a bat'} and h.fight_damage(h.only_mob([h.fight], 'a bat')) == 9
    # the others hear of the answer: Galen and Mira are synced with Hero, and with each other, without a question
    for me in ('Galen', 'Mira'):
        r2 = Room()
        for p, rm in ((h, room), *((ps[x], None) for x in ('Galen', 'Mira') if x != me)):
            r2.take(ps[me], pack(p, now, rm), 0, now)
        assert all(x[3] for x in r2.here(ps[me], now)) and len(r2.here(ps[me], now)) == 2 and not r2.question(ps[me], now + 30)
    # No: nothing of theirs counts, not even on a mob of the same name; and it can be taken back
    h, room, now, _ = meet(RAID, mine, theirs)
    i = room.here(h, now)[0][1]
    room.answer(h, h.run, [i], False)
    room.apply(h, now)
    assert h.fight.far == {} and not room.question(h, now + 30)
    room.answer(h, h.run, [i], True)
    room.apply(h, now)
    assert sum(h.fight.far.values()) == 37
    # the same instance number in both logs: synced at once; another number: not
    made = lambda n: [(0, f'Player Galen creating instance Fen {n}.'), (1, 'You have entered Fen.')]
    h, room, now, _ = meet(made(12), mine, theirs)
    assert room.here(h, now)[0][3] and sum(h.fight.far.values()) == 37
    h, room, now, _ = meet([], made(12) + mine, made(13) + theirs)
    assert not room.here(h, now)[0][3]
    assert not room.here(h, now + GONE + 1)

    # the most a message can hold still fits the relay's 8192 bytes
    big = play('Hero', [(s, f'You slash a rat for {s * 7919 % 9999 + 1} points of damage.') for s in range(1, 900)])
    assert len(json.dumps({'id': '0' * 16, 'data': seal(secret, pack(big, big.last_t))})) < 8192
    big = play('Hero', FEN + [(s, f'You slash a rat of kind {s * k % 37} for {s * k * 7919 % 9999 + 1} points of damage.') for s in range(1, 900) for k in (3, 5, 11, 17)])
    assert len(message(secret, big, big.last_t, None)) == len(seal(secret, pack(big, big.last_t))) < MAX_DATA
    MAX_DATA = 3000   # if it did not fit: less time
    assert len(message(secret, big, big.last_t, None)) < 3000
    print('ok')
