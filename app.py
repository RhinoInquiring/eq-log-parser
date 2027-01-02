"""EQ Legends log parser: dashboard of the current fight / session, with every past session and fight
browsable from the sidebar, plus the in-game overlay. Usage: pyw app.py [logfile]"""
import glob
import re
import os
import sqlite3
import sys
import threading
import time
import webbrowser
import tkinter as tk
from collections import deque
from datetime import datetime
from tkinter import filedialog, messagebox, ttk

import aas
import alerts
import applog
import bankui
from applog import log
from charts import REST, TAKEN, YOU, BarList, Timeline
from eqlog import FIGHT_GAP, STEP, Parser, Session, merge, player_from_path
from icons import Icons
import dbtab
import epic
import factions
import itemread
import itemtab
import link
import lookup
import mobdb
import questalert
import raids
import search
import catalog
import quests
import resume
import share
import spellread
import timers
import update
from helpdoc import TABS, open_help
from overlay import CustomizeWindow, EpicOverlay, Overlay, QuestOverlay, load_cfg, save_cfg, short

__version__ = '0.15.0'
LOG_DIR = r'D:\EverQuest Legends\Logs'
BREAK_COLS = ('Damage', 'DPS', '%', 'Hits', 'Max', 'Crit %', 'Avg', 'Proc %', 'Healing', 'Taken')
BREAK_W = (85, 60, 45, 50, 65, 55, 60, 55, 75, 75)

BG, PANEL, FG, DIM, ACCENT, SEL, LINE = '#1b1d23', '#23262e', '#d7dae0', '#8a909c', '#e0a84e', '#3a4152', '#30343e'
FONT = 'Segoe UI'

# dashboard tiles: key -> label. Right-click the tile row to pick which ones show.
TILES = {
    'duration': 'Combat time', 'damage': 'Damage', 'dps': 'Group DPS', 'my_dps': 'Your DPS',
    'healing': 'Healing', 'overheal': 'Your overheal', 'hps': 'Group HPS', 'taken': 'Taken', 'avoid': 'Avoidance', 'top_hit': 'Top hit',
    'mobs': 'Mobs', 'xp': 'Experience', 'xp_hr': 'XP / hour', 'aa': 'AA points', 'plat': 'Platinum',
}
DEFAULT_TILES = ['duration', 'damage', 'dps', 'my_dps', 'healing', 'taken', 'avoid', 'top_hit', 'mobs', 'xp_hr']
DEF_COLS = ('Swings', 'Hit %', 'Miss %', 'Dodge %', 'Parry %', 'Block %', 'Riposte %', 'Absorb %')
AVOIDED = ('miss', 'dodge', 'parry', 'block', 'riposte', 'absorb')
PINS = ('live', 'cur', 'all', 'zones')   # sidebar rows above the sessions


def zone_base(zone):
    """Instance names -> their base zone: 'Kedge Keep - Solo 1 (Awakened)', 'The Ruins of Sebilis 4 (Refined)'."""
    return re.sub(r'( - .*|( \d+)? \([^)]*\))$', '', zone)
TAKEN_COLS = ('Damage', '%', 'Hits', 'Max', 'Avg', 'Avoided', 'Avoid %')
HEAL_COLS = ('Healing', '%', 'Casts', 'Avg', 'Over %')
SETUP_COLS = ('Fights', 'Combat time', 'Damage', 'DPS', 'Taken / s', 'Avoid %', 'Melee hits', 'Procs', 'Spellblade %',
              'Weapon procs %')


def dark_theme(root):
    root.configure(bg=BG)
    st = ttk.Style(root)
    st.theme_use('clam')
    st.configure('.', background=BG, foreground=FG, fieldbackground=PANEL, bordercolor=LINE,
                 lightcolor=BG, darkcolor=BG, troughcolor=BG, focuscolor=SEL, font=(FONT, 10))
    st.configure('Treeview', background=PANEL, fieldbackground=PANEL, foreground=FG, rowheight=22, borderwidth=0)
    st.map('Treeview', background=[('selected', SEL)], foreground=[('selected', '#ffffff')])
    st.configure('Roomy.Treeview', rowheight=30)
    st.configure('Section.TLabel', foreground=DIM, font=(FONT, 9, 'bold'))
    st.configure('Treeview.Heading', background=BG, foreground=DIM, relief='flat', font=(FONT, 9, 'bold'))
    st.map('Treeview.Heading', background=[('active', LINE)])
    st.configure('TNotebook', background=BG, borderwidth=0)
    st.configure('TNotebook.Tab', background=BG, foreground=DIM, padding=(14, 5), borderwidth=0)
    st.map('TNotebook.Tab', background=[('selected', PANEL)], foreground=[('selected', ACCENT)])
    st.configure('TButton', background=PANEL, foreground=FG, borderwidth=1, padding=(10, 3))
    st.map('TButton', background=[('active', SEL)])
    st.configure('Vertical.TScrollbar', background=PANEL, arrowcolor=DIM, borderwidth=0)
    st.map('Vertical.TScrollbar', background=[('active', SEL)])
    st.configure('Horizontal.TProgressbar', background=ACCENT, troughcolor=BG, bordercolor=LINE, lightcolor=ACCENT, darkcolor=ACCENT)
    st.configure('TCheckbutton', background=BG, foreground=FG, indicatorbackground=PANEL, indicatorforeground=ACCENT)
    st.map('TCheckbutton', background=[('active', BG)], foreground=[('disabled', '#5a606c')], indicatorbackground=[('selected', PANEL)])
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
    st.configure('StatusBar.TFrame', background=PANEL)
    st.configure('StatusBar.TLabel', background=PANEL, foreground=DIM, font=(FONT, 9))
    st.configure('TMenubutton', background=PANEL, foreground=FG, arrowcolor=FG, padding=(10, 3))
    st.map('TMenubutton', background=[('active', SEL)], foreground=[('disabled', DIM)])
    st.configure('Tile.TFrame', background=PANEL)
    st.configure('TileLabel.TLabel', background=PANEL, foreground=DIM, font=(FONT, 9))
    st.configure('TileValue.TLabel', background=PANEL, foreground=FG, font=(FONT, 15, 'bold'))
    st.configure('Crumb.TLabel', foreground='#7fb2ff', font=(FONT, 9))
    # Combat pages: the notebook's own tabs are hidden; a row of these sits at the top of the area instead
    st.layout('Pages.TNotebook.Tab', [])
    st.configure('Pages.TNotebook', background=BG, borderwidth=0, tabmargins=0)
    st.configure('Page.Toolbutton', background=BG, foreground=DIM, padding=(16, 6), borderwidth=0, relief='flat',
                 font=(FONT, 10))
    st.map('Page.Toolbutton', background=[('selected', PANEL), ('active', LINE)],
           foreground=[('selected', ACCENT), ('active', FG)])
    st.configure('Version.Toolbutton', background=PANEL, foreground=FG, padding=(10, 3), borderwidth=1, relief='flat',
                 font=(FONT, 9))
    st.map('Version.Toolbutton', background=[('selected', SEL), ('active', LINE)], foreground=[('selected', ACCENT)])
    st.configure('CrumbHere.TLabel', foreground=DIM, font=(FONT, 9))
    st.configure('TileSub.TLabel', background=PANEL, foreground=DIM, font=(FONT, 8))


def fmt_t(t, fmt='%Y-%m-%d %H:%M:%S'):
    return datetime.fromtimestamp(t).strftime(fmt)


def fmt_dur(s):
    s = int(s)
    return f'{s // 3600}:{s // 60 % 60:02}:{s % 60:02}' if s >= 3600 else f'{s // 60}:{s % 60:02}'


def mob_list(kills, n=6):
    names = list(dict.fromkeys(kills))
    return ', '.join(names[:n]) + (f' +{len(names) - n} more' if len(names) > n else '') if names else '—'


def plural(n, word):
    return f'{n} {word}{"s" * (n != 1)}'


