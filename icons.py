"""Skill icons from the EQ install: spell icons by spell name, item icons for melee attacks."""
import glob
import logging
import os
import re
import time

from PIL import Image, ImageTk

import icon_data

# melee verb -> (sheet kind, icon id). 'item' ids index uifiles/default/dragitem*.dds (first id 500),
# 'spell' ids index Spells*.tga. Picked by eye from the Legends client art.
MELEE = {
    'hit': ('item', 597), 'slash': ('item', 575), 'strike': ('item', 602), 'slice': ('item', 589),
    'backstab': ('item', 604), 'pierce': ('item', 720), 'sting': ('item', 742), 'cleave': ('item', 553),
    'reave': ('item', 777), 'rend': ('item', 783), 'crush': ('item', 573), 'smash': ('item', 725),
    'smite': ('item', 726), 'maul': ('item', 578), 'slam': ('item', 737), 'sweep': ('item', 731),
    'bash': ('item', 537), 'kick': ('item', 504), 'punch': ('item', 503), 'shoot': ('item', 583),
    'throw': ('item', 736), 'claw': ('item', 738), 'bite': ('item', 744), 'gore': ('item', 770),
    'frenzy': ('spell', 49),
}
PLUS = re.compile(r'( \+\d+| \([^)]*\))+$')   # 'Bladestopper +6', 'Bladestopper (Exaltation)'
RANK = re.compile(r'(?: (?:Rk\. ?)?[IVXL]+| Rk\. ?\w+)$')
ICON, PER_SHEET, ROW = 40, 36, 6
log = logging.getLogger('eqparser.icons')
SPELL_ICON_FIELD = 76   # spells_us.txt column holding the Spells*.tga icon index


