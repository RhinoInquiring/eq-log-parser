"""The help pages (docs/, served by GitHub Pages) and the app's links to them. Run: checks that no link between them is broken."""
import webbrowser

HELP = 'https://rhinoinquiring.github.io/eq-log-parser/'
TABS = {   # the tab on screen -> its page
    'Overview': 'combat.html#overview', 'Players': 'combat.html#players', 'Loot': 'combat.html#loot', 'Defense': 'combat.html#defense',
    'Player review': 'combat.html#review', 'NPC': 'database.html#npc', 'Quests': 'database.html#quests', 'My items': 'database.html#items',
    'Spells read': 'database.html#spells', 'Factions': 'player.html#factions', 'AAs': 'player.html#aas', 'Raids': 'player.html#raids'}


def open_help(page=''):
    """page: such as 'overlays.html#dps'; nothing for the first one."""
    webbrowser.open(HELP + page)


def check(docs, sources):
    """What is wrong with the links of the pages and of the app to them."""
    import re
    pages = {p.name: p.read_text(encoding='utf-8') for p in docs.glob('*.html')}
    ids = {name: re.findall(r'\bid="([^"]+)"', text) for name, text in pages.items()}
    wrong = [f'{name}: id {i} twice' for name, got in ids.items() for i in set(got) if got.count(i) > 1]

    def look(where, link):
        name, _, at = link.partition('#')
        name = 'index.html' if name == './' else name
        if name.endswith('.html'):
            ok = name in pages and (not at or at in ids[name])
        else:
            ok = not at and (docs / name).is_file()
        if not ok:
            wrong.append(f'{where}: {link}')

    menus = set()
    for name, text in pages.items():
        for link in re.findall(r'(?:href|src)="([^"]+)"', text):
            if not link.startswith('https://'):
                look(name, name + link if link[0] == '#' else link)
        menus.add(re.sub(r' aria-current="page"', '', re.search(r'<nav.*?</nav>', text, re.S)[0]))
        if (got := re.findall(r'<a href="([^"]+)" aria-current="page"', text)) != ['./' if name == 'index.html' else name]:
            wrong.append(f'{name}: its own place in the menu is {got}')
    if len(menus) != 1:
        wrong.append('the menu is not the same on every page')
    for p in sources:
        for link in re.findall(r"'(\w+\.html(?:#\w+)?)'", p.read_text(encoding='utf-8')):
            look(p.name, link)
    return wrong


if __name__ == '__main__':
    from pathlib import Path
    here = Path(__file__).parent
    wrong = check(here / 'docs', [p for p in here.glob('*.py')])
    assert not wrong, '\n'.join(wrong)
    print('ok')
