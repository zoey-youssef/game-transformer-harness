# Gunbird

Psikyo's vertical shooter (arcade, 1994), the World set (`gunbird.zip`). It runs on FBNeo (`fbneo`, the pinned fork: docs/cores.md, "Forks"). `game.toml` here is
the config; this file says where each part that is final comes from, so it can be checked
again (for example after a core bump). The reset starts a one-player game and the episode
ends at GAME OVER or at the ending, so the env, `gth evaluate` and `gth-play
--record-from-reset` start in play.
The orientation is 270 (below).

## Orientation

`orientation = 270`: FBNeo draws the vertical screen on its side (320x224, the upright
screen's left at the top), and turning it 270 degrees clockwise gives the upright 224x320
screen. Checked on 2026-12-05 with the pinned core by rendering attract-mode frames at 0, 90
and 270: only at 270 does the text (credits, GAME OVER, INSERT COINS) read upright; at 90 it
is upside down. The ship position in `[ram]` (below) is in this upright screen's pixels.

## Buttons

FBNeo's button 1 (RetroPad B) fires and button 2 (A) bombs, so `b` is the shot slot and `a`
the bomb slot. Holding the shot fires once and then nothing: it has to be tapped (3 frames on,
3 off scores; held, a session scores 0).

## Reset

`[reset]` in `game.toml`, a script from power-on that ends where the ship first answers the
d-pad, so a policy's first action counts (889 frames, then the env's `frameskip` no-op
frames). Coin and Start are pressed only here, never by a policy (docs/actions.md). Measured
on the pinned core, from scripted sessions that read the RAM variables below:

- **Coin** (Select, 8 frames) after 600 idle frames: the game takes one from about frame 100
  (not at 80); 600 leaves a wide margin. Then 30 idle frames.
- **Start** (8 frames) starts a one-player game: `lives` reads 3 at once, and a character
  select screen with a countdown follows. Then 60 idle frames.
- **Shot** (8 frames) takes the character under the cursor, the default (Marion); it
  works right after Start.
- **175 idle frames**: a 1-frame press of right moves `x` by 2 from 175 frames
  after the shot (`tests/test_psikyo.py` checks it, and that a frame earlier the same press is
  lost).

The episode ends with `terminate = "lives == 0 || cleared"`: GAME OVER, or the game cleared
("Episode" below). With no input after the reset the ships are lost at frames 690, 1396 and
1599 after it (`searches/lives.toml`).

## RAM variables

For rewards, scoring and evaluation readouts only: no policy or input-model observation ever
includes them (docs/games.md, "RAM variables"); `x` and `y` serve evaluation readouts and
upper-bound arms, never an observation. All in the 68k work RAM
(`system_ram`, 128 KB), which FBNeo exposes as host-endian 16-bit words: a 68k long reads as
`be` with `swap16`, and the 68k byte at address X is at offset X^1. Found by dumping the RAM
each frame of scripted sessions (credit, start, tapped shot, random moves, and with the lives
byte rewritten through a savestate to keep a ship alive) and comparing with the HUD and the
screen, then confirmed with RAM search (docs/games.md, "RAM search"); `tests/test_psikyo.py`
reruns the searches. `x` and `y` were found by correlating every RAM word with the d-pad frame
by frame, then by the search scripts.

