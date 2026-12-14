"""EQ Legends log parser: dashboard of the current fight / session, with every past session and fight
browsable from the sidebar, plus the in-game overlay. Usage: pyw app.py [logfile]"""
import glob
import os
import sys
import threading
import time
import tkinter as tk
from datetime import datetime
from tkinter import filedialog, ttk

import applog
from applog import log
from eqlog import FIGHT_GAP, Parser, merge, player_from_path
from icons import Icons
import epic
import quests
from overlay import CustomizeWindow, EpicOverlay, Overlay, QuestOverlay, load_cfg, save_cfg, short

__version__ = '0.3.0'
LOG_DIR = r'D:\EverQuest Legends\Logs'
BREAK_COLS = ('Damage', 'DPS', '%', 'Hits', 'Max', 'Crit %', 'Avg', 'Proc %', 'Healing', 'Taken')
BREAK_W = (85, 60, 45, 50, 65, 55, 60, 55, 75, 75)

BG, PANEL, FG, DIM, ACCENT, SEL, LINE = '#1b1d23', '#23262e', '#d7dae0', '#8a909c', '#e0a84e', '#3a4152', '#30343e'
FONT = 'Segoe UI'

# dashboard tiles: key -> label. Right-click the tile row to pick which ones show.
TILES = {
    'duration': 'Combat time', 'damage': 'Damage', 'dps': 'Group DPS', 'my_dps': 'Your DPS',
    'healing': 'Healing done', 'hps': 'Group HPS', 'taken': 'Damage taken', 'avoid': 'Your avoidance', 'top_hit': 'Top hit',
    'mobs': 'Mobs', 'xp': 'Experience', 'xp_hr': 'XP / hour', 'plat': 'Platinum',
}
DEFAULT_TILES = ['duration', 'damage', 'dps', 'my_dps', 'healing', 'taken', 'avoid', 'top_hit', 'mobs', 'xp',
                 'xp_hr']
DEF_COLS = ('Swings', 'Hit %', 'Miss %', 'Dodge %', 'Parry %', 'Block %', 'Riposte %', 'Absorb %')
AVOIDED = ('miss', 'dodge', 'parry', 'block', 'riposte', 'absorb')


def dark_theme(root):
    root.configure(bg=BG)
    st = ttk.Style(root)
    st.theme_use('clam')
    st.configure('.', background=BG, foreground=FG, fieldbackground=PANEL, bordercolor=LINE,
                 lightcolor=BG, darkcolor=BG, troughcolor=BG, focuscolor=SEL, font=(FONT, 10))
    st.configure('Treeview', background=PANEL, fieldbackground=PANEL, foreground=FG, rowheight=22, borderwidth=0)
    st.map('Treeview', background=[('selected', SEL)], foreground=[('selected', '#ffffff')])
    st.configure('Treeview.Heading', background=BG, foreground=DIM, relief='flat', font=(FONT, 9, 'bold'))
    st.map('Treeview.Heading', background=[('active', LINE)])
    st.configure('TNotebook', background=BG, borderwidth=0)
    st.configure('TNotebook.Tab', background=BG, foreground=DIM, padding=(14, 5), borderwidth=0)
    st.map('TNotebook.Tab', background=[('selected', PANEL)], foreground=[('selected', ACCENT)])
    st.configure('TButton', background=PANEL, foreground=FG, borderwidth=1, padding=(10, 3))
    st.map('TButton', background=[('active', SEL)])
    st.configure('Vertical.TScrollbar', background=PANEL, arrowcolor=DIM, borderwidth=0)
    st.map('Vertical.TScrollbar', background=[('active', SEL)])
    st.configure('TCheckbutton', background=BG, foreground=FG, indicatorbackground=PANEL, indicatorforeground=ACCENT)
    st.map('TCheckbutton', background=[('active', BG)], indicatorbackground=[('selected', PANEL)])
    st.configure('TCombobox', background=PANEL, foreground=FG, arrowcolor=FG)
    st.map('TCombobox', fieldbackground=[('readonly', PANEL)], foreground=[('readonly', FG)],
           selectbackground=[('readonly', PANEL)], selectforeground=[('readonly', FG)], background=[('active', SEL)])
    root.option_add('*TCombobox*Listbox.background', PANEL)
    root.option_add('*TCombobox*Listbox.foreground', FG)
    root.option_add('*TCombobox*Listbox.selectBackground', SEL)
    st.configure('Section.TNotebook', background=BG, borderwidth=0, tabmargins=(6, 4, 0, 0))
    st.configure('Section.TNotebook.Tab', background=BG, foreground=DIM, padding=(22, 7), font=(FONT, 11, 'bold'))
    st.map('Section.TNotebook.Tab', background=[('selected', PANEL), ('active', BG)], foreground=[('selected', ACCENT)],
           expand=[('selected', (0, 0, 0, 0))], padding=[('selected', (22, 7))])
    st.configure('Sash', sashthickness=6, gripcount=0)
    st.configure('Title.TLabel', foreground=ACCENT, font=(FONT, 16, 'bold'))
    st.configure('Status.TLabel', foreground=DIM)
    st.configure('Tile.TFrame', background=PANEL)
    st.configure('TileLabel.TLabel', background=PANEL, foreground=DIM, font=(FONT, 9))
    st.configure('TileValue.TLabel', background=PANEL, foreground=FG, font=(FONT, 17, 'bold'))
    st.configure('TileSub.TLabel', background=PANEL, foreground=DIM, font=(FONT, 8))


