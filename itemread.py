"""Item reader: a see-through frame over the game. Drag an item window into it, or a spell's (see spellread.py); its text is read with the text recognition built
into Windows, checked, compared with EQL Lookup, and saved. Looks at the screen only: nothing is clicked or read from
the game, and only the name of the item or spell is sent, to ask EQL Lookup for its page."""
import ctypes
import difflib
import json
import logging
import os
import re
import string
import struct
import subprocess
import tempfile
import threading
import time
import tkinter as tk
from ctypes import wintypes

from PIL import Image, ImageChops, ImageDraw, ImageFont, ImageOps

import applog
import itemtab
import lookup
from epic import CLASSES
from mobdb import split_plus
from overlay import ACCENT, BG, BOLD, DIM, FG, FONT, HEAD_BG, HEAL, load_cfg, save_cfg

log = logging.getLogger('eqparser.itemread')
FIND, SIZES = (3, 5), (2, 3, 4, 5, 6)   # the window is looked for, then read, at these sizes; most reads must agree on a number
LABELS = {'strength': 'STR', 'stamina': 'STA', 'agility': 'AGI', 'dexterity': 'DEX', 'wisdom': 'WIS', 'intelligence': 'INT', 'charisma': 'CHA',
          'ac': 'AC', 'hp': 'HP', 'mana': 'MANA', 'end': 'END', 'weight': 'WEIGHT', 'base dmg': 'DAMAGE', 'delay': 'DELAY', 'dmg bon': 'DAMAGE BONUS',
          'backstab dmg': 'BACKSTAB DMG', 'ratio': 'RATIO', 'accuracy': 'ACCURACY', 'haste': 'HASTE', 'range': 'RANGE', 'attack': 'ATTACK',
          'charges': 'CHARGES', 'hp regen': 'HP REGEN', 'mana regen': 'MANA REGEN', 'end regen': 'END REGEN', 'capacity': 'CAPACITY',
          'weight reduction': 'WEIGHT REDUCTION',
          **{f'sv {k}': f'SV {k.upper()}' for k in ('magic', 'fire', 'cold', 'disease', 'poison', 'void')}}
HOLDS = ('TINY', 'SMALL', 'MEDIUM', 'LARGE', 'GIANT')
SKILLS = ('1H Slashing', '2H Slashing', '1H Blunt', '2H Blunt', '1H Piercing', '2H Piercing', 'Hand to Hand', 'Archery', 'Throwing')
INK, GAP, TALL = 100, 7, 6   # brightness that counts as text, 0 to 255; pixels left between two words; pixels a digit is high at least
ANCHOR = 'Number'
LOOKS = str.maketrans('OoIl|gqSB', '001119958')   # letters a digit is taken for
BELOW = re.compile(r'\b((un)?modified|exalta|o\w+tation|effect|value|this)\b|exalta', re.I)
NUMBER = re.compile(r'[+-]?\d+(\.\d+)?%?$')
RED = '#e06c5a'
EMPTY = 'Drag an item or spell window in here'

OCR = r'''
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.Encoding]::UTF8
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics, ContentType=WindowsRuntime]
$null = [Windows.Storage.StorageFile, Windows.Storage, ContentType=WindowsRuntime]
$task = ([System.WindowsRuntimeSystemExtensions].GetMethods() | ? { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
    $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
function Wait-Op($op, $type) { $t = $task.MakeGenericMethod($type).Invoke($null, @($op)); $t.Wait(); $t.Result }
$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
if (-not $engine) { throw 'Windows has no text recognition for your language installed' }
foreach ($path in $env:EQ_READ.Split('|')) {
    $file = Wait-Op ([Windows.Storage.StorageFile]::GetFileFromPathAsync($path)) ([Windows.Storage.StorageFile])
    $stream = Wait-Op ($file.OpenAsync('Read')) ([Windows.Storage.Streams.IRandomAccessStream])
    $decoder = Wait-Op ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
    $bitmap = Wait-Op ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
    $result = Wait-Op ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
    $stream.Dispose()
    'PICTURE'
    foreach ($line in $result.Lines) { foreach ($w in $line.Words) { $b = $w.BoundingRect
        "{0}`t{1}`t{2}`t{3}`t{4}" -f [int]$b.X, [int]$b.Y, [int]$b.Width, [int]$b.Height, $w.Text } }
}
'''


class Unreadable(Exception):
    """An item window was there, but something in it is not certain: nothing is saved."""


# ---- picture -> words ----
def grab(x, y, w, h):
    """Picture of one part of the screen. ImageGrab copies every monitor first, ten times slower: the game would stutter."""
    u, g = ctypes.WinDLL('user32'), ctypes.WinDLL('gdi32')
    H, I = wintypes.HANDLE, ctypes.c_int
    for f, back, *args in ((u.GetDC, H, H), (u.ReleaseDC, I, H, H), (g.CreateCompatibleDC, H, H), (g.CreateCompatibleBitmap, H, H, I, I),
                           (g.SelectObject, H, H, H), (g.BitBlt, wintypes.BOOL, H, I, I, I, I, H, I, I, wintypes.DWORD), (g.DeleteObject, I, H),
                           (g.DeleteDC, I, H), (g.GetDIBits, I, H, H, wintypes.UINT, wintypes.UINT, ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT)):
        f.restype, f.argtypes = back, args
    screen = u.GetDC(None)
    dc, bitmap = g.CreateCompatibleDC(screen), g.CreateCompatibleBitmap(screen, w, h)
    try:
        old = g.SelectObject(dc, bitmap)
        ok = g.BitBlt(dc, 0, 0, w, h, screen, x, y, 0x00CC0020)   # SRCCOPY
        g.SelectObject(dc, old)
        info = struct.pack('<IiiHHIIiiII', 40, w, -h, 1, 32, 0, 0, 0, 0, 0, 0)
        pixels = ctypes.create_string_buffer(w * h * 4)
        if not ok or not g.GetDIBits(dc, bitmap, 0, h, pixels, info, 0):
            raise OSError('Windows gave no picture of the screen')
    finally:
        g.DeleteObject(bitmap)
        g.DeleteDC(dc)
        u.ReleaseDC(None, screen)
    return Image.frombuffer('RGB', (w, h), pixels, 'raw', 'BGRX', 0, 1)


def recognize(im, sizes=SIZES):
    """[[(x, y, width, height, word)]], one list for each size, in the picture's own pixels."""
    r, g, b = im.convert('RGB').split()
    gray = ImageOps.invert(ImageChops.lighter(ImageChops.lighter(r, g), b))   # any bright colour becomes dark text on white
    with tempfile.TemporaryDirectory() as folder:
        paths = []
        for k in sizes:
            paths.append(os.path.join(os.path.realpath(folder), f'{k}.png'))
            gray.resize((im.width * k, im.height * k), Image.LANCZOS).save(paths[-1], compress_level=1)
        run = subprocess.run(['powershell', '-NoProfile', '-NonInteractive', '-Command', OCR], env={**os.environ, 'EQ_READ': '|'.join(paths)},
                             capture_output=True, timeout=30, creationflags=subprocess.CREATE_NO_WINDOW)
    if run.returncode:
        raise OSError(run.stderr.decode('utf-8', 'replace').strip()[:500])
    out = []
    for ln in run.stdout.decode('utf-8', 'replace').splitlines():
        if ln == 'PICTURE':
            out.append([])
        elif ln.count('\t') == 4:
            *box, word = ln.split('\t')
            out[-1].append((*(int(n) / sizes[len(out) - 1] for n in box), word))
    return out


