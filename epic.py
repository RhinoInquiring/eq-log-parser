"""Zone and item names as the game writes them, what you hold (the game's inventory export plus the log), and the class epics' items by zone,
whose list comes from EQL Lookup."""
import glob
import logging
import os
import re
from bisect import bisect_right

log = logging.getLogger('eqparser.epic')

CLASSES = {'WAR': 'Warrior', 'CLR': 'Cleric', 'PAL': 'Paladin', 'RNG': 'Ranger', 'SHD': 'Shadow Knight',
           'DRU': 'Druid', 'MNK': 'Monk', 'BRD': 'Bard', 'ROG': 'Rogue', 'SHM': 'Shaman', 'NEC': 'Necromancer',
           'WIZ': 'Wizard', 'MAG': 'Magician', 'ENC': 'Enchanter', 'BST': 'Beastlord', 'BER': 'Berserker'}
ABBR = {v: k for k, v in CLASSES.items()}

# the site's zone name / game zone name -> one key. Game names carry 'The ', ' - Solo', ' 2 (Adaptive)' etc.
ALIASES = {
    'upper guk': 'city of guk', 'lower guk': 'ruins of old guk', 'cazic-thule': 'temple of cazic-thule',
    'splitpaw lair': 'lair of the splitpaw', 'permafrost caverns': 'permafrost', 'permafrost keep': 'permafrost',
    'mistmoore': 'castle of mistmoore', 'cabilis east': 'cabilis', 'east cabilis': 'cabilis',
    'south karana': 'southern plains of karana', 'western karana': 'western plains of karana',
    'east karana': 'eastern plains of karana', 'qeynos catacombs': 'qeynos aqueduct system',
    'north kaladim': 'northern kaladim', 'neriak third gate': 'neriak - third gate',
}


def zone_key(name):
    z = re.sub(r'( \d+ \([^)]*\))$', '', name.strip())      # ' 2 (Adaptive)' instance tiers
    z = re.sub(r' - (Solo|Group)$', '', z).lower()
    z = z[4:] if z.startswith('the ') else z
    return ALIASES.get(z, z)


def plain_name(name):
    """'Bladestopper +6' / 'Bladestopper (Exaltation)' -> 'Bladestopper': the name quest pages use."""
    return re.sub(r' (\+\d+|\([^)]*\))$', '', name.strip())


def item_key(name):
    """'Bladestopper +6' / 'Bladestopper (Exaltation)' / 'A Metal Pipe (Fi)' -> 'bladestopper' etc."""
    return plain_name(name).lower()


def player_classes(game_dir, name_server):
    """Classes from the game's '<Name>_<server>-<CLS>-Spellbook.txt' / '-MissingSpells.txt' exports."""
    found = set()
    for f in glob.glob(os.path.join(game_dir, f'{name_server}-*-*.txt')):
        abbr = os.path.basename(f)[len(name_server) + 1:].split('-')[0].upper()
        if abbr in CLASSES:
            found.add(CLASSES[abbr])
    return sorted(found)


PLACES = ('Worn', 'Bags', 'Bank', 'Shared bank', 'Key ring')
RE_SPOT = re.compile(r'^(SharedBank|Bank|General) ?(\d+)(-)?')


def place(location):
    """(one of PLACES, the exact spot) for the export's Location column: 'Bank2-Slot5' -> ('Bank', 'Bank 2')."""
    if m := RE_SPOT.match(location):
        if m[1] == 'General':
            return 'Bags', f'Bag {m[2]}' if m[3] else f'Inventory slot {m[2]}'
        return ('Bank', f'Bank {m[2]}') if m[1] == 'Bank' else ('Shared bank', f'Shared bank {m[2]}')
    if location in ('Equipment', 'Augmentation', 'Activated') or location.startswith('KeyRing'):
        return 'Key ring', 'Key ring'
    return ('Bags', 'On cursor') if location.startswith('Held') else ('Worn', 'Worn')


def where_text(spots, only=None):
    """{(place, spot): how many} -> 'Bag 3 ×2 · Bank 1', in the order of PLACES; `only` one place."""
    rows = sorted(((p, s, n) for (p, s), n in (spots or {}).items() if only in (None, p)), key=lambda r: PLACES.index(r[0]))
    return ' · '.join(s + (f' ×{n}' if n > 1 and len(rows) > 1 else '') for _, s, n in rows)


