# Strikers 1945 II

Psikyo's vertical shooter (arcade, 1997), on its SH-2 board and FBNeo (`s1945ii.zip`). Its engine is
the one of Gunbird 2, with other offsets. This file says where each part of `game.toml` comes from.
The runs that check it are those of every game in `tests/pce_ram.toml` (docs/games.md, "RAM
variables of a PC Engine game", and "Arcade games" there): `tests/test_pce_ram.py`, with this game's
numbers in that table.

It runs as the World version, FBNeo's default. Two runs of 6,000 frames of the same random play give
the same score, position and lives all along in the Japanese version, which only takes longer to
start.

## Buttons

- The shot (`b`) **has to be tapped, or held and let go** for the Super Shot, which takes from the
  gauge at the bottom. Over 6,000 frames of random play with the ships filled up, three seeds, it
  scored nothing held throughout, 12,200 to 37,000 tapped at rates from 1 frame on and 1 off to 8
  and 8, and 46,600 to 54,400 held 60 frames and let go for 2, the most of any rate tried.
- The bomb (`a`) takes one off `bombs`.

## Reset

Coin, Start and the first plane. The d-pad and both buttons answer 278 frames after the plane is
taken, and the reset ends there. Any press up to about frame 210 only cuts the launch short.

## RAM variables

Offsets in `system_ram`, host-endian 32-bit words: an SH-2 long is `le` at its address, a word `le`
at its address with the bit of 2 flipped, a byte at its address with the last two flipped. Each
plain variable has a search script in `searches/`.

| Variable | Offset | What it holds |
|---|---|---|
| `points` | 0x405c4 | the first player's score, a long. A continue starts it from 0 again, plus 1 for each continue so far |
| `score` | | `points` in a game, 0 outside one |
| `ships` | 0x405c2 | the game's own count, with the ship in play: 3 at the start. A lost ship that isn't the last comes off 91 frames after the hit, as the next one arrives |
| `respawn` | 0x406ea | a word that counts down from 90 to 0 over those frames, and starts from 90 as the last ship is lost too; 65535 otherwise |
| `lives` | | `ships`, less one while `respawn` runs: it falls on the hit itself. The HUD draws one icon fewer |
| `bombs` | 0x405c0 | 2 for a new ship |
| `power` | 0x405e4 | the shot's level, seen from 0 to 4. It also drops by one now and then with no ship lost |
| `clears` | 0x3c877 | stages cleared: 8 once the first loop is, 16 at the ending. The attract demos set it too |
| `mode` | 0x3c6d8 | 10 in play, 8 under the short scenes between stages (none in the second loop), 3 at both endings, 4 for the name entry, 5 and 9 before the launch, 0 from power-on and 2 after a game on the title and in the demos |
| `demo` | 0x3c6dc | 1 in the attract demos |
| `music` | 0x3c5c1 | the tune: 1 to 8 a stage's, 9 to 11 a boss's, 12 from its fall, 13 the first ending's, 255 none |
| `boss` | | 1 in play while a boss's tune is on |
| `stage` | | `clears` in a game, 0 outside one |
| `playing` | | `demo` 0 and `mode` 10, 8 or 3: from the launch, through the scenes, GAME OVER and the endings |
| `game_over` | | `playing` with no ship left |
| `cleared` | | `playing` with `clears` 16 |
| `x`, `y` | 0x405a6, 0x405aa | the ship, in pixels of the upright screen, x from the left, y from the bottom |

- **A lost ship comes back in place** and the stage goes on: no checkpoints. `y` is -32 from the hit
  until the next one flies in, but only if there is a next one: it stays where the last ship was
  hit, so find hits by `lives`.
- **An extra ship comes at 600,000 points**, once: with `points` set just under a mark, `ships` went
  from 3 to 4 as it passed 600,000, and not at 200,000 to 500,000; set above it, one came at once
  and none at the marks up to 3,000,000. The proof's whole game can't show it, since it keeps
  setting `ships` to 3.
- **An episode goes through both loops**, 16 stages, about 145,000 frames of random play with the
  ships filled up.
- **`boss` follows the music**: in a whole game a boss's tune came on once in each of the 16 stages
  and stayed until the boss's fall. It starts with the tune, not with the boss, which mostly shows
  within 300 frames. In the 6th and 14th stages its bow comes some 540 to 600 frames after the tune,
  and in the 6th all of it only after some 840.

**What `game.toml` can't hold: `scroll`.** From 0x3c5c0 to 0x42000, where the variables are, the
only word that goes steadily one way through the first four stages counts frames, and goes on in the
boss fights.

**Proof.** `pin` played it all; the test, to stay near 5 minutes, plays the whole game only up to
the second stage's end (`tested`). It reads the HUD off the picture of five random games, each digit
once it has settled for 40 frames: 45,523 score digits, none different from the RAM, none left of
the number, and the ship icons after each of the 10 lost ships that leave some (from 100 frames on,
as the icons go with `ships`). By eye, the pictures of all 18 lost ships of 6 games match, GAME OVER
with them. In the whole game, 243 ships lost, each takes `lives` down by one.

## Reward

A stage +1, a ship -1, and 0.000013 a point: in five whole games of random play with the ships
filled up, the 80 stages paid 50,000 to 275,700 points each, 76,400 in the median, which comes to
1.0. The last stage of each loop pays the most, 177,800 and up.

## Credits

CONTINUE? takes a coin and Start up to 950 frames after GAME OVER, and the ship answers 50 frames
after Start. The game goes on in the same stage with 3 ships.

A run that may reach the ending needs `credits=1`: the env can't yet tell a clear from a GAME OVER
(docs/games.md, "Credits").

## Speed

About 475 frames a second in one training environment on a busy Mac (540 of processor time), where
Gunbird does 2,500. As with Gunbird 2, on the same board, the time goes to emulating the SH-2
(`games/gunbird2/README.md`, "Speed").
