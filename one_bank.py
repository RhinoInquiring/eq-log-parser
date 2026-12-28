"""Build EverQuest Legends bank windows that show the slots of every bank bag in one big window.

Put this file in the EverQuest Legends folder, the one that holds uifiles, and run it there.

The grid fits the bags the character really has. The game's UI files hold no logic, so a program has to
refit it: leave `py one_bank.py --watch` running and make this in-game hotkey (a social):
    /outputfile inventory
    /pause 40
    /loadskin onebank 1
Every bag starts at the first column. Drag the window's edges to reshape it: each bag's slots reflow, and all bags
scroll together beside the fixed left panel.
Press the hotkey at first use and after adding, removing or swapping a bank bag, or on another character.

Each run writes the separate skin uifiles/onebank, plus any stock skin it is installed in, in that skin's own style.
`--install default_modern` puts that file into the stock skin and keeps the original beside it as
EQUI_BankWnd.xml.stock; `--remove default_modern` puts the original back. With --watch, installed skins refit too.
The game launcher puts the originals of default and default_modern back when it starts: run this again after it.
`--size 40` or `--size 30` sets the slot size of uifiles/onebank and the skins it is installed in; `--size auto` picks it
from the game's resolution, as the first run does. Later runs keep it.
`--bags joined` runs the slots of all bags together without gaps, `--bags rows` starts every bag on its own row (the
default); later runs keep that too.
`--pack` builds the six release zips in dist/: one per stock skin and slot size, for a full bank (16 bags of 50 slots).
"""
import argparse
import math
import re
import shutil
import time
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

BAG = 40            # bag slots in the left panel, native icon size
SKINS = ['default', 'default_light', 'default_modern']
FILE = 'EQUI_BankWnd.xml'
SIZES = [30, 40]    # grid slots: 40 is the native icon size, 30 fits a full bank in a narrower window (VertUI uses it)
GAP = 2             # between slots, as in the bag window
JOINED = '<!-- bags joined -->'  # marks a built file, so that a refit keeps the layout
BAG_GAP = {30: 8, 40: 4}  # between bags; 40 pixel slots leave less room under MAX_H
LEFT, TOP = 90, 0   # grid starts right of the bank panel
SCROLL = 20         # room for the scrollbar, so it never costs a column at the starting size
MIN_COLS = 4
MIN_H = 672         # shortest grid area: keeps every button of the left panel in view
# ponytail: found by eye on a 1440 high screen: a grid of 33 rows or 1404 pixels is fine, from 35 rows (1470 pixels) on
# slots land out of line. Unknown whether rows or height count, or the screen's height, so both are kept; lower them if
# a smaller screen shows the same.
MAX_ROWS, MAX_H = 33, 1404
TESTED_H = 1440     # the screen both limits were found on; MAX_H shrinks with a lower screen
START_H = 900       # tallest grid area at first, so that the window fits a 1080 high screen
PAD_X, PAD_Y = 16, 26  # window frame, as in the stock window (262x234 around 246x208)