class Icons:
    def __init__(self, game_dir, size=18):
        self.ui = os.path.join(game_dir, 'uifiles', 'default')
        self.size = size
        self.spells = {}            # lowercase spell name -> icon index; filled by load_spells()
        self._sheets, self._imgs, self._by_name = {}, {}, {}
        self._items = {}            # lowercase item name -> icon number, from the wiki; filled on first use
        self._own, self._own_stamp, self._own_checked = {}, None, 0   # the same from the game's loot filter files
        self._ids = {}              # lowercase item name -> the game's item ids seen for it
        self.game_dir = game_dir

    def load_spells(self):
        """Slow (~1-2 s, 40 MB); safe to run in a worker thread."""
        names = {}
        try:
            with open(os.path.join(self.game_dir, 'spells_us.txt'), encoding='latin-1') as fh:
                for ln in fh:
                    f = ln.split('^', SPELL_ICON_FIELD + 1)
                    if len(f) > SPELL_ICON_FIELD and f[SPELL_ICON_FIELD].isdigit():
                        names.setdefault(f[1].lower(), int(f[SPELL_ICON_FIELD]))
        except OSError:
            log.warning('No spell data at %s; spells will have no icons', self.game_dir, exc_info=True)
        log.info('Loaded %d spell icons', len(names))
        self.spells = names

    def get(self, ability):
        """PhotoImage for a melee verb or spell name, or '' if none. Main (Tk) thread only."""
        img = self._by_name.get(ability)
        if img is not None:
            return img
        key = MELEE.get(ability)
        if key is None and self.spells:
            n = self.spells.get(ability.lower())
            if n is None:
                n = self.spells.get(RANK.sub('', ability).lower())
            key = n is not None and ('spell', n)
        img = self._image(key) if key else ''
        if key is not None:     # unknown spell before spells_us.txt loaded: retry later
            self._by_name[ability] = img
        return img

    def _image(self, key):
        img = self._imgs.get(key)
        if img is None:
            kind, n = key
            if kind == 'item':
                n -= 500
            sheet, pos = divmod(n, PER_SHEET)
            name = f'dragitem{sheet + 1}.dds' if kind == 'item' else f'Spells{sheet + 1:02}.tga'
            try:
                if name not in self._sheets:
                    self._sheets[name] = Image.open(os.path.join(self.ui, name)).convert('RGBA')
                r, c = divmod(pos, ROW)
                crop = self._sheets[name].crop((c * ICON, r * ICON, c * ICON + ICON, r * ICON + ICON))
                img = ImageTk.PhotoImage(crop.resize((self.size, self.size), Image.LANCZOS))
            except (OSError, ValueError):
                log.warning('Icon %s from %s unavailable', key, name, exc_info=True)
                img = ''
            self._imgs[key] = img
        return img

    def item_icon(self, icon_id, size=24):
        """PhotoImage of item icon number `icon_id` (500 = first tile of dragitem1.dds), or ''.
        The sheets hold 6x6 tiles in column order (tile 1 is below tile 0)."""
        key = ('icon', icon_id, size)
        img = self._imgs.get(key)
        if img is None:
            sheet, pos = divmod(icon_id - 500, PER_SHEET)
            name = f'dragitem{sheet + 1}.dds'
            c, r = divmod(pos, ROW)
            try:
                if name not in self._sheets:
                    self._sheets[name] = Image.open(os.path.join(self.ui, name)).convert('RGBA')
                crop = self._sheets[name].crop((c * ICON, r * ICON, c * ICON + ICON, r * ICON + ICON))
                img = ImageTk.PhotoImage(crop.resize((size, size), Image.LANCZOS))
            except (OSError, ValueError):
                log.warning('Item icon %s from %s unavailable', icon_id, name, exc_info=True)
                img = ''
            self._imgs[key] = img
        return img

    def _read_game_files(self):
        """userdata/LF_<character>_<server>.ini lists each item you set a loot filter on, with its icon:
        ITEM_ID^FILTER_ID^ICON_ID^ITEM_NAME. '/outputfile inventory' lists what you carry: Location, Name, ID, ...
        Looked at again every few seconds, read again when one changed."""
        if time.monotonic() - self._own_checked < 5:
            return
        try:
            game = glob.escape(self.game_dir)
            files = sorted(glob.glob(os.path.join(game, 'userdata', 'LF_*.ini')))
            bags = sorted(glob.glob(os.path.join(game, '*-Inventory.txt')))
            stamp = [(f, os.path.getmtime(f)) for f in files + bags]
            if stamp != self._own_stamp:
                own, ids = {}, {}
                for f in files:
                    with open(f, encoding='utf-8', errors='replace') as fh:
                        for ln in fh:
                            p = ln.rstrip().split('^', 3)
                            if len(p) == 4 and p[0].isdigit():   # skips the header line
                                name = PLUS.sub('', p[3]).lower()
                                ids.setdefault(name, set()).add(int(p[0]))
                                if p[2].isdigit() and int(p[2]) >= 500:
                                    own[name] = int(p[2])
                for f in bags:
                    with open(f, encoding='utf-8', errors='replace') as fh:
                        for ln in fh:
                            p = ln.split('\t')
                            if len(p) > 2 and p[2].isdigit() and int(p[2]):   # 0 = empty slot
                                ids.setdefault(PLUS.sub('', p[1]).lower(), set()).add(int(p[2]))
                self._own, self._ids, self._own_stamp = own, ids, stamp
        except OSError:   # the game may be writing it: keep what we had, try again next time
            log.warning('Cannot read the loot filter / inventory files in %s', self.game_dir, exc_info=True)
        self._own_checked = time.monotonic()

    def item_id(self, name):
        """The game's id for an item, or None: not in your loot filter or inventory files, or several share the name."""
        self._read_game_files()
        ids = self._ids.get(PLUS.sub('', name).lower(), ())
        return next(iter(ids)) if len(ids) == 1 else None

    def item_named(self, name, size=18):
        """Icon of an item by name (any '+3' or '(Exaltation)' ignored), or ''. The game's own number wins over the
        wiki's; a spell scroll with neither gets its spell's icon. Main (Tk) thread only."""
        self._read_game_files()
        if not self._items:
            for ln in icon_data.DATA.strip().splitlines():
                icon, names = ln.split('\t')
                self._items.update(dict.fromkeys(names.split('|'), int(icon)))
        key = PLUS.sub('', name).lower()
        n = self._own.get(key) or self._items.get(key)
        if n:
            return self.item_icon(n, size)
        return self.get(name.split(': ', 1)[1]) if name.startswith(('Spell: ', 'Song: ')) else ''

    def class_icon(self, name, size=24):
        """PhotoImage of a class's icon ('Shadow Knight', 'Bard'...), or ''. Main (Tk) thread only.
        Rects come from the '<Class>Icon' entries of EQUI_Animations.xml (Class.tga / MaleRace.tga)."""
        key = ('class', name, size)
        img = self._imgs.get(key)
        if img is not None:
            return img
        if not hasattr(self, '_class_rects'):
            self._class_rects = {}
            try:
                with open(os.path.join(self.ui, 'EQUI_Animations.xml'), encoding='latin-1') as fh:
                    xml = fh.read()
                for m in re.finditer(r'<Ui2DAnimation item="([A-Za-z ]+)Icon">(.*?)</Ui2DAnimation>', xml, re.S):
                    tex = re.search(r'<Texture>([^<]+)</Texture>', m[2])
                    box = re.search(r'<X>(\d+)</X>\s*<Y>(\d+)</Y>.*?<CX>(\d+)</CX>\s*<CY>(\d+)</CY>', m[2], re.S)
                    if tex and box:
                        self._class_rects[m[1]] = (tex[1], *map(int, box.groups()))
            except OSError:
                log.warning('No class icon data in %s', self.ui, exc_info=True)
        img = ''
        if name in self._class_rects:
            tex, x, y, w, h = self._class_rects[name]
            try:
                if tex not in self._sheets:
                    self._sheets[tex] = Image.open(os.path.join(self.ui, tex)).convert('RGBA')
                crop = self._sheets[tex].crop((x, y, x + w, y + h)).resize((size, size), Image.LANCZOS)
                img = ImageTk.PhotoImage(crop)
            except (OSError, ValueError):
                log.warning('Class icon %s unavailable', name, exc_info=True)
        self._imgs[key] = img
        return img