class Inventory:
    """Item keys in the game's '<Name>_<server>-Inventory.txt' export (/outputfile inventory); reread on change."""

    def __init__(self, game_dir, name_server):
        self.path = os.path.join(game_dir, f'{name_server}-Inventory.txt')
        self.mtime, self.keys = None, set()
        self.counts, self.names = {}, {}   # item key -> how many held / name as the game writes it
        self.where = {}   # item key -> {(place, spot): how many}
        self.best = {}    # item key -> (highest + you hold, is its Amplification slot filled?)

    def refresh(self):
        try:
            m = os.path.getmtime(self.path)
        except OSError:
            self.mtime, self.keys, self.counts, self.names, self.where, self.best = None, set(), {}, {}, {}, {}
            return
        if m == self.mtime:
            return
        exalted = []   # (key, place) of '(Exaltation)' rows: sockets of an item, not another copy of it
        counts, names, where, best, host = {}, {}, {}, {}, None   # host = (location, key) of the last item with a +
        try:
            with open(self.path, encoding='latin-1') as fh:
                next(fh, None)                                  # Location  Name  ID  Count  Slots
                for ln in fh:
                    p = ln.rstrip('\r\n').split('\t')
                    if len(p) >= 2 and p[1] and p[1] != 'Empty' and p[0] != 'KeyRing':   # that one is a second header
                        k = item_key(p[1])
                        if m_plus := re.search(r' \+(\d+)$', p[1].strip()):
                            host = (p[0], k)
                            best[k] = max(best.get(k, (0, False)), (int(m_plus[1]), False))
                        elif host and p[0] == host[0] + '-Slot11' and best[host[1]][0] == 11:   # the slot +11 opens
                            best[host[1]] = (11, True)
                        names.setdefault(k, plain_name(p[1]))
                        if p[1].strip().endswith('(Exaltation)'):
                            exalted.append((k, place(p[0])))
                            continue
                        n = int(p[3]) if len(p) > 3 and p[3].isdigit() else 1
                        counts[k] = counts.get(k, 0) + max(n, 1)
                        at = where.setdefault(k, {})
                        at[place(p[0])] = at.get(place(p[0]), 0) + max(n, 1)
        except OSError:
            log.exception('Cannot read inventory export %s', self.path)
            return
        for k, at in exalted:   # you hold only its exaltation: still listed, once
            if k not in counts:
                counts[k], where[k] = 1, {at: 1}
        self.mtime, self.keys, self.counts, self.names, self.where, self.best = m, set(counts), counts, names, where, best
        log.info('Inventory export read: %d distinct items', len(counts))

    def live(self, events):
        """(counts, names, where, best) as of now: the export plus what the log says happened since. events = Parser.bag:
        'loot' = new in your bags, 'into' = looted and merged into the copy you hold, 'merge' = you made one of two, 'gone' = destroyed or handed over."""
        counts, names, best = dict(self.counts), dict(self.names), dict(self.best)
        where, new = {k: dict(at) for k, at in self.where.items()}, ('Bags', 'Bags (new loot)')

        def add(k, n):
            counts[k] = counts.get(k, 0) + n
            at = where.setdefault(k, {})
            at[new] = at.get(new, 0) + n

        def drop(k, n):   # the log does not say which copy: new loot first, then bags, what you wear last
            counts[k] = counts.get(k, 0) - n
            if counts[k] <= 0:
                for d in (counts, where, best):
                    d.pop(k, None)
                return
            at = where[k]
            for spot in sorted(at, key=lambda s: (s != new, s[0] == 'Worn', PLACES.index(s[0]))):
                n, at[spot] = n - min(n, at[spot]), at[spot] - min(n, at[spot])
                if not at[spot]:
                    del at[spot]

        for t, name, what, n in events[bisect_right(events, self.mtime or 0, key=lambda e: e[0]):]:
            if name.endswith('(Exaltation)'):
                continue
            k = item_key(name)
            if what == 'loot' or what == 'into' and k not in counts:
                add(k, n)
            elif what == 'gone' or what == 'merge' and counts.get(k, 0) > 1:
                drop(k, n)
            if k in counts:   # not so for spells: those merge too
                names.setdefault(k, plain_name(name))   # quest steps name it without the +
                if what != 'gone' and (plus := re.search(r' \+(\d+)$', name)):
                    best[k] = max(best.get(k, (0, False)), (int(plus[1]), False))
        return counts, names, where, best


def checklist(items, zone, classes, have, all_zones=False):
    """items = lookup.Data.epics. Rows for a zone (or every zone), own classes first, then by item. Each row adds 'have' and 'mine'."""
    zk = zone_key(zone) if zone else None
    out = []
    for r in items:
        if all_zones or r['zkey'] == zk:
            mine = any(c in classes for c in r['classes'])
            out.append({**r, 'have': r['key'] in have, 'mine': mine})
    out.sort(key=lambda r: (not r['mine'], r['have'], r['zone'] if all_zones else '', r['item']))
    return out


