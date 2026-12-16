"""Epic 1.0 quest item tracker: checklist data, zone matching, and what the player already has.

Checklist from the EQ Legends wiki, "Epic 1.0 Checklist by Zones" (https://eqlwiki.com/Epic_1.0_Checklist_by_Zones).
The wiki leaves some items out on purpose (torches, notes, coins...), so they are not tracked here either.
"""
import glob
import logging
import os
import re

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


def item_key(name):
    """'Bladestopper +6' / 'Bladestopper (Exaltation)' / 'A Metal Pipe (Fi)' -> 'bladestopper' etc."""
    return re.sub(r' (\+\d+|\([^)]*\))$', '', name.strip()).lower()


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


class Inventory:
    """Item keys in the game's '<Name>_<server>-Inventory.txt' export (/outputfile inventory); reread on change."""

    def __init__(self, game_dir, name_server):
        self.path = os.path.join(game_dir, f'{name_server}-Inventory.txt')
        self.mtime, self.keys = None, set()
        self.counts, self.names = {}, {}   # item key -> how many held / name as the game writes it

    def refresh(self):
        try:
            m = os.path.getmtime(self.path)
        except OSError:
            self.mtime, self.keys, self.counts, self.names = None, set(), {}, {}
            return
        if m == self.mtime:
            return
        counts, names = {}, {}
        try:
            with open(self.path, encoding='latin-1') as fh:
                next(fh, None)                                  # Location  Name  ID  Count  Slots
                for ln in fh:
                    p = ln.rstrip('\r\n').split('\t')
                    if len(p) >= 2 and p[1] and p[1] != 'Empty':
                        k = item_key(p[1])
                        n = int(p[3]) if len(p) > 3 and p[3].isdigit() else 1
                        counts[k] = counts.get(k, 0) + max(n, 1)
                        names.setdefault(k, re.sub(r' (\+\d+|\([^)]*\))$', '', p[1].strip()))
        except OSError:
            log.exception('Cannot read inventory export %s', self.path)
            return
        self.mtime, self.keys, self.counts, self.names = m, set(counts), counts, names
        log.info('Inventory export read: %d distinct items', len(counts))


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
    assert item_key('Bladestopper +6') == item_key('Bladestopper (Exaltation)') == 'bladestopper'
    rows = checklist('The Hole 4 (Refined)', ['Shadow Knight'], {'cell key'})
    assert rows[0]['mine'] and not rows[0]['have'] and len(rows) == 8, rows[0]
    assert [r['item'] for r in rows if r['have']] == ['Cell Key']
    assert len(checklist(None, [], set(), all_zones=True)) == len(ITEMS)
    assert ICON['Ghoulbane'] == 519 and all(r['item'] in ICON for r in ITEMS if r['zone'] == 'The Hole' and r['item'] != 'Glohnor Wrappings')
    print('ok')