| Variable | Offset | Encoding | Evidence |
|---|---|---|---|
| `score` | 0x2f4 | `be` with `swap16`, 4 bytes (a 68k long) | RAM dumps against the HUD (200, 800, 1400, 7400); confirmed by a search over every view in `tests/test_psikyo.py`, tapping the shot from the start, which narrows to these 4 bytes (and the 2-byte view of the low word) |
| `lives` | 0x328 | `le`, 1 byte | `searches/lives.toml`: no input after the start, against the HUD (3, 2, 1, 0) |
| `x` | 0x2d8 | `sle`, 2 bytes (a 68k word) | `searches/x.toml`: moves along x and across, over every view; `tests/test_psikyo.py` checks a 1-frame press moves it by 2 |
| `y` | 0x2dc | `sle`, 2 bytes | `searches/y.toml`, the same along y; a death trace (it drops to -16 when the ship is hit, before `lives` falls, and climbs back to 64 as the next flies in) |
| `power` | 0x32e | `le`, 1 byte | `searches/power.toml`, which narrows to this byte: a P picked up, then the ship lost; written through a savestate, the shot changes |
| `bombs` | 0x32c | `le`, 1 byte | `searches/bombs.toml`, the same: two bombs dropped, then the ship lost; written through a savestate, the HUD's bomb icons change |
| `stage` | 0x26c | `le`, 1 byte | RAM dumps of a 172000-frame session with the ship kept alive, through both loops' 14 bosses to the ending, against the screen; rerun by `tests/test_psikyo.py` (below) |
| `playing` | 0x274, `equals = 1` | `le`, 1 byte (the game's mode) | the same dumps, and a GAME OVER's: the mode against the screen |
| `game_over` | 0x328, `equals = 0` | the `lives` byte | as `lives` |
| `cleared` | 0x274, `equals = 0` | the mode byte | the same dumps: the mode at THE END, against the mode after a GAME OVER |

What the values mean:

- `score` is the HUD's number. Each continue adds 1 to it, so the ones digit counts continues
  (13401, 13402, ...).
- `lives` counts the ships including the one in play (the HUD shows one icon fewer): 3 at the
  start, then 2, 1, and 0 with GAME OVER. It is 0 in attract mode and before a game; the
  reset starts a game, so `lives == 0` ends the episode at GAME OVER. It never reads 0 at a
  stage clear: `tests/test_psikyo.py` plays through the first boss kill and on into the next
  stage (the lives byte topped up through a savestate) and checks it on every step.
- `x` and `y` are the ship object's position in pixels of the upright screen (224 wide, 320
  tall): x from the left (10 to 213 under the d-pad), y from the bottom (32 to 272), 64 and
  64 at the reset's end. When the ship is hit y drops to -16 (before `lives` falls, which
  waits for the explosion) and stays negative until the next ship flies in from below. At a
  stage clear the ship flies off the top, and y passes 272 (up to 448). 0x338/0x33a and
  0x33c/0x33e are copies offset by a few pixels, and 0xf4e8, 0xf4f0 and 0xf4f2 follow too:
  the searches keep them all; the object's own word is the one that drops to -16 when the
  ship is hit.
- `power` is the shot's level, 0 to 3: 0 for a new ship, one more for each P picked up. Written
  through a savestate, Marion's shot at levels 0 to 3 is 1, 2, 3 and 4 shots wide, the last
  two with stars that fly at enemies. Level 3 doesn't last: the
  word at 0x31c counts down from 900, one a frame while the ship is firing (not while it
  isn't), and at 0 the level goes back to 2. A P picked up at level 3 scores 2000 and raises
  the count again. Below level 3 the count means nothing (a lost ship leaves it as it was).
- `bombs` is the stock: 2 for a new ship (whatever the last one had left), one less as a bomb
  goes off, one more for each B picked up.
- Both can also fall by one with no ship lost and no bomb dropped: the ship loses a level and a
  P appears where it is, or at level 0 a bomb, and a B appears. So a fall of `bombs` isn't
  always a bomb used. An enemy's body was at the ship in the 6 cases looked at on screen (of 10
  in the recordings below), so touching one is the likely cause; it wasn't tested by itself.
- A lost ship's `power` and `bombs` stay until the next one flies in, 60 game frames after the
  hit, and the last ship's through the continue screen and after it (where they may change with no
  meaning), until a continue sets them to 0 and 2. Read them only while `lives` isn't 0.
- `stage` counts the stages cleared: 0 in the first, +1 as each next stage starts, when play
  resumes after the boss's explosion and (in loop 1) the stage-clear scenes, a few hundred
  frames after the kill; no byte goes up at the kill itself. Gunbird has 7 stages a loop and
  2 loops (the second harder, with no scenes between stages), and plays its first stages in a
  random order, so this is a count, not which stage: 0 to 6 in loop 1, 7 as loop 2 starts, 13
  in the last stage. The last boss's kill raises nothing (the game ends there): `stage` stays
  13 through the ending and the score ranking, and reads 0 from the attract mode that follows.
  It never goes down within a game, and a continue keeps it, so `stage_clear` rewards each
  clear once. The attract demos set it too (1, 2, 0, 255), outside the episode.
  0xf6f, mapped here before, isn't a stage count: over the same session it skipped the first
  and third clears, went up twice at others and reached 12 by loop 1's last stage.