def squeeze(im, left, top, right, bottom, gap=GAP):
    """The picture with the wide gaps in its number lines closed and ANCHOR in front of each -> (picture, [(top, bottom, pieces)]);
    pieces = [(x, right edge, how far it moved left, is it as tall as text, does it begin with a minus)]. The text recognition leaves out a '6' or '-7' that stands
    alone, and whole lines as short as 'HP: 6'."""
    r, g, b = im.convert('RGB').split()
    ink = ImageChops.lighter(ImageChops.lighter(r, g), b).point(lambda v: 255 * (v > INK)).crop((left, 0, right, im.height))
    out, moved = im.copy(), []
    for side in ((0, top, left, im.height), (right, top, im.width, im.height)):   # the window's border reads as '11B'
        out.paste((12, 12, 12), side)
    font = ImageFont.load_default(13)
    begin = left + int(font.getlength(ANCHOR)) + gap
    filled = [ink.crop((0, y, ink.width, y + 1)).getbbox() is not None for y in range(top, bottom)] + [False]
    start = None
    for y, on in enumerate(filled, top):
        if on and start is None:
            start = y
        elif not on and start is not None:
            a, z, start = start, y, None
            if z - a < TALL:
                continue
            strip = ink.crop((0, a, ink.width, z))
            columns = [strip.crop((x, 0, x + 1, z - a)).getbbox() is not None for x in range(ink.width)]
            line = im.crop((left, a, right, z))
            out.paste((12, 12, 12), (0, a, im.width, z))
            at, x, pieces = begin, 0, []
            while x < ink.width:   # words and the gaps between them
                if not columns[x]:
                    x += 1
                    continue
                end = x
                while end < ink.width and any(columns[end:end + GAP]):
                    end += 1
                box = strip.crop((x, 0, end, z - a)).getbbox()
                dash = next((n for n in range(x, end) if not columns[n]), end)   # the end of its first sign
                flat = strip.crop((x, 0, dash, z - a)).getbbox()
                minus = dash < end and dash - x > 1 and flat[3] - flat[1] <= 2 and flat[3] < box[3] - 1   # flat, and not a dot at the bottom
                if at + end - x < im.width:
                    out.paste(line.crop((x, 0, end, z - a)), (at, a))
                pieces.append((at, at + end - x, left + x - at, box[3] - box[1] >= TALL, minus))
                at, x = at + end - x + gap, end
            moved.append((a, z, pieces))
    d = ImageDraw.Draw(out)
    for a, z, _ in moved:
        d.text((left, (a + z) / 2), ANCHOR, font=font, fill='white', anchor='lm')
    return out, moved


def put_back(layouts):
    """[(reads, moved)] of squeezed pictures -> every read, its words where they stand in the window and without ANCHOR.
    Unreadable if a piece of text was read fewer than 3 times."""
    seen, out = {}, []
    for reads, moved in layouts:
        for read in reads:
            out.append([])
            for x, y, w, h, word in read:
                line = next((m for m in moved if m[0] <= y + h / 2 <= m[1]), None)
                if not line:
                    out[-1].append((x, y, w, h, word))
                    continue
                under = [p for p in line[2] if min(x + w, p[1]) - max(x, p[0]) > 0]
                if under:
                    if under[0][4] and x < under[0][0] + 5 and re.match(r'\d', word.translate(LOOKS)):   # its small minus was missed
                        word = '-' + word
                    for p in under:
                        seen.setdefault((line[0], p[0] + p[2]), set()).add(len(out))
                    out[-1].append((x + under[0][2], y, w, h, word))
    for a, z, pieces in layouts[0][1]:
        for x, _, by, tall, _ in pieces:
            if tall and len(seen.get((a, x + by), ())) < 3:
                near = [w for read in out for w in read if a <= w[1] + w[3] / 2 <= z and w[0] < x + by - 2]   # its label
                raise Unreadable('Part of a line was not read' + (f': what stands after {max(near)[4]}' if near else ''))
    return out


def block(reads):
    """(left edge, top, bottom) of the lines with numbers, or None: from 'Size:' to what stands below them."""
    for rows in map(lines, reads):
        text = [' '.join(w[4] for w in r) for r in rows]
        first = next((i for i, t in enumerate(text) if re.match(r'\W*size\b', t, re.I)), None)
        if first is not None:
            last = next((r for r, t in zip(rows[first:], text[first:]) if BELOW.search(t)), None)
            size = next(w for w in rows[first] if re.match(r'\W*size\b', w[4], re.I))
            return max(0, int(size[0]) - 4), int(size[1]) - 3, int(min(w[1] for w in last)) - 3 if last else int(max(w[1] + w[3] for w in rows[-1])) + 3


def read_window(im, known, spells):
    """understand() for the picture of one item window. What is not certain is read again with other gaps between the words."""
    where = block(recognize(im, FIND))
    if not where:   # its Lore tab
        return understand(recognize(im), known, spells)
    reads = []
    for gap in (GAP, 12):
        out, moved = squeeze(im, where[0], where[1], im.width - where[0], where[2], gap)
        reads.append((recognize(out), moved))
        try:
            return understand(put_back(reads), known, spells)
        except Unreadable as e:
            problem = e
    raise problem


def lines(words):
    """Words on one height together, top to bottom, each line left to right."""
    out = []
    for w in sorted(words, key=lambda w: w[1] + w[3] / 2):
        mid = w[1] + w[3] / 2
        if out and mid - out[-1][0] < 6:
            out[-1][1].append(w)
        else:
            out.append((mid, [w]))
    return [sorted(row) for _, row in out]


# ---- words -> facts ----
def close(text, among, cutoff):
    return next(iter(difflib.get_close_matches(text, among, 1, cutoff)), None)


def label_of(words):
    """(our name for a label, the words before it): 'Su Fire:' -> 'SV FIRE'. (None, words) if it is no label we know."""
    clean = [w for w in (re.sub(r'[^a-z]', '', x.lower()) for x in words) if w]
    if len(clean) > 1 and (save := close(clean[-1], ('magic', 'fire', 'cold', 'disease', 'poison', 'void'), .75)) and len(clean[-2]) < 4:
        return f'SV {save.upper()}', clean[:-2]
    for n in (2, 1):
        text = ' '.join(clean[-n:])
        if len(clean) >= n and (k := text if text in LABELS else close(text, [x for x in LABELS if len(x) > 3], .75) if len(text) > 3 else None):
            return LABELS[k], clean[:-n]
    return None, clean


def numbers(rows):
    """The block of numbers of one read -> ([(x, y, right edge, label or None, value, heroic part)], labels without a number, size, skill)."""
    found, lost, size, skill = [], [], '', ''
    for row in rows:
        waiting = []
        i = 0
        while i < len(row):
            x, y, w, h, word = row[i]
            i += 1
            plain = re.sub(r'\W', '', word.lower())
            if plain == 'size' and i < len(row) and row[i][4].lower().startswith('cap'):   # of a container: see understand()
                break
            if plain == 'size' and i < len(row):
                size, waiting, i = row[i][4], [], i + 1
                continue
            if plain == 'skill':
                rest = [t[4] for t in row[i:]]
                n, skill = next(((n, k) for n in (3, 2, 1) if (k := close(re.sub(r'^[Il]H', '1H', ' '.join(rest[:n])), SKILLS, .85))), (0, skill))
                waiting, i = [], i + n
                continue
            fixed = word.translate(LOOKS)
            if not re.search(r'\d', word) and not (len(word) < 3 and waiting and label_of(waiting)[0]):   # a letter is a digit only after a label
                fixed = word
            if not NUMBER.match(fixed):
                waiting.append(word)
            elif not waiting and fixed[0] == '+' and found and abs(found[-1][1] - y) < 6:
                found[-1] = (*found[-1][:5], int(re.sub(r'\D', '', fixed)))   # 31 +3
            else:
                label, before = label_of(waiting)
                if label is None and before:
                    label = ' '.join(before).upper()   # a stat we have no name for yet
                elif before and (k := label_of(before)[0]):
                    lost.append(k)
                found.append((x, y, x + w, label, fixed, 0))
                waiting = []
        if waiting and (k := label_of(waiting)[0]):
            lost.append(k)
    return found, lost, size, skill


