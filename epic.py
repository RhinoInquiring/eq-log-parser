"""Epic 1.0 quest item tracker: checklist data, zone matching, and what the player already has.

Checklist from the EQ Legends wiki, "Epic 1.0 Checklist by Zones" (https://eqlwiki.com/Epic_1.0_Checklist_by_Zones).
The wiki leaves some items out on purpose (torches, notes, coins...), so they are not tracked here either.
"""
import glob
import logging
import os
import re
from bisect import bisect_right

log = logging.getLogger('eqparser.epic')

# item <TAB> zone <TAB> classes (';'-separated) <TAB> how to get it
DATA = """\
Torn Pages of Mastery	Cazic-Thule	Magician	Drop: alligators
Fleshbound Tome	East Karana	Druid	Drop: Dark Elf Corruptor (triggered)
Rain of Karana	East Karana	Magician	Quest: Tarbul Earthstrider
Chilled Tundra Root	Everfrost Peaks	Druid; Ranger	Forage
Chunk of Tundra	Everfrost Peaks	Druid	Drop: corrupted wooly mammoth
Gigantic Zweihander	Everfrost Peaks	Rogue	Drop: Karg Icebear
Clean Lakewater	Lake Rathetear	Druid	Drop: corrupted shaman
Symbol of Insanity	Lake Rathetear	Necromancer	Encounter: bone golem, failed apprentice, tortured soul
Unjeweled Dragon Head Hilt	Lake Rathetear	Warrior	Ground spawn (lake floor)
Diamond	Lake Rathetear	Warrior	Purchase or farm
Jacinth	Lake Rathetear	Warrior	Purchase or farm
Black Sapphire	Lake Rathetear	Warrior	Purchase or farm
Charred Scale	Lavastorm Mountains	Monk	Drop: Eejag (triggered)
Torn Page of Magi'kot pg. 3	Lower Guk	Magician	Drop: bloodthirsty ghoul
Ink of the Dark	Lower Guk	Enchanter	Quest: ink vial (ghoul scribe charm)
Shining Metallic Robes	Lower Guk	Enchanter	Drop: ghoul arch magus (x2)
The Idol	Lower Guk	Monk	Drop: Raster of Guk
Mithril Two-Handed Sword	Lower Guk	Rogue	Drop: The froglok king
Tainted Darksteel Shield	Nektulos Forest	Paladin	Drop: Kirak Vil
Stained Parchment Bottom	Neriak Third Gate	Rogue	Pickpocket: Tani N'Mar
Alluring Horn	Ocean of Tears	Bard	Drop: Quag Maelstrom (optional)
Ocean of Tears Seavines	Ocean of Tears	Druid	Drop: corrupted seafury cyclops
Robe of the Oracle	Ocean of Tears	Rogue	Drop: Oracle of K'Arnon
Totem of the Ice Bear	Permafrost	Beastlord	Encounter: Icebound Spirit (triggered)
Block of Permafrost	Permafrost	Warrior	Drop: Ice Giants
Heart of Frost	Permafrost	Warrior	Drop: goblin wizards
Empty Ink Vial	Qeynos Catacombs	Enchanter	NPC: Reania Jukle
Onyx Drake Gut	Rathe Mountains	Bard	Drop: Blackwing
Ancient Rock	Rathe Mountains	Druid	Drop: corrupted hill giant
Envy	Rathe Mountains	Shaman	Drop: Glaron the Wicked
Woe	Rathe Mountains	Shaman	Drop: Glaron the Wicked
Marr's Promise	Rathe Mountains	Shaman	Drop: Tabien the Goodly
Drake Spine	Rathe Mountains	Shadow Knight	Drop: Rharzar
Pegasus Feather Cloak	South Karana	Magician	Drop: Quillmane
Power of Fire	Solusek's Eye	Magician	Drop: lava / blazing elemental
Lord Gimblox's Signet Ring	Solusek's Eye	Cleric	Drop: Lord Gimblox
Robe of the Ishva	Splitpaw Lair	Rogue	Drop: Ishva Mal
Scent Gland	Toxxulia Forest	Berserker	Drop: Reeking Skunk
Ghoulbane	Upper Guk	Paladin; Shadow Knight	Drop: The froglok shin lord
Sir Edwin Motte's Head	West Freeport	Necromancer	Drop: Sir Edwin Motte
White Paper	Western Karana	Enchanter	Drop: Thrackin Griften
Maligar's Head	Western Karana	Bard	Drop: Maligar's Enraged Doppelganger (triggered)
Tiny Gem	Butcherblock Mountains	Shaman	Quest: lesser spirit (triggered)
Treanik's Tarnished Axe	Dagnor's Cauldron	Berserker	Trial: Praklion of the Cauldron (triggered)
Ripened Heartfruit	Greater Faydark	Druid; Ranger	Forage
Kedge Backbone	Kedge Keep	Bard	Drop: Phinigel Autropos
Kedge Cave Crystals	Kedge Keep	Druid	Drop: Corrupted Seahorse
Blazing Wand	Kedge Keep	Magician	Drop: Undertow
Staff of Elemental Mastery: Water	Kedge Keep	Magician	Drop: Phinigel Autropos
Robe of the Kedge	Kedge Keep	Rogue	Drop: Phinigel Autropos
Blue Crystal Staff	Kedge Keep	Wizard	Drop: Phinigel Autropos
Power of Earth	Lesser Faydark	Magician	Drop: faerie guard
Green Heartwood Branch	Lesser Faydark	Druid	Drop: Corrupted brownie
Totem of the Wolf	Lesser Faydark	Beastlord	Encounter: Spirit of Malevolence (triggered)
Power of Wind	Mistmoore	Magician	Drop: gypsy dancer
Black Dire Pelt	Mistmoore	Shaman	Drop: Black Dire
Stained Parchment Top	North Kaladim	Rogue	Pickpocket: Founy Jestands
Torn Page of Magi'kot pg. 2	Estate of Unrest	Magician	Drop: Tentacle Terrors
Gnashing Kobold Paw	Stonebrunt Mountains	Berserker	Drop: Gnashing Kobold
Totem of the Watcher	Stonebrunt Mountains	Beastlord	Encounter: Spirit of Torment (triggered)
Elemental Binder	The Hole	Magician	Drop: mobs in The Hole
Essence of a Ghost	The Hole	Enchanter	Drop: The Ghost of Kindle
Tainted Darksteel Sword	The Hole	Paladin	Drop: Keeper of the Tombs
Cell Key	The Hole	Shadow Knight	Drop: mimic in bank area
Blood of Kyrenna	The Hole	Shadow Knight	Drop: Kyrenna (triggered)
Heart of Kyrenna	The Hole	Shadow Knight	Drop: Kyrenna (triggered)
Head of Glohnor	The Hole	Shadow Knight	Drop: Mummy of Glohnor
Glohnor Wrappings	The Hole	Shadow Knight	Drop: Mummy of Glohnor
Red Wurm Gut	Burning Woods	Bard	Drop: Nezekezena or Phurzikon
Burning Embers	Burning Woods	Magician	Drop: Gylton, Phurzikon or Nezekezena
Dirt of Underfoot	Burning Woods	Magician	Drop: Slixin Klex
Sceptre of Ixiblat Fer	Burning Woods	Cleric	Drop: Ixiblat Fer (triggered)
Xolion Rod	Cabilis East	Enchanter	Drop: Vessel Drozlin
Singed Scroll	Chardok	Cleric	Drop: Overking Bathezid
Head of a Prince	Chardok	Enchanter	Drop: Prince Selrach Di'zok
A Metal Pipe	Chardok	Monk	Drop: iksar betrayer
Manisi Herb	Chardok	Necromancer	Drop: Grand Herbalist Mak'ha / Royal Sarnak Herbalist
Ancient Blade	Chardok	Warrior	Drop: Queen Velazul Di'zok
Torch of the Elements	City of Mist	Magician	Drop: Neh'Ashiir
Jade Reaver	City of Mist	Druid	Drop: black reaver
Icon of the High Scale	City of Mist	Shaman	Ground spawn in temple
Neh'Ashiir's Diary	City of Mist	Shaman	Drop: Neh'Ashiir (triggered)
Iksar Scale	City of Mist	Shaman	Drop: Lord Rak'Ashiir (triggered)
A Metal Pipe	Dreadlands	Monk	Drop: drolvarg pawbuster
Giant Sized Monocle	Dreadlands	Warrior	Drop: mountain giant patriarch
Green Tree Bark	Emerald Jungle	Druid	Drop: Corrupted Gorilla
Green Dragon Scales	Emerald Jungle	Warrior	Drop: Severilous
Totem of the Gorilla	Emerald Jungle	Beastlord	Encounter: Spirit of Rage (triggered)
Sands of the Mystics	Field of Bone	Enchanter	Drop: The Tangrin
Tiny Gem	Field of Bone	Shaman	Quest: lesser spirit (triggered)
Rose of Firiona	Firiona Vie	Druid; Ranger	Forage
Petrified Werewolf Skull	Karnor's Castle	Bard	Drop: Drolvarg Warlord
Pulsing Green Stone	Karnor's Castle	Druid	Drop: Venril Sathir (triggered)
A Metal Pipe	Karnor's Castle	Monk	Drop: drolvarg pawbuster
Gnarled Staff	Karnor's Castle	Wizard	Drop: Drusella Sathir
Power of Water	Kaesora	Magician	Drop: famished / hungered / gorged ravener
Bloodbeast Tooth	Lake of Ill Omen	Berserker	Drop: Impervious Bloodbeast (triggered)
Pure Lakewater	Lake of Ill Omen	Druid	Drop: Corrupted barracuda
Demon Fangs	Lake of Ill Omen	Monk	Drop: Xenevorash
Tears of Erollisi	Overthere	Magician	Drop: Captain Rottgrime
The One Key	Overthere	Enchanter	Ground spawn
Chromodrac Gut	Skyfire Mountains	Bard	Drop: Eldrig the Old
Immortals	Skyfire Mountains	Monk	Drop: any named mob (book)
Froglok Essence	Swamp of No Hope	Druid	Drop: Ulump Pujluk
Totem of the Alligator	Swamp of No Hope	Beastlord	Encounter: Spirit of Sorrow (triggered)
Pod of Seawater	Timorous Deep	Druid	Drop: Faydedar (triggered)
Severely Damaged Dragon Head Hilt	Timorous Deep	Warrior	Ground spawn (chessboard)
Shards of Broken Glass	Timorous Deep	Beastlord	Drop: adds after Draz Nurakk (x6)
Green Dragon Scales	Veeshan's Peak	Warrior	Drop: Hoshkar
Maniac's Garbled Tome	Warsliks Woods	Berserker	Drop: Raving Goblinmaster
Draz Nurakk's Head	Fungus Grove	Beastlord	Drop: Draz Nurakk
Jagged Claw of Rending	Fungus Grove	Beastlord	Bane weapon for the encounter
Copper Medal of War	Grimling Forest	Beastlord	Drop: named camp mob
Gem of the Void	Maiden's Eye	Beastlord	Drop: Xi Xaui / Akhevan death mobs (x2)
Chunk of Dense Fungal Padding	The Deep	Beastlord	Drop: ancient shrieker
Large Chunk of Perfect Acrylia Ore	The Grey	Beastlord	Drop: golems from golem traps
Spiroc Wingblade	Plane of Air	Warrior	Drop: Spiroc Lord
Amygdalan Tendril	Plane of Fear	Bard	Drop: Amygdalan warrior
Head of the Serpent	Plane of Fear	Enchanter	Drop: Wraith of a Shissir
Tainted Darksteel Breastplate	Plane of Fear	Paladin	Drop: thought destroyer
Soul Leech, Dark Sword of Blood	Plane of Fear	Shadow Knight	Drop: Fright, Dread or Terror
Child's Tear	Plane of Fear	Shaman	Drop: Iksar Broodling (triggered)
Ball of Everliving Golem	Plane of Fear	Warrior	Drop: Fright, Dread or Terror
Golem Sprocket	Plane of Fear	Wizard	Give to broken golem
Green Oil	Plane of Fear	Wizard	Drop: enraged golem (triggered)
Slime Blood of Cazic Thule	Plane of Fear	Necromancer	Drop: Cazic Thule / golems
Staff of Elemental Mastery: Earth	Plane of Hate	Magician	Drop: Magi P'Tasa
Essence of a Vampire	Plane of Hate	Enchanter	Drop: forsaken revenant
Eye of Innoruuk	Plane of Hate	Necromancer	Drop: mini-bosses
Shattered Emerald of Corruption	Plane of Hate	Ranger	Drop: mini-bosses or Innoruuk
Book of Souls	Plane of Hate	Rogue	Ground spawn (long respawn)
Decrepit Hide	Plane of Hate	Shadow Knight	Drop: ashenbone drake
Hand of the Maestro	Plane of Hate	Warrior	Drop: Maestro
Mark of Atonement	Plane of Hate	Paladin	Quest component
Crown of Elemental Mastery	Plane of Sky	Magician	Drop: seventh island mobs
Pegasus Feather Cloak	Plane of Sky	Magician	Drop: Keeper of Souls (alt)
Breath of Gwan	Plane of Sky	Monk	Drop: Gwan (triggered)
Silver Disc	Plane of Sky	Necromancer	Drop: azaracks (second island)
Spiroc Feathers	Plane of Sky	Necromancer	Drop: gorgalasks (third island)
Black Silk Cape	Plane of Sky	Necromancer	Drop: Keeper of Souls
Swirling Sphere of Color	Plane of Sky	Ranger	Drop: essence tamers
Blade of Abrogation	Plane of Sky	Shadow Knight	Drop: Plane of Sky mobs
Metal Bits	Trade/Vendor	Bard	Smithing
Red Dragon Scales	Trade/Vendor	Bard	Farm: Nagafen's Lair, The Hole, Skyfire
White Dragon Scales	Trade/Vendor	Bard	Farm: Permafrost, Dreadlands
Philter of Major Translocation	Trade/Vendor	Berserker	Alchemy
Quill	Trade/Vendor	Enchanter	Vendor
Piece of Parchment	Trade/Vendor	Enchanter	Vendor
Silk Swatch	Trade/Vendor	Monk	Source not stated
Song: Jonthan's Whistling Warsong	Trade/Vendor	Monk	Source not stated
Spell: Gather Shadows	Trade/Vendor	Monk	Source not stated
SoulFire	Trade/Vendor	Paladin	Prerequisite quest item
Fiery Avenger	Trade/Vendor	Paladin	Prerequisite quest item
Platinum Bar	Trade/Vendor	Shadow Knight	Purchase or trade
Enchanted Platinum Bar	Trade/Vendor	Shadow Knight	Made by an Enchanter
Diamond	Trade/Vendor	Warrior	Purchase or farm
Jacinth	Trade/Vendor	Warrior	Purchase or farm
Black Sapphire	Trade/Vendor	Warrior	Purchase or farm
Keg of Vox Tail Ale	Trade/Vendor	Warrior	Vendor
Rebreather	Trade/Vendor	Warrior	Purchase or Tinkering (x2)
Polished Acrylia Sphere	Trade/Vendor	Beastlord	Vendor: Grimling Forest
"""
# item -> icon number (the wiki's lucy_img_ID, same numbering as the client's dragitem*.dds sheets).
# Looked up once from the wiki's item pages; items with no wiki page have no icon.
ICON = {
    'A Metal Pipe': 601,
    'Alluring Horn': 594,
    'Amygdalan Tendril': 596,
    'Ancient Blade': 890,
    'Ancient Rock': 734,
    'Ball of Everliving Golem': 971,
    'Black Dire Pelt': 556,
    'Black Sapphire': 965,
    'Black Silk Cape': 842,
    'Blade of Abrogation': 603,
    'Blazing Wand': 809,
    'Block of Permafrost': 1138,
    'Blood of Kyrenna': 1157,
    'Blue Crystal Staff': 602,
    'Book of Souls': 789,
    'Breath of Gwan': 1155,
    'Burning Embers': 1084,
    'Cell Key': 1081,
    'Charred Scale': 1234,
    "Child's Tear": 1160,
    'Chilled Tundra Root': 583,
    'Chromodrac Gut': 853,
    'Chunk of Tundra': 1095,
    'Clean Lakewater': 584,
    'Crown of Elemental Mastery': 511,
    'Decrepit Hide': 555,
    'Demon Fangs': 801,
    'Diamond': 966,
    'Dirt of Underfoot': 767,
    'Drake Spine': 804,
    'Elemental Binder': 511,
    'Empty Ink Vial': 585,
    'Enchanted Platinum Bar': 1092,
    'Envy': 1183,
    'Essence of a Ghost': 528,
    'Essence of a Vampire': 1075,
    'Eye of Innoruuk': 1130,
    'Fiery Avenger': 519,
    'Fleshbound Tome': 865,
    'Froglok Essence': 507,
    'Ghoulbane': 519,
    'Giant Sized Monocle': 507,
    'Gigantic Zweihander': 519,
    'Gnarled Staff': 811,
    'Golem Sprocket': 731,
    'Green Dragon Scales': 1233,
    'Green Heartwood Branch': 601,
    'Green Oil': 697,
    'Green Tree Bark': 1233,
    'Hand of the Maestro': 918,
    'Head of Glohnor': 982,
    'Head of a Prince': 1231,
    'Head of the Serpent': 698,
    'Heart of Frost': 1003,
    'Heart of Kyrenna': 1003,
    'Icon of the High Scale': 895,
    'Iksar Scale': 1234,
    'Immortals': 865,
    'Ink of the Dark': 697,
    'Jacinth': 767,
    'Jade Reaver': 1164,
    'Kedge Backbone': 907,
    'Kedge Cave Crystals': 959,
    'Keg of Vox Tail Ale': 979,
    "Lord Gimblox's Signet Ring": 1148,
    "Maligar's Head": 982,
    'Manisi Herb': 1196,
    'Mark of Atonement': 645,
    "Marr's Promise": 805,
    'Metal Bits': 1031,
    'Mithril Two-Handed Sword': 519,
    "Neh'Ashiir's Diary": 865,
    'Ocean of Tears Seavines': 1200,
    'Onyx Drake Gut': 853,
    'Pegasus Feather Cloak': 659,
    'Petrified Werewolf Skull': 744,
    'Piece of Parchment': 870,
    'Platinum Bar': 1092,
    'Pod of Seawater': 584,
    'Power of Earth': 767,
    'Power of Fire': 964,
    'Power of Water': 963,
    'Power of Wind': 966,
    'Pulsing Green Stone': 957,
    'Pure Lakewater': 584,
    'Quill': 755,
    'Rain of Karana': 963,
    'Rebreather': 1023,
    'Red Dragon Scales': 1232,
    'Red Wurm Gut': 853,
    'Ripened Heartfruit': 1037,
    'Robe of the Ishva': 940,
    'Robe of the Kedge': 940,
    'Robe of the Oracle': 838,
    'Rose of Firiona': 721,
    'Sands of the Mystics': 1076,
    'Sceptre of Ixiblat Fer': 822,
    'Severely Damaged Dragon Head Hilt': 1231,
    'Shattered Emerald of Corruption': 958,
    'Shining Metallic Robes': 929,
    'Silk Swatch': 823,
    'Silver Disc': 646,
    'Singed Scroll': 861,
    'Slime Blood of Cazic Thule': 526,
    'Soul Leech, Dark Sword of Blood': 519,
    'SoulFire': 519,
    'Spiroc Feathers': 1146,
    'Spiroc Wingblade': 588,
    'Staff of Elemental Mastery: Earth': 811,
    'Staff of Elemental Mastery: Water': 811,
    'Stained Parchment Bottom': 864,
    'Stained Parchment Top': 864,
    'Swirling Sphere of Color': 507,
    'Symbol of Insanity': 648,
    'Tainted Darksteel Breastplate': 624,
    'Tainted Darksteel Shield': 758,
    'Tainted Darksteel Sword': 577,
    'Tears of Erollisi': 963,
    'The Idol': 893,
    'The One Key': 1077,
    'Tiny Gem': 961,
    'Torch of the Elements': 559,
    'Unjeweled Dragon Head Hilt': 1231,
    'White Dragon Scales': 1088,
    'White Paper': 504,
    'Woe': 580,
    'Xolion Rod': 811,
}
ANYWHERE = 'Trade/Vendor'
CLASSES = {'WAR': 'Warrior', 'CLR': 'Cleric', 'PAL': 'Paladin', 'RNG': 'Ranger', 'SHD': 'Shadow Knight',
           'DRU': 'Druid', 'MNK': 'Monk', 'BRD': 'Bard', 'ROG': 'Rogue', 'SHM': 'Shaman', 'NEC': 'Necromancer',
           'WIZ': 'Wizard', 'MAG': 'Magician', 'ENC': 'Enchanter', 'BST': 'Beastlord', 'BER': 'Berserker'}
