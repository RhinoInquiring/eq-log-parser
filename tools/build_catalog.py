"""Rebuild quest_catalog.py: facts about every quest on eqlwiki.com (zone, giver, level, classes, reward, items)
the steps of those with a checklist, and what you say to start or move them on. What NPCs say and written walkthroughs are left on the wiki.

Usage: py tools/build_catalog.py [--say] [saved.json]
--say: keep quest_catalog.py as it is and only renew what you say (the wiki dropped the step lists of the epics in Dec 2026).
With a file name, the pages are read from it, or saved to it if it does not exist yet.
"""
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import icon_data
from build_icons import get
from build_quests import blocks, clean, parse

OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'quest_catalog.py')
CLASSES = ('Bard', 'Beastlord', 'Berserker', 'Cleric', 'Druid', 'Enchanter', 'Magician', 'Monk', 'Necromancer',
           'Paladin', 'Ranger', 'Rogue', 'Shadow Knight', 'Shaman', 'Warrior', 'Wizard')
ABBR = dict(zip('BRD BST BER CLR DRU ENC MAG MNK NEC PAL RNG ROG SHD SHM WAR WIZ'.split(), CLASSES)) | {
    'SK': 'Shadow Knight', 'SHADOWKNIGHT': 'Shadow Knight', 'CLE': 'Cleric'}
INT = {'Enchanter', 'Magician', 'Necromancer', 'Wizard'}
WIS = {'Cleric', 'Druid', 'Shaman'}
# one name per zone for the zone filter
ZONES = {'Qeynos': 'South Qeynos', 'Southern Qeynos': 'South Qeynos', 'Northern Qeynos': 'North Qeynos',
         'Qeynos Catacombs': 'Qeynos Aqueducts', 'Northern Plains of Karana': 'Northern Karana',
         'North Karana': 'Northern Karana', 'Western Plains of Karana': 'Western Karana', 'West Karana': 'Western Karana',
         'Eastern Plains of Karana': 'Eastern Karana', 'East Karana': 'Eastern Karana', 'South Karana': 'Southern Karana',
         'Southern Plains of Karana': 'Southern Karana', 'Cabilis': 'East Cabilis', 'Felwithe': 'Northern Felwithe'}
GIVE = re.compile(r'\b(?:give|giving|hand|handing|turn(?:ing)? in|deliver|bring|combine|trade|return(?! to))\b(?! (?:you|out)\b)', re.I)
GET = re.compile(r'\b(?:receive|get|gives? you|reward|in return|in exchange|to obtain)\b', re.I)
LINK = re.compile(r'(?:\[\[:?|\{\{:)([^|\]}#\n]+)(?:\|([^\]}\n]*))?')
SKY = 'Plane of Sky'   # its page holds every class's tests in tables; the class pages only quote it
NO_HEADER = {'10th Coldain Ring Quest'}   # a quest although its page has neither header table nor walkthrough heading
TALK = re.compile(r'''^[^.]{0,60}\bsays?,? ?['"]|^You say''')
# "You say, 'What job?'", and a note after the closing quote: "' (needs amiable)", "' or 'Do you ...", "' to get the next ..."
SAID = re.compile(r'''^\W*You say,? ?['"\u2018\u201c](.+)$''', re.I)
SAID_END = re.compile(r'''['"\u2019\u201d]\.? ?(?=\(|or\b|and you say\b|to get\b|the clockwork\b)|['\u2019\u201d]\. (?=[A-Z])''', re.I)
REPLY = re.compile(r'''^(?!You\b)([A-Z][\w`' .-]{1,40}?)(?: says?| tells you| whispers| shouts),? ?['"\u2018\u201c]''')
ITEMS = {n for ln in icon_data.DATA.strip().splitlines() for n in ln.split('\t')[1].split('|')}


def query(**params):
    """Every result page of one wiki query."""
    cont = {}
    while True:
        d = get({'action': 'query', 'format': 'json', **params, **cont})
        if 'error' in d:
            sys.exit(f'Wiki API error: {d["error"]}')
        yield d.get('query', {})
        if 'continue' not in d:
            return
        cont = d['continue']