def window(reads, width, height):
    """(left, top, right, bottom) of the item window in the picture, or None. Its tabs share its width equally: with a Lore tab
    beside it, 'Description' stands in the middle of the left half, else in the middle of the window, with 'Size:' at the left edge."""
    for rows in map(lines, reads):
        for i, row in enumerate(rows):
            if tab := next((w for w in row if w[4].startswith('Descrip')), None):
                mid = tab[0] + tab[2] / 2
                if lore := next((w for w in row if w[4] == 'Lore' and w[0] > mid), None):
                    half = (lore[0] + lore[2] / 2 - mid) / 2 + 6
                    return tuple(map(int, (max(0, mid - half), max(0, tab[1] - 32), min(width, mid + 3 * half), height)))
                if size := next((w for r in rows[i + 1:] for w in r if re.match(r'size\b', w[4], re.I) and w[0] < tab[0]), None):
                    left = size[0] - 14
                    return tuple(map(int, (max(0, left), max(0, tab[1] - 32), min(width, 2 * tab[0] + tab[2] - left), height)))


def agree(reads):
    """{label: (value, heroic part)} from numbers() of each size, or Unreadable."""
    spots = []   # what each read says about one place in the window
    for found, *_ in reads:
        for f in found:
            # one size may place a number a little further on: on the same line, the same label is the same number
            s = next((s for s in spots if abs(s[0][1] - f[1]) < 6 and (abs(s[0][2] - f[2]) < 6 or f[3] and f[3] in [o[3] for o in s])), None)
            s.append(f) if s else spots.append([f])
    out, bare = {}, []
    for s in sorted(spots, key=lambda s: s[0][1]):
        votes = [f[4:] for f in s]
        value = max(votes, key=votes.count)
        names = [f[3] for f in s if f[3]]
        label = max(names, key=lambda n: (n in LABELS.values(), names.count(n))) if names else None
        if label is None and len(votes) == 1 and not ('AC' in out and abs(out['AC'][2][2] - s[0][2]) <= 8 and 0 < s[0][1] - out['AC'][2][1] < 24):
            continue   # a speck that looked like a digit once
        if votes.count(value) < 2 or votes.count(value) * 2 <= len(votes):
            raise Unreadable(f'Not sure of {label or "a number"}: read as ' + ' or '.join(sorted({v[0] for v in votes})) + (' only once' if len(votes) == 1 else ''))
        if label is None:
            bare.append((s[0], value))
        elif label in out:
            raise Unreadable(f'{label} was read twice')
        else:
            out[label] = (*value, s[0])
    for spot, value in bare:   # the small 'HP:' is often missed; its number always stands right below AC's
        ac = out.get('AC')
        if 'HP' in out or not ac or abs(ac[2][2] - spot[2]) > 8 or not 0 < spot[1] - ac[2][1] < 24:
            raise Unreadable(f'Could not read what {value[0]} stands for')
        out['HP'] = (*value, spot)
    for label in {k for _, lost, *_ in reads for k in lost}:
        if label not in out:
            raise Unreadable(f'Could not read the number of {label}')
    return {k: v[:2] for k, v in out.items()}


def spell_name(text, spells):
    """'Buming Affliction Ill' -> 'Burning Affliction III'."""
    head, _, tail = text.rpartition(' ')
    if head and re.match(r'[IlVX1]+$', tail):
        text = f'{head} {re.sub("[l1]", "I", tail)}'
    if not spells or text.lower() in spells:
        return text
    hit = close(text.lower(), spells, .85)
    return re.sub(r' [ivx]+$', lambda m: m[0].upper(), string.capwords(hit), flags=re.I) if hit else text


def header(rows):
    """One read -> {'names': [name line, title], 'flags', 'classes', 'race', 'slots', 'tier', 'body': rows from Size on}, or None if this
    is no item window."""
    text = [' '.join(w[4] for w in r) for r in rows]
    top = next((i for i, t in enumerate(text) if re.search(r'\bDescrip', t)), None)
    size = next((i for i, t in enumerate(text) if top is not None and i > top and re.search(r'\bSize\b', t, re.I)), None)
    if size is None or top + 1 >= size:
        return None
    if len(re.findall(r'\bDescrip', text[top])) > 1 or sum(bool(re.search(r'\bDescrip', t)) for t in text) > 1:
        raise Unreadable('Two item windows in the frame: leave only one')
    left = next((w[0] for r in rows[top:size] for w in r if re.match(r'class\b', w[4], re.I)), None)
    out = {'names': [], 'flags': '', 'classes': None, 'race': '', 'slots': [], 'tier': None, 'up': None, 'more': {}, 'body': rows[size:]}
    if top:
        out['names'].append(re.sub(r' *\(?Au *g?mented\)?$', '', text[top - 1]))
    part = 'flags'
    for i in range(top + 1, size):
        t = ' '.join(w[4] for w in rows[i] if left is None or w[0] >= left - 4)   # not what is seen in the icon
        if i == top + 1:
            out['names'].insert(0, t)
        elif m := re.search(r'\b(Item Upgrade|Item Max Tier|Spell Upgrade)\W+([\dOIl]+)$', text[i]):   # what upgrades other items
            out['more'][m[1]] = m[2].translate(LOOKS)
            part = None
        elif m := re.search(r'\bcan(\W*not)? be up', text[i]):
            out['up'] = not m[1]
            part = None
        elif m := re.search(r'\bTier\W*([\dO]+)', text[i]):
            out['tier'] = int(m[1].replace('O', '0'))
            part = None
        elif re.search(r'\b(Place|Merge|Item)\b', text[i]):
            part = None
        elif m := re.match(r'(class|race)\W+(.*)', t, re.I):
            out['classes' if m[1].lower() == 'class' else 'race'] = re.sub(r'\bA[1lI][ 1lI]*(?=$|\s)', 'ALL', m[2]).strip()
            if close(m[2].strip().upper(), ('NONE',), .7):
                out['classes' if m[1].lower() == 'class' else 'race'] = 'NONE'
            part = 'slots'
        elif part == 'flags':
            out['flags'] = f'{out["flags"]} {t}'.strip()
        elif part == 'slots':
            out['slots'] += [s for w in t.split() if (s := close(re.sub(r'\W', '', w.upper()), itemtab.SLOTS, .8))]
    return out


def alike(name):
    """Same text for names the text recognition cannot tell apart: 'Incamadine' = 'Incarnadine', 'DOI' = 'Dol'."""
    same = re.sub(r'[l1|!]', 'i', name.lower().replace('rn', 'm').replace('0', 'o').replace('q', 'g'))
    return re.sub(r'[^\w ]', '', same)   # an apostrophe is read as a dot, or not at all


