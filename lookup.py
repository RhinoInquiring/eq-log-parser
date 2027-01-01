"""What EverQuest Legends has (items, NPCs, quests, factions, zones): all of it comes from EQL Lookup (eql-lookup.eqllogparser.workers.dev), in the
site's own structure, and none of it is saved here but the quests you track (quests.py).

index.json (a short row per page, for its search) and quests.json (every quest without its walkthrough) are fetched once per run: see Data.
Everything else is one page at a time from /api/<kind>/<address>: page(). Also opens the site's pages in the browser."""
import gzip
import json
import re
import threading
import tkinter as tk
import unicodedata
import urllib.error
import urllib.request
import webbrowser
from collections import defaultdict
from functools import cached_property, lru_cache
from tkinter import ttk
from urllib.parse import quote, quote_plus

from applog import log
from epic import CLASSES, item_key, zone_key
from link import _NoRedirect
from overlay import load_cfg

SITE = 'https://eql-lookup.eqllogparser.workers.dev'   # "share": {"site": "http://localhost:8788"} in the settings file: another one, for tests
WIKI = 'https://eqlwiki.com/'
# searched by name: these number items their own way, not by the game's item ids as Lucy does
SITES = {'EQ Legends wiki': WIKI + 'index.php?search=', 'Allakhazam': 'https://everquest.allakhazam.com/db/search?q='}
KINDS = {'item': ('items', 10), 'npc': ('mobs', 7), 'quest': ('quests', 5), 'faction': ('factions', 5)}   # its list, and where a row has its address if that is not slug(name)
RETRY = 60   # seconds until the next try when the site does not answer
# other names a zone goes by -> the game's (as zone_key writes them); a city's bare name = each of its zones
ZONE_ALIASES = {
    'kelethin': 'greater faydark', 'crushbone': 'clan crushbone', 'kerra island': 'kerra isle', 'thurgadin': 'city of thurgadin', 'charasis': 'howling stones',
    'qeynos aqueducts': 'qeynos aqueduct system', 'neriak commons': 'neriak - commons', 'old sebilis': 'ruins of sebilis',
    'neriak foreign quarter': 'neriak - foreign quarter', 'mistmoore castle': 'castle of mistmoore', 'unrest': 'estate of unrest',
    'northern karana': 'northern plains of karana', 'north karana': 'northern plains of karana',
    'southern karana': 'southern plains of karana', 'west karana': 'western plains of karana',
    'eastern karana': 'eastern plains of karana', "beholder's maze": 'gorge of king xorbb', 'dalnir': 'crypt of dalnir',
    'clan runnyeye': 'liberated citadel of runnyeye', 'runnyeye citadel': 'liberated citadel of runnyeye',
    'cazic thule': 'temple of cazic-thule', 'west cabilis': 'cabilis', 'cabilis west': 'cabilis', 'highpass': 'highpass hold',
    'commonlands': 'east commonlands', 'burning wood': 'burning woods', 'wakening lands': 'wakening land',
    'northern ro': 'northern desert of ro', 'south ro': 'southern desert of ro', "solusek's eye (sol a)": "solusek's eye",
    'qeynos': 'south qeynos|north qeynos', 'freeport': 'north freeport|west freeport|east freeport',
    'felwithe': 'northern felwithe|southern felwithe', 'kaladim': 'northern kaladim|south kaladim',
    'neriak': 'neriak - commons|neriak - foreign quarter|neriak - third gate',
}


@lru_cache(4096)
def zone_keys(names):
    """Keys of the zones in 'Halas, West Karana', the same for the site's and the game's names."""
    keys = (zone_key(z).removeprefix('reinforced ') for z in re.split(r', ?| \| | and | or ', names) if z)
    return frozenset(k for z in keys for k in ZONE_ALIASES.get(z, z).split('|'))


def slug(name):
    """A page's address on the site: the same rule as slug() in its tools/build_data.py."""
    s = unicodedata.normalize('NFKD', name).encode('ascii', 'ignore').decode().lower()
    return re.sub(r'[^a-z0-9]+', '-', re.sub(r"['`]", '', s)).strip('-')[:120] or 'x'