def fmt_t(t, fmt='%Y-%m-%d %H:%M:%S'):
    return datetime.fromtimestamp(t).strftime(fmt)


def fmt_dur(s):
    s = int(s)
    return f'{s // 3600}:{s // 60 % 60:02}:{s % 60:02}' if s >= 3600 else f'{s // 60}:{s % 60:02}'


def plural(n, word):
    return f'{n} {word}{"s" * (n != 1)}'


def make_tree(parent, cols, widths, first=None):
    """Treeview + scrollbar. `first` = (heading, width) shows the tree column for nested rows."""
    frame = ttk.Frame(parent)
    tv = ttk.Treeview(frame, columns=cols, show='tree headings' if first else 'headings', selectmode='browse')
    if first:
        tv.heading('#0', text=first[0], anchor='w')
        tv.column('#0', width=first[1], stretch=True)
    for c, w in zip(cols, widths):
        tv.heading(c, text=c)
        tv.column(c, width=w, anchor='w' if w >= 120 else 'e', stretch=w >= 120)
    tv.tag_configure('actor', background='#2b2f39', foreground=ACCENT, font=(FONT, 10, 'bold'))
    tv.tag_configure('heal', foreground='#7fc98f')
    tv.tag_configure('target', foreground=DIM)
    tv.tag_configure('session', foreground=ACCENT, font=(FONT, 10, 'bold'))
    tv.tag_configure('pin', foreground='#7fb2ff', font=(FONT, 10, 'bold'))
    sb = ttk.Scrollbar(frame, orient='vertical', command=tv.yview)
    tv.configure(yscrollcommand=sb.set)
    tv.pack(side='left', fill='both', expand=True)
    sb.pack(side='right', fill='y')
    return frame, tv


class Breakdown:
    """Player/pet rows -> their skills and attacks -> targets hit. Remembers what was opened/closed."""

    def __init__(self, parent, icon):
        self.frame, self.tv = make_tree(parent, BREAK_COLS, BREAK_W, ('Player / skill / target', 240))
        self.icon, self.state = icon, {}   # iid -> open?
        self.tv.bind('<<TreeviewOpen>>', lambda e: self.state.__setitem__(self.tv.focus(), True))
        self.tv.bind('<<TreeviewClose>>', lambda e: self.state.__setitem__(self.tv.focus(), False))

    def fill(self, dur, rows):
        tv = self.tv
        top = tv.yview()[0]
        tv.delete(*tv.get_children())
        for (name, dmg, dps, pct, heal, taken), abilities in rows:
            pid = 'a:' + name
            tv.insert('', 'end', iid=pid, text=name, open=self.state.get(pid, True), tags=('actor',),
                      values=(f'{dmg:,}', f'{dps:,.0f}', f'{pct:.0f}', '', '', '', '', '', f'{heal:,}', f'{taken:,}'))
            for ab, total, hits, mx, crit, avg, proc, targets in abilities:
                if ab.startswith('Heal: '):
                    tv.insert(pid, 'end', text=' ' + ab[6:], image=self.icon(ab[6:]), tags=('heal',),
                              values=('', '', '', hits, '', '', f'{avg:,.0f}', '', f'{total:,}', ''))
                    continue
                aid = f'{pid}|{ab}'
                tv.insert(pid, 'end', iid=aid, text=' ' + ab, image=self.icon(ab), open=self.state.get(aid, False),
                          values=(f'{total:,}', f'{total / dur:,.0f}', f'{100 * total / dmg:.0f}' if dmg else '',
                                  hits, f'{mx:,}', f'{crit:.0f}', f'{avg:,.0f}',
                                  '' if proc is None else f'{proc:.1f}', '', ''))
                if len(targets) > 1:
                    for tgt, t_total, t_hits, t_max in targets:
                        tv.insert(aid, 'end', text='   ' + tgt, tags=('target',), values=(
                            f'{t_total:,}', '', f'{100 * t_total / total:.0f}', t_hits, f'{t_max:,}', '',
                            f'{t_total / t_hits:,.0f}', '', '', ''))
        tv.yview_moveto(top)


