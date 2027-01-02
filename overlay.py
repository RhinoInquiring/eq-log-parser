"""Always-on-top DPS meter overlay. Sits over EQ when the game runs windowed or borderless-windowed."""
import ctypes
import json
import os
import logging
import tkinter as tk
from tkinter import ttk

from helpdoc import open_help

log = logging.getLogger('eqparser.overlay')

CFG = os.path.join(os.path.expanduser('~'), '.eq-log-parser.json')
BG, HEAD_BG, ROW_BG, CARD, FG, DIM, ACCENT = '#111317', '#1e2128', '#1a1c21', '#1c1f26', '#ffffff', '#8a909c', '#e0a84e'
BAR_COLORS = ('#3f68a8', '#a8473a', '#3f8f52', '#8a5fa8', '#3f9494', '#a85f88', '#6f7f3a', '#a8703a')
ME_COLOR, HEAL, HEAL_DIM, XP_COLOR, PROC, DEF = '#b07d24', '#4fbf6a', '#25502f', '#7fb2ff', '#c77dff', '#5fd0c8'
LINE_DIM = '#2c3038'
DEF_CELLS = (('miss', 'MISS'), ('parry', 'PARRY'), ('block', 'BLOCK'), ('riposte', 'RIPOSTE'), ('dodge', 'DODGE'))
F = 'Segoe UI'
FONT, BOLD, SMALL, TINY, BIG = (F, 9), (F, 9, 'bold'), (F, 8), (F, 7, 'bold'), (F, 13, 'bold')
HEAD, ROW, LINE, GRIP, PAD = 22, 20, 18, 12, 6

# info sections under the bars: key -> menu label (drawn in this order)
LINES = {
    'skills': 'Your damage by skill',
    'top_mob': 'Top hit on current mob',
    'top_fight': 'Top hit this fight',
    'top_session': 'Top hit this session',
    'heal': 'Healing done',
    'defense': 'Mob misses + your parry / block / riposte / dodge',
    'procs': 'Your proc rates (fight)',
    'xp': 'Experience',
}
TOP_KEYS = {'top_mob': 'MOB', 'top_fight': 'FIGHT', 'top_session': 'SESSION'}
DEFAULT_SHOW = dict.fromkeys(LINES, True)
# sections the user can reorder (default order); the cell sections can be laid out across or down
SECTIONS = {
    'bars': 'Damage / healing bars',
    'skills': 'Your damage by skill',
    'top': 'Top hits',
    'heal': 'Healing done',
    'defense': 'Defense',
    'procs': 'Proc rates',
    'xp': 'Experience',
}
CELL_SECTIONS = ('top', 'defense', 'xp')


def settings(cfg):
    """Overlay settings from its config section, with defaults filled in."""
    order = [k for k in cfg.get('order', ()) if k in SECTIONS]
    if order and 'skills' not in order:   # order saved before this section existed: put it under the bars
        order.insert(order.index('bars') + 1 if 'bars' in order else 0, 'skills')
    return {
        'alpha': cfg.get('alpha', 0.85),
        'bars': cfg.get('bars', 'damage'),             # 'damage' | 'healing' | 'off'
        'style': cfg.get('style', 'cards'),            # 'cards' | 'compact'
        'auto': cfg.get('auto', True),                 # fit height to content
        'max_bars': cfg.get('max_bars', 5),
        'max_skills': cfg.get('max_skills', 5),
        'max_procs': cfg.get('max_procs', 4),
        'show': {**DEFAULT_SHOW, **cfg.get('show', {})},
        'order': order + [k for k in SECTIONS if k not in order],
        'layout': cfg.get('layout', 'vertical'),       # 'vertical' (stacked) | 'horizontal' (side by side)
        'dirs': {**dict.fromkeys(CELL_SECTIONS, 'across'), **cfg.get('dirs', {})},   # 'across' | 'down'
    }


def assign_colors(colors, names):
    """Give each of names a bar colour in colors {name: colour}. A name keeps its colour; a new one, or one that
    clashes with a name before it, takes a free colour. Past len(BAR_COLORS) names, colours repeat."""
    used = set()
    kept = {colors[n] for n in names if n in colors}
    for i, n in enumerate(names):
        if n not in colors or colors[n] in used:
            free = [c for c in BAR_COLORS if c not in used and c not in kept]
            if free or n not in colors:
                colors[n] = free[0] if free else BAR_COLORS[i % len(BAR_COLORS)]
        used.add(colors[n])
    return colors


def short(n):
    return f'{n / 1e6:.2f}M' if n >= 1e6 else f'{n / 1e3:.1f}k' if n >= 1e4 else f'{n:,.0f}'


