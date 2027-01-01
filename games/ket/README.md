# Ketsui

Cave's vertical shooter (arcade, 2003, IGS PGM), on FBNeo. This file says where each part of
`game.toml` comes from. The runs that check it are those of every game in `tests/pce_ram.toml`
(docs/games.md, "RAM variables of a PC Engine game", and "Arcade games" there):
`tests/test_pce_ram.py`, with this game's numbers in that table.

## Buttons

- The shot (`b`) has two weapons: **held it is the lock-on**, which slows the ship, **tapped it is the
  wide shot**. In 8,000 protected frames of random play (three seeds) the lock-on scored
  1,905,935 on average and the wide shot 38,000 to 41,000 at 1, 2 or 4 frames on and as many off: the
  points come from the chips that enemies killed by the lock-on leave.
- The bomb (`a`) takes one off `bombs`.
- `y`, the board's third button, fires the wide shot while held (41,639 in the same measurement), so
  a policy needn't tap.

## RAM variables

Offsets in `system_ram`, host-endian 16-bit words: a 68k word is `le` at its even offset, a long is
read with `swap16`, and a byte sits at its address with the last bit flipped. Each but
`started` and `begun`, which other bytes equal, has a search script in `searches/`.

| Variable | Offset | What it holds |
|---|---|---|
| `points` | 0x1a642 | the HUD's number, a binary 68k long; the title and the demos change it too. -1 (4,294,967,295) for a frame of some continues, as the next ship is set up |
| `score` | | `points` in a game, 0 outside it and where `points` is -1 |
| `reserve` | 0x12472 | the ships the HUD draws, 2 at the start; 255 from the frame the last ship is lost, on the title and at the ship select |
| `lives` | | ships with the one in play, 3 at the start, 0 from GAME OVER |
| `bombs` | 0xfec6 | the Bs at the bottom of the screen; 3 with each new ship |
| `started` | 0x122bd | 1 from the start of a game to the end of GAME OVER or the ending, also at the ship select; 0 in the demos and on every other screen |
| `begun` | 0x1243e | 1 once a game is set up, 0 at the ship select before it. A demo sets it too, and leaves it so |
| `demo` | 0x12402 | which demo ran last, 0 to 2; 255 in a game. For 2 frames of a start after a demo the other two are 1 and the rest is still what it left |
| `playing` | | `started`, `begun` and `demo` 255: from the first stage on, and through a continue's select |
| `game_over` | | `reserve` 255 in a game: from the last ship lost until a continue's ship is chosen |
| `area` | 0x12440 | the stage less one, 0 to 4; it goes up when the scene after a boss is over |
| `boss_state` | 0x124a7 | 0 on the way, 1 as a boss comes, 5 in its fight, 133 from its fall to the end of the stage |
| `cleared` | | the boss of stage 5 has fallen, with a ship left |
| `stage` | | `area`, and one more once `cleared`: stages cleared, 0 to 5 |
| `x`, `y` | 0xfea6, 0xfea4 | the ship, in 1/64 of a pixel of the upright screen, x from the left, y from the bottom |

- **A lost ship comes back in place**, a moment later, and the stage goes on: no checkpoints.
- **`stage` rises with the boss beaten**, at the next stage's start; the last rise comes with the fall
  of the last boss.
- **The second loop isn't part of an episode.** A protected game without a continue went on
  into one (the byte 0x12446 turns 1 and `area` starts at 0 again), and one with a continue in stage 5
  showed the ending after the first. An episode ends with the fall of the first loop's last boss either
  way.
- **Extra ships** by score: one at 20,000,000 points and one at 45,000,000, as the title says. The
  test's whole game wins the first.
- **Rank** NORMAL, the set's default, as the title says.
- 0xfedd protects a new ship, counting down from 240: held, the ship is never lost.
- The attract demo loses ships, with `playing` 0.

**Proof.** The test reads the HUD off the picture of five random games: 40,644 score digits, each
once it has settled for 40 frames, none different from the RAM, none left of the number, and the ship
icons after each of the 10 lost ships that leave some. By eye, the pictures after all 15 lost ships of
those games match, CONTINUE? after the last of each with them, and the Bs match `bombs` in 24 of 24
pictures.

**What else people choose.** The second ship and the first one taken with the bomb read right too
(two credits in `choices` in the table). No extra ship can come as the last one goes down: the score
stood still from the frame `game_over` turned 1 in 8 of 8 games.

## Reward

`stage_clear = 1.0`, `life_loss = -1.0`, `score = 0.0000002` (docs/games.md, "Reward").

- **Points**: five whole games of random play with the ship kept alive paid 1,764,591 to 13,856,522
  a stage, a median of 4,807,445 over the 25 stages (`points` in the table), so 0.96 at this weight.
  Stage 1 pays 0.35 to 0.44, stage 5 2.2 to 2.8.
- **Points come from chains of lock-on kills**, so a good player earns many times more, and the wide
  shot alone next to nothing: log `reward_terms`.

## Credits

CONTINUE? takes a coin and Start from the first frame of `game_over` to about 580 frames later
(measured in stage 2); then the shot takes a ship. The game goes on in the same stage with 3 ships
and the score at 0.

A run that may reach the ending needs `credits=1`: the env can't yet tell a clear from a GAME OVER
(docs/games.md, "Credits").

## Speed

About 1,600 frames a second in one process, while other work ran.