- `playing` is the game's mode: 1 in play, from frame 799 after power-on (inside the reset),
  through every death, the continue screen and a continue; 2 under loop 1's stage-clear
  scenes (about 160 to 400 frames each, between the boss's explosion and the next stage), 64
  at loop 1's end ("You're not powerful enough. Come again!"), 0 at the ending and from a
  GAME OVER's countdown running out, 4 and 8 in the title and attract mode (and 16 and 32 at
  the coin and start inside the reset). The flag is 1 for mode 1 only. Every lost ship in
  the kept-alive session (396) was lost in mode 1.
- `game_over` is the `lives` byte at 0: 1 from the step the last ship is lost, on the step
  `lives` reaches 0, as the life-loss rule needs for a `lives` that counts the ship in play
  (docs/games.md, "Reward"). No separate GAME OVER flag exists: 0x279, the continue screen's
  countdown, starts on the same frame but runs in attract too. In attract `lives` is 0
  outside play, where `playing` keeps it from counting.
- `cleared` is the mode at 0: the game is cleared, from THE END, about 350 frames after the
  last boss falls (while its explosion and the score bonus play, the mode stays 1), through
  the score ranking, until attract. A GAME OVER reaches mode 0 too, when the continue
  screen's countdown runs out about 680 frames after `lives` reaches 0, but an episode never
  gets there: `lives == 0` ends it (or a continue refills `lives`) first. No sticky byte marks
  the clear: the candidates seen at the last kill (0x26e, a boss-death flag) also blink at
  each stage's start and boss.

## Items

The items on screen are a table in the work RAM, for evaluation readouts only, as all RAM here.
`[ram]` holds single values, so it isn't in `game.toml`: read it from the core's work RAM. 32
slots of 0x2c bytes, from 0x37ec to 0x3d6c, with these 16-bit words (host-endian, so `le`):

| Offset in the slot | Holds |
|---|---|
| +0x00, +0x02 | x: a signed word of pixels, then the fraction |
| +0x04, +0x06 | y, the same: pixels from the bottom, as the ship's `y` |
| +0x08, +0x0c | the speed along x and along y, a frame: signed longs, high word first, 16 bits of fraction |
| +0x20, +0x22 | a long, high word first: the address of the item's pictures, which says its kind |
| +0x24 | 0xffff when the slot is free (its other words then keep the last item's values) |

| Kind | Item | Picked up |
|---|---|---|
| 0x3551c | P | `power` +1, or 2000 points at level 3 |
| 0x35534 | B | `bombs` +1 |
| 0x3554c | coin lying on the ground, which scrolls with it | 200 points |
| 0x35564 | coin in the air, in groups | 200 points |

A slot can be filled again on the very frame its item goes, and then never reads 0xffff between
the two: to follow an item, end it also when the slot's kind changes or its position jumps (an
item moves a few pixels a frame).

A P or a B drifts about the screen for a while (30 seconds at most in the recordings below), then
leaves it. Ps come from some enemies, from a ship that loses a level ("RAM variables" above), and
from every lost ship:

- **A ship lost with others left** leaves a P near where it was hit 11 frames after the hit, at
  any level, and from level 3 a second at 21. `lives` falls 60 frames after the hit.
- **The last ship** leaves one at 11 and one at 21 frames at any level, and sometimes more. Its
  `lives` falls on the hit itself, so they appear after GAME OVER and can still be there after a
  continue.

These are the game's own frames, which the word at 0x212 counts: the emulator can run a few more
when the game slows down.

The byte at 0x326 is the ship's state: 17 while it plays, and 1 from a hit. But it is also 1 in
the game's scenes, where no ship is lost: before a boss, and from a stage's clear until the next
stage starts. So a hit is a change from 17 to 1 with `lives` falling 60 game frames later, or a
change to 69, the last ship's.

At a stage's clear, the ship can still pick items up for as long as `playing` is 1, with the usual
effect. Whatever is left is wiped as the next stage starts, so an item that was there before
`playing` went to 0 and isn't after it wasn't picked up. Read the table only while `playing` is 1:
before a game it holds other things.

Found in one recorded game, by looking for words that move smoothly and are near the ship when
`power` goes up, and checked against the screen with a box drawn at each item.
`tests/test_psikyo.py` checks these rules frame by frame, over a scripted session of about 40,000
frames: each change of `power` and `bombs` has one of the causes above on the same frame, each item
that goes is picked up with its effect, leaves at the screen's edge or is wiped as a stage starts,
and each lost ship leaves its Ps.
The same rules held in 33 other recordings, which aren't in the repo, so that check can't be
rerun from it (333,000 frames in play, all five characters, 913 items picked up, 76 that left).

## Episode

