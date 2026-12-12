# Truxton (Genesis)

Toaplan's vertical shooter (Tatsujin in Japan) in its Mega Drive port, the World cartridge
(`Tatsujin ~ Truxton (World).md`). It runs on `genesis_plus_gx` with no BIOS. `game.toml` here is
the config; this file says where each part of it comes from, so it can be checked again (for
example after a core bump).

## Buttons

The core maps RetroPad A to the Genesis C button and B to the B button. C fires (holding it
repeats) and B drops the skull bomb. Start pauses; the harness never lets a policy press it
(docs/actions.md).

## Reset

From power-on: Start at frame 300, on the title, opens EASY / NORMAL / HARD with the cursor on
NORMAL; Start again takes it. NORMAL gives 3 ships (2 in reserve), 3 bombs and 6 continues. The
ship is launched at frame 369 (`playing` turns 1) and can't be steered until the stage has been
uncovered: the d-pad and the shot first answer on frame 451, so the script is 450 frames
(`test_the_reset_ends_on_the_first_frame_that_answers` checks a press one frame earlier does
nothing). `RetroEnv.reset` then runs `frameskip` more frames before the first action.

## RAM variables

All in the 68000's 64 KB work RAM (`system_ram`, $FF0000-$FFFFFF). The core keeps it as
host-endian 16-bit words: a word is `le` at its 68k offset, the 8-digit score is `bcd` with
`swap16`, and a byte at 68k address X is at offset X^1.

