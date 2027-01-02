# EQ Log Parser

Desktop DPS meter and combat dashboard for **EverQuest Legends** logs, with an in-game overlay.

![Dashboard: current session with stat tiles, DPS per fight and per-skill breakdown](docs/dashboard.png)

<p>
  <img src="docs/overlay.png" width="360" alt="In-game overlay: damage bars, top hits, healing, defense, procs and XP">
  <img src="docs/defense.png" width="460" alt="Defense tab: hit, miss, dodge, parry, block, riposte and absorb rates">
</p>

*Player names in the screenshots are made up.*

**[Help pages](https://rhinoinquiring.github.io/eq-log-parser/)**: every tab and overlay, how to use it, and [what data is collected](https://rhinoinquiring.github.io/eq-log-parser/data.html). The **Help** button in the app opens the page of the tab you are on.

## Features

- **Dashboard**: current fight, current session or all sessions, stat tiles (right-click to
  pick), sidebar of every session and fight in the log, and a breadcrumb back up from a fight
  to its zone visit, session and all sessions.
  - **Zone visits**: each session's fights are grouped by the zone they happened in. Every
    zone-in starts a new visit, so leaving and coming back later shows as two rows; dying and
    zoning back into the same zone stays one visit.
  - **Zones**: every zone with all its visits added up, most time first, instances (Group,
    Solo, Awakened, Adaptive, Refined...) listed under their base zone. Its chart shows DPS
    per zone, and a zone's chart shows DPS per visit; click a bar to open it. The **Overview** tab charts it, and every chart drills down
  (hover any bar for its numbers):
  - **Timeline**: your DPS stacked under the rest of the group's, over the fight in 5 s steps,
    per fight in a session or per session overall. Click a bar to open that fight or session.
  - **Damage by player**: click a player to focus the next two charts on them.
  - **Top abilities** of the focused player: click one to open it in the Players table.
  - **Damage taken** by the focused player, per mob: click a mob to open Player review on it.
- Damage shields count, both yours and the mobs', as **Damage shield (frost)**, **(thorns)** and so on.
- **Players tab**: damage, DPS, hits, max, crit %, proc %, healing and damage taken per
  player, pets under their owner where the log tells whose they are, drilling down to each skill and each target. Spell and melee icons come from
  the game files.
- **Defense tab**: hit / miss / dodge / parry / block / riposte / rune-absorb rates for
  attacks on your group and your group's attacks on mobs.
- **Loot tab**: items and coin looted in the session.
- **Player review tab**: one player's damage, DPS, share, top hit, melee hit %, damage taken,
  avoidance and healing for whatever the sidebar selects (a fight, a session or all sessions).
  Pick a mob to see only what happened between that player and that mob. Four tabs:
  **Damage done** (skills → targets), **Damage taken & defense** (melee outcomes both ways,
  then damage taken from each mob by attack, with how often its swings were avoided) and
  **Healing** (done: spell → target; received: healer → spell). The game credits your
  lifetaps to the mob they hit, so those mobs show up as healers, labelled as such.
  **Stance & invocation** compares your DPS, damage taken per second and avoidance per stance →
  invocation, from the game's `You assume a … stance` / `You begin reciting the … invocation`
  lines. Your current stance and invocation are in the status bar and in each fight's summary.
  It also counts procs per melee hit: **Spellblade %** = hits of a spell you nuke with that no cast
  of yours led to (a cast lands 0-3 s after `You begin casting`), and only for spells that stop
  proccing when Spellblade is off; **weapon procs %** = every other spell proc. Compare stances
  with the same gem-1 spell. The log never names gem 1, so it is read from the Spellblade procs
  (the spell that procs without a cast) and carried forward to later fights in the session; the
  table splits Spellblade by it (`Spellblade · Drain Spirit X`), and the status bar and each
  fight's summary show it. Open a stance → invocation row for every spell that hit with no cast
  of yours (Spirit Tap, Puma Maw, Vampiric Embrace...) and its procs per 100 melee hits. The
  magic half of a melee ability (Reave's Reaving Strike, Smite's Smiting Strike) is not a proc:
  it lands with almost every hit of that skill, so it is left out.
- **Overlay**: always-on-top meter over the game window (run EQ windowed or borderless).
  Damage or healing bars, your damage by skill, then cards for top hit (mob / fight / session), healing,
  defense, procs (this fight) and XP. Right-click it for style, bars, height, opacity,
  click-through and which cards to show. Drag to move, corner to resize.
  **Overlays → Customize DPS meter…** picks the sections, their order, a vertical or horizontal layout,
  and whether cards sit across in a row or down as a list.
- **Overheal**: Player review → Healing shows how much of each heal went over full health. Right-click the dashboard tiles to add
  "Your overheal". Lifetaps count too, so it is not all wasted mana.
- **Mob resists**: Database > NPC tab, under a mob's drops: how often it resisted each of your spells and their damage type. The log has no line
  for a slow or debuff that lands, so those show only how often they were resisted. Spells nothing ever resisted are left out.
- **Player > AAs tab**: unspent points, AAs per hour for every session, and what you bought. Type `/alternateadv list` in game once
  to also see every ability with its text, the ones that have a next rank and what it costs. The game prints no rank numbers, and lists
  a maxed ability just like one you never bought, so a rank shows only when you bought it with the log on. At the level cap the
  log has no XP %, so the XP / hour tile and the overlay's experience card show AAs instead.
- **Player > Raids tab**: every raid boss by zone, the difficulties you killed it at this week, your kills and the last one. The list comes
  from `/outputfile achievements` (type it in game once), the kills from your log. "Not killed this week" leaves out what you
  killed at any difficulty. Only instances count for the week. Venril Sathir leaves instead of
  dying, which counts as a kill; the Drolvarg Looters count when the Scoundrel falls, as that is when their chest appears. The log does not say when raid lockouts reset: Tuesday 8:00 AM
  Pacific is what players report, not confirmed. **Change reset…** sets another day and hour, in your own time.
- **Player > Factions tab**: your standing with every faction, kept current: the game's export (type `/outputfile faction` in
  game once) plus every change in your log since. Shows what this session gained or lost, per hour, and how far the next
  level is. The quests' faction checks use the same live numbers. Pick a faction to see what raises and lowers it: your own
  kills and hand-ins with the real points each gave, then the quests and mobs of its page on EQL Lookup, by zone.
  The site's lists only say up or down, no points. Find also takes the name of a mob from your log.
