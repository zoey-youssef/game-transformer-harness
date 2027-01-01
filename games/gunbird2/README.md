# Gunbird 2

Psikyo's vertical shooter (arcade, 1998), on its SH-2 board and FBNeo (`gunbird2.zip`). This file
says where each part of `game.toml` comes from. The runs that check it are those of every game in
`tests/pce_ram.toml` (docs/games.md, "RAM variables of a PC Engine game", and "Arcade games" there):
`tests/test_pce_ram.py`, with this game's numbers in that table.

It runs as International Ver B, FBNeo's default. 6,000 frames of the same random play score the same
all along as International Ver A and as the Japanese version.

## Buttons

- The shot (`b`) **has to be tapped, or held and let go** for the Super Shot, which takes from the
  power gauge. Over 6,000 frames of random play with the ships filled up, three seeds, it scored
  nothing held throughout, 22,700 to 33,100 tapped at any rate from 1 frame on and 1 off to 8 and 8,
  and 24,800 to 45,300 held 60 frames and let go for 2.
- The bomb (`a`) takes one off `bombs`.
- The third button (`y`) is a melee attack, which takes from the power gauge too.

## Reset

Coin, Start and the first character. The d-pad first answers 101 frames after the character is taken
and the three buttons within 10 more, and the reset ends there.

## RAM variables

Offsets in `system_ram`, host-endian 32-bit words: an SH-2 long is `le` at its address, a word `le`
at its address with the bit of 2 flipped, a byte at its address with the last two flipped. Each
plain variable has a search script in `searches/`.

| Variable | Offset | What it holds |
|---|---|---|
| `points` | 0x85230 | the first player's score, a long. A continue starts it from 0 again, plus 1 for each continue so far |
| `score` | | `points` in a game, 0 outside one |
| `ships` | 0x8522e | the game's own count, with the ship in play: 3 at the start. A lost ship that isn't the last comes off 91 frames after the hit, as the next one arrives |
| `respawn` | 0x8537e | a word that counts down from 90 to 0 over those frames, and starts from 90 as the last ship is lost too; 65535 otherwise |
| `lives` | | `ships`, less one while `respawn` runs: it falls on the hit itself. The HUD draws one icon fewer |
| `bombs` | 0x8522c | 2 for a new ship |
| `power` | 0x85258 | the shot's level, 0 to 3 |
| `clears` | 0x7cac3 | stages cleared: 7 once the first loop is, 14 at the ending. It stays on the title until a demo starts |
| `mode` | 0x7c944 | 10 in play, 8 under the scenes between stages, 3 at both endings, 4 for the name entry, 2 on the title and in the demos, 5 and 9 before the launch |
| `demo` | 0x7c948 | 1 in the attract demos |
| `music` | 0x7c832 | the tune: 4, 9 and 11 a boss's, 14 from its fall, 1 to 3, 5 to 8 and 10 a stage's, 16, 17 and 22 the first ending's, 255 none |
| `boss` | | 1 in play while a boss's tune is on |
| `stage` | | `clears` in a game, 0 outside one |
| `playing` | | `demo` 0 and `mode` 10, 8 or 3: from the launch, through the scenes, GAME OVER and the endings |
| `game_over` | | `playing` with no ship left |
| `cleared` | | `playing` with `clears` 14 |
| `x`, `y` | 0x85212, 0x85216 | the ship, in pixels of the upright screen, x from the left, y from the bottom |

- **A lost ship comes back in place** and the stage goes on: no checkpoints. `y` is -32 from the hit
  until the next one flies in, but only if there is a next one: it stays where the last ship was
  hit, so find hits by `lives`.
- **An extra ship comes at 600,000 points**, once: with `points` set just under a mark, `ships` went
  from 3 to 4 as it passed 600,000, and not at 200,000 to 500,000. The proof's whole game can't show
  it, since it keeps setting `ships` to 3.
- **An episode goes through both loops**, 14 stages, about 137,000 frames of random play with the
  ships filled up. Another word (0x7c9bc) counts the stages too, but goes up some 160 frames after
  `clears`, and not at the ending.

- **`boss` follows the music**: in a whole game a boss's tune came on once in each of the 14 stages
  (in the 7th and 14th, two one after the other) and stayed until the boss's fall. It starts with
  the tune, not with the boss: in the first loop it is on through the talk before the fight.

**What `game.toml` can't hold: `scroll`.** From 0x7c800 to 0x85900, where the variables are, the
only words that go steadily one way through the first three stages count frames, and go on in the
boss fights.

**Proof.** `pin` played it all; the test, to stay near 5 minutes, plays the whole game only up to
the second stage's end (`tested`). It reads the HUD off the picture of five random games, each digit
once it has settled for 40 frames: 52,230 score digits, none different from the RAM, none left of
the number, and the ship icons after each of the 10 lost ships that leave some (from 100 frames on,
as the icons go with `ships`). By eye, the pictures of all 18 lost ships of 6 games match, GAME OVER
with them. In the whole game, 215 ships lost, each takes `lives` down by one.

## Reward

A stage +1, a ship -1, and 0.000011 a point: in five whole games of random play with the ships
filled up, the 70 stages paid 65,000 to 728,100 points each, 90,700 in the median, which comes to
1.0. The last stage pays far more, 581,600 to 728,100.

## Credits

CONTINUE? takes a coin and Start from 1 to 980 frames after GAME OVER, and the ship answers 41
frames after Start. The game goes on in the same stage with 3 ships.

A run that may reach the ending needs `credits=1`: the env can't yet tell a clear from a GAME OVER
(docs/games.md, "Credits").

## Speed

About 605 frames a second in one training environment on a busy Mac, where Gunbird does 2,500: three
quarters of the time goes to emulating the SH-2. The board's driver has a "Speed Hacks" switch, off
here as by default. With it on, 3,600 frames of one random run took about half the work, with the
same pictures and work RAM; its sound and savestates weren't compared.
