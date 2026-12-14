# EQ Log Parser

Desktop DPS meter and combat dashboard for **EverQuest Legends** logs, with an in-game overlay.

![Dashboard: current session with stat tiles, DPS per fight and per-skill breakdown](docs/dashboard.png)

<p>
  <img src="docs/overlay.png" width="360" alt="In-game overlay: damage bars, top hits, healing, defense, procs and XP">
  <img src="docs/defense.png" width="460" alt="Defense tab: hit, miss, dodge, parry, block, riposte and absorb rates">
</p>

*Player names in the screenshots are made up.*

## Features

- **Dashboard**: current fight or session, stat tiles (right-click to pick), DPS chart,
  sidebar of every session and fight in the log.
- **Players tab**: damage, DPS, hits, max, crit %, proc %, healing and damage taken per
  player/pet, drilling down to each skill and each target. Spell and melee icons come from
  the game files.
- **Defense tab**: hit / miss / dodge / parry / block / riposte / rune-absorb rates for
  attacks on your group and your group's attacks on mobs.
- **Loot tab**: items and coin looted in the session.
- **Overlay**: always-on-top meter over the game window (run EQ windowed or borderless).
  Damage or healing bars, then cards for top hit (mob / fight / session), healing,
  defense, procs (this fight) and XP. Right-click it for style, bars, height, opacity,
  click-through and which cards to show. Drag to move, corner to resize.
  **Customize overlay…** picks the sections, their order, a vertical or horizontal layout,
  and whether cards sit across in a row or down as a list.
- **Epic tracker**: a second overlay listing the Epic 1.0 quest items for the zone you are in,
  your classes first (read from `/who`), with a ✓ on items you have. "Have" comes from the
  game's inventory export (type `/outputfile inventory` in game) plus anything looted since.
  Right-click for all zones, only your classes, hiding collected items, or picking classes.
  Checklist from the [EQ Legends wiki](https://eqlwiki.com/Epic_1.0_Checklist_by_Zones).
- **Quests tab + quest tracker**: step-by-step walkthroughs of every class's Epic 1.0 and the
  Crusader's Tests, with progress saved per character. Click a step to check it off. The
  quest tracker overlay shows either the current and next step or the full walkthrough;
  for the Crusader's Tests you pick which test you're doing. With the game's exports
  (`/outputfile achievements` and `/outputfile faction` in game) each quest also shows its
  achievement (done quests turn green) and the faction standing it needs, checked against yours. Walkthroughs come from the
  [EQ Legends wiki](https://eqlwiki.com/Crusader%27s_Tests) quest pages;
  `tools/build_quests.py` rebuilds them.
- **Fights** hold several mobs: one ends 10 s after the last mob dies (30 s of quiet if
  nothing dies). **Sessions** end after 30 min idle or a new login.
- **Live**: follows the log while you play, updating every second.

## Install

1. Download `EQ Log Parser.exe` from the latest release (Windows; nothing else to install)
2. Double-click it

It opens the newest `eqlog_*.txt` in `D:\EverQuest Legends\Logs`. If your game is elsewhere it
asks for the log once and remembers the folder. Logging must be on in game (`/log on`).
Windows SmartScreen may warn on first run because the exe is unsigned: **More info → Run anyway**.

## Run from source

- Python 3.13: `py -3.13 -m pip install -r requirements.txt`
- `EQ Log Parser.bat`, or `py -3.13 app.py <path to eqlog_Name_server.txt>`
- Build the exe: `py -3.13 -m pip install pyinstaller`, then `build.bat` (output in `dist\`)

## Files

- Settings: `%USERPROFILE%\.eq-log-parser.json` (overlay layout, tiles; add
  `"log_level": "DEBUG"` for more detail)
- App log (**Logs** button): `%LOCALAPPDATA%\EQ Log Parser\logs\app.log` for the exe,
  `logs\app.log` from source. The status bar turns red when errors occur.

Self-test: `py -3.13 eqlog.py` (prints `ok`).
