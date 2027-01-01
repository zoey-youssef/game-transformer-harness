# Samurai Aces

Psikyo's first vertical shooter (arcade, 1993), the World set (`samuraia.zip`), on FBNeo. This file
says where each part of `game.toml` comes from. The runs that check it are those of every game in
`tests/pce_ram.toml` (docs/games.md, "RAM variables of a PC Engine game", and "Arcade games" there):
`tests/test_pce_ram.py`, with this game's numbers in that table.

## Buttons

- The shot (`b`) **fires once a press, so it has to be tapped**; held for a while and let go, it fires
  a charge shot. Over 6,000 frames of random play with the ships filled up, three seeds, it scored 100
  to 200 points held throughout, 11,600 to 15,400 tapped at any rate from 1 frame on and 1 off to 8
  and 8, and 11,100 to 11,900 held 120 frames and let go for 2.
- The bomb (`a`) takes one off `bombs`. The ship can't be hit while it goes off.

## Reset

Coin, Start and the first ship. The d-pad first answers 277 frames after the ship is taken, and the
reset ends there.

## RAM variables

Offsets in `system_ram`, host-endian 16-bit words: a 68k word is `le` at its even offset, a long is
read with `swap16`, and a byte sits at its address with the last bit flipped. Each plain variable
has a search script in `searches/`.

| Variable | Offset | What it holds |
|---|---|---|
| `points` | 0x1b08 | the first player's score, a long; the HUD follows 2 to 3 frames later. Each continue adds 1, as in Gunbird |
| `score` | | `points` in a game, 0 outside one |
| `lives` | 0x1b04 | ships with the one in play, 3 at the start, 0 from the frame the last is lost; the HUD draws one icon fewer |
| `bombs` | 0x1bde | 2 for a new ship |
| `power` | 0x1b06 | the shot's level, 0 for a new ship, one more for each P |
| `ship_state` | 0x1b56 | 0 when the ship can be hit; 31, 17 and 16 while a bomb goes off, 63 as a new ship flies in, 48 while it blinks |
| `area` | 0x280 | the stage from 1: 1 to 7, 9 to 15 in the second loop, 16 once that is cleared. The demos set it to 3 |
| `boss_down` | 0x7b70 | 255 from the frame a boss blows up until `area` goes up, 204 to 612 frames later over a whole game; and for one frame under the scene before the second loop |
| `scroll` | 0x220 | the front layer's position, a word, from about 0 at a stage's start. Raw: it goes on in fights (below) |
| `scroll_back` | 0x21c | the back layer's, the same way |
| `mode` | 0x286 | 1 in play, 0 under the scenes between stages, 3 at the ending, 2 on the title and in the demos |
| `attract` | 0x268 | a word, 0 in a game, 65533 to 65535 outside one |
| `stage` | | stages cleared: 0 in the first, 7 as the second loop starts, 14 at the ending |
| `playing` | | `attract` 0, `area` set and `mode` under 4: from the launch, through the scenes, GAME OVER and the ending |
| `game_over` | | `playing` with no ship left |
| `cleared` | | `area` 16 in a game |
| `x`, `y` | 0x1b14, 0x1b18 | the ship, in pixels of the upright screen, x from the left, y from the bottom |

- **A lost ship comes back in place**, 60 frames later, and the stage goes on: no checkpoints.
  `lives` falls on the hit itself, and `x` and `y` are -208 until the next ship flies in.
- **`stage` rises once the boss is gone**, shot down or not: every boss falls or leaves by itself after
  a while. In games without a shot both loops were cleared, with the ships filled up and no points.
- **An extra ship comes at 400,000 points**, once: with `points` set just under a mark, `lives` went
  from 3 to 4 as it passed 400,000, and not at 200,000 or 300,000. The proof's whole game can't show
  it, since it keeps setting `lives` to 3.
- **An episode goes through both loops**, as in Gunbird: 14 stages, about 121,000 frames of random
  play with the ships filled up.

**Proof.** The test reads the HUD off the picture of five random games, each digit once it has
settled for 40 frames: 50,932 score digits, none different from the RAM, none left of the number,
and the ship icons after each of the 10 lost ships that leave some. By eye, the pictures of all 18
lost ships of 6 games match, GAME OVER with them. In the whole game, 195 ships lost, each takes
`lives` down by one. `boss_down` was compared with the pictures at three bosses.

## The stage's script and the bosses

All addresses here are the World set's. The Japanese one is `sngkace` in FBNeo, and wasn't looked at:
its program is another one, so find the scripts' addresses again before using this on it.

For the trainer's measurements, never an observation. `[ram]` can't hold these: they need a look
through a table, as in Strikers 1945 (games/s1945/README.md). Over two whole games no byte of the work
RAM is one thing in the fights of every stage and another outside them.

The game's objects are 128 slots of 0x100 bytes from 0x18000, and the 68k long at **0x60** in a slot
(Strikers 1945: 0x5c) is the address of the script its object runs.

