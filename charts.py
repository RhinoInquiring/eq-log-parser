"""Dashboard charts drawn on a Tk canvas: a timeline (stacked you / rest of group) and ranked bar lists.
Every chart shows a tooltip on hover; a clickable mark calls back with its key (drill-down)."""
import math
import tkinter as tk
from tkinter import font as tkfont

PANEL, HOT, FG, DIM, GRID = '#23262e', '#2c303a', '#d7dae0', '#8a909c', '#30343e'
TIP_BG, TIP_LINE = '#15171c', '#3a4152'
# categorical slots 1-3 of the dataviz reference palette, dark steps; checked against PANEL with
# validate_palette.js (all checks pass)
YOU, REST, TAKEN = '#338ced', '#e76624', '#00a888'
FONT = 'Segoe UI'


def mix(a, b, t):
    """Blend hex colour a toward b by t (0 = a, 1 = b)."""
    pa, pb = (int(a[i:i + 2], 16) for i in (1, 3, 5)), (int(b[i:i + 2], 16) for i in (1, 3, 5))
    return '#' + ''.join(f'{round(x + (y - x) * t):02x}' for x, y in zip(pa, pb))


def nice(v):
    """Round v up to 1, 2 or 5 x 10^k, for an axis top."""
    if v <= 0:
        return 1
    e = 10 ** math.floor(math.log10(v))
    return next(m * e for m in (1, 2, 5, 10) if m * e >= v)


def short(n):
    n = float(n)
    for div, suf in ((1e9, 'B'), (1e6, 'M'), (1e3, 'k')):
        if abs(n) >= div:
            return f'{n / div:.1f}{suf}'.replace('.0' + suf, suf)
    return f'{n:,.0f}'