def fetch():
    """{title: wikitext} of every page in Category:Quests and the categories under it."""
    titles, todo, seen = set(), ['Category:Quests'], set()
    while todo:
        cat = todo.pop()
        if cat in seen:
            continue
        seen.add(cat)
        for d in query(list='categorymembers', cmtitle=cat, cmlimit=500):
            for m in d['categorymembers']:
                if m['ns'] == 14:
                    todo.append(m['title'])
                elif m['ns'] == 0:
                    titles.add(m['title'])
    pages, titles = {}, sorted(titles | {SKY})
    for i in range(0, len(titles), 50):
        for d in query(prop='revisions', rvprop='content', rvslots='main', titles='|'.join(titles[i:i + 50])):
            for p in d.get('pages', {}).values():
                if 'revisions' in p:
                    pages[p['title']] = p['revisions'][0]['slots']['main']['*']
    print(f'{len(pages)} of {len(titles)} pages fetched')
    return pages


def text(s):
    return clean(re.sub(r'\{\{:([^|}]+)[^}]*\}\}', r'\1', re.sub(r'<br\s*/?>', ', ', s))).strip(' ,')


def header(page):
    """{'start zone': raw text, ...} of the table at the top of a quest page."""
    m = re.search(r'\{\|[^\n]*questTopTable(.*?)\n\|\}', page, re.S)
    return {clean(k).lower(): v for k, v in re.findall(
        r"!\s*'''\s*(.*?)\s*'''[^\n]*\n\s*\|(?!-)(.*?)(?=\n\s*\|-|\n\s*!|\Z)", m[1], re.S)} if m else {}


def classes(s, page=''):
    """Classes that can do a quest; [] = all, or the wiki does not say."""
    def named(t):
        found = {c for c in CLASSES if re.search(rf'\b{c}s?\b', t, re.I)}
        found |= {c for a, c in ABBR.items() if re.search(rf'\b{a}\b', t, re.I)}
        for words, group in ((r'\bINT casters', INT), (r'\bWIS casters', WIS), (r'^casters and priests', INT | WIS),
                             (r'^casters$', INT), (r'^melee$', set(CLASSES) - INT - WIS)):
            if re.search(words, t, re.I):
                found |= group
        return found
    if m := re.match(r'(?:all|any)\b(.*)', s, re.I):
        return sorted(set(CLASSES) - named(m[1])) if 'except' in m[1].lower() else []
    if 'all classes' in s.lower() or re.search(r'\bAll \(for', s):   # 'Paladin, but all classes can complete'
        return []
    return sorted(named(s) or {c for c in CLASSES if f'[[Category:{c} Quests' in page.replace('Category: ', 'Category:')})


def items(page, reward):
    """{item: how many you hand in, 0 = only mentioned}, without what you only get as the reward."""
    def linked(m):
        return next((n for n in (m[1], m[2] or '') for n in [n.replace('_', ' ').strip()] if n.lower() in ITEMS), None)
    rewards = {n.lower() for m in LINK.finditer(reward) if (n := linked(m))}
    out, spelling, listing = {}, {}, False
    for line in page.replace(reward, '', 1).splitlines():
        s = line.strip()
        if not s:
            continue
        bullet = s.startswith(('*', '#'))
        talk = TALK.search(s.lstrip(':*# '))
        if not bullet:
            listing = bool(not talk and s.rstrip("' ").endswith(':') and GIVE.search(s))   # 'Give him the following:'
        for part in re.split(r'(?<=[.;!])\s', s):
            for m in LINK.finditer(part):
                name = linked(m)
                if not name:
                    continue
                name = spelling.setdefault(name.lower(), name)
                before = part[:m.start()]
                give = [g.end() for g in GIVE.finditer(before)]
                n = 0
                if not talk and ((give and not GET.search(before[give[-1]:])) or (bullet and listing)):
                    q = re.search(r'\b(\d{1,2}) ?x? *$', before) or re.match(r"[\]}' ]*\(?x ?(\d{1,2})\b", part[m.end():])
                    n = int(q[1]) if q and int(q[1]) else 1
                out[name] = max(out.get(name, 0), n)
    return {k: n for k, n in out.items() if n or k.lower() not in rewards}


