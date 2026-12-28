"""Rebuild item_data.py: facts about every item on eqlwiki.com: stats, who drops and sells it, how it is made, what it
is used for and the quests it belongs to. Written notes and lore texts are left on the wiki.

Usage: py tools/build_items.py [saved.json]
About 400 requests to the wiki API, one at a time; takes a minute. With a file name, the pages are read from it, or saved
to it if it does not exist yet.
"""
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from build_catalog import query
from build_locs import coords
from build_quests import clean
from catalog import zone_keys

OUT = os.path.join(ROOT, 'item_data.py')
LINK = re.compile(r'\[\[:?([^|\]#]*)[^|\]]*(?:\|(.*?))?\]\]')
RARITY = ('Always', 'Ultra Rare', 'Very Rare', 'Rare', 'Uncommon', 'Common')
FLAVOR = re.compile(r'^(This is an? .*(meal|snack|drink)|The (Note|Book) is|WT: *$|Slot: *$)', re.I)


def fetch():
    """{title: wikitext} of every page that shows an item: the items themselves and the mobs that drop them."""
    pages = {}
    for d in query(generator='embeddedin', geititle='Template:Itempage', geinamespace=0, geilimit=50, prop='revisions',
                   rvprop='content', rvslots='main'):
        for p in d.get('pages', {}).values():
            if 'revisions' in p:
                pages[p['title']] = p['revisions'][0]['slots']['main']['*']
    print(len(pages), 'pages fetched')
    return pages


def field(page, name):
    """The value of '|name = ...' in the page's template."""
    m = re.search(rf'^\|\s*{name}\s*=(.*?)(?=^\|\s*\w+\s*=|^\}}\}}(?:</only|\s*$)|\Z)', page, re.M | re.S)
    s = re.sub(r'<!--.*?-->', '', m[1], flags=re.S) if m else ''
    return re.sub(r'\{\{VeliousGray\|\s*([^{}]*?)\s*\}\}', r'\1', s).strip()


def link(s):
    """(page title, text shown) of the first link in s, or None."""
    m = LINK.search(s)
    return m and (m[1].strip().replace('_', ' '), clean(m[2] or m[1]))


def stats(page):
    lines = [clean(x) for x in re.split(r'<br\s*/?>|\n', field(page, 'statsblock'))]
    return [x for x in lines if x and not FLAVOR.match(x)]


def bullets(s):
    """[(heading, bullet)]: a line without * is the heading (zone) of the bullets below it."""
    out, head = [], ''
    for ln in s.splitlines():
        ln = ln.strip()
        if ln.startswith('*'):
            out.append((head, ln.lstrip('* ')))
        elif ln and clean(ln):
            head = clean(ln)
    return out


def rarity(s):
    if m := re.search(r'\((\d+(?:\.\d+)?%)\)', s):
        return m[1]
    s = s.replace('-', ' ').replace('Commun', 'Common').replace('commun', 'common')
    return next((r for r in RARITY if re.search(rf'\({r}\b(?!\?)', s, re.I)), '')


def level(s):
    """'4-18 / 4-6 (Befallen)' -> '4-18'"""
    n = [int(x) for x in re.findall(r'\d+', s) if int(x) < 100]
    return '' if not n else f'{min(n)}-{max(n)}' if min(n) < max(n) else str(n[0])


def mob(page):
    """What a mob's page says of it: level, zones, the spot it is at most often, and {item title: how rare}."""
    pts = coords(field(page, 'location'))
    pts.sort(key=lambda p: -int(m[1]) if (m := re.match(r'(\d+)%', p[2])) else 0)
    loot = {m[1].strip().replace('_', ' '): rarity(m[2]) for m in re.finditer(r'\{\{:([^}|]+)[^}]*\}\}([^\n{]*)', field(page, 'known_loot'))}
    return {'level': level(clean(field(page, 'level'))), 'zone': clean(field(page, 'zone')),
            'at': list(pts[0][:2]) if pts else None, 'loot': loot}


