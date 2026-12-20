"""Checks GitHub for a newer release. Sends only a plain request (GitHub sees the IP, nothing else)."""
import json
import logging
import urllib.request

LATEST = 'https://api.github.com/repos/RhinoInquiring/eq-log-parser/releases/latest'
log = logging.getLogger('eqparser.update')


def parse(v):
    """'v0.10.2' -> (0, 10, 2); junk -> ()."""
    try:
        return tuple(int(x) for x in v.lstrip('vV').split('.'))
    except ValueError:
        return ()


def newer(tag, current):
    return parse(tag) > parse(current) and parse(tag) != ()


def latest(timeout=8):
    """(tag, title, release page url, exe download url or page url) of the newest release, or None offline."""
    try:
        req = urllib.request.Request(LATEST, headers={'Accept': 'application/vnd.github+json',
                                                      'User-Agent': 'eq-log-parser-update-check'})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            d = json.load(r)
        exe = next((a['browser_download_url'] for a in d.get('assets', []) if a['name'].endswith('.exe')),
                   d['html_url'])
        return d['tag_name'], d.get('name') or d['tag_name'], d['html_url'], exe
    except Exception as e:   # offline, rate limited, GitHub down: try again next time, quietly
        log.info('Update check failed: %s', e)
        return None


if __name__ == '__main__':
    assert newer('v0.5.0', '0.4.0') and newer('v0.10.0', '0.9.9') and newer('v1.0', '0.9.9')
    assert not newer('v0.4.0', '0.4.0') and not newer('v0.3.9', '0.4.0') and not newer('nightly', '0.4.0')
    print('ok')
