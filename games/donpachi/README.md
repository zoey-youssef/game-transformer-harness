# DonPachi

Cave's first vertical shooter (arcade, 1995), on FBNeo (`donpachi.zip`). This file says where each
part of `game.toml` comes from. The runs that check it are those of every game in
`tests/pce_ram.toml` (docs/games.md, "RAM variables of a PC Engine game", and "Arcade games" there):
`tests/test_pce_ram.py`, with this game's numbers in that table.

It runs as the American version, the only one in the zip (docs/roms.md). Its sequel is
`games/ddonpach`, with other offsets.

The board's settings are in an EEPROM, which FBNeo fills from the set but leaves out of savestates
(docs/cores.md, on `gunlock`). That does no harm here: from a power-on savestate loaded after a whole
game, as after a reset, the same inputs gave the same RAM and pictures on all 10,716 frames.

## Buttons

- The shot (`b`) has two weapons: **held it is the laser**, which slows the ship, **tapped it is the
  wide shot**. Over 8,000 frames of random play with the ships filled up, three seeds, it scored
  116,050 to 124,560 points held, 67,150 to 179,500 tapped 1 frame on and 1 off, 109,440 to 172,260
  at 2 and 2, 130,910 to 180,230 at 4 and 4 and 115,730 to 130,390 at 8 and 8.
- The bomb (`a`) takes one off `bombs`.

## RAM variables

Offsets in `system_ram`, host-endian 16-bit words: a 68k word is `le` at its even offset, a long is
read with `swap16`, and a byte sits at its address with the last bit flipped. Each plain variable has
a search script in `searches/`.

| Variable | Offset | What it holds |
|---|---|---|
| `points` | 0x177a | the first player's score, eight BCD digits in a 68k long, as the HUD draws it. A continue starts it from 0 again, plus 1 for each continue so far. The attract demos score too |
| `score` | | `points` in a game, 0 outside one |
| `lives` | 0x1a2e | ships with the one in play, 3 at the start, 0 from the frame the last is lost; it falls on the hit. The HUD draws one icon fewer |
| `bombs` | 0x217a | the HUD's Bs, 3 for a new ship (up to 7 were seen on the ship after a continue), 0 in the one frame between a hit and the next ship |
| `clears` | 0x1a40 | areas cleared: 0 in AREA 1, 5 once AREA 5 is, 0 again in the second loop |
| `loop` | 0x1a42 | loops cleared: 1 from the frame `clears` turns 5 |
| `mode` | 0x18ec | 7 in play, 8 at CONTINUE?, others on the title, in the demos and the rankings |
| `stage` | | `clears` in a game, 0 outside one |
| `playing` | | `mode` 7 or 8: from the launch on, 273 frames after the ship is taken on the select screen, where it is still 0 |
| `game_over` | | `mode` 8 with no ship left |
| `cleared` | | `loop` above 0 in play |
| `music` | 0x1496 | the tune: 2, 4, 6, 7 and 8 the areas', 3 the bosses', 10 the results', 0 none, as before and after most fights |
| `boss_state` | 0x8849 | 0 without a boss, 1 while it lives, 3 from its fall into the results |
| `warned` | 0x80bc | 75 from the boss's WARNING into the results, 0 otherwise: the number in the first of the records the sign leaves |
| `boss` | | 1 in a game with `warned` above 0 and `boss_state` below 3, before the results' tune |
| `layer` | 0x13a8 | how far the front layer has moved, in pixels, 0 to 511 over and over; 0x13b4 is a copy |
| `scroll` | | `layer`, 0 in a boss fight, at CONTINUE? and outside a game |
| `x`, `y` | 0x2160, 0x215e | the ship, in 1/64 of a pixel of the upright screen, x from the left, y from the bottom; both 0 in that frame |

- **A lost ship comes back in place**, in the frame after the hit, and the area goes on: no checkpoints.
- **`stage` rises after the area's results screen**, so with the boss beaten.
- **The second loop isn't mapped.** An episode ends when the first is cleared, with its 5 areas.
- **An extra ship comes at 2,000,000 points**, once: with `points` set just under the mark, `lives`
  went up by one as it passed.

**Proof.** The test reads the HUD off the picture of five random games, each digit once it has
settled for 40 frames: 38,357 score digits, none different from the RAM, none left of the number,
and the ship icons after each of the 10 lost ships that leave some. 7 digits weren't clear. The HUD
is missing or late in 755 frames, which the test knows by the "GP" beside the gauge (`hud.mark`)
and doesn't read. By eye, the pictures of all 18 lost ships of 6 games match, GAME OVER with them.
In the whole game, 95 ships lost, each takes `lives` down by one.

## The scroll and the bosses

For rewards and readouts, as all RAM.

- **`boss` runs from the WARNING to the boss's fall.** The area's tune stops, and the sign flies in
  from about 70 frames later; its text stands from about 150 to 300. On the frame the boss blows up,
  `boss` ends.
- **The bosses' tune (3) marks neither end.** It starts 289 to 705 frames after the WARNING, by then
  AREA 1's and 4's boss is on the screen, and it plays on for 190 to 360 frames after the fall in
  AREA 3 and 5.
- **No tune at all isn't the WARNING either**: none plays in the launch and as CONTINUE? runs out.
- **The background doesn't stand still at every boss.** In the fights of AREA 1 and 2 it goes on, in
  AREA 3 and 4 it stops on the way, and in AREA 5's the picture hardly moves though `layer` runs on.
  `scroll` is 0 in all of them.
- Outside the fights `layer` stands for more than a second only at an area's end: from the boss's fall
  on in AREA 1, 3 and 4, and in AREA 2's results.

**Proof.** The test plays the whole game and measures how far the background went in 8 frames, every
50 frames, from the pictures alone. Outside the fights and where one shift explains the picture, it
moved in 1,068 of the 1,073 pairs `scroll` changed between and stood in all 38 it didn't. 196 pairs
can't be read. 200 frames after their start, the five fights share 4,610 pixels, the WARNING's
(`sign_at`; 78 if `boss` started with the bosses' tune). By eye, the
pictures of all five starts show the area still going on and then the sign, and those of the ends the
boss as it blows up. `boss` rises and falls once an area in whole games of three seeds. The last ship
lost in each fight, and the continue after it, leave it at 1.

## Reward

An area +1, a ship -1, and 0.0000015 a point: in five whole games of random play with the ships
filled up, the 25 areas paid 654,320 points each in the median, which comes to 1.0.

## Credits

CONTINUE? takes a coin and Start until about 1,100 frames after GAME OVER; then the shot takes a
ship. The game goes on in the same area with 3 ships.

A run that may reach the ending needs `credits=1`: the env can't yet tell a clear from a GAME OVER
(docs/games.md, "Credits").

## Speed

About 3,400 frames a second in one training environment on a busy Mac, where Gunbird does 2,500.
