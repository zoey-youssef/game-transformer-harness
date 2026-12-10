# Strikers 1945

Psikyo's vertical shooter (arcade, 1995), the World set (`s1945.zip`). It runs on FBNeo (`fbneo`, the pinned fork: docs/cores.md, "Forks"). `game.toml` here is
the config; this file says where each part that is final comes from, so it can be checked
again (for example after a core bump). The reset starts a one-player game and the episode
ends at GAME OVER or the ending ("Episode"), so the env, `gth evaluate` and
`gth-play --record-from-reset` start in play.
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
d-pad, so a policy's first action counts (1044 frames, then the env's `frameskip` no-op
frames). Coin and Start are pressed only here, never by a policy (docs/actions.md). Measured
on the pinned core, from scripted sessions that read the RAM variables below:

- **Coin** (Select, 8 frames) after 600 idle frames: the game takes one from about frame 100
  (not at 80); 600 leaves a wide margin. Then 30 idle frames.
- **Start** (8 frames) starts a one-player game: `lives` reads 3 at once, and a plane
  select screen with a countdown follows. Then 60 idle frames.
- **Shot** (8 frames) takes the plane under the cursor, the default (the P-38); it
  works from about 30 frames after Start.
- **330 idle frames**: a 1-frame press of right moves `x` by 2 from 330 frames
  after the shot (`tests/test_psikyo.py` checks it, and that a frame earlier the same press is
  lost), after the ship flies in.

With no input after the reset the ships are lost at frames 366, 668 and 930 after it
(`searches/lives.toml`).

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
| `score` | 0x1134 | `be` with `swap16`, 4 bytes (a 68k long) | RAM dumps against the HUD (3000, 6000, 6500, 9700, 10700, 13700, 21200, 24700); confirmed by a search over every view in `tests/test_psikyo.py`, tapping the shot from the start, which narrows to these 4 bytes (and the 2-byte view of the low word) |
| `lives` | 0x1154 | `le`, 1 byte | `searches/lives.toml`: no input after the start, against the HUD (3, 2, 1, 0) |
| `x` | 0x1118 | `sle`, 2 bytes (a 68k word) | `searches/x.toml`: moves along x and across, over every view; `tests/test_psikyo.py` checks a 1-frame press moves it by 2 |
| `y` | 0x111c | `sle`, 2 bytes | `searches/y.toml`, the same along y; a death trace (it drops to -16 when the ship is hit, before `lives` falls, and climbs back to 64 as the next flies in) |
| `stage` | 0x2220 | `le`, 1 byte | RAM dumps over a session with the ship kept alive through stage 8 (1 to 8), against the screen and the briefings ("TARGET 3" after the second clear); rerun through both loops to the ending by `tests/test_psikyo.py` (below) |
| `playing` | 0x2226, `equals = 1` | `le`, 1 byte (the game's mode, the 68k byte 0x2227) | RAM dumps every other frame from power-on (12000 frames of title and attract demo) and of a game to GAME OVER and its continue screen, then the whole kept-alive game: the mode against the screen |
| `game_over` | 0x1154, `equals = 0` | the `lives` byte | as `lives` |
| `cleared` | 0x2226, `equals = 0` | the mode byte | the same dumps: the mode at the ending, against the mode after a GAME OVER |

What the values mean:

- `score` is the HUD's number. 0x22cc holds a copy that lags it by a step (at frameskip 3)
  after some kills, so the test's search filters at a step where they differ; 0x1134 is also
  reset earlier on the GAME OVER and ranking screens.
- `lives` counts the ships including the one in play (the HUD shows one icon fewer): 3 at the
  start, then 2, 1, and 0 with GAME OVER. It is 0 outside a game, and the attract demo sets it
  too (3, then 0); the reset starts a game, so `lives == 0` ends the episode at GAME OVER.
  It never reads 0 at a stage clear: `tests/test_psikyo.py` plays through the first boss
  kill and on into the next stage (the lives byte topped up through a savestate) and checks
  it on every step.
- `x` and `y` are the ship object's position in pixels of the upright screen (224 wide, 320
  tall): x from the left (10 to 213 under the d-pad), y from the bottom (24 to 272), 64 and
  64 at the reset's end. When the ship is hit y drops to -16 (before `lives` falls, which
  waits for the explosion) and stays negative until the next ship flies in from below. At a
  stage clear the ship flies off the top, and y passes 272 (up to 386). 0xe48/0xe4a copy it
  but lag at a death (y stays put until `lives` falls), and 0x116c-0x117a are copies offset
  by a few pixels: the searches keep them all; the object's own word is the one that drops
  to -16 when the ship is hit.
- `stage` counts the stages cleared: 0 in the first, +1 at each boss kill (with the explosion,
  before the screen between stages). Strikers 1945 has 8 stages a loop and 2 loops (the
  second harder, with no scenes between stages): 1 to 8 over loop 1, 9 to 15 over loop 2's
  first 7. The last boss's kill raises nothing (the game ends there), so `stage` is 15 at the
  ending. It never goes down within a game, and a continue keeps it, so `stage_clear`
  rewards each clear once. It goes back to 0 at GAME OVER. From power-on it reads garbage
  (144) for the first 11 frames.
- `playing` is the game's mode: 1 in play, from frame 954 after power-on (inside the reset,
  as the plane flies in after the select screen), through every death, the continue screen
  and a continue; 2 under loop 1's stage-clear scenes (about 45 frames, starting about 35 frames
  after each of its first 7 boss kills), 64 at loop 1's end (about 1650 frames from its
  last boss kill), 0 at the ending, at power-on
  and from a GAME OVER's countdown running out (867 frames after `lives` reaches 0), 4 on the
  title and 8 in the attract demo (and 16, 32 and 2 at the coin, start and select screen
  inside the reset). The flag is 1 for mode 1 only. The attract demo sets `lives` (3 as it
  starts, 0 at its end, never one ship at a time) while the mode reads 8, so a demo's end,
  where `game_over` goes 1, never counts as a ship lost. Every lost ship in the kept-alive session was lost in
  mode 1.