The variables with a script were confirmed with `gth ram-search` (docs/games.md, "RAM
search"): each narrows the work RAM to that variable alone. The others were found by comparing
RAM dumps and reading the game's code, then checked against the HUD and the events of a whole
game (below).

| Variable | Offset | Encoding | Evidence |
|---|---|---|---|
| `score` | 0x42 | `bcd`, 4 bytes, `swap16`, `scale = 10` | `searches/score.toml`: shooting, against the HUD (1600, 4900, 8180) |
| `spares` | 0x4e | `le`, 2 bytes | `searches/spares.toml`: no input, against the HUD's ships (2, 1, 0) |
| `bombs` | 0x50 | `le`, 2 bytes | `searches/bombs.toml`: one bomb, against the HUD (3, 2) |
| `continues` | 0x30 | `le`, 2 bytes | `searches/continues.toml`: two continue screens (6, 5, 4) |
| `mode` | 0x06 | `le`, 2 bytes | `searches/mode.toml`: play, the continue screen, play again |
| `round`, `round_stage` | 0x36, 0x34 | `le`, 2 bytes | the whole game: the HUD's ROUND and STAGE, less 1 |
| `section` | 0x32 | `le`, 2 bytes | the whole game: the checkpoint in the round, 0 to 100; a new ship starts from one |
| `flags`, `exploding` | 0x00 | `le`, 1 byte; `mask = 0x10` | the code that writes them, and the events frame by frame |
| `launch` | 0x1820 | `le`, 2 bytes | the same: 0 from a scene's end to the next launch; never 0 in play, where its two bytes take many values |
| `cleared` | 0x36, `equals = 5` | `le`, 2 bytes | the whole game's ending |
| `lives`, `playing`, `game_over`, `stage` | none | sums (docs/games.md, "Sums") | below |

### Why `lives`, `playing` and `stage` are sums

No byte of the work RAM counts the ships the way the life-loss rule needs (docs/games.md,
"Adding a game", step 6), nor does one hold the stage over the whole game.

- The game counts only the ships in reserve, and takes one at **every** launch: after a hit, but
  also at the start of a game, after a continue and at the start of each round (a round clear adds
  one first). So `spares` falls by one with no ship lost, and doesn't fall when the last ship
  is.
- `lives = spares + (a ship is out and not hit)`: 3 at the start. It falls by one on the frame a
  ship is hit. At the launch `spares` falls and the ship in play counts again, so `lives` stays.
  At the last hit it reaches 0, and `game_over` turns 1 on that frame.
- `playing` is 1 while a ship of a player's game is out and can be hit: launched, with no bit
  of `flags` from 0x10 up set. Those bits are the explosion (0x10), the locked controls of a round
  clear (0x20), the end of a scene (0x40) and the title and attract demo (0x80). It is what keeps
  the moves of `spares` at a round clear and at the ending from counting:

  | Frame after the warp, round 1's clear | `lives` | `spares` | `playing` | `stage` |
  |---|---|---|---|---|
  | 10946: cleared, controls locked | 2 | 1 | 0 | 4 |
  | 12269: a spare added, `round` up | 3 | 2 | 0 | 5 |
  | 12270: the scene ends | 2 | 2 | 0 | 5 |
  | 12274: the next launch | 2 | 1 | 1 | 5 |

  `test_a_round_clear_and_the_ending_frame_by_frame` pins these, and the ending's.
- `stage` is the stages cleared in all, 5 a round, 0 to 25: `round * 5 + round_stage`. `round`
  goes up 5 frames before `round_stage` goes back to 0, so `round_stage` counts only while
  `section`, which goes back with `round`, isn't 0. At the ending `round` is 5 and `round_stage`
  stays 4, hence its `round < 5`. The first checkpoint of a round has `section` 0 and
  `round_stage` 0, so the sum is right there too. A hit can put `section` back a little, never `stage`.

`stage` starts at 0 here and counts clears; the HUD shows `round + 1` and `round_stage + 1`.

## Credits

`terminate = "(game_over && launch == 0) || cleared || mode != 3"`. A credit ends when the
scene ends with no ship left, 258 or 259 frames (65 steps at frameskip 4) after the last ship
is hit, not at the hit: while it explodes its shots and bombs still score, and if that earns an
extra ship (at 70000 points, then every 200000), the game launches it and goes on: about 133
frames after the hit, or about 128 after the ship is earned if that comes later. `game_over` is
then 1 only until the ship is earned, and the credit isn't spent
(`test_an_extra_ship_earned_as_the_last_one_explodes_goes_on`). The last ship's `life_loss`
stays on the step of its hit; the steps after it can only score.

The continue screen comes up 2 or 3 frames after that end and counts down for 732 frames, then the
game goes back to its title. Start continues from 79 to 732 frames after the end; the ship answers
82 frames after Start is let go. The continue script waits 140 frames, holds Start for 4 and waits
90.

A continue keeps the round, the stage and the checkpoint, and puts `spares` to 2, `bombs` to 3
and the score to 0, so on more than one credit the final score is the last credit's. There are 6
continues, and 10 more for each round cleared. With none left the game goes to its title
after the scene ends: the script can't bring play back, `mode != 3` still holds and the env
raises (`HarnessError`), as it does at the ending with credits left. So, like Gunbird and Gunhed,
use `credits=1` for a run that may reach the ending.

## Reward

`stage_clear = 1.0`, `life_loss = -1.0`, `score = 0.000005` (docs/games.md, "Reward").

- **life_loss**: -1.0 on the step each ship is hit, the last included. One gap, from the rule
  itself: a ship hit on the same step as an extra ship is earned leaves `lives` unchanged, so it
  isn't counted (at frameskip 4, within the same 4 frames).
- **stage_clear**: +1.0 at each of the 25 clears, the last as `cleared` ends the episode.
- **score**: over the whole game below the stages score 72000 to 330000 points, 211000 at the
  median, about 1.0 at this weight. The first stages of rounds 2 to 5 pay about 87000 to 129000
  and the last ones 260000 to 330000. No step pays more than 50000 (0.25).

## A whole game, checked

`tests/test_truxton_md.py::test_truxton_s_ram_through_a_whole_game` plays from the reset on two
credits, the shot tapped and a seeded random direction every 10 steps: invincible through stage 1,
then without it until credit 1's ships are lost, then invincible after the continue to the
ending, about 550000 frames in three minutes. It pins each event's step and checks each step's
reward:

| Event | Step | What the RAM shows |
|---|---|---|
| stage 1 cleared | 5014 | `stage` 1, +1.0 (an extra ship at 70000 points before it: `lives` 4) |
| credit 1's ships lost | 5043, 5121, 5222, 5292 | `lives` 3, 2, 1, 0: -1.0 each |
| the scene ends, continued | 5356 | `lives` 3, `stage` still 1, no loss |
| rounds 1 to 4 cleared | 27502, 55307, 82471, 109849 | `stage` 5, 10, 15, 20; `spares` up one, then down one at the launch, no loss |
| the ending | 137481 | `stage` 25, `cleared` 1, score 4664080: the episode ends |

## Invincibility

`flags` has a bit the game's code tests before a hit and never sets: 0x08 makes the ship
invincible, and stays set across launches. The tests write it through the core's savestate
(`tests/ram_support.py`). They also force a hit (bit 0x40 of offset 0xc9, the ship's own hit
flag) and warp by writing `round` and `section` before one, since a new ship starts from
the checkpoint they name.

## Checking it again

With the ROM in `GTH_ROM_DIR` and the pinned core in `data/cores/` (`uv run gth cores fetch
data`): `GTH_ROM_DIR=~/roms uv run pytest tests/test_truxton_md.py`, or one search, for example
`uv run gth ram-search truxton-md data games/truxton-md/searches/score.toml`.