def panel():
    """{stock piece: (x, y, width, height)}: bags two wide, currency under them, buttons under that."""
    at = {f'BW_BankSlot{i}': (2 + i % 2 * 42, i // 2 * 42, BAG, BAG) for i in range(16)}
    y = 8 * 42 + 4
    rows = [(f'BW_Money{i}', 24, 0) for i in range(4)] + [
        ('BW_AltStorageButton', 20, 6), ('BW_DragonHoard', 34, 2), ('BW_TradeskillDepot', 34, 2),
        ('BW_FindItemButton', 22, 2), ('BW_ChangeButton', 20, 2), ('BW_AutoButton', 28, 2), ('BW_DoneButton', 34, 2)]
    for name, height, gap in rows:
        y += gap
        at[name] = (2, y, 82, height)
        y += height
    return at


PANEL = panel()
PANEL_H = max(y + h for _, y, _, h in PANEL.values())
assert PANEL_H <= MIN_H, 'left panel taller than the smallest window'


def restack(stock):
    stock = re.sub(r'<!--.*?-->', '', stock, flags=re.S)  # the stock file keeps old positions in comments
    for name, (x, y, w, h) in PANEL.items():
        head, rest = stock.split(f' item="{name}">', 1)
        body, tail = rest.split('</Size>', 1)
        for tag, value in (('X', x), ('Y', y), ('CX', w), ('CY', h)):
            body, n = re.subn(rf'<{tag}>-?\d+</{tag}>', f'<{tag}>{value}</{tag}>', body, count=1)
            assert n == 1, f'{name} has no {tag}'
        stock = f'{head} item="{name}">{body}</Size>{tail}'
    return stock


def bank_cells(text, stock):
    """EQType of every usable bank slot, in order: each slot of a bag, or the bank spot itself if it has no bag.

    The export lists 24 bank spots; empty ones count only if the stock bank window shows them (16 today).
    """
    shown = {int(n) for n in re.findall(r'<EQType>inventory/Bank (\d+)</EQType>', stock)}
    cells = []
    for m in re.finditer(r'^Bank(\d+)\t[^\t\n]*\t(\d+)\t\d+\t(\d+)\s*$', text, re.M):
        spot, item, size = int(m[1]) - 1, int(m[2]), int(m[3])
        # a loose item has a slot count too (augments), but only a bag lists slots 1..N
        if size and len(re.findall(rf'^Bank{m[1]}-Slot\d+\t', text, re.M)) == size:
            cells += [f'inventory/Bank {spot}/{slot}' for slot in range(size)]
        elif item or spot in shown:
            cells.append(f'inventory/Bank {spot}')
    return cells


def by_bag(cells):
    """Cells in blocks: one per bag, and one for each run of spots without a bag."""
    blocks, last = [], None
    for cell in cells:
        bag = cell.split('/')[1] if cell.count('/') == 2 else 'loose'
        if bag != last:
            blocks.append([])
        blocks[-1].append(cell)
        last = bag
    return blocks


def bag_gap(size, screen):
    return 1 if screen and screen[1] < TESTED_H else BAG_GAP[size]  # a lower screen has no height to spare


def rows_height(blocks, cols, size, screen=None):
    rows = sum(-(-len(block) // cols) for block in blocks)
    return rows, rows * (size + GAP) + (len(blocks) - 1) * bag_gap(size, screen)


def screen_of(game):
    """(width, height) the game runs at, from eqclient.ini; 1920x1080 if it does not say."""
    try:
        text = (game / 'eqclient.ini').read_text('utf-8', 'replace')
    except OSError:
        text = ''
    ini = {k: int(v) for k, v in re.findall(r'^(Width|Height|WindowedWidth|WindowedHeight|Fullscreen|Maximized)=(\d+)\s*$', text, re.M)}
    kind = '' if ini.get('Fullscreen', 1) or ini.get('Maximized') else 'Windowed'
    return ini.get(f'{kind}Width') or 1920, ini.get(f'{kind}Height') or 1080


def auto_size(screen):
    return 40 if screen[1] >= TESTED_H else 30


def fewest_cols(blocks, size, screen=None):
    """Columns of the narrowest window, never more than the screen has room for. No screen: the one it was tested on."""
    max_h, most = MAX_H, max(map(len, blocks))
    if screen:
        max_h = min(MAX_H, MAX_H * screen[1] // TESTED_H)
        most = min(most, max(MIN_COLS, (screen[0] - LEFT - SCROLL - PAD_X) // (size + GAP)))
    for cols in range(MIN_COLS, most):
        rows, height = rows_height(blocks, cols, size, screen)
        if rows <= MAX_ROWS and height <= max_h:
            return cols
    return max(MIN_COLS, most)


def build(stock, cells, size, cols=None, joined=False, screen=None):
    step = size + GAP
    blocks = [cells] if joined else by_bag(cells)
    least = fewest_cols(blocks, size, screen)
    cols = max(least, cols or 0)
    slots = []
    for i, eqtype in enumerate(cells):
        name = f'OB_{i}'
        slots.append(f'''	<InvSlot item="{name}">
		<ScreenID>{name}</ScreenID>
		<RelativePosition>true</RelativePosition>
		<Size>
			<CX>{size}</CX>
			<CY>{size}</CY>
		</Size>
		<Background>A_RecessedBox</Background>
		<EQType>{eqtype}</EQType>
	</InvSlot>
''')
    # Same recipe as the minion list in the stock EQUI_OverseerWnd: a scrolling column that stretches with the window, and
    # in it one grid per bag that stretches sideways only, its height following its slots (also how bags reflow).
    # Seen working in game. Keep the DrawTemplate: without one a scrolling box shows nothing. Do not let the window
    # itself scroll the grids: that left some slots out of line after a resize. The scrollbar is always on (no
    # AutoVScroll) so that it never changes the width by coming and going. ours() looks for the name OB_Grid.
    grid, first = '', 0
    for n, block in enumerate(blocks):
        pieces = ''.join(f'\t\t<Pieces>OB_{i}</Pieces>\n' for i in range(first, first + len(block)))
        first += len(block)
        grid += f'''	<TileLayoutBox item="OB_Bag{n}">
		<ScreenID>OB_Bag{n}</ScreenID>
		<DrawTemplate>WDT_RoundedNoTitle</DrawTemplate>
		<RelativePosition>true</RelativePosition>
		<Size>
			<CX>{cols * step}</CX>
			<CY>{-(-len(block) // cols) * step}</CY>
		</Size>
		<AutoStretchHorizontal>true</AutoStretchHorizontal>
		<RightAnchorToLeft>false</RightAnchorToLeft>
		<Style_Transparent>true</Style_Transparent>
		<Spacing>{GAP}</Spacing>
		<SecondarySpacing>{GAP}</SecondarySpacing>
		<HorizontalFirst>true</HorizontalFirst>
		<AnchorToTop>true</AnchorToTop>
		<AnchorToLeft>true</AnchorToLeft>
		<FirstPieceTemplate>false</FirstPieceTemplate>
		<SnapToChildren>true</SnapToChildren>
{pieces}	</TileLayoutBox>
'''
    bags = ''.join(f'\t\t<Pieces>TileLayoutBox:OB_Bag{n}</Pieces>\n' for n in range(len(blocks)))
    grid += f'''	<VerticalLayoutBox item="OB_Grid">
		<ScreenID>OB_Grid</ScreenID>
		<DrawTemplate>WDT_Inner</DrawTemplate>
		<RelativePosition>true</RelativePosition>
		<AutoStretch>true</AutoStretch>
		<LeftAnchorOffset>{LEFT}</LeftAnchorOffset>
		<TopAnchorOffset>{TOP}</TopAnchorOffset>
		<BottomAnchorToTop>false</BottomAnchorToTop>
		<RightAnchorToLeft>false</RightAnchorToLeft>
		<Style_VScroll>true</Style_VScroll>
		<Style_Transparent>true</Style_Transparent>
		<Style_Dividers>false</Style_Dividers>
		<ResizeLast>false</ResizeLast>
		<Spacing>{bag_gap(size, screen)}</Spacing>
{bags}	</VerticalLayoutBox>
'''
    start_h = min(START_H, screen[1] - 150) if screen else START_H
    head, window = restack(stock).split('\t<Screen item="BankWnd">', 1)
    width, height = LEFT + cols * step + SCROLL + PAD_X, max(MIN_H, min(start_h, rows_height(blocks, cols, size, screen)[1])) + PAD_Y
    window, n = re.subn(r'<CX>\d+</CX>(\s*)<CY>\d+</CY>',
                        rf'<CX>{width}</CX>\g<1><CY>{height}</CY>', window, count=1)
    window, sizable = re.subn('<Style_Sizable>false</Style_Sizable>', f'''<Style_Sizable>true</Style_Sizable>
		<MinHSize>{LEFT + least * step + SCROLL + PAD_X}</MinHSize>
		<MinVSize>{MIN_H + PAD_Y}</MinVSize>''', window)
    assert sizable == 1, 'stock bank window has no Style_Sizable line'
    assert n == 1, 'stock bank window has no size'
    body, end = window.rsplit('\t</Screen>', 1)
    return head + (f'\t{JOINED}\n' if joined else '') + ''.join(slots) + grid + '\t<Screen item="BankWnd">' + body + '\t\t<Pieces>VerticalLayoutBox:OB_Grid</Pieces>\n\t</Screen>' + end


def check(xml, cells):
    root = ET.fromstring(xml)
    items = [e.get('item') for e in root if e.get('item')]
    assert len(items) == len(set(items)), 'duplicate item names'
    screen = root.find("Screen[@item='BankWnd']")
    pieces = [p.text.split(':')[-1] for p in screen.findall('Pieces')]
    bags = [root.find(f"TileLayoutBox[@item='{p.text.split(':')[-1]}']") for p in root.findall("VerticalLayoutBox[@item='OB_Grid']/Pieces")]
    tiles = [p.text for bag in bags for p in bag.findall('Pieces')]
    for names in (pieces, tiles):
        assert len(names) == len(set(names)) and set(names) <= set(items), 'bad Pieces list'
    eqtypes = {e.get('item'): e.findtext('EQType') for e in root.findall('InvSlot')}
    joined = JOINED in xml
    assert 'OB_Grid' in pieces and len(bags) == (1 if joined else len(by_bag(cells)))
    for bag in bags:  # one bag per block
        assert joined or len(by_bag([eqtypes[p.text] for p in bag.findall('Pieces')])) == 1, 'bags mixed'
    assert [eqtypes[n] for n in tiles] == cells and len(set(cells)) == len(cells)
    for e in root:
        assert e.findtext('Style_VScroll') != 'true' or e.findtext('DrawTemplate'), f'{e.get("item")} would be blank'
    size = int(screen.findtext('Size/CX')), int(screen.findtext('Size/CY'))
    taken = {}
    for e in root:
        if e.get('item') not in pieces:
            continue
        x, y, w, h = (int(e.findtext(k) or 0) for k in ('Location/X', 'Location/Y', 'Size/CX', 'Size/CY'))
        if w and h:  # the stock window hides pieces by giving them no size
            assert 0 <= x and 0 <= y and x + w <= LEFT and y + h <= size[1] - PAD_Y, f'{e.get("item")} outside'
            for px in ((i, j) for i in range(x, x + w, 2) for j in range(y, y + h, 2)):
                assert taken.setdefault(px, e.get('item')) == e.get('item'), f'{e.get("item")} overlaps {taken[px]}'
    return size


def newest(game):
    return max(game.glob('*-Inventory.txt'), key=lambda p: p.stat().st_mtime, default=None)


def ours(path):
    return path.is_file() and 'item="OB_Grid"' in path.read_text('ascii', 'replace')


def size_of(path):
    """Slot size of an already built bank window, so that a refit keeps it. None if there is none."""
    m = re.search(r'item="OB_0">.*?<CX>(\d+)</CX>', path.read_text('ascii'), re.S) if path and ours(path) else None
    return int(m[1]) if m else None


def used(uifiles, skin):
    """Is it installed in this skin? Also when the game launcher has undone it: remove() leaves no .stock file behind."""
    return ours(uifiles / skin / FILE) or (uifiles / skin / f'{FILE}.stock').is_file()


def current(uifiles, skin):
    """The built window whose size and layout a refit keeps: the skin's own, else onebank's, which is always up to date."""
    return next((p for p in (uifiles / skin / FILE, uifiles / 'onebank' / FILE) if ours(p)), None)


def stock_bank(uifiles, skin):
    """The skin's original bank window. A skin without one (default_light) shows default's, in its own textures."""
    for folder in (uifiles / skin, uifiles / 'default'):
        for path in (folder / FILE, folder / f'{FILE}.stock'):
            if path.is_file() and not ours(path):
                return path.read_text('ascii')
    raise ValueError(f'no original {FILE} found for {skin}')


def install(uifiles, skin):
    """Keep the skin's original bank window, so that make() may replace it."""
    path = uifiles / skin / FILE
    if path.is_file() and not ours(path):  # also after a game update has put a new original there
        shutil.copy2(path, f'{path}.stock')


def remove(uifiles, skin):
    path = uifiles / skin / FILE
    kept = path.with_name(f'{FILE}.stock')
    if not ours(path):
        if path.is_file():
            kept.unlink(missing_ok=True)  # only a copy of the original by now, and used() goes by it
        elif kept.is_file():
            kept.replace(path)
        print(f'{skin}: already has its original bank window')
        return
    if kept.is_file():
        kept.replace(path)
    elif skin == 'default_light':  # never had one
        path.unlink()
    else:
        raise ValueError(f'{skin}: {kept.name} is missing, so nothing was changed; the game launcher can repair the file')
    print(f'{skin}: original bank window is back')


def make(game, inv, cols, size=None, installed=(), bags=None):
    uifiles, text = game / 'uifiles', inv.read_text('utf-8', 'replace')
    live = ['onebank'] + [skin for skin in SKINS if skin in installed or used(uifiles, skin)]
    screen = screen_of(game)
    auto = auto_size(screen)
    jobs = [(skin, uifiles / skin, auto if size == 'auto' else size or size_of(current(uifiles, skin)) or auto) for skin in live]
    built = []
    for skin, folder, px in jobs:  # build and check all before writing any
        stock = stock_bank(uifiles, skin)
        cells = bank_cells(text, stock)
        if not cells:
            raise ValueError(f'no bank slots listed in {inv.name}')
        now = current(uifiles, skin)
        joined = bags == 'joined' if bags else bool(now) and JOINED in now.read_text('ascii')
        xml = build(stock, cells, px, cols, joined, screen)
        built.append((skin, folder, xml, check(xml, cells)))
    for skin, folder, xml, _ in built:
        if folder == uifiles / skin and skin in SKINS:
            install(uifiles, skin)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / FILE).write_text(xml, 'ascii')
    print(f'{inv.name}: {len(cells)} slots ({sum('/' not in c[10:] for c in cells)} without a bag)')
    for (skin, folder, px), (_, _, xml, (width, height)) in zip(jobs, built):
        least = ET.fromstring(xml).findtext("Screen[@item='BankWnd']/MinHSize")
        print(f'  {folder}: {px} pixel slots, {"bags joined" if JOINED in xml else "a row per bag"}, window {width}x{height}, at least {least} wide', flush=True)


def pack(uifiles, dist):
    """Fixed files for any bank: 16 spots with 50 slots each, the most there can be. The game draws only the slots a bag really has."""
    cells = [f'inventory/Bank {spot}/{slot}' for spot in range(16) for slot in range(50)]
    dist.mkdir(exist_ok=True)
    for skin in SKINS:
        for px in SIZES:
            xml = build(stock_bank(uifiles, skin), cells, px)
            check(xml, cells)
            path = dist / f'{skin}-{px}px.zip'
            with zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED) as z:
                z.writestr(f'{skin}/{FILE}', xml.replace('\n', '\r\n'))
            print(path)


def watch(game, cols):
    """Rebuild each time the game finishes writing an inventory file (two equal looks in a row = finished)."""
    print('Watching for /outputfile inventory. Ctrl+C stops.', flush=True)
    built = last = None
    while True:
        inv = newest(game)
        now = inv and (inv, inv.stat().st_mtime_ns, inv.stat().st_size)
        if now and now == last and now != built:
            built = now
            try:
                make(game, inv, cols)
            except (ValueError, OSError, AssertionError) as e:
                print(f'Not rebuilt, the previous bank window stays: {e}', flush=True)
        last = now
        time.sleep(0.5)


def main():
    here = [Path(__file__).resolve().parent, Path.cwd()]
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--game', type=Path, default=next((p for p in here if (p / 'uifiles').is_dir()), None),
                    help='game folder, if this script is not in it')
    ap.add_argument('--watch', action='store_true', help='keep running, rebuild on every /outputfile inventory')
    ap.add_argument('--install', nargs='+', choices=SKINS, default=[], metavar='SKIN', help=f'put it into: {", ".join(SKINS)}')
    ap.add_argument('--remove', nargs='+', choices=SKINS, default=[], metavar='SKIN', help='put the original bank window back')
    ap.add_argument('--pack', action='store_true', help='build the release zips in dist/')
    ap.add_argument('--size', choices=['auto', *map(str, SIZES)], help='slot size in pixels (default: keep the current one, at first auto: by the resolution)')
    ap.add_argument('--bags', choices=['rows', 'joined'], help='every bag on its own row, or all slots together (default: keep the current one, at first rows)')
    ap.add_argument('--cols', type=int, help='starting grid columns (default: picked from the slot count)')
    a = ap.parse_args()
    if not a.game or not (a.game / 'uifiles').is_dir():
        ap.error('no uifiles folder here: put one_bank.py in the EverQuest Legends folder, or pass --game')
    if a.pack:
        pack(a.game / 'uifiles', Path(__file__).resolve().parent / 'dist')
        return
    if a.remove:
        try:
            for skin in a.remove:
                remove(a.game / 'uifiles', skin)
        except ValueError as e:
            ap.error(str(e))
        return
    inv = newest(a.game)
    if not inv and a.watch and not a.install:
        pass  # the watcher waits for the first file
    elif not inv:
        ap.error('no *-Inventory.txt found: type /outputfile inventory in game first')
    else:
        try:
            make(a.game, inv, a.cols, int(a.size) if a.size in ('30', '40') else a.size, a.install, a.bags)
        except ValueError as e:
            ap.error(str(e))
        live = a.install or [skin for skin in SKINS if used(a.game / 'uifiles', skin)] or ['onebank']
        print('In game: ' + ' or '.join(f'/loadskin {skin} 1' for skin in live))
    if a.watch:
        try:
            watch(a.game, a.cols)
        except KeyboardInterrupt:
            pass


if __name__ == '__main__':
    # self-check: a 2-slot bag, a loose augmentable sword, an empty shown spot, an empty hidden spot, a hidden spot in use
    demo = 'Bank1\tBag\t5\t1\t2\nBank1-Slot1\tX\t9\t1\t11\nBank1-Slot2\tEmpty\t0\t0\t0\n' \
           'Bank2\tSword\t7\t1\t11\nBank2-Slot2\tEmpty\t0\t0\t0\nBank3\tEmpty\t0\t0\t0\n' \
           'Bank4\tEmpty\t0\t0\t0\nBank5\tSword\t7\t1\t11\n'
    shown = ''.join(f'<EQType>inventory/Bank {n}</EQType>' for n in range(3))
    assert bank_cells(demo, shown) == [f'inventory/Bank {n}' for n in ('0/0', '0/1', '1', '2', '4')]
    main()