def says(page):
    """[[who, [what you say, ...]], ...] in the order of the page; who = the NPC that answers, else the one last hailed."""
    out, seen, wait, hailed = [], set(), [], ''

    def put(who):
        for said, near in wait:
            w = near if not who or said.lower().startswith('hail') and near else who
            if (w, said.lower()) not in seen:
                seen.add((w, said.lower()))
                if not out or out[-1][0] != w:
                    out.append([w, []])
                out[-1][1].append(said)
        wait.clear()
    for ln in page.splitlines():
        s = text(ln).strip(' :;*#')
        if m := SAID.match(s):
            said = SAID_END.split(m[1])[0].strip(' \'"\u2018\u2019\u201c\u201d')
            if h := re.match(r'hail,? +(.+)', said, re.I):
                put('')
                hailed = re.sub(r'^an? ', lambda a: a[0].lower(), h[1].strip(' .!?'))
            if said:
                wait.append((said, hailed))
        elif wait and (m := REPLY.match(s)):
            # "Vilissia says" for "Hail, Vilissia Moonglow": one name for one NPC
            who = re.split(r"'\. | (?=[a-z]+ (?:.* )?and$)", m[1])[0]   # 'Kalan nods and says'
            put(hailed if hailed.lower().startswith(who.lower()) else who)
    put('')
    return out


def entry(title, page):
    """One quest, or None if the page is not about a quest you can do."""
    if re.search(r'\{\{\s*(Itempage|Namedmobpage|Delete|DNE)\b', page, re.I):
        return None
    h = header(page)
    steps = parse([ln for b in blocks(page) for ln in b])
    for p in steps:
        p['steps'] = [s for s in p['steps'] if not TALK.search(s[0])]
    steps = [p for p in steps if p['steps']]
    if title not in NO_HEADER and not steps and not h and not re.search(r'^=+\s*Walkthrough', page, re.M | re.I):
        return None   # a list of other quests
    m = re.search(r'^==\s*Rewards?\s*==[ \t]*\n(.*?)(?=^==[^=]|\Z)', page, re.M | re.S | re.I)
    reward = m[1] if m else ''
    f = lambda k: '' if (v := text(h.get(k, ''))).lower() in ('?', '??', '-', 'none', 'unknown') else v
    zone = re.split(r',| \(or | at the | in ', re.sub(r'^The (?!Hole|Overthere|Warrens|Wakening)', '', f('start zone')))[0]
    lvl = re.search(r'\d+', f('minimum level'))
    era = re.search(r'\{\{(\w+) Era\}\}', page)
    got = [t for ln in re.split(r'<li>|\n', reward) if (t := text(ln).lstrip('*# ')) and not t.startswith(('{', '|', '!', 'File:'))]
    return {'name': title, 'zone': '' if zone.startswith('None') else ZONES.get(zone, zone), 'giver': f('quest giver'),
            'level': int(lvl[0]) if lvl else 0, 'who': f('classes'), 'classes': classes(f('classes'), page),
            'zones': f('related zones'), 'faction': f('required faction') or f('minimum faction'),
            'era': era[1] if era else '', 'reward': [t if len(t) <= 160 else t[:157] + '...' for t in got[:8]],
            'items': items(page, reward), 'say': says(page), 'parts': steps}


def sky_tests(page):
    """One entry per class from the tables 'Reward | Quest | Trigger Phrases | Rune | Quest Items'; each test is a part."""
    out = []
    for cls, table in re.findall(r'^=== *\[\[([^\]]+)\]\] Tests *===(.*?)(?=^==|\Z)', page, re.M | re.S):
        giver = re.search(r"Quest Giver:'''\s*(.*)", table)
        e = {'name': f'{cls} Plane of Sky Tests', 'zone': SKY, 'giver': text(giver[1]) if giver else '', 'level': 0,
             'who': cls, 'classes': [cls], 'zones': '', 'faction': '', 'era': 'Classic', 'reward': [], 'items': {}, 'say': [], 'parts': []}
        for row in table.split('\n|-')[1:]:
            cells = re.split(r'\n\| ?', row)[1:]
            if len(cells) < 5:
                continue
            need = [text(re.sub(r'\{\{SkyNoDrop\|(.*?)\}\}', r'\1', li))
                    for li in re.findall(r'<li>(.*?)</li>', cells[3] + cells[4], re.S)]
            e['reward'].append(text(cells[0]))
            e['parts'].append({'title': f'{text(cells[1])}  (say "{text(cells[2])}")', 'steps': [[n, 0] for n in need]})
            e['say'].append([text(cells[1]), [text(cells[2])]])
            for n in need:
                n = re.sub(r' \([^)]*\)$', '', n)
                e['items'][n] = e['items'].get(n, 0) + 1
        out.append(e)
    return out