- **Big bank window** (**Bank** menu > **Install the big bank window…**): all your bank bags in one resizable window, from
  [EQ Legends Big Bank](https://github.com/RhinoInquiring/eq-legends-big-bank), for the themes `default`, `default_light` and
  `default_modern`. Tick the ones you want, or **All themes**; untick one to put its original window back. The app installs it, so
  you need no download from there. While **Keep it fitted to my bags** is on, the app looks after it:
  - **Your bags**: it refits the window each time you type `/outputfile inventory`. Load your skin again to see it. As one
    in-game hotkey: `/outputfile inventory`, `/pause 40`, `/loadskin default 1`.
  - **The launcher**: the game's launcher can restore the original bank window of `default` and `default_modern` when it
    starts. The app puts the big bank back. If the game was already loaded, load your skin again.
  - **Your screen**: **Auto** picks the slot size from the game's resolution (40 pixels from 1440 high, 30 below that) and
    keeps the window within the screen. You can also pick 30 or 40 yourself.
- **Raid bosses left**: an overlay with the bosses still up in the raid you are in; a boss goes away when it dies. It lists
  those of the game's achievements (type `/outputfile achievements` in game once) and every named mob you killed there in
  an earlier raid, in the order you killed them last time, so a zone's first raid shows only the former. "Not always
  here" = it was missing from a raid you finished. Right-click a boss if it died too far away for your log, or if it is no boss.
- **Respawn timers**: an overlay with a countdown for each named mob you kill in the zone you are in. The time is the
  shortest gap seen between your own kills of it, so a mob can be up earlier than shown, and it gets better as you farm. `~` marks a mob
  you have not timed yet (it borrows the zone's usual time), `≤` a time measured across visits. Right-click a mob to set
  its time yourself. Only for the open world and private zones: raids and dungeon crawls have no respawns. The log does
  not say that a zone is a crawl until you finish it, so right-click → This is a dungeon crawl when you start one.
  A lower-case name counts as named if /con calls it a rare creature or you marked it in the NPC tab.
  - **Camp** (button in its title): every mob you kill gets a row, trash too, until you click it again or leave the zone.
    `×3` is how many of that name spawn there, worked out from your kills like the respawn time (it takes one round);
    right-click to correct either. "One every 7:00" is the average time between kills of it.
- **Alerts** (Overlays → Alerts, off at first): a banner over the game and a sound when you are stunned or summoned,
  get a tell, /con a rare creature, or a respawn timer runs out. Optional: resists, interrupts, buffs fading, and any
  text of your own. **Customize alerts…** picks which, their sounds and where the banner sits.
- **Quest alerts** (Overlays → Quest alerts, off at first): a small window that only shows up when you /con a mob that
  starts a quest, drops something one needs or is named in one of its steps, or loot an item a quest wants. It says which quest and why; click it to
  open the quest, or its buttons **EQL**, **Wiki** and **Alla** for EQL Lookup, the EQ Legends wiki or Allakhazam
  (the mob or item has them too). A mob also shows quests of other classes, last and with the class; right-click the alert to leave those out. Loot alerts are
  only for quests your classes can do. Not for items you already have enough of or quests you completed: the app
  knows from your achievements (the log, or /outputfile achievements), or you say so with **Mark as completed** in the
  Quests tab or a right-click on the alert. Right-click it for the
  sound, how long it stays, common items (left out at first), or to stop alerts for one quest.
  `/say lookup` and a linked item shows which mobs drop that item and every quest for it, for any class,
  completed or not. Who drops it and its stats come from EQL Lookup a moment later (only the name you looked up is sent), with where they differ
  from the item window if you read it with the item reader, and the same three buttons to open it. Others nearby can see what you say.
- **Ground items**: `/say ground` and a linked (or typed) item, then `/loc` where it lies within two minutes. The spot is saved with the zone:
  `/say lookup` shows it, and Database → My items has it with a `/way` to copy (pick **Ground items** to see all of them).
- **Spawn points**: with quest alerts on, type `/loc` within two minutes after a mob died and the alert asks if it spawns there. Only
  **Yes** saves the spot (say no if you pulled it somewhere else first); without an answer it goes away after 30 seconds. Database → NPC shows a mob's
  spawn points with a `/way` to copy; right-click the mob to remove one. They stay on your PC.
- **Link players**: see the damage of players too far away for your log. **New room** makes a code and copies a chat line with it: paste it in
  group chat and everybody there with the app is asked to join (tells, raid and guild chat work too). Each app then
  sends its own damage to a small relay every few seconds and gets the others'. In a raid, crawl
  or instance the app asks once whether you are in the **same run** as the others: **Sync** counts everything they fight in there,
  **No** leaves them out. It does not ask if both logs show the same instance number. Elsewhere, and without an answer, only their damage
  to mobs you fight too counts, in the same zone and at the same time. What your log already saw is not counted twice. What is sent is encrypted with the room code: your character's name, its
  pets' names, the zone, the damage and the mobs it fights. The relay keeps it in memory for half a minute. It runs on a free Cloudflare
  account, see `relay/README.md` to run your own (enter its https address as the room code). New rooms are made
  from the code you entered last. Off until you use it. Healing and damage taken still come from your own log. Everybody needs v0.10
  or newer for this; older apps in the room are matched by zone and time alone.
- **Share data** (on from the first start, which a window tells you; **Stop sharing** turns it off for good): helps to fill [EQL Lookup](https://eql-lookup.eqllogparser.workers.dev), a searchable database of items and NPCs, with
  what your log sees. After you leave a zone, and are out of combat for a minute, one small report about that visit goes out in the background. Without a connection
  it waits and goes later. The app makes its own key. Only visits after the first start go, unless you tick **Also send my past visits**. **Preview** shows every report word for word.
  - Sent: the zone and its version, the day, whether you were in a group, and for each NPC its kills, loot, levels, health, fights, faction changes, what it said (players' names become `{name}`) and where you said it spawns;
    then chests and items you saved with `/say ground`. Items go with their ID in the game, as far as your loot filter and inventory files have it.
  - Tick **Only kills and loot** to send just the kills, the loot and the chests. While sharing is on, this box and **Also send my past visits** are locked:
    click **Stop sharing**, change them, then **Start sharing** again.
  - Never sent: your character's name, other players, pets, chat, what you say to an NPC, your damage. A player's name your log never gave away can be left in something an NPC said. A one-word name the site does not know could be a player, so it stays on your PC.
  - As with any website, the site sees your internet address and the time when you send; that is soon after you leave a zone.
- **EQL Lookup search** (Overlays → EQL Lookup search): a small search box over the game. Type a name, misspelled is fine, and click an item, NPC, quest,
  zone, spell or faction to open its page in your browser; Enter opens the first one. Esc gives the keyboard back to the game.
- **Epic tracker**: a second overlay listing the Epic 1.0 quest items for the zone you are in,
  your classes first (read from `/who`), with a ✓ on items you have. "Have" comes from the
  game's inventory export (type `/outputfile inventory` in game) plus what you looted, merged, destroyed or handed in since.
  Right-click for all zones, only your classes, hiding collected items, or picking classes.
  The checklist comes from EQL Lookup.
- **Database > NPC tab**: every mob you killed and item you looted, by zone and version of the zone (open world, instance,
  dungeon crawl, raid; Solo / Group; difficulty): pick the zone, then its version with the buttons beside the name. It fills itself while you play, and keeps what it has when the log
  is deleted.
  - **Mobs & items**: pick a mob on the left to see what it dropped on the right, with icons and drops per kill. Icon numbers
    come from the game's loot filter file (`userdata\LF_*.ini`) for items you set a filter on, else from
    EQL Lookup. Each mob has its
    level (from `/con`), kills, and in how many visits it was there. A named is one `/con`
    calls "a rare creature", or a proper name that dies at most 3 times a visit.
    The log never states HP, so it is worked out: the damage a mob took until it died, damage shields included, less what
    it was healed for. Only kills with no second mob of the same name in the fight count. It reads low when others
    hit the mob out of range of your log. Above the drops: how long it took to kill, and how hard it hit.
  - **Encounters**: bosses that share a chest (named kills at most 90 s apart before you loot it) and what it held.
  - **What they say**: what NPCs said to or near you, by zone, and what set it off: what you said, what you handed in, a
    fight, its death. The log does not state that, so it is taken from what happened just before (or, for a threat, after);
    a line with nothing near it says so. What you can say back is a button that copies the `/say` command. Search it for
    any word, in one zone or all. Pets and shopkeepers' sales talk are left out. It stays in your own database.
  - **Visits**: every time you were in the zone. Right-click a mob, encounter or visit to correct it, or
    a mob or item to look it up on EQL Lookup, the EQ Legends wiki or Allakhazam in your browser (Lucy too, for items
    in your loot filter or inventory export: those files have the item id it needs). A dungeon crawl is only recognised
    once completed; tag one you left early yourself.
  - Saved in `.eq-log-parser.db` in your user folder.
- **Item reader** (Overlays → Item reader, test version): puts a see-through frame over the game. Drag an item window into it
  and hold still: about three seconds later its stats are saved and compared with [EQL Lookup](https://eql-lookup.eqllogparser.workers.dev).
  Green = saved, the same there; gold = saved, but new or different, with what the site says. From +1 on the item window
  counts as right, because the site only works a + out by a formula: gold then means a stat is missing on one side, or a number is too far off for the formula. An exaltation from another item is named: its
  effect is not the item's own; red = not saved, with the reason. Leave the window's top and "Size:" line in view and only
  one item window in the frame. Click the Lore tab to save that text too. What you read is under **Database > My items**, filter **Items I read**;
  **New data** leaves only those where EQL Lookup has other numbers, or none. It looks at that part of the
  screen only while the frame is open, uses the text recognition built into Windows, and sends only the item's name, to get its
  page from EQL Lookup.
  - **Spells too**: drag the window of a spell into the same frame. Its rank, levels, mana, times and effects are saved and listed in **Database > Spells read**, with
    what EQL Lookup has otherwise. Mana, cast time and duration at your rank are saved but not compared, because your own bonuses are in them.
    The caster's name on a buff's window is never saved. If the effects are out of sight, make the window taller; for a spell such as Clarity II, open it where its Tier shows.
- **Database > My items tab**: what you hold, looted, saved with `/say ground` or read with the item reader. Every other item, and
  the drops, vendors, quests and recipes, are on [EQL Lookup](https://eql-lookup.eqllogparser.workers.dev).
  - Search by name, spell or zone; filter by slot, class, and what you hold, looted or read; click a column to sort (best first).
  - An item shows where yours is, what you looted it from, where you found it on the ground, and what its item window said.
  - **Stats and + slider**: from the item's EQL Lookup page, starting at your own +. At a + you read with the item reader, it shows the
    numbers of your item window instead. Picking an item sends its name to the site; without a connection you see what you read yourself.
  - **Open on…** lets you pick EQL Lookup (at the + of the slider), the EQ Legends wiki or Allakhazam. Quests and factions have the same button.
  - Double-click an item in the NPC or Quests tab to open it here; one that is not yours opens on EQL Lookup.
- **Database > Quests tab + quest tracker**: every quest of [EQL Lookup](https://eql-lookup.eqllogparser.workers.dev); the ones you track become checklists.
  - Pick what the table lists: **My quests** (tracked and completed), **All quests**, **In my zone** (they start there or send you there; it follows you
    when you zone) or **For my classes**. These are the same quests the site's own filters give.
  - **Find any quest** searches by name, zone, NPC, reward or item, also when a word is misspelled. In My quests it searches all quests, else the list you picked.
  - Pick a quest to see its steps,
    then press **Track**. You can track several. Click a step to tick it off; progress is saved per character. For the Plane of Sky tests you
    pick which one you're doing. Class epics have an **Epic items** page too.
  - Your PC keeps a copy of each quest you track, so those work without the site. When the site's page gets better, the copy does too, and ticks stay with their steps.
  - Steps that tell you to say something have a button that copies the `/say ...`, to paste in the game's chat.
  - **Show in overlay** picks the one the quest tracker overlay shows, either its current and next step or the full walkthrough. It stays on top of the list.
  - Coming from v0.11 or older: quests you finished stay completed; those you had ticked some steps of by hand are tracked from their first step, as the site's steps are others.
  - With the game's exports (`/outputfile achievements` and `/outputfile faction` in game) a quest also shows its
    achievement (done quests turn green) and the faction standing it needs, checked against yours.
  - **Items you hold**: the items in your `/outputfile inventory` export (plus loot since) that a quest's page names, and
    which quests those are. **Just looted** at the top lists the newest ones you kept, so you don't have to search.
    "Hand in" = the page says to give it; "Mentioned" = named for any other reason, so check the page first.
    The buttons show only what is worn, in your bags, in the bank, the shared bank or on a key ring, and each item says
    which bag it is in. The epic tracker and quest steps say it too. It is as old as your last `/outputfile inventory`.
- **EQL Lookup**: everything the app knows about items, NPCs, quests and factions comes from that site, in the site's own structure, and stays in memory only
  while the app is open. At the start it fetches the site's lists (about 1 MB), then a page when you pick something. On your PC are only the quests you track and
  what your own game said: kills, loot, factions, items you read, spots. Without a connection those still work, and the app tries the site again every minute.
  Items, quests, NPCs and factions also open there in your browser; what the site has no page for (Velious) opens on the wiki.
- **Epic items and waypoints**: steps that hand you an item you already hold (inventory
  export + loot since) check themselves off once; uncheck one and it stays unchecked. Not for items that many mobs drop or vendors sell. Each
  epic has an **Epic items** page with how many you hold against how many you need. Items another
  epic also needs show in orange, with that epic and the combined count. Steps wrap to fit and
  show the icons of the items they hand you (items are listed with icons too). Steps and items show a
  `/way` waypoint where the site has one;
  click its waypoint button to copy it (the step is not checked off), or right-click the quest tracker.
- **Fights** hold several mobs: one ends 10 s after the last mob dies (30 s of quiet if
  nothing dies). **Sessions** end after 30 min idle or a new login.
- **Live**: follows the log while you play, updating every second. The next start reads on from where it stopped, not the whole log
  again (kept in `%LOCALAPPDATA%\EQ Log Parser\cache`; safe to delete).

## Install

1. Download `EQ.Log.Parser.exe` from the latest release (Windows; nothing else to install)
2. Double-click it

It opens the newest `eqlog_*.txt` in `D:\EverQuest Legends\Logs`. If your game is elsewhere it
asks for the log once and remembers the folder. Logging must be on in game (`/log on`).
Windows SmartScreen may warn on first run because the exe is unsigned: **More info → Run anyway**.

## Run from source

- Python 3.13: `py -3.13 -m pip install -r requirements.txt`
- `EQ Log Parser.bat`, or `py -3.13 app.py <path to eqlog_Name_server.txt>`
- Build the exe: `py -3.13 -m pip install pyinstaller`, then `build.bat` (output in `dist\`)

## Files

- Quests you track: `%USERPROFILE%\.eq-log-parser-quests.json`
- Settings: `%USERPROFILE%\.eq-log-parser.json`, with a second copy in `.eq-log-parser.json.bak` for when the first breaks (overlay layout, tiles; add
  `"log_level": "DEBUG"` for more detail)
- Update check: at startup (and every 6 h while open) the app asks GitHub for the newest
  release. It downloads a newer one in the background, checks it against the SHA-256 that GitHub gives, and
  puts it in the place of the exe at the next start; a gold banner says so. The exe keeps its name and folder.
  The **Updates** menu changes this to asking first, or to not looking at all. Only plain requests to GitHub are sent.
  A release needs a tag equal to `__version__` and the exe as its asset. From source, the banner only links to the download.
- App log (**App logs** button): `%LOCALAPPDATA%\EQ Log Parser\logs\app.log` for the exe,
  `logs\app.log` from source. The status bar at the bottom shows an error count when errors occur; click it to open the folder.

Self-tests: `py -3.13 eqlog.py`, `py -3.13 link.py`, `py -3.13 share.py` and so on, as in `build.bat` (each prints `ok`).
They need no connection: `tools/site_sample.json` has the few pages of EQL Lookup they use (`py -3.13 tools/site_sample.py` renews it; facts adapted from the
[EQ Legends wiki](https://eqlwiki.com), CC BY-NC-SA 4.0).
