# Strikers 1945

Psikyo's vertical shooter (arcade, 1995), the World set (`s1945.zip`). It runs on FBNeo (`fbneo`, the pinned fork: docs/cores.md, "Forks"). `game.toml` here is
the config; this file says where each part that is final comes from, so it can be checked
again (for example after a core bump). The reset starts a one-player game and the episode
ends at GAME OVER, so the env, `gth evaluate` and `gth-play --record-from-reset` start in play.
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

The episode ends with `terminate = "lives == 0"` (GAME OVER). With no input after the reset
the ships are lost at frames 366, 668 and 930 after it (`searches/lives.toml`).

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
| `stage` | 0x2220 | `le`, 1 byte | RAM dumps over a session with the ship kept alive through stage 8, the end of the game (1 to 8), against the screen and the briefings ("TARGET 3" after the second clear) |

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
  before the screen between stages). It goes back to 0 at GAME OVER. From power-on it reads
  garbage (144) for the first 11 frames.

Follow-up: tests check `stage` only at 0 (before the first clear); its boss-kill
evidence comes from the RAM dumps above, which kept a ship alive by patching the lives byte,
so no test or search script reruns it yet.

Not mapped: bombs and the shot's power level (no reward needs them yet), and credits.
