# Zanac

Compile's vertical shooter for the NES (1986, Japan), in the Project Egg re-release dump
(`Zanac (Project Egg).nes`: an iNES file, mapper 2, 128 KB of PRG and CHR-RAM). It runs on
`fceumm` with no BIOS. `game.toml` here is the config; this file says where each part of it
comes from, so it can be checked again (for example after a core bump).

The header needs no override: the core loads the file as it is and the game plays, so
`core_options` is empty and the ROM file is untouched.

## Buttons

fceumm maps RetroPad B to the NES B button and A to A. Holding B fires the main weapon (a
pink shot) and holding A fires the special weapon (a blue ball, with the weapon the ship
starts with); with neither held the ship doesn't fire at all, so `b` is the shot slot and
`a` the bomb slot. Both can be held together. Select and Start are never pressed by a policy
(docs/actions.md).

## Reset

From power-on the title ignores Start until about frame 30; Start there opens a GAME START /
CONTINUE menu, and Start again (the cursor is on GAME START) loads Area 1. The ship appears
and first answers the d-pad about 50 frames after that second Start is released, under the
"AREA 1" banner (the play flag below turns 1 at 200 frames in). The script ends at frame 126,
and `RetroEnv.reset` runs `frameskip` more, so a policy's first action lands at frame 126 +
`frameskip` and moves the ship (`tests/test_zanac.py` checks this at frameskip 4). Two
presses are needed: one at the title only opens the menu.

## RAM variables

All in the 2 KB work RAM (`system_ram`, CPU $0000-$07FF). Each was found by `gth ram-search`
(docs/games.md, "RAM search") with the script in `searches/` named after it, except the
score, which a search can't find (below); `tests/test_zanac.py` reruns those scripts.

| Variable | Offset | Encoding | Source | Script |
|---|---|---|---|---|
| `score` | 0x17c | `digits`, 6 bytes, most significant first | found by dumping the work RAM against the HUD (below) | none |
| `lives` | 0x32 | `le`, 1 byte | found by search | `searches/lives.toml`: no input from the reset, against the HUD (2, 1, 0 for 3, 2, 1) and GAME OVER |
| `stage` | 0x7d | `le`, 1 byte | found by search; 0x91 holds the same value | `searches/stage.toml`: savestates after the "AREA 1" to "AREA 3" banners (below) |
| `playing` | 0x51, `equals = 15` | `le`, 1 byte | found by dumping the work RAM every frame from power-on, through the attract demo and through a game (below) | none |
| `game_over` | 0x32, `equals = 0` | `le`, 1 byte | the `lives` byte at 0 (below) | none |
| `area_playing` | 0x31a | `le`, 1 byte | found by search; 0x31b holds the same value | `searches/area_playing.toml`: from the reset, a savestate before the end of Area 1, and the two area savestates |

What the values mean:

- `score` is the HUD's number (shown at the top). The game keeps it as one decimal digit per
  byte, 0x17c the 100000s to 0x181 the ones, so no `bcd`, `le` or `be` view reads it; the
  `digits` encoding (docs/games.md, "RAM variables") does. Its ones digit is always 0. It
  was found by running from the reset, reading the HUD (0, 60, 230) and looking for bytes
  holding those digits in the RAM dumped at those moments: only 0x17c-0x181 do. Values up
  to 5 digits were seen (the HUD read 23230 when the digits were 0, 2, 3, 2, 3, 0); 0x17b
  and below were always 0. The sixth digit was seen at 1 (126360, the run under "Reward"
  below, not checked against the HUD); a seventh is unverified.
- `lives` counts the ships left including the one flying: 3 at the start, one less per
  death, and 0 at GAME OVER. The HUD (bottom right) shows one less, so it reads 2, 1, 0
  while `lives` is 3, 2, 1. `terminate = "lives == 0"` ends a credit when the last ship
  is lost, at GAME OVER; with credits left the env continues ("Continue" below), which sets
  it back to 3.
- `game_over` is the `lives` byte at 0 (`equals = 0`): 1 from the step the last ship is
  lost, as `lives` reaches 0, until a continue or a new game refills it. Since `lives`
  counts the ship in play, that is the step the reward's `life_loss` needs (docs/games.md,
  "Reward"): the last ship is one loss, not two. Before GAME START (power-on, the first
  title, the demo) the byte isn't the game's yet, but `playing` is 0 there, so neither
  variable counts a loss.
- `stage` is the area, from 1 (1 to 3 seen; the HUD shows it only in the "AREA n" banner
  at the start of each area).
