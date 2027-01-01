"""Writes tools/site_sample.json: the few pages of EQL Lookup the self-tests need, as the site has them, so they run without it (lookup.sample()).

py -3.13 tools/site_sample.py [address of the site]"""
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parent))
import lookup   # noqa: E402

QUESTS = ['Druid Epic Quest', 'Cleric Epic Quest', 'Warrior Epic Quest', 'Monk Epic Quest', 'Paladin Epic Quest', 'Honey Mead for Trumpy',
          'Monk Plane of Sky Tests', "Crusader's Tests", "Sebilis and Veeshan's Peak Key Quest", 'A Job for Nanrum', 'Bone Chips (Kaladim)', 'Bone Chips Felwithe', 'Slave Keys',
          'Key to Charasis Quest', 'Hate, Betrayal, and Trust', 'The Fiery Avenger', 'Left Goblin Ears']
ITEMS = ['Ghoulbane', 'Enshrouded Veil', 'Spirit Wracked Urn']   # with their pages
ROWS = ['Locustlure', 'Backpack', 'Hematite', "Bone Chips (Golin's)", 'Left Goblin Ear', 'Bone-Clasped Girdle', 'Rat Ears', 'Diamond']   # in the list only
SAME = ['claw of the savage spirit', 'bone chips']                # every item of this name
FACTIONS = ['Crushbone Orcs']

site = sys.argv[1] if len(sys.argv) > 1 else lookup.SITE
index, every = lookup.fetch(f'{site}/index.json'), lookup.fetch(f'{site}/quests.json')
at = lambda r, n: r[n] if len(r) > n else lookup.slug(r[0])
pages = {}


def page(kind, rows, n, names):
    for name in names:
        where = at(next(r for r in rows if r[0] == name), n)
        pages[f'{kind}/{where}'] = lookup._page(site, kind, where)


page('quest', index['quests'], 5, QUESTS)
page('item', index['items'], 10, ITEMS)
page('faction', index['factions'], 5, FACTIONS)
for p in pages.values():
    p.pop('know', None)
mine = {k.split('/')[1]: every['quests'][k.split('/')[1]] for k in pages if k.startswith('quest/')}
named = {i[0] for q in mine.values() for i in q['items']} | {*ITEMS, *ROWS}
mobs = {m[1] for q in mine.values() for role in q['mobs'].values() for m in role} | {
    m[0] for k, p in pages.items() if k.startswith('faction/') for way in ('raise', 'lower') for m in p[way]}
index['items'] = [r for r in index['items'] if r[0] in named or lookup.item_key(r[0]) in SAME]
index['mobs'] = [r for r in index['mobs'] if r[7] in mobs]
index['quests'] = [r for r in index['quests'] if at(r, 5) in mine]
index['factions'] = [r for r in index['factions'] if r[0] in FACTIONS]
missing = {*ROWS} - {r[0] for r in index['items']}
assert not missing, missing
index = {k: index[k] for k in ('zones', 'slots', 'classes', 'stats', 'spells', 'items', 'mobs', 'quests', 'factions')}
index['spells'] = [[s[0]] for s in index['spells']]
# a quest's page is its entry in quests.json plus 'plan': saved once, lookup.sample() takes it for both
epics = [e for e in every['epics'] if {'Druid', 'Monk', 'Paladin', 'Warrior'} & {*e[3]}]
with open(HERE / 'site_sample.json', 'w', encoding='utf-8', newline='\n') as fh:
    json.dump({'index': index, 'epics': epics, 'pages': pages}, fh, ensure_ascii=False, separators=(',', ':'))
print(len(index['items']), 'items,', len(index['mobs']), 'NPCs,', len(mine), 'quests,', os.path.getsize(HERE / 'site_sample.json') // 1000, 'KB')
