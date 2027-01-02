"""Start where the app stopped: keeps what was read from a log, so the next start only reads the lines added since.
Any doubt (new version of the app, another or shortened log, another database) and the whole log is read again."""
import hashlib
import os
import pickle
import sys
import time

import eqlog
import mobdb
from applog import log

DIR = os.path.join(os.environ.get('LOCALAPPDATA', os.path.expanduser('~')), 'EQ Log Parser', 'cache')
EVERY = 4 << 20   # bytes of new log before it is saved again
QUIET = 2         # seconds without a line: whatever comes next then has a later time than all that was read
SAMPLE = 1 << 16
TABLES = ('kills', 'loot', 'cons', 'stats', 'factions', 'speech', 'resists', 'uses', 'ground')


def _code():
    """Changes with every build, so an older version's state is never used."""
    files = [sys.executable] if getattr(sys, 'frozen', False) else [eqlog.__file__, mobdb.__file__, __file__]
    return [(s.st_size, s.st_mtime_ns) for s in map(os.stat, files)]


def _sample(path, offset):
    """Fingerprint of the log's start and of the part just before offset."""
    h = hashlib.sha256()
    with open(path, 'rb') as fh:
        h.update(fh.read(min(SAMPLE, offset)))
        fh.seek(max(0, offset - SAMPLE))
        h.update(fh.read(min(SAMPLE, offset)))
    return h.hexdigest()


def _file(char):
    return os.path.join(DIR, f'{char}.pickle')


def due(parser, offset, saved):
    return offset - saved >= EVERY and time.time() - parser.last_t > QUIET


def save(path, offset, parser, rec):
    """Call under the lock. offset = just after the last line read. Commits the database."""
    char, token = rec.char, os.urandom(16).hex()
    try:
        os.makedirs(DIR, exist_ok=True)
        head = {'code': _code(), 'offset': offset, 'sample': _sample(path, offset), 'token': token}
        state = {k: v for k, v in parser.__dict__.items() if k != 'live'}, {k: v for k, v in rec.__dict__.items() if k not in ('db', 'parser')}
        with open(_file(char) + '.new', 'wb') as fh:
            pickle.dump(head, fh, -1)
            pickle.dump(state, fh, -1)
        os.replace(_file(char) + '.new', _file(char))
    except OSError:
        log.warning('Cannot save how far the log was read; the next start reads all of it', exc_info=True)
        return
    rec.db.execute('INSERT OR REPLACE INTO resume VALUES (?,?)', (char, token))
    rec.db.commit()


def load(path, parser, rec):
    """Puts the saved state in the (new) parser and recorder -> the offset to read on from; 0 = read it all."""
    try:
        with open(_file(rec.char), 'rb') as fh:
            head = pickle.load(fh)
            token = rec.db.execute('SELECT token FROM resume WHERE char=?', (rec.char,)).fetchone()
            if (head['code'] != _code() or token != (head['token'],) or os.path.getsize(path) < head['offset']
                    or _sample(path, head['offset']) != head['sample']):
                log.info('The saved state is not for this log, database or version: reading the whole log')
                return 0
            p, r = pickle.load(fh)
    except FileNotFoundError:
        return 0
    except Exception:   # half written, or from a version whose classes differ
        log.warning('Cannot use the saved state: reading the whole log', exc_info=True)
        return 0
    # what the last run recorded after saving is read again: take it out first
    # ponytail: the hour the clock is set back is not told apart; reading the whole log again puts it right
    db, mine = rec.db, 'visit IN (SELECT id FROM visits WHERE char=?)'
    for table in TABLES:
        db.execute(f'DELETE FROM {table} WHERE t>? AND {mine}', (p['last_t'], rec.char))
    for t, npc, text in r['waiting']:   # these had no trigger or source yet, and get their own, earlier time once they do
        db.execute(f'DELETE FROM speech WHERE t=? AND npc=? AND text=? AND {mine}', (t, npc, text, rec.char))
    for t, faction, *_ in r['standing']:
        db.execute(f'DELETE FROM factions WHERE t=? AND faction=? AND {mine}', (t, faction, rec.char))
    r['players'] |= rec.players
    parser.__dict__.update(p)
    rec.__dict__.update(r)
    return head['offset']


