# Tengai

Psikyo's horizontal shooter (arcade, 1996), the sequel to Samurai Aces, the World set
(`tengai.zip`), on FBNeo. This file says where each part of `game.toml` comes from. The runs that
check it are those of every game in `tests/pce_ram.toml` (docs/games.md, "RAM variables of a PC
Engine game", and "Arcade games" there): `tests/test_pce_ram.py`, with this game's numbers in that
table.

`[content]` leaves out `4.u59`, the program of the board's protection chip. FBNeo lists it as
optional and imitates the chip without it, and a set may lack it, as the one tested here does.

## Buttons

- The shot (`b`) **fires once a press, so it has to be tapped**; held for a while and let go, it is
  a charge attack. Over 6,000 frames of random play with the ships filled up, three seeds, it scored
  200 to 400 points held throughout, 9,800 to 52,900 tapped at rates from 1 frame on and 1 off to 8
  and 8, and 1,400 to 17,200 held 20 to 120 frames and let go for 2.
- The bomb (`a`) takes one off `bombs`.

## Reset

Coin, Start and the first character. The d-pad and both buttons first answer 290 frames after the
character is taken, and the reset ends there.

## RAM variables

Offsets in `system_ram`, host-endian 16-bit words: a 68k word is `le` at its even offset, a long is
read with `swap16`, and a byte sits at its address with the last bit flipped. Each plain variable
has a search script in `searches/`.

| Variable | Offset | What it holds |
|---|---|---|
| `points` | 0x344c | the first player's score, a long. Each continue adds 1, as in Gunbird |
| `score` | | `points` in a game, 0 outside one |
| `ships` | 0x3470 | the game's own count, with the ship in play: 3 at the start. A lost ship that isn't the last comes off 89 frames after the hit, as the next one arrives |
| `ship_state` | 0x346e | 17 in play, 1 from a hit to the next ship and as the character leaves a beaten stage, 65 as a new one flies in, 69 and 5 once the last is lost |
| `lives` | | `ships`, less one from the hit to the next ship: `ship_state` 1 with `x` -16, in play. The HUD draws one icon fewer |
| `bombs` | 0x3474 | 2 for a new ship |
| `power` | 0x3496 | the shot's level: 0 for a new ship, one more for each P |
| `area` | 0x45b0 | stages cleared, but late in the first loop, where it goes up as the scene after a stage ends, and one step back at that loop's ending |
| `phase` | 0x45b4 | a word: 1 in play, 2 under the scenes between stages, 64 at the first loop's ending, 512 at the second's, 256 in the rankings, 4 on the title, 8 in the demos, 16 and 32 before the launch |
| `scene` | 0x4674 | a word: 0 in play, 65535 while the screen shows something else, 5 as CONTINUE? counts, 1 on the title |
| `stage_state` | 0x45bc | a word: 1 in play, 2048 as the character flies off once the boss has fallen, 0 under the scene after it, 1024 as the next stage begins |
| `stage` | | stages cleared: `area`, and one more in the scenes that it is late for. 7 as the first loop ends, 14 at the ending |
| `playing` | | `phase` 1, 2, 64 or 512: from the launch, through the scenes, GAME OVER and the endings |
| `game_over` | | `playing` with no ship left |
| `cleared` | | `phase` 512 |
| `x`, `y` | 0x3434, 0x3430 | the ship, in pixels of the screen, x from the left, y from the top; -16 and 64 from every hit, the last ship's too, until the next flies in |

- **A lost ship comes back in place** and the stage goes on: no checkpoints.
- **`lives` needs `x`.** The character leaves every beaten stage with the same `ship_state` as after
  a hit, but flies off to the right; without `x` each stage would end with a lost ship.
- **An extra ship comes at 600,000 points**, once: with `points` set just under a mark, `ships` went
  from 3 to 4 as it passed 600,000, and not at 200,000 to 500,000 or at marks from 800,000 to
  3,000,000. The proof's whole game can't show it, since it keeps setting `ships` to 3.
- **An episode goes through both loops**, 14 stages, about 96,000 frames of random play with the
  ships filled up.

**What `game.toml` can't hold: whether a boss is there.** Over the 14 stages of a whole game, read
every 64 frames, no byte of the work RAM takes one value when the boss comes and keeps it until its
fall, in every stage. There is no `scroll` either.

**Proof.** The test reads the HUD off the picture of five random games, each digit once it has
settled for 40 frames: 51,828 score digits, none different from the RAM, none left of the number,
and the ship icons after each of the 10 lost ships that leave some (from 100 frames on, as the icons
go with `ships`). By eye, the pictures of all 18 lost ships of 6 games match, GAME OVER with them.
In the whole game, 154 ships lost, each takes `lives` down by one. In another, every one of the 159
falls of `lives` came with the game's countdown to the next ship.

## Reward

A stage +1, a ship -1, and 0.000012 a point: in five whole games of random play with the ships
filled up, the 70 stages paid 44,100 to 118,200 points each, 86,000 in the median, which comes to
1.0.

## Credits

CONTINUE? takes a coin and Start from 45 to 880 frames after GAME OVER, and the character answers
187 frames after Start. The game goes on in the same stage with 3 ships and the score kept.

A run that may reach the ending needs `credits=1`: the env can't yet tell a clear from a GAME OVER
(docs/games.md, "Credits").

## Speed

About 1,250 frames a second in one training environment on a busy Mac, where Gunbird does 2,500:
FBNeo's skips of its wait loops (docs/cores.md, "Wait loops") have no entry for this game, and it
isn't in `gtharness.cores.HIDES_FRAMES`.