ABBR = {v: k for k, v in CLASSES.items()}

# wiki zone name / game zone name -> one key. Game names carry 'The ', ' - Solo', ' 2 (Adaptive)' etc.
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


def load():
    rows = []
    for ln in DATA.splitlines():
        item, zone, classes, how = ln.split('\t')
        rows.append({'item': item, 'zone': zone, 'zkey': zone_key(zone), 'key': item_key(item),
                     'classes': [c.strip() for c in classes.split(';')], 'how': how})
    return rows


ITEMS = load()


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


def checklist(zone, classes, have, all_zones=False):
    """Rows for a zone (or every zone), own classes first, then by item. Each row adds 'have' and 'mine'."""
    zk = zone_key(zone) if zone else None
    out = []
    for r in ITEMS:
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
    rows = checklist('The Hole 4 (Refined)', ['Shadow Knight'], {'cell key'})
    assert rows[0]['mine'] and not rows[0]['have'] and len(rows) == 8, rows[0]
    assert [r['item'] for r in rows if r['have']] == ['Cell Key']
    assert len(checklist(None, [], set(), all_zones=True)) == len(ITEMS)
    assert ICON['Ghoulbane'] == 519 and all(r['item'] in ICON for r in ITEMS if r['zone'] == 'The Hole' and r['item'] != 'Glohnor Wrappings')
    print('ok')