class Chart:
    """Area chart of DPS over time (fight) or bars of DPS per fight (session)."""

    def __init__(self, parent):
        self.c = tk.Canvas(parent, height=130, bg=PANEL, highlightthickness=0)
        self.c.bind('<Configure>', lambda e: self.draw())
        self.values, self.bars, self.title = [], False, ''

    def set(self, values, bars, title):
        self.values, self.bars, self.title = values, bars, title
        self.draw()

    def draw(self):
        c, vals = self.c, self.values
        c.delete('all')
        w, h = c.winfo_width(), c.winfo_height()
        c.create_text(10, 12, anchor='w', text=self.title, fill=DIM, font=(FONT, 9, 'bold'))
        if not vals:
            return
        top = max(vals) or 1
        c.create_text(w - 10, 12, anchor='e', text=f'peak {short(top)}', fill=DIM, font=(FONT, 9))
        x0, y0, x1, y1 = 10, 26, w - 10, h - 8
        for k in (0.5, 1):
            y = y1 - (y1 - y0) * k
            c.create_line(x0, y, x1, y, fill=LINE)
        n = len(vals)
        if self.bars:
            bw = (x1 - x0) / n
            for i, v in enumerate(vals):
                c.create_rectangle(x0 + i * bw + 1, y1 - (y1 - y0) * v / top, x0 + (i + 1) * bw - 1, y1,
                                   fill=ACCENT, outline='')
        else:
            pts = [(x0 + (x1 - x0) * (i / max(1, n - 1)), y1 - (y1 - y0) * v / top) for i, v in enumerate(vals)]
            if n == 1:
                pts.append((x1, pts[0][1]))
            c.create_polygon([(x0, y1)] + pts + [(x1, y1)], fill='#4a3d27', outline='')
            c.create_line(pts, fill=ACCENT, width=2)


