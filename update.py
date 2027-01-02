"""Finds a newer release on GitHub, downloads it and puts it in the place of this exe. Sends only plain requests (GitHub sees the IP, nothing else).
The running exe is never swapped while in use: it still reads modules from its own file."""
import glob
import hashlib
import json
import logging
import os
import subprocess
import sys
import urllib.request

LATEST = 'https://api.github.com/repos/RhinoInquiring/eq-log-parser/releases/latest'
RELEASES = 'https://github.com/RhinoInquiring/eq-log-parser/releases'
LOCK = os.path.join(os.environ.get('LOCALAPPDATA', os.path.expanduser('~')), 'EQ Log Parser', 'running.lock')
FROZEN = getattr(sys, 'frozen', False)
log = logging.getLogger('eqparser.update')
_held = None


def parse(v):
    """'v0.10.2' -> (0, 10, 2); junk -> ()."""
    try:
        return tuple(int(x) for x in v.lstrip('vV').split('.'))
    except ValueError:
        return ()


def newer(tag, current):
    return parse(tag) > parse(current) and parse(tag) != ()


def _open(url, timeout, accept='*/*'):
    return urllib.request.urlopen(urllib.request.Request(url, headers={'Accept': accept, 'User-Agent': 'eq-log-parser-update-check'}), timeout=timeout)


def latest(timeout=8):
    """(tag, title, release page url, exe download url or page url, SHA-256 of the exe or '') of the newest release, or None offline."""
    try:
        with _open(LATEST, timeout, 'application/vnd.github+json') as r:
            d = json.load(r)
        exe = next((a for a in d.get('assets', []) if a['name'].endswith('.exe')), {})
        kind, _, sha = (exe.get('digest') or '').partition(':')
        return d['tag_name'], d.get('name') or d['tag_name'], d['html_url'], exe.get('browser_download_url', d['html_url']), sha if kind == 'sha256' else ''
    except Exception as e:   # offline, rate limited, GitHub down: try again next time, quietly
        log.info('Update check failed: %s', e)
        return None


def download(tag, url, sha, progress=lambda part: None, exe=sys.executable):
    """Gets the new exe and keeps it beside this one until install(). -> is it there, whole and as GitHub has it?"""
    new, part = f'{exe}.{".".join(map(str, parse(tag)))}.new', f'{exe}.{os.getpid()}.part'
    if os.path.exists(new):
        return True
    if not sha:
        log.warning('GitHub gives no checksum for %s: not installing it', tag)
        return False
    try:
        h, done = hashlib.sha256(), 0
        with _open(url, 30) as r, open(part, 'wb') as fh:
            size = int(r.headers.get('Content-Length') or 0)
            while block := r.read(1 << 18):
                fh.write(block)
                h.update(block)
                done += len(block)
                progress(done / size if size else 0)
        if h.hexdigest() != sha.lower():
            raise ValueError('the checksum is not the one GitHub gives')
        os.replace(part, new)
        log.info('Downloaded %s', new)
        return True
    except Exception:   # offline halfway, disk full, a folder we may not write in
        log.warning('Cannot download %s', url, exc_info=True)
        _remove(part)
        return False


def _remove(path):
    try:
        os.remove(path)
    except OSError:   # gone already, or in use: next time
        pass


def _waiting(exe):
    """{file: version} of the downloads beside the exe."""
    return {p: p[len(exe) + 1:-4] for p in glob.glob(glob.escape(exe) + '.*.new')}


def tidy(current, exe=sys.executable):
    """Removes what earlier updates left."""
    for p in [exe + '.old', *glob.glob(glob.escape(exe) + '.*.part'), *(p for p, v in _waiting(exe).items() if not newer(v, current))]:
        _remove(p)


def alone():
    """Is no other window of the app open? Every one holds LOCK open, and Windows deletes no open file."""
    global _held
    if _held:
        _held.close()
    try:
        os.makedirs(os.path.dirname(LOCK), exist_ok=True)
        try:
            os.remove(LOCK)
            return True
        except FileNotFoundError:
            return True
        except OSError:
            return False
        finally:
            _held = open(LOCK, 'ab')
    except OSError:
        log.warning('Cannot use %s', LOCK, exc_info=True)
        return False


def install(current, exe=sys.executable):
    """Puts a downloaded newer exe in the place of this one, under the same name. -> its version, or None.
    Afterwards only start() and leave: modules not loaded yet can no longer be read."""
    new, version = max(_waiting(exe).items(), key=lambda w: parse(w[1]), default=(None, ''))
    if not newer(version, current):
        return None
    if not alone():
        log.info('%s waits: the app is open twice', version)
        return None
    try:
        os.replace(exe, exe + '.old')   # Windows lets a running exe be renamed, not overwritten
        try:
            os.rename(new, exe)
        except OSError:
            os.rename(exe + '.old', exe)
            raise
    except OSError:
        log.warning('Cannot install %s; trying again at the next start', new, exc_info=True)
        return None
    log.info('Installed %s', version)
    return version


def start(args):
    """Runs the exe afresh, as if clicked."""
    subprocess.Popen([sys.executable, *args], env={**os.environ, 'PYINSTALLER_RESET_ENVIRONMENT': '1'})


if __name__ == '__main__':
    import pathlib
    import tempfile
    assert newer('v0.5.0', '0.4.0') and newer('v0.10.0', '0.9.9') and newer('v1.0', '0.9.9')
    assert not newer('v0.4.0', '0.4.0') and not newer('v0.3.9', '0.4.0') and not newer('nightly', '0.4.0')
    logging.disable()
    with tempfile.TemporaryDirectory() as d:
        LOCK = os.path.join(d, 'running.lock')
        src, exe = pathlib.Path(d, 'release'), pathlib.Path(d, 'EQ [1].exe')   # [ ] mean something to glob
        src.write_bytes(b'new')
        exe.write_bytes(b'old')
        url, sha, seen = src.as_uri(), hashlib.sha256(b'new').hexdigest(), []
        names = lambda: sorted(p.name for p in pathlib.Path(d).glob('EQ*'))
        assert not download('v0.10.0', url, '', exe=str(exe)) and not download('v0.10.0', url, '0' * 64, exe=str(exe))
        assert names() == ['EQ [1].exe'] and install('0.9.0', str(exe)) is None   # nothing bad stays
        assert download('v0.10.0', url, sha, seen.append, str(exe)) and seen == [1]
        pathlib.Path(f'{exe}.0.9.5.new').write_bytes(b'between')
        other = open(LOCK, 'ab')
        assert install('0.9.0', str(exe)) is None and exe.read_bytes() == b'old'   # open twice
        other.close()
        assert install('0.10.0', str(exe)) is None   # never back to an older or the same one
        assert install('0.9.0', str(exe)) == '0.10.0' and exe.read_bytes() == b'new'
        assert pathlib.Path(f'{exe}.old').read_bytes() == b'old'
        tidy('0.10.0', str(exe))
        assert names() == ['EQ [1].exe']
        _held.close()
    print('ok')
