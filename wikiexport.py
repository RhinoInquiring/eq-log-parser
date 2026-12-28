"""Preview of your kills and loot in EQLWiki's observation format (https://eqlwiki.com/API_Documentation, schema 1).

    py -3.13 wikiexport.py [output.json]      writes logs/wiki-preview.json by default
    py -3.13 wikiexport.py --test             self-check

Only writes a local file: there is no network code here, and the database is opened read-only.
Your character's name is left out.
"""
import hashlib
import json
import os
import sqlite3
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import mobdb

MAX_EVENTS, MAX_BYTES, MAX_NAME, MAX_TIER = 100, 262144, 230, 10   # the wiki's limits
OUT = Path(__file__).with_name('logs') / 'wiki-preview.json'

ROWS = f"""
SELECT 'kill', k.t, v.id, v.char, v.base, {mobdb.MODE_SQL}, k.mob, '', 1 FROM kills k JOIN visits v ON v.id = k.visit
UNION ALL
SELECT 'loot', l.t, v.id, v.char, v.base, {mobdb.MODE_SQL}, l.src, l.item, l.qty FROM loot l JOIN visits v ON v.id = l.visit
ORDER BY 2, 1, 7, 8, 9"""


def chests(db):
    """{(visit id, time looted): the bosses whose chest it was}; chests no boss can be named for are left out.

    A visit alone can mislead: a slow kill splits an encounter, a named killed just before joins it, and a boss's death
    can be missing from the log. So the bosses must have come up together in two visits, and the set seen most wins."""
    named = mobdb.named_mobs(db)
    edits = {k: (n, b) for k, n, b in db.execute('SELECT key, name, bosses FROM encounters')}
    found, sets, out = [], {}, {}
    for v in mobdb.visits(db):
        times = iter([row[0] for row in v.loot if row[2] == 'Chest'])   # same rows, same order as the encounters' loot
        for key, _, bosses, loot in mobdb._encounters(v, named, edits):
            ts = [next(times) for _ in loot]
            if edits.get(f'{v.base}|{key}', (None, None))[1]:            # you named the bosses yourself
                out.update(((v.id, t), bosses) for t in ts)
                continue
            sets.setdefault(v.base, Counter())[tuple(bosses)] += 1
            found.append((v.id, v.base, set(bosses), {m for t, m in v.kills if t <= ts[0]}, ts))
    for vid, base, bosses, killed, ts in found:
        fits = [(n, len(b), b) for b, n in sets[base].items() if n > 1 and bosses & set(b) and killed >= set(b)]
        if fits:
            out.update(((vid, t), max(fits)[2]) for t in ts)
    return out


