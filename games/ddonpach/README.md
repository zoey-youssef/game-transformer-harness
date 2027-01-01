# DoDonPachi

Cave's vertical shooter (arcade, 1997), on FBNeo. This file says where each part of `game.toml`
comes from. The runs that check it are those of every game in `tests/pce_ram.toml` (docs/games.md,
"RAM variables of a PC Engine game", and "Arcade games" there): `tests/test_pce_ram.py`, with this
game's numbers in that table.

## Buttons

- The shot (`b`) has two weapons: **held it is the laser**, which slows the ship, **tapped it is the
  wide shot**. Tapping from 1 frame on and 1 off to 4 and 4 gives the shot's full stream; 8 and 8 is
  weaker.
- The bomb (`a`) takes one off `bombs`.

## RAM variables

Offsets in `system_ram`, host-endian 16-bit words: a 68k word is `le` at its even offset, a long is
read with `swap16`, and a byte sits at its address with the last bit flipped. Each has a search
script in `searches/`.

| Variable | Offset | What it holds |
|---|---|---|
| `points` | 0x161e | the score in tens, eight BCD digits in a 68k long. The HUD's last digit, which counts the continues, is kept elsewhere and left out |
| `score` | | `points` in a game, 0 outside it: the demos score too |
| `lives` | 0x1964 | ships with the one in play, 3 at the start, 0 from the frame the last is lost; the HUD draws one icon fewer |
| `bombs` | 0x2cb1 | the HUD's yellow Bs. There are 3 places for them at the start and one more with each lost ship |
| `area` | 0x1978 | areas cleared, 0 to 6; 6 once AREA 6 is |
| `stage` | | `area` in a game, 0 outside it |
| `mode` | 0x17a6 | 7 in play, 8 at CONTINUE?, others on the title, in the demos and the rankings |
| `playing` | | `mode` 7 or 8 |
| `game_over` | | `mode` 8 with no ship left |
| `cleared` | | `area` 6 in play |
| `layer` | 0x13bc | how far the front layer has moved, in pixels, 0 to 511 over and over; 0x13c8 is a copy |
| `boss_state` | 0x182f | not 0 from the end of the boss's WARNING until the area's results are over |
| `boss_down` | 0x182e | not 0 from the boss's fall until then |
| `boss` | | 1 from the end of the WARNING, as the sign bursts, to the fall |
| `scroll` | | `layer`, but 0 while `boss_state` isn't, at CONTINUE? and outside a game |
| `x`, `y` | 0x2c94, 0x2c92 | the ship, in 1/64 of a pixel of the upright screen, x from the left, y from the bottom |

- **A lost ship comes back in place**, a moment later, and the area goes on: no checkpoints.
- **`stage` rises after the area's results screen**, so with the boss beaten.
- **The second loop isn't mapped.** An episode ends when the first is cleared.
- 0x17be protects a new ship, counting down from 180, but not in every crash into a big enemy: held,
  it still lost 19 ships in the test's whole game. So the test refills `lives` there as well.
- The attract demo loses 3 ships in the frames the test watches, with `playing` 0.

**Proof.** The test reads the HUD off the picture of five random games, each digit once it has
settled for 40 frames: 48,060 score digits, none different from the RAM, none left of the number,
and the ship icons after each of the 10 lost ships that leave some. By eye, the pictures of all 21
lost ships of 7 games match, GAME OVER with them. Four wrong variables put in on purpose (the score
10 too high, the score standing still, `lives` reading the bombs, `lives` 400 frames late) each
failed the test.

**What else people choose.** Each of the three ships in both styles reads right too (two credits in
`choices` in the table). No extra ship can come as the last one goes down: the score stood still
from the frame `game_over` turned 1 in 8 of 8 games.

## The scroll and the bosses

For rewards and readouts, as all RAM.

- **`scroll` changes in every step of 4 frames while the area goes on**, but for a rare one in a
  slowdown (two in a whole game full of bombs): the front layer moves half a pixel or a pixel a
  frame. What counts is that it changes, as it starts over every 512 pixels and jumps at the start
  of an area.
- **The background doesn't stand still at every boss.** In the fights of AREA 1, 2, 5 and 6 the
  front layer stops 60 to 1,410 frames after `boss` turns 1. In those of AREA 3 and 4 it goes on
  until the boss falls. The back layer (0x13b8) goes on in AREA 5's and 6's. So `scroll` is 0 from
  the end of the WARNING to the end of the results.
- **Large enemies on the way** stop neither the area nor `scroll`, and `boss` stays 0.
- **The ship doesn't move `scroll`**: its way left and right sways the picture, which other words
  hold.
- **`boss` stays 1** through a lost ship, GAME OVER and a continue, as the boss is still there, and
  is 0 once the game is over.
- **AREA 1's boss doesn't leave** in the 35,900 frames a ship that never fires was watched with it.

**Proof.** The test plays the whole game and measures how far the background went in 8 frames, every
50 frames, from the pictures alone. Outside the fights and where one shift explains the picture, it
moved in 836 of the 839 pairs `scroll` changed between. It stood in 16 of the 17 it didn't; the
other is the end of AREA 3's boss, where the background rolls on for 46 frames after its fall. 139
pairs can't be read. All fights show the same bursting WARNING 36 frames after `boss` turns 1. The
whole sign is there for about 100 frames before, in which the area and `scroll` go on. Each of the 6
fights is one stretch of `boss`. The last ship lost in each, and the continue after it, leave it at
1.

## Credits

CONTINUE? takes a coin and Start from the first frame of `game_over` to about 1180 frames later;
then the shot takes a ship and a style. From about 1420 frames on the same presses start a new game
in stage 0 (measured in stages 2 and 3). The game goes on in the same area with 3 ships and the
score at 0.

A run that may reach the ending needs `credits=1`: the env can't yet tell a clear from a GAME OVER
(docs/games.md, "Credits").

## Reward

`stage_clear = 1.0`, `life_loss = -1.0`, `score = 0.0000006` (docs/games.md, "Reward").

- **Points**: five whole games of random play with the ship kept alive paid 575,830 to 4,884,430 an
  area, a median of 1,602,660 over the 30 areas (`points` in the table), so 0.96 at this weight. The
  first area is the lowest, 0.35 to 0.57, and the last two pay 1.2 to 2.9.
- **Chains multiply the points**, and random play hardly chains. A player who does earns many times
  more an area, so the term grows with skill and may outweigh the other two: log `reward_terms`.
- **The last clear pays 1 too**, as `stage` goes to 6 on it.