class _Canvas:
    """Shared canvas, fonts, hover state and tooltip."""

    def __init__(self, parent, height, on_click):
        self.c = tk.Canvas(parent, height=height, bg=PANEL, highlightthickness=0)
        self.f9, self.f9b, self.f8 = (tkfont.Font(family=FONT, size=s, weight=w) for s, w in
                                      ((9, 'normal'), (9, 'bold'), (8, 'normal')))
        self.on_click, self.hot, self.mouse = on_click, None, (0, 0)
        self.c.bind('<Configure>', lambda e: self.draw())
        self.c.bind('<Motion>', self._motion)
        self.c.bind('<Leave>', lambda e: self._set_hot(None))
        self.c.bind('<Button-1>', self._click)

    def _motion(self, e):
        self.mouse = (e.x, e.y)
        self._set_hot(self.hit(e.x, e.y), force=True)

    def _set_hot(self, key, force=False):
        if key != self.hot or force:
            self.hot = key
            self.c.configure(cursor='hand2' if key is not None and self.clickable(key) else '')
            self.draw()

    def _click(self, e):
        key = self.hit(e.x, e.y)
        if key is not None and self.on_click and self.clickable(key):
            self.on_click(self.key_of(key))

    def key_of(self, i):
        return i

    def clickable(self, key):
        return bool(self.on_click)

    def fit(self, text, width, f=None):
        """text cut with an ellipsis to fit width px."""
        f = f or self.f9
        if f.measure(text) <= width:
            return text
        while text and f.measure(text + '…') > width:
            text = text[:-1]
        return text + '…'

    def tooltip(self, lines):
        """Box of text lines next to the mouse, kept inside the canvas. lines[0] is bold."""
        c, (mx, my) = self.c, self.mouse
        w = max(self.f9b.measure(lines[0]), *(self.f9.measure(s) for s in lines[1:] or [''])) + 20
        h = 18 * len(lines) + 10
        cw, ch = c.winfo_width(), c.winfo_height()
        x = mx + 14 if mx + 14 + w < cw else mx - 14 - w
        y = min(max(4, my - h // 2), ch - h - 4)
        c.create_rectangle(x, y, x + w, y + h, fill=TIP_BG, outline=TIP_LINE)
        for i, s in enumerate(lines):
            c.create_text(x + 10, y + 14 + 18 * i, anchor='w', text=s, fill=FG if i == 0 else DIM,
                          font=self.f9b if i == 0 else self.f9)

    def legend(self, items, right):
        """Colour keys drawn right-aligned at y 14: [(colour, label)]."""
        x = right
        for color, label in reversed(items):
            x -= self.f9.measure(label)
            self.c.create_text(x, 14, anchor='w', text=label, fill=DIM, font=self.f9)
            x -= 16
            self.c.create_rectangle(x, 9, x + 10, 19, fill=color, outline='')
            x -= 14


class Timeline(_Canvas):
    """Stacked you / rest-of-group DPS: an area over a fight's 5 s steps, or bars per fight / session.
    points: [(label, you, rest, key)]; a bar with a key opens it when clicked."""

    def __init__(self, parent, on_click=None, height=180):
        super().__init__(parent, height, on_click)
        self.mode, self.points, self.title, self.hint = 'bars', [], '', ''

    def set(self, mode, points, title, hint=''):
        self.mode, self.points, self.title, self.hint = mode, points, title, hint
        self.draw()

    def clickable(self, key):
        return bool(self.on_click) and self.points[key][3] is not None

    def key_of(self, i):
        return self.points[i][3]

    def _geom(self):
        w, h = self.c.winfo_width(), self.c.winfo_height()
        return 52, 34, w - 14, h - 24   # plot box

    def hit(self, x, y):
        n = len(self.points)
        x0, y0, x1, y1 = self._geom()
        if not n or not (x0 - 4 <= x <= x1 + 4 and y0 - 6 <= y <= y1 + 6):
            return None
        if self.mode == 'area':
            return min(n - 1, max(0, round((x - x0) / max(1, x1 - x0) * (n - 1))))
        return min(n - 1, max(0, int((x - x0) / max(1, (x1 - x0) / n))))

    def draw(self):
        c, pts = self.c, self.points
        c.delete('all')
        x0, y0, x1, y1 = self._geom()
        c.create_text(14, 14, anchor='w', text=self.title, fill=FG, font=self.f9b)
        if self.hint:
            c.create_text(26 + self.f9b.measure(self.title), 14, anchor='w', text=self.hint, fill=DIM, font=self.f8)
        self.legend([(YOU, 'You'), (REST, 'Rest of group')], x1)
        if not pts or x1 - x0 < 20:
            c.create_text((x0 + x1) / 2, (y0 + y1) / 2, text='No damage yet', fill=DIM, font=self.f9)
            return
        top = nice(max(p[1] + p[2] for p in pts))
        for k in (0, 0.5, 1):   # recessive grid + value scale
            y = y1 - (y1 - y0) * k
            c.create_line(x0, y, x1, y, fill=GRID)
            c.create_text(x0 - 8, y, anchor='e', text=short(top * k), fill=DIM, font=self.f8)
        sy = lambda v: y1 - (y1 - y0) * v / top
        n = len(pts)
        if self.mode == 'area':
            xs = [x0 + (x1 - x0) * i / max(1, n - 1) for i in range(n)]
            if n == 1:
                xs, pts = [x0, x1], pts * 2
            you = [(x, sy(p[1])) for x, p in zip(xs, pts)]
            tot = [(x, sy(p[1] + p[2])) for x, p in zip(xs, pts)]
            c.create_polygon(tot + you[::-1], fill=mix(REST, PANEL, 0.55), outline='')
            c.create_polygon([(xs[0], y1)] + you + [(xs[-1], y1)], fill=mix(YOU, PANEL, 0.55), outline='')
            c.create_line(tot, fill=REST, width=2)
            c.create_line(you, fill=YOU, width=2)
            if self.hot is not None and self.hot < len(xs):
                x = xs[self.hot]
                c.create_line(x, y0, x, y1, fill=DIM, dash=(2, 3))
                for v, col in ((pts[self.hot][1], YOU), (pts[self.hot][1] + pts[self.hot][2], REST)):
                    c.create_oval(x - 4, sy(v) - 4, x + 4, sy(v) + 4, fill=col, outline=PANEL, width=2)
        else:
            bw = (x1 - x0) / n
            gap = 2 if bw >= 6 else 1 if bw >= 3 else 0
            for i, (label, you, rest, key) in enumerate(pts):
                bx0, bx1 = x0 + i * bw + gap / 2, x0 + (i + 1) * bw - gap / 2
                if i == self.hot:
                    c.create_rectangle(x0 + i * bw, y0, x0 + (i + 1) * bw, y1, fill=HOT, outline='')
                yy = sy(you)
                if you > 0:
                    c.create_rectangle(bx0, yy, bx1, y1, fill=YOU, outline='')
                if rest > 0:   # 2 px surface gap between the stacked segments when there is room
                    c.create_rectangle(bx0, sy(you + rest), bx1, yy - (2 if bw >= 6 and you > 0 else 0),
                                       fill=REST, outline='')
        # x labels: first, middle, last
        for i in sorted({0, n // 2, n - 1}):
            x = x0 + (x1 - x0) * (i / max(1, n - 1) if self.mode == 'area' else (i + 0.5) / n)
            anchor = 'w' if i == 0 and n > 1 else 'e' if i == n - 1 and n > 1 else 'center'
            c.create_text(x, y1 + 12, anchor=anchor, text=self.fit(pts[i][0], 160, self.f8), fill=DIM, font=self.f8)
        if self.hot is not None and self.hot < n:
            label, you, rest, key = pts[self.hot]
            self.tooltip([label, f'You  {you:,.0f} dps', f'Rest of group  {rest:,.0f} dps',
                          f'Group  {you + rest:,.0f} dps'] + (['Click to open'] if key is not None and self.on_click else []))


class BarList(_Canvas):
    """Ranked horizontal bars, one row per item: [(key, label, value, value text, [tooltip lines], colour or None,
    icon or '')]. A clicked row calls on_click(key); `sel` marks the focused row."""
    ROW = 24

    def __init__(self, parent, color, on_click=None, height=220):
        super().__init__(parent, height, on_click)
        self.color, self.rows, self.title, self.hint, self.sel, self.empty = color, [], '', '', None, 'Nothing here'

    def set(self, rows, title, hint='', sel=None, empty='Nothing here'):
        self.rows, self.title, self.hint, self.sel, self.empty = rows, title, hint, sel, empty
        self.draw()

    def hit(self, x, y):
        i = int((y - 34) // self.ROW)
        return i if 0 <= i < min(len(self.rows), self._fit()) and y >= 34 else None

    def _fit(self):
        return max(1, (self.c.winfo_height() - 40) // self.ROW)

    def draw(self):
        c = self.c
        c.delete('all')
        w = c.winfo_width()
        c.create_text(14, 14, anchor='w', text=self.fit(self.title, w - 28 - self.f8.measure(self.hint), self.f9b),
                      fill=FG, font=self.f9b)
        if self.hint:
            c.create_text(w - 14, 14, anchor='e', text=self.hint, fill=DIM, font=self.f8)
        rows = self.rows[:self._fit()]
        if not rows:
            c.create_text(w / 2, 34 + self.ROW, text=self.empty, fill=DIM, font=self.f9)
            return
        icons = any(r[6] for r in rows)
        lx = 14 + (20 if icons else 0)
        lw = min(170, int(w * 0.34))
        vw = max(self.f9.measure(r[3]) for r in rows) + 10
        bx, bmax = lx + lw + 8, w - 14 - vw
        top = max(r[2] for r in rows) or 1
        self._imgs = []
        for i, (key, label, value, vtext, tip, color, icon) in enumerate(rows):
            y = 34 + i * self.ROW
            cy = y + self.ROW / 2
            if i == self.hot:
                c.create_rectangle(4, y, w - 4, y + self.ROW, fill=HOT, outline='')
            if icon:
                c.create_image(14, cy, anchor='w', image=icon)
                self._imgs.append(icon)
            focused = self.sel is None or key == self.sel
            c.create_text(lx, cy, anchor='w', text=self.fit(label, lw), font=self.f9b if key == self.sel else self.f9,
                          fill=FG if focused else DIM)
            col = color or self.color
            if not focused:
                col = mix(col, PANEL, 0.5)
            x2 = bx + max(4, (bmax - bx) * value / top)
            r = 5   # bar 10 px tall; rounded data end, square at the baseline
            c.create_rectangle(bx, cy - r, x2 - r, cy + r, fill=col, outline='')
            c.create_oval(x2 - 2 * r, cy - r, x2, cy + r, fill=col, outline='')
            c.create_text(w - 14, cy, anchor='e', text=vtext, fill=FG if focused else DIM, font=self.f9)
        if len(self.rows) > len(rows):
            c.create_text(w - 14, c.winfo_height() - 8, anchor='e', text=f'+{len(self.rows) - len(rows)} more',
                          fill=DIM, font=self.f8)
        if self.hot is not None and self.hot < len(rows):
            tip = rows[self.hot][4]
            self.tooltip(tip + (['Click to drill in'] if self.on_click else []))

    def key_of(self, i):
        return self.rows[i][0]