def name_of(said, known):
    """What each read calls the item -> (name, +, is it in known). known: {lower case name: name}."""
    said = [split_plus(re.sub(r' *\+ *(\d+)$', r' +\1', s)) for s in said]
    names = [n.strip(' .,') for n, _ in said if n.strip(' .,')]
    if not names:
        raise Unreadable('Could not read the name')
    ranks = [r for _, r in said]
    rank = max(ranks, key=ranks.count)
    for n in names:
        if n.lower() in known:
            return known[n.lower()], rank, True
    same = {}
    for k, v in known.items():
        same.setdefault(alike(k), v)
    for n in names:
        if alike(n) in same:
            return same[alike(n)], rank, True
    best = max(names, key=names.count)
    if names.count(best) > len(names) / 2:   # read the same way nearly every time: an item the site does not have
        return best, rank, False
    hit = close(best.lower(), known, .85)
    if not hit:
        raise Unreadable(f'Could not read the name: {best}?')
    return known[hit], rank, True


def lore_of(rows, known):
    """The Lore tab -> {'name', 'listed', 'lore': its text}, or None if this is something else."""
    titles, bodies = [], []
    for read in rows:
        top = next((i for i, r in enumerate(read) if any(w[4].startswith('Descrip') for w in r) and any(w[4] == 'Lore' for w in r)), None)
        if top:   # with the title above it
            titles.append(re.sub(r' *\(?Au *g?mented\)?$', '', ' '.join(w[4] for w in read[top - 1])))
            bodies.append(read[top + 1:])
    if len(titles) < 2:
        return None
    spots = []   # what each read says about one line
    for r in (r for b in bodies for r in b):
        s = next((s for s in spots if abs(s[0][0][1] - r[0][1]) < 6), None)
        s.append(r) if s else spots.append([r])
    spots = sorted((s for s in spots if len(s) * 2 > len(bodies)), key=lambda s: s[0][0][1])   # not what is seen once below the window
    left = spots[0][0][0][0] if spots else 0
    text, last = [], None
    for s in spots:
        if abs(s[0][0][0] - left) > 8 or last and s[0][0][1] - last > 60:   # the game world under the window
            break
        if last and s[0][0][1] - last > 24:
            text.append('')
        last = s[0][0][1]
        said = [' '.join(w[4] for w in r) for r in s]
        text.append(max(said, key=lambda t: sum(difflib.SequenceMatcher(None, t, o).ratio() for o in said)))   # most like the others
    if any(re.match(r'(Class|Race|Weight)\b', t) for t in text):
        raise Unreadable('Could not find the line with Size')
    if not text:
        raise Unreadable('Could not read the lore')
    name, _, listed = name_of(titles, known)
    return {'name': name, 'listed': listed, 'lore': '\n'.join(text)}


def understand(reads, known, spells=()):
    """recognize()'s words -> the item's facts (or its lore, see lore_of), None if no item window is there, or Unreadable."""
    rows = [lines(words) for words in reads]
    heads = [h for h in map(header, rows) if h]
    if len(heads) < 2:
        return lore_of(rows, known)
    name, rank, listed = name_of([n for h in heads for n in h['names']], known)
    if '(exaltation)' in name.lower() or any('(exalt' in h['names'][0].lower() for h in heads):
        raise Unreadable('This is an Exaltation: show the item itself')
    tiers = [h['tier'] for h in heads if h['tier'] is not None]
    if tiers.count(rank) == 0 and len(tiers) > 1:
        raise Unreadable(f'Not sure of the +: the name says +{rank}, Tier says {tiers[0]}')
    blocks, below = [], []
    for h in heads:
        body = h['body']
        end = next((i for i, r in enumerate(body) if BELOW.search(' '.join(w[4] for w in r))), len(body))
        blocks.append(numbers(body[:end]))
        below.append([' '.join(w[4] for w in r) for r in body[end:]])
    vote = lambda values: max(values, key=values.count) if (values := [v for v in values if v]) else ''
    classes = [h['classes'] for h in heads if h['classes'] and all(c in ('ALL', 'NONE') or c in CLASSES for c in h['classes'].split())]
    if any(h['classes'] for h in heads) and not classes:
        raise Unreadable('Could not read the classes')
    holds = vote([m[1].upper() for h in heads for r in h['body'] if (m := re.search(r'\bSize Cap\w*\W+(\w+)', ' '.join(w[4] for w in r), re.I))])
    effects, filled = {}, {}
    for text in below:
        for t in text:
            if m := re.search(r'\b(\w+) Exal\S+ \W*(.+)', t):
                filled.setdefault('Worn' if m[1] == 'Wom' else m[1], []).append('' if 'empty' in m[2].lower() else m[2])
            elif m := re.search(r'\b(Focus|Click|Worn|Wom|Combat|Proc) Effect\W+(.+)', t):
                effects.setdefault('Worn' if m[1] == 'Wom' else m[1], []).append(m[2])
    ups = [h['up'] for h in heads if h['up'] is not None]
    # an upgraded item says so too, at the highest +; an item with no such line and no Tier has nothing to upgrade
    fixed = not rank and (ups.count(False) > ups.count(True) if ups else not tiers)
    more = {k.upper(): (vote([h['more'].get(k) for h in heads]), 0) for k in dict.fromkeys(k for h in heads for k in h['more'])}
    return {'name': name, 'rank': rank, 'listed': listed, 'fixed': fixed, 'amp': bool(vote(filled.get('Amplification', []))),
            'stats': agree(blocks) | more, 'flags': vote([h['flags'] for h in heads]), 'class': vote(classes), 'race': vote([h['race'] for h in heads]),
            'slots': vote([' '.join(h['slots']) for h in heads]), 'size': vote([b[2] for b in blocks]), 'skill': vote([b[3] for b in blocks]), 'holds': close(holds, HOLDS, .6) or holds,
            'effects': {k: effect(vote(v), spells) for k, v in effects.items()},
            'exaltations': {k: re.sub(r'\(Exal\w*\S*$', '(Exaltation)', vote(v)) for k, v in filled.items() if vote(v)}}


def effect(text, spells):
    name, bracket, rest = text.partition(' (')
    return spell_name(name, spells) + bracket + rest


# ---- what was read ----
def save(db, facts):
    if 'lore' in facts:
        db.execute('INSERT OR REPLACE INTO item_lore VALUES (?,?,?)', (facts['name'], time.time(), facts['lore']))
        db.commit()
        return
    if facts.get('fixed') and itemtab.item_key(facts['name']) in itemtab.upgradeable(db):   # before this window replaces the one that said so
        facts['fixed'] = False
    facts = {k: v for k, v in facts.items() if k != 'listed'}
    db.execute('INSERT OR REPLACE INTO item_reads VALUES (?,?,?,?,?)', (facts['name'], facts['rank'], facts['amp'], time.time(), json.dumps(facts)))
    db.commit()


def ask_site(facts):
    """Adds what EQL Lookup says about the item; nothing if it does not answer."""
    try:
        facts['site'] = itemtab.site_stats(lookup.item_page(itemtab.site_name(facts)), facts['rank'], facts['amp'])
    except (OSError, ValueError) as e:
        log.warning('EQL Lookup did not answer about %s: %s', facts['name'], e)
    return 'site' in facts


