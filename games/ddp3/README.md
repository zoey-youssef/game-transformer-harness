# DoDonPachi III

Cave's vertical shooter (arcade, 2002, IGS PGM), known as DoDonPachi Dai-Ou-Jou, on FBNeo. This
file says where each part of `game.toml` comes from. The runs that check it are those of every game in
`tests/pce_ram.toml` (docs/games.md, "RAM variables of a PC Engine game", and "Arcade games" there):
`tests/test_pce_ram.py`, with this game's numbers in that table.

## Buttons

- The shot (`b`) has two weapons: **held it is the laser**, which slows the ship, **tapped it is the
  wide shot**. In 8,000 protected frames of random play (three seeds) the laser scored 549,926 on
  average, the shot tapped 1 frame on and 1 off 756,213, 2 and 2 845,390, 4 and 4 856,583, 8 and 8
  781,220.
- The bomb (`a`) takes one off `bombs`.
- `y`, the board's third button, fires the wide shot while held (756,423 in the same measurement), so
  a policy needn't tap.

## RAM variables

Offsets in `system_ram`, host-endian 16-bit words: a 68k word is `le` at its even offset, a long is
read with `swap16`, and a byte sits at its address with the last bit flipped. Each but
`started` and `begun`, which other bytes equal, has a search script in `searches/`.

| Variable | Offset | What it holds |
|---|---|---|
| `points` | 0x1b436 | the score in tens, eight BCD digits in a 68k long; the title and the demos change it too. The HUD's last digit is kept elsewhere and left out; 0x1b43e is a copy |
| `score` | | `points` in a game, 0 outside it |
| `reserve` | 0x13270 | the ships the HUD draws, 2 at the start; 255 from the frame the last ship is lost, on the title and at the ship and doll selects |
| `lives` | | ships with the one in play, 3 at the start, 0 from GAME OVER |
| `bombs` | 0x105c9 | the lit Bs at the bottom of the screen; the dark ones are places for more, one more with each lost ship |
| `started` | 0x13019 | 1 from the start of a game to the end of GAME OVER or the ending, also at the ship select; 0 in the demos and on every other screen |
| `begun` | 0x13242 | 1 once a game is set up, 0 at the ship select before it. A demo sets it too, and leaves it so |
| `setup` | 0x132bd | 16 in the demos and at the ship select before a game, 17 in one, with either ship and any doll. For 3 frames of a start after a demo the other two are 1 and the rest is still what it left |
| `playing` | | `started`, `begun` and `setup` not 16: from the first stage on, and through a continue's select; but 0 while `cleared` |
| `game_over` | | `reserve` 255 in a game: from the last ship lost until a continue's ship is chosen. The doll select before a game has it too |
| `area` | 0x13244 | the stage less one, 0 to 4; it goes up when the scene after a boss is over |
| `boss_state` | 0x132ab | 0 on the way, 5 as a boss comes, 23 in its fight, 215 as it falls, 207 under the results |
| `cleared` | | the boss of stage 5 has fallen, with a ship left |
| `stage` | | `area`, and one more once `cleared`: stages cleared, 0 to 5 |
| `x`, `y` | 0x105a8, 0x105a6 | the ship, in 1/64 of a pixel of the upright screen, x from the left, y from the bottom |

- **A lost ship comes back in place**, a moment later, and the stage goes on: no checkpoints.
- **`stage` rises with the boss beaten**, at the next stage's start; the last rise comes with the fall
  of the last boss.
- **The second loop isn't part of an episode.** After the last boss's results the game counts the
  ships left down as a bonus, one every 49 frames. `playing` is 0 there, so that the apps don't take
  it for lost ships and rewind (docs/human-play.md, "Rewind"). Then it
  asks whether to go on (the byte 0x1324a turns 1 and `area` starts at 0 again). An episode ends with
  the fall of the first loop's last boss, before all of that.
- **Extra ships** by score: the test's whole game wins one at 10,000,000 points, and no other up to
  its 27,655,980.
- **Settings**: the set's defaults (`ddp3_defaults.nv`).
- 0x105e3 protects a new ship, counting down from 240. Written every 20 frames it keeps the ship, but
  not always: something in stage 5 clears it between two writes, and one whole game lost three ships
  there. The test's games lose none.
- The attract demo loses ships, with `playing` 0.

**Proof.** The test reads the HUD off the picture of five random games: 46,339 score digits, each
once it has settled for 40 frames, none different from the RAM, none left of the number, and the ship
icons after each of the 10 lost ships that leave some. By eye, the pictures after all 15 lost ships of
those games match, CONTINUE? after the last of each with them, and the Bs match `bombs` in 24 of 24
pictures.

**What else people choose.** Each of the two ships with each of the three dolls reads right too (two
credits in `choices` in the table). No extra ship can come as the last one goes down: the score
stood still from the frame `game_over` turned 1 in 8 of 8 games.

## Reward

`stage_clear = 1.0`, `life_loss = -1.0`, `score = 0.0000002` (docs/games.md, "Reward").

- **Points**: five whole games of random play with the ship kept alive paid 879,090 to 16,925,220 a
  stage, a median of 5,445,600 over the 25 stages (`points` in the table), so 1.09 at this weight.
  Stage 1 pays 0.18 to 0.34, stage 3, the best, 2.2 to 3.4.
- **Chains multiply the points**, and random play hardly chains. A player who does earns many times
  more, so the term grows with skill: log `reward_terms`.

## Credits

CONTINUE? takes a coin and Start from the first frame of `game_over` to about 600 frames later
(measured in stage 2); then the shot takes a ship and a doll. The game goes on in the same stage
with 3 ships and the score at 0.

A run that may reach the ending needs `credits=1`: the env can't yet tell a clear from a GAME OVER
(docs/games.md, "Credits").

## Speed

About 1,700 frames a second in one process, while other work ran.