if __name__ == '__main__':
    import shutil
    import tempfile
    DIR = tempfile.mkdtemp()
    try:
        L = os.path.join(DIR, 'eqlog_Hero_x.txt')
        clock = lambda s: time.strftime('[%a %b %d %H:%M:%S %Y] ', time.localtime(1_700_000_000 + s))
        text = ['You have entered Rat Hill.']
        for i in range(6):
            text += ['a rat scowls at you, ready to attack. (Lvl: 3)', f'You slash a rat for {10 + i} points of damage.', 'a rat bites YOU for 3 points of damage.', 'a rat kicks YOU for 3 points of damage.', 'a rat begins casting Zap.',
                     'Your faction standing with Rats has been adjusted by -5.', 'You have slain a rat!',
                     "--You have looted a Rat Ear from a rat's corpse.--", "You say, 'Hail, Elder Fay'", "Elder Fay says, 'Well met, Hero.'",
                     "You say, 'ground Rat Ear'", f'Your Location is {i}.00, -2.50, 3.00',
                     "a big rat says, 'I will bite you!'", 'You slash a big rat for 5 points of damage.', 'A big rat resisted your Zap II!', 'You hit a big rat for 9 points of fire damage by Zap II.', 'You have entered Rat Hole.' if i % 2 else
                     'You have entered Rat Hill.', 'Your faction standing with Rats has been adjusted by -7.', 'You have slain a big rat!']
        lines = [clock(i) + x for i, x in enumerate(text)]

        def rows(db):
            return {t: sorted(map(repr, db.execute(f'SELECT v.start, x.* FROM {t} x JOIN visits v ON v.id = x.visit'))) for t in TABLES} | {
                'visits': db.execute('SELECT * FROM visits').fetchall()}

        def read(db, resumed):
            p = eqlog.Parser('Hero')
            r = mobdb.Recorder(db, p, 'Hero_x')
            at = load(L, p, r) if resumed else 0
            with open(L, 'rb') as fh:
                fh.seek(at)
                for ln in fh.read().decode().split('\n')[:-1]:
                    p.feed(ln)
                    r.feed(ln)
                end = fh.tell()
            db.commit()
            return p, r, at, end

        def write(n):
            with open(L, 'w', newline='') as fh:
                fh.write(''.join(x + '\r\n' for x in lines[:n]))
        view = lambda p: [(f.start, f.end, f.edges, f.kills, f.sess, f.visit) for f in p.fights + [p.fight]]
        write(len(lines))
        whole = mobdb.connect(':memory:')
        plain, *_ = read(whole, False)
        want = rows(whole)
        assert all(want.values()), want
        for cut in range(1, len(lines)):   # saved after any line, then more was recorded before the app closed: the same in the end
            db = mobdb.connect(':memory:')
            write(cut)
            p, r, _, end = read(db, False)
            save(L, end, p, r)
            write(len(lines))
            for ln in lines[cut:cut + 9]:
                p.feed(ln)
                r.feed(ln)
            db.commit()
            p, r, at, _ = read(db, True)
            assert at == end and rows(db) == want and view(p) == view(plain) and p.lines == plain.lines, cut
        assert load(L, eqlog.Parser('Hero'), mobdb.Recorder(mobdb.connect(':memory:'), p, 'Hero_x')) == 0   # another database
        write(2)
        assert load(L, eqlog.Parser('Hero'), r) == 0   # the log was started afresh
        write(len(lines))
        with open(_file('Hero_x'), 'r+b') as fh:
            fh.truncate(300)
        logging_off = log.disabled
        log.disabled = True
        assert load(L, eqlog.Parser('Hero'), r) == 0   # damaged
        log.disabled = logging_off
    finally:
        shutil.rmtree(DIR, ignore_errors=True)
    print('ok')