- **A boss is on screen** when `playing` is 1, `boss_down` is 0, and **any object runs a script from
  0x48f42 to 0x532ae or from 0x54588 to 0x5824c**. Only bosses run those. `boss()` in
  `tests/test_samuraia_stages.py` is this reading. It needs no memory, so it is right after loading a
  savestate.
  - It comes on at most about 400 frames before the boss is on the picture, and stays on until
    `boss_down`. Stage H's goes off up to 121 frames before that, while the wreck falls. If H leaves
    during the countdown after GAME OVER, `boss_down` waits for the coin, and the sign can be off for
    up to 937 frames before it. Only a person's recording has that: a training game ends at GAME OVER.
  - **All forms count**, the last boss's two last ones too: a game has one of them, a magenta beast (in
    16 of 20 fights) or a stone head.
  - **Middle bosses don't.** Stage F's runs scripts from 0x533ea to 0x544b2 and from 0x4813c to
    0x481b4, and the five ninjas before E's boss run others. The tanks and the like of the other
    stages are far from the range too.
  - **Lost ships, GAME OVER, a continue**, tested in the fights of both loops: it stays on through all
    of them (but for H's wreck). Without a coin it goes off about 960 frames after GAME OVER, as the
    countdown ends.
  - In the demo a boss's objects run as well, with `playing` 0.
  - The bounds are the lowest and highest address seen, over 13 whole games with all six pilots (182
    fights) and 20 more fights with the last boss, not the program's own.
- **The stage's script** sends the waves of enemies. One object runs it, none between two stages. Its
  address only goes up, also through a lost ship and a continue, and each boss comes at a step of its
  own. It is the same in both loops and for every pilot.

| Stage | The script's first address | The boss comes at | Its last address | The boss goes by itself after |
|---|---|---|---|---|
| A, the winged turtle | 0x2825e | 0x28760 | 0x28788 | 3,720 frames |
| B, the walking fortress | 0x28ae8 | 0x28d70 | 0x28d78 | 3,977 to 5,177 |
| C, the metal sea serpent | 0x27ed8 | 0x28222 | 0x28222 | 6,499 |
| H, the red bird | 0x287d2 | 0x28a6a | 0x28a6a | 3,720 |
| D, the giant on a shrine | 0x28dc0 | 0x29140 | 0x29140 | 3,896 |
| E, the horned warrior | 0x29182 | 0x29378, after its ninjas | 0x29378 | 4,409 |
| F, the statues | 0x293de | 0x29574 | 0x29592 | 3,791 |
| G, the last boss | 0x295ce | 0x2978a | 0x2978a | 8,940 to 9,216 |

The letters are this file's. **A loop is three of A, B, C and H, in an order that changes from game to
game, and then D, E, F and G**, so look the row up by the address and not by `stage`. For the first two
frames of a stage the address is below the first one here, down to where the script before it in the
ROM ends.

**Shot down or outlasted**: a boss shot down paid 25,000 to 60,000 points between 75 frames before
`boss_down` and 180 after it, in two fights of each stage. One that went by itself paid 0 there, in
one fight of each stage but A.

**The background doesn't stop at a boss**: `scroll_back` moves until each one's end, and `scroll` in
five of the eight, over the same ground. Nor does it stop before three of them, where the script waits
with no boss on screen:

| The script waits at | For | What goes on |
|---|---|---|
| 0x2956a (F), the middle boss | 1,372 to 2,710 frames | `scroll_back`, by 647 to 1,316 |
| 0x29378 (E), the ninjas | about 2,350 frames | `scroll`, by about 1,090, and `scroll_back`, by about 270 |
| 0x29138 (D), before its boss | 388 frames | `scroll`, up to 5,792 and then back by 190 |

At F's 0x29496 (2,585 to 3,610 frames) and G's 0x296b6 (about 2,300) both stand still but for the first
frames.

**They also jump and run back.** In a whole game through both loops, these are all such places:

- **Both go to 0 as a stage starts, 1 to 2 frames after `area` and `stage` go up.** Until then they hold
  the old stage's end, up to 13,082.
- **`scroll` jumps to 0 within three fights**: from 1,519 in C and 1,495 in H, as the fight starts, and
  from about 1,250 in G, 1,700 frames or more into it.
- **Back by a pixel or two a frame**: both layers in A's fight and until the stage ends; `scroll` in D's wait
  above, for 482 frames of its fight and for 100 to 270 frames of G's.

So **a reward must not pay for either layer's changes in a fight, at those waits or as `stage` goes up**,
nor take anything for them.

Over 4 frames the picture moves by what one of the two says in more than 95% of the pairs where one
shift of the whole picture can be measured.

## Reward

A stage +1, a ship -1, and 0.000015 a point: in five whole games of random play with the ships
filled up, the 70 stages paid 14,200 to 176,500 points each, 66,650 in the median, which comes to
1.0.

## Credits

CONTINUE? takes a coin and Start from 15 to 940 frames after GAME OVER, and the ship answers 156
frames after Start. The game goes on in the same stage with 3 ships and the score kept.

A run that may reach the ending needs `credits=1`: the env can't yet tell a clear from a GAME OVER
(docs/games.md, "Credits").

## Speed

One training environment (160x112 in colour, 4 frames a step) on a Mac, in frames a second:

| | every frame drawn | frames nobody sees hidden |
|---|---|---|
| Samurai Aces | 2,240 | 2,510 |
| Strikers 1945 | 3,740 | 4,790 |

`hide_unseen_frames` may be used: the game is in `gtharness.cores.HIDES_FRAMES` (docs/libretro.md,
"Hidden frames"). FBNeo's skips of its wait loops (docs/cores.md, "Wait loops") have no entry for it.