class App:
    def __init__(self, root, path):
        self.root, self.parser, self.stop, self.overlay, self.icons = root, None, None, None, None
        self.epic, self.inventory, self.custom, self.quest_ov = None, None, None, None
        self.progress = quests.Progress()
        self.lock = threading.Lock()
        self.view = ('live',)
        self.tiles_on = load_cfg().get('tiles', DEFAULT_TILES)
        root.title(f'EQ Legends Log Parser {__version__}')
        root.geometry('1400x860')
        dark_theme(root)

        bar = ttk.Frame(root, padding=6)
        bar.pack(fill='x')
        ttk.Button(bar, text='Open log…', command=self.open).pack(side='left')
        self.overlay_btn = ttk.Button(bar, text='Show overlay', command=self.toggle_overlay)
        self.overlay_btn.pack(side='left', padx=(6, 0))
        ttk.Button(bar, text='Customize overlay…', command=self.customize).pack(side='left', padx=(6, 0))
        self.epic_btn = ttk.Button(bar, text='Show epic tracker', command=self.toggle_epic)
        self.epic_btn.pack(side='left', padx=(6, 0))
        self.quest_btn = ttk.Button(bar, text='Show quest tracker', command=self.toggle_quest)
        self.quest_btn.pack(side='left', padx=(6, 0))
        self.click_through = tk.BooleanVar(value=False)
        ttk.Checkbutton(bar, text='Overlay click-through', variable=self.click_through,
                        command=lambda: [w.set_click_through(self.click_through.get())
                                         for w in (self.overlay, self.epic, self.quest_ov) if w]
                        ).pack(side='left', padx=(6, 0))
        ttk.Button(bar, text='Logs', command=lambda: os.startfile(applog.LOG_DIR)).pack(side='left', padx=(6, 0))
        self.status = ttk.Label(bar, style='Status.TLabel')
        self.status.pack(side='left', padx=10)

        sections = ttk.Notebook(root, style='Section.TNotebook')   # top level: Combat | Quests
        sections.pack(fill='both', expand=True)
        combat = ttk.Frame(sections)
        sections.add(combat, text='Combat')
        self.quest_tab = quests.QuestTab(sections, self.progress, self.quests_changed)
        sections.add(self.quest_tab.frame, text='Quests')
        body = ttk.PanedWindow(combat, orient='horizontal')
        body.pack(fill='both', expand=True)
        fr, self.side = make_tree(body, ('Length', 'Kills'), (60, 50), ('Sessions & fights', 230))
        body.add(fr, weight=0)
        self.side.insert('', 'end', iid='live', text='●  Current fight', tags=('pin',))
        self.side.insert('', 'end', iid='cur', text='●  Current session', tags=('pin',))
        self.side.selection_set('live')
        self.side.bind('<<TreeviewSelect>>', lambda e: self.select())

        dash = ttk.Frame(body, padding=(12, 8))
        body.add(dash, weight=1)
        self.title = ttk.Label(dash, style='Title.TLabel', text='Waiting for a fight…')
        self.title.pack(anchor='w')
        self.subtitle = ttk.Label(dash, style='Status.TLabel')
        self.subtitle.pack(anchor='w', pady=(0, 8))
        self.tile_row = ttk.Frame(dash)
        self.tile_row.pack(fill='x')
        self.tile_row.bind('<Button-3>', self.tile_menu)
        self.tiles = {}
        self.build_tiles()
        self.chart = Chart(dash)
        self.chart.c.pack(fill='x', pady=10)
        nb = ttk.Notebook(dash)
        nb.pack(fill='both', expand=True)
        self.breakdown = Breakdown(nb, lambda ab: self.icons.get(ab) if self.icons else '')
        nb.add(self.breakdown.frame, text='Players')
        self.loot = tk.Text(nb, wrap='none', bg=PANEL, fg=FG, relief='flat', font=(FONT, 10), padx=8, pady=6)
        nb.add(self.loot, text='Loot')
        fr, self.defense = make_tree(nb, DEF_COLS, (70,) * len(DEF_COLS), ('Melee: who attacked whom', 260))
        nb.add(fr, text='Defense')

        if path:
            self.load(path)
        else:   # no log found: ask (first run on a non-default install)
            root.after(300, self.open)
        if load_cfg().get('overlay_open'):
            self.toggle_overlay()
        if load_cfg().get('epic_open'):
            self.toggle_epic()
        if load_cfg().get('quest_open'):
            self.toggle_quest()
        self.tick()

    # ---- tiles ----
    def build_tiles(self):
        for w in self.tile_row.winfo_children():
            w.destroy()
        self.tiles = {}
        for i, key in enumerate(k for k in TILES if k in self.tiles_on):
            t = ttk.Frame(self.tile_row, style='Tile.TFrame', padding=(12, 8))
            t.grid(row=i // 6, column=i % 6, sticky='nsew', padx=(0, 8), pady=(0, 8))
            self.tile_row.columnconfigure(i % 6, weight=1, uniform='tile')
            labels = [ttk.Label(t, text=TILES[key], style='TileLabel.TLabel'),
                      ttk.Label(t, text='—', style='TileValue.TLabel'), ttk.Label(t, style='TileSub.TLabel')]
            for lab in labels:
                lab.pack(anchor='w')
            for w in (t, *labels):
                w.bind('<Button-3>', self.tile_menu)
            self.tiles[key] = labels

    def tile_menu(self, e):
        m = tk.Menu(self.root, tearoff=0)
        for key, label in TILES.items():
            m.add_command(label=('✓  ' if key in self.tiles_on else '     ') + label,
                          command=lambda key=key: self.toggle_tile(key))
        m.tk_popup(e.x_root, e.y_root)

    def toggle_tile(self, key):
        self.tiles_on = [k for k in TILES if (k in self.tiles_on) != (k == key)]
        cfg = load_cfg()
        cfg['tiles'] = self.tiles_on
        save_cfg(cfg)
        self.build_tiles()
        self.refresh()

    # ---- overlay ----
    def toggle_overlay(self):
        if self.overlay:
            self.overlay.close()
        else:
            self.overlay = Overlay(self.root, self.parser.me if self.parser else '', self._overlay_closed)
            self.overlay.on_customize = self.customize
            self.overlay_btn.config(text='Hide overlay')
            self._remember_overlay(True)

    def customize(self):
        if self.custom and self.custom.top.winfo_exists():
            self.custom.top.deiconify()
            self.custom.top.lift()
        else:
            self.custom = CustomizeWindow(self.root, lambda: self.overlay and self.overlay.reload())

    def _overlay_closed(self):
        self.overlay = None
        self.click_through.set(False)
        self.overlay_btn.config(text='Show overlay')
        self._remember_overlay(False)

    @staticmethod
    def _remember_overlay(is_open, key='overlay_open'):
        cfg = load_cfg()
        cfg[key] = is_open
        save_cfg(cfg)

    def toggle_epic(self):
        if self.epic:
            self.epic.close()
        else:
            self.epic = EpicOverlay(self.root, self._epic_closed)
            self.epic_btn.config(text='Hide epic tracker')
            self._remember_overlay(True, 'epic_open')

    def _epic_closed(self):
        self.epic = None
        self.epic_btn.config(text='Show epic tracker')
        self._remember_overlay(False, 'epic_open')

    def toggle_quest(self):
        if self.quest_ov:
            self.quest_ov.close()
        else:
            self.quest_ov = QuestOverlay(self.root, self.progress, lambda: self.quest_tab.fill_list(), self._quest_closed)
            self.quest_btn.config(text='Hide quest tracker')
            self._remember_overlay(True, 'quest_open')

    def _quest_closed(self):
        self.quest_ov = None
        self.quest_btn.config(text='Show quest tracker')
        self._remember_overlay(False, 'quest_open')

    def quests_changed(self):
        if self.quest_ov:
            self.quest_ov.follow = True
            self.quest_ov.redraw()

    def epic_data(self):
        """Current zone, classes from /who, and items held: inventory export + anything looted since it."""
        p, inv = self.parser, self.inventory
        inv.refresh()
        since = inv.mtime or 0
        have = set(inv.keys)
        zone = None
        for s in reversed(p.sessions):
            have.update(epic.item_key(item) for t, item, _ in s.loot if t > since)
            if zone is None and s.zones:
                zone = s.zones[-1]
            if s.end < since and zone:
                break
        return {'char': os.path.basename(self.path)[6:-4], 'zone': zone, 'have': have, 'classes': [epic.CLASSES[a] for a in p.classes if a in epic.CLASSES],
                'export_age': time.time() - inv.mtime if inv.mtime else None}

    # ---- log reading ----
    def open(self):
        last = os.path.dirname(load_cfg().get('last_log', ''))
        start = last if os.path.isdir(last) else LOG_DIR if os.path.isdir(LOG_DIR) else None
        path = filedialog.askopenfilename(title='Open your EverQuest eqlog_*.txt (in the game\'s Logs folder)',
                                          initialdir=start,
                                          filetypes=[('EQ logs', 'eqlog_*.txt'), ('All files', '*.*')])
        if path:
            self.load(path)

    def load(self, path):
        if self.stop:
            self.stop.set()
        log.info('Opening log %s', path)
        cfg = load_cfg()
        cfg['last_log'] = os.path.abspath(path)
        save_cfg(cfg)
        self.parser = Parser(player_from_path(path))
        game_dir = os.path.dirname(os.path.dirname(os.path.abspath(path)))   # <game>/Logs/eqlog_*.txt
        self.icons = Icons(game_dir)
        name_server = os.path.basename(path)[6:-4]                          # eqlog_<Name>_<server>.txt
        self.inventory = epic.Inventory(game_dir, name_server)
        self.exports = quests.Exports(game_dir, name_server)
        threading.Thread(target=self.icons.load_spells, daemon=True).start()
        self.path, self.n_fights, self.n_sess = path, 0, 0
        self.side.delete(*[i for i in self.side.get_children() if i not in ('live', 'cur')])
        self.view = ('live',)
        self.stop = threading.Event()
        threading.Thread(target=self.read, args=(path, self.parser, self.stop), daemon=True).start()

    def read(self, path, parser, stop):
        """Read the whole log, then keep tailing it for live play."""
        buf, bad, t0 = '', 0, time.perf_counter()
        try:
            fh = open(path, encoding='utf-8', errors='replace', newline='')
        except OSError:
            log.exception('Cannot open log file %s', path)
            return
        with fh:
            while not stop.is_set():
                chunk = fh.read(1 << 20)
                if not chunk:
                    if not parser.live:
                        parser.live = True
                        log.info('Loaded %s lines: %d fights, %d sessions in %.1f s; now following live',
                                 f'{parser.lines:,}', len(parser.fights), len(parser.sessions),
                                 time.perf_counter() - t0)
                    try:
                        if os.path.getsize(path) < fh.tell():   # log deleted / truncated by the game
                            log.warning('Log file shrank; reading it again from the start')
                            fh.seek(0)
                            buf = ''
                    except OSError:
                        log.exception('Cannot check log file size')
                    stop.wait(0.25)
                    continue
                lines = (buf + chunk).split('\n')
                buf = lines.pop()
                with self.lock:
                    for ln in lines:
                        try:
                            parser.feed(ln)
                        except Exception:
                            bad += 1
                            if bad <= 20:
                                log.exception('Could not parse line: %r', ln[:300])
                            elif bad == 21:
                                log.error('More lines failed to parse; not logging further ones')

    def now(self):
        p = self.parser
        return max(p.last_t, time.time()) if p.live else p.last_t   # quiet log = time still passes

    # ---- views ----
    def select(self):
        sel = self.side.selection()
        if sel:
            iid = sel[0]
            self.view = (iid,) if iid in ('live', 'cur') else (iid[0], int(iid[1:]))
            self.refresh()

    def snapshot(self):
        """Everything the dashboard shows for self.view. Call under the lock."""
        p, v = self.parser, self.view
        if v[0] == 'live':
            f = p.fight or (p.fights[-1] if p.fights else None)
            if not f:
                return None
            si, fights, is_fight = f.sess, [f], True
        else:
            si = len(p.sessions) - 1 if v[0] == 'cur' else v[1] if v[0] == 's' else p.fights[v[1]].sess
            if si < 0:
                return None
            is_fight = v[0] == 'f'
            fights = [p.fights[v[1]]] if is_fight else p.session_fights(si)
            if not fights:
                return None
            f = fights[0] if is_fight else merge(fights)
        s = p.sessions[si]
        dur = f.duration
        rows = p.fight_table(f)
        me = next((r for r in rows if r[0] == p.me), None)
        dmg = sum(r[1] for r in rows)
        mine, heal = p.healing(f)
        taken = sum(r[5] for r in rows)
        top = p.top_hit(f)
        hours = (s.end - s.start) / 3600
        played = fmt_dur(s.end - s.start)
        if is_fight:
            state = ('in combat' if not f.over(self.now()) else f'ended {fmt_dur(self.now() - f.end)} ago'
                     if v[0] == 'live' else f'ended {fmt_t(f.end, "%H:%M:%S")}')
            title = f.target or p.fight_title(f)
            sub = f'{fmt_t(f.start)}  ·  {state}  ·  {plural(f.mobs, "mob")}: {", ".join(dict.fromkeys(f.kills)) or "—"}'
            chart = (p.dps_series(f), False, 'Group DPS over time (5 s)')
            loot = [x for x in s.loot if f.start <= x[0] <= f.end + FIGHT_GAP + 30]
        else:
            title = ('Current session' if v[0] == 'cur' else 'Session') + f'  ·  {fmt_t(s.start, "%a %b %d %H:%M")}'
            sub = f'{played} played  ·  {plural(len(fights), "fight")}  ·  ' + (', '.join(s.zones) or 'no zone seen')
            chart = ([p.fight_damage(x) / x.duration for x in fights], True, 'Group DPS per fight')
            loot = s.loot
        tiles = {
            'duration': (fmt_dur(dur), 'in combat' if is_fight else f'of {played} played'),
            'damage': (short(dmg), f'{plural(len(rows), "player")} & pets'),
            'dps': (f'{dmg / dur:,.0f}', 'whole group'),
            'my_dps': (f'{me[2]:,.0f}' if me else '0', f'{me[3]:.0f}% of group' if me else ''),
            'healing': (short(heal), f'you {short(mine)}'),
            'hps': (f'{heal / dur:,.0f}', f'you {mine / dur:,.0f}'),
            'taken': (short(taken), f'you {short(me[5]) if me else 0}'),
            'top_hit': (f'{top[0]:,}' if top else '—', f'{top[1]} · {top[2]}' if top else ''),
            'mobs': (str(f.mobs if is_fight else len(f.kills)), 'this fight' if is_fight else 'killed'),
            'xp': (f'{f.xp:.2f}%', 'this fight' if is_fight else 'this session'),
            'xp_hr': (f'{s.xp / hours:.1f}%' if hours >= 0.1 else '—', 'session rate'),
            'plat': (f'{s.copper / 1000:,.1f}', 'looted this session'),
            'avoid': self.avoid_tile(p.avoidance(f, p.me)),
        }
        abilities = [(r, p.fight_abilities(f, r[0])) for r in rows]
        defense = [(r[0], p.avoidance(f, r[0]), p.avoidance(f, r[0], False)) for r in rows]
        return title, sub, tiles, chart, (dur, abilities), loot, defense

    @staticmethod
    def avoid_tile(a):
        if not a['swings']:
            return '—', 'no melee at you'
        pct = {k: 100 * a[k] / a['swings'] for k in AVOIDED}
        return (f'{sum(pct.values()):.0f}%',
                f'miss {pct["miss"]:.0f} · parry {pct["parry"]:.0f} · block {pct["block"]:.0f} · riposte {pct["riposte"]:.0f} · dodge {pct["dodge"]:.0f}')

    def refresh(self):
        if not self.parser:
            return
        with self.lock:
            snap = self.snapshot()
        if not snap:
            self.title.config(text='Waiting for a fight…')
            return
        title, sub, tiles, chart, (dur, abilities), loot, defense = snap
        self.title.config(text=title)
        self.subtitle.config(text=sub)
        for key, (value, small) in tiles.items():
            if key in self.tiles:
                self.tiles[key][1].config(text=value)
                self.tiles[key][2].config(text=small)
        self.chart.set(*chart)
        self.breakdown.fill(dur, abilities)
        tv = self.defense
        tv.delete(*tv.get_children())
        for gid, text, pick in (('in', 'Attacks on you & your group', 1), ('out', 'Your group\'s attacks on mobs', 2)):
            tv.insert('', 'end', iid=gid, text=text, open=True, tags=('actor',))
            for row in defense:
                a = row[pick]
                if a['swings']:
                    n = a['swings']
                    tv.insert(gid, 'end', text='  ' + row[0], values=(
                        f'{n:,}', f'{100 * a["hits"] / n:.1f}', *(f'{100 * a[k] / n:.1f}' for k in AVOIDED)))
        self.loot.delete('1.0', 'end')
        self.loot.insert('end', '\n'.join(f'{fmt_t(t)}  {item}  —  {corpse}' for t, item, corpse in loot)
                         or 'No loot.')

    def overlay_data(self):
        """Live-fight data for the overlay. Call under the lock."""
        p, f = self.parser, self.parser.fight
        if not (f and p.live):
            return None
        s = p.sessions[f.sess]
        sm = merge(p.session_fights(f.sess))
        dur = f.duration

        mine, heal = p.healing(f)
        hours = (s.end - s.start) / 3600
        info = {
            'top_mob': p.top_hit(f, f.target), 'top_fight': p.top_hit(f), 'top_session': p.top_hit(sm),
            'heal': (mine, heal, heal / dur),
            'procs': p.procs(f, p.me)[:4],
            'xp': (f.xp, s.xp, s.xp / hours if hours >= 0.1 else None),
            'defense': p.avoidance(f, p.me),
        }
        head = (f'{f.target or p.fight_title(f)}  {fmt_dur(dur)}' + ('  (ended)' if f.over(self.now()) else '')
                + f'  ·  {plural(f.mobs, "mob")}  ·  {s.kills} kills')
        return {'head': head, 'dur': dur, 'rows': p.fight_table(f), 'info': info}

    def tick(self):
        try:
            self._tick()
        except Exception:
            log.exception('UI update failed')
        self.root.after(1000, self.tick)   # always reschedule, or the dashboard would freeze

    def _tick(self):
        p = self.parser
        if p:
            with self.lock:
                new_f = [(i, f.sess, fmt_t(f.start, '%H:%M'), fmt_dur(f.duration), f.mobs, p.fight_title(f))
                         for i, f in enumerate(p.fights[self.n_fights:], self.n_fights)]
                first = max(self.n_sess - 1, 0)
                last = len(p.sessions) - 1
                new_s = [(i, fmt_t(s.start, '%a %b %d  %H:%M'), fmt_dur(s.end - s.start), s.kills,
                          bool(s.fights) or i == last) for i, s in enumerate(p.sessions[first:], first)]
                ov = self.overlay and self.overlay_data()
                ep = self.epic and self.epic_data()
                lines, is_live = p.lines, p.live
            for i, when, length, kills, keep in new_s:   # login blips with no fights stay hidden
                iid = f's{i}'
                if not keep:
                    if self.side.exists(iid):
                        self.side.delete(iid)
                elif self.side.exists(iid):
                    self.side.item(iid, values=(length, kills))
                else:
                    self.side.insert('', 2, iid=iid, text=when, values=(length, kills), tags=('session',))
            self.n_sess = first + len(new_s)
            for i, si, when, length, mobs, title in new_f:
                self.side.insert(f's{si}', 0, iid=f'f{i}', text=f'{when}  {title}', values=(length, mobs))
            self.n_fights += len(new_f)
            if self.overlay:
                self.overlay.me, self.overlay.icon = p.me, self.icons.get
                self.overlay.update(ov)
            if self.epic:
                self.epic.class_icon, self.epic.item_icon = self.icons.class_icon, self.icons.item_icon
                self.epic.update(ep)
            qd = {'char': os.path.basename(self.path)[6:-4], 'classes': [epic.CLASSES[a] for a in p.classes if a in epic.CLASSES]}
            self.exports.refresh()
            qd['exports'] = (self.exports.ach_mtime, self.exports.fac_mtime)   # redraw the overlay when they change
            self.quest_tab.set_char(qd['char'], qd['classes'], self.exports)
            if self.quest_ov:
                self.quest_ov.exports = self.exports
                self.quest_ov.update(qd)
            if self.view[0] in ('live', 'cur') or not hasattr(self, '_shown'):
                self.refresh()
                self._shown = True
            mode = 'LIVE — watching for new lines' if is_live else 'loading…'
            errs = f'  ·  ⚠ {applog.errors.count} error(s), see Logs' if applog.errors.count else ''
            self.status.config(text=f'{os.path.basename(self.path)}  ·  {p.me}  ·  {lines:,} lines  ·  '
                                    f'{self.n_fights:,} fights  ·  {mode}{errs}',
                               foreground='#e06c5a' if errs else DIM)


def default_log():
    """Newest eqlog_*.txt in the folder of the last log opened, else in LOG_DIR."""
    last = os.path.dirname(load_cfg().get('last_log', ''))
    logs = glob.glob(os.path.join(last, 'eqlog_*.txt')) if last else []
    logs = logs or glob.glob(os.path.join(LOG_DIR, 'eqlog_*.txt'))
    return max(logs, key=os.path.getmtime) if logs else None


if __name__ == '__main__':
    applog.setup(load_cfg().get('log_level', 'INFO'))
    log.info('Starting v%s (Python %s)', __version__, sys.version.split()[0])
    root = tk.Tk()
    applog.hook_tk(root)
    path = sys.argv[1] if len(sys.argv) > 1 else default_log()
    if not path:
        log.warning('No eqlog_*.txt found in %s or the last folder used; asking', LOG_DIR)
    App(root, path)
    root.mainloop()
