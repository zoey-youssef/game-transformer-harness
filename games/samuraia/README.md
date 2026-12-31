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
| `boss_down` | 0x7b70 | 255 from the frame a boss blows up until `area` goes up, 204 to 612 frames later over a whole game |
| `mode` | 0x286 | 1 in play, 0 under the scenes between stages, 3 at the ending, 2 on the title and in the demos |
| `attract` | 0x268 | a word, 0 in a game, 65533 to 65535 outside one |
| `stage` | | stages cleared: 0 in the first, 7 as the second loop starts, 14 at the ending |
| `playing` | | `attract` 0, `area` set and `mode` under 4: from the launch, through the scenes, GAME OVER and the ending |
| `game_over` | | `playing` with no ship left |
| `cleared` | | `area` 16 in a game |
| `x`, `y` | 0x1b14, 0x1b18 | the ship, in pixels of the upright screen, x from the left, y from the bottom |

- **A lost ship comes back in place**, 60 frames later, and the stage goes on: no checkpoints.
  `lives` falls on the hit itself, and `x` and `y` are -208 until the next ship flies in.
- **`stage` rises only once the boss is beaten.**
- **An extra ship comes at 400,000 points**, once: with `points` set just under a mark, `lives` went
  from 3 to 4 as it passed 400,000, and not at 200,000 or 300,000. The proof's whole game can't show
  it, since it keeps setting `lives` to 3.
- **An episode goes through both loops**, as in Gunbird: 14 stages, about 121,000 frames of random
  play with the ships filled up.

**What `game.toml` can't hold: whether a boss is there.** Over the first eight stages of a whole
game no byte of the work RAM takes one value when the boss comes and keeps it until its fall, in
every stage. In Strikers 1945 the stage's script tells (games/s1945/README.md); it wasn't looked up
here. There is no `scroll` either.

**Proof.** The test reads the HUD off the picture of five random games, each digit once it has
settled for 40 frames: 50,932 score digits, none different from the RAM, none left of the number,
and the ship icons after each of the 10 lost ships that leave some. By eye, the pictures of all 18
lost ships of 6 games match, GAME OVER with them. In the whole game, 195 ships lost, each takes
`lives` down by one. `boss_down` was compared with the pictures at three bosses.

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

About 1,390 frames a second in one training environment on a busy Mac, where Gunbird does 2,500:
FBNeo's skips of its wait loops (docs/cores.md, "Wait loops") have no entry for this game, and it
isn't in `gtharness.cores.HIDES_FRAMES`.
