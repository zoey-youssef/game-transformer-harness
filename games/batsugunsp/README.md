# Batsugun Special Version

Toaplan's vertical shooter (arcade, 1993) in its later version, on FBNeo, with the ROM set of `batsugun`
as its parent. This file says where each part of `game.toml` comes from. The runs that check it are those
of every game in `tests/pce_ram.toml` (docs/games.md, "RAM variables of a PC Engine game", and "Arcade
games" there): `tests/test_pce_ram.py`, with this game's numbers in that table.

## Buttons

- The shot (`b`) fires one burst when pressed and nothing while held: **it has to be tapped, and fast**.
- The third button (`y`, `aux1`) does fire on while held, and is as good as the fastest tapping. The
  original has nothing there.
- The bomb (`a`) takes one off `bombs`.

What each way of firing brings, in eight random runs with the ship protected: the points after 8,000
frames, and the frame the first stage ends at, sooner when its boss is beaten sooner (mean ± standard
deviation).

| Frames pressed / let go | Points | First stage over |
|---|---|---|
| third button held | 106,000 ± 8,000 | 6,611 ± 399 |
| shot 1 / 1 | 101,000 ± 13,500 | 6,811 ± 762 |
| shot 2 / 2 | 91,100 ± 14,500 | 7,506 ± 727 |
| shot 4 / 4 | 68,700 ± 18,300 | 8,750 ± 731 |
| shot 2 / 6 | 67,100 ± 15,700 | 8,906 ± 1,239 |
| shot held | 24,200 ± 3,800 | 12,250 ± 2 |
| no button | 3,900 ± 1,100 | 12,363 |

## RAM variables

Offsets in `system_ram`, host-endian 16-bit words, as in `games/batsugun`, whose map holds here but for
the rounds. Each has a search script in `searches/`.

| Variable | Offset | What it holds |
|---|---|---|
| `score_bcd` | 0x1096 | the HUD's number, eight BCD digits in a 68k long; it stops at 99,999,990 |
| `score` | | the same in a game, 0 outside it |
| `lives` | 0x139a | ships with the one in play, 3 at the start, 0 from the frame the last is lost; the HUD draws one icon fewer |
| `bombs` | 0x1414 | the HUD's; 3 with a new ship |
| `round` | 0x13a8 | the round, 0 to 3 |
| `area` | 0x13aa | the stage's place in its round, 0 to 4; 5 at the ending |
| `stage` | | stages passed in all, from both: 0 to 14; 0 outside a game |
| `mode` | 0x11fc | 7 in play, 8 at CONTINUE? and GAME OVER, others on the title, in the demo and the rankings |
| `playing` | | `mode` 7 or 8 |
| `game_over` | | `mode` 8 with no ship left, before the ending |
| `cleared` | | `area` 5 in a game |
| `x`, `y` | 0x13fa, 0x13f8 | the ship, in 1/128 of a pixel of the upright screen, x from the left, y from the bottom |

- **Four rounds, each a stage shorter**: the first has five stages, and the next ones begin at the second,
  third and fourth of them. After the fifth, `area` falls back to where the round begins on the frame
  `round` rises, so `area` alone would lose three stages' reward and look like going back. With 4, 7 and 9
  added in the later rounds, `stage` goes up by one each time.
- **The ending comes after the fourth round only**, at `stage` 14.
- **`stage` counts stages passed, not bosses beaten**: with the ship protected and never firing it still
  rises, at frames 12363, 24404, 39377, 81803 and 108693 in the first round, against 7931, 20276, 30620,
  54875 and 75555 in the test's whole game. The fifth stage brings that ship about 3,300,000 points as it
  ends, in each of the three rounds watched to there.
- **A lost ship comes back in place**, a moment later, and the stage goes on: no checkpoints.
- 0x141f protects the ship while it isn't 0. The test's whole game holds it, and loses no ship.
- The attract demos have `mode` 0 to 5, and `playing` 0 with it. They score and move `area` all the same,
  so `score` and `stage` count only in a game: a recording that runs through a demo pays for neither.
- **Not mapped**: a boss flag and the scroll.

**Proof.** The test reads the HUD off the picture of five random games, each digit once it has settled
for 40 frames: 52,780 score digits, none different from the RAM and none left of the number. 440 of them
can't be read, where the +1 of a bonus drifts over the digit. The ship icons match after each of the 10
lost ships that leave some. It loses two ships from each of 105 places around every stage's end, the
changes of round among them, and `stage` never goes back. By eye, the pictures of 12 lost ships of 4
games match, the 4 GAME OVERs among them.

## Credits

CONTINUE? takes a coin and Start from the first frame of `game_over` to about 1180 frames later; then the
shot takes a pilot. The game goes on in the same stage and round with 3 ships and the score at 1: its last
digit counts the continues.

A run that may reach the ending needs `credits=1`: the env can't yet tell a clear from a GAME OVER
(docs/games.md, "Credits").
