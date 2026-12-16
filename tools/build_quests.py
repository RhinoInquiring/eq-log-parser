"""Rebuild quest_data.py from the eqlwiki.com quest checklists.

Usage: py tools/build_quests.py [pages.json]
Without an argument it downloads the pages from the wiki API. Each page's {{CheckboxList}} blocks are read:
headings, bold lines and bold top-level bullets with sub-bullets become parts; every other bullet is a step.
"""
import json
import os
import pprint
import re
import sys
import urllib.parse
import urllib.request

API = 'https://eqlwiki.com/api.php'
WIKI = 'https://eqlwiki.com/'
# page title -> (quest name, class, steps can be done in any order, epic it hands an item to or None)
PAGES = {
    "Crusader's Tests": ("Crusader's Tests", 'Shadow Knight', True, None),
    **{f'{c} Epic Quest': (f'{c} Epic', c, False, None) for c in (
        'Bard', 'Beastlord', 'Berserker', 'Cleric', 'Druid', 'Enchanter', 'Magician', 'Monk', 'Necromancer',
        'Paladin', 'Ranger', 'Rogue', 'Shadow Knight', 'Shaman', 'Warrior', 'Wizard')},
    # quests that make an item an epic needs; listed under that epic
    'The Sword of Nobility': ('Sword of Nobility (Ghoulbane)', 'Paladin', False, 'Paladin Epic'),
    "Zimel's Blades (SoulFire)": ("Zimel's Blades (SoulFire)", 'Paladin', False, 'Paladin Epic'),
    'The Fiery Avenger': ('The Fiery Avenger', 'Paladin', False, 'Paladin Epic'),
}
# pages with several checklists: which blocks to use (default: all)
BLOCKS = {
    'Ranger Epic Quest': [1],    # block 0 is a short summary of block 1
    'Wizard Epic Quest': [0],    # 0 = post-revamp (EQL), 1 = pre-revamp
}
# pages whose short plain lines ('Components') head parts; elsewhere such lines are notes
PLAIN_TITLES = {'The Sword of Nobility'}
OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'quest_data.py')


def fetch():
    q = urllib.parse.urlencode({'action': 'query', 'prop': 'revisions', 'rvprop': 'content', 'rvslots': 'main',
                                'format': 'json', 'redirects': 1, 'titles': '|'.join(PAGES)})
    req = urllib.request.Request(f'{API}?{q}', headers={'User-Agent': 'eq-log-parser quest builder'})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r)


def clean(text):
    text = re.sub(r'<!--.*?-->', '', text)
    text = re.sub(r'\[\[:?(?:[^|\]]*\|)?([^\]]*)\]\]', r'\1', text)        # [[target|label]], [[:page]] -> label
    text = re.sub(r'\[https?://\S+ ([^\]]*)\]', r'\1', text)                 # [url label] -> label
    text = re.sub(r'\{\{[^}]*\}\}', '', text)
    text = re.sub(r'<br\s*/?>', ' ', text)
    text = re.sub(r'<[^>]+>', '', text)
    text = text.replace("'''", '').replace("''", '').replace('&nbsp;', ' ')
    text = text.replace('[', '').replace(']', '').replace('\ufffd', '-')   # '\ufffd': a dash lost on the wiki
    return re.sub(r'\s+', ' ', text).strip(' :')


def blocks(wikitext):
    """Line lists of each {{CheckboxList}} block. A block ends at {{End}}, the next block, or a walkthrough heading."""
    out, cur = [], None
    for line in wikitext.splitlines():
        if '{{CheckboxList}}' in line:
            if cur:
                out.append(cur)
            cur = []
            continue
        if cur is None:
            continue
        if '{{End}}' in line or re.match(r'^==\s*[^=].*(walkthrough|related|reference|guide|resources|details)', line, re.I):
            if '{{End}}' in line:
                cur.append(line.split('{{End}}')[0])
            out.append(cur)
            cur = None
            continue
        cur.append(line)
    if cur:
        out.append(cur)
    return out


def parse(lines, plain_titles=False):
    parts, heads = [], {}   # heads: heading level -> text, for 'Stage 1 · Field of Bone' titles
    items = []              # (depth, raw text) bullets in order, with ('part', title) markers
    for line in lines:
        s = line.strip()
        if not s:
            continue
        if m := re.match(r'^(=+)\s*(.*?)\s*=+$', s):
            level = len(m[1])
            heads = {k: v for k, v in heads.items() if k < level}
            heads[level] = clean(m[2])
            items.append(('part', ' · '.join(heads[k] for k in sorted(heads))))
        elif m := re.match(r'^([:*#]+)\s*(.*)$', s):
            items.append((m[1].count('*') + m[1].count('#') + m[1].count(':'), m[2]))
        elif re.match(r"^'''[^']{1,60}'''\s*$", s):   # short bold line = part title; long ones are steps
            items.append(('part', clean(s)))
        elif plain_titles and len(s) <= 60 and not s.endswith('.') and not s.startswith(('{', '|', '!', '[[File')):
            items.append(('part', clean(s)))                 # short plain line, e.g. 'Components'
    headed = any(d == 'part' for d, _ in items)
    for i, (depth, raw) in enumerate(items):
        if depth == 'part':
            parts.append({'title': raw, 'steps': []})
            continue
        nxt = items[i + 1][0] if i + 1 < len(items) else None
        if depth == 1 and isinstance(nxt, int) and nxt > depth:   # top bullet with sub-bullets: a part if short
            m = re.match(r"^'''(.*?)'''(.*)$", raw)
            title, rest = (clean(m[1]), clean(m[2])) if m else (clean(raw), '')
            # plain bullets only when the list has no headings; a sentence ('...pendant.') is a step, not a title
            if len(title) <= 60 and not title.endswith('.') and (m or not headed):
                parts.append({'title': title, 'steps': [[rest, 2]] if rest else []})   # rest: a note, e.g. a warning
                continue
        text = clean(raw)
        if not text:
            continue
        if not parts:
            parts.append({'title': '', 'steps': []})
        parts[-1]['steps'].append([text, depth])
    parts = [p for p in parts if p['steps']]
    for p in parts:   # indent relative to the part's shallowest step
        base = min(d for _, d in p['steps'])
        p['steps'] = [[t, d - base] for t, d in p['steps']]
    return parts


def build(data):
    quests = []
    pages = {p['title']: p for p in data['query']['pages'].values()}
    for title, (name, cls, free, for_) in PAGES.items():
        text = pages[title]['revisions'][0]['slots']['main']['*']
        bl = blocks(text)
        use = BLOCKS.get(title, range(len(bl)))
        parts = parse([line for i in use for line in bl[i]], title in PLAIN_TITLES)
        quests.append({'name': name, 'class': cls, 'free': free, 'epic': not free and not for_, 'for': for_,
                       'url': WIKI + title.replace(' ', '_'), 'parts': parts})
        print(f'{name:22} {len(parts):3} parts {sum(len(p["steps"]) for p in parts):4} steps')
    return quests


if __name__ == '__main__':
    data = json.load(open(sys.argv[1], encoding='utf-8')) if len(sys.argv) > 1 else fetch()
    quests = build(data)
    with open(OUT, 'w', encoding='utf-8', newline='\n') as fh:
        fh.write('"""Generated by tools/build_quests.py from eqlwiki.com quest checklists. Do not edit by hand."""\n')
        fh.write('QUESTS = ' + pprint.pformat(quests, width=120, sort_dicts=False) + '\n')
    print('wrote', OUT)