def fix_names(db, known):
    """Gives what was saved under a misread name its right one. Of two windows at the same + the later one stays."""
    right = {}
    for k, v in known.items():
        right.setdefault(alike(k), v)
    wrong = lambda name: right.get(alike(name)) if name.lower() not in known else None
    for name, rank, amp, t, facts in db.execute('SELECT name, rank, amp, t, facts FROM item_reads').fetchall():
        if new := wrong(name):
            facts = {k: v for k, v in json.loads(facts).items() if k != 'site'} | {'name': new, 'listed': True}
            db.execute('DELETE FROM item_reads WHERE name=? AND rank=? AND amp=?', (name, rank, amp))
            db.execute("""INSERT INTO item_reads VALUES (?,?,?,?,?) ON CONFLICT DO UPDATE SET t=excluded.t, facts=excluded.facts
                WHERE excluded.t > item_reads.t""", (new, rank, amp, t, json.dumps(facts)))
            log.info('Item name corrected: %s is %s', name, new)
    for name, t, text in db.execute('SELECT name, t, text FROM item_lore').fetchall():
        if new := wrong(name):
            db.execute('DELETE FROM item_lore WHERE name=?', (name,))
            db.execute('INSERT INTO item_lore VALUES (?,?,?) ON CONFLICT DO UPDATE SET t=excluded.t, text=excluded.text WHERE excluded.t > item_lore.t', (new, t, text))
            log.info('Item name corrected: %s is %s', name, new)
    db.commit()