def clip(text, px, char_px=6):
    n = max(3, int(px // char_px))
    return text if len(text) <= n else text[:n - 1] + '…'


def load_cfg():
    for path in (CFG, CFG + '.bak'):
        try:
            with open(path, encoding='utf-8-sig') as fh:   # -sig: tolerate a BOM from hand edits
                return json.load(fh)
        except FileNotFoundError:
            pass
        except (OSError, ValueError):
            log.exception('Settings file %s is unreadable', path)
    return {}


def save_cfg(cfg):
    for path in (CFG + '.bak', CFG):   # one after the other, so a crash while writing leaves the other whole: a lost sharing key or secret would count visits twice
        try:
            with open(path, 'w', encoding='utf-8') as fh:
                json.dump(cfg, fh, indent=1)
                fh.flush()
                os.fsync(fh.fileno())
        except OSError:
            log.exception('Cannot save settings to %s', path)


class Overlay:
    """Borderless meter: drag to move, drag the bottom-right corner to resize, right-click for options."""
    KEY = 'overlay'   # settings section in the config file

    def __init__(self, root, me, on_close):
        self.me, self.on_close, self.data = me, on_close, None
        self.icon = lambda ability: ''          # set by the app: ability name -> PhotoImage or ''
        self.on_customize = None                # set by the app: opens the Customize overlay window
        self.skill_colors = {}                  # ability -> bar colour, kept while the ranking changes
        cfg = load_cfg().get(self.KEY, {})
        self.cfg = cfg
        self._load(cfg)
        self.top = t = tk.Toplevel(root)
        t.overrideredirect(True)
        t.protocol('WM_DELETE_WINDOW', lambda: self.close())   # Alt+F4
        t.attributes('-topmost', True)
        t.attributes('-alpha', self.alpha)
        geo = cfg.get('geometry', '340x300+80+80')
        if int(geo.split('x')[0]) < 220:   # repair a too-narrow saved size
            geo = '340' + geo[geo.index('x'):]
        t.geometry(geo)
        self.c = tk.Canvas(t, bg=BG, highlightthickness=0)
        self.c.pack(fill='both', expand=True)
        self.c.bind('<ButtonPress-1>', self._press)
        self.c.bind('<B1-Motion>', self._drag)
        self.c.bind('<ButtonRelease-1>', lambda e: self.save())
        self.c.bind('<Configure>', lambda e: self.redraw())
        self.c.bind('<Button-3>', self._menu)
        self.click_through = False

    def _load(self, cfg):
        for k, v in settings(cfg).items():
            setattr(self, k, v)

    def reload(self):
        """Re-read settings the Customize window changed."""
        self.cfg = load_cfg().get(self.KEY, {})
        self._load(self.cfg)
        self.top.attributes('-alpha', self.alpha)
        self.redraw()

    def close(self):
        self.save()
        self.top.destroy()
        self.on_close()

    def save(self):
        cfg = load_cfg()
        cfg[self.KEY] = {'geometry': self.top.geometry(), 'alpha': self.alpha, **self._state()}
        save_cfg(cfg)

    def _state(self):
        return {'bars': self.bars, 'style': self.style, 'auto': self.auto, 'max_bars': self.max_bars,
                'max_skills': self.max_skills, 'max_procs': self.max_procs, 'show': self.show,
                'order': self.order, 'layout': self.layout, 'dirs': self.dirs}

    def update(self, data):
        """data = {'head': str, 'dur': seconds, 'rows': fight_table rows, 'info': {...}} or None.
        info: skills -> [(your ability, damage)], most first; top_mob/top_fight/top_session -> (amount, source, ability) | None;
              heal -> (yours, group, hps); defense -> Parser.avoidance() at you; procs -> [(ability, pct)]; xp -> (fight, session, per_hour|None)."""
        self.data = data
        self.top.attributes('-topmost', True)   # the game can push us down; reassert
        self.redraw()

    def set_click_through(self, on):
        """Let mouse clicks pass through to the game. Undo from the main window."""
        self.click_through = on
        try:
            self.top.update_idletasks()
            hwnd = int(self.top.wm_frame(), 16)
            u32 = ctypes.windll.user32
            GWL_EXSTYLE, WS_EX_LAYERED, WS_EX_TRANSPARENT = -20, 0x80000, 0x20
            style = u32.GetWindowLongW(hwnd, GWL_EXSTYLE) | WS_EX_LAYERED
            u32.SetWindowLongW(hwnd, GWL_EXSTYLE, style | WS_EX_TRANSPARENT if on else style & ~WS_EX_TRANSPARENT)
            log.info('Overlay click-through %s', 'on' if on else 'off')
        except Exception:
            log.exception('Could not change overlay click-through')

    def _set(self, **kw):
        for k, v in kw.items():
            setattr(self, k, v)
        self.top.attributes('-alpha', self.alpha)
        self.save()
        self.redraw()

    def _toggle(self, key):
        self.show[key] = not self.show[key]
        self.save()
        self.redraw()

    def _press(self, e):
        t = self.top
        self._start = (e.x_root, e.y_root, t.winfo_x(), t.winfo_y(), t.winfo_width(), t.winfo_height())
        self._resize = e.x >= t.winfo_width() - GRIP * 1.5 and e.y >= t.winfo_height() - GRIP * 1.5

    def _drag(self, e):
        x0, y0, x, y, w, h = self._start
        dx, dy = e.x_root - x0, e.y_root - y0
        if self._resize:
            self.top.geometry(f'{max(220, w + dx)}x{h if self.auto else max(HEAD + LINE, h + dy)}')
        else:
            self.top.geometry(f'+{x + dx}+{y + dy}')

    def _menu(self, e):
        m = tk.Menu(self.top, tearoff=0)

        def radio(label, attr, options):
            sub = tk.Menu(m, tearoff=0)
            for value, text in options:
                sub.add_command(label=text + ('  ✓' if getattr(self, attr) == value else ''),
                                command=lambda value=value: self._set(**{attr: value}))
            m.add_cascade(label=label, menu=sub)

        radio('Style', 'style', [('cards', 'Cards'), ('compact', 'Compact text')])
        radio('Bars', 'bars', [('damage', 'Damage'), ('healing', 'Healing'), ('off', 'Off')])
        radio('Bars shown', 'max_bars', [(3, '3'), (5, '5'), (8, '8'), (99, 'All')])
        radio('Skills shown', 'max_skills', [(3, '3'), (5, '5'), (8, '8'), (99, 'All')])
        radio('Procs shown', 'max_procs', [(3, '3'), (4, '4'), (6, '6'), (99, 'All')])
        radio('Layout', 'layout', [('vertical', 'Vertical (stacked)'), ('horizontal', 'Horizontal (side by side)')])
        radio('Height', 'auto', [(True, 'Fit to content'), (False, 'Manual (drag corner)')])
        if self.on_customize:
            m.add_command(label='Customize…', command=self.on_customize)
        m.add_separator()
        for key, label in LINES.items():
            m.add_command(label=('✓  ' if self.show[key] else '     ') + label,
                          command=lambda key=key: self._toggle(key))
        m.add_separator()
        radio('Opacity', 'alpha', [(a, f'{a:.0%}') for a in (1.0, 0.85, 0.7, 0.55, 0.4)])
        m.add_command(label='Click-through (undo in main window)', command=lambda: self.set_click_through(True))
        m.add_command(label='Help', command=lambda: open_help('overlays.html#dps'))
        m.add_command(label='Close overlay', command=self.close)
        m.tk_popup(e.x_root, e.y_root)

    # ---- drawing ----
    def redraw(self):
        c = self.c
        w, h = c.winfo_width(), c.winfo_height()
        if w < 100:   # not laid out yet (reports 1 px); resizing now would shrink the window to a sliver
            return
        c.delete('all')
        c.create_rectangle(0, 0, w, HEAD, fill=HEAD_BG, outline='')
        d = self.data
        if not d:
            c.create_text(PAD, HEAD / 2, anchor='w', text='DPS — waiting for a fight', fill=DIM, font=BOLD)
            y = HEAD
        else:
            heal_mode = self.bars == 'healing'
            rows = [r for r in d['rows'] if (r[4] if heal_mode else r[1]) > 0]
            if heal_mode:
                rows.sort(key=lambda r: -r[4])
            total = sum(r[4] if heal_mode else r[1] for r in rows) / max(1, d['dur'])
            c.create_text(PAD, HEAD / 2, anchor='w', text=d['head'], fill=ACCENT, font=BOLD)
            r = c.create_text(w - PAD, HEAD / 2, anchor='e', fill=DIM, font=BOLD,
                              text=f'{short(total)} {"hps" if heal_mode else "dps"}')
            c.tag_lower(c.create_rectangle(c.bbox(r)[0] - 8, 0, w, HEAD, fill=HEAD_BG, outline=''), r)
            ctx = (rows, heal_mode, d['dur'], d['info'])
            keys = [k for k in self.order if self._has(k, ctx)]
            y = self._layout(keys, ctx, w, h)
        if self.auto and abs(h - (y + 4)) > 1:
            self.top.geometry(f'{w}x{y + 4}')   # triggers <Configure> -> redraw at the new size
            return
        for k in (4, 8, 12):   # resize grip
            c.create_line(w - k, h - 1, w - 1, h - k, fill=DIM)

    def _has(self, k, ctx):
        """Is section k switched on and does it have something to show?"""
        rows, _, _, info = ctx
        s = self.show
        if k == 'bars':
            return self.bars != 'off' and bool(rows)
        if k == 'skills':
            return s['skills'] and bool(info['skills'])
        if k == 'top':
            return any(s[t] and info[t] for t in TOP_KEYS)
        if k == 'heal':
            return s['heal'] and bool(info['heal'][1])
        if k == 'defense':
            dfn = info.get('defense')
            return s['defense'] and bool(dfn and dfn['swings'])
        if k == 'procs':
            return s['procs'] and bool(info['procs'])
        return s['xp']

    def _new_items(self, last):
        return [i for i in self.c.find_all() if i > last]   # canvas ids only grow

    def _layout(self, keys, ctx, w, h):
        """Draw the sections in order: stacked (vertical) or side by side in columns (horizontal)."""
        c = self.c
        if self.layout == 'horizontal' and len(keys) > 1:
            cw, bottom = w / len(keys), HEAD
            for i, k in enumerate(keys):
                last = max(c.find_all(), default=0)
                y = self._section(k, ctx, HEAD, cw - 4, None if self.auto else h - HEAD)
                for item in self._new_items(last):
                    c.move(item, i * cw + 2, 0)
                bottom = max(bottom, y)
            return bottom
        room = None
        if not self.auto and 'bars' in keys:   # bars take whatever height the other sections leave
            room = h - HEAD - sum(self._measure(k, ctx, w) for k in keys if k != 'bars')
        y = HEAD
        for k in keys:
            y = self._section(k, ctx, y, w, room)
        return y

    def _measure(self, k, ctx, w):
        """Height section k needs; draws off-screen and measures (keeps one layout path)."""
        last, y0 = max(self.c.find_all(), default=0), 10000
        y1 = self._section(k, ctx, y0, w, None)
        for item in self._new_items(last):
            self.c.delete(item)
        return y1 - y0

    def _section(self, k, ctx, y, w, room):
        rows, heal_mode, dur, info = ctx
        if k == 'bars':
            return self._bars(rows, heal_mode, dur, w, room, y)
        if k == 'skills':
            info = {**info, 'dur': dur}   # for each skill's dps
        if self.style == 'compact':
            return self._lines(self._compact(k, info), y, w)
        return getattr(self, '_card_' + k)(info, y + 4, w)

    def _bars(self, rows, heal_mode, dur, w, room, y0=HEAD):
        c, y = self.c, y0 + 1
        best = (rows[0][4] if heal_mode else rows[0][1]) if rows else 1
        for i, (name, dmg, dps, pct, heal, _) in enumerate(rows[:self.max_bars]):
            if room is not None and y + ROW > y0 + room:
                break
            val = heal if heal_mode else dmg
            color = HEAL_DIM if heal_mode else ME_COLOR if name == self.me else BAR_COLORS[i % len(BAR_COLORS)]
            c.create_rectangle(0, y, w, y + ROW, fill=ROW_BG, outline='')
            c.create_rectangle(0, y, max(2, w * val / best), y + ROW, fill=color, outline='')
            rate = heal / max(1, dur) if heal_mode else dps
            right = f'{short(val)}  ({short(rate)})' if heal_mode else f'{short(val)}  ({short(rate)}, {pct:.0f}%)'
            r = c.create_text(w - 5, y + ROW / 2, anchor='e', fill=FG, font=FONT, text=right)
            c.create_text(5, y + ROW / 2, anchor='w', text=clip(f'{i + 1}. {name}', c.bbox(r)[0] - 12), fill=FG, font=FONT)
            y += ROW + 1
        return y

    def _label(self, y, text):
        self.c.create_text(PAD + 2, y + 8, anchor='w', text=text, fill=DIM, font=TINY)
        return y + 15

    def _cells(self, key, cells, y, w):
        """cells = [(label, value, sub, image|None, color)]: one row of cards ('across') or a list ('down')."""
        c = self.c
        if self.dirs.get(key) == 'down':
            for lab, val, sub, img, color in cells:
                c.create_rectangle(PAD / 2 + 2, y, w - PAD / 2 - 2, y + 20, fill=CARD, outline='')
                c.create_text(PAD + 4, y + 10, anchor='w', text=lab, fill=DIM, font=TINY)
                x = c.bbox(c.create_text(w - PAD - 5, y + 10, anchor='e', text=val, fill=color, font=BOLD))[0] - 4
                if img:
                    c.create_image(x, y + 10, anchor='e', image=img)
                    x -= 22
                if sub:
                    c.create_text(PAD + 62, y + 10, anchor='w', text=clip(sub, x - PAD - 66, 5), fill=DIM, font=SMALL)
                y += 22
            return y + 4
        tall = 46 if any(cell[2] for cell in cells) else 38
        cw = (w - PAD) / len(cells)
        for j, (lab, val, sub, img, color) in enumerate(cells):
            x = PAD / 2 + j * cw
            c.create_rectangle(x + 2, y, x + cw - 2, y + tall, fill=CARD, outline='')
            c.create_text(x + 9, y + 9, anchor='w', text=lab, fill=DIM, font=TINY)
            tx = x + 9
            if img:
                c.create_image(tx, y + 25, anchor='w', image=img)
                tx += 22
            c.create_text(tx, y + 25, anchor='w', text=val, fill=color,
                          font=BIG if x + cw - tx >= 50 else BOLD)   # "100%" in BIG needs ~47 px
            if sub:
                c.create_text(x + 9, y + 39, anchor='w', text=clip(sub, cw - 14, 5), fill=DIM, font=SMALL)
        return y + tall + 6

    def _skills(self, info):
        """[(ability, damage, 'damage  (dps, % of yours)')], as many as the 'show' setting allows."""
        total = sum(n for _, n in info['skills'])
        return [(ab, n, f'{short(n)}  ({short(n / max(1, info["dur"]))}, {100 * n / total:.0f}%)')
                for ab, n in info['skills'][:self.max_skills]]

    def _card_skills(self, info, y, w):
        c = self.c
        y = self._label(y, 'YOUR SKILLS  ·  FIGHT')
        skills = self._skills(info)
        colors = assign_colors(self.skill_colors, [ab for ab, *_ in skills])
        x0, x1 = PAD / 2 + 2, w - PAD / 2 - 2
        for ab, n, right in skills:
            c.create_rectangle(x0, y, x1, y + ROW, fill=CARD, outline='')
            c.create_rectangle(x0, y, x0 + max(2, (x1 - x0) * n / skills[0][1]), y + ROW, fill=colors[ab], outline='')
            tx, img = PAD + 4, self.icon(ab)
            if img:
                c.create_image(tx, y + ROW / 2, anchor='w', image=img)
                tx += 22
            r = c.create_text(w - PAD - 5, y + ROW / 2, anchor='e', text=right, fill=FG, font=FONT)
            c.create_text(tx, y + ROW / 2, anchor='w', text=clip(ab, c.bbox(r)[0] - tx - 6), fill=FG, font=FONT)
            y += ROW + 1
        return y + 5

    def _card_top(self, info, y, w):
        cells = []
        for k in TOP_KEYS:
            if not self.show[k]:
                continue
            hit = info[k]
            if not hit:
                cells.append((TOP_KEYS[k], '—', '', None, DIM))
                continue
            amt, src, ab = hit
            cells.append((TOP_KEYS[k], f'{amt:,}', ab if src == self.me else f'{src} · {ab}',
                          self.icon(ab) or None, ACCENT))
        return self._cells('top', cells, self._label(y, 'TOP HIT'), w)

    def _card_heal(self, info, y, w):
        c = self.c
        mine, group, hps = info['heal']
        y = self._label(y, 'HEALING')
        c.create_rectangle(PAD / 2 + 2, y, w - PAD / 2 - 2, y + 36, fill=CARD, outline='')
        r = c.create_text(w - PAD - 5, y + 12, anchor='e', text=f'{short(hps)} hps', fill=HEAL, font=BOLD)
        c.create_text(PAD + 5, y + 12, anchor='w', fill=FG, font=FONT,
                      text=clip(f'you {short(mine)}' + (f' ({info["over"]:.0f}% over)' if info.get('over') else '') + f'   ·   group {short(group)}', c.bbox(r)[0] - PAD - 12))
        x0, x1 = PAD + 5, w - PAD - 5
        c.create_rectangle(x0, y + 25, x1, y + 30, fill=HEAL_DIM, outline='')
        c.create_rectangle(x0, y + 25, x0 + (x1 - x0) * mine / group, y + 30, fill=HEAL, outline='')
        return y + 42

    def _card_defense(self, info, y, w):
        dfn = info['defense']
        n = dfn['swings']
        cells = [(lab, f'{100 * dfn[k] / n:.0f}%', f'{dfn[k]:,}', None, DEF) for k, lab in DEF_CELLS]
        return self._cells('defense', cells, self._label(y, f'DEFENSE  ·  {n:,} SWINGS AT YOU'), w)

    def _card_procs(self, info, y, w):
        c = self.c
        y = self._label(y, 'PROCS  ·  FIGHT')
        procs = info['procs'][:self.max_procs]
        best = max(p for _, p in procs) or 1
        for ab, pct in procs:
            c.create_rectangle(PAD / 2 + 2, y, w - PAD / 2 - 2, y + 20, fill=CARD, outline='')
            tx, img = PAD + 4, self.icon(ab)
            if img:
                c.create_image(tx, y + 10, anchor='w', image=img)
                tx += 22
            bx0, bx1 = w * 0.58, w - PAD - 48
            c.create_text(tx, y + 10, anchor='w', text=clip(ab, bx0 - tx - 6), fill=FG, font=FONT)
            c.create_rectangle(bx0, y + 7, bx1, y + 13, fill=ROW_BG, outline='')
            c.create_rectangle(bx0, y + 7, bx0 + (bx1 - bx0) * pct / best, y + 13, fill=PROC, outline='')
            c.create_text(w - PAD - 5, y + 10, anchor='e', text=f'{pct:.1f}%', fill=PROC, font=BOLD)
            y += 22
        return y + 4

    def _card_xp(self, info, y, w):
        if info.get('aa'):   # at the level cap: no XP % in the log
            points, rate, unspent = info['aa']
            cells = [('SESSION', f'{points:,}', '', None, XP_COLOR), ('PER HOUR', '—' if rate is None else f'{rate:.1f}', '', None, XP_COLOR),
                     ('UNSPENT', '—' if unspent is None else f'{unspent:,}', '', None, XP_COLOR)]
            return self._cells('xp', cells, self._label(y, 'AA POINTS'), w)
        fight, session, rate = info['xp']
        cells = [('FIGHT', f'+{fight:.2f}%', '', None, XP_COLOR), ('SESSION', f'{session:.1f}%', '', None, XP_COLOR),
                 ('PER HOUR', f'{rate:.1f}%' if rate is not None else '—', '', None, XP_COLOR)]
        return self._cells('xp', cells, self._label(y, 'EXPERIENCE'), w)

    def _compact(self, k, info):
        """Section k as (label, text) lines for the Compact text style."""
        if k == 'skills':
            return [(ab, right) for ab, _, right in self._skills(info)]
        if k == 'top':
            return [(lab, f'{info[t][0]:,}  {info[t][1]} · {info[t][2]}')
                    for t, lab in (('top_mob', 'Top hit (mob)'), ('top_fight', 'Top hit (fight)'),
                                   ('top_session', 'Top hit (session)')) if self.show[t] and info[t]]
        if k == 'heal':
            mine, group, hps = info['heal']
            return [('Healing', f'you {short(mine)}' + (f' ({info["over"]:.0f}% over)' if info.get('over') else '') + f'  ·  group {short(group)}  ·  {hps:,.0f} hps')]
        if k == 'defense':
            dfn = info['defense']
            return [('Defense', '  ·  '.join(f'{lab.lower()} {100 * dfn[k] / dfn["swings"]:.0f}%'
                                             for k, lab in DEF_CELLS) + f'  ({dfn["swings"]:,} swings)')]
        if k == 'procs':
            return [('Procs', '  ·  '.join(f'{a} {p:.1f}%' for a, p in info['procs'][:self.max_procs]))]
        if info.get('aa'):
            points, rate, unspent = info['aa']
            return [('AA', f'{points:,} session' + ('' if rate is None else f'  ·  {rate:.1f}/hr')
                     + ('' if unspent is None else f'  ·  {unspent:,} unspent'))]
        fight, session, rate = info['xp']
        return [('XP', f'+{fight:.2f}% fight  ·  {session:.1f}% session'
                 + (f'  ·  {rate:.1f}%/hr' if rate is not None else ''))]

    def _lines(self, lines, y, w):
        c = self.c
        if not lines:
            return y
        c.create_rectangle(0, y + 2, w, y + 4 + len(lines) * LINE, fill=HEAD_BG, outline='')
        y += 3
        for label, text in lines:
            x = c.bbox(c.create_text(PAD, y + LINE / 2, anchor='w', text=label, fill=DIM, font=BOLD))[2] + 6
            c.create_text(x, y + LINE / 2, anchor='w', text=clip(text, w - x - PAD), fill=FG, font=FONT)
            y += LINE
        return y + 2


class CustomizeWindow:
    """Main-app window for the DPS overlay: which sections show, their order, the layout, and cells across or down.
    Writes the overlay's config section; on_change() lets an open overlay re-read it."""
    DIRS = [('across', 'Across'), ('down', 'Down (list)')]

    def __init__(self, root, on_change):
        self.on_change = on_change
        self.top = t = tk.Toplevel(root)
        t.title('Customize overlay')
        t.resizable(False, False)
        self.body = ttk.Frame(t, padding=14)
        self.body.pack(fill='both', expand=True)
        self.build()

    def put(self, **kw):
        cfg = load_cfg()
        cfg.setdefault(Overlay.KEY, {}).update(kw)
        save_cfg(cfg)
        self.on_change()
        self.top.after_idle(self.build)   # rebuild after the widget's own callback returns

    def build(self):
        for wdg in self.body.winfo_children():
            wdg.destroy()
        s = settings(load_cfg().get(Overlay.KEY, {}))
        b = self.body

        def combo(parent, current, options, setter):
            labels, values = [t for _, t in options], [v for v, _ in options]
            cb = ttk.Combobox(parent, values=labels, state='readonly', width=max(map(len, labels)) + 2)
            cb.set(labels[values.index(current)] if current in values else labels[0])
            cb.bind('<<ComboboxSelected>>', lambda e: setter(values[cb.current()]))
            return cb

        general = [('Style', 'style', [('cards', 'Cards'), ('compact', 'Compact text')]),
                   ('Layout', 'layout', [('vertical', 'Vertical (stacked)'), ('horizontal', 'Horizontal (side by side)')]),
                   ('Height', 'auto', [(True, 'Fit to content'), (False, 'Manual (drag corner)')])]
        for r, (label, key, options) in enumerate(general):
            ttk.Label(b, text=label).grid(row=r, column=0, sticky='w', pady=3)
            combo(b, s[key], options, lambda v, key=key: self.put(**{key: v})).grid(
                row=r, column=1, columnspan=3, sticky='w', pady=3)

        r = len(general)
        ttk.Separator(b).grid(row=r, column=0, columnspan=5, sticky='ew', pady=10)
        for col, text in enumerate(('Show', 'Section', 'Order', '', 'Options')):
            ttk.Label(b, text=text, style='Status.TLabel').grid(row=r + 1, column=col, sticky='w', padx=(0, 10))
        order, show = s['order'], s['show']
        for i, k in enumerate(order):
            r += 1
            row = r + 1
            if k == 'bars':
                on = s['bars'] != 'off'
                toggle = lambda v: self.put(bars='damage' if v else 'off')
            elif k == 'top':
                on = any(show[t] for t in TOP_KEYS)
                toggle = lambda v: self.put(show={**show, **dict.fromkeys(TOP_KEYS, v)})
            else:
                on = show[k]
                toggle = lambda v, k=k: self.put(show={**show, k: v})
            var = tk.BooleanVar(value=on)
            ttk.Checkbutton(b, variable=var, command=lambda var=var, toggle=toggle: toggle(var.get())).grid(
                row=row, column=0, sticky='w')
            ttk.Label(b, text=SECTIONS[k]).grid(row=row, column=1, sticky='w', padx=(0, 10), pady=2)

            def move(i, d):
                o = list(order)
                o[i], o[i + d] = o[i + d], o[i]
                self.put(order=o)
            up = ttk.Button(b, text='▲', width=3, command=lambda i=i: move(i, -1))
            down = ttk.Button(b, text='▼', width=3, command=lambda i=i: move(i, 1))
            up.grid(row=row, column=2, sticky='w')
            down.grid(row=row, column=3, sticky='w', padx=(2, 10))
            if i == 0:
                up.state(['disabled'])
            if i == len(order) - 1:
                down.state(['disabled'])

            opts = ttk.Frame(b)
            opts.grid(row=row, column=4, sticky='w')
            if k == 'bars':
                combo(opts, s['bars'], [('damage', 'Damage'), ('healing', 'Healing')],
                      lambda v: self.put(bars=v)).pack(side='left')
                ttk.Label(opts, text='  show').pack(side='left')
                combo(opts, s['max_bars'], [(3, '3'), (5, '5'), (8, '8'), (99, 'All')],
                      lambda v: self.put(max_bars=v)).pack(side='left', padx=(4, 0))
            if k == 'skills':
                ttk.Label(opts, text='show').pack(side='left')
                combo(opts, s['max_skills'], [(3, '3'), (5, '5'), (8, '8'), (99, 'All')],
                      lambda v: self.put(max_skills=v)).pack(side='left', padx=(4, 0))
            if k == 'procs':
                ttk.Label(opts, text='show').pack(side='left')
                combo(opts, s['max_procs'], [(3, '3'), (4, '4'), (6, '6'), (99, 'All')],
                      lambda v: self.put(max_procs=v)).pack(side='left', padx=(4, 0))
            if k == 'top':
                for t, text in TOP_KEYS.items():
                    v = tk.BooleanVar(value=show[t])
                    ttk.Checkbutton(opts, text=text.title(), variable=v,
                                    command=lambda t=t, v=v: self.put(show={**show, t: v.get()})).pack(side='left')
            if k in CELL_SECTIONS:
                combo(opts, s['dirs'][k], self.DIRS,
                      lambda v, k=k: self.put(dirs={**s['dirs'], k: v})).pack(side='left', padx=(8 if k == 'top' else 0, 0))

        r += 2
        ttk.Separator(b).grid(row=r, column=0, columnspan=5, sticky='ew', pady=10)
        ttk.Label(b, text='Changes apply to the overlay right away. Across = cards in a row, Down = one line each.',
                  style='Status.TLabel').grid(row=r + 1, column=0, columnspan=5, sticky='w')
        ttk.Button(b, text='Help', command=lambda: open_help('overlays.html#dps')).grid(row=r + 2, column=0, columnspan=2, sticky='w', pady=(10, 0))
        ttk.Button(b, text='Close', command=self.top.destroy).grid(row=r + 2, column=4, sticky='e', pady=(10, 0))


class EpicOverlay(Overlay):
    """Epic 1.0 checklist for the zone you are in: what you have, what is left, who drops it."""
    KEY = 'epic_overlay'
    LIMIT = 25   # rows drawn in 'All zones' mode before "+N more"

    def __init__(self, root, on_close):
        super().__init__(root, '', on_close)
        cfg = self.cfg
        self.auto = True
        self.all_zones = cfg.get('all_zones', False)
        self.mine_only = cfg.get('mine_only', False)
        self.hide_have = cfg.get('hide_have', False)
        self.classes = cfg.get('classes')            # None = automatic (from /who); else list of class names
        self.class_icon = lambda name: ''            # set by the app: class name -> PhotoImage or ''
        self.item_icon = lambda name, size: ''       # set by the app: item name -> PhotoImage or ''
        self.marks = cfg.get('marks', {})            # character -> {item key: True/False}, set by clicking a row
        self._rows = []                              # (y0, y1, item key, has it) of rows drawn, for clicks
        self.c.bind('<ButtonRelease-1>', self._release)

    def _state(self):
        return {'all_zones': self.all_zones, 'mine_only': self.mine_only, 'hide_have': self.hide_have,
                'classes': self.classes, 'marks': self.marks}

    def update(self, data):
        """data = {'zone': str|None, 'classes': [class names] (automatic), 'have': {item keys}, 'export_age': secs|None}."""
        super().update(data)

    def _release(self, e):
        """A click (not a drag) on a row flips 'have' for that item; flipping back to what the
        inventory export says removes the mark."""
        x0, y0 = self._start[:2]
        if self._resize or abs(e.x_root - x0) > 3 or abs(e.y_root - y0) > 3:
            return self.save()
        for top, bottom, key, has in self._rows:
            if top <= e.y < bottom:
                char = (self.data or {}).get('char', '')
                mine = self.marks.setdefault(char, {})
                auto = key in (self.data or {}).get('have', set())
                if (not has) == auto:
                    mine.pop(key, None)
                else:
                    mine[key] = not has
                self.save()
                self.redraw()
                return

    def _clear_marks(self):
        self.marks.pop((self.data or {}).get('char', ''), None)
        self.save()
        self.redraw()

    def _toggle_class(self, name, auto):
        cur = set(self.classes if self.classes is not None else auto)
        cur.symmetric_difference_update({name})
        self._set(classes=sorted(cur))

    def _menu(self, e):
        import epic
        m = tk.Menu(self.top, tearoff=0)

        def radio(label, attr, options):
            sub = tk.Menu(m, tearoff=0)
            for value, text in options:
                sub.add_command(label=text + ('  ✓' if getattr(self, attr) == value else ''),
                                command=lambda value=value: self._set(**{attr: value}))
            m.add_cascade(label=label, menu=sub)

        radio('Zones', 'all_zones', [(False, 'Current zone'), (True, 'All zones')])
        radio('Items', 'mine_only', [(False, 'All classes (yours first)'), (True, 'Only your classes')])
        m.add_command(label=('✓  ' if self.hide_have else '     ') + 'Hide items you have',
                      command=lambda: self._set(hide_have=not self.hide_have))
        auto = (self.data or {}).get('classes', [])
        mine = self.classes if self.classes is not None else auto
        sub = tk.Menu(m, tearoff=0)
        sub.add_command(label=('✓  ' if self.classes is None else '     ') + 'Automatic (from /who)'
                        + (f': {", ".join(auto)}' if auto else ''), command=lambda: self._set(classes=None))
        sub.add_separator()
        for name in sorted(epic.ABBR):
            sub.add_command(label=('✓  ' if name in mine else '     ') + name,
                            command=lambda name=name: self._toggle_class(name, auto))
        m.add_cascade(label='Your classes', menu=sub)
        n = len(self.marks.get((self.data or {}).get('char', ''), {}))
        m.add_command(label=f'Clear items marked by clicking ({n})', command=self._clear_marks,
                      state='normal' if n else 'disabled')
        m.add_separator()
        radio('Opacity', 'alpha', [(a, f'{a:.0%}') for a in (1.0, 0.85, 0.7, 0.55, 0.4)])
        m.add_command(label='Click-through (undo in main window)', command=lambda: self.set_click_through(True))
        m.add_command(label='Help', command=lambda: open_help('overlays.html#epic'))
        m.add_command(label='Close epic tracker', command=self.close)
        m.tk_popup(e.x_root, e.y_root)

    def redraw(self):
        import epic
        c = self.c
        w, h = c.winfo_width(), c.winfo_height()
        if w < 100:
            return
        c.delete('all')
        c.create_rectangle(0, 0, w, HEAD, fill=HEAD_BG, outline='')
        d = self.data or {}
        zone = d.get('zone')
        mine = self.classes if self.classes is not None else d.get('classes', [])
        y = HEAD
        self._rows = []
        if not zone and not self.all_zones:
            c.create_text(PAD, HEAD / 2, anchor='w', text='EPIC — waiting for a zone', fill=DIM, font=BOLD)
        else:
            marks = self.marks.get(d.get('char', ''), {})
            have = (set(d.get('have', set())) | {k for k, v in marks.items() if v}) - {k for k, v in marks.items() if not v}
            from lookup import data
            rows = epic.checklist(data().epics, zone, mine, have, self.all_zones)
            if self.mine_only:
                rows = [r for r in rows if r['mine']]
            counted = [r for r in rows if r['mine']] or rows
            got = sum(r['have'] for r in counted)
            title = 'EPIC  ·  ' + ('All zones' if self.all_zones else zone)
            c.create_text(PAD, HEAD / 2, anchor='w', text=clip(title, w - 90), fill=ACCENT, font=BOLD)
            if counted:
                c.create_text(w - PAD, HEAD / 2, anchor='e', font=BOLD, fill=HEAL if got == len(counted) else DIM,
                              text=f'{got}/{len(counted)} {"yours" if counted[0]["mine"] else "items"}')
            if self.hide_have:
                rows = [r for r in rows if not r['have']]
            y += 3
            if not rows:
                c.create_text(PAD + 2, y + 12, anchor='w', fill=DIM, font=FONT,
                              text='Nothing left here.' if counted else 'No epic items in this zone.' if data() else 'EQL Lookup does not answer, trying again every minute.')
                y += 26
            shown = rows[:self.LIMIT] if self.all_zones else rows
            for r in shown:
                c.create_rectangle(PAD / 2 + 2, y, w - PAD / 2 - 2, y + 32, fill=CARD, outline='')
                self._rows.append((y, y + 34, r['key'], r['have']))
                if r['have']:   # blue = marked by clicking, green = from the inventory export / loot
                    c.create_text(PAD + 6, y + 16, text='✓', font=BIG, fill=XP_COLOR if r['key'] in marks else HEAL)
                else:
                    c.create_oval(PAD + 1, y + 11, PAD + 11, y + 21, outline=ACCENT if r['mine'] else DIM, width=2)
                img = self.item_icon(r['item'], 24)
                if img:
                    c.create_image(PAD + 31, y + 16, image=img)
                else:
                    c.create_rectangle(PAD + 19, y + 4, PAD + 43, y + 28, outline=LINE_DIM, fill=ROW_BG)
                tx = PAD + 50
                x = w - PAD - 4   # class icons, right to left; text tag if the game art is missing
                for cl in reversed(r['classes']):
                    img = self.class_icon(cl)
                    if img:
                        if r['mine']:
                            c.create_rectangle(x - 27, y + 3, x - 1, y + 29, outline=ACCENT, width=1)
                        c.create_image(x - 14, y + 16, image=img)
                        x -= 28
                    else:
                        x = c.bbox(c.create_text(x, y + 16, anchor='e', text=epic.ABBR.get(cl, cl), font=TINY,
                                                 fill=ACCENT if r['mine'] else DIM))[0] - 4
                name_w = x - tx - 6
                color = DIM if r['have'] else FG if r['mine'] else '#b8bcc6'
                c.create_text(tx, y + 10, anchor='w', text=clip(r['item'], name_w), fill=color,
                              font=BOLD if r['mine'] and not r['have'] else FONT)
                sub = f"{r['zone']}  ·  {r['how']}" if self.all_zones else r['how']
                at = r['have'] and d.get('where', {}).get(r['key'])   # held: where it is, before how to get it
                sub = f'{at}  ·  {sub}' if at else sub
                c.create_text(tx, y + 24, anchor='w', text=clip(sub, name_w, 5), fill=DIM, font=SMALL)
                y += 34
            if len(rows) > len(shown):
                c.create_text(PAD + 2, y + 8, anchor='w', fill=DIM, font=SMALL,
                              text=f'+{len(rows) - len(shown)} more  (right-click → Only your classes / Hide items you have)')
                y += 16
        age = d.get('export_age')
        note = ('No inventory export yet: type /outputfile inventory in game' if age is None else
                f'Inventory export {age / 3600:.0f} h old · /outputfile inventory to refresh' if age > 3 * 3600 else
                'Click an item to mark it · blue ✓ = marked by you')
        c.create_text(PAD + 2, y + 9, anchor='w', text=clip(note, w - 2 * PAD, 5), fill=DIM, font=SMALL)
        y += 18
        if abs(h - (y + 4)) > 1:
            self.top.geometry(f'{w}x{y + 4}')
            return
        for k in (4, 8, 12):
            c.create_line(w - k, h - 1, w - 1, h - k, fill=DIM)


class QuestOverlay(Overlay):
    """Quest walkthrough: 'next' = the step to do now and the one after it; 'full' = every step, scrollable.
    Click a step to check it off. Progress lives in quests.Progress, shared with the app's Quests tab."""
    KEY = 'quest_overlay'

    def __init__(self, root, progress, on_change, on_close):
        super().__init__(root, '', on_close)
        self.progress, self.on_change = progress, on_change
        self.exports = None                                 # quests.Exports, set by the app
        self.where = {}    # item key -> its places, for the text under a step
        self.bag = {}                                       # quests.bags(): steps whose item is in your bags
        self.mode = self.cfg.get('mode', 'next')          # 'next' | 'full'
        self.auto = self.mode == 'next'
        self.scroll, self.follow = 0, True                  # full mode: pixels scrolled; keep the current step in view
        self._rows = []                                     # (y0, y1, step key) drawn, for clicks
        self.c.bind('<ButtonRelease-1>', self._release)
        self.c.bind('<MouseWheel>', self._wheel)

    def _state(self):
        return {'mode': self.mode}

    def update(self, data):
        """data = {'char': str, 'classes': [class names]}."""
        if data != self.data:
            super().update(data)
        else:
            self.top.attributes('-topmost', True)

    @property
    def char(self):
        return (self.data or {}).get('char', '')

    def quest(self):
        """Title of the quest shown, or None."""
        return self.progress.active(self.char)

    def changed(self):
        self.follow = True
        self.on_change()
        self.redraw()

    def _set(self, **kw):
        super()._set(**kw)
        if 'mode' in kw:
            self.auto = self.mode == 'next'
            self.follow = True
            if not self.auto and self.top.winfo_height() < 200:
                self.top.geometry(f'{self.top.winfo_width()}x420')
            self.redraw()

    def _release(self, e):
        x0, y0 = self._start[:2]
        if self._resize or abs(e.x_root - x0) > 3 or abs(e.y_root - y0) > 3:
            return self.save()
        for top, bottom, key in self._rows:
            if top <= e.y < bottom:
                self.progress.toggle(self.char, self.quest(), key)
                self.changed()
                return

    def _wheel(self, e):
        if self.mode == 'full':
            self.scroll = max(0, self.scroll - e.delta // 120 * 40)
            self.follow = False
            self.redraw()

    def _mark_now(self, on):
        name = self.quest()
        if on:
            now = self.progress.now_next(self.char, name)[1]
            if now:
                self.progress.set_done(self.char, name, [now[0]], True)
        else:   # undo: uncheck the last step checked, in walkthrough order
            part, todo = self.progress.focus(self.char, name)
            done = [s[0] for s in todo if s[0] in self.progress.done(self.char, name)]
            if done:
                self.progress.set_done(self.char, name, [done[-1]], False)
        self.changed()

    def _menu(self, e):
        m = tk.Menu(self.top, tearoff=0)
        name, char = self.quest(), self.char
        sub = tk.Menu(m, tearoff=0)
        for v, text in (('next', 'Current and next step'), ('full', 'Full walkthrough')):
            sub.add_command(label=text + ('  ✓' if self.mode == v else ''), command=lambda v=v: self._set(mode=v))
        m.add_cascade(label='Style', menu=sub)
        sub = tk.Menu(m, tearoff=0)
        for t in self.progress.tracked(char):
            sub.add_command(label=('✓  ' if t == name else '     ') + t, command=lambda t=t: (self.progress.set_active(char, t), self.changed()))
        if name:
            m.add_cascade(label='Quest', menu=sub)
        q = name and self.progress.quest(name)
        if q and q['free']:
            part = self.progress.focus(char, name)[0]
            done = self.progress.done(char, name)
            sub = tk.Menu(m, tearoff=0)
            for pi, p in enumerate(q['parts']):
                n = sum(f'{pi}.{si}' in done for si in range(len(p['steps'])))
                sub.add_command(label=('✓  ' if pi == part else '     ') + f'{p["title"]}  ({n}/{len(p["steps"])})',
                                command=lambda pi=pi: (self.progress.set_part(char, name, pi), self.changed()))
            m.add_cascade(label='Test', menu=sub)
        if q:
            now = self.progress.now_next(char, name)[1]
            for cmd in now[2]['ways'][:6] if now else ():
                m.add_command(label=f'Copy  {cmd}', command=lambda cmd=cmd: self._copy_way(cmd))
            m.add_command(label='Check off the current step', command=lambda: self._mark_now(True))
            m.add_command(label='Undo the last step checked', command=lambda: self._mark_now(False))
        if name:
            m.add_separator()
        sub = tk.Menu(m, tearoff=0)
        for a in (1.0, 0.85, 0.7, 0.55, 0.4):
            sub.add_command(label=f'{a:.0%}' + ('  ✓' if self.alpha == a else ''), command=lambda a=a: self._set(alpha=a))
        m.add_cascade(label='Opacity', menu=sub)
        m.add_command(label='Click-through (undo in main window)', command=lambda: self.set_click_through(True))
        m.add_command(label='Help', command=lambda: open_help('overlays.html#quest'))
        m.add_command(label='Close quest tracker', command=self.close)
        m.tk_popup(e.x_root, e.y_root)

    def _wrap(self, x, y, w, text, **kw):
        """Wrapped text at (x, y), anchored top-left; returns the y below it."""
        return self.c.bbox(self.c.create_text(x, y, anchor='nw', width=max(40, w - x - PAD), text=text, **kw))[3]

    def redraw(self):
        c = self.c
        w, h = c.winfo_width(), c.winfo_height()
        if w < 100:
            return
        c.delete('all')
        self._rows = []
        name = self.quest()
        q = name and self.progress.quest(name)
        y, done, total = HEAD + 4, (), 0
        if q:
            done = self.progress.done(self.char, name)
            part, now, nxt = self.progress.now_next(self.char, name)
            total = sum(len(p['steps']) for p in q['parts'])
        if not q:
            y = self._wrap(PAD + 4, y + 4, w, 'Getting its steps from EQL Lookup…' if name else
                           'No quest tracked. In the app: Database → Quests, find one and press Track.', fill=DIM, font=FONT) + 6
        elif self.mode == 'next':
            y = self._draw_next(q, part, now, nxt, w, self._draw_reqs(q, w, y))
        else:
            y = self._draw_full(q, part, now, done, w, h, y)
        # header last, so the scrolled list slides under it
        c.create_rectangle(0, 0, w, HEAD, fill=HEAD_BG, outline='')
        r = c.create_text(w - PAD, HEAD / 2, anchor='e', font=BOLD, text=f'{len(done)}/{total}' if q else '',
                          fill=HEAL if len(done) >= total else DIM)
        c.create_text(PAD, HEAD / 2, anchor='w', text=clip('QUEST' + (f'  ·  {name}' if name else ''), (c.bbox(r) or (w - PAD,))[0] - PAD - 8),
                      fill=ACCENT, font=BOLD)
        if self.auto:
            if abs(h - (y + 4)) > 1:
                self.top.geometry(f'{w}x{y + 4}')
                return
        for k in (4, 8, 12):
            c.create_line(w - k, h - 1, w - 1, h - k, fill=DIM)

    def _draw_reqs(self, q, w, y):
        """Achievement and faction lines from the game's exports; returns the y below them."""
        import quests
        if not self.exports:
            return y
        r = self.exports.requirements(q['name'])
        lines = []
        if r['achievements']:
            name, done, obj = next((a for a in r['achievements'] if a[1]), r['achievements'][0])
            lines.append((('✓ ' if done else '○ ') + 'Achievement: ' + name + ('' if done else f'  -  {obj}'),
                          HEAL if done else DIM))
        if not r['achieved']:
            for name, need, v, ok, _ in r['factions']:
                lines.append((('✓ ' if ok else '✗ ' if ok is False else '? ') + quests.faction_text(name, need, v, ok),
                              HEAL if ok else '#e06c5a' if ok is False else DIM))
        for text, color in lines:
            y = self._wrap(PAD + 4, y, w, text, fill=color, font=SMALL) + 2
        return y + (4 if lines else 0)

    def _draw_bag(self, q, key, step, x, y, w):
        """Under a step: its /way waypoints, what to say, and '🎒 You have: ...' when you hold its item (orange when another epic
        needs it too)."""
        import quests
        for cmd in step['ways'][:6]:
            y = self._wrap(x, y - 2, w, ('💬 ' if cmd.startswith('/say') else '📍 ') + cmd, fill='#7fb2ff', font=SMALL) + 4
        held = self.bag.get(q['name'], {}).get(key)
        if not held:
            return y
        short = any(h and (h < total or others) for _, h, _, total, others in held)
        return self._wrap(x, y - 2, w, '🎒 ' + quests.bag_text(held, self.where), fill='#e0a84e' if short else HEAL, font=SMALL) + 4

    def _copy_way(self, cmd):
        self.top.clipboard_clear()
        self.top.clipboard_append(cmd)

    def _draw_next(self, q, part, now, nxt, w, y):
        c = self.c
        if self.exports and self.exports.requirements(q['name'])['achieved']:
            c.create_text(PAD + 4, y + 10, anchor='w', fill=HEAL, font=BOLD, text='Quest complete! (achievement)')
            return y + 26
        if q['free']:
            y = self._label(y, 'TEST  ·  ' + q['parts'][part]['title'].upper())
        if not now:
            c.create_text(PAD + 4, y + 12, anchor='w', fill=HEAL, font=BOLD,
                          text='Test complete! Right-click → Test to pick another.' if q['free'] else 'Quest complete!')
            return y + 30
        for tag, step, color, font in (('NOW', now, FG, BOLD), ('NEXT', nxt, DIM, FONT)):
            if not step:
                continue
            key, pi, s = step
            top = y
            card = c.create_rectangle(0, 0, 0, 0, fill=CARD, outline='')   # sized once the text is laid out
            title = q['parts'][pi]['title']
            head = f'{tag}' + (f'  ·  {title.upper()}' if title and not q['free'] else '')
            c.create_text(PAD + 22, y + 9, anchor='w', text=clip(head, w - PAD - 30, 5),
                          fill=ACCENT if tag == 'NOW' else DIM, font=TINY)
            y += 16
            y = self._wrap(PAD + 22, y, w, s['text'], fill=color, font=font) + 6
            for label, text in s['more'] if tag == 'NOW' else ():
                y = self._wrap(PAD + 22, y - 2, w, (f'{label}: ' if label else '') + text, fill=DIM, font=SMALL) + 4
            y = self._draw_bag(q, key, s, PAD + 22, y, w)
            c.coords(card, PAD / 2 + 2, top, w - PAD / 2 - 2, y)
            c.create_oval(PAD + 3, top + 4, PAD + 13, top + 14, outline=ACCENT if tag == 'NOW' else DIM, width=2)
            self._rows.append((top, y, key))
            y += 4
        c.create_text(PAD + 2, y + 8, anchor='w', fill=DIM, font=SMALL,
                      text=clip('Click a step when it is done · right-click for options', w - 2 * PAD, 5))
        return y + 16

    def _draw_full(self, q, part, now, done, w, h, y0):
        c = self.c
        y = self._draw_reqs(q, w, y0 - self.scroll)
        now_y = None
        for pi, p in enumerate(q['parts']):
            n = sum(f'{pi}.{si}' in done for si in range(len(p['steps'])))
            title = (p['title'] or q['name']).upper()
            chosen = q['free'] and pi == part
            c.create_text(PAD + 2, y + 9, anchor='w', font=TINY, fill=ACCENT if chosen or not q['free'] else DIM,
                          text=clip(('▶ ' if chosen else '') + f'{title}  ·  {n}/{len(p["steps"])}', w - 2 * PAD, 5))
            y += 18
            for si, s in enumerate(p['steps']):
                key = f'{pi}.{si}'
                is_done, is_now = key in done, bool(now and key == now[0])
                x = PAD + 18
                top = y
                card = c.create_rectangle(0, 0, 0, 0, fill=CARD if key == (now and now[0]) else '', outline='')
                y = self._wrap(x, y + 3, w, s['text'], font=BOLD if is_now else FONT,
                               fill=DIM if is_done else FG if is_now or not q['free'] or chosen else '#b8bcc6') + 3
                y = self._draw_bag(q, key, s, x, y, w)
                if is_now:
                    c.coords(card, PAD / 2 + 2, top, w - PAD / 2 - 2, y)
                    c.create_rectangle(PAD / 2 + 2, top, PAD / 2 + 4, y, fill=ACCENT, outline='')
                    now_y = top + self.scroll
                if is_done:
                    c.create_text(x - 9, top + 10, text='✓', font=BOLD, fill=HEAL)
                else:
                    c.create_oval(x - 14, top + 5, x - 5, top + 14, outline=ACCENT if is_now else DIM, width=1)
                self._rows.append((top, y, key))
            y += 4
        height = y + self.scroll - y0      # whole list, unscrolled
        view = h - y0 - 4
        if self.follow and now_y is not None:   # keep the current step a third of the way down
            self.follow = False
            want = max(0, min(now_y - y0 - view // 3, height - view))
            if want != self.scroll:
                self.scroll = want
                return self._draw_full_again(q, part, now, done, w, h, y0)
        self.scroll = max(0, min(self.scroll, max(0, height - view)))
        self._rows = [r for r in self._rows if r[1] > HEAD and r[0] < h]
        return y

    def _draw_full_again(self, q, part, now, done, w, h, y0):
        self.c.delete('all')
        self._rows = []
        return self._draw_full(q, part, now, done, w, h, y0)


if __name__ == '__main__':
    col = dict(assign_colors({}, ['slash', 'bash', 'kick']))
    assert len(set(col.values())) == 3
    assert assign_colors(dict(col), ['kick', 'slash', 'bash']) == col                  # new ranking, same colours
    assert len(set(assign_colors(dict(col), ['reave', 'kick', 'slash', 'bash']).values())) == 4
    clash = assign_colors({'a': BAR_COLORS[0], 'b': BAR_COLORS[0]}, ['a', 'b'])
    assert clash['a'] == BAR_COLORS[0] != clash['b']
    assert len(assign_colors({}, [str(i) for i in range(20)])) == 20
    import tempfile
    with tempfile.TemporaryDirectory() as d:      # settings outlive a broken or a lost file
        CFG, log.disabled = os.path.join(d, 'cfg.json'), True
        assert load_cfg() == {}
        save_cfg({'share': {'key': 'k'}})
        for path in (CFG, CFG + '.bak'):
            for broken in ('', '{"share": {"ke', None):
                os.remove(path) if broken is None else open(path, 'w').write(broken)
                assert load_cfg() == {'share': {'key': 'k'}}, (path, broken)
                save_cfg(load_cfg())
                assert open(CFG).read() == open(CFG + '.bak').read() != ''
    print('ok')
