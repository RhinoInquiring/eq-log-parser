"""Rebuild faction_data.py: which mobs and quests raise or lower each faction, from eqlwiki.com.

Usage: py tools/build_factions.py [saved.json]
About 150 requests to the wiki API, one at a time; under a minute. With a file name, the pages are read from it, or saved
to it if it does not exist yet. Only the direction is taken: the amounts on the wiki are not this game's (of 100 checked
against a real log, 93 were different), the directions are (1,236 of 1,242). Descriptions are left on the wiki.
"""
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from build_catalog import query
from build_items import LINK, field, level
from build_locs import coords
from build_quests import clean
from factions import key

OUT = os.path.join(ROOT, 'faction_data.py')


def fetch():
    """{title: wikitext} of every faction and mob page."""
    pages = {}
    for template in ('Factionpage', 'Namedmobpage'):
        for d in query(generator='embeddedin', geititle=f'Template:{template}', geinamespace=0, geilimit=50, prop='revisions',
                       rvprop='content', rvslots='main'):
            for p in d.get('pages', {}).values():
                if 'revisions' in p:
                    pages[p['title']] = p['revisions'][0]['slots']['main']['*']
    print(len(pages), 'pages fetched')
    return pages


def links(s):
    """[(page title, text shown, what follows)] of a bullet list, one per line."""
    out = []
    for ln in s.splitlines():
        if ln.strip().startswith('*') and (m := LINK.search(ln)):
            title = m[1].strip().replace('_', ' ')
            out.append((title[:1].upper() + title[1:], clean(m[2] or m[1]).strip(), clean(re.sub(r'<[^>]*>', '', ln[m.end():])).strip()))
    return out


def build(pages):
    out, mobs = {}, {}
    for title, page in pages.items():
        if re.search(r'^\|\s*(opposing_)?factions\s*=', page, re.M):
            pts = coords(field(page, 'location'))
            pts.sort(key=lambda p: -int(m[1]) if (m := re.match(r'(\d+)%', p[2])) else 0)
            mobs[title] = [clean(field(page, 'zone')), level(clean(field(page, 'level'))), list(pts[0][:2]) if pts else None]
    for title, page in pages.items():
        if not re.search(r'\{\{Factionpage', page, re.I):
            continue
        f = out[key(title)] = {'name': re.sub(r' \(faction\)$', '', title, flags=re.I), 'page': title}
        for way in ('raise', 'lower'):
            f[way] = {}   # (mob's page, zone) -> row
            f[way + '_quests'] = list(dict.fromkeys((t, shown) for t, shown, _ in links(field(page, 'quests_' + way))))
            for t, shown, note in links(field(page, 'mobs_' + way)):
                zone, lvl, at = mobs.get(t, ['', '', None])
                told = re.sub(r'^\(|\)$', '', note).split(' - ')[0].strip()   # '(Neriak Commons - Quest NPC)'
                f[way][t, told or zone] = [shown, told or zone, lvl, at]
    for title in mobs:
        for name, sign in (('factions', -1), ('opposing_factions', 1)):
            for t, _, note in links(field(pages[title], name)):
                f = out.get(key(t))
                n = re.match(r'\(\s*([-+]?)\s*\d*', note)
                up = sign > 0 if not n or not n[1] else n[1] == '+'
                if f and not any(m == title for way in ('raise', 'lower') for m, _ in f[way]):   # its own page forgot this mob
                    zone, lvl, at = mobs[title]
                    f['raise' if up else 'lower'][title, zone] = [re.sub(r' \(.*\)$', '', title), zone, lvl, at]
    for f in out.values():
        for way in ('raise', 'lower'):
            f[way] = sorted(f[way].values(), key=lambda r: (r[1], r[0].lower()))
    return sorted(out.values(), key=lambda f: f['name'].lower())


def check():
    fac = """{{Factionpage|
| quests_raise =
* [[Orc Ears|Ears]]
| quests_lower =
| mobs_raise =
* [[Elf Guard]] <span class='fmz'>(Kelethin - Quest NPC)</span>
| mobs_lower =
* [[orc pawn (Crush)|orc pawn]]  <span class='fmz'>(Crushbone)</span>

}}
= Route =
* [[Nonsense]]"""
    mob = "{{Namedmobpage\n| level = 4 - 6\n| zone = [[Crushbone]]\n| location = 5% @ (1, 2), 95% @ (3, 4)\n| factions =\n* [[Orcs]] <span>(-30)</span>\n| opposing_factions =\n* [[Elves]] <span>(10)</span>\n}}"
    f = build({'Orcs (Faction)': fac, 'Orc pawn (Crush)': mob, 'Orc chief (Crush)': mob, 'Elves': '{{Factionpage|\n}}'})
    assert f[1] == {'name': 'Orcs', 'page': 'Orcs (Faction)', 'raise': [['Elf Guard', 'Kelethin', '', None]], 'raise_quests': [('Orc Ears', 'Ears')],
                    'lower': [['Orc chief', 'Crushbone', '4-6', [3, 4]], ['orc pawn', 'Crushbone', '4-6', [3, 4]]], 'lower_quests': []}, f[1]
    assert [r[0] for r in f[0]['raise']] == ['Orc chief', 'Orc pawn'] and not f[0]['lower'], f[0]


if __name__ == '__main__':
    check()
    saved = sys.argv[1] if len(sys.argv) > 1 else None
    if saved and os.path.exists(saved):
        with open(saved, encoding='utf-8') as fh:
            pages = json.load(fh)
    else:
        pages = fetch()
        if saved:
            with open(saved, 'w', encoding='utf-8') as fh:
                json.dump(pages, fh)
    data = build(pages)
    assert len(data) > 200, 'far fewer factions than expected; faction_data.py left as it was'
    rows = [json.dumps({k: v for k, v in f.items() if v}, ensure_ascii=False, separators=(',', ':')) for f in data]
    assert not any("'''" in r for r in rows)
    with open(OUT, 'w', encoding='utf-8', newline='\n') as fh:
        fh.write('"""What raises and lowers each faction, from eqlwiki.com (CC BY-NC-SA 4.0). Generated by tools/build_factions.py; do not edit.\n\n'
                 'One faction per line, as JSON. page: its wiki page. raise, lower: [mob, zone, level, /loc].\n'
                 'raise_quests, lower_quests: [wiki page, name]."""\n' "DATA = r'''\n" + '\n'.join(rows) + "\n'''\n")
    n = {k: sum(len(f[k]) for f in data) for k in ('raise', 'lower', 'raise_quests', 'lower_quests')}
    print(f'{len(data)} factions; {n}; {sum(any(f[k] for k in n) for f in data)} with something. Wrote {OUT}')
