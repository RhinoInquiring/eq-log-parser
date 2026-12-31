"""Opens pages of EQL Lookup (eql-lookup.eqllogparser.workers.dev) in the browser: items, quests, NPCs and factions.

The first page you open fetches the site's list of pages, once per run; no name is sent for that. Your browser then opens the page."""
import json
import re
import threading
import unicodedata
import urllib.request
import webbrowser
from functools import lru_cache
from urllib.parse import quote_plus

from applog import log
from overlay import load_cfg

SITE = 'https://eql-lookup.eqllogparser.workers.dev'   # "share": {"site": "http://localhost:8788"} in the settings file: another one, for tests
KINDS = {'item': ('items', 10), 'npc': ('mobs', 7), 'quest': ('quests', 5), 'faction': ('factions', 5)}   # its list, and where a row has its address if that is not slug(name)


def slug(name):
    """A page's address on the site: the same rule as slug() in its tools/build_data.py."""
    s = unicodedata.normalize('NFKD', name).encode('ascii', 'ignore').decode().lower()
    return re.sub(r'[^a-z0-9]+', '-', re.sub(r"['`]", '', s)).strip('-')[:120] or 'x'


def plain(name):
    return name.lower().replace('`', "'").lstrip('*').strip()


def pages(index):
    """{(kind, plain name): [(address, zone)]} from the site's index.json."""
    out = {}
    for kind, (rows, at) in KINDS.items():
        for r in index[rows]:
            zone = index['zones'][r[1]][0] if kind == 'npc' and r[1] >= 0 else ''
            out.setdefault((kind, plain(r[0])), []).append((f'/{kind}/{r[at] if len(r) > at else slug(r[0])}', zone))
    return out


@lru_cache(1)
def site_pages(site):
    with urllib.request.urlopen(urllib.request.Request(f'{site}/index.json', headers={'User-Agent': 'eq-log-parser'}), timeout=10) as a:
        return pages(json.loads(a.read(1 << 24)))


def address(found, site, kind, name, zone='', plus=None):
    """found = pages(), or None if the site did not answer: then a search on the site. plus = (your +, amplified?) of an item.
    What the site has no page for (Velious) opens on the wiki."""
    from catalog import url, zone_keys   # they import this module
    search = f'{site}/{kind}s?q={quote_plus(name)}'
    if found is None:
        return search
    hits = found.get((kind, plain(name)), [])
    if not hits:
        page = re.sub(r'^(Spell|Song): ', '', name.lstrip('*'))   # a spell scroll's wiki page is the spell's
        return url(page[:1].upper() + page[1:])
    if kind == 'npc' and len(hits) > 1:
        hits = [h for h in hits if zone_keys(h[1]) & zone_keys(zone)]
        if len(hits) != 1:
            return search
    rank, amp = plus or (0, False)
    return site + hits[0][0] + (f'?plus={rank}{"&amp=0" if rank == 11 and not amp else ""}' if rank else '')


def open_page(kind, name, zone='', plus=None):
    """In the background, so a slow connection does not hold up the window."""
    def work():
        site = load_cfg().get('share', {}).get('site', SITE)
        try:
            found = site_pages(site)
        except (OSError, ValueError, LookupError, TypeError) as e:
            log.warning('EQL Lookup did not send its list of pages: %s', e)
            found = None
        webbrowser.open(address(found, site, kind, name, zone, plus))
    threading.Thread(target=work, daemon=True).start()


if __name__ == '__main__':
    found = pages({'zones': [['Upper Guk'], ['Halas']], 'items': [['Ghoulbane', *[0] * 9], ['Odd Thing', *[0] * 9, 'odd-thing-2']],
                   'mobs': [['a frog', 0, '', 0, 0, 0, 0, 'a-frog-upper-guk'], ['a frog', 1, '', 0, 0, 0, 0, 'a-frog-halas'], ['Innoruuk`s Chosen', -1, '', 0, 0, 0, 0]],
                   'quests': [["Crusader's Tests", 0, 1, '', []]], 'factions': [['Anti-Mage', 0, 0, 0, 0]]})
    at = lambda *a, **k: address(found, 'S', *a, **k)
    assert at('item', 'ghoulbane') == 'S/item/ghoulbane' and at('item', 'Odd Thing') == 'S/item/odd-thing-2'
    assert at('item', 'Ghoulbane', plus=(5, False)) == 'S/item/ghoulbane?plus=5' and at('item', 'Ghoulbane', plus=(0, False)) == 'S/item/ghoulbane'
    assert at('item', 'Ghoulbane', plus=(11, True)).endswith('?plus=11') and at('item', 'Ghoulbane', plus=(11, False)).endswith('?plus=11&amp=0')
    assert at('npc', 'A frog', 'Halas') == 'S/npc/a-frog-halas' and at('npc', 'a frog') == 'S/npcs?q=a+frog'
    assert at('npc', "Innoruuk's Chosen", 'Halas') == 'S/npc/innoruuks-chosen' and at('quest', "Crusader's Tests") == 'S/quest/crusaders-tests'
    assert at('faction', 'Anti-Mage') == 'S/faction/anti-mage' and at('item', 'Spell: Gate') == 'https://eqlwiki.com/Gate'
    assert at('npc', 'a gnoll') == 'https://eqlwiki.com/A_gnoll' and address(None, 'S', 'quest', 'Slave Keys') == 'S/quests?q=Slave+Keys'
    print('ok')
