# 1943 Kai

Capcom's vertical shooter (arcade, 1987, only in Japan), on FBNeo. This file says where each part of
`game.toml` comes from. The runs that check it are those of every game in `tests/pce_ram.toml`
(docs/games.md, "RAM variables of a PC Engine game", and "Arcade games" there):
`tests/test_pce_ram.py`, with this game's numbers in that table.

## Buttons

- The shot (`b`) goes on firing while held, but far slower than when tapped: **tap it, and fast**. Points
  after 8,000 frames in eight random runs with the plane protected (mean ± standard deviation): 1 frame on
  and 1 off 48,100 ± 10,700; 2 and 2 45,400 ± 10,900; 4 and 4 32,300 ± 7,500; 2 and 6 31,700 ± 6,600; held
  10,300 ± 1,100.
- The bomb (`a`) is the Mega Crash, and costs 8 of `energy`.
- Both at once make the plane loop, which costs none. With the shot held the bomb button always loops,
  so a Mega Crash needs the shot let go.

## RAM variables

Offsets in `system_ram`; the CPU is a Z80, so nothing is swapped. Each but `score` has a search script
in `searches/` (no search view reads a digit a byte).

| Variable | Offset | What it holds |
|---|---|---|
| `score` | 0x2238 | the HUD's number, eight digits, one a byte. After 99,999,900 it starts over |
| `energy` | 0x2206 | the bar at the bottom, in its pixels: 64 at the start |
| `game` | 0x129 | 2 in a one-player game, 0 on the title and in the demo |
| `state` | 0x2208 | the plane: 2 in play, 10 in a loop, 4 while it falls, 0 once it is gone, 6 to 16 in scenes that fly it |
| `lives` | | 1 while there is a plane, 0 from the frame it is lost |
| `stage` | 0x451 | rounds passed: 0 in the first, 9 in the last |
| `outcome` | 0x458 | the round's attack: 2 once its ship is sunk, 3 or 4 when it got away, 5 at the end of either |
| `playing` | | `game` 2 |
| `game_over` | | a game without a plane |
| `cleared` | | the last round's ship, the Yamato, is sunk |
| `x`, `y` | 0x2202, 0x2203 | the plane, in pixels of the upright screen, x from the left, y from the bottom (about 8 below its middle) |

- **One plane a credit.** Energy goes down by one every 160 frames, by more with every hit, and to 0 at
  once when the plane rams a big one. With none left the plane flies on until the next hit, or for up
  to 240 frames. `lives` and `game_over` say no more than that the game ended: `energy` is what
  a reward could follow.
- **`stage` counts rounds passed, not ships sunk.** The rounds come in two kinds. In the first, third and
  every other one to the ninth (`stage` 0, 2, 4, 6 and 8), a round whose ship got away is flown a second
  time, and then passed even if it gets away again. The second, fourth, sixth and eighth (1, 3, 5 and 7)
  are passed at once. With the plane protected and never firing `stage` rises at frames 14003 and 24699.
- **The last round (`stage` 9) comes back until the Yamato is sunk.** 0x551 marks a round flown again: it
  turns 1 about 418 frames after a ship gets away. In the runs watched, random play sank the Yamato only
  with that byte held at 1, which the table's whole game does; there `stage` rises at frames 8921 to 87764, and the Yamato
  sinks at 96257. `tests/test_1943kai.py` leaves the byte alone. There a plane that sweeps in front of the
  ship and taps the shot sinks it, and `cleared` turns 1 on the frame `outcome` turns 2.
- 0x220e keeps every hit off after one, while 0x221e counts up. The test's whole game holds both.
- The demo has `game` 0, and planes with a `state` like a game's.
- **Not mapped**: a boss flag (`outcome` says only how an attack ended), the scroll, and the special
  weapon with its time.

**Proof.** The test reads the HUD off the picture of five random games: 16,284 score digits, each once
it has settled for 40 frames, none different from the RAM, none left of the number; and on every
frame as many pixels of the bar are lit as `energy` says, none when the plane is lost, in all 5
games. It loses the plane from 75 places around every round's end. By eye, the pictures of 12 lost
planes of 12 games show CONTINUE? 10, as they should.

## Credits

CONTINUE? comes up about 120 frames after the plane is lost and counts down for about 660. A coin and
Start bring a new plane into the same round, with 64 energy and the score at 0. **The last round has no
continue**, only GAME OVER. So a run that may get that far needs `credits=1`, also because the env can't
yet tell a clear from a GAME OVER (docs/games.md, "Credits").
