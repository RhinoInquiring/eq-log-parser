"""Skill icons from the EQ install: spell icons by spell name, item icons for melee attacks."""
import logging
import os
import re

from PIL import Image, ImageTk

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