- `game_over` is the `lives` byte at 0: 1 from the step the last ship is lost, on the step
  `lives` reaches 0, as the life-loss rule needs for a `lives` that counts the ship in play
  (docs/games.md, "Reward"). On the title and in the attract demo `lives` is 0 too, where
  `playing` keeps it from counting.
- `cleared` is the mode at 0: the game is cleared, from the step loop 2's last boss falls
  until the title. A GAME OVER reaches mode 0 too, when the continue screen's countdown runs
  out, and so does power-on (until the title), but an episode never gets there: the reset
  ends in play, and `lives == 0` ends the episode (or a continue refills `lives`) first.

No search script finds the mode byte (as for Gunbird's): it was found by keeping the bytes
that hold one value over the whole of play and never in 12000 frames of title and attract
demo, and `tests/test_psikyo.py` reruns its evidence (below).

## Episode

`terminate = "lives == 0 || cleared"`, and the continue script (`[episode] continue`, the same
as Gunbird's):

- **GAME OVER**: `lives` reaches 0 with the last ship lost, and the continue screen counts
  down from it. It takes a coin from 16 frames after GAME OVER (not 15; the script waits 60),
  then Start (after 30 frames), and the next ship answers the d-pad 76 frames after Start (not
  75; the script waits 90). `lives` reads 3 again, the stage goes on where it was, and the
  score's ones digit counts the continue (4500 to 4501). A coin later than about 830 frames
  after GAME OVER starts a new game instead (score 0). Measured with a 1-frame press of right
  from savestates, as for the reset.
- **The ending**: `cleared` ends the episode with ships left. The env doesn't yet tell a
  clear from a GAME OVER, so, like Gunbird, **Strikers 1945 needs `credits=1` until it
  does**: with more credits (or `None`) the env runs the continue script into the ending and
  then raises `HarnessError`, since `terminate` still holds after it (docs/games.md,
  "Credits"). With `credits=1` (evaluation, captures, benchmarks) the episode just ends
  there.

## Reward

`[reward]` in `game.toml` is the training reward (docs/games.md, "Reward"): `stage_clear =
1.0`, `life_loss = -1.0`, `score = 0.00004`. A whole game scores about 24000 points a stage
(255901 by loop 1's last boss, 8 stages), so a typical stage's points come to about 1.
Checked against the pinned core by `tests/test_psikyo.py`:

- **life_loss**: `lives` counts the ship in play and `game_over` goes 1 on the step it
  reaches 0 ("RAM variables" above), so each ship lost is one -1.0, the last (GAME OVER's)
  included and never twice: on one credit the three losses are on the three steps `lives`
  falls (`test_the_reward_on_one_credit`), and on two, six, the continue's step counting the
  last ship of credit 1 (`test_continues_and_their_recording_replays_through_them`).
- **stage_clear**: +1.0 on the step `stage` goes up, at each boss kill but the last, 15 times
  over a whole game (`test_the_ram_through_a_whole_game`).
- **score**: the score terms sum to the points scored; the continue's added 1 never counts
  (as for Gunbird: the continue script runs after the step's own frames). The most points one
  step of the whole game scores is 50000 (2.0, pinned by the test), just before loop 1's last
  boss falls; in the run that measured it, every other step scored under 10000 (0.4). That
  bonus is kept: it pays for the loop's last boss.

## A whole game, checked

`tests/test_psikyo.py::test_the_ram_through_a_whole_game` plays from the reset on two
credits at frameskip 3, the shot tapped and a seeded random direction every 20 steps; after
the first credit's GAME OVER the lives byte is put back to 3 through a savestate whenever it
reads 1, so the game goes on to the end (about 2 minutes). It pins each event's step; the
frames from power-on below are each step's last (1047 + 3 x step, plus the continue script's
196 from the continue on):

| Event | Step | Frame | What reads it |
|---|---|---|---|
| ship lost | 115 | 1392 | `lives` 3 to 2, `life_loss` 1 |
| ship lost | 222 | 1713 | `lives` 2 to 1 |
| GAME OVER, then the continue | 368 | 2151, then 2347 | `lives` 0 and `game_over` 1 at 2151; the env runs the continue script on the same step: credit 2, `lives` 3 |
| stage clears (loop 1) | 2379, 4935, 7687, 10096, 12639, 15471, 18147, 22317 | 8380, 16048, 24304, 31531, 39160, 47656, 55684, 68194 | `stage` 1 to 8, `stage_clear` 1; `playing` 0 under the scenes after each (64 after the eighth) |
| stage clears (loop 2) | 25293, 27592, 30358, 32884, 35379, 38160, 41089 | 77122, 84019, 92317, 99895, 107380, 115723, 124510 | `stage` 9 to 15 |
| the ending | 45425 | 137518 | `cleared` 1, `playing` 0, `stage` 15, ships left: the episode ends |

`test_the_attract_demo_is_not_play` runs 12000 frames from power-on with no input (the title
and two demo games) and checks `playing` reads 0 on every one, then that it first reads 1 on
frame 954 of the reset script. Without the patching, the rom sweep's game (`rom_sweep.toml`)
shows the deaths and GAME OVER at 1599, 2520 and 3310 and `playing` first at 954, and
`test_ram_score_rises_and_lives_fall_and_the_episode_ends_at_game_over` pins credit 1's
deaths with `game_over` going 1 only at GAME OVER.

Not mapped: bombs and the shot's power level (no reward needs them yet), and credits.
