# V-V (Grind Stormer)

Toaplan's vertical shooter (arcade, 1993, Toaplan GP9001), on FBNeo, as the Japanese version of
Grind Stormer, with a bar of upgrades in place of its bombs. This file says where each part of
`game.toml` comes from. The runs that check it are those of every game in `tests/pce_ram.toml`
(docs/games.md, "RAM variables of a PC Engine game", and "Arcade games" there):
`tests/test_pce_ram.py`, with this game's numbers in that table.

## Buttons

- The shot (`b`) fires while held. Tapping scores less: in 8,000 protected frames of random
  play (six seeds) the shot held scored 31,251 on average, tapped 1 frame on and 1 off 23,286, 2 and
  2 22,698, 4 and 4 21,875, 8 and 8 22,058.
- `a` takes the upgrade lit on the bar. Each item moves the light one place on.

## RAM variables

Offsets in `system_ram`, host-endian 16-bit words: a 68k word is `le` at its even offset, a long is
read with `swap16`, and a byte sits at its address with the last bit flipped. Each but
`loops`, which is 0 in all the savestates a search may use, has a search script in `searches/`.

| Variable | Offset | What it holds |
|---|---|---|
| `points` | 0x42e | the score, eight BCD digits in a 68k long; the demos score too |
| `score` | | `points` in a game, 0 outside it |
| `ships` | 0x63a | the ships with the one in play. One comes off 128 frames after the hit, once the explosion is over |
| `hit` | 0x5ec | 1 while the ship's sprites are the explosion's (5; 3 while it flies), from the hit until `ships` falls |
| `lives` | | `ships`, one less from the hit on: 3 at the start. The last ship counts until `ships` is 0 |
| `mode` | 0x5dc | 4 in a game, and on the title with a coin in; 7 from CONTINUE? on, after a continue too; 1, 2, 3 and 5 elsewhere |
| `phase` | 0x5de | 32 in play, 179 from the last ship lost, 48 at CONTINUE?, 0 outside a game |
| `area` | 0x644 | the stages cleared in this loop, 0 to 5, and 6 once the bonus after the last one is counted |
| `loops` | 0x642 | the loops done |
| `playing` | | `mode` 4 or 7 with `phase` not 0 |
| `game_over` | | `ships` 0 in a game with `phase` not 32: until a continue |
| `cleared` | | `area` 6 in a game, and all of the second loop |
| `stage` | | the stages cleared, over the loops |
| `x`, `y` | 0x5ea, 0x5e8 | the ship, in 1/128 of a pixel of the upright screen, x from the left, y from the bottom |

- **A lost ship goes back** to the start of its part of the stage.
- **The ending**: ALL STAGES CLEAR and a bonus count over the sixth stage's end, then `cleared`, and
  about 660 frames later a second loop. There is no staff roll between them.
- **The end of the second loop** puts `ships` to 0 in play, and then the score gains 5,000,000 and
  `stage` goes to 12. `phase` stays 32, so `game_over` turns 1 only 3,360 frames later, when GAME OVER
  comes: the players don't rewind either. An episode ends at the first loop's clear, long before, but
  in a recording that goes on so far the reward pays one ship there, and two if it was the last.
- **Extra ships** by score: at 300,000 and 800,000, as the DIP switch says. Points still come in
  during the explosion, so the last ship's can bring one, and then the game goes on. That ship and
  the extra one cancel out: `lives` stays at 1, and nothing is paid.
- **No bombs variable**: this version has none.
- **0x60e keeps the ship alive** at 255; it counts down after a new ship. **0x5e3 at 0 only looks
  like it**: the ship can't be hit, but the boss of the second stage never falls.
- **Rank**: the DIP switch is at B, normal. The rank isn't mapped.
- The attract demo loses no ship, and `playing` is 0 in it.

**Proof.** The test reads the HUD off the picture of five random games: 27,199 score digits, each
once it has settled for 40 frames, none different from the RAM, none left of the number, and the
ships after each of the 10 lost ones that leave some, 300 frames after the loss. 41 ships lost
around the ends of the stages change nothing but `lives`, and so do 41 continues, each back in the
same stage.
`choices` in the table adds a game started with a coin during the demo, and the extra ship won as
the last one goes down. The test plays the first two stages; the whole game was played when its
numbers were measured.

## Reward

`stage_clear = 1.0`, `life_loss = -1.0`, `score = 0.0000048` (docs/games.md, "Reward").

- **Points**: three whole games of random play with the ship kept alive paid 47,810 to 749,120 a
  stage, a median of 207,670 over the 18 stages (`points` in the table), so 1.00 at this weight. The
  last stage paid over 500,000 each time, so about 3.
- Log `reward_terms`.

## Credits

CONTINUE? takes a coin and Start. A score that ranks asks for a name first: Start ends that, and
does nothing at CONTINUE? without a coin. The game goes on from the start of that part of the stage
with three ships. The score starts again from the number of continues: 1 after the first.

A run that may reach the ending needs `credits=1`: the env can't yet tell a clear from a GAME OVER
(docs/games.md, "Credits").

## Speed

About 3,700 frames a second in one process, while other work ran.