# ---- the frame ----
class Reader:
    """The frame: drag its bar to move it, its bottom right corner to resize it. Inside, clicks go to the game."""
    BAR, EDGE, HOLE = 44, 3, '#010203'
    LOOK = 400   # ms between two looks at the screen

    def __init__(self, root, app, on_close):
        self.app, self.on_close = app, on_close
        self.top = t = tk.Toplevel(root)
        t.overrideredirect(True)
        t.protocol('WM_DELETE_WINDOW', self.close)
        t.attributes('-topmost', True, '-transparentcolor', self.HOLE)
        t.geometry(load_cfg().get('item_reader', '480x780+200+120'))
        self.c = tk.Canvas(t, bg=self.HOLE, highlightthickness=0)
        self.c.pack(fill='both', expand=True)
        for event, f in (('<ButtonPress-1>', self.press), ('<B1-Motion>', self.drag), ('<ButtonRelease-1>', lambda e: self.remember()),
                         ('<Configure>', lambda e: self.draw())):
            self.c.bind(event, f)
        self.before = self.done = self.box = self.result = None   # last picture; the one read; where its item window was; what came out
        self.busy, self.wait, self.said = False, 0, None
        self.say(EMPTY, DIM)
        self.job = t.after(self.LOOK, self.look)
        threading.Thread(target=self.catch_up, daemon=True).start()

    def close(self):
        self.top.after_cancel(self.job)
        self.remember()
        self.top.destroy()
        self.on_close()

    def catch_up(self):
        """Corrects misread names, and asks EQL Lookup about the windows read when it did not answer, or before the reader asked it."""
        try:
            if self.app.db:
                known = self.known()
                with self.app.lock:
                    fix_names(self.app.db, known)
                self.app.item_tab.stamp = None
            with self.app.lock:
                rows = self.app.db.execute('SELECT facts, t, name, rank, amp FROM item_reads').fetchall() if self.app.db else []
            for old, *key in rows:
                facts = json.loads(old)
                if facts.get('site'):   # None: the site had no such item then
                    continue
                if not ask_site(facts):
                    return
                with self.app.lock:   # t: not if it was read again meanwhile
                    self.app.db.execute('UPDATE item_reads SET facts=? WHERE t=? AND name=? AND rank=? AND amp=?', (json.dumps(facts), *key))
                    self.app.db.commit()
                self.app.item_tab.stamp = None   # draws the tab again
                time.sleep(.2)
            import spellread
            spellread.check_again(self.app.db, self.app.lock)
        except Exception:
            log.exception('Asking EQL Lookup about earlier items')

    def remember(self):
        cfg = load_cfg()
        cfg['item_reader'] = self.top.geometry()
        save_cfg(cfg)

    def say(self, text, color, more=''):
        self.text, self.color, self.more = text, color, more
        self.draw()

    def draw(self):
        c, w, h = self.c, self.c.winfo_width(), self.c.winfo_height()
        if w < 50:
            return
        c.delete('all')
        c.create_rectangle(0, 0, w, h, fill=self.HOLE, outline=self.color, width=self.EDGE * 2)
        c.create_rectangle(0, 0, w, self.BAR, fill=HEAD_BG, outline='')
        c.create_text(8, 13, anchor='w', text=self.text, fill=self.color, font=BOLD, width=0)
        c.create_text(8, 31, anchor='w', text=self.more or 'Item reader  ·  drag this bar to move, the corner to resize', fill=FG if self.more else DIM, font=FONT)
        c.create_rectangle(w - 96, 0, w, self.BAR, fill=HEAD_BG, outline='')
        c.create_text(w - 34, 13, anchor='e', text='Read again', fill=ACCENT, font=FONT, tags='again')
        c.create_text(w - 12, 13, text='✕', fill=FG, font=BOLD, tags='close')
        c.create_rectangle(w - 16, h - 16, w, h, fill=self.color, outline='')

    def press(self, e):
        w, h = self.c.winfo_width(), self.c.winfo_height()
        self.start = None
        if e.y < 24 and e.x > w - 24:
            return self.close()
        if e.y < 24 and e.x > w - 100:
            self.done, self.wait, self.said = None, 0, None
            self.say('Reading…', DIM)
            return
        t = self.top
        self.start = e.x_root, e.y_root, t.winfo_x(), t.winfo_y(), w, h, e.x > w - 18 and e.y > h - 18

    def drag(self, e):
        if self.start:
            x0, y0, x, y, w, h, corner = self.start
            dx, dy = e.x_root - x0, e.y_root - y0
            self.top.geometry(f'{max(260, w + dx)}x{max(200, h + dy)}' if corner else f'+{x + dx}+{y + dy}')

    # ---- looking ----
    def look(self):
        try:
            self._look()
        except Exception:
            log.exception('Item reader')
            self.say('Something went wrong: see App logs', RED)
            self.busy, self.wait = False, time.monotonic() + 5
        if self.top.winfo_exists():
            self.job = self.top.after(self.LOOK, self.look)

    def _look(self):
        if self.busy:
            if self.result:
                result, self.result, self.busy = self.result, None, False
                self.show(*result)
            return
        if time.monotonic() < self.wait:
            return
        self.top.attributes('-topmost', True)
        x, y, w, h = self.top.winfo_rootx(), self.top.winfo_rooty(), self.top.winfo_width(), self.top.winfo_height()
        e = self.EDGE
        im = grab(x + e, y + self.BAR, w - 2 * e, h - self.BAR - e)
        before, self.before = self.before, im
        where = self.box or (im.width // 4, im.height // 8, im.width * 3 // 4, im.height // 2)   # an item window covers the middle
        # standing still, and not what was read last. Where the item window was is what counts: the game moves around it
        if before is None or self.differs(before, im, where) > .02 or self.done and self.differs(self.done, im, where) < .001:
            return
        self.busy, self.done = True, im
        spells = tuple(self.app.icons.spells) if self.app.icons else ()
        threading.Thread(target=self.read, args=(im, spells, self.known()), daemon=True).start()

    @staticmethod
    def differs(a, b, box=None):
        """Part of the picture that changed clearly, 0 to 1."""
        if a.size != b.size:
            return 1
        d = ImageChops.difference(a.crop(box), b.crop(box)).convert('L') if box else ImageChops.difference(a, b).convert('L')
        return sum(d.histogram()[50:]) / max(1, d.width * d.height)

    def known(self):
        """{lower case name: name} of every item on EQL Lookup and in your own loot."""
        out = {}
        if self.app.db:
            with self.app.lock:
                out = {n.lower(): n for n in (split_plus(r[0])[0] for r in self.app.db.execute('SELECT DISTINCT item FROM loot'))}
        return out | {i['name'].lower(): i['name'] for i in lookup.data().items}

    def read(self, im, spells, known):
        """In a thread of its own; look() picks up the result."""
        try:
            found = recognize(im, FIND)
            for rows in map(lines, found):
                header(rows)   # says so if there are two windows
            box = window(found, *im.size)
            if not box:
                import spellread   # it takes its text recognition from here
                if at := spellread.find(found, *im.size):
                    facts = spellread.read(im, found, at, spellread.known())
                    if facts:
                        spellread.ask_site(facts)
                    self.result = facts, facts and (*at[:3], at[4]), ''
                    return
            facts = read_window(im.crop(box), known, spells) if box else None
            if facts and 'stats' in facts:
                ask_site(facts)
            self.result = facts, facts and (*box[:3], self.text_end(found, box)), ''
        except Unreadable as e:
            try:   # the last one only, so a bad read can be looked into
                im.save(os.path.join(applog.LOG_DIR, 'item-not-read.png'))
            except OSError:
                log.warning('Cannot keep the picture', exc_info=True)
            self.result = None, None, str(e)
        except Exception as e:
            log.exception('Text recognition failed')
            self.result = None, None, f'Text recognition failed: {e}'

    @staticmethod
    def text_end(found, box):
        """Bottom of the numbers of the item window: below it the game may move, and that is no new item."""
        where = block(found)
        return min(box[3], where[2] if where else box[1] + 120)

    def show(self, facts, box, problem):
        self.box = box and tuple(map(int, box))
        said = json.dumps([facts, problem])
        again, self.said = said == self.said and (facts or problem), said
        if again and self.text != EMPTY:   # still the same window: it is saved, or why not is on the bar
            self.wait = time.monotonic() + 2
            return
        if problem:
            log.info('Item not read: %s', problem)
            self.say('Not saved', RED, problem)
            self.wait = time.monotonic() + 2
        elif not facts:
            if self.text != 'Not saved' or self.more:
                self.say(EMPTY, DIM)
            self.wait = time.monotonic() + 2   # the game is moving in the frame: no need to try all the time
        elif not self.app.db:
            self.say('Not saved', RED, 'The database could not be opened: see App logs')
        elif 'effects' in facts and 'stats' not in facts:   # a spell
            import spellread
            with self.app.lock:
                spellread.save(self.app.db, facts)
            same, other = spellread.verdict(facts)
            log.info('Spell read: %s; %s', spellread.title(facts), other)
            self.say(f'Saved  ·  {spellread.title(facts)}', HEAL if same else ACCENT, other)
        else:
            with self.app.lock:
                save(self.app.db, facts)
            self.app.item_tab.stamp = None   # draws the tab again
            if 'lore' in facts:
                log.info('Lore read: %s', facts['name'])
                return self.say(f'Lore saved  ·  {facts["name"]}', HEAL, facts['lore'].replace('\n', ' '))
            name = facts['name'] + (f' +{facts["rank"]}' if facts['rank'] else '') + (' amplified' if facts['amp'] else '')
            same, other = itemtab.compare(facts)
            log.info('Item read: %s; %s', name, other)
            self.say(f'Saved  ·  {name}', HEAL if same else ACCENT, other)


if __name__ == '__main__':
    # words as Windows read them from three real item windows, mistakes included
    def words(text, step=16):
        """'x word word | x word' per line, numbers end in the column's right edge like in the game."""
        out = []
        for n, ln in enumerate(text.strip('\n').split('\n')):
            for part in filter(None, ln.split('|')):
                x, *ws = part.split()
                x = float(x)
                for w in ws:
                    out.append((x, n * step, 7 * len(w), 10, w))
                    x += 7 * len(w) + 4
        return out
    veil = '''
100 Enshrouded Veil
120 Description
60 Enshrouded Veil
10 19|60 Lore Equipped, Attunable
60 Class: ALL
60 Race: A1 1
60 Face
80 Place|120 TierO 0/1
10 Size:|80 SMALL|130 AC:|200 7
10 Weight|80 0.1|193 30
130 Mana:|193 30
130 End:|193 30
10 Intelligence:|80 2|130 Su Fire:|193 10
10 Wisdom:|80 2
30 Unmodified|130 Enshrouded Veil
10 Omamentation: empty
10 Focus Effect Summoning Efficiency Ill
10 Value: 83 platinum'''
    known = {'enshrouded veil': 'Enshrouded Veil', 'locustlure': 'Locustlure'}
    spells = ('summoning efficiency iii', 'burning affliction iii', 'walking sleep')
    f = understand([words(veil)] * 3, known, spells)
    assert f['stats'] == {'WEIGHT': ('0.1', 0), 'AC': ('7', 0), 'HP': ('30', 0), 'MANA': ('30', 0), 'END': ('30', 0), 'INT': ('2', 0), 'WIS': ('2', 0), 'SV FIRE': ('10', 0)}, f
    assert (f['name'], f['rank'], f['amp'], f['class'], f['race'], f['slots'], f['size']) == ('Enshrouded Veil', 0, False, 'ALL', 'ALL', 'FACE', 'SMALL'), f
    assert f['effects'] == {'Focus': 'Summoning Efficiency III'} and f['flags'] == 'Lore Equipped, Attunable', f
    lookup.sample()
    veil_item = lookup.data().names['enshrouded veil']
    at = lambda rank: itemtab.site_stats(lookup.item_page('Enshrouded Veil'), rank)
    end = at(0).get('END', 0)
    assert itemtab.compare(f) == (True, 'EQL Lookup not checked yet'), itemtab.compare(f)
    site = {k: float(v) for k, (v, _) in f['stats'].items()}
    assert itemtab.compare({**f, 'site': site}) == (True, 'Same as EQL Lookup')
    assert itemtab.compare({**f, 'site': {**site, 'END': 0, 'AC': 8}}) == (False, 'AC 7 (EQL Lookup 8), END 30 (EQL Lookup 0)')
    assert itemtab.compare({**f, 'site': None}) == (False, 'No stats on EQL Lookup')
    assert itemtab.compare({'name': '10 Dose Blood of the Wolf', 'rank': 0, 'amp': False, 'stats': {'WEIGHT': ('0.4', 0)}, 'site': {'CHARGES': 10}}) == (True, 'Same as EQL Lookup')   # the site's charges stand

    bag = '''
100 Backpack
120 Description
60 Backpack
60 Class: ALL
60 Race: ALL
10 Size:|60 LARGE
10 Weight|80 3.0
10 Weight Red:|80 0
10 Capacity.|80 8
10 Size Cap:|60 LARGE
30 Unmodified
10 Container: CLOSED.'''
    g = understand([words(bag), words(bag.replace('80 3.0', '92 3.0')), words(bag.replace('Cap:|60 LARGE', 'cap:|60 LAROE'))], {'backpack': 'Backpack'}, spells)
    assert g['stats'] == {'WEIGHT': ('3.0', 0), 'WEIGHT REDUCTION': ('0', 0), 'CAPACITY': ('8', 0)} and (g['size'], g['holds']) == ('LARGE', 'LARGE'), g
    assert itemtab.compare({**g, 'site': None})[1].startswith('Cannot be upgraded  ·  No stats on'), itemtab.compare(g)
    # from +1 on the window is right, and the sites' formula is not a mistake; a stat they lack is
    hoop = {**f, 'rank': 2, 'amp': False, 'stats': {'AC': ('10', 0), 'WEIGHT': ('0.1', 0), 'HP': ('38', 0), 'MANA': ('36', 0), 'INT': ('4', 0), 'WIS': ('4', 0), 'SV FIRE': ('12', 0), 'SV VOID': ('2', 0)}}
    hoop['site'] = at(2)
    del hoop['site']['END']   # as if the site lacked it
    assert itemtab.compare(hoop) == (True, 'From the game: AC 10 (EQL Lookup 9), HP 38 (EQL Lookup 36)'), itemtab.compare(hoop)
    assert itemtab.compare({**hoop, 'stats': {**hoop['stats'], 'END': ('36', 0)}})[0] is False
    assert itemtab.is_new(hoop) and itemtab.is_new({**hoop, 'name': 'Odd New Thing', 'site': None})
    assert not itemtab.is_new(f) and not itemtab.is_new({**f, 'site': site}) and itemtab.is_new({**f, 'site': {}})
    assert itemtab.compare({**hoop, 'stats': {**hoop['stats'], 'AC': ('6', 0)}})[1].startswith('AC 6 (EQL Lookup 9)  ·  From the game: HP 38')   # less than at +0
    read = [(2, 0, 5.0, hoop)]
    tiles, rows = itemtab.best_panel(veil_item, read, 2, False)
    assert {t[0]: t[1] for t in tiles if t[0] != 'END'} == {'AC': '10', 'WIS': '+4', 'INT': '+4', 'HP': '+38', 'MANA': '+36'}, tiles
    assert dict(rows)['Resists'] == 'Fire +12  ·  Void +2' and [r[0] for r in rows] == [r[0] for r in itemtab.listed(veil_item, 2)[1]], rows
    assert itemtab.best_panel(veil_item, read, 3, False) == itemtab.listed(veil_item, 3)   # not read at +3
    assert itemtab.numbers(veil_item, 2, False, read)['AC'] == 10

    girdle = {**hoop, 'exaltations': {'Focus': 'Bone-Clasped Girdle (Exaltation)', 'Click': 'Enshroudcd Vei1 (Exaltation)', 'Worn': 'Enshrouded Veil (Exaltation)'}}
    assert itemtab.added(girdle) == {'Focus': 'Bone-Clasped Girdle'} and itemtab.compare(girdle)[0] and itemtab.compare(girdle)[1].endswith('Added: Focus from Bone-Clasped Girdle')
    assert not itemtab.compare({**girdle, 'exaltations': {'Amplification': 'Bone-Clasped Girdle (Exaltation)'}})[0]
    kids = itemtab.sections(None, reads=[(2, 0, 5.0, {**girdle, 'effects': {'Focus': 'Burning Affliction III', 'Click': 'Shrink'}})])[0][1][0][5]
    assert [k[1] for k in kids if 'effect' in k[0]] == ['Burning Affliction III  ·  added, from Bone-Clasped Girdle', 'Shrink'], kids
    claw = {'name': 'Claw of the Savage Spirit', 'rank': 0, 'amp': False, 'stats': {'STA': ('15', 0), 'HP': ('125', 0), 'DAMAGE': ('13', 0)}}
    assert itemtab.site_name(claw).endswith('(Claw 2)') and itemtab.site_name(hoop) == hoop['name']

    def fails(*texts):
        try:
            return understand([words(t) for t in texts], known, spells) and 'saved'
        except Unreadable as e:
            return str(e)
    assert fails(veil, veil, veil.replace('AC:|200 7', 'AC:|200 1')) == 'saved'   # two of three
    assert fails(veil, veil.replace('200 7', '200 1'), veil.replace('200 7', '200 4')) == 'Not sure of AC: read as 1 or 4 or 7'
    assert fails(veil, veil.replace('130 AC:|200 7', '130 AC:'), veil.replace('130 AC:|200 7', '130 AC:')) == 'Not sure of AC: read as 7 only once'
    assert fails(veil, veil, veil.replace('10 Wisdom', '3 -7|10 Wisdom')) == 'saved'   # a speck in one read
    assert window([words(veil)], 400, 900) == (0, 0, 321, 900), window([words(veil)], 400, 900)
    assert grab(0, 0, 40, 30).size == (40, 30)
    assert fails(*[veil.replace('|80 2|130 Su', '|130 Su')] * 3) == 'Could not read the number of INT'
    assert fails(*[veil.replace('130 Mana:|', '')] * 3).startswith('Could not read what 30')
    assert fails(*[veil.replace('TierO', 'Tier3')] * 3).startswith('Not sure of the +')
    assert fails(*[veil.replace('120 Description', '10 Description|120 Description')] * 3).startswith('Two item windows')
    assert fails(*['10 Spell: Shield of Words\n10 PAL(60)\n10 Level: 60'] * 3) is None
    sword = '''
100 Locusdure +3
120 Description
60 Locusdure +3
60 Class: RNG ROG BST
60 Primary Secondary
80 Place|120 Tier3 018
10 Size:|60 MEDIUM|130 Accuracy.|200 +7.5%|260 Base Dmg:|350 10
10 Weight|80 1.0|260 Backstab Dmg:|357 9
10 Skill:|60 IH Piercing|260 Delay.|350 17
10 Strength:|80 31 +3
30 Unmodified
10 Amplification Exaltation: Locusdure (Exaltation)
10 Combat Effect Walking Sleep (Req Level 46)'''
    blade = f = understand([words(sword), words(sword), words(sword.replace('Locusdure +3', 'Locustlure +3'))], known, spells)
    assert (f['name'], f['rank'], f['skill'], f['class'], f['slots'], f['amp']) == ('Locustlure', 3, '1H Piercing', 'RNG ROG BST', 'PRIMARY SECONDARY', True), f
    assert f['stats']['DAMAGE'] == ('10', 0) and f['stats']['BACKSTAB DMG'] == ('9', 0) and f['stats']['STR'] == ('31', 3) and f['stats']['DELAY'] == ('17', 0), f
    assert f['effects'] == {'Combat': 'Walking Sleep (Req Level 46)'} and f['exaltations'] == {'Amplification': 'Locusdure (Exaltation)'}, f
    assert not blade['fixed'] and not itemtab.fixed([(3, 1, 5.0, blade)])
    line = '80 Place|120 TierO 0/1'
    told = lambda new: understand([words(veil.replace(line, new))] * 3, known, spells)
    assert line in veil and not told(line)['fixed'] and not told(line + '\n120 This item can be upgraded.')['fixed']
    assert told(line + '\n120 This item cannot be upgraded.')['fixed'] and told('')['fixed']
    f = told('10 Item Upgrade:|200 2\n10 Item Max Tier.|200 1')   # that Tier is not the item's own
    assert f['fixed'] and f['stats']['ITEM UPGRADE'] == ('2', 0) and f['stats']['ITEM MAX TIER'] == ('1', 0) and f['stats']['AC'] == ('7', 0), f
    assert itemtab.fixed([(0, 0, 5.0, f)]) and itemtab.compare({**f, 'site': None})[1].startswith('Cannot be upgraded  ·  No stats on')
    assert itemtab.sections(None, reads=[(0, 0, 5.0, f)])[0][1][0][0].startswith('Cannot be upgraded  ·')
    f = understand([words(veil.replace('Class: ALL', 'Class: None').replace('Race: A1 1', 'Race: None').replace('60 Face\n', ''))] * 3, known, spells)
    assert (f['class'], f['race'], f['slots']) == ('NONE', 'NONE', ''), f
    page = """
100 Enshrouded Veil +2
60 Description|175 Lore
40 A veil worn by a
40 lich.

40 It is cold.



90 zq 7"""
    f = understand([words(page), words(page.replace('worn', 'wom')), words(page)], known, spells)
    assert f == {'name': 'Enshrouded Veil', 'listed': True, 'lore': 'A veil worn by a\nlich.\n\nIt is cold.'}, f
    assert window([words(page)], 400, 900) == (47, 0, 252, 900), window([words(page)], 400, 900)
    assert fails(*[page.replace('40 lich.', '40 Class: ALL')] * 3) == 'Could not find the line with Size'
    assert name_of(['Incamadine Helm +5'] * 4, {'incarnadine helm': 'Incarnadine Helm'}) == ('Incarnadine Helm', 5, True)
    assert name_of(['Juggemauts Trinket'] * 4, {"juggernaut's trinket": "Juggernaut's Trinket"})[0] == "Juggernaut's Trinket"
    assert name_of(['Essence of DOI'] * 4, {'essence of dol': 'Essence of Dol'})[0] == 'Essence of Dol'
    a = Image.new('RGB', (300, 60))   # a line with a wide gap: 'ab      c'
    for x in (10, 20, 200):
        a.paste((255, 255, 255), (x, 20, x + 6, 30))
    a.paste((255, 255, 255), (1, 10, 3, 50))   # the border
    b, moved = squeeze(a, 5, 10, 295, 50)
    assert b.getpixel((2, 40)) == (12, 12, 12)
    (top, bottom, (ab, c)), = moved
    assert (top, bottom) == (20, 30) and c[0] == ab[1] + GAP and ab[0] + ab[2] == 10 and c[0] + c[2] == 200 and ab[3] and c[3], moved
    a.paste((255, 255, 255), (195, 25, 198, 26))
    minus = squeeze(a, 5, 10, 295, 50)[1]
    assert [p[4] for p in minus[0][2]] == [False, True] and put_back([([[(minus[0][2][0][0], 20, 16, 10, 'ab'), (minus[0][2][1][0] + 3, 20, 6, 10, '7')]] * 3, minus)])[0][1][4] == '-7'
    assert b.getpixel((c[0] + 2, 25)) == (255, 255, 255) and b.getpixel((202, 25)) == (12, 12, 12) and b.size == a.size
    read = [(5, 20, 40, 10, ANCHOR), (ab[0], 20, 16, 10, 'ab'), (c[0], 20, 6, 10, 'c'), (33, 45, 6, 10, 'below')]
    assert put_back([([read] * 3, moved)])[:1] == [[(10, 20, 16, 10, 'ab'), (200, 20, 6, 10, 'c'), (33, 45, 6, 10, 'below')]]
    try:
        assert not put_back([([read, read[:2], read[:2]], moved)])
    except Unreadable as e:
        assert str(e) == 'Part of a line was not read: what stands after ab', e
    assert block([words(veil)]) == (6, 125, 221), block([words(veil)])
    assert fails(*[veil.replace('|200 7', '|200 g')] * 3) == 'saved' and numbers(lines(words('10 AC:|200 -g')) and [lines(words('10 AC:|200 -g'))[0]])[0][0][3:] == ('AC', '-9', 0)
    odd = '\n10 Ratio:|180 1.25'
    assert agree([numbers(lines(words(t))) for t in (odd, odd, odd, '\n10 Ratio:|180 1|190 25')]) == {'RATIO': ('1.25', 0)}
    assert spell_name('Buming Affliction Ill', spells) == 'Burning Affliction III'
    assert name_of(['Odd New Thing +2'] * 4, known) == ('Odd New Thing', 2, False) and name_of(['Enshroudcd Vei1', 'Enshroudad Veil'], known)[0] == 'Enshrouded Veil'
    a = Image.new('RGB', (100, 100))
    b = a.copy()
    b.paste((255, 255, 255), (0, 0, 10, 10))
    assert Reader.differs(a, b) == .01 and Reader.differs(a, b, (50, 50, 90, 90)) == 0 and Reader.differs(a, a.resize((9, 9))) == 1
    import sqlite3
    db = sqlite3.connect(':memory:')
    from mobdb import SCHEMA
    db.executescript(SCHEMA)
    save(db, {'name': 'Locustlure', 'listed': True, 'lore': 'Buzz.'})
    assert itemtab.read_lore(db) == {'locustlure': ('Locustlure', 'Buzz.')}
    save(db, blade)
    save(db, blade)
    assert itemtab.read_items(db)['locustlure'][0][:2] == (3, 1)
    sold = lambda name: {**blade, 'name': name, 'rank': 0, 'amp': False, 'fixed': True}   # a vendor's window that says it cannot be upgraded
    said = lambda name: [r[3]['fixed'] for r in itemtab.read_items(db)[itemtab.item_key(name)]]
    save(db, sale := sold('Locustlure'))
    assert sale['fixed'] is False and said('Locustlure') == [False, False]   # read at +3 before
    save(db, sold('Odd Hat'))
    assert said('Odd Hat') == [True]
    save(db, {**sold('Odd Hat'), 'rank': 2, 'fixed': False})
    assert said('Odd Hat') == [False, False]   # the + came later
    save(db, {**sold('Odd Cap'), 'fixed': False})
    save(db, sold('Odd Cap'))
    assert said('Odd Cap') == [False]   # the same +0, which could be upgraded before
    db.execute("INSERT INTO loot (item) VALUES ('Odd Boot +4')")
    save(db, sold('Odd Boot'))
    assert said('Odd Boot') == [False]   # looted with a +
    db.execute('DELETE FROM item_reads')
    names = {n.lower(): n for n in ("Serpent's Tooth", 'Selo`s Drums of the March', 'Ragebringer', 'Locustlure')}
    for n, (name, rank) in enumerate((("Serpent's Tooth", 4), ('Serpents Tooth', 4), ('Selo•s Drums of the March', 5), ('Serpents Tooth', 0), ('Odd New Thing', 1), ('Locustlure', 3))):
        db.execute('INSERT INTO item_reads VALUES (?,?,0,?,?)', (name, rank, n, json.dumps({'name': name, 'site': None, 'n': n})))
    save(db, {'name': 'Raqebrinqer', 'listed': False, 'lore': 'Grr.'})
    fix_names(db, names)
    got = {(n, r): json.loads(f) for n, r, f in db.execute('SELECT name, rank, facts FROM item_reads')}
    assert got.keys() == {("Serpent's Tooth", 4), ("Serpent's Tooth", 0), ('Selo`s Drums of the March', 5), ('Odd New Thing', 1), ('Locustlure', 3)}, got
    assert got["Serpent's Tooth", 4] == {'name': "Serpent's Tooth", 'n': 1, 'listed': True} and got['Locustlure', 3]['n'] == 5   # the later one
    assert 'Ragebringer' in [n for n, _ in itemtab.read_lore(db).values()]
    print('ok')