def sold(page):
    """[[zone, merchant, [a, b] or None]]"""
    out = []
    for row in re.findall(r'\{\{ItemWhereRow\w*\s*\|(.*?)\}\}', field(page, 'soldby')):
        cells = [c.strip() for c in re.split(r'\|(?![^\[]*\]\])', row)]
        if len(cells) > 1 and clean(cells[1]):
            pts = coords(cells[-1]) if len(cells) > 2 else []
            r = [clean(cells[0]), clean(cells[1]), list(pts[0][:2]) if pts else None]
            if r not in out:
                out.append(r)
    return out


def made(page):
    """[[skill, trivial, what it is made in, [ingredient, ...]]]"""
    out = []
    for ln in field(page, 'playercrafted').splitlines():
        s = ln.strip()
        if re.match(r'\*(?!\*)', s) and link(s):
            t = re.search(r'Trivial: *(\d+)', s)
            out.append([link(s)[1], int(t[1]) if t else 0, '', []])
        elif out and re.match(r'\*\* *In\b', s):
            out[-1][2] = clean(s.lstrip('* ')).removeprefix('In ')
        elif out and re.match(r'[*:]*:', s) and link(s):
            n = re.search(r'(\d+) x', s)
            out[-1][3].append((f'{n[1]} x ' if n and n[1] != '1' else '') + link(s)[1])
    return [r for r in out if r[3]]


def used(page):
    """[[skill, what is made with it, trivial]]"""
    out, skill = [], ''
    for ln in field(page, 'recipes').splitlines():
        s = ln.strip()
        if not (at := link(s)):
            continue
        t = re.search(r'Trivial: *(\d+)', s)
        if s.startswith('**'):
            out.append([skill, at[1], int(t[1]) if t else 0])
        elif s.startswith('*'):
            skill = at[1]
    return out


def build(pages):
    items, mobs = {}, {}
    for title, page in pages.items():
        if re.search(r'^\|\s*statsblock\s*=', page, re.M):
            era = re.search(r'\{\{(\w+) Era\}\}', page)
            items[title] = {'name': title, 'era': era[1] if era else '', 'stats': stats(page), 'value': v if len(v := clean(field(page, 'merchant_value'))) < 20 and v[:1].isdigit() else '',
                            'drops': [], 'sold': sold(page), 'made': made(page), 'used': used(page),
                            'quests': list(dict.fromkeys(m[1].strip().replace('_', ' ') for m in LINK.finditer(field(page, 'relatedquests')))),
                            'forage': list(dict.fromkeys(y for x in re.split(r'\n|<br\s*/?>', field(page, 'foraged')) if (y := clean(x).lstrip('* '))))}
        elif re.search(r'^\|\s*known_loot\s*=', page, re.M):
            mobs[title.lower()] = {'name': title, **mob(page)}
    of = {}   # item title -> [mobs whose page lists it]
    lower = {t.lower(): t for t in items}
    for m in mobs.values():
        for t, r in m['loot'].items():
            if t := lower.get(t.lower()):
                of.setdefault(t, {})[m['name'].lower()] = r
    for title, it in items.items():
        left = dict(of.get(title, {}))
        for zone, b in bullets(field(pages[title], 'dropsfrom')):
            at = link(b) or ('', clean(b))
            m = mobs.get(at[0].lower())
            row = [zone, at[1], m['level'] if m else '', left.pop(at[0].lower(), '') or rarity(b),
                   m['at'] if m and zone_keys(zone) & zone_keys(m['zone']) else None]
            if at[1] and row not in it['drops']:
                it['drops'].append(row)
        for key, r in left.items():   # on the mob's page only
            m = mobs[key]
            name = re.sub(r'^(An?|The) ', lambda a: a[0].lower(), m['name'])
            if not any(d[1].lower() == key and zone_keys(d[0]) & zone_keys(m['zone']) for d in it['drops']):   # linked by another title
                it['drops'].append([m['zone'], name, m['level'], r, m['at']])
    for title, it in items.items():   # a recipe is known from either side
        for skill, triv, _, parts in it['made']:
            for p in parts:
                src = items.get(lower.get(re.sub(r'^\d+ x ', '', p).lower()))
                if src and not any(u[1].lower() == title.lower() for u in src['used']):
                    src['used'].append([skill, title, triv])
    return sorted(items.values(), key=lambda i: i['name'].lower())