def plain(name):
    return name.lower().replace('`', "'").lstrip('*').strip()


# ---- what the site answers ----
def site():
    return load_cfg().get('share', {}).get('site', SITE)


def fetch(address, limit=1 << 25):
    """The JSON at an address. OSError or ValueError if the site does not answer with one. Takes a moment: call it from a thread."""
    ask = urllib.request.Request(address, headers={'User-Agent': 'eq-log-parser', 'Accept-Encoding': 'gzip'})
    with urllib.request.build_opener(_NoRedirect).open(ask, timeout=10) as a:
        body = a.read(limit)
        return json.loads(gzip.decompress(body) if a.headers.get('Content-Encoding') == 'gzip' else body)


@lru_cache(500)
def _page(at, kind, address):
    try:
        got = fetch(f'{at}/api/{kind}/{quote(address)}')
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise
    if not isinstance(got, dict) or 'name' not in got:
        raise ValueError(f'not a page of a {kind}')
    return got


def page(kind, address):
    """A page's facts as the site has them, None if it has no such page. Kept until the app closes. OSError or ValueError if the site does not
    answer: that is not kept."""
    return _page(site(), kind, address)


def item_page(name):
    """An item's page by its name, or None."""
    row = data().names.get(name.lower())
    for at in [row['slug']] if row else [slug(name) + n for n in ('', '-2', '-3')]:   # items whose names differ only in signs
        found = page('item', at)
        if found is None:
            return None
        if found['name'].lower() == name.lower():
            return found
    return None