def check():
    assert classes('All') == classes('ALL (designed for Paladin)') == classes('?') == []
    assert classes('War, Cle, SK') == ['Cleric', 'Shadow Knight', 'Warrior'] and classes('Erudite Necromancer') == ['Necromancer']
    assert set(CLASSES) - set(classes('ALL except NEC WIZ MAG ENC')) == INT == set(CLASSES) - set(classes('All except INT casters'))
    assert classes('?', '[[Category: Monk Quests]]') == ['Monk']
    page = ("Give him 4 x [[Honey Mead]]. He will give you a [[Torch]].\n: Bob says, 'Give me [[Pearl]]'\n"
            "Hand him the following:\n* [[Bat Wing]] (x2)\n* [[Bone Chips]]\nYou receive a [[Diamond]].\n")
    assert items(page, '') == {'Honey Mead': 4, 'Torch': 0, 'Pearl': 0, 'Bat Wing': 2, 'Bone Chips': 1, 'Diamond': 0}, items(page, '')
    assert says("""'''You say, 'Hail, Vilis Moon''''
: Vilis says, 'What do [you want]?'
You say, 'I want a [[Pearl]].' (needs amiable)
: Vilis says, 'No.'
You say, 'What of Bob?'
Bob says, 'Hm.'
You say, 'What of Bob?'""") == [['Vilis Moon', ['Hail, Vilis Moon', 'I want a Pearl.']], ['Bob', ['What of Bob?']], ['Vilis Moon', ['What of Bob?']]]
    assert 'Diamond' not in items(page + '[[Diamond]]\n', '[[Diamond]]\n')


if __name__ == '__main__':
    check()
    args = [a for a in sys.argv[1:] if a != '--say']
    saved = args[0] if args else None
    if saved and os.path.exists(saved):
        with open(saved, encoding='utf-8') as fh:
            pages = json.load(fh)
    else:
        pages = fetch()
        if saved:
            with open(saved, 'w', encoding='utf-8') as fh:
                json.dump(pages, fh)
    sky = sky_tests(pages.pop(SKY))
    assert len(sky) >= 14 and all(q['parts'] for q in sky), 'the Plane of Sky tables changed'
    names = {q['name'] for q in sky}
    quests = sorted([q for t in pages if t not in names and (q := entry(t, pages[t]))] + sky, key=lambda q: q['name'].lower())
    if '--say' in sys.argv:
        from quest_catalog import CATALOG
        new = {q['name']: q['say'] for q in quests}
        quests = [{**q, 'say': new.get(q['name'], q.get('say', []))} for q in CATALOG]
    assert len(quests) > 700, 'far fewer quests than expected; quest_catalog.py left as it was'
    with open(OUT, 'w', encoding='utf-8', newline='\n') as fh:
        fh.write('"""Quest facts from eqlwiki.com. Generated by tools/build_catalog.py; do not edit.\n\n'
                 "items: how many you hand in, 0 = only mentioned on the quest's page. classes: [] = all, or not stated.\n"
                 "say: [who, [what you say]], in order.\"\"\"\n")
        fh.write('CATALOG = [\n' + ''.join(f'    {q!r},\n' for q in quests) + ']\n')
    print(f'{len(quests)} quests, {sum(bool(q["parts"]) for q in quests)} with steps; skipped '
          f'{len(pages) - len(quests)} pages. Wrote {OUT}')