- `playing` says a game is on, for the players' rewinds (docs/human-play.md, "Rewind"): 1
  whenever the ship can die, 0 at power-on, on the first title and in the attract demo, so
  the demo's deaths don't rewind. 0x51 is the game's mode byte: 0xFF at power-on, 0 on the
  first title, 15 from GAME START (frame 80 of the sweep's run) through the banners, play,
  GAME OVER and the title after it, and 8 from the attract demo on. `equals = 15`
  (docs/games.md, "RAM variables") makes it a flag. No byte is exactly 1 through a whole
  game: the ship flies, and can die, under the "AREA n" banner, where `area_playing` is
  still 0 (the ROM sweep's run loses its first ship at frame 250, before `area_playing`
  turns 1 at 323). 15 on the title after GAME OVER is harmless: `lives` is 0 there, so it
  can't drop.
- `area_playing` is the game's area play flag: 0 under the "AREA n" banner at the start of
  an area (the first 200 frames from the reset), 1 while it plays, 0 again from the end of
  an area (about 600 frames before `stage` rises) until the next area's banner ends, and 0
  from GAME OVER on. So `lives == 0` ends the episode, while `area_playing == 0` alone would
  also match every area clear: check an end condition across a stage clear too
  (docs/games.md, "Example: Gunhed"); `tests/test_zanac.py` plays one.

Not found: the main weapon's power level, the special weapon's number and stock, a boss
flag. Zanac's HUD shows none of them (only the score, the lives and the area banner), so
there was no number to search against. The numbered item boxes and the power chips change
them, and each death resets them. Finding them needs a run that collects items on purpose
(an item's number looks to be drawn as a digit sprite beside a box, in the OAM copy at $0200),
and a search script from savestates taken before and after each pickup. Holding A also
makes a counter at 0x37e run down, which may be the special weapon's timer.

## Continue

Zanac continues from the title. About 900 frames after `lives` reaches 0 (GAME OVER, then
the title with the last score and area) the title takes Start; earlier presses are ignored,
and it keeps waiting there (no attract demo within 6000 frames). Start opens the GAME START /
CONTINUE menu; Down then Start takes CONTINUE, which restarts the area the game ended in from
its "AREA n" banner, with 3 ships and the score at 0 (GAME START would go back to Area 1).
The ship answers the d-pad 54 frames after that Start, as after the reset. `[episode]
continue` is that sequence, with the first wait at 960 frames for margin; continues are
unlimited. Measured from savestates in Areas 1 and 3; `tests/test_zanac.py` continues once
from Area 1 and replays the recording through it, and once from Area 2, where only CONTINUE
(not GAME START) keeps the area
(`test_zanac_s_area_clear_reward_and_a_continue_in_area_2`).

Because a continue restarts the area, a policy that loses three ships within an area never
gets past it: more credits buy more attempts at the same area, not progress.

## Reward

`[reward]` in `game.toml` is the training reward (docs/games.md, "Reward"): `stage_clear =
1.0`, `life_loss = -1.0`, `score = 0.000025`. Checked against the pinned core by
`tests/test_zanac.py`:

- **life_loss**: each ship lost is one -1.0, the last (GAME OVER's) included and never twice:
  on one credit the three losses are on the three steps `lives` falls
  (`test_zanac_s_reward_on_one_credit`), and on two, six, the continue's step counting the
  last ship of credit 1 (`test_zanac_continues_and_its_recording_replays_through_them`).
  `playing` stays 1 under the "AREA n" banner, where the ship can already die, so those
  losses count too (the ROM sweep's first death, at frame 250).
- **stage_clear**: +1.0 on the step `stage` goes up, as the next area's banner starts, about
  310 frames after `area_playing` drops: once for Area 1, from the reset, with the ship kept
  alive by setting `lives` back to 3 in the core's savestate (`test_zanac_s_area_clear_reward_and_a_continue_in_area_2`,
  which needs no savestate file).
- **score**: the score terms sum to the points scored. A continue sets the score to 0; the
  step after it counts from 0, so a credit's points count once and the reset costs nothing.
  The weight makes a typical area's points about 1: a policy shooting and moving at random,
  kept alive by setting `lives` back to 3 in the savestate, scored 38740 in Area 1, 16560 in
  Area 2 and 71060 in Area 3 (126360 in all, 1.05 an area at 0.000025). The most points one
  step (4 frames) scored over Area 1 is 1000, 0.025 at that weight.

## The ending (`cleared`: not defined)

Zanac has an ending after Area 12's last boss, but `cleared` (docs/games.md, "RAM
variables") isn't defined: no scripted run gets there. Areas 1 to 10 end on their own, but
Area 11 repeats until its fortress is destroyed: the same kept-alive random run reached Area
11 at about frame 235000 and then looped it 14 times (every ~24300 frames, `area_playing`
dropping for ~100 frames each time, `stage` staying 11) up to frame 600000. Finding the
ending's flag needs a run that beats Area 11's fortress and Area 12 (a human recording or a
savestate in Area 12), then a dump of the mode byte and `area_playing` through the ending.
Until then `terminate` is `lives == 0` only, and an episode that clears the game would run on
into whatever follows the ending.

## Savestates

Savestates come from the user's ROM, so they are never committed (`*.state` is git-ignored),
and the tests that need them skip until they are made locally, in `searches/states/`.

`stage.toml` and `area_playing.toml` need `area1.state` to `area3.state`, each taken a few seconds
(300 frames) into the area, after its banner, and `area_playing.toml` and the test of the area
clear need `area1-end.state`: Area 1 about 660 frames before the play flag drops, so the
clear plays out with no input (the test pins its steps for this file). Any way of reaching
them works, since the scripts only check the values in each. The ones used here were made
by driving the core with no input from the reset, with `lives` set to 99 in the savestate
whenever it fell below 50 (the work RAM is inside the core's savestate, found by searching
its bytes for the dumped RAM; writing 99 at that offset + 0x32 and loading it back) and
saving at the right frame: area 1 300 frames after the banner, area 2 and 3 300 frames after
`stage` changed (Area 2 starts about 19500 frames in, Area 3 about 31400), and
`area1-end.state` at 18600. With `gth-play` (docs/human-play.md), play to each area and save
with `1`, then copy `<out>/zanac.state` to `searches/states/area<n>.state`; its
`area1-end.state` needs the clear to come with the ship alive, so the test's pinned steps
change with it.

## Checking it again

With the ROM in `GTH_ROM_DIR` and the pinned core in `data/cores/` (`uv run gth cores fetch
data`), run each search, for example
`uv run gth ram-search zanac data games/zanac/searches/lives.toml`, or the ROM tests:
`GTH_ROM_DIR=~/roms uv run pytest tests/test_zanac.py`.