class Data:
    """index.json and quests.json, looked up by name. Empty until the site answered."""

    def __init__(self, index=None, quests=None):
        self.index = index
        self.items, self.by_key, self.names, self.icons = [], defaultdict(list), {}, {}   # by_key: item_key -> [item]; names: lower-case name -> item
        self.npcs, self.factions, self.epics = {}, {}, []           # address -> (name, zone, level); address -> name; rows of the class epics' items
        self.quests, self.uses, self.rewards = {}, {}, {}           # by title; item key -> [(quest, how many you hand in, 0 = only mentioned)]; item key -> [quest]
        self.drops, self.givers, self.kinds, self.named = defaultdict(list), defaultdict(list), {}, defaultdict(list)   # for questalert.py
        if not index:
            return
        zones, slots, classes, stats = [z[0] for z in index['zones']], index['slots'], [a for a, _ in index['classes']], index['stats']
        for name, slot, cls, num, where, _, spells, icon, _, _, *own in index['items']:
            i = {'name': name, 'key': item_key(name), 'slug': own[0] if own else slug(name), 'slots': [s for n, s in enumerate(slots) if slot >> n & 1],
                 'classes': ['ALL'] if cls == 65535 else [c for n, c in enumerate(classes) if cls >> n & 1],
                 'stats': {stats[int(n)]: v for n, v in num.items()},
                 'text': '\n'.join([name, *(zones[z] for z in where), *(index['spells'][s][0] for s in spells)]).lower()}
            self.items.append(i)
            self.names[name.lower()] = i
            if icon[:1] == 'i':
                self.icons[name.lower()] = int(icon[1:])
        for i in self.items:   # Bone Chips (Golin's) is not the Bone Chips you hold; Words of Collection (Azia) has no plain one
            if i['name'].lower() != i['key'] and i['key'] in self.names:
                i['key'] = i['name'].lower()
            self.by_key[i['key']].append(i)
        for name, zone, level, _, _, _, _, at in index['mobs']:
            self.npcs[at] = name, zones[zone] if zone >= 0 else '', level
        self.npc_names = {plain(n) for n, *_ in self.npcs.values()}
        self.factions = {own[0] if own else slug(name): name for name, _, _, _, _, *own in index['factions']}
        sends = index.get('sends', {})
        for n, (name, zone, level, _, cls, *own) in enumerate(index['quests']):
            if q := quests['quests'].get(own[0] if own else slug(name)):
                q = row(q, own[0] if own else slug(name), [index['classes'][c][1] for c in cls], level)
                q['zones'] = frozenset().union(*(zone_keys(zones[z]) for z in {zone, *sends.get(str(n), ())} if z >= 0))   # starts there or sends you there, as the site's list has it
                self._quest(q)
        for item, _, zone, cls, how, found in quests['epics']:
            self.epics.append({'item': item, 'key': item_key(item), 'zone': zone, 'zkey': zone_key(zone), 'classes': cls, 'how': how, 'ways': [
                (f'{who} · {at}' + (f' ({note})' if note else ''), f'/way {a}, {b}') for who, at, *p in found if p for a, b, note in [p]]})

    def _quest(self, q):
        self.quests[q['name']] = q
        needs = {}
        for name, n in q['items'].items():   # a page can write one item in two ways
            needs[item_key(name)] = max(n, needs.get(item_key(name), 0))
        for key, n in needs.items():
            self.uses.setdefault(key, []).append((q, n))
        for key in {item_key(r) for r in q['reward']}:
            self.rewards.setdefault(key, []).append(q)
        for at, has in q['from'].items():
            if i := next((n for n, s, *_ in q['page']['items'] if s == at), None):
                self.kinds[item_key(i)] = has['n']
                if q['items'][i]:
                    for who, _, zone, *_ in has['drops']:
                        self._drop(who, zone, i)
        for who in q['page']['givers']:
            if who[2] != 'item':
                self.givers[plain(who[0])].append(q)
        lines = [text(line) for _, line in q['page']['steps']]
        for role in ('talk', 'kill', 'other'):
            for who, _, zone, items in q['page']['mobs'][role]:
                for i, _ in items:
                    if q['items'].get(i):
                        self._drop(who, zone, i)
                bare = re.sub(r'^(an?|the) ', '', plain(who))
                line = next((x for x in lines if bare in plain(x)), '')
                if not line and role == 'other':   # the page only mentions it somewhere
                    continue
                self.named[bare].append((q, line or {'talk': 'You talk to them for this quest', 'kill': 'You kill it for this quest'}[role]))

    def _drop(self, who, zone, item):
        found = zone_keys(zone[0]) if zone else None, item
        if found not in self.drops[plain(who)]:
            self.drops[plain(who)].append(found)

    @cached_property
    def everything(self):
        """A row per page of the site for find(), found by what the site's own search finds it by."""
        ix, out = self.index or {}, []
        zone = lambda n: ix['zones'][n][0] if n >= 0 else ''

        def add(kind, name, at, info='', more=''):
            out.append({'kind': kind, 'name': name, 'address': f'/{kind}/{at or slug(name)}', 'info': info, 'text': f'{name} {more}'})
        for name, at, *_ in ix.get('zones', ()):
            add('zone', name, at)
        for r, i in zip(ix.get('items', ()), self.items):
            add('item', r[0], i['slug'], ', '.join(i['slots']), ' '.join(ix['spells'][s][0] for s in r[6]))
        for name, at_zone, level, *_, at in ix.get('mobs', ()):
            add('npc', name, at, ' · '.join(x for x in (zone(at_zone), level and f'level {level}') if x), zone(at_zone))
        for name, at_zone, _, giver, _, *at in ix.get('quests', ()):
            add('quest', name, *at or [''], zone(at_zone), f'{giver} {zone(at_zone)}')
        for s in ix.get('spells', ()):
            add('spell', s[0], s[4] if len(s) > 4 else '', s[3] if len(s) > 3 else '')
        for name, _, _, _, _, *at in ix.get('factions', ()):
            add('faction', name, *at or [''])
        return out

    def __bool__(self):
        return self.index is not None


def typos(a, b):
    """How many letters are wrong, missing, too many or swapped with the next: typos() of the site's search.js."""
    before, last = [], list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        line = [i]
        for j, y in enumerate(b, 1):
            line.append(min(last[j] + 1, line[j - 1] + 1, last[j - 1] + (x != y)))
            if i > 1 and j > 1 and x == b[j - 2] and a[i - 2] == y:
                line[j] = min(line[j], before[j - 2] + 1)
        before, last = last, line
    return last[-1]


