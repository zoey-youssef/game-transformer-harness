# Espgaluda

Cave's vertical shooter (arcade, 2003, IGS PGM), on FBNeo. This file says where each part of
`game.toml` comes from. The runs that check it are those of every game in `tests/pce_ram.toml`
(docs/games.md, "RAM variables of a PC Engine game", and "Arcade games" there):
`tests/test_pce_ram.py`, with this game's numbers in that table.

## Buttons

- The shot (`b`) has two weapons: **held it is the laser**, which slows the character, **tapped it
  is the wide shot**. In 8,000 protected frames of random play (three seeds) the laser scored
  217,700 on average, the shot tapped 1 frame on and 1 off 123,396, 2 and 2 112,210, 4 and 4
  109,660, 8 and 8 81,716.
- `x` fires the wide shot while held (122,393 in the same measurement).
- `a` turns the awakening on and off, which slows the bullets and spends the green gems.
- **There are no bombs.** `y` holds a barrier that spends the gauge at the bottom of the screen and
  ends in a beam. The gauge and the gems aren't mapped.

## RAM variables

Offsets in `system_ram`, host-endian 16-bit words: a 68k word is `le` at its even offset, a long is
read with `swap16`, and a byte sits at its address with the last bit flipped. Each but
`started` and `begun`, which other bytes equal, has a search script in `searches/`.

| Variable | Offset | What it holds |
|---|---|---|
| `points` | 0x1b582 | the score in tens, a binary 68k long; the demos change it too. -1 (42,949,672,950 with the scale) from the character select to the end of the opening |
| `score` | | `points` in a game, 0 outside it |
| `reserve` | 0x139d6 | the HUD's hearts less one, 2 at the start; 255 from the frame the last is lost |
| `asking` | 0x139f4 | 1 from CONTINUE? until a continue or the end of GAME OVER |
| `lives` | | the hearts left, 3 at the start. The last one counts until CONTINUE? |
| `started` | 0x1354f | 1 from the start of a game to the end of GAME OVER or the ending, also at the character select; 0 in the demos and on every other screen |
| `begun` | 0x1399c | 1 once a game is set up, 0 at the character select before it. A demo sets it too, and leaves it so |
| `demo` | 0x136d0 | which demo ran last, 0 to 2; 255 in a game. For 2 frames of a start after a demo the other two are 1 and the rest is still what it left |
| `playing` | | `started`, `begun`, `demo` 255, and a score: not in the opening, where `reserve` is set up twice |
| `game_over` | | `reserve` 255 and `asking` in a game: from CONTINUE?, 66 frames after the last heart is lost, until a continue's character is chosen |
| `area` | 0x1399e | the stage less one, 0 to 5, and 6 from the start of the ending; it goes up after the scene at a boss's fall |
| `cleared` | | `area` 6 |
| `stage` | | `area` in a game: stages cleared, 0 to 6 |
| `x`, `y` | 0xee9a, 0xee98 | the character, in 1/64 of a pixel of the upright screen, x from the left, y from the bottom |

- **A heart is a ship**: a hit takes one, and the character comes back in place.
- **The ending** starts 864 frames after the last boss's fall. The random game that got there went
  into no second loop.
- **Extra ships** by score: a heart at 4,000,000 points and one at 14,000,000, as the title says.
  The test's whole game wins both.
- **The last heart isn't gone on the hit** but when CONTINUE? comes up: in 6 of 16 games with the
  score 10 points below 4,000,000 at that hit, the extra heart still came and the game went on. The
  two cancel out: `lives` stays at 1, and nothing is paid.
- **Rank** NORMAL, the set's default, as the title says.
- 0xeece protects a new ship, counting down from 240: held, no heart is lost.
- The attract demo loses hearts, with `playing` 0.

**Proof.** The test reads the HUD off the picture of five random games: 51,567 score digits, each
once it has settled for 40 frames, none different from the RAM, none left of the number, and the
hearts after each of the 10 lost ones that leave some, under a boss's bar too, which pushes them 16
rows down. By eye, the hearts in the pictures after all 15 lost ones of those games match, CONTINUE?
after the last of each with them. `choices` in the table adds the other two characters and that extra
heart.

## Reward

`stage_clear = 1.0`, `life_loss = -1.0`, `score = 0.0000004` (docs/games.md, "Reward").

- **Points**: five whole games of random play with the ship kept alive paid 414,170 to 4,868,750 a
  stage, a median of 2,446,395 over the 30 stages (`points` in the table), so 0.98 at this weight.
  Stage 1 pays 0.17 to 0.18, stage 6 1.5 to 1.9.
- **The awakening multiplies the points**, and random play turns it on and off blindly. A player who
  uses it well earns many times more: log `reward_terms`.

## Credits

CONTINUE? takes a coin and Start as soon as `game_over` is 1 and for about 1,910 frames (one
of the frames tried, 874, was refused; the script waits 60); then the shot takes a character. The
game goes on in the same stage with 3 hearts and the score at 0.

A run that may reach the ending needs `credits=1`: the env can't yet tell a clear from a GAME OVER
(docs/games.md, "Credits").

## Speed

About 900 frames a second in one process, while other work ran.