`terminate = "lives == 0 || cleared"`, and the continue script (`[episode] continue`):

- **GAME OVER**: `lives` reaches 0 with the last ship lost, and the continue screen counts
  down from it. It takes a coin from about 16 frames after GAME OVER (not 14; the script
  waits 60), then Start (after 30 frames), and the next ship answers the d-pad 75 frames
  after Start (the script waits 90). `lives` reads 3 again, the stage goes on where it was,
  and the score's ones digit counts the continue. Measured at GAME OVERs in stage 1 and
  stage 3, alike.
- **The ending**: `cleared` ends the episode with ships left. The env doesn't yet tell a
  clear from a GAME OVER, so **Gunbird needs `credits=1` until it does**: with more credits
  (or `None`) the env runs the continue script into THE END (a recording marks a continue
  that never happened) and then raises `HarnessError`, since `terminate` still holds after it
  (docs/games.md, "Credits"). With `credits=1` (evaluation, captures, benchmarks) the episode
  just ends there.

## Reward

`[reward]` in `game.toml` is the training reward (docs/games.md, "Reward"): `stage_clear =
1.0`, `life_loss = -1.0`, `score = 0.00001`, the first-loop experiment's weights (research
`experiments/2026-12-09-first-loop/plan.md`, "Reward"). Checked against the pinned core by
`tests/test_psikyo.py`:

- **life_loss**: `lives` counts the ship in play and `game_over` goes 1 on the step it
  reaches 0 ("RAM variables" above), so each ship lost is one -1.0, the last (GAME OVER's)
  included and never twice: on one credit the three losses are on the three steps `lives`
  falls (`test_the_reward_on_one_credit`), and on two, six, the continue's step
  counting the last ship of credit 1 (`test_continues_and_their_recording_replays_through_them`).
- **stage_clear**: +1.0 on the step `stage` goes up, as each next stage starts, 13 times over
  a whole game (`test_the_ram_through_a_whole_game`).
- **score**: the score terms sum to the points scored. On one credit the episode ends at GAME
  OVER, before the continue screen, so the continue's added 1 (the ones digit) never reaches
  the score term. With more credits it doesn't either: the continue script runs after the
  step's own frames and the step's reward covers those only, so the 1 is never counted
  (the two-credit test pins its sum at the final score minus 1). The most points one step
  scores over a whole game is 5000, so the score term stays at 0.05 or less a step.

## A whole game, checked

`tests/test_psikyo.py::test_the_ram_through_a_whole_game` plays from the reset on two
credits at frameskip 3, the shot tapped and a seeded random direction every 20 steps; after
the first credit's GAME OVER the lives byte is put back to 3 through a savestate whenever it
reads 1, so the game goes on to the end (about 90 seconds). It pins each event's step; the
frames from power-on below are each step's last (892 + 3 x step, plus the continue
script's 196 from the continue on):

| Event | Step | Frame | What reads it |
|---|---|---|---|
| ship lost | 1186 | 4450 | `lives` 3 to 2, `life_loss` 1 |
| ship lost | 1306 | 4810 | `lives` 2 to 1 |
| GAME OVER, then the continue | 1373 | 5011, then 5207 | `lives` 0 and `game_over` 1 at 5011; the env runs the continue script on the same step: credit 2, `lives` 3 |
| stage clears (loop 1) | 3461, 6217, 9155, 12997, 16943, 22605 | 11471, 19739, 28553, 40079, 51917, 68903 | `stage` 1 to 6, `stage_clear` 1; `playing` 0 under the scenes before each |
| loop 2 starts | 29113 | 88427 | `stage` 7 |
| stage clears (loop 2) | 31607, 34299, 37387, 41091, 44977, 50586 | 95909, 103985, 113249, 124361, 136019, 152846 | `stage` 8 to 13 |
| the ending | 56887 | 171749 | `cleared` 1, `playing` 0, `stage` 13, ships left: the episode ends |

The same game played frame by frame (not through the env, with a different seed) killed the
last boss at frame 170060 from the reset's end and reached THE END at 170413, with `stage` at
13 from 151415. Without the patching, the rom sweep's game (`rom_sweep.toml`) shows the
deaths and GAME OVER at 1631, 2417 and 4485 and `playing` first at 800, and
`test_ram_score_rises_and_lives_fall_and_the_episode_ends_at_game_over` pins credit 1's
deaths with `game_over` going 1 only at GAME OVER.

Not mapped: credits.