def find(text, pool):
    """(rows found, best first; spelled nearly like it?), as the site's search.js does it. A row of pool has its name and text, what it is found by.
    Without text all of them."""
    bare = lambda s: re.sub("['`’]", '', s.lower())
    words = bare(text).split()
    if not words:
        return list(pool), False
    every, name = ' '.join(words), lambda q: bare(q['name'])
    score = lambda q: 0 if name(q) == every else 1 if name(q).startswith(every) else 2 if all(w in name(q) for w in words) else 3
    texts = [(q, bare(q['text'])) for q in pool]
    if found := [q for q, t in texts if all(w in t for w in words)]:
        return sorted(found, key=score), False
    split = [(q, t, set(re.split('[^a-z0-9]+', t))) for q, t in texts]
    known, near = set().union(*(k for _, _, k in split)), []
    for w in words:   # the words nearest to it, and how far off they are
        may = 0 if len(w) < 4 else 1 if len(w) < 8 else 2
        off = {k: n for k in known if k != w and abs(len(k) - len(w)) <= may and (n := typos(w, k)) <= may}
        near.append((w, least := min(off.values(), default=0), {k for k, n in off.items() if n == least}))
    out = []
    for q, t, k in split:
        if all(w in t or like & k for w, _, like in near):
            out.append((sum(0 if w in t else least for w, least, _ in near), q))
    return [q for _, q in sorted(out, key=lambda x: x[0])], True


def text(line):
    """A line of a quest page without its links and bold: '[[Ella|/npc/ella]]' -> 'Ella', '{{loc|1, 2}}' -> '(1, 2)'."""
    line = re.sub(r'\[\[([^|\[\]]*)\|/[^\]]*\]\]', r'\1', line)
    return re.sub(r"'{2,}", '', re.sub(r'\{\{loc\|([^}]*)\}\}', r'(\1)', line)).strip()


def row(page, address, classes=None, level=0):
    """What lists and alerts need of a quest's page. classes: else the ones 'who' names."""
    zone, givers = (page['zone'] or [''])[0], ', '.join(g[0] for g in page['givers'])
    q = {'name': page['name'], 'slug': address, 'zone': zone, 'giver': givers, 'who': page['who'], 'level': level,
         'classes': [c for c in CLASSES.values() if c in page['who']] if classes is None else classes,
         'reward': [r[0] for r in page['reward']], 'items': {i[0]: i[2] for i in page['items']}, 'from': page['from'],
         'at': zone_keys(zone) | zone_keys(page['zones'] or ''), 'page': page}   # at: where it starts and where it sends you
    q['text'] = '\n'.join([q['name'], zone, givers, *q['reward'], *q['items']]).lower()
    return q


_data, _loading = Data(), threading.Lock()


def data():
    """The Data fetched last; empty (and false) before the site answered."""
    return _data


def load():
    """Fetches the Data unless it is there. OSError, ValueError, LookupError or TypeError if the site does not answer as it should."""
    global _data
    with _loading:
        if not _data:
            at = site()
            _data = Data(fetch(f'{at}/index.json'), fetch(f'{at}/quests.json'))
            log.info('EQL Lookup: %d items, %d quests', len(_data.items), len(_data.quests))
    return _data


def keep_loading(stop=threading.Event()):
    """In a thread of its own: load(), again and again until the site answers."""
    told = False
    while True:
        try:
            return load()
        except (OSError, ValueError, LookupError, TypeError) as e:
            if not told:
                log.warning('EQL Lookup did not answer, trying again every minute: %s', e)
            told = True
        if stop.wait(RETRY):
            return None


# ---- its pages in the browser ----
def pages(index):
    """{(kind, plain name): [(address, zone)]} from the site's index.json."""
    out = {}
    for kind, (rows, at) in KINDS.items():
        for r in index[rows]:
            zone = index['zones'][r[1]][0] if kind == 'npc' and r[1] >= 0 else ''
            out.setdefault((kind, plain(r[0])), []).append((f'/{kind}/{r[at] if len(r) > at else slug(r[0])}', zone))
    return out


