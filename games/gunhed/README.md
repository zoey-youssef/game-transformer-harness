# Gunhed

Compile and Hudson's vertical shooter for the PC Engine (HuCard, 1989), the Japanese release
of Blazing Lazers, in its English-text Japanese dump (`Gunhed (Japan) (En).pce`). It runs on
`mednafen_pce_fast` with no BIOS. `game.toml` here is the config; this file says where each
part of it comes from, so it can be checked again (for example after a core bump).

## Buttons

The core maps RetroPad B to the PC Engine's button II and A to button I, and the game fires
with II and bombs with I, so `b` is the shot slot and `a` the bomb slot. Holding II fires on
its own (the game's autofire). Select is the speed change (shown as arrows under "SC"); the harness never lets a policy press Select or Start (docs/actions.md), so the ship
keeps its starting speed for the whole episode.

## Core options

`game.toml` keeps `mednafen_pce_fast`'s default framing: `pce_fast_initial_scanline = 3` and
`pce_fast_last_scanline = 242`, 240 rows from VDC line 17. Recordings, observations and
ours-v1 see that frame. `gth dump` alone sets 0 and 241 (242 rows from line 14, the framing of
ppu's Mesen dumps), only for its own replay, and records them in `info.txt`'s `coreOptions`
(docs/dump.md, "PC Engine framing").

Checked on 2026-11-30 with the ROM and the pinned core, without the savestates in `states/`:
`test_dump.py`'s gunhed test (a recording at the default framing dumps 242 rows and replays
with the dump's options without a desync) and `test_gunhed.py`'s scripted session and search
scripts that need no savestate passed. `test_an_area_clear_does_not_end_the_episode` and the
`area` search were skipped.

## Reset

From power-on: Run (Start) held for the first 20 frames skips the intro to the title, which
ignores Run until it has faded in (about frame 130); Run then starts a game, and Area 1 fades
in. The d-pad and button I first answer about 470 frames after power-on. The script ends at
frame 484, and `RetroEnv.reset` runs `frameskip` more frames, so a policy's first action
lands at frame 484 + `frameskip` (488 at frameskip 4) and counts.

## RAM variables

All in the 8 KB work RAM (`system_ram`, CPU $2000-$3FFF, RetroAchievements $1F0000-$1F1FFF).
Each was confirmed with `gth ram-search` (docs/games.md, "RAM search"), and the script that
does it is in `searches/`, named after the variable; each narrows the whole work RAM to that
variable's bytes alone, and `tests/test_gunhed.py` reruns them.

| Variable | Offset | Encoding | Source | Script |
|---|---|---|---|---|
| `points` | 0x36a | `bcd`, 4 bytes, most significant first | found by search | `searches/points.toml`: shooting from the reset, against the HUD (1300, 2300, 8210, 18750); the last needs five digits, which rules out the 2-byte view of 0x36c |
| `score` | | `points` from Run on the title to the end of the credits but while the title's tune plays, else 0 | | none: the whole-game, demo and new-game tests |
| `stage` | | `area` from Run on the title to the end of the credits, else 1 | | the same |
| `tune` | 0x56 | `le`, 1 byte | of the bytes that read one value in the first frames of a new game and never in a whole game, the one that follows the tune | none: the same |
| `lives` | 0x37d | `le`, 1 byte | the libretro-database cheat files for Gunhed, Gunhed Special Version and Blazing Lazers (one source, three versions); confirmed by search | `searches/lives.toml`: no input from the reset, against the HUD (2, 1, 0) |
| `bombs` | 0x381 | `le`, 1 byte | the same cheat files; confirmed by search | `searches/bombs.toml`: one bomb from the reset, against the HUD (3, then 2) |
| `area` | 0x90 | `le`, 1 byte | found by search | `searches/area.toml`: savestates after the "AREA-1" to "AREA-4" banners (below) |
| `mode` | 0x375 | `le`, 1 byte | found by search | `searches/mode.toml`: no input from the reset through GAME OVER, CONTINUE and the next GAME OVER; the area-clear value from `states/area1-end.state` (below), in `tests/test_gunhed.py` |
| `game_over` | 0x375, `equals = 64` | `le`, 1 byte | `mode` at GAME OVER | none (`mode.toml`) |
| `playing` | 0xc7, `equals = 2` | `le`, 1 byte | the game's state byte, found by comparing work-RAM dumps of the attract demo with a player's game, then traced frame by frame from power-on to the ending | none: `tests/test_gunhed.py` (below, "A whole game, checked") |
| `cleared` | 0xc7, `equals = 3` | `le`, 1 byte | the same byte at THE END | none: the same test |
| `section` | 0x91 | `le`, 1 byte | the bytes that change as the picture scrolls ("The stage's position" below) | `searches/section.toml`: savestates of one run through Areas 1 and 2 (below) |
| `scroll_row` | 0xa4 | `le`, 2 bytes | the same | `searches/scroll_row.toml`: up from the reset, still in two fights |
| `scroll_pixel` | 0x98 | `le`, 1 byte | the same | `searches/scroll_pixel.toml`: every 6 frames from the reset, and in two fights |
| `fight` | 0xb6 | `le`, 1 byte | work-RAM dumps around the bosses | `searches/fight.toml`: the run's savestates |
| `flying` | 0x1400, `equals = 3` | `le`, 1 byte | the ship's slot in the table of objects ("Items" below) | `searches/flying.toml`: no input from the reset, through two lost ships |
| `position` | the sum of `area`, `section`, `scroll_row` and `scroll_pixel` | | | none: `test_gunhed_s_ram_through_a_whole_game` follows it through the game |
| `weapon`, `power`, `option`, `gems` | 0x37e, 0x37f, 0x380, 0x384 | `le`, 1 byte | the bytes beside `lives` and `bombs` that change as an item is picked up ("What the ship has" below) | `searches/weapon.toml`, `power.toml`, `option.toml`, `gems.toml`: the run's savestates |
| `respawns` | 0x389 | `le`, 1 byte | of the bytes that differ between ships that come back in place and ones that don't, the one that changes it when written | none: `test_a_lost_ship_comes_back_in_place_while_respawns_are_left` |

What the values mean:

- `score` is the HUD's number. Its ones digit is always 0. It has 8 digits: the last boss
  pays 10000000 (below, "Reward"), and the score then reads 12624160 in RAM while the HUD,
  which shows 7 digits, reads 2624160.
- `lives` counts the ships in reserve, as the HUD does: 2 at the start, 0 while the last ship
  plays. So `lives == 0` isn't the end of the game, and `mode` is needed. Points add a
  ship (the first at 20000 in a shooting-only run).
- On the title and in the attract demo `score` is 0 and `stage` 1, which is also what a new game starts
  with. The demo has points of its own and goes from area to area in the same bytes: after the ending
  it took `area` up by 3 and by 4, which would pay as stages.
- **A new game after GAME OVER** holds the last one's `points` for up to 157 frames after Run, with `playing`
  at 1. `tune` is 13 on them, the title's tune, which plays until the area's own starts. It was 13 in
  214 such starts: at once, with the intro skipped at any moment, and after demos. It was never 13 in
  a whole game, in the ending, at GAME OVER or after a continue.
- `bombs` is 3 at the start, rises with pickups and goes back to 3 when a ship is lost.
- `stage` is the area, 1 to 9. It goes up by one during each area clear, while `mode` is
  0x80, about 110 steps (at frameskip 4) after the clear starts; a continue keeps it. Area
  9's clear is the ending: `stage` goes back to 1 there, 4 frames before `cleared` turns 1,
  so on the same step at frameskip 4 (the whole-game test checks it).
- `mode` is the game's mode byte, with three values seen:
  - 0 while an area plays;
  - 0x80 during an area clear: from the end of the boss, for about 135 steps at frameskip 4,
    while `stage` rises to the next area, then 0 again as it starts. It is 0x80 too from
    Area 9's clear through the ending and the title after it;
  - 0x40 from the GAME OVER text on, through the screen with the score and CONTINUE / GAME
    OVER (below, "Credits").

  `mode != 0` would end an episode at every area clear, which runs that only die don't
  show: check an end condition across a stage clear too.
- `game_over` is `mode == 64` as a flag (`equals = 64`, docs/games.md, "RAM variables"),
  for the players' rewinds (docs/human-play.md, "Rewind") and the reward's `life_loss`:
  losing the last ship leaves `lives` at 0, so only `game_over` going 0 to 1 counts that
  death. It turns 1 76 frames after the frame a respawn would come (where `lives` drops for
  the other ships), so a rewind from it lands 1.3 s nearer the hit than one from a `lives`
  drop. Dumping the RAM every frame, it turned 1 only at GAME OVER: in the ROM sweep's run
  (frame 2784), in a run with no input after the reset (2345), and from power-on with no
  input, where the attract demo plays to GAME OVER (frames 9855 and 16757).
- `playing` is the game's state byte at 2. The byte is 0 at boot (frames 1 to 3 from
  power-on), on the title reached without input and on the title after the ending, 1 on the
  title after the intro is skipped (the reset script's) and in the attract demo, 2 from
  Run on the title (frame 131, inside the reset script) through every area, area clear, GAME
  OVER, the continue screen and a continue, and 3 from the ending on. So `playing` keeps the
  attract demo's deaths and GAME OVERs, where `lives` and `mode` change as in a game, from
  counting (`test_the_attract_demo_is_not_play`); within a player's game it is 1 throughout,
  as no ship is lost outside play.
- `cleared` is the same byte at 3: the game is cleared. It turns 1 about 1000 frames after
  Area 9's boss falls (and its 10000000 points are paid), as the screen goes black before THE
  END, and stays 1 through the ending's ~29400 frames, until the title.

The cheat files also give an invincibility byte: 0x1310 = 0xff works (the Blazing Lazers
file's address); 0x310, the Gunhed files' address, does nothing. The savestates below and the
whole-game test use it; it isn't a config variable.

## The stage's position

For rewards and readouts only, as all RAM. The stage scrolls by itself at speeds that change (0.5
to 16 pixels a frame), and stands still in fights. An area is cut into 2 to 4 sections.

- `scroll_row` and `scroll_pixel` are how far the section has scrolled: rows of 8 pixels, and the
  pixels of the next row. **The stage moved on a step if `position` differs from the step
  before's.** The word at 0x94 is the speed, in 1/256 pixels a frame, but it keeps its value while
  the game is paused, so the position says more.
- `section` counts from 0. The next section's first rows scroll in before it goes up: `scroll_row`
  goes back to 0, and `section` follows at row 32 (row 30 in Area 5's second section and Area
  6's last).
- `fight` is the phase of a fight that stops the stage: 0 none, 2 and 3 as the boss comes, 5 the
  fight, 6 and 7 its explosion and points, 8 its last frame. **From 5 on the stage stands
  still**, in the mini-bosses of Areas 1, 2, 4 and 7 (two there) as at every area's boss, for as
  long as they last. Areas 3, 5, 6 and 8 have no mini-boss that stops it. In Area 9 the stage
  scrolls on, in a loop, in some of its fights: leave out the steps with `fight >= 5` rather than
  rely on the position there.
- **`fight` doesn't mark every stop**, `position` does: the stage also stands still for 38 to 53
  steps (at frameskip 4) at `fight` 3 before most bosses, for 18 to 27 as an area or a section
  begins again, for about 5 as an item of kind 0x1c is picked up (below), and while the game is
  paused.
- `respawns` decides where the next ship starts once one is lost:
  - above 0, it appears where the last one was lost, about 77 frames after the hit, in fights too,
    `position` goes on, and `respawns` goes down by one (as Gunbird's ships do, always);
  - at 0, as in every new game, it **starts the section again**, about 270 frames after the hit,
    from fights too.

  Only the item of kind 0x1c was seen to raise it, by one: once each in two of the user's
  recordings, late in Area 1 and in Area 2. The whole-game test picks up three.
- `position` is all of it in one number, in pixels: `area` times 1000000, `section` times 100000,
  and the pixels. It is 0 in an area clear, at GAME OVER and from the ending on, where the parts
  don't belong together (`stage` goes up before `section` goes back to 0). In Areas 1 to 8 it only
  goes up, except:
  - **a ship lost with `respawns` at 0 goes back to the start of its section**, so the same stretch
    is played again. So does a continue. A reward for distance that counts every step the stage
    moves pays such a stretch again; one that pays only where `position` passes the highest so
    far doesn't, for either kind of lost ship. A ship lost in a section's first 30 rows goes back
    to the section before;
  - it falls back by up to 100000 for at most 9 steps (at frameskip 4) as a section starts, while
    `scroll_row` is 30 or 31 and `section` hasn't gone up. It never reads a place that isn't
    reached yet;
  - in Area 9 it also goes back in the loops, and once within the last section.

Found by comparing each step's shift of the picture with every byte's changes, on an invincible
game through all nine areas and on four of the user's recordings: outside fights the two shifts are
the same number of pixels on 99% of the 16009 steps of that game where the picture's could be told
(and on 96 to 100% of each recording's). In fights the picture can move though the stage doesn't:
Area 1's boss and Area 2's mini-boss are drawn on the background, which moves with them.

## What the ship has

For readouts only: no reward reads these, and no observation ever includes them.

- `weapon` is the number of the weapon: 0 to 3 for the items marked I to IV, 0 for a new ship.
- `power` is its level, 0 to 6; 0 for a new ship. It goes up with an item of the weapon in use, and
  with enough purple gems, which `gems` counts (back to 0 at the level). A hit can take it back to 0
  instead of the ship: 18 times in the 100 games of "Random play".
- `option` is the item with a letter that is in use, 1 to 4, or 0. Picking one up while another
  is in use also gave a bomb each time it was seen.
- Writing `weapon` or `power` into RAM doesn't change the shot by itself: the game works the shot
  out as an item is picked up, into 0x368 and 0x385.

### Items

The objects on screen are a table in the work RAM, for readouts only, that `[ram]` can't hold:
48 slots, each field an array of 48 bytes. Slot 0 is the ship.

| Array | Holds |
|---|---|
| 0x1100 | the picture's kind; for a free item: 0x08 a letter, 0x19 a purple gem, 0x1a and 0x1b a weapon's number, 0x1c one more of `respawns` |
| 0x1160 | y, in pixels from the top |
| 0x11f0 | x |
| 0x1250 | what it is: 0x2b a free item (its other bytes can be stale: also check the kind) |
| 0x1400 | for slot 0, `flying` |

Items come inside carriers (kind 0x80, what 0x2d or 0x2f) and are free once these are shot. One that
is freed at the ship is picked up within a step and may never show: in the whole-game test 14 of 21
changes of `weapon` have the item at the ship on the step before.

### The weapon and the enemies

Without firing, no enemy bullet was seen to get faster or more with the weapon, but in one fight.
From the same savestate, with the same moves and neither button pressed, 14 moments of Areas 1
and 2 were played for 1500 frames with level 0, 3 and 6 of weapon I and level 6 of weapon III
(levels written to RAM, 0x368 and 0x385 with them), comparing every object in the table above.

- In 12 moments they were the same on every frame.
- The other two are in Area 2's mini-boss. Its shots (0x1250 = 0x17) kept their speed, 4.00 pixels
  a frame, and came a little more often: 19.7 in 1500 frames at levels 3 and 6 against 18.5 at
  levels 0 and 1, over 48 pairs from 4 moments, in only 2 of which it differed at all. That can
  be a small effect of the level or the timing of a few moments.
- One longer run, 7500 frames up to Area 1's boss, differed from the boss's arrival on. 36 pairs of
  1500 frames inside that fight had the same numbers of objects at the same speeds.

**What it can't show:** which objects are bullets isn't known but for that one kind, and
that kind is in only 3 of the 14 moments (17 to 20 shots each), two of them the ones that
differ. Nor was anything tested while firing, or in Areas 3 to 9.

## Credits

`terminate = "game_over || cleared"`: GAME OVER, or the game cleared. After GAME OVER the
screen shows the score and CONTINUE / GAME OVER, with the cursor on CONTINUE, and waits for
input with no time limit (no input for 5000 frames left it there). It takes Run from 685
frames after `mode` turns 0x40 and ignores it before. CONTINUE puts the next ship in the same
area, with `lives` 2, `bombs` 3 and the score at 0; the ship answers the d-pad 180 frames after Run
is let go (`mode` is 0 again about 100 frames after it). CONTINUE is always offered: there is no credit
count, so the game has no GAME OVER of its own that ends one credit for good.

The continue script (`[episode] continue`) waits 720 frames, holds Run for 8 and waits 200,
margins over the 685 and 180 measured. `RetroEnv(credits=n)` runs it at each GAME OVER while
credits are left (docs/games.md, "Credits"); with `credits=1` (evaluation) the episode ends at
the first GAME OVER. Because a continue zeroes the score, a run's score on more than one credit
is the last credit's only; `score` (the reward term) counts the drop as a reset, not a loss.

- **The ending**: `cleared` ends the episode with ships left. The env doesn't yet tell a clear
  from a GAME OVER, so with credits left it runs the continue script at the ending too and
  raises (`HarnessError`, the script's Run doesn't bring back play): like Gunbird, **Gunhed
  needs `credits=1` for a run that may reach the ending** until it does.

## Reward

`[reward]` in `game.toml` is the training reward (docs/games.md, "Reward"): `stage_clear =
1.0`, `life_loss = -1.0`, `score = 0.000004`. Checked against the pinned core by
`tests/test_gunhed.py`:

- **life_loss**: each spare ship lost is -1.0 on the step `lives` falls, and the last, which
  `lives` doesn't count, -1.0 on the GAME OVER step through `game_over`, once: on one credit
  the three losses are on steps 164, 419 and 692 of the scripted session
  (`test_gunhed_s_reward_on_one_credit`), and on two the continue's step counts credit 1's
  last ship (`test_gunhed_continues_and_its_recording_replays_through_them`).
- **stage_clear**: +1.0 on the step `stage` goes up, during each of Areas 1 to 8's clears.
  Area 9's clear, the ending, gets none: `stage` goes back to 1 (a fall, which the term
  ignores) and `cleared` ends the episode.
- **score**: the weight puts a typical area's points near 1. The invincible scripted run
  (shot held, a random direction every 80 frames) scored, by area, 80780, 171240, 160820,
  213320, 290890, 285400, 470810 and 703800 in Areas 1 to 8 (median about 250000, so 1.0 at
  this weight). Most of a late area's points are its boss's: Areas 4 to 8's bosses pay
  100000 to 500000 in one step (0.4 to 2.0); every other step pays at most 80000 (0.32).
  Area 9's boss pays 10000000 in one step, 40.0, about 1000 frames before `cleared`: kept
  as the game's own clear bonus, since clearing the game is what policies are ranked on first
  (docs/games.md, "Credits").

## A whole game, checked

`tests/test_gunhed.py::test_gunhed_s_ram_through_a_whole_game` plays from the reset on two
credits, the shot held and a seeded random direction every 20 steps (frameskip 4): invincible
(0x1310) through Area 1, then without it until credit 1's ships are lost in Area 2, then
invincible again after the continue to the ending, about 330000 frames in 80 seconds. It
pins every event's step and checks every step's reward against the table:

| Event | Step | What the RAM shows |
|---|---|---|
| Area 1 cleared | 6653 | `stage` 2, `mode` 0x80, +1.0 |
| credit 1's ships lost | 7059, 7222, 7593, 7901 | `lives` 3, 2, 1, 0 (extends had added two); one -1.0 each |
| GAME OVER, continued | 8206 | the continue's step: -1.0 for the last ship, then `lives` 2 and `stage` still 2 |
| Areas 2 to 8 cleared | 14854, 19466, 24973, 30978, 36595, 44820, 52057 | `stage` 3 to 9, +1.0 each |
| Area 9's boss | 81677 | 10000000 points |
| the ending | 81928 | `cleared` 1, `playing` 0, `stage` 1, ships left: the episode ends |

## Random play

100 games (seeds 0 to 99) on one credit, at 4 frames a decision, with sticky actions at 0.25 per
2 frames and up to 30 no-ops, every decision drawn evenly from the 36 distinct actions
(2026-12-26):

- 2.35 ships lost per minute of play; a game lasts 66 s (median) and 3 to 5 ships.
- The furthest point is in Area 1's first section in 77 games and in its second in 23. Five reach
  the mini-boss of Area 1, none passes it, and none reaches the area's boss.
- 84 steps of 4 frames a game score; the median is 100 points a step, the 90th percentile 1000.
- The stage moves for 4200 frames a game, but only 2460 of them (59%) are on ground not covered
  before: none of these games got one of `respawns`, so every lost ship started its section again.
  The same share of the scoring steps, 58%, is on new ground.

For scale: Area 1 is 15600 scrolling frames long up to its boss (3520, 6360 and 5730 by section),
Area 2 17000 and Area 3 11200.

## Savestates

Savestates come from the user's ROM, so they are never committed (`*.state` is git-ignored),
and the tests that need them skip until they are made locally, in `searches/states/`.

The scripts that load `states/run-<step>.state` need nothing made by hand for their test: it makes
them first, from an invincible run (`run_searches` in `tests/test_gunhed.py`). To run one with
`gth ram-search`, write that fixture's savestates to `searches/states/`.

`area.toml` (and its test) needs
`area1.state` to `area4.state`, each taken a few seconds into the area, after its "AREA-n"
banner. Any way of reaching the areas works, since the script only checks the value in each.
The ones used here were made by driving a `RetroEnv` with the invincibility byte (above) and
`lives` set to 9 written into the core's savestate, and saving 300 frames after `stage`
changed. With `gth-play` (docs/human-play.md), play to each area and save with `1`, then copy
`<out>/gunhed.state` to `searches/states/area<n>.state`.

`tests/test_gunhed.py`'s area-clear test needs `area1-end.state`: Area 1 with its boss
beaten or nearly so, about 600 frames before `mode` turns 0x80, so that the clear plays out
with no input (the test pins its steps for this file). The one used here came from the same
invincible run, played from `area1.state`, saved 590 frames before the clear. Made another
way, it needs the ship to survive to the clear with no input, and the test's pinned steps
change with it.

## Checking it again

With the ROM in `GTH_ROM_DIR` and the pinned core in `data/cores/` (`uv run gth cores fetch
data`), run each search, for example
`uv run gth ram-search gunhed data games/gunhed/searches/points.toml`, or the ROM tests:
`GTH_ROM_DIR=~/roms uv run pytest tests/test_gunhed.py`.
