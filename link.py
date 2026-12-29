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
from eqlog import STEP
from overlay import load_cfg, save_cfg

EVERY, IDLE = 3, 15      # seconds between two exchanges: while anybody fights / otherwise (the relay's free plan has a daily limit)
BACK = 300               # seconds of damage each message holds, so a lost one does no harm
QUIET = 60               # seconds after a fight before it counts as idle
MAX_REPLY = 200_000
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


def pack(p, now):
    """Your damage of the last BACK seconds, pets included. Times are 'seconds ago': no two clocks need to agree.
    fights: [[id, zone, seconds since its start, [[step, damage], ...]], ...]"""
    fights = []
    for f in recent(p, now):
        first = (now - BACK - f.start) // STEP
        if steps := [[k, n] for k, n in f.mine.items() if k >= first]:
            fights.append([int(f.start), p.visit_zone(f.sess, f.visit), round(now - f.start, 1), steps])
    return {'name': p.me, 'pets': sorted(p.my_pets)[-20:], 'fights': fights[:20]}


class Room:
    """The damage the others in the room reported."""
    def __init__(self):
        self.steps = {}   # name -> {(fight id, step): [when, damage, zone]}

    def take(self, p, msg, age, now):
        """Keep what a message says. Returns its sender's name, or None for junk or yourself."""
        try:
            name, pets, fights = msg['name'], msg['pets'], msg['fights']
            if not NAME.fullmatch(name) or name == p.me:
                return None
            got = {(int(i), int(k)): [now - age - float(ago) + int(k) * STEP, max(0, min(int(n), 10 ** 8)), str(zone)[:80]]
                   for i, zone, ago, steps in fights[:20] for k, n in steps[:BACK]}
            pets = {x for x in pets[:20] if NAME.fullmatch(x)}
        except (TypeError, ValueError, KeyError, OverflowError):
            return None
        mine = self.steps.setdefault(name, {})
        for k, v in got.items():
            if k in mine:
                mine[k][1] = v[1]   # when: as first heard, so it does not wander with the network
            else:
                mine[k] = v
        p.linked_pets.update((x, name) for x in pets if x != p.me)
        return name

    def apply(self, p, now):
        """Credit the recent fights with what the others did in them and your log did not see."""
        for f in recent(p, now):
            zone, far = p.visit_zone(f.sess, f.visit), {}
            seen = {}
            for (s, t, _), e in f.edges.items():
                if p.is_friendly(s) and not p.is_friendly(t):
                    o = p.owner(s) or s
                    seen[o] = seen.get(o, 0) + e[0]
            for name, steps in self.steps.items():
                n = sum(n for when, n, z in steps.values() if (z == zone or 'Unknown zone' in (z, zone)) and f.start - STEP < when <= f.end)
                if n > seen.get(name, 0):
                    far[name] = n - seen.get(name, 0)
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
        self.stop, self.note, self.heard = None, '', {}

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
                    now = app.now()
                    data = seal(secret, pack(p, now))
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


class InvitePopup:
    """Over the game: who invites you, Join or No. Goes away by itself."""
    STAY = 60

    def __init__(self, root, who, on_join):
        self.top = t = tk.Toplevel(root, bg='#e0a84e')
        t.overrideredirect(True)
        t.attributes('-topmost', True)
        b = tk.Frame(t, bg='#1b1d23', padx=16, pady=12)
        b.pack(padx=2, pady=2)
        tk.Label(b, text=f'{who} invites you to link damage meters', bg='#1b1d23', fg='#e0a84e', font=('Segoe UI', 12, 'bold')).pack()
        tk.Label(b, text='The room sees your name, pets, zone and damage.', bg='#1b1d23', fg='#8a909c', font=('Segoe UI', 9)).pack(pady=(2, 8))
        row = tk.Frame(b, bg='#1b1d23')
        row.pack()
        ttk.Button(row, text='Join', command=lambda: (t.destroy(), on_join())).pack(side='left', padx=4)
        ttk.Button(row, text='No', command=t.destroy).pack(side='left', padx=4)
        t.update_idletasks()
        t.geometry(f'+{(t.winfo_screenwidth() - t.winfo_reqwidth()) // 2}+120')
        t.after(self.STAY * 1000, t.destroy)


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
        self.state = ttk.Label(b, text='', justify='left', wraplength=430)
        self.state.pack(anchor='w', pady=(12, 0))
        ttk.Label(b, text='Sent, encrypted: your character\'s name, its pets\' names, the zone, and your damage. Nothing else.',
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

    def show(self):
        """Also called every second by the app."""
        on = self.link.on
        if self.shown != on:
            self.shown = on
            for w in (self.go, self.new, self.copy, self.leave):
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
        self.state.config(text='' if not on else self.link.note or (
            'Linked with: ' + ', '.join(sorted(self.link.heard)) if self.link.heard else
            'Connected. Nobody else is in the room yet.'))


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
    assert {r[0]: r[1] for r in hero.fight_table(hero.only_mob([f], 'a rat'))} == {'Hero': 200, 'Galen': 10}
    for junk in ({}, [], None, {'name': 'Hero', 'pets': [], 'fights': []}, {'name': 'x y', 'pets': [], 'fights': []}, {'name': 'Bob', 'pets': [], 'fights': [[1]]},
                 {'name': 'Bob', 'pets': 5, 'fights': []}, {'name': 'Bob', 'pets': [], 'fights': [[1, 'z', 1e999, [[1, 1e999]]]]}):
        assert room.take(hero, junk, 0, now) is None, junk
    assert list(room.steps) == ['Galen', 'Mira']
    # the most a message can hold still fits the relay's 8192 bytes
    big = play('Hero', [(s, f'You slash a rat for {s * 7919 % 9999 + 1} points of damage.') for s in range(1, 900)])
    assert len(json.dumps({'id': '0' * 16, 'data': seal(secret, pack(big, big.last_t))})) < 8192
    print('ok')
