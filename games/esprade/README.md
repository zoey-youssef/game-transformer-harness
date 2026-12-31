# ESP Ra.De.

Cave's vertical shooter (arcade, 1998, Atlus), on FBNeo. This file says where each part of
`game.toml` comes from. The runs that check it are those of every game in `tests/pce_ram.toml`
(docs/games.md, "RAM variables of a PC Engine game", and "Arcade games" there):
`tests/test_pce_ram.py`, with this game's numbers in that table.

## Buttons

- Holding the shot (`b`) keeps it firing. In 8,000 protected frames of random play (three seeds) it
  scored 35,126 on average held, 41,973 tapped 1 frame on and 1 off, 36,810 at 2 and 2, 36,050 at 4
  and 4, 33,683 at 8 and 8.
- `a`, the special weapon, fires one shot at a time.
- **There are no bombs.** `y` holds a barrier that spends the gauge at the bottom of the screen and
  ends in a blast. The gauge isn't mapped.

## RAM variables

Offsets in `system_ram`, host-endian 16-bit words: a 68k word is `le` at its even offset, a long is
read with `swap16`, and a byte sits at its address with the last bit flipped. Each has a search
script in `searches/`.

| Variable | Offset | What it holds |
|---|---|---|
| `points` | 0x22e4 | the score in tens, eight BCD digits in a 68k long; the demos change it too. The HUD's last digit is kept elsewhere and left out |
| `score` | | `points` in a game, 0 outside it |
| `lives` | 0x254e | the hearts left, 3 at the start, 0 from the frame CONTINUE? comes |
| `mode` | 0x240a | 7 in play, 8 at CONTINUE?, others on the title, in the demos and the rankings |
| `playing` | | `mode` 7 or 8 |
| `game_over` | | `mode` 8 with no heart left |
| `boss_down` | 0x2409 | not 0 from a boss's fall to the end of its stage |
| `area` | 0x25a6 | stages passed, 0 to 5; it goes up once the results are over |
| `cleared` | | the last boss is down |
| `stage` | | `area`, and one more once `cleared`: stages cleared, 0 to 6 |
| `x`, `y` | 0x270e, 0x270c | the character, in 1/64 of a pixel of the upright screen, x from the left, y from the bottom |

- **A heart is a ship**: a hit takes one, and the character comes back in place. `lives` falls as it
  does, about 85 frames after the hit; the HUD's heart goes with the hit. So a lost ship's reward
  comes that much late.
- **`score` may read too low for one frame**, when the frame ends between a digit and its carry
  (237,900, then 237,010, then 238,010): in whole games of about 120,000 frames 1 to 25 times. No
  byte of the RAM has the whole score on such a frame. `score_can_dip`
  in `[reward]` has the reward wait a step to tell such a drop from a new game (docs/games.md,
  "Reward"). A dip on an episode's last step leaves that step's points unpaid.
- **The character decides the order of the first three stages**: the first one's are 0, 1, 2, the
  second's 1, 2, 0 and the third's 2, 0, 1. 0x2566 says which stage it is, so it isn't `stage`.
  `area` went from 0 to 5 in order in six whole games, two with each of these characters.
- **The last boss** is fought at the end of the sixth stage; the ending comes 3,660 frames after its
  fall. There is no second loop.
- **The ending pays a large bonus**, which an episode leaves out: 3,109,550 points as `cleared` turned
  1 were 9,209,550 159 frames later. So a cleared game's score is far below what the game shows, which
  matters when it is compared with people's.
- **Extra ships** by score: a heart at 4,000,000 points and one at 8,000,000, as the title says. The
  first was seen with the score set just below it; the test's whole game ends at 3,435,240.
- **Rank** NORMAL, the set's default, as the title says.
- 0x2749 protects a new ship, counting down from 240: held, no heart is lost.
- The attract demos lose hearts, with `playing` 0.

**Proof.** The test reads the HUD off the picture of five random games: 21,357 score digits, each
once it has settled for 40 frames, none different from the RAM (30 behind something), none left of
the number, and the hearts after each of the 10 lost ones that leave some. By eye, the hearts in the
pictures after all 15 lost ones of those games match, CONTINUE? after the last of each with them. The test leaves
about 210 frames around each lost heart unread: `lead`, as the HUD's heart goes first, and the 120
after it.

## Reward

`stage_clear = 1.0`, `life_loss = -1.0`, `score = 0.0000018` (docs/games.md, "Reward").

- **Points**: five whole games of random play with the ship kept alive paid 265,230 to 1,435,140 a
  stage, a median of 542,505 over the 30 stages (`points` in the table), so 0.98 at this weight.
  Stage 1 pays 0.48 to 0.60.
- **The special weapon multiplies the points** of what the shot then kills, which random play hardly
  uses, so a good player earns many times more: log `reward_terms`.

## Credits

CONTINUE? takes a coin and Start from the first frame of `game_over` to about 1,180 frames later;
then the shot takes a character. The game goes on in the same stage with 3 hearts and the score at
0.

A run that may reach the ending needs `credits=1`: the env can't yet tell a clear from a GAME OVER
(docs/games.md, "Credits").

## Speed

About 3,500 frames a second in one process, while other work ran.