if __name__ == '__main__':
    assert zone_key('The Hole') == zone_key('The Hole 2 (Adaptive)') == 'hole'
    assert zone_key('The City of Guk') == zone_key('Upper Guk') and zone_key('Karnor\'s Castle - Solo') == "karnor's castle"
    assert zone_key('Neriak - Third Gate') == zone_key('Neriak Third Gate')
    assert plain_name('Bladestopper +6') == 'Bladestopper'
    assert item_key('Bladestopper +6') == item_key('Bladestopper (Exaltation)') == 'bladestopper'
    assert [place(x) for x in ('General 3-Slot5', 'General 3', 'Bank2-Slot5-Slot1', 'SharedBank1', 'Equipment', 'Ear-Slot2', 'Any Slot')] == [
        ('Bags', 'Bag 3'), ('Bags', 'Inventory slot 3'), ('Bank', 'Bank 2'), ('Shared bank', 'Shared bank 1'), ('Key ring', 'Key ring'),
        ('Worn', 'Worn'), ('Worn', 'Worn')]
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        with open(os.path.join(d, 'Hero_x-Inventory.txt'), 'w') as fh:
            fh.write('Location\tName\tID\tCount\tSlots\nBank2-Slot1\tBone Chips\t1\t20\t0\nGeneral 3-Slot1\tBone Chips\t1\t5\t0\n'
                     'Bank2-Slot2\tEmpty\t0\t0\t0\nKeyRing\tName\tID\nEquipment\tFine Hat +2\t9\n'
                     'Any Slot\tFine Axe +11\t8\nAny Slot-Slot11\tFine Axe (Exaltation)\t8\nPrimary\tDull Axe +11\t7\nPrimary-Slot11\tEmpty\t0\n'
                     'Ear-Slot7\tLone Ring (Exaltation)\t6\n')
        inv = Inventory(d, 'Hero_x')
        inv.refresh()
    assert inv.counts == {'bone chips': 25, 'fine hat': 1, 'fine axe': 1, 'dull axe': 1, 'lone ring': 1}, inv.counts
    assert inv.best == {'fine hat': (2, False), 'fine axe': (11, True), 'dull axe': (11, False)}, inv.best
    at = inv.mtime + 1
    c, n, w, b = inv.live([(at - 9, 'Bone Chips', 'gone', 25), (at, 'Bone Chips', 'loot', 3), (at, 'Bone Chips', 'gone', 5), (at, 'Fine Hat +3', 'into', 1),
                           (at, 'Dull Axe +2', 'loot', 1), (at, 'Dull Axe +11', 'merge', 1), (at, "Turgur's Insects VII", 'merge', 1),
                           (at, 'New Cap +1', 'loot', 1), (at, 'New Cap +1', 'loot', 1), (at, 'New Cap +2', 'merge', 1), (at, 'Fine Axe (Exaltation)', 'gone', 1),
                           (at, 'Lone Ring', 'gone', 1)])
    assert c == {'bone chips': 23, 'fine hat': 1, 'fine axe': 1, 'dull axe': 1, 'new cap': 1}, c
    assert w['bone chips'] == {('Bags', 'Bag 3'): 3, ('Bank', 'Bank 2'): 20} and w['new cap'] == {('Bags', 'Bags (new loot)'): 1}, w
    assert b == {'fine hat': (3, False), 'fine axe': (11, True), 'dull axe': (11, False), 'new cap': (2, False)} and n['new cap'] == 'New Cap', b
    assert inv.counts['bone chips'] == 25   # the export itself is left alone
    bones = inv.where['bone chips']
    assert where_text(bones) == 'Bag 3 ×5 · Bank 2 ×20' and where_text(bones, 'Bank') == 'Bank 2' and where_text(None) == ''
    hole = lambda item, *classes: {'item': item, 'key': item_key(item), 'zone': 'The Hole', 'zkey': 'hole', 'classes': list(classes), 'how': 'Drop'}
    items = [hole('Cell Key', 'Shadow Knight'), hole('A Gem', 'Monk'), hole('Blade', 'Shadow Knight'), {**hole('Far', 'Shadow Knight'), 'zkey': 'halas'}]
    rows = checklist(items, 'The Hole 4 (Refined)', ['Shadow Knight'], {'cell key'})
    assert [(r['item'], r['mine'], r['have']) for r in rows] == [('Blade', True, False), ('Cell Key', True, True), ('A Gem', False, False)], rows
    assert len(checklist(items, None, [], set(), all_zones=True)) == 4 and checklist([], 'The Hole', [], set()) == []
    print('ok')
