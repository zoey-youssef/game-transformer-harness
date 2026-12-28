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
| `position` | 0x13a0 | how far the stage's own script has come, a 68k long in 1/65536 of a step; back to 0 at a new stage, once at the start of the first and in the fourth stage's fight |
| `fight` | 0x5286 | 1 from about the boss's WARNING (below) until it is beaten or leaves |
| `boss` | | the same in a game, 0 outside it |
| `scroll` | | `position`, but 0 in a fight, at CONTINUE? and outside a game |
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
  so `score` and `stage` count only in a game: a recording that runs through a demo pays for neither. One
  demo is a boss fight, with `fight` 1.

**Proof.** The test reads the HUD off the picture of five random games, each digit once it has settled
for 40 frames: 52,780 score digits, none different from the RAM and none left of the number. 440 of them
can't be read, where the +1 of a bonus drifts over the digit. The ship icons match after each of the 10
lost ships that leave some. It loses two ships from each of 105 places around every stage's end, the
changes of round among them, and `stage` never goes back. By eye, the pictures of 12 lost ships of 4
games match, the 4 GAME OVERs among them.

## The scroll and the bosses

For rewards and readouts, as all RAM.

- **`scroll` changes in every step of 4 frames while the stage goes on**, in the frames the game
  drops too, and not in the scenes after a boss, 300 to 550 frames each. What counts is that it
  changes: the steps are of no fixed length in pixels, and it starts over with every stage.
- **The background doesn't stand still at the bosses.** It goes on, in a loop, in the fights of the
  first four stages, at up to 16 pixels a frame in the first (by the video chip's registers), and
  stands in the fifth's. `position` runs through the fights as well, but for two stops in the fourth
  stage's. So a moving picture is no progress there, and `scroll` is 0 for as long as `boss` is 1.
- **Large enemies on the way** stop neither the stage nor `scroll`, and `boss` stays 0.
- **What doesn't move `scroll`:** the ship, whose way left and right sways the picture (0x13a0 is
  the same on every frame with the d-pad held to either side), and the bombs.
- **`boss` stays 1** through a lost ship, GAME OVER and a continue, as the boss is still there, and
  is 0 once the game is over.
- The word at 0x13a4 looks the same, but goes back to 0 with a lost ship.
- The video chips' own scrolls are copied to 0xe8a to 0xeb8, one word along the stage and one across
  for each layer. Which of them the picture shows changes with the stage, and they run on in the
  fights.

**Proof.** The test plays the whole game, 14 stages, and measures how far the background went in 8
frames, every 50 frames, from the pictures alone. Outside the fights and where one shift explains
the picture, it moved in 1,352 of the 1,412 pairs `scroll` changed between, and in none of the 37 it
didn't. Most of the 60 others are bombs that fill the screen, or the fifth stage's platform, which
hovers with the ship over a moving city; a few more are over that city. One is the plain blue sky
before the second stage's boss, which looks the same for about 120 frames while the stage goes on.
All fights show the same WARNING 36 frames after `boss` turns 1. The sign comes 101 frames before
`boss` in the first stage and 147 in the second, where the stage and `scroll` go on until then, and
within 12 frames of it in the others. 1,193 pairs can't be read: bombs, white screens, layers at
several speeds. Each of the 14 fights is one stretch of `boss`. The last ship lost in each, and the
continue after it, leave it at 1. A person's game, watched the same way through five fights, agrees.

A boss that is never shot at leaves: after 7,900 frames in the first two stages, 9,800, 29,700 and
13,800 in the next three.

## Credits

CONTINUE? takes a coin and Start from the first frame of `game_over` to about 1180 frames later; then the
shot takes a pilot. The game goes on in the same stage and round with 3 ships and the score at 1: its last
digit counts the continues.

A run that may reach the ending needs `credits=1`: the env can't yet tell a clear from a GAME OVER
(docs/games.md, "Credits").
