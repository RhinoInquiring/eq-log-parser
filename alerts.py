"""Alerts: a banner over the game and a sound when a log line you care about shows up."""
import copy
import os
import re
import tkinter as tk
from collections import deque
from tkinter import ttk

from applog import log
from helpdoc import open_help
from overlay import ACCENT, BG, DIM, FG, LINE_DIM, Overlay, clip, load_cfg, save_cfg

try:
    import winsound
except ImportError:      # not Windows: banners only
    winsound = None

MEDIA = os.path.join(os.environ.get('SystemRoot', r'C:\Windows'), 'Media')
SOUNDS = {'No sound': None, 'Ding': 'Windows Ding.wav', 'Notify': 'Windows Notify.wav',
          'Exclamation': 'Windows Exclamation.wav', 'Critical': 'Windows Critical Stop.wav',
          'Message': 'Windows Notify Messaging.wav', 'Calendar': 'Windows Notify Calendar.wav'}
COOLDOWN = 3   # s before the same alert fires again

# key -> (label, on by default, default sound, pattern or None if the app fires it, banner text)
RULES = {
    'spawn': ('A respawn timer runs out', True, 'Calendar', None, None),
    'rare': ('You consider a rare creature', True, 'Notify', r'^(.+?) - a rare creature - ', 'Rare: {0}'),
    'stun': ('You are stunned', True, 'Critical', r'^You are stunned!$', 'STUNNED'),
    'summon': ('A mob summons you', True, 'Exclamation', r'^You have been summoned!$', 'SUMMONED'),
    'tell': ('Someone sends you a tell', True, 'Message',
             r"^(\w+) tells you, '", 'Tell from {0}'),   # pets and merchants write 'told you'
    'resist': ('A mob resists your spell', False, 'No sound', r'^(.+) resisted your (.+)!$', '{1} resisted'),
    'interrupt': ('Your spell is interrupted', False, 'Ding', r'^Your (.+) spell is interrupted\.$', '{0} interrupted'),
    'fade': ('A buff on you fades', False, 'Ding', r'^((?:Your|The) .+ fades(?: away)?)\.$', '{0}'),
}
PATTERNS = {k: re.compile(r[3]) for k, r in RULES.items() if r[3]}


def settings(cfg):
    """Alert settings from the config's 'alerts' section, with defaults filled in."""
    s = copy.deepcopy(cfg)
    rules = s.get('rules', {})
    return {'on': s.get('on', False), 'seconds': s.get('seconds', 3), 'pos': s.get('pos'),
            'rules': {k: {'on': r[1], 'sound': r[2], **rules.get(k, {})} for k, r in RULES.items()},
            'custom': s.get('custom', [])}   # [{'text', 'on', 'sound'}]: any line containing text


class Alerts:
    """Checks log lines (reader thread) and queues what to show; the UI takes it from `queue`."""

    def __init__(self):
        self.queue = deque(maxlen=20)   # (banner text, sound name)
        self._last = {}
        self.reload()

    def reload(self):
        self.s = settings(load_cfg().get('alerts', {}))

    def save(self):
        cfg = load_cfg()
        cfg['alerts'] = self.s
        save_cfg(cfg)

    def check(self, msg, t):
        s = self.s
        if not s['on']:
            return
        for k, pat in PATTERNS.items():
            if s['rules'][k]['on'] and (m := pat.match(msg)):
                self.fire(k, RULES[k][4].format(*m.groups()), s['rules'][k]['sound'], t)
        low = msg.lower()
        for c in s['custom']:
            if c['on'] and c['text'].lower() in low:
                self.fire('custom:' + c['text'], msg, c['sound'], t)

    def spawn(self, mob, t):
        r = self.s['rules']['spawn']
        if self.s['on'] and r['on']:
            self.fire('spawn:' + mob, f'{mob} is due', r['sound'], t)

    def fire(self, key, text, sound, t):
        if t - self._last.get(key, -COOLDOWN) >= COOLDOWN:
            self._last[key] = t
            self.queue.append((text, sound))


