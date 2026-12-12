# EQ Log Parser

Desktop DPS meter and combat dashboard for **EverQuest Legends** logs, with an in-game overlay.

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
- **Fights** hold several mobs: one ends 10 s after the last mob dies (30 s of quiet if
  nothing dies). **Sessions** end after 30 min idle or a new login.
- **Live**: follows the log while you play, updating every second.

## Requirements

- Windows, Python 3.13 (`py -3.13`)
- Pillow (for icons): `py -3.13 -m pip install -r requirements.txt`

## Run

Double-click `EQ Log Parser.bat`. It opens the newest `eqlog_*.txt` in
`D:\EverQuest Legends\Logs` (change `LOG_DIR` at the top of `app.py` for another install),
or use **Open log…**. Logging must be on in game (`/log on`).

Command line: `py -3.13 app.py <path to eqlog_Name_server.txt>`

## Files

- Settings: `%USERPROFILE%\.eq-log-parser.json` (overlay layout, tiles; add
  `"log_level": "DEBUG"` for more detail)
- App log: `logs\app.log` (**Logs** button). The status bar turns red when errors occur.

Self-test: `py -3.13 eqlog.py` (prints `ok`).