@lru_cache(1)
def site_pages(_):
    return pages(load().index)


def wiki(title):
    return WIKI + quote(title.replace(' ', '_'))


def address(found, site, kind, name, zone='', plus=None):
    """found = pages(), or None if the site did not answer: then a search on the site. plus = (your +, amplified?) of an item.
    What the site has no page for (Velious) opens on the wiki."""
    search = f'{site}/{kind}s?q={quote_plus(name)}'
    if found is None:
        return search
    hits = found.get((kind, plain(name)), [])
    if not hits:
        title = re.sub(r'^(Spell|Song): ', '', name.lstrip('*'))   # a spell scroll's wiki page is the spell's
        return wiki(title[:1].upper() + title[1:])
    if kind == 'npc' and len(hits) > 1:
        hits = [h for h in hits if zone_keys(h[1]) & zone_keys(zone)]
        if len(hits) != 1:
            return search
    rank, amp = plus or (0, False)
    return site + hits[0][0] + (f'?plus={rank}{"&amp=0" if rank == 11 and not amp else ""}' if rank else '')


def open_url(path):
    """Opens an address of the site, such as /quest/slave-keys."""
    webbrowser.open(site() + path)


def open_page(kind, name, zone='', plus=None):
    _open(address, kind, name, zone, plus)


def lookup_url(where, name):
    """Search address on one of SITES. Allakhazam finds a mob without its a / an, and has no '(Kaladim)' behind a name; the wiki goes straight to
    the page if the name is its title, a spell's for its scroll."""
    name = name.lstrip('*')
    name = re.sub(r'^an? |\s*\([^)]*\)$', '', name) if where == 'Allakhazam' else re.sub(r'^(Spell|Song): ', '', name)
    return SITES[where] + quote_plus(name)


def site_menu(menu, what):
    """Adds the sites to choose from. what() = open_page()'s arguments, asked when one is clicked."""
    menu.add_command(label='EQL Lookup', command=lambda: open_page(*what()))
    for where in SITES:
        menu.add_command(label=where, command=lambda where=where: webbrowser.open(lookup_url(where, what()[1])))


def site_button(parent, what):
    """A button 'Open on…' with the sites under it."""
    b = ttk.Menubutton(parent, text='Open on…', takefocus=False)
    b['menu'] = menu = tk.Menu(b, tearoff=0)
    site_menu(menu, what)
    return b


def _open(where, *what):
    """In the background, so a slow connection does not hold up the window."""
    def work():
        at = site()
        try:
            found = site_pages(at)
        except (OSError, ValueError, LookupError, TypeError) as e:
            log.warning('EQL Lookup did not send its list of pages: %s', e)
            found = None
        webbrowser.open(where(found, at, *what))
    threading.Thread(target=work, daemon=True).start()


def sample():
    """For the self-tests, without the site: a small part of it from tools/site_sample.json (made by tools/site_sample.py)."""
    global _data, page
    import os
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'tools', 'site_sample.json'), encoding='utf-8') as fh:
        s = json.load(fh)
    quests = {k[6:]: p for k, p in s['pages'].items() if k.startswith('quest/')}
    _data, page = Data(s['index'], {'quests': quests, 'epics': s['epics']}), lambda kind, at: s['pages'].get(f'{kind}/{at}')
    return _data