def play(name):
    path = SOUNDS.get(name) and os.path.join(MEDIA, SOUNDS[name])
    if winsound and path and os.path.exists(path):
        try:
            winsound.PlaySound(path, winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
        except RuntimeError:
            log.exception('Cannot play %s', path)


class Banner:
    """Text over the game. Hidden = fully transparent and click-through: showing a withdrawn window on Windows takes the
    keyboard away from the game."""
    MAX = 3   # alerts on screen at once

    def __init__(self, root, alerts):
        self.root, self.alerts, self.shown, self.moving = root, alerts, [], False
        self.top = t = tk.Toplevel(root, bg=BG)
        t.overrideredirect(True)
        t.protocol('WM_DELETE_WINDOW', lambda: None)   # Alt+F4 while moving it
        t.attributes('-topmost', True, '-alpha', 0.0)
        self.label = tk.Label(t, bg=BG, fg=ACCENT, font=('Segoe UI', 22, 'bold'), padx=26, pady=8, justify='center',
                              highlightthickness=2, highlightbackground=LINE_DIM)
        self.label.pack()
        self.label.bind('<ButtonPress-1>', lambda e: setattr(self, '_grab', (e.x_root - t.winfo_x(), e.y_root - t.winfo_y())))
        self.label.bind('<B1-Motion>', self._drag)
        t.update_idletasks()
        Overlay.set_click_through(self, True)

    def _drag(self, e):
        if self.moving:
            self.top.geometry(f'+{e.x_root - self._grab[0]}+{e.y_root - self._grab[1]}')

    def place(self):
        """Centre the banner on the saved spot (default: upper middle of the main screen)."""
        t = self.top
        t.update_idletasks()
        x, y = self.alerts.s['pos'] or (t.winfo_screenwidth() // 2, t.winfo_screenheight() // 5)
        t.geometry(f'+{x - t.winfo_reqwidth() // 2}+{y}')

    def show(self, text):
        self.shown = [x for x in self.shown if x != text][-(self.MAX - 1):] + [text]
        self._draw()
        self.root.after(int(self.alerts.s['seconds'] * 1000), lambda: self._expire(text))

    def _expire(self, text):
        if text in self.shown:
            self.shown.remove(text)
        self._draw()

    def _draw(self):
        if self.moving:
            return
        if self.shown:
            self.label.config(text='\n'.join(clip(x, 60, 1) for x in self.shown), fg=ACCENT)
            self.place()
            self.top.attributes('-topmost', True)
        self.top.attributes('-alpha', 0.92 if self.shown else 0.0)

    def move(self, on):
        """on: a sample to drag to a new place; off: remember where it is."""
        if on == self.moving:
            return
        if on:
            self.label.config(text='Drag me, then click Done', fg=FG)
            self.place()
        else:
            t = self.top
            self.alerts.s['pos'] = [t.winfo_x() + t.winfo_width() // 2, t.winfo_y()]
            self.alerts.save()
        self.moving = on
        Overlay.set_click_through(self, not on)
        self.top.attributes('-alpha', 0.92 if on else 0.0)
        if not on:
            self._draw()


class AlertsWindow:
    """Which alerts fire, their sounds, your own texts, and where the banner sits."""

    def __init__(self, root, alerts, banner, on_change):
        self.alerts, self.banner, self.on_change = alerts, banner, on_change
        self.top = t = tk.Toplevel(root)
        t.title('Alerts')
        t.resizable(False, False)
        t.protocol('WM_DELETE_WINDOW', self.close)
        self.body = ttk.Frame(t, padding=14)
        self.body.pack(fill='both', expand=True)
        self.build()

    def close(self):
        self.banner.move(False)
        self.top.destroy()

    def changed(self):
        self.alerts.save()
        self.on_change()

    def _row(self, r, label, item, remove=None):
        b = self.body
        var = tk.BooleanVar(value=item['on'])
        ttk.Checkbutton(b, variable=var, text=label, command=lambda: (item.update(on=var.get()), self.changed())).grid(
            row=r, column=0, sticky='w', pady=2)
        cb = ttk.Combobox(b, values=list(SOUNDS), state='readonly', width=13)
        cb.set(item['sound'] if item['sound'] in SOUNDS else 'No sound')
        cb.bind('<<ComboboxSelected>>', lambda e: (item.update(sound=cb.get()), self.changed(), play(cb.get())))
        cb.grid(row=r, column=1, padx=(14, 6))
        if remove:
            ttk.Button(b, text='Remove', command=remove).grid(row=r, column=2)

    def build(self):
        b, s = self.body, self.alerts.s
        for w in b.winfo_children():
            w.destroy()
        on = tk.BooleanVar(value=s['on'])
        ttk.Checkbutton(b, text='Alerts on', variable=on, command=lambda: (s.update(on=on.get()), self.changed())).grid(
            row=0, column=0, sticky='w')
        ttk.Label(b, text='Sound', style='Status.TLabel').grid(row=0, column=1, sticky='w', padx=(14, 0))
        ttk.Separator(b).grid(row=1, column=0, columnspan=3, sticky='ew', pady=8)
        r = 2
        for k, rule in RULES.items():
            self._row(r, rule[0], s['rules'][k])
            r += 1
        ttk.Separator(b).grid(row=r, column=0, columnspan=3, sticky='ew', pady=8)
        ttk.Label(b, text='Your own: any log line that contains…', style='Status.TLabel').grid(
            row=r + 1, column=0, columnspan=3, sticky='w')
        r += 2
        for c in s['custom']:
            self._row(r, clip(c['text'], 44, 1), c, lambda c=c: (s['custom'].remove(c), self.changed(), self.build()))
            r += 1
        entry = ttk.Entry(b, width=36)
        entry.grid(row=r, column=0, columnspan=2, sticky='ew', pady=(4, 0))

        def add(e=None):
            text = entry.get().strip()
            if text and text.lower() not in [c['text'].lower() for c in s['custom']]:
                s['custom'].append({'text': text, 'on': True, 'sound': 'Ding'})
                self.changed()
                self.build()
        entry.bind('<Return>', add)
        ttk.Button(b, text='Add', command=add).grid(row=r, column=2, padx=(6, 0), pady=(4, 0))
        ttk.Separator(b).grid(row=r + 1, column=0, columnspan=3, sticky='ew', pady=10)
        foot = ttk.Frame(b)
        foot.grid(row=r + 2, column=0, columnspan=3, sticky='ew')
        mv = ttk.Button(foot, text='Done' if self.banner.moving else 'Move the banner')
        mv.config(command=lambda: (self.banner.move(not self.banner.moving),
                                   mv.config(text='Done' if self.banner.moving else 'Move the banner')))
        mv.pack(side='left')
        ttk.Button(foot, text='Test', command=lambda: (self.banner.show('Test alert'), play('Notify'))).pack(
            side='left', padx=6)
        ttk.Button(foot, text='Close', command=self.close).pack(side='right')
        ttk.Button(foot, text='Help', command=lambda: open_help('overlays.html#alerts')).pack(side='right', padx=6)


if __name__ == '__main__':
    a = Alerts.__new__(Alerts)
    a.queue, a._last = deque(), {}
    a.s = settings({'on': True, 'rules': {k: {'on': True} for k in RULES},
                    'custom': [{'text': 'Engulfed', 'on': True, 'sound': 'Ding'}]})
    def got(msg, t):
        a.queue.clear()
        a.check(msg, t)
        return [x for x, _ in a.queue]
    assert got('You are stunned!', 0) == ['STUNNED'] and got('You are stunned!', 1) == []   # cooldown
    assert got('You are stunned!', 5) == ['STUNNED'] and got('You are no longer stunned.', 9) == []
    assert got('Froggy - a rare creature - scowls at you, ready to attack -- hard (Lvl: 57)', 0) == ['Rare: Froggy']
    assert got("Hero tells you, 'inc'", 0) == ['Tell from Hero']
    assert got("Rex told you, 'Attacking a gnoll Master.'", 10) == []
    assert got("Hero tells the group, 'inc'", 20) == [] and got("You told Hero, 'ok'", 20) == []
    assert got('a gnoll resisted your Puma Maw V!', 0) == ['Puma Maw V resisted']
    assert got('Your Earthquake spell is interrupted.', 0) == ['Earthquake interrupted']
    assert got("Hero's Earthquake spell is interrupted.", 9) == []
    assert got('Your magic resistance fades.', 0) == ['Your magic resistance fades']
    assert got('A gnoll is ENGULFED in flames.', 0) == ['A gnoll is ENGULFED in flames.']
    a.spawn('Froggy', 0)
    assert a.queue[-1][0] == 'Froggy is due'
    a.s['on'] = False
    assert got('You are stunned!', 99) == []
    assert settings({})['on'] is False and settings({})['rules']['stun'] == {'on': True, 'sound': 'Critical'}
    print('ok')