def events(db):
    """(events oldest first, how many break the wiki's limits, how many are crawl rewards); the last two are left out."""
    out, skipped, rewards, seen, bosses = [], 0, 0, Counter(), chests(db)
    for row in db.execute(ROWS):
        kind, t, visit, char, zone, mode, mob, item, qty = row
        if mob == 'Reward Chest':   # a dungeon crawl's reward: the log does not say what mob would drop it
            rewards += 1
            continue
        # The ID must be the same after a log is re-read, so it is made from the line itself, not from row numbers.
        # Equal lines in one second are told apart by counting them.
        line = kind, t, char, zone, mob, item, qty
        seen[line] += 1
        eid = 'eqlp_' + hashlib.sha256(json.dumps([*line, seen[line]]).encode()).hexdigest()[:40]
        e = {'id': eid, 'kind': kind,
             'observedAt': datetime.fromtimestamp(t, timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
             'server': char.partition('_')[2], 'zone': zone, 'npc': mob, 'quantity': qty,
             # ponytail: a Normal instance looks like the open world in the log; the wiki calls both 'normal'
             'instance': 'raid' if mode == 'raid' else 'normal', 'sourceKind': 'kill-line'}
        if kind == 'loot':
            e['item'], tier = mobdb.split_plus(item)   # not visits.tier: that is the zone's difficulty
            e['tier'] = tier if tier <= MAX_TIER else None
            e['sourceKind'] = 'explicit-corpse'
            if mob == 'Chest':
                # ponytail: more runs can change the bosses; an uploader must keep what it sent, not work it out again
                e['npc'] = ' + '.join(bosses.get((visit, t), ()))   # one event has one npc field, so all go in it
                e['sourceKind'] = 'encounter-target' if e['npc'] else 'unknown'
        if not 1 <= qty <= 1000 or max(map(len, (zone, e['npc'], item))) > MAX_NAME or not e['server']:
            skipped += 1
            continue
        out.append(e)
    return out, skipped, rewards


def batches(evs):
    out = []
    for i in range(0, len(evs), MAX_EVENTS):
        part = evs[i:i + MAX_EVENTS]
        bid = 'eqlp_' + hashlib.sha256(''.join(e['id'] for e in part).encode()).hexdigest()[:40]
        b = {'schemaVersion': 1, 'batchId': bid, 'clientVersion': 'eq-log-parser/preview', 'events': part}
        assert len(json.dumps(b, ensure_ascii=False).encode()) <= MAX_BYTES
        out.append(b)
    return out


def dump(bs):
    """JSON with one event per line, so it can be read and searched."""
    one = lambda x: json.dumps(x, ensure_ascii=False)
    return '[\n' + ',\n'.join(
        one({k: v for k, v in b.items() if k != 'events'})[:-1] + ', "events": [\n  '
        + ',\n  '.join(map(one, b['events'])) + '\n]}' for b in bs) + '\n]\n'


def main(out=OUT):
    if not os.path.exists(mobdb.DB):
        sys.exit(f'No database at {mobdb.DB}: open a log in the parser first.')
    db = sqlite3.connect(Path(mobdb.DB).as_uri() + '?mode=ro', uri=True)
    evs, skipped, rewards = events(db)
    db.close()
    bs = batches(evs)
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(dump(bs), encoding='utf-8')
    n = Counter(e['kind'] for e in evs)
    print(f'{n["kill"]} kills + {n["loot"]} loots in {len(bs)} batches; left out: {rewards} crawl rewards, '
          f'{skipped} invalid. Nothing was sent.\n{out}')


def test():
    db = mobdb.connect(':memory:')
    add = lambda vid: (
        db.execute("INSERT INTO visits (id, char, start, end, zone, base, size, tier, instance) "
                   "VALUES (?, 'Me_oggok', 0, 9, 'Kedge Keep - Solo 1 (Awakened)', 'Kedge Keep', 'Solo', 1, 1)", (vid,)),
        db.execute("INSERT INTO kills VALUES (?, 5, 'a rat')", (vid,)),
        db.executemany('INSERT INTO loot VALUES (?,?,?,?,?)', [
            (vid, 6, 'Belt +2', 'a rat', 1), (vid, 6, 'Belt +2', 'a rat', 1), (vid, 7, 'Gem', 'Chest', 3),
            (vid, 7, 'Prize', 'Reward Chest', 1), (vid, 8, 'Orb +11', 'a rat', 1), (vid, 9, 'x' * 231, 'a rat', 1)]))
    add(1)
    evs, skipped, rewards = events(db)
    kill, a, b, gem, orb = evs
    assert (skipped, rewards) == (1, 1)
    assert (kill['observedAt'], kill['server'], kill['zone'], kill['instance'], kill['sourceKind']) == (
        '1970-01-01T00:00:05Z', 'oggok', 'Kedge Keep', 'raid', 'kill-line') and 'item' not in kill
    assert (a['item'], a['tier'], a['npc'], a['sourceKind']) == ('Belt', 2, 'a rat', 'explicit-corpse')
    assert a['id'] != b['id']                                             # two of the same in one second
    assert (gem['npc'], gem['sourceKind'], gem['quantity'], gem['tier']) == ('', 'unknown', 3, 0)
    assert orb['tier'] is None
    for table in ('visits', 'kills', 'loot'):
        db.execute(f'DELETE FROM {table}')
    add(77)                                                               # log read again: new row numbers, same events
    assert events(db)[0] == evs
    bs = batches([dict(kill, id=f'eqlp_{i:05}') for i in range(201)])
    assert [len(x['events']) for x in bs] == [100, 100, 1] and json.loads(dump(bs)) == bs
    assert 'Me' not in dump(batches(evs))

    db = mobdb.connect(':memory:')

    def run(vid, zone, *rows):   # (time, mob) killed, or the time a chest was looted
        db.execute("INSERT INTO visits (id, char, start, end, zone, base, size, tier, instance) "
                   "VALUES (?, 'Me_oggok', ?, 0, ?, ?, 'Solo', 0, 1)", (vid, vid, zone, zone))
        for x in rows:
            if isinstance(x, tuple):
                db.execute('INSERT INTO kills VALUES (?,?,?)', (vid, *x))
            else:
                db.execute("INSERT INTO loot VALUES (?,?,'Scale','Chest',1)", (vid, x))
    run(1, 'Sky', (10, 'Sev'), (70, 'Tal'), (130, 'Gor'), 140, 150)
    run(2, 'Sky', (10, 'Sev'), (70, 'Tal'), (130, 'Gor'), 140)
    run(3, 'Sky', (10, 'Sev'), (70, 'Tal'), (300, 'Gor'), 310)                  # slow last kill: still all three
    run(4, 'Sky', (10, 'Sev'), (50, 'Extra'), (70, 'Tal'), (130, 'Gor'), 140)   # another named just before: not its chest
    run(5, 'Peak', (10, 'Hand'), 400)                                           # seen once: could be anybody's
    three = ('Gor', 'Sev', 'Tal')
    assert chests(db) == {(1, 140): three, (1, 150): three, (2, 140): three, (3, 310): three, (4, 140): three}
    db.execute("INSERT INTO encounters VALUES ('Peak|hand', NULL, 'Boss')")
    assert chests(db)[5, 400] == ['Boss']
    assert {e['npc'] for e in events(db)[0] if e['kind'] == 'loot'} == {'Gor + Sev + Tal', 'Boss'}
    print('ok')


if __name__ == '__main__':
    test() if sys.argv[1:] == ['--test'] else main(*sys.argv[1:2])