def make_tree(parent, cols, widths, first=None):
    """Treeview + scrollbar. `first` = (heading, width) shows the tree column for nested rows."""
    frame = ttk.Frame(parent)
    tv = ttk.Treeview(frame, columns=cols, show='tree headings' if first else 'headings', selectmode='browse')
    if first:
        tv.heading('#0', text=first[0], anchor='w')
        tv.column('#0', width=first[1], minwidth=first[1] * 3 // 4, stretch=True)
    for c, w in zip(cols, widths):
        side = 'w' if w >= 120 else 'e'   # the heading sits over its values
        tv.heading(c, text=c, anchor=side)
        tv.column(c, width=w, anchor=side, stretch=w >= 120)
    tv.tag_configure('actor', background='#2b2f39', foreground=ACCENT, font=(FONT, 10, 'bold'))
    tv.tag_configure('heal', foreground='#7fc98f')
    tv.tag_configure('target', foreground=DIM)
    tv.tag_configure('session', foreground=ACCENT, font=(FONT, 10, 'bold'))
    tv.tag_configure('visit', foreground='#c9b48a')
    tv.tag_configure('zone', foreground=FG)
    tv.tag_configure('pin', foreground='#7fb2ff', font=(FONT, 10, 'bold'))
    sb = ttk.Scrollbar(frame, orient='vertical', command=tv.yview)
    tv.configure(yscrollcommand=sb.set)
    sb.pack(side='right', fill='y')   # before the table, or a narrow window has no room left for it
    tv.pack(side='left', fill='both', expand=True)
    return frame, tv


class Breakdown:
    """Player/pet rows -> their skills and attacks -> targets hit. Remembers what was opened/closed.
    A closed row gets its children only when opened (thousands of rows are slow to insert)."""

    def __init__(self, parent, icon):
        self.frame, self.tv = make_tree(parent, BREAK_COLS, BREAK_W, ('Player / skill / target', 240))
        self.icon, self.state = icon, {}   # iid -> open?
        self.lazy = {}                     # iid -> function that inserts its children
        self.tv.bind('<<TreeviewOpen>>', lambda e: self._opened(self.tv.focus()))
        self.tv.bind('<<TreeviewClose>>', lambda e: self.state.__setitem__(self.tv.focus(), False))

    def _opened(self, iid):
        self.state[iid] = True
        fill = self.lazy.pop(iid, None)
        if fill:
            self.tv.delete(*self.tv.get_children(iid))
            fill()

    def _later(self, iid, is_open, fill):
        """Fill iid now if it shows open, else when it is opened."""
        if is_open:
            fill()
        else:
            self.tv.insert(iid, 'end', text='…')   # placeholder, so the row shows its arrow
            self.lazy[iid] = fill

    def fill(self, dur, rows, open_first=3):
        """open_first: players shown open unless closed before (the rest start closed)."""
        tv = self.tv
        top = tv.yview()[0]
        tv.delete(*tv.get_children())
        self.lazy = {}
        for i, ((name, dmg, dps, pct, heal, taken), abilities) in enumerate(rows):
            pid = 'a:' + name
            is_open = self.state.get(pid, i < open_first)
            tv.insert('', 'end', iid=pid, text=name, open=is_open, tags=('actor',),
                      values=(f'{dmg:,}', f'{dps:,.0f}', f'{pct:.0f}', '', '', '', '', '', f'{heal:,}', f'{taken:,}'))
            self._later(pid, is_open, lambda pid=pid, dmg=dmg, abilities=abilities: self._skills(pid, dur, dmg, abilities))
        tv.yview_moveto(top)

    def _skills(self, pid, dur, dmg, abilities):
        tv = self.tv
        for ab, total, hits, mx, crit, avg, proc, targets in abilities:
            if ab.startswith('Heal: '):
                tv.insert(pid, 'end', text=' ' + ab[6:], image=self.icon(ab[6:]), tags=('heal',),
                          values=('', '', '', hits, '', '', f'{avg:,.0f}', '', f'{total:,}', ''))
                continue
            aid = f'{pid}|{ab}'
            is_open = self.state.get(aid, False)
            tv.insert(pid, 'end', iid=aid, text=' ' + ab, image=self.icon(ab), open=is_open,
                      values=(f'{total:,}', f'{total / dur:,.0f}', f'{100 * total / dmg:.0f}' if dmg else '',
                              hits, f'{mx:,}', f'{crit:.0f}', f'{avg:,.0f}',
                              '' if proc is None else f'{proc:.1f}', '', ''))
            if len(targets) > 1 or targets and not hits:   # no hits = a linked player's, which says only this
                self._later(aid, is_open, lambda aid=aid, total=total, targets=targets: [
                    tv.insert(aid, 'end', text='   ' + tgt, tags=('target',), values=(
                        f'{t_total:,}', '', f'{100 * t_total / total:.0f}', t_hits, f'{t_max:,}', '',
                        f'{t_total / t_hits:,.0f}' if t_hits else '', '', '', '')) for tgt, t_total, t_hits, t_max in targets])


class PlayerReview:
    """One player's metrics for the sidebar's selection (a fight, a session, all sessions), optionally
    only against one mob: summary tiles, then tabs for damage done, damage taken & defense, healing."""
    STATS = (('dmg', 'Damage'), ('dps', 'DPS'), ('share', 'Share of group'), ('top', 'Top hit'),
             ('hit', 'Your melee hit %'), ('taken', 'Damage taken'), ('tps', 'Taken / s'), ('avoid', 'Avoidance'),
             ('heal', 'Healing done'), ('time', 'Combat time'))

    def __init__(self, parent, icon, on_change):
        self.icon = icon
        self.frame = f = ttk.Frame(parent, padding=(0, 8, 0, 0))
        bar = ttk.Frame(f)
        bar.pack(fill='x')
        ttk.Label(bar, text='Player').pack(side='left')
        self.player = ttk.Combobox(bar, state='readonly', width=22)
        self.player.pack(side='left', padx=(6, 16))
        ttk.Label(bar, text='Mob').pack(side='left')
        self.mob = ttk.Combobox(bar, state='readonly', width=34)
        self.mob.pack(side='left', padx=(6, 16))
        self.scope = ttk.Label(bar, style='Status.TLabel')
        self.scope.pack(side='left')
        for cb in (self.player, self.mob):
            cb.bind('<<ComboboxSelected>>', lambda e: on_change())

        grid = ttk.Frame(f)
        grid.pack(fill='x', pady=8)
        self.stats = {}
        for i, (key, label) in enumerate(self.STATS):
            t = ttk.Frame(grid, style='Tile.TFrame', padding=(10, 6))
            t.grid(row=i // 5, column=i % 5, sticky='nsew', padx=(0, 6), pady=(0, 6))
            grid.columnconfigure(i % 5, weight=1, uniform='stat')
            ttk.Label(t, text=label, style='TileLabel.TLabel').pack(anchor='w')
            v, sub = ttk.Label(t, text='—', style='TileValue.TLabel', font=(FONT, 13, 'bold')), ttk.Label(t, style='TileSub.TLabel')
            v.pack(anchor='w')
            sub.pack(anchor='w')
            self.stats[key] = (v, sub)

        self.pages = nb = ttk.Notebook(f)
        nb.pack(fill='both', expand=True)
        # damage done: skills -> targets
        self.done = Breakdown(nb, icon)
        nb.add(self.done.frame, text='Damage done')
        # damage taken & defense: avoidance summary over the mobs -> their attacks
        page = ttk.Frame(nb, padding=(0, 6, 0, 0))
        nb.add(page, text='Damage taken & defense')
        self._head(page, 'MELEE OUTCOMES')
        fr, self.defense = make_tree(page, ('Swings', 'Hit') + tuple(k.capitalize() for k in AVOIDED),
                                     (70,) + (105,) * (1 + len(AVOIDED)), ('Direction', 200))
        self.defense.configure(height=2)
        fr.pack(fill='x', pady=(0, 8))
        self._head(page, 'DAMAGE TAKEN FROM MOBS')
        fr, self.taken = make_tree(page, TAKEN_COLS, (85, 45, 60, 60, 55, 70, 65), ('Mob / attack', 260))
        fr.pack(fill='both', expand=True)
        # healing: done (spell -> target) | received (healer -> spell)
        page = ttk.PanedWindow(nb, orient='horizontal')
        nb.add(page, text='Healing')
        self.heal_done, self.heal_got = (self._heal_tree(page, head, first) for head, first in
                                         (('HEALING DONE', 'Spell / target'), ('HEALING RECEIVED', 'Healer / spell')))
        # stance & invocation: your numbers per stance -> invocation the fights ran in
        page = ttk.Frame(nb, padding=(0, 6, 0, 0))
        nb.add(page, text='Stance & invocation')
        self.setup_note = ttk.Label(page, style='Status.TLabel', wraplength=900, justify='left')
        self.setup_note.pack(anchor='w', pady=(0, 4))
        fr, self.setups = make_tree(page, SETUP_COLS, (55, 90, 80, 60, 65, 65, 80, 60, 105, 110),
                                    ('Stance / invocation / proc', 250))
        fr.pack(fill='both', expand=True)

    @staticmethod
    def _head(parent, text):
        ttk.Label(parent, text=text, style='Status.TLabel', font=(FONT, 9, 'bold')).pack(anchor='w', pady=(0, 2))

    def _heal_tree(self, panes, head, first):
        box = ttk.Frame(panes, padding=(0, 6, 6, 0))
        panes.add(box, weight=1)
        self._head(box, head)
        fr, tv = make_tree(box, HEAL_COLS, (72, 36, 50, 50, 54), (first, 150))
        fr.pack(fill='both', expand=True)
        return tv

    def choice(self):
        """(player, mob or None) picked."""
        mob = self.mob.get()
        return self.player.get(), (None if not mob or mob.startswith('All mobs') else mob)

    def fill(self, d):
        players, me = d['players'], self.player.get()
        self.player['values'] = players
        if me not in players:
            self.player.set(d['me'] if d['me'] in players else players[0] if players else '')
        mobs = [f'All mobs ({len(d["mobs"])})'] + d['mobs']
        self.mob['values'] = mobs
        if self.mob.get() not in mobs:
            self.mob.set(mobs[0])
        self.scope.config(text=d['scope'])
        for key, (value, sub) in d['stats'].items():
            self.stats[key][0].config(text=value)
            self.stats[key][1].config(text=sub)
        self.done.fill(d['dur'], d['done'], open_first=1)
        self._fill_defense(d['player'], d['inc'], d['out'])
        self._fill_taken(d['taken'])
        for tv, rows, icon_col in ((self.heal_done, d['heal_done'], 0), (self.heal_got, d['heal_got'], 1)):
            self._fill_heal(tv, rows, icon_col)
        self._fill_setups(d)

    def _fill_setups(self, d):
        tv, rows = self.setups, d['setups']
        top = tv.yview()[0]
        opened = {i for i in tv.get_children() if tv.item(i, 'open')} | {
            k for i in tv.get_children() for k in tv.get_children(i) if tv.item(k, 'open')}
        first = not tv.get_children()
        tv.delete(*tv.get_children())
        if d['player'] != d['me']:
            self.setup_note.config(text=f'The log only shows your own stance and invocation, not {d["player"]}\'s.')
            return
        self.setup_note.config(text='Your numbers per stance and invocation (the game logs each switch). "?" = before '
                                    'the log shows one; a fight with a switch in it counts as "switched mid-fight". '
                                    'Spellblade % = hits of a spell you nuke with that no cast of yours led to, per '
                                    'melee hit, ± its 95% range; weapon procs % = other spell procs (weapon, Vampiric '
                                    'Embrace...). Spellblade is split by the gem-1 spell its procs show ("no proc '
                                    'seen": gem 1 may hold a spell that does no damage). Open a row for each spell that '
                                    'hit with no cast of yours, per 100 melee hits. Whole fights: the Mob filter does '
                                    'not apply here.')
        pct = lambda n, hits: f'{100 * n / hits:.2f} ±{196 * ((n / hits) * (1 - n / hits) / hits) ** 0.5:.2f}' if hits else '—'

        def cells(n, t, dmg, taken, sw, av, hits, blade, weapon, *_):
            return (f'{n:,}', fmt_dur(t), short(dmg), f'{dmg / max(1, t):,.0f}', f'{taken / max(1, t):,.0f}',
                    f'{100 * av / sw:.0f}' if sw else '—', f'{hits:,}', f'{blade + weapon:,}', pct(blade, hits),
                    f'{100 * weapon / hits:.1f}' if hits else '—')
        stances = {}
        for r in rows:
            stances.setdefault(r[0], []).append(r)
        for st, rs in sorted(stances.items(), key=lambda x: -sum(r[3] for r in x[1])):
            tot = [sum(r[i] for r in rs) for i in range(2, 11)]
            sid = tv.insert('', 'end', iid=f's|{st}', text=st, tags=('actor',), values=cells(*tot),
                            open=f's|{st}' in opened or first and len(stances) <= 3)
            for r in rs:
                iid = f'i|{st}|{r[1]}'
                tv.insert(sid, 'end', iid=iid, text='   ' + r[1], values=cells(*r[2:]), open=iid in opened)
                for sp, n in sorted(r[11].items(), key=lambda x: -x[1]):   # each proc spell, per 100 melee hits
                    blade = sp in d['blade']
                    tv.insert(iid, 'end', text=f'  {sp}' + ('  (Spellblade)' if blade else ''), image=self.icon(sp),
                              tags=('heal',) if blade else ('target',),
                              values=('',) * 7 + (f'{n:,}', pct(n, r[8]) if blade else '',
                                                  '' if blade else (f'{100 * n / r[8]:.2f}' if r[8] else '—')))
        if not rows:
            tv.insert('', 'end', text='No fights here.', tags=('target',))
        tv.yview_moveto(top)

    def _fill_defense(self, player, inc, out):
        tv = self.defense
        tv.delete(*tv.get_children())
        for text, a in ((f'Mobs swinging at {player}', inc), (f'{player} swinging at mobs', out)):
            n = a['swings']
            cell = lambda k: f'{a[k]:,} ({100 * a[k] / n:.0f}%)' if n and a[k] else '—'
            tv.insert('', 'end', text=text, tags=('actor',), values=(f'{n:,}', cell('hits'), *map(cell, AVOIDED)))

    def _fill_taken(self, taken):
        tv, total = self.taken, sum(r[1] for r in taken) or 1
        top = tv.yview()[0]
        tv.delete(*tv.get_children())
        for mob, dmg, hits, mx, avoided, attacks in taken:
            swings = hits + avoided
            mid = tv.insert('', 'end', text=mob, tags=('actor',), open=len(taken) == 1, values=(
                f'{dmg:,}', f'{100 * dmg / total:.0f}', f'{hits:,}', f'{mx:,}', f'{dmg / hits:,.0f}' if hits else '',
                f'{avoided:,}', f'{100 * avoided / swings:.0f}' if swings else ''))
            for ab, a_dmg, a_hits, a_max in attacks:
                tv.insert(mid, 'end', text=' ' + ab, image=self.icon(ab), values=(
                    f'{a_dmg:,}', f'{100 * a_dmg / dmg:.0f}' if dmg else '', f'{a_hits:,}', f'{a_max:,}',
                    f'{a_dmg / a_hits:,.0f}', '', ''))
        if not taken:
            tv.insert('', 'end', text='No damage taken from mobs here.', tags=('target',))
        tv.yview_moveto(top)

    def _fill_heal(self, tv, rows, icon_col):
        """rows: [(name, total, casts, overheal, [(sub, total, casts, overheal)])]; icon_col 0 = spells on top, 1 = spells below."""
        total = sum(r[1] for r in rows) or 1
        tv.delete(*tv.get_children())
        pct = lambda amount, over: f'{100 * over / (amount + over):.0f}' if over else ''
        for name, amount, casts, over, subs in rows:
            iid = tv.insert('', 'end', text=' ' + name, tags=('actor',), open=len(rows) <= 3,
                            image=self.icon(name) if icon_col == 0 else '', values=(
                                f'{amount:,}', f'{100 * amount / total:.0f}', f'{casts:,}', f'{amount / casts:,.0f}', pct(amount, over)))
            for sub, s_amount, s_casts, s_over in subs:
                tv.insert(iid, 'end', text='   ' + sub, image=self.icon(sub) if icon_col == 1 else '', tags=('heal',),
                          values=(f'{s_amount:,}', f'{100 * s_amount / amount:.0f}' if amount else '', f'{s_casts:,}',
                                  f'{s_amount / s_casts:,.0f}', pct(s_amount, s_over)))
        if not rows:
            tv.insert('', 'end', text='No healing here.', tags=('target',))


class App:
    def __init__(self, root, path):
        self.root, self.parser, self.stop, self.overlay, self.icons = root, None, None, None, None
        self.epic, self.inventory, self.custom, self.quest_ov, self.search_ov = None, None, None, None, None
        self.progress, self.site_there = quests.Progress(), False
        threading.Thread(target=lookup.keep_loading, daemon=True).start()
        self.lock = threading.Lock()
        self.timer_ov = self.boss_ov = self.alerts_win = self.quest_al = self.item_reader = None
        self.quest_seen = deque(maxlen=20)   # questalert.watch() of new lines, for poll_alerts
        self.alerts = alerts.Alerts()
        self.bank, self.bank_win, self.game_dir = bankui.Watch(), None, ''
        self.db = self.recorder = None   # mob database; None if its file cannot be used
        try:
            self.db = mobdb.connect()
        except sqlite3.Error:
            log.exception('Cannot open the mob database %s', mobdb.DB)
        self.view = ('live',)
        self.tiles_on = load_cfg().get('tiles', DEFAULT_TILES)
        root.title(f'EQ Legends Log Parser {__version__}')
        root.geometry('1400x860')
        dark_theme(root)

        # bottom status bar: log file, character, counts | live state, errors (click opens the app log folder)
        sbar = ttk.Frame(root, style='StatusBar.TFrame', padding=(10, 4))
        sbar.pack(side='bottom', fill='x')
        self.status = ttk.Label(sbar, style='StatusBar.TLabel')
        self.status.pack(side='left')
        self.live = ttk.Label(sbar, style='StatusBar.TLabel')
        self.live.pack(side='right')
        self.errs = ttk.Label(sbar, style='StatusBar.TLabel', foreground='#e06c5a', cursor='hand2')
        self.errs.pack(side='right', padx=(0, 14))
        self.errs.bind('<Button-1>', lambda e: os.startfile(applog.LOG_DIR))

        sections = ttk.Notebook(root, style='Section.TNotebook')   # Combat | Database: NPC, Quests, Items | Player: Factions, AAs, Raids
        sections.pack(fill='both', expand=True)
        # app controls sit on the right of the section tab row
        ctl = ttk.Frame(root)
        ctl.place(in_=sections, relx=1.0, x=-10, y=6, anchor='ne')   # follows the tab row below the update banner
        self.show_dps, self.show_epic, self.show_quest, self.show_timers, self.show_bosses, self.show_qalert, self.show_search = (tk.BooleanVar(value=False) for _ in range(7))
        self.alerts_on, self.show_reader = tk.BooleanVar(value=self.alerts.s['on']), tk.BooleanVar(value=False)
        self.click_through = tk.BooleanVar(value=False)
        ov = ttk.Menubutton(ctl, text='Overlays')
        m = tk.Menu(ov, tearoff=0)
        m.add_checkbutton(label='DPS meter', variable=self.show_dps, command=self.toggle_overlay)
        m.add_checkbutton(label='Epic item tracker', variable=self.show_epic, command=self.toggle_epic)
        m.add_checkbutton(label='Quest tracker', variable=self.show_quest, command=self.toggle_quest)
        m.add_checkbutton(label='EQL Lookup search', variable=self.show_search, command=self.toggle_search)
        m.add_checkbutton(label='Respawn timers', variable=self.show_timers, command=self.toggle_timers)
        m.add_checkbutton(label='Raid bosses left', variable=self.show_bosses, command=self.toggle_bosses)
        m.add_checkbutton(label='Quest alerts (/con, loot, /say lookup, /say ground, /loc)', variable=self.show_qalert, command=self.toggle_qalert)
        m.add_checkbutton(label='Alerts', variable=self.alerts_on, command=self.toggle_alerts)
        m.add_checkbutton(label='Item reader (saves the window of an item or spell)', variable=self.show_reader, command=self.toggle_reader)
        m.add_separator()
        m.add_command(label='What each one does', command=lambda: open_help('overlays.html'))
        m.add_command(label='Customize alerts…', command=self.customize_alerts)
        m.add_command(label='Customize DPS meter…', command=self.customize)
        m.add_checkbutton(label='Click-through (clicks go to the game)', variable=self.click_through,
                          command=lambda: [w.set_click_through(self.click_through.get())
                                           for w in (self.overlay, self.epic, self.quest_ov, self.timer_ov, self.boss_ov, self.quest_al) if w])
        ov['menu'] = m
        ov.pack(side='left')
        self.bank_on = tk.BooleanVar(value=load_cfg().get('bank_watch', False))
        bk = ttk.Menubutton(ctl, text='Bank')
        m = tk.Menu(bk, tearoff=0)
        m.add_command(label='Install the big bank window…', command=self.choose_bank)
        m.add_checkbutton(label='Keep it fitted to my bags', variable=self.bank_on, command=self.toggle_bank)
        m.add_separator()
        self.bank_size = tk.StringVar(value='auto')   # load() sets the real one, it needs the game folder
        for value, label in (('auto', 'Slot size: auto, from your resolution'), ('30', 'Slot size: 30 pixels'), ('40', 'Slot size: 40 pixels')):
            m.add_radiobutton(label=label, value=value, variable=self.bank_size, command=self.resize_bank)
        bk['menu'] = m
        bk.pack(side='left', padx=(6, 0))
        self.link, self.link_win = link.Link(self), None
        self.link_btn = ttk.Button(ctl, text='Link players', command=self.link_players)
        self.link_btn.pack(side='left', padx=(6, 0))
        if (c := load_cfg().get('link', {})).get('on'):
            self.link.start(c.get('code', ''))
        self.share, self.share_win = share.Share(self), None
        self.share_btn = ttk.Button(ctl, text='Share data', command=self.share_data)
        self.share_btn.pack(side='left', padx=(6, 0))
        if share.begin(self.share):
            root.after(500, lambda: self.share_data(True))
        ttk.Button(ctl, text='Open log…', command=self.open).pack(side='left', padx=(6, 0))
        self.updates = tk.StringVar(value=update_mode(load_cfg()))
        up = ttk.Menubutton(ctl, text='Updates')
        m = tk.Menu(up, tearoff=0)
        for value, label in (('auto', 'Install by themselves, at the next start'), ('ask', 'Ask me first'), ('off', 'Do not look for them')):
            m.add_radiobutton(label=label, value=value, variable=self.updates, command=self.set_updates)
        up['menu'] = m
        up.pack(side='left', padx=(6, 0))
        ttk.Button(ctl, text='App logs', command=lambda: os.startfile(applog.LOG_DIR)).pack(side='left', padx=(6, 0))
        ttk.Button(ctl, text='Help', command=self.help).pack(side='left', padx=(6, 0))
        self.sections = sections
        self.banner, self.updating, self.update_ready, self.restart = None, False, None, False
        # strip across the top while a log is read; load_bar() shows it
        self.loading, self.load_bar_id, self.read_part = ttk.Frame(root, style='Tile.TFrame', padding=(14, 10)), None, None
        self.load_text = ttk.Label(self.loading, background=PANEL, foreground=ACCENT, font=(FONT, 11, 'bold'))
        self.load_text.pack(anchor='w', pady=(0, 6))
        self.load_prog = ttk.Progressbar(self.loading, maximum=1)
        self.load_prog.pack(fill='x')
        root.after(1000, self.show_updated)
        root.after(3000, self.check_update)
        combat = ttk.Frame(sections)
        sections.add(combat, text='Combat')
        self.data_tabs, self.player_tabs = ttk.Notebook(sections), ttk.Notebook(sections)
        sections.add(self.data_tabs, text='Database')
        sections.add(self.player_tabs, text='Player')
        data, player = self.data_tabs, self.player_tabs
        self.quest_tab = quests.QuestTab(data, self.progress, self.quests_changed, make_tree)
        self.db_tab = dbtab.DatabaseTab(data, make_tree, self.lock)
        data.add(self.db_tab.frame, text='NPC')
        data.add(self.quest_tab.frame, text='Quests')
        self.item_tab = itemtab.ItemTab(data, make_tree, self.lock, self.quest_tab.copy_way)
        data.add(self.item_tab.frame, text='My items')
        self.spell_tab = spellread.SpellTab(data, make_tree, self.lock)
        data.add(self.spell_tab.frame, text='Spells read')
        self.db_tab.copy = self.quest_tab.copy_way
        self.db_tab.open_item = self.quest_tab.catalog.open_item = self.open_item
        self.quest_tab.catalog.open_quest = self.open_quest
        self.fac_tab = factions.FactionTab(player, make_tree, self.lock, self.open_quest, self.quest_tab.copy_way)
        player.add(self.fac_tab.frame, text='Factions')
        self.aa_tab = aas.AATab(player, make_tree, self.lock, self.quest_tab.copy_way)
        player.add(self.aa_tab.frame, text='AAs')
        self.raid_tab = raids.RaidTab(player, make_tree, self.lock, self.quest_tab.copy_way)
        player.add(self.raid_tab.frame, text='Raids')
        self.fill_tabs = lambda: None   # gives the tab on screen its data; set by _tick
        for nb in (sections, data, player):
            nb.bind('<<NotebookTabChanged>>', lambda e: root.after_idle(lambda: self.fill_tabs()))   # not only at the next tick
        body = ttk.PanedWindow(combat, orient='horizontal')
        body.pack(fill='both', expand=True)
        fr, self.side = make_tree(body, ('Length', 'Kills'), (60, 45), ('Sessions & fights', 235))
        body.add(fr, weight=0)
        self.side.insert('', 'end', iid='live', text='●  Current fight', tags=('pin',))
        self.side.insert('', 'end', iid='cur', text='●  Current session', tags=('pin',))
        self.side.insert('', 'end', iid='all', text='●  All sessions', tags=('pin',))
        self.side.insert('', 'end', iid='zones', text='●  Zones', tags=('pin',))
        self.zone_ids = {}   # sidebar iid -> (zone or base zone, is a base row with its instances)
        self.side.selection_set('live')
        self.side.bind('<<TreeviewSelect>>', lambda e: self.select())

        dash = ttk.Frame(body, padding=(12, 6))
        body.add(dash, weight=1)
        self.pagebar = ttk.Frame(dash)   # Overview | Players | Loot | Defense | Player review (filled below)
        self.pagebar.pack(fill='x', pady=(0, 8))
        self.page = tk.IntVar(value=0)
        self.crumbs = ttk.Frame(dash)   # All sessions › session › fight, each clickable to go back up
        self.crumbs.pack(anchor='w')
        self._crumbs = None
        self.title = ttk.Label(dash, style='Title.TLabel', text='Waiting for a fight…')
        self.title.pack(anchor='w')
        self.subtitle = ttk.Label(dash, style='Status.TLabel', justify='left')
        self.subtitle.pack(fill='x', pady=(0, 8))
        self.subtitle.bind('<Configure>', lambda e: self.subtitle.config(wraplength=max(200, e.width - 4)))
        self.tile_row = ttk.Frame(dash)
        self.tile_row.pack(fill='x')
        self.tile_row.bind('<Button-3>', self.tile_menu)
        self.tile_row.bind('<Configure>', lambda e: self.layout_tiles(e.width))
        self.tiles = {}
        self.build_tiles()
        nb = ttk.Notebook(dash, style='Pages.TNotebook')
        nb.pack(fill='both', expand=True)
        # Overview: timeline on top; damage by player, the focused player's abilities, damage they took below.
        # Click a bar to drill in: a fight / session, a player (focuses the other two), an ability (Players
        # table), a mob (Player review filtered to it).
        ov = ttk.Frame(nb, padding=(0, 8, 0, 0))
        nb.add(ov, text='Overview')
        self.timeline = Timeline(ov, on_click=self.drill_to)
        self.timeline.c.grid(row=0, column=0, columnspan=3, sticky='nsew', pady=(0, 8))
        self.player_chart = BarList(ov, REST, on_click=self.focus_player)
        self.ability_chart = BarList(ov, YOU, on_click=self.open_ability)
        self.taken_chart = BarList(ov, TAKEN, on_click=self.open_mob)
        for i, ch in enumerate((self.player_chart, self.ability_chart, self.taken_chart)):
            ch.c.grid(row=1, column=i, sticky='nsew', padx=(0 if i == 0 else 4, 0 if i == 2 else 4))
            ov.columnconfigure(i, weight=1, uniform='chart')
        ov.rowconfigure(0, weight=2)
        ov.rowconfigure(1, weight=3)
        self.focus = None   # player the ability / damage-taken charts show; None = you
        self.breakdown = Breakdown(nb, lambda ab: self.icons.get(ab) if self.icons else '')
        nb.add(self.breakdown.frame, text='Players')
        self.loot = tk.Text(nb, wrap='none', bg=PANEL, fg=FG, relief='flat', font=(FONT, 10), padx=8, pady=6)
        nb.add(self.loot, text='Loot')
        fr, self.defense = make_tree(nb, DEF_COLS, (70,) * len(DEF_COLS), ('Melee: who attacked whom', 260))
        nb.add(fr, text='Defense')
        self.review = PlayerReview(nb, lambda ab: self.icons.get(ab) if self.icons else '', self.refresh_review)
        nb.add(self.review.frame, text='Player review')
        self.tabs = nb
        for i, tab in enumerate(nb.tabs()):
            ttk.Radiobutton(self.pagebar, text=nb.tab(tab, 'text'), style='Page.Toolbutton', variable=self.page,
                            value=i, command=lambda i=i: nb.select(i), takefocus=False).pack(side='left', padx=(0, 2))
        ttk.Separator(dash).place(in_=self.pagebar, relx=0, rely=1.0, relwidth=1.0)
        nb.bind('<<NotebookTabChanged>>', lambda e: self.tab_changed())
        self.scope = None   # (fights, fight shown, is one fight) for the sidebar's selection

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
        if load_cfg().get('search_open'):
            self.toggle_search()
        if load_cfg().get('timers_open'):
            self.toggle_timers()
        if load_cfg().get('bosses_open'):
            self.toggle_bosses()
        if load_cfg().get('quest_alert_open'):
            self.toggle_qalert(sample=False)
        self.tick()
        self.poll_alerts()

    # ---- tiles ----
    def build_tiles(self):
        for w in self.tile_row.winfo_children():
            w.destroy()
        self.tiles, self.tile_frames, self._tile_cols = {}, [], None
        for key in (k for k in TILES if k in self.tiles_on):
            t = ttk.Frame(self.tile_row, style='Tile.TFrame', padding=(10, 6))
            self.tile_frames.append(t)
            labels = [ttk.Label(t, text=TILES[key], style='TileLabel.TLabel'),
                      ttk.Label(t, text='—', style='TileValue.TLabel'), ttk.Label(t, style='TileSub.TLabel')]
            for lab in labels:
                lab.pack(anchor='w')
            for w in (t, *labels):
                w.bind('<Button-3>', self.tile_menu)
            self.tiles[key] = labels
        self.layout_tiles(self.tile_row.winfo_width())

    def layout_tiles(self, width):
        """Tiles in rows of 3-10, as many as fit at about 100 px each."""
        cols = max(3, min(10, width // 100)) if width > 1 else 10
        if cols == self._tile_cols:
            return
        self._tile_cols = cols
        for c in range(10):
            self.tile_row.columnconfigure(c, weight=1 if c < cols else 0, uniform='tile' if c < cols else '')
        for i, t in enumerate(self.tile_frames):
            t.grid(row=i // cols, column=i % cols, sticky='nsew', padx=(0, 8), pady=(0, 8))

    def tile_menu(self, e):
        m = tk.Menu(self.root, tearoff=0)
        for key, label in TILES.items():
            m.add_command(label=('✓  ' if key in self.tiles_on else '     ') + label,
                          command=lambda key=key: self.toggle_tile(key))
        m.tk_popup(e.x_root, e.y_root)

    def help(self):
        """Opens the help page of the tab on screen."""
        tabs = {'Database': self.data_tabs, 'Player': self.player_tabs}.get(self.sections.tab('current', 'text'), self.tabs)
        open_help(TABS.get(tabs.tab('current', 'text'), ''))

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
            self.show_dps.set(True)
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
        self.show_dps.set(False)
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
            self.show_epic.set(True)
            self._remember_overlay(True, 'epic_open')

    def _epic_closed(self):
        self.epic = None
        self.show_epic.set(False)
        self._remember_overlay(False, 'epic_open')

    def toggle_quest(self):
        if self.quest_ov:
            self.quest_ov.close()
        else:
            self.quest_ov = QuestOverlay(self.root, self.progress, lambda: self.quest_tab.fill_list(), self._quest_closed)
            self.show_quest.set(True)
            self._remember_overlay(True, 'quest_open')

    def _quest_closed(self):
        self.quest_ov = None
        self.show_quest.set(False)
        self._remember_overlay(False, 'quest_open')

    def toggle_search(self):
        if self.search_ov:
            self.search_ov.close()
        else:
            self.search_ov = search.SearchOverlay(self.root, self._search_closed)
            self.show_search.set(True)
            self._remember_overlay(True, 'search_open')

    def _search_closed(self):
        self.search_ov = None
        self.show_search.set(False)
        self._remember_overlay(False, 'search_open')

    def toggle_qalert(self, sample=True):
        if self.quest_al:
            self.quest_al.close()
        else:
            self.quest_al = questalert.QuestAlert(self.root, self.show_quest_window, self._qalert_closed, sample)
            self.quest_al.completed, self.quest_al.on_complete = self.quest_tab.completed, self.quest_tab.mark_complete
            self.quest_al.on_spawn, self.quest_al.zone = self.save_spawn, self.current_zone
            self.show_qalert.set(True)
            self._remember_overlay(True, 'quest_alert_open')

    def save_spawn(self, spot):
        with self.lock:
            mobdb.add_spawn(self.db, *spot)
            if self.recorder:
                self.recorder.changes += 1   # redraws the NPC tab

    def _qalert_closed(self):
        self.quest_al = None
        self.show_qalert.set(False)
        self._remember_overlay(False, 'quest_alert_open')

    def show_quest_window(self, title):
        if self.open_quest(title):
            self.root.deiconify()
            self.root.lift()

    def quest_alerts(self):
        """Looks up the mobs you conned and the items you looted since the last call."""
        al = self.quest_al
        while self.quest_seen:
            kind, name = self.quest_seen.popleft()
            if kind == 'spawn':
                if al and al.spawns and self.recorder:
                    with self.lock:
                        known = mobdb.spawn_known(self.db, *name)
                    al.ask_spawn(name, known)
                continue
            if not al or kind != 'placed' and not al.wants(kind, name):
                continue
            if kind == 'ground':
                note = 'Now type /loc where it lies to save the spot.' if self.recorder else 'Not saved: the mob database is off, see the log.'
                for item in questalert.linked(name)[:al.MAX]:
                    al.alert(kind, item, [], note=note + ('' if itemtab.known(item) or not lookup.data() else ' EQL Lookup has no item of this name: check the spelling.'))
                continue
            classes = [epic.CLASSES[a] for a in self.parser.classes if a in epic.CLASSES]
            counts, char = self.bag_counts()[0], os.path.basename(self.path)[6:-4]
            how = {'classes': classes, 'skip': al.skip, 'common': al.common, 'first': self.progress.active(char)}
            if kind in ('lookup', 'placed', 'site'):
                own, ground, note, reads = {}, {}, None, {}
                if self.recorder:
                    with self.lock:
                        own, ground, reads = itemtab.looted(self.db), itemtab.grounds(self.db), itemtab.read_items(self.db)
                if kind == 'site':
                    self.site_answer(al, *name, own, ground, reads)
                    continue
                if kind == 'placed':
                    name, a, b = name
                    kind, note = 'ground', f'Saved at {a:.0f}, {b:.0f}. ' + ('No quest on EQL Lookup names it.' if lookup.data() else '')
                for item in questalert.linked(name)[:al.MAX]:
                    al.alert(kind, item, questalert.lookup_rows(item, counts, classes, how['first']), source=questalert.sources(
                        own.get(epic.item_key(item), {}).get('src', {}), self.current_zone(),
                        ground.get(epic.item_key(item), {}).get('spots', ())), note=note)
                    if kind == 'lookup':
                        threading.Thread(target=self.ask_site, args=(item,), daemon=True).start()
                continue
            if kind == 'item':
                rows = questalert.item_rows(name, counts, **how)
            else:
                own = ()
                if self.recorder:
                    with self.lock:
                        own = [r[0] for r in self.db.execute('SELECT DISTINCT item FROM loot WHERE src=? COLLATE NOCASE', (name,))]
                rows = questalert.mob_rows(name, self.current_zone(), counts, own=own, others=al.others, **how)
            al.alert(kind, name, rows)
        if al:
            al.tick()

    def ask_site(self, item):
        """In a thread: what EQL Lookup has about an item, for quest_alerts()."""
        try:
            page = lookup.item_page(mobdb.split_plus(item)[0])
        except (OSError, ValueError) as e:
            log.warning('EQL Lookup did not answer about %s: %s', item, e)
            page = False
        self.quest_seen.append(('site', (item, page)))

    def site_answer(self, al, item, page, own, ground, reads):
        key, (name, rank) = epic.item_key(item), mobdb.split_plus(item)
        read = next((facts for r, _, _, facts in reads.get(key, ()) if r == rank and facts['name'].lower() == name.lower()), None)
        al.answer(item, questalert.sources(own.get(key, {}).get('src', {}), self.current_zone(), ground.get(key, {}).get('spots', ()), page or None),
                  'EQL Lookup did not answer.' if page is False else itemtab.looked_up(min(rank, itemtab.TOP), page, read))

    # ---- respawn timers and alerts ----
    def toggle_reader(self):
        """Not opened again at the next start: it looks at the screen, so only when you ask."""
        if self.item_reader:
            self.item_reader.close()
        else:
            self.item_reader = itemread.Reader(self.root, self, self._reader_closed)
            self.show_reader.set(True)

    def _reader_closed(self):
        self.item_reader = None
        self.show_reader.set(False)

    def toggle_timers(self):
        if self.timer_ov:
            self.timer_ov.close()
        else:
            self.timer_ov = timers.TimerOverlay(self.root, self._timers_closed)
            self.timer_ov.on_crawl = self.tag_crawl
            self.show_timers.set(True)
            self._remember_overlay(True, 'timers_open')

    def _timers_closed(self):
        self.timer_ov = None
        self.show_timers.set(False)
        self._remember_overlay(False, 'timers_open')

    def toggle_bosses(self):
        if self.boss_ov:
            self.boss_ov.close()
        else:
            self.boss_ov = raids.BossOverlay(self.root, self._bosses_closed)
            self.show_bosses.set(True)
            self._remember_overlay(True, 'bosses_open')

    def _bosses_closed(self):
        self.boss_ov = None
        self.show_bosses.set(False)
        self._remember_overlay(False, 'bosses_open')

    def boss_data(self):
        """What BossOverlay needs for the raid you are in, or None outside one. Call under the lock."""
        rec = self.recorder
        if not (rec and self.parser.live and rec.visit is not None):
            return None
        key = id(rec), rec.changes, rec.visit
        if key != getattr(self, '_boss_key', None):
            zone, base, mode = self.db.execute(f'SELECT zone, base, {mobdb.MODE_SQL} FROM visits WHERE id=?', (rec.visit,)).fetchone()
            self._boss_key = key
            self._boss_src = dict(zip(('rows', 'named'), raids.raid_kills(self.db, base)), zone=zone, base=base,
                                  visit=rec.visit) if mode == 'raid' else None
        return self._boss_src and {**self._boss_src, 'bosses': [b for b, _ in dict(self.exports.raids).get(self._boss_src['base'], ())]}

    def timer_data(self):
        """Respawn timers for the zone you are in, or None. Call under the lock."""
        rec, p = self.recorder, self.parser
        if not (rec and p.live and rec.visit is not None):
            return None
        key = (id(rec), self.db.total_changes, rec.visit)
        if key != getattr(self, '_timer_key', None):   # a kill, a /con, a new zone or a changed tag
            zone, base, inst, mode = self.db.execute(f'SELECT zone, base, instance, {mobdb.MODE_SQL} FROM visits WHERE id=?', (rec.visit,)).fetchone()
            up = {m.lower(): t for m, t in self.db.execute('SELECT mob, MAX(t) FROM cons WHERE visit=? GROUP BY mob', (rec.visit,))}
            self._timer_key, self._timer_src = key, (timers.kill_rows(self.db, base), (inst, zone), base, up, mode, mobdb.name_marks(self.db))
        rows, here, base, up, mode, marks = self._timer_src
        f, now = p.fight, self.now()
        if f:   # a mob in a fight that began after its last kill is up
            up = {**up, **{n.lower(): f.start for k in f.edges for n in k[:2]}}
        camp = self.timer_ov and self.timer_ov.camp
        if camp and camp['visit'] != rec.visit:   # you left
            camp = self.timer_ov.camp = None
        own = (self.timer_ov.times if self.timer_ov else self.timer_times()).get(base, {})
        return {'zone': here[1], 'base': base, 'mode': mode, 'visit': rec.visit, 'now': now,
                'rows': timers.timers(rows, rec.visit, here, now, own, up, marks, camp) if mode in timers.MODES else []}

    def tag_crawl(self, on):
        """The log only shows a dungeon crawl once it is finished, so you can say it is one."""
        with self.lock:
            mobdb.tag_visit(self.db, self.recorder.visit, 'crawl' if on else None)
            self.db.commit()
            self.recorder.changes += 1   # redraw the NPC tab
            td = self.timer_data()
        self.timer_ov.update(td)

    @staticmethod
    def timer_times():
        return load_cfg().get(timers.TimerOverlay.KEY, {}).get('times', {})

    def due_alerts(self, td):
        """One alert per timer, as it runs out (not for ones that ran out while the app was closed)."""
        seen = self._due = getattr(self, '_due', set())
        for r in td['rows']:
            k = (r['mob'], r['killed'])
            if not r.get('named', True) and not self.timer_ov.camp_alerts:
                continue
            if r['due'] and 0 <= td['now'] - r['due'] < 10 and k not in seen:
                seen.add(k)
                self.alerts.spawn(r['mob'], td['now'])

    def toggle_alerts(self):
        self.alerts.s['on'] = self.alerts_on.get()
        self.alerts.save()
        if self.alerts_win and self.alerts_win.top.winfo_exists():
            self.alerts_win.build()

    def customize_alerts(self):
        if self.alerts_win and self.alerts_win.top.winfo_exists():
            self.alerts_win.top.lift()
        else:
            self.alerts_win = alerts.AlertsWindow(self.root, self.alerts, self.alert_banner(),
                                                  lambda: self.alerts_on.set(self.alerts.s['on']))

    # ---- linked meters ----
    def link_players(self):
        if self.link_win and self.link_win.top.winfo_exists():
            self.link_win.top.lift()
        else:
            self.link_win = link.LinkWindow(self.root, self.link)

    def join_link(self, code):
        self.link.start(code)
        link.save(code=self.link.code, on=True)
        if self.link_win:
            self.link_win.shown = None
        self.show_link()

    def answer_run(self, run, who, yes):
        with self.lock:
            self.link.answer(run, who, yes)

    def show_link(self):
        n = len(self.link.heard)
        text = 'Link players' if not self.link.on else 'Link: problem' if self.link.failed else f'Linked: {n}'
        if self.link_btn['text'] != text:
            self.link_btn.config(text=text)
        if self.link_win and self.link_win.top.winfo_exists():
            self.link_win.show()

    # ---- sharing with EQL Lookup ----
    def share_data(self, first=False):
        if self.share_win and self.share_win.top.winfo_exists():
            self.share_win.top.lift()
        else:
            self.share_win = share.ShareWindow(self.root, self.share, first and self.share.on)

    def show_share(self):
        text = 'Share data' if not self.share.on else 'Sharing: problem' if self.share.failed else 'Sharing'
        if self.share_btn['text'] != text:
            self.share_btn.config(text=text)
        if self.share_win and self.share_win.top.winfo_exists():
            self.share_win.show()

    # ---- big bank window ----
    def set_bank(self, on):
        self.bank_on.set(on)
        cfg = load_cfg()
        cfg['bank_watch'], cfg['bank_size'] = on, self.bank_size.get()
        save_cfg(cfg)
        self.bank.start(self.game_dir) if on else self.bank.halt()

    def bank_px(self):
        v = self.bank_size.get()
        return v if v == 'auto' else int(v)

    def resize_bank(self):
        self.bank.px = self.bank_px()
        cfg = load_cfg()
        cfg['bank_size'] = self.bank_size.get()
        save_cfg(cfg)
        if bankui.installed(self.game_dir):
            try:
                bankui.fit(self.game_dir, self.bank.px)
                self.bank.note = 'bank resized, load your skin again'
            except bankui.PROBLEMS as e:
                log.warning('Big bank not resized: %s', e)
                messagebox.showerror('Big bank window', f'Not resized. {e}')

    def toggle_bank(self):
        on = self.bank_on.get()
        if on and not (bankui.usable(self.game_dir) and bankui.installed(self.game_dir)):
            self.bank_on.set(False)
            self.choose_bank()   # installing turns it on
        else:
            self.set_bank(on)

    def choose_bank(self):
        if self.bank_win and self.bank_win.top.winfo_exists():
            self.bank_win.top.lift()
        elif not bankui.usable(self.game_dir):
            messagebox.showinfo('Big bank window', "Open a log from the game's own Logs folder first, so that the game is found.")
        else:
            self.bank_win = bankui.BankWindow(self, os.path.basename(self.path)[6:-4], self.quest_tab.copy_way)

    def alert_banner(self):
        self.alert_bar = getattr(self, 'alert_bar', None) or alerts.Banner(self.root, self.alerts)
        return self.alert_bar

    def poll_alerts(self):
        """Show what the reader thread queued; faster than tick(), a stun is over in seconds."""
        try:
            while self.alerts.queue:
                text, sound = self.alerts.queue.popleft()
                self.alert_banner().show(text)
                alerts.play(sound)
        except Exception:
            log.exception('Could not show an alert')
        try:
            while self.link.invites:
                who, code = self.link.invites.popleft()
                self.invite = link.invite_popup(self.root, who, lambda code=code: self.join_link(code))
                alerts.play('Message')
        except Exception:
            log.exception('Could not show an invite')
        try:
            if self.link.on:
                with self.lock:
                    ask = self.link.question()
                if ask:
                    self.run_ask = link.run_popup(self.root, ask[0][0], ask[1], lambda yes, ask=ask: self.answer_run(*ask, yes))
                    alerts.play('Message')
        except Exception:
            log.exception('Could not ask about the run')
        try:
            self.quest_alerts()
        except Exception:
            log.exception('Could not show a quest alert')
        self.root.after(100, self.poll_alerts)

    def update_factions(self, events, now):
        ex, ses = self.exports, self.parser.sessions
        key = (id(self.parser), len(events), ex.fac_mtime)
        if key != getattr(self, '_fac_key', None):
            self._fac_key, ex.live = key, factions.replay(ex.factions, ex.fac_mtime or 0, events)
        if ses:
            self.fac_tab.update(events, ex.live, ex.fac_mtime, ses[-1].start, ses[0].start, now,
                                self.db if self.recorder and self.parser.live else None, self.recorder.fac_changes if self.recorder else 0)

    def quests_changed(self):
        if self.quest_ov:
            self.quest_ov.follow = True
            self.quest_ov.redraw()

    def open_item(self, name):
        """Show an item in My items, from any other tab; its page on EQL Lookup if it is not one of yours."""
        before = self.sections.select(), self.data_tabs.select()
        self.sections.select(self.data_tabs)
        self.data_tabs.select(self.item_tab.frame)
        self.root.update_idletasks()
        self.fill_tabs()   # a tab is filled when it is first on screen
        if not self.item_tab.open(name):
            self.data_tabs.select(before[1])
            self.sections.select(before[0])
            lookup.open_page('item', mobdb.split_plus(name)[0])

    def open_quest(self, title):
        """Show a quest in the Quests tab; its page in the browser if EQL Lookup has none or did not answer (then False)."""
        if title not in lookup.data().quests and not self.quest_tab.status(title):
            lookup.open_page('quest', title)
            return False
        self.sections.select(self.data_tabs)
        self.data_tabs.select(self.quest_tab.frame)
        return self.quest_tab.catalog.open(title)

    def bag_counts(self):
        """Inventory.live(): how many of each item you hold, names, places and highest +; the export and the log since it."""
        self.inventory.refresh()
        return self.inventory.live(self.parser.bag)

    def current_zone(self):
        return next((s.zones[-1] for s in reversed(self.parser.sessions) if s.zones), None)

    def epic_data(self):
        """Current zone, classes from /who, and items held: inventory export + what the log says since."""
        p, inv = self.parser, self.inventory
        counts, _, where, _ = self.bag_counts()
        return {'char': os.path.basename(self.path)[6:-4], 'zone': self.current_zone(), 'have': set(counts),
                'where': {k: epic.where_text(at) for k, at in where.items()}, 'classes': [epic.CLASSES[a] for a in p.classes if a in epic.CLASSES],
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
        self.game_dir = game_dir
        self.bank_size.set(load_cfg().get('bank_size') or bankui.size(game_dir))
        self.bank.px = self.bank_px()
        self.bank.start(game_dir) if self.bank_on.get() and bankui.usable(game_dir) else self.bank.halt()
        self.icons = Icons(game_dir)
        self.quest_tab.icon = self.icons.item_named
        self.quest_tab.catalog.icon = self.icons.item_named
        self.db_tab.icon, self.db_tab.item_id = self.icons.item_named, self.icons.item_id
        self.item_tab.icon, self.item_tab.stamp = self.icons.item_named, None
        name_server = os.path.basename(path)[6:-4]                          # eqlog_<Name>_<server>.txt
        self.inventory = epic.Inventory(game_dir, name_server)
        self.exports = quests.Exports(game_dir, name_server)
        threading.Thread(target=self.warm, args=(self.icons,), daemon=True).start()
        self.path, self.n_fights, self.n_sess = path, 0, 0
        self.side.delete(*[i for i in self.side.get_children() if i not in PINS])
        self.side.delete(*self.side.get_children('zones'))
        self.zone_ids, self._zone_key = {}, None
        self.view = ('live',)
        self.stop, self.read_part = threading.Event(), None
        with self.lock:
            self.recorder = self.db and mobdb.Recorder(self.db, self.parser, name_server)
            try:
                offset = resume.load(path, self.parser, self.recorder) if self.recorder else 0
            except sqlite3.Error:
                log.exception('Mob database error; not recording until the app is restarted')
                self.recorder, offset = None, 0
        threading.Thread(target=self.read, args=(path, self.parser, self.stop, self.recorder, offset), daemon=True).start()
        if self.load_bar_id:
            self.root.after_cancel(self.load_bar_id)
        self.load_bar_id = self.root.after(self.BAR_AFTER, self.load_bar)

    BAR_AFTER = 300   # ms; a log that only has a little new in it is read by then

    def load_bar(self):
        """How far the log is read, until all of it is. read_part = (bytes read, of how many), set by read()."""
        self.load_bar_id = None
        if self.parser.live or not self.read_part:
            self.loading.pack_forget()
            return
        done, size = self.read_part
        self.load_prog['value'] = done / size if size else 1
        self.load_text.config(text=f'Reading your log…  {100 * done // size if size else 100}%  ·  {done / 1e6:.0f} of {size / 1e6:.0f} MB')
        if not self.loading.winfo_manager():
            self.loading.pack(side='top', fill='x', before=self.sections)
        self.load_bar_id = self.root.after(100, self.load_bar)

    def read(self, path, parser, stop, rec, offset=0):
        """Read the log from offset, then keep tailing it for live play."""
        buf, bad, saved, t0 = b'', 0, offset, time.perf_counter()
        try:
            fh = open(path, 'rb')
            fh.seek(offset)
            size = os.path.getsize(path) - offset
            self.read_part = 0, size
        except OSError:
            log.exception('Cannot open log file %s', path)
            return
        with fh:
            while not stop.is_set():
                chunk = fh.read(1 << 18)
                if not chunk:
                    if not parser.live:
                        with self.lock:
                            rec = self.save_db(rec)
                        parser.live = True
                        log.info('Loaded %s lines: %d fights, %d sessions in %.1f s (%.1f MB of it new); now following live',
                                 f'{parser.lines:,}', len(parser.fights), len(parser.sessions),
                                 time.perf_counter() - t0, (fh.tell() - offset) / 1e6)
                    try:
                        if os.path.getsize(path) < fh.tell():   # log deleted / truncated by the game
                            log.warning('Log file shrank; reading it again from the start')
                            fh.seek(0)
                            buf, saved = b'', 0
                        elif rec and resume.due(parser, fh.tell() - len(buf), saved):
                            saved = fh.tell() - len(buf)
                            with self.lock:
                                if not stop.is_set():
                                    resume.save(path, saved, parser, rec)
                    except OSError:
                        log.exception('Cannot check log file size')
                    except sqlite3.Error:
                        log.exception('Cannot save how far the log was read')
                    stop.wait(0.25)
                    continue
                text, nl, buf = (buf + chunk).rpartition(b'\n')
                if not nl:
                    continue
                lines = text.decode('utf-8', 'replace').split('\n')
                time.sleep(0.001)   # let the window have its turn between two parts
                with self.lock:
                    if stop.is_set():   # another log was opened meanwhile
                        return
                    for ln in lines:
                        try:
                            parser.feed(ln)
                            if rec:
                                rec.feed(ln)
                            if parser.live:
                                msg = ln[27:].rstrip()
                                self.alerts.check(msg, parser.last_t)
                                self.link.check(msg)
                                if self.quest_al and (seen := questalert.watch(msg)):
                                    self.quest_seen.append(seen)
                            if rec and rec.placed:   # also while reading old lines: those are not news
                                if parser.live and self.quest_al:
                                    self.quest_seen.append(('placed', rec.placed))
                                rec.placed = None
                            if rec and rec.spotted:
                                if parser.live and self.quest_al:
                                    self.quest_seen.append(('spawn', rec.spotted))
                                rec.spotted = None
                        except sqlite3.Error:
                            log.exception('Mob database error; not recording until the app is restarted')
                            rec = None
                        except Exception:
                            bad += 1
                            if bad <= 20:
                                log.exception('Could not parse line: %r', ln[:300])
                            elif bad == 21:
                                log.error('More lines failed to parse; not logging further ones')
                    if parser.live:
                        rec = self.save_db(rec)
                    else:
                        self.read_part = min(fh.tell() - offset, size), size

    @staticmethod
    def warm(icons):
        """Worker thread: the spell icons, so the tabs open at once."""
        icons.load_spells()

    def save_db(self, rec):
        """Commit what the recorder added (under the lock). Returns it, or None once the database fails."""
        try:
            if rec:
                self.db.commit()
            return rec
        except sqlite3.Error:
            log.exception('Cannot save the mob database; not recording until the app is restarted')
            return None

    def now(self):
        p = self.parser
        return max(p.last_t, time.time()) if p.live else p.last_t   # quiet log = time still passes

    # ---- views ----
    def select(self):
        sel = self.side.selection()
        if sel:
            iid = sel[0]
            if iid in PINS:
                self.view = (iid,)
            elif iid in self.zone_ids:
                self.view = ('z', *self.zone_ids[iid])
            elif iid[0] == 'v':
                self.view = ('v', *map(int, iid[1:].split('_')))
            else:
                self.view = (iid[0], int(iid[1:]))
            self.refresh()

    def snapshot(self):
        """Everything the dashboard shows for self.view. Call under the lock."""
        p, v = self.parser, self.view
        if v[0] in ('all', 'zones'):
            return self.snapshot_all()
        if v[0] in ('v', 'z'):
            return self.snapshot_zone()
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
        self.scope = (fights, f, is_fight)
        return self.dashboard(f, fights, is_fight, s, [(s.start, s.end)])

    def zone_fights(self, zone, group):
        """[(session, visit, fights)] for a zone, or for a base zone and its instances."""
        p = self.parser
        return [(si, vi, p.visit_fights(si, vi)) for z, visits in p.zone_visits().items()
                if (zone_base(z) == zone if group else z == zone) for si, vi in visits]

    def snapshot_zone(self):
        """A zone visit ('v', session, visit) or every visit to a zone ('z', zone, with instances)."""
        p, v = self.parser, self.view
        visits = ([(v[1], v[2], p.visit_fights(v[1], v[2]))] if v[0] == 'v' and v[1] < len(p.sessions)
                  else self.zone_fights(v[1], v[2]) if v[0] == 'z' else [])
        visits = sorted((x for x in visits if x[2]), key=lambda x: x[2][0].start)
        fights = [f for *_, fs in visits for f in fs]
        if not fights:
            return None
        f = merge(fights)
        si = visits[-1][0]
        s = Session(fights[0].start)
        s.end = fights[-1].end
        s.kills = len(f.kills)
        s.xp = f.xp
        spans = [p.visit_span(a, b) for a, b, _ in visits]
        s.loot = [x for a, b, _ in visits for x in p.sessions[a].loot if p.visit_span(a, b)[0] <= x[0] <= p.visit_span(a, b)[1]]
        s.zones = list(dict.fromkeys(p.visit_zone(a, b) for a, b, _ in visits))
        self.scope = (fights, f, False)
        self._visits = visits
        return self.dashboard(f, fights, False, s, spans)

    def snapshot_all(self):
        """Every fight in the log as one view; the session-only tiles use totals over all sessions."""
        p = self.parser
        fights = p.fights + ([p.fight] if p.fight else [])
        if not fights:
            return None
        key = (len(fights), fights[-1].end, self.view[0])
        if getattr(self, '_all_key', None) == key:
            self.scope = (fights, self._all, False)
            return self._all_snap
        self._all_key, self._all = key, merge(fights)
        s = Session(p.sessions[0].start)
        s.end, s.kills = p.sessions[-1].end, sum(x.kills for x in p.sessions)
        s.xp, s.copper = sum(x.xp for x in p.sessions), sum(x.copper for x in p.sessions)
        s.loot = [x for ss in p.sessions for x in ss.loot]
        s.zones = list(dict.fromkeys(z for ss in p.sessions for z in ss.zones))
        self.scope = (fights, self._all, False)
        self._all_snap = self.dashboard(self._all, fights, False, s, [(x.start, x.end) for x in p.sessions if x.fights])
        return self._all_snap

    def dashboard(self, f, fights, is_fight, s, spans):
        """Tiles, chart, breakdown... for fight f (one fight, or several merged) in session s, played within spans."""
        p, v = self.parser, self.view
        dur = f.duration
        rows = p.fight_table(f)
        me = next((r for r in rows if r[0] == p.me), None)
        dmg = sum(r[1] for r in rows)
        mine, heal = p.healing(f)
        taken = sum(r[5] for r in rows)
        top = p.top_hit(f)
        played_s = sum(b - a for a, b in spans)
        over = p.overheal(f, p.me)
        hours = played_s / 3600
        points = p.aa_in(spans)
        aa_hr = aas.rate(points, played_s)
        capped = p.no_percent(spans)   # the log gives no XP % at the level cap: AAs per hour instead
        played = fmt_dur(played_s)
        if is_fight:
            state = ('in combat' if not f.over(self.now()) else f'ended {fmt_dur(self.now() - f.end)} ago'
                     if v[0] == 'live' else f'ended {fmt_t(f.end, "%H:%M:%S")}')
            title = f.target or p.fight_title(f)
            stance, invoke = p.setup(f)
            sf = p.session_fights(f.sess) if 0 <= f.sess < len(p.sessions) else []
            gem = 'Spellblade' in f.invokes and f in sf and p.gems1(sf)[sf.index(f)]
            sub = (f'{fmt_t(f.start)}  ·  {state}  ·  {plural(f.mobs, "mob")}: {mob_list(f.kills)}'
                   f'  ·  stance {stance}  ·  invocation {invoke}' + (f' ({gem} in gem 1)' if gem else ''))
            chart = ('area', [(fmt_dur(i * STEP), you, max(0.0, g - you), None) for i, (g, you) in
                              enumerate(zip(p.dps_series(f), p.my_series(f)))],
                     'DPS over the fight  ·  5 s steps')
            loot = [x for x in s.loot if f.start <= x[0] <= f.end + FIGHT_GAP + 30]
        elif v[0] in ('v', 'z'):
            visits = self._visits
            zone = s.zones[0] if len(s.zones) == 1 else v[1]
            if v[0] == 'v':
                a, b = p.visit_span(v[1], v[2])
                title = f'{zone}  ·  {fmt_t(a, "%a %b %d %H:%M")}'
                sub = f'zone visit  ·  {fmt_t(a, "%H:%M")} – {fmt_t(b, "%H:%M")}  ·  {played} here  ·  {plural(len(fights), "fight")}'
            else:
                title = f'Zone  ·  {zone}'
                sub = (f'{plural(len(visits), "visit")}  ·  {played} here  ·  {plural(len(fights), "fight")}'
                       + (f'  ·  {", ".join(s.zones)}' if len(s.zones) > 1 else ''))
            idx = {id(x): i for i, x in enumerate(p.fights)}
            if v[0] == 'z' and len(visits) > 1:   # one bar per visit
                pts = []
                for a, b, fs in visits:
                    t = max(1, sum(x.duration for x in fs))
                    me_d = sum(p.my_damage(x) for x in fs)
                    pts.append((fmt_t(p.visit_span(a, b)[0], '%a %b %d  %H:%M'), me_d / t,
                                (sum(p.fight_damage(x) for x in fs) - me_d) / t, f'v{a}_{b}'))
                chart = ('bars', pts, 'DPS per visit', 'click a bar to open the visit')
            else:
                chart = ('bars', [(f'{fmt_t(x.start, "%H:%M")}  {p.fight_title(x)}', p.my_damage(x) / x.duration,
                                   (p.fight_damage(x) - p.my_damage(x)) / x.duration,
                                   f'f{idx[id(x)]}' if id(x) in idx else None) for x in fights],
                         'DPS per fight', 'click a bar to open the fight')
            loot = s.loot
        elif v[0] == 'zones':
            title = f'Zones  ·  since {fmt_t(s.start, "%a %b %d %Y")}'
            groups = {}
            for z, visits in p.zone_visits().items():
                groups.setdefault(zone_base(z), []).extend(visits)
            pts = []
            for base, visits in groups.items():
                fs = [x for a, b in visits for x in p.visit_fights(a, b)]
                t = max(1, sum(x.duration for x in fs))
                me_d = sum(p.my_damage(x) for x in fs)
                key = next((i for i, zv in self.zone_ids.items() if zv == (base, True)), None)
                pts.append((base, me_d / t, (sum(p.fight_damage(x) for x in fs) - me_d) / t, key, t))
            pts = [x[:4] for x in sorted(pts, key=lambda x: -x[4])[:40]]
            sub = f'{plural(len(groups), "zone")}  ·  {played} played  ·  {plural(len(fights), "fight")}  ·  most combat time first'
            chart = ('bars', pts, 'DPS per zone', 'click a bar to open the zone')
            loot = s.loot
        elif v[0] == 'all':
            title = f'All sessions  ·  since {fmt_t(s.start, "%a %b %d %Y")}'
            sessions = [x for x in p.sessions if x.fights]
            sub = f'{played} played  ·  {plural(len(fights), "fight")}  ·  {plural(len(sessions), "session")}  ·  {plural(len(s.zones), "zone")}'
            pts = []
            for i, ss in enumerate(p.sessions):
                if ss.fights:
                    t = max(1, sum(x.duration for x in ss.fights))
                    me_d = sum(p.my_damage(x) for x in ss.fights)
                    pts.append((fmt_t(ss.start, '%a %b %d  %H:%M'), me_d / t,
                                (sum(p.fight_damage(x) for x in ss.fights) - me_d) / t, f's{i}'))
            chart = ('bars', pts, 'DPS per session', 'click a bar to open the session')
            loot = s.loot
        else:
            title = ('Current session' if v[0] == 'cur' else 'Session') + f'  ·  {fmt_t(s.start, "%a %b %d %H:%M")}'
            zones = list(dict.fromkeys(s.zones))
            sub = f'{played} played  ·  {plural(len(fights), "fight")}  ·  ' + (
                ', '.join(zones[:5]) + (f' +{len(zones) - 5} more' if len(zones) > 5 else '') if zones else 'no zone seen')
            idx = {id(x): i for i, x in enumerate(p.fights)}   # the open fight is not in p.fights yet
            chart = ('bars', [(f'{fmt_t(x.start, "%H:%M")}  {p.fight_title(x)}', p.my_damage(x) / x.duration,
                               (p.fight_damage(x) - p.my_damage(x)) / x.duration,
                               f'f{idx[id(x)]}' if id(x) in idx else None) for x in fights],
                     'DPS per fight', 'click a bar to open the fight')
            loot = s.loot
        tiles = {
            'duration': (fmt_dur(dur), 'in combat' if is_fight else f'of {played} played'),
            'damage': (short(dmg), f'{plural(len(rows), "player")} & pets'),
            'dps': (f'{dmg / dur:,.0f}', 'whole group'),
            'my_dps': (f'{me[2]:,.0f}' if me else '0', f'{me[3]:.0f}% of group' if me else ''),
            'healing': (short(heal), f'you {short(mine)}'),
            'overheal': ('—' if over is None else f'{over:.0f}%', 'over full health'),
            'hps': (f'{heal / dur:,.0f}', f'you {mine / dur:,.0f}'),
            'taken': (short(taken), f'you {short(me[5]) if me else 0}'),
            'top_hit': (f'{top[0]:,}' if top else '—', f'{top[1]} · {top[2]}' if top else ''),
            'mobs': (str(f.mobs if is_fight else len(f.kills)), 'this fight' if is_fight else 'killed'),
            'xp': (f'{f.xp:.2f}%', 'this fight' if is_fight else 'all sessions' if v[0] in ('all', 'zones')
                   else 'in this zone' if v[0] in ('v', 'z') else 'this session'),
            'xp_hr': ('—' if aa_hr is None else f'{aa_hr:.1f} AA' if capped else f'{s.xp / hours:.1f}%', 'played-time rate' if v[0] in ('all', 'zones')
                      else 'time-in-zone rate' if v[0] in ('v', 'z') else 'session rate'),
            'aa': (f'{points:,}', '—' if aa_hr is None else f'{aa_hr:.1f} per hour'),
            'plat': (f'{s.copper / 1000:,.1f}', 'looted, all sessions' if v[0] in ('all', 'zones') else 'looted this session'),
            'avoid': self.avoid_tile(p.avoidance(f, p.me)),
        }
        ab, av = p.all_abilities(f), p.all_avoidance(f)
        none = (dict.fromkeys(('swings', 'hits', *AVOIDED, 'other'), 0),) * 2
        abilities = [(r, ab.get(r[0], [])) for r in rows]
        defense = [(r[0], *av.get(r[0], none)) for r in rows]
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
            if snap:
                names = [r[0] for r, _ in snap[4][1]]
                me = self.parser.me
                focus = self.focus if self.focus in names else me if me in names else (names[0] if names else me)
                taken = self.parser.damage_taken(self.scope[1], focus)
        if not snap:
            self.title.config(text='Waiting for a fight…')
            return
        title, sub, tiles, chart, (dur, abilities), loot, defense = snap
        self.set_crumbs()
        self.title.config(text=title)
        self.subtitle.config(text=sub)
        for key, (value, small) in tiles.items():
            if key in self.tiles:
                self.tiles[key][1].config(text=value)
                self.tiles[key][2].config(text=small)
        self.timeline.set(*chart)
        self.fill_charts(abilities, focus, taken)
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
        self.loot.insert('end', '\n'.join(
            f'{fmt_t(t)}  {f"{n} × " if n > 1 else ""}{item}  —  {src}{"" if kept else "  (not kept)"}'
            for t, item, src, n, kept in loot)
                         or 'No loot.')
        self.refresh_review()

    def fill_charts(self, abilities, focus, taken):
        """The Overview's three bar charts: players, the focused player's abilities, damage they took by mob."""
        me, icon = self.parser.me, (lambda ab: self.icons.get(ab) if self.icons else '')
        self.player_chart.set(
            [(n, n, dmg, f'{short(dmg)}  {pct:.0f}%',
              [n, f'{dmg:,} damage  ·  {dps:,.0f} dps', f'{pct:.0f}% of the group', f'healing {heal:,}  ·  taken {tk:,}'],
              YOU if n == me else None, '') for (n, dmg, dps, pct, heal, tk), _ in abilities if dmg],
            'Damage by player', 'click to focus', sel=focus)
        own = next(((r, abl) for r, abl in abilities if r[0] == focus), None)
        total = own[0][1] if own else 0
        rows = [(ab, ab, t, f'{short(t)}  {100 * t / total:.0f}%' if total else short(t),
                 [ab, f'{t:,} damage  ·  {hits:,} hits', f'avg {avg:,.0f}  ·  max {mx:,}  ·  crit {crit:.0f}%']
                 + ([f'procs on {proc:.1f}% of swings'] if proc is not None else []), None, icon(ab))
                for ab, t, hits, mx, crit, avg, proc, _ in (own[1] if own else []) if not ab.startswith('Heal: ') and t]
        self.ability_chart.set(rows, f'Top abilities  ·  {focus}', 'click for the table', empty='No damage done')
        self.taken_chart.set(
            [(mob, mob, dmg, short(dmg),
              [mob, f'{dmg:,} damage to {focus}', f'{hits:,} hits  ·  max {mx:,}',
               f'{avoided:,} of {hits + avoided:,} swings avoided' if hits + avoided else 'no melee',
               f'top attack: {attacks[0][0]}' if attacks else ''], None, '')
             for mob, dmg, hits, mx, avoided, attacks in taken if dmg],
            f'Damage taken  ·  {focus}', 'click to review the mob', empty='No damage taken')

    def set_crumbs(self):
        """Breadcrumb above the title: where this view sits, each level clickable."""
        p, v = self.parser, self.view
        sess = lambda i: ('Session ' + fmt_t(p.sessions[i].start, '%a %b %d %H:%M'), f's{i}')
        if v[0] == 'live':
            path = [('Current session', 'cur'), ('Current fight', None)]
        elif v[0] == 'cur':
            path = [('All sessions', 'all'), ('Current session', None)]
        elif v[0] == 'all':
            path = [('All sessions', None)]
        elif v[0] == 'zones':
            path = [('All sessions', 'all'), ('Zones', None)]
        elif v[0] == 'z':
            base = zone_base(v[1])
            up = [] if v[2] or base == v[1] else [(base, next((i for i, zv in self.zone_ids.items() if zv == (base, True)), None))]
            path = [('All sessions', 'all'), ('Zones', 'zones'), *[x for x in up if x[1]], (v[1], None)]
        elif v[0] == 's':
            path = [('All sessions', 'all'), (sess(v[1])[0], None)]
        elif v[0] == 'v':
            path = [('All sessions', 'all'), sess(v[1]), (p.visit_zone(v[1], v[2]), None)]
        else:
            f = p.fights[v[1]]
            path = [('All sessions', 'all'), sess(f.sess), (p.visit_zone(f.sess, f.visit), f'v{f.sess}_{f.visit}'),
                    (p.fight_title(f), None)]
        if path == self._crumbs:
            return
        self._crumbs = path
        for w in self.crumbs.winfo_children():
            w.destroy()
        for i, (text, iid) in enumerate(path):
            if i:
                ttk.Label(self.crumbs, text='›', style='CrumbHere.TLabel').pack(side='left', padx=6)
            lab = ttk.Label(self.crumbs, text=text, style='Crumb.TLabel' if iid else 'CrumbHere.TLabel',
                            cursor='hand2' if iid else '')
            lab.pack(side='left')
            if iid:
                lab.bind('<Button-1>', lambda e, iid=iid: self.drill_to(iid))

    # ---- drill-down from the charts ----
    def drill_to(self, iid):
        """Open a sidebar row (a fight 'f3', session 's2', or a pin)."""
        if iid and self.side.exists(iid):
            self.side.see(iid)
            self.side.selection_set(iid)

    def focus_player(self, name):
        self.focus = name
        self.refresh()

    def open_ability(self, ab):
        """Players table, the focused player's row opened at this ability."""
        bd, tv = self.breakdown, self.breakdown.tv
        pid = 'a:' + (self.focus or self.parser.me)
        if not tv.exists(pid):
            pid = next((i for i in tv.get_children() if tv.exists(f'{i}|{ab}') or i in bd.lazy), pid)
        self.tabs.select(bd.frame)
        if tv.exists(pid):
            tv.item(pid, open=True)
            bd._opened(pid)
            aid = f'{pid}|{ab}'
            if tv.exists(aid):
                tv.selection_set(aid)
                tv.focus(aid)
                tv.see(aid)

    def open_mob(self, mob):
        """Player review for the focused player, only against this mob, on its damage-taken tab."""
        self.tabs.select(self.review.frame)
        self.review.player.set(self.focus or self.parser.me)
        self.review.mob.set(mob)
        self.refresh_review()
        self.review.pages.select(1)

    def tab_changed(self):
        """Player review has its own stats: hide the dashboard tiles while it is shown."""
        self.page.set(self.tabs.index('current'))   # keep the top tab row in step (charts switch pages too)
        if self.tabs.select() == str(self.review.frame):
            self.tile_row.pack_forget()
        elif not self.tile_row.winfo_ismapped():
            self.tile_row.pack(fill='x', before=self.tabs)
        self.refresh_review()

    def refresh_review(self):
        """Fill the Player review tab, only while it is the tab shown."""
        if not self.parser or not self.scope or self.tabs.select() != str(self.review.frame):
            return
        player, mob = self.review.choice()
        with self.lock:
            d = self.review_data(player, mob)
        self.review.fill(d)

    def review_data(self, player, mob):
        """What PlayerReview shows for `player` (default: you), against `mob` or every mob. Call under the lock."""
        p = self.parser
        fights, whole, is_fight = self.scope
        players = [r[0] for r in p.fight_table(whole)]
        mobs = p.enemies(whole)
        if mob not in mobs:
            mob = None
        f = p.only_mob(fights, mob) if mob else whole
        player = player if player in players else p.me if p.me in players else (players[0] if players else p.me)
        rows = {r[0]: r for r in p.fight_table(f)}
        r = rows.get(player, (player, 0, 0, 0, 0, 0))
        dur = f.duration
        abilities = [a for a in p.fight_abilities(f, player) if not a[0].startswith('Heal: ')]
        top = max(((a[3], a[0]) for a in abilities), default=None)
        heal_done, heal_got = p.healing_detail(f, player)
        # the game credits your lifetaps / drains to the mob they hit ('a revenant healed you ... by Leech Touch')
        heal_got = [(n if p.is_friendly(n) else f'{n}  (your lifetap / drain on it)', *rest) for n, *rest in heal_got]
        over = p.overheal(f, player)
        inc, out = p.avoidance(f, player), p.avoidance(f, player, False)
        taken = p.damage_taken(f, player)
        n_fights = len(fights) if not mob else sum(1 for x in fights if p.has_mob(x, mob))
        where = {'live': 'current fight', 'cur': 'current session', 'all': 'all sessions',
                 's': 'selected session', 'f': 'selected fight', 'v': 'selected zone visit', 'z': 'selected zone',
                 'zones': 'all sessions'}[self.view[0]]
        avoid = self.avoid_tile(inc)
        stats = {
            'dmg': (short(r[1]), plural(sum(a[2] for a in abilities), 'hit')),
            'dps': (f'{r[2]:,.0f}', 'over combat time'),
            'share': (f'{r[3]:.0f}%', 'of group damage' + (' on this mob' if mob else '')),
            'top': (f'{top[0]:,}' if top else '—', top[1] if top else ''),
            'heal': (short(r[4]), f'{r[4] / dur:,.0f} hps · got {short(sum(x[1] for x in heal_got))}'
                     + (f' · {over:.0f}% overheal' if over else '') + (' · whole fights' if mob else '')),
            'taken': (short(r[5]), f'from {plural(len(taken), "mob")}'),
            'tps': (f'{r[5] / dur:,.0f}', 'damage taken per second'),
            'avoid': (avoid[0], f'{inc["swings"]:,} swings at {player}' if inc['swings'] else avoid[1]),
            'hit': (f'{100 * out["hits"] / out["swings"]:.0f}%' if out['swings'] else '—',
                    f'{out["swings"]:,} swings · {out["miss"]:,} missed' if out['swings'] else 'no melee'),
            'time': (fmt_dur(dur), plural(n_fights, 'fight')),
        }
        return {'players': players, 'me': p.me, 'mobs': mobs, 'dur': dur, 'stats': stats,
                'scope': f'Scope: {where}' + (f'  ·  only {mob}' if mob else '') + '   (pick a fight or session in the sidebar)',
                'done': [(r, abilities)] if r[1] else [], 'taken': taken, 'player': player, 'inc': inc, 'out': out,
                'heal_done': heal_done, 'heal_got': heal_got,
                'setups': p.by_setup(fights, player) if player == p.me else [], 'blade': p.spellblade_spells(fights)}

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
            'skills': sorted(((a[0], a[1]) for a in p.fight_abilities(f, p.me)
                              if a[1] and not a[0].startswith('Heal: ')), key=lambda x: -x[1]),
            'top_mob': p.top_hit(f, f.target), 'top_fight': p.top_hit(f), 'top_session': p.top_hit(sm),
            'heal': (mine, heal, heal / dur), 'over': p.overheal(f, p.me),
            'procs': p.procs(f, p.me),
            'xp': (f.xp, s.xp, s.xp / hours if hours >= 0.1 else None),
            'defense': p.avoidance(f, p.me),
        }
        if p.no_percent([(s.start, s.end)]):
            points = p.aa_in([(s.start, s.end)])
            info['aa'] = points, aas.rate(points, s.end - s.start), p.aa_unspent
        head = (f'{f.target or p.fight_title(f)}  {fmt_dur(dur)}' + ('  (ended)' if f.over(self.now()) else '')
                + f'  ·  {plural(f.mobs, "mob")}  ·  {s.kills} kills')
        return {'head': head, 'dur': dur, 'rows': p.fight_table(f), 'info': info}

    def tick(self):
        try:
            self.show_link()
            self.show_share()
            self._tick()
        except Exception:
            log.exception('UI update failed')
        self.root.after(1000, self.tick)   # always reschedule, or the dashboard would freeze

    # ---- new release on GitHub ----
    UPDATE_EVERY = 6 * 3600 * 1000   # while the app stays open, check again every 6 h

    def check_update(self):
        self.look_for_update()
        self.root.after(self.UPDATE_EVERY, self.check_update)

    def set_updates(self):
        cfg, mode = load_cfg(), self.updates.get()
        cfg['update_check'] = mode != 'off'
        if mode != 'off':
            cfg['auto_update'] = mode == 'auto'
        save_cfg(cfg)
        self.update_ready = None   # show the banner that goes with the choice
        self.look_for_update()

    def look_for_update(self):
        cfg = load_cfg()
        mode = update_mode(cfg)

        def run():
            if update.FROZEN:
                update.tidy(__version__)
            got = mode != 'off' and update.latest()
            if got and update.newer(got[0], __version__) and got[0] != cfg.get('skip_version'):
                # installed once and still the old version: that release is wrong, so do not get it again and again
                failed = update.parse(got[0]) == update.parse(cfg.get('updated_to', ''))
                self.root.after(0, lambda: self.found_update(got, mode if update.FROZEN and not failed else 'browser'))
        threading.Thread(target=run, daemon=True).start()

    def found_update(self, got, mode):
        if self.updating or got[0] == self.update_ready:
            return
        if mode == 'auto':
            self.get_update(got)
        else:
            self.show_update(got, browser=mode == 'browser')

    def show_banner(self, head, text, buttons=()):
        """Gold banner across the top of the window. buttons: (label, command), the main one last. -> the label of the text."""
        self.hide_banner()
        gold, ink = ACCENT, '#1b1d23'
        b = self.banner = tk.Frame(self.root, bg=gold, padx=14, pady=8)
        b.pack(side='top', fill='x', before=self.sections)
        tk.Label(b, text='↑', bg=gold, fg=ink, font=(FONT, 18, 'bold')).pack(side='left', padx=(0, 10))
        words = tk.Frame(b, bg=gold)
        words.pack(side='left')
        tk.Label(words, text=head, bg=gold, fg=ink, font=(FONT, 11, 'bold')).pack(anchor='w')
        sub = tk.Label(words, text=text, bg=gold, fg=ink, font=(FONT, 9))
        sub.pack(anchor='w')
        for i, (label, cmd) in enumerate(buttons, 1):
            primary = i == len(buttons)
            w = tk.Label(b, text=label, bg=ink if primary else gold, fg=gold if primary else ink, cursor='hand2',
                         font=(FONT, 10, 'bold' if primary else 'normal'), padx=14, pady=4,
                         relief='flat', bd=0 if primary else 1, highlightthickness=0 if primary else 1,
                         highlightbackground=ink)
            w.pack(side='right', padx=(8, 0))
            w.bind('<Button-1>', lambda e, cmd=cmd: cmd())
        return sub

    def hide_banner(self):
        if self.banner:
            self.banner.destroy()
            self.banner = None

    def show_update(self, got, browser=False):
        """Asks. browser: the app cannot install this one itself (run from source, or the download failed)."""
        tag, title, page, exe, _ = got

        def skip():
            cfg = load_cfg()
            cfg['skip_version'] = tag
            save_cfg(cfg)
            self.hide_banner()
        notes = title.split('—', 1)[-1].strip() if '—' in title else title
        how = 'download it, close this app, and open the new exe; you can delete the old one' if browser else 'the app gets it and opens again'
        self.show_banner(f'A new version is available: {tag.lstrip("v")}  (you have {__version__})', f'{notes}  ·  {how}', [
            ('Skip this version', skip), ('Later', self.hide_banner), ("What's new", lambda: webbrowser.open(page)),
            ('Download', lambda: webbrowser.open(exe)) if browser else ('Update and restart', lambda: self.get_update(got, restart=True))])
        log.info('Update available: %s (running %s)', tag, __version__)
        self.root.bell()

    def get_update(self, got, restart=False):
        """Downloads it in the background; then restarts, or says that the next start installs it."""
        tag, _, page, url, sha = got
        self.updating = True
        sub = self.show_banner(f'Updating to version {tag.lstrip("v")}', 'Downloading…  ·  you can keep using the app')
        shown = [0]

        def progress(part):
            if (pct := int(part * 100)) >= shown[0] + 5:
                shown[0] = pct
                self.root.after(0, lambda: sub.winfo_exists() and sub.config(text=f'Downloading… {pct}%  ·  you can keep using the app'))

        def done(ok):
            self.updating = False
            if not ok:
                self.show_update(got, browser=True)
            elif restart:
                self.restart_app()
            else:
                self.update_ready = tag
                self.show_banner(f'Version {tag.lstrip("v")} is ready', 'It is installed the next time you start the app', [
                    ('Later', self.hide_banner), ("What's new", lambda: webbrowser.open(page)), ('Restart now', self.restart_app)])
                self.root.bell()

        def run():
            ok = update.download(tag, url, sha, progress)
            self.root.after(0, lambda: done(ok))
        threading.Thread(target=run, daemon=True).start()

    def restart_app(self):
        self.restart = True   # the rest is at the end of this file, once the window is gone
        if self.stop:
            self.stop.set()
        self.root.destroy()

    def show_updated(self):
        """After an update: says so, once."""
        cfg = load_cfg()
        if update.parse(cfg.get('updated_to', '')) == update.parse(__version__):
            del cfg['updated_to']
            save_cfg(cfg)
            page = update.RELEASES + f'/tag/v{__version__}'
            self.show_banner(f'Updated to version {__version__}', 'Your settings and database are as they were', [
                ('Close', self.hide_banner), ("What's new", lambda: webbrowser.open(page))])

    def _fill_zones(self, zones):
        """Zones pin: a row per base zone (all its instances together), instances under it; most time first."""
        tv, ids = self.side, {v: k for k, v in self.zone_ids.items()}
        groups = {}
        for z, (t, k) in zones.items():
            groups.setdefault(zone_base(z), {})[z] = (t, k)
        def row(parent, key, text, t, k, pos):
            iid = ids.get(key)
            if iid is None:
                iid = ids[key] = f'z{len(self.zone_ids)}'
                self.zone_ids[iid] = key
                tv.insert(parent, pos, iid=iid, text=text, tags=('zone',))
            tv.item(iid, values=(fmt_dur(t), k))
            tv.move(iid, parent, pos)
            return iid
        for pos, (base, members) in enumerate(sorted(groups.items(), key=lambda g: -sum(t for t, _ in g[1].values()))):
            iid = row('zones', (base, True), base, sum(t for t, _ in members.values()),
                      sum(k for _, k in members.values()), pos)
            if len(members) > 1 or base not in members:
                for j, (z, (t, k)) in enumerate(sorted(members.items(), key=lambda m: -m[1][0])):
                    row(iid, (z, False), z, t, k, j)

    def _tick(self):
        p = self.parser
        if p:
            with self.lock:
                new_f = [(i, f.sess, f.visit, fmt_t(f.start, '%H:%M'), fmt_dur(f.duration), f.mobs, p.fight_title(f))
                         for i, f in enumerate(p.fights[self.n_fights:], self.n_fights)]
                visits = {}   # (session, visit) -> (row text, length, kills), for visits whose rows change
                for _, si, vi, *_ in new_f:
                    if (si, vi) not in visits and si >= 0:
                        a, b = p.visit_span(si, vi)
                        visits[si, vi] = (f'{fmt_t(a, "%H:%M")}  {p.visit_zone(si, vi)}', fmt_dur(b - a),
                                          sum(len(x.kills) for x in p.sessions[si].fights if x.visit == vi))
                zkey = len(p.fights)
                zones = None
                if zkey != getattr(self, '_zone_key', None):
                    self._zone_key, zones = zkey, {}
                    kills = {}
                    for x in p.fights:
                        kills[x.sess, x.visit] = kills.get((x.sess, x.visit), 0) + len(x.kills)
                    for z, vs in p.zone_visits().items():
                        zones[z] = sum(b - a for a, b in (p.visit_span(*x) for x in vs)), sum(kills.get(x, 0) for x in vs)
                first = max(self.n_sess - 1, 0)
                last = len(p.sessions) - 1
                new_s = [(i, fmt_t(s.start, '%a %b %d  %H:%M'), fmt_dur(s.end - s.start), s.kills,
                          bool(s.fights) or i == last) for i, s in enumerate(p.sessions[first:], first)]
                ov = self.overlay and self.overlay_data()
                ep = self.epic and self.epic_data()
                td = (self.timer_ov or self.alerts.s['on']) and self.timer_data()
                bosses = self.boss_ov and self.boss_data()
                fac, now = p.factions[:], self.now()
                lines, is_live, stance, invoke = p.lines, p.live, p.stance, p.invocation
                key = (len(p.fights), p.fight and p.fight.end)   # gem 1 from this session's Spellblade procs
                if key != getattr(self, '_gem_key', None) and p.sessions:
                    self._gem_key, self._gem = key, p.current_gem1(p.session_fights(len(p.sessions) - 1))
            for i, when, length, kills, keep in new_s:   # login blips with no fights stay hidden
                iid = f's{i}'
                if not keep:
                    if self.side.exists(iid):
                        self.side.delete(iid)
                elif self.side.exists(iid):
                    self.side.item(iid, values=(length, kills))
                else:
                    self.side.insert('', len(PINS), iid=iid, text=when, values=(length, kills), tags=('session',))
            self.n_sess = first + len(new_s)
            for (si, vi), (text, length, kills) in visits.items():   # zone visit rows between session and fights
                iid = f'v{si}_{vi}'
                if self.side.exists(iid):
                    self.side.item(iid, values=(length, kills))
                elif self.side.exists(f's{si}'):
                    self.side.insert(f's{si}', 0, iid=iid, text=text, values=(length, kills), tags=('visit',))
            for i, si, vi, when, length, mobs, title in new_f:
                parent = f'v{si}_{vi}' if self.side.exists(f'v{si}_{vi}') else f's{si}'
                self.side.insert(parent, 0, iid=f'f{i}', text=f'{when}  {title}', values=(length, mobs))
            if zones is not None:
                self._fill_zones(zones)
            self.n_fights += len(new_f)
            if self.overlay:
                self.overlay.me, self.overlay.icon = p.me, self.icons.get
                self.overlay.update(ov)
            if self.epic:
                self.epic.class_icon, self.epic.item_icon = self.icons.class_icon, self.icons.item_named
                self.epic.update(ep)
            if self.search_ov:
                self.search_ov.update()
            if self.timer_ov:
                self.timer_ov.update(td)
            if self.boss_ov:
                self.boss_ov.update(bosses)
            if td:
                self.due_alerts(td)
            qd = {'char': os.path.basename(self.path)[6:-4], 'classes': [epic.CLASSES[a] for a in p.classes if a in epic.CLASSES]}
            self.exports.logged = p.achieved
            self.exports.refresh()
            self.update_factions(fac, now)
            qd['exports'] = self.exports.stamp   # redraw the overlay when they change
            counts, names, where, best = self.bag_counts()
            stamp = (self.inventory.mtime, sum(counts.values()), len(counts), len(p.bag), bool(lookup.data()),
                     *((t, id(self.progress.page(t))) for t in self.progress.tracked(qd['char'])))
            if lookup.data() and not self.site_there:
                self.site_there = True
                self.quest_tab.renew()
            if stamp != getattr(self, '_bag_stamp', None):
                self._bag_stamp, self.bag = stamp, quests.bags(self.progress.quests(qd['char']), counts, lookup.data().epics)
                self.progress.mark_held(qd['char'], self.bag)
            qd['bag'] = stamp
            self.quest_tab.set_char(qd['char'], qd['classes'], self.exports, self.bag, counts, stamp, where)
            self.quest_tab.catalog.set_zone(self.current_zone())
            self.quest_tab.catalog.set_loot(catalog.recent_loot(p.sessions))
            if self.quest_ov:
                self.quest_ov.exports, self.quest_ov.bag, self.quest_ov.where = self.exports, self.bag, where
                self.quest_ov.update(qd)

            def fill_tabs():
                self.update_factions(fac, now)
                self.aa_tab.update(p, now)
                if self.recorder and p.live:   # as it is now: the log may have finished loading since the tick
                    self.db_tab.me = p.me
                    self.db_tab.update(self.db, self.recorder.changes)
                    self.raid_tab.update(self.db, self.recorder.changes, qd['char'], self.exports.raids, self.exports.ach_mtime, now)
                    self.spell_tab.update(self.db)
                    self.item_tab.update(self.db, self.recorder.loot_changes, stamp, counts, names, where, best, qd['classes'])
            self.fill_tabs = fill_tabs
            fill_tabs()
            if self.view[0] in ('live', 'cur') or not hasattr(self, '_shown'):
                self.refresh()
                self._shown = True
            self.status.config(text=f'{p.me}  ·  {os.path.basename(self.path)}  ·  {lines:,} lines  ·  '
                                    f'{self.n_fights:,} fights  ·  {len(p.sessions):,} sessions'
                                    + (f'  ·  stance {stance or "?"}  ·  invocation {invoke or "?"}' if stance or invoke else '')
                                    + (f'  ·  gem 1 {self._gem}' if getattr(self, '_gem', None) else '')
                                    + (f'  ·  {self.bank.note}' if self.bank.note else ''))
            self.live.config(text='●  Live' if is_live else 'Loading log…', foreground='#4fbf6a' if is_live else DIM)
            n = applog.errors.count
            self.errs.config(text=f'⚠ {n} error{"s" * (n != 1)} · open app logs' if n else '')


def default_log():
    """Newest eqlog_*.txt in the folder of the last log opened, else in LOG_DIR."""
    last = os.path.dirname(load_cfg().get('last_log', ''))
    logs = glob.glob(os.path.join(last, 'eqlog_*.txt')) if last else []
    logs = logs or glob.glob(os.path.join(LOG_DIR, 'eqlog_*.txt'))
    return max(logs, key=os.path.getmtime) if logs else None


def update_mode(cfg):
    return 'off' if not cfg.get('update_check', True) else 'auto' if cfg.get('auto_update', True) else 'ask'


def install_update():
    """-> was a downloaded update put in place? Then start it and leave."""
    cfg = load_cfg()
    version = update.install(__version__)
    if version:
        cfg['updated_to'] = version
        save_cfg(cfg)
    return bool(version)


if __name__ == '__main__':
    applog.setup(load_cfg().get('log_level', 'INFO'))
    log.info('Starting v%s (Python %s)', __version__, sys.version.split()[0])
    if update.FROZEN:
        update.alone()   # from now on other windows of the app know of this one
        if update_mode(load_cfg()) == 'auto' and install_update():
            update.start(sys.argv[1:])
            sys.exit()
    root = tk.Tk()
    applog.hook_tk(root)
    path = sys.argv[1] if len(sys.argv) > 1 else default_log()
    if not path:
        log.warning('No eqlog_*.txt found in %s or the last folder used; asking', LOG_DIR)
    app = App(root, path)
    root.update()
    if getattr(sys, 'frozen', False):   # the picture shown since the exe was clicked; see build.bat
        try:
            import pyi_splash
            pyi_splash.close()
        except Exception:   # built without it
            log.debug('No splash picture', exc_info=True)
    root.mainloop()
    if app.restart:
        app.lock.acquire(timeout=10)   # kept: nothing may be saved for the next start once the exe is another one (resume._code)
        install_update()
        update.start(sys.argv[1:])