if __name__ == '__main__':
    found = pages({'zones': [['Upper Guk', 'upper-guk'], ['Halas', 'halas']], 'items': [['Ghoulbane', *[0] * 9], ['Odd Thing', *[0] * 9, 'odd-thing-2']],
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
    assert lookup_url('Allakhazam', 'a gnoll').endswith('?q=gnoll') and lookup_url('Allakhazam', 'Bone Chips (Kaladim)').endswith('?q=Bone+Chips')
    assert lookup_url('EQ Legends wiki', 'Bone Chips (Kaladim)').endswith('=Bone+Chips+%28Kaladim%29') and lookup_url('EQ Legends wiki', 'Spell: Gate').endswith('=Gate')
    assert lookup_url('EQ Legends wiki', 'a gnoll').endswith('=a+gnoll')
    assert zone_keys('Kelethin') == zone_keys('The Greater Faydark') and zone_keys('West Karana') == zone_keys('The Western Plains of Karana')
    assert zone_keys('Halas, The Feerrott') == {'halas', 'feerrott'} and zone_keys('Kaladim') > zone_keys('South Kaladim')
    assert text("Give '''[[Ella|/npc/ella-x]]''' the note at {{loc|1, -2, 3}}.") == 'Give Ella the note at (1, -2, 3).'
    assert wiki("Unsar's Glory") == "https://eqlwiki.com/Unsar%27s_Glory"

    assert not data() and data().quests == {} and data().by_key['x'] == []
    d = sample()
    g = d.names['ghoulbane']
    assert d and g['slots'] == ['PRIMARY'] and g['classes'] == ['PAL'] and g['stats']['DAMAGE'] == 15 and d.icons['ghoulbane'] and 'upper guk' in g['text']
    assert d.by_key['bone chips'][0]['name'] == 'Bone Chips' and [i['name'] for i in d.by_key["bone chips (golin's)"]] == ["Bone Chips (Golin's)"]
    names = lambda s, pool=None: [q['name'] for q in find(s, d.quests.values() if pool is None else pool)[0]]
    assert names('slave keys') == ['Slave Keys'] and names('crusaders TESTS') == ["Crusader's Tests"] and names('trumpy')[0] == 'Honey Mead for Trumpy'
    assert find('slvae kesy', d.quests.values()) == ([d.quests['Slave Keys']], True) and names('zzzzzz') == [] and len(names('')) == len(d.quests)
    every = lambda s: [(e['kind'], e['name']) for e in find(s, d.everything)[0]]
    assert ('quest', 'Slave Keys') in every('slvae kesy') and every('ghoulbane')[0] == ('item', 'Ghoulbane') and every('halas')[0] == ('zone', 'Halas')
    assert next(e['address'] for e in d.everything if e['name'] == 'Slave Keys') == '/quest/slave-keys' and Data().everything == []
    assert typos('slvae', 'slave') == 1 and typos('abc', '') == 3 and names('epic')[0].endswith('Epic Quest')
    assert zone_keys('Burning Woods') <= d.quests['Druid Epic Quest']['zones']
    q = d.quests['Druid Epic Quest']
    assert q['classes'] == ['Druid'] == row(q['page'], 'x')['classes'] and ('Burning Woods', 'Telin Darkforest') == (q['zone'], q['giver'])
    assert any(r['item'] == 'Fleshbound Tome' and r['classes'] == ['Druid'] for r in d.epics) and any(c.startswith('/way ') for r in d.epics for _, c in r['ways'])
    assert item_page('ghoulbane')['tiles'][0] == ['DAMAGE', '15'] and item_page('Some Made Up Thing') is None

    import http.server
    hits = []

    class Site(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            hits.append(self.path)
            code, body = {'/api/item/rat-ear': (200, b'{"name": "Rat Ear"}'), '/api/item/odd': (200, b'[]')}.get(self.path, (500 if 'bad' in self.path else 404, b''))
            self.send_response(code)
            if code == 200:
                body = gzip.compress(body)
                self.send_header('Content-Encoding', 'gzip')
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass
    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Site)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    here = f'http://127.0.0.1:{server.server_port}'
    assert [_page(here, 'item', x) for x in ('rat-ear', 'rat-ear', 'gone', 'gone')] == [{'name': 'Rat Ear'}] * 2 + [None] * 2 and len(hits) == 2
    for x in ('odd', 'bad', 'bad'):   # no answer is asked again
        try:
            _page(here, 'item', x)
            raise AssertionError(x)
        except (OSError, ValueError):
            pass
    assert len(hits) == 5
    server.shutdown()
    print('ok')