def check():
    page = """{{Classic Era}}
<onlyinclude>{{Itempage
|itemname = Torch
|statsblock =
MAGIC ITEM<br>
This is a meal!<br>
Effect: [[Haste|<span class='itemeff'>Haste</span>]] (Worn)<br>
|dropsfrom =

[[Najena]]

* [[a bat]]
* {{VeliousGray| [[a rat (Najena)|a rat]] }} (Rare)

|soldby = {{ItemWhereTable|
{{ItemWhereRow | [[Cabilis|East Cabilis]] | [[Rastok]] | | (348, 11) }}
}}
|playercrafted =

* [[Tinkering]] (Trivial: 202)
** '''Yield: Torch''' x1
** In [[Toolbox]]:
:: {{SmIcon|1036}} 2 x [[Oil]] - Bought
|relatedquests =
* [[Bat Quest#Part 2|Bats]]
}}</onlyinclude>"""
    oil = '|statsblock = WT: 1.0<br>\n|recipes =\n* [[Baking]]\n** [[Pie]] (Trivial: 21)\n}}'
    bat = "|level = 4 - 6 / 5 (Najena)\n|zone = [[Najena]]\n|location = 5% @ (1, 2), 95% @ (3, 4)\n|known_loot = <ul><li> {{:Torch}} <span class='drare'>(Ultra Rare)</span>\n}}"
    o, t = build({'Torch': page, 'Oil': oil, 'A bat': bat, 'An owl': bat.replace('Ultra ', '')})
    assert t['stats'] == ['MAGIC ITEM', 'Effect: Haste (Worn)'] and t['era'] == 'Classic' and t['quests'] == ['Bat Quest'], t
    assert t['drops'] == [['Najena', 'a bat', '4-6', 'Ultra Rare', [3, 4]], ['Najena', 'a rat', '', 'Rare', None],
                          ['Najena', 'an owl', '4-6', 'Rare', [3, 4]]], t['drops']
    assert t['sold'] == [['East Cabilis', 'Rastok', [348, 11]]] and t['made'] == [['Tinkering', 202, 'Toolbox', ['2 x Oil']]], t
    assert o['used'] == [['Baking', 'Pie', 21], ['Tinkering', 'Torch', 202]], o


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
    items = build(pages)
    assert len(items) > 10000, 'far fewer items than expected; item_data.py left as it was'
    rows = [json.dumps({k: v for k, v in i.items() if v}, ensure_ascii=False, separators=(',', ':')) for i in items]
    assert not any("'''" in r for r in rows)
    with open(OUT, 'w', encoding='utf-8', newline='\n') as fh:
        fh.write('"""Item facts from eqlwiki.com (CC BY-NC-SA 4.0). Generated by tools/build_items.py; do not edit.\n\n'
                 'One item per line, as JSON; what the wiki does not say is left out.\n'
                 'drops: [zone, mob, level, how rare, /loc]. sold: [zone, merchant, /loc]. made: [skill, trivial, made in, ingredients].\n'
                 'used: [skill, what is made with it, trivial]."""\n'
                 "DATA = r'''\n" + '\n'.join(rows) + "\n'''\n")
    print(f'{len(items)} items; ' + ', '.join(f'{sum(bool(i[k]) for i in items)} {k}' for k in items[0] if k != 'name') + f'. Wrote {OUT}')
