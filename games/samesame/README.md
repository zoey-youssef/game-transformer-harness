# Same! Same! Same!

Toaplan's vertical shooter (arcade, 1989), known as Fire Shark outside Japan, here in the Japanese
one-player set, on FBNeo. This file says where each part of `game.toml` comes from. The runs that
check it are those of every game in `tests/pce_ram.toml` (docs/games.md, "RAM variables of a PC
Engine game", and "Arcade games" there): `tests/test_pce_ram.py`, with this game's numbers in that
table.

## Buttons

- The shot (`b`) fires one burst when pressed and nothing while held: **it has to be tapped**. From
  1 frame on and 1 off to 4 and 4 all give a stream, the denser the faster the tapping; 8 and 8 is
  thin.
- The bomb (`a`) takes one off `bombs`. It flies up while held and explodes on release; tapped, it
  explodes on the plane.

## RAM variables

Offsets in `system_ram`, host-endian 16-bit words: a 68k word is `le` at its even offset, a long is
read with `swap16`, and a byte sits at its address with the last bit flipped. Each has a search
script in `searches/`.

| Variable | Offset | What it holds |
|---|---|---|
| `points` | 0x1b0e | the score in tens, eight BCD digits in a 68k long; the HUD draws a 0 behind it |
| `score` | | `points` in a game, 0 outside it |
| `reserve` | 0x1b16 | the planes at the bottom left, 2 at the start |
| `alive` | 0x12df | 1 with a plane in play, 0 from its explosion to the next one's start |
| `lives` | | `reserve` and `alive` added up: 3 at the start, 0 from the explosion of the last plane |
| `bombs` | 0x12e8 | the HUD's; 3 with a new plane |
| `screen` | 0x1b1c | the 512-pixel screen of the course, 0 to 119. 0x1b1a follows it: a value written there is gone a frame later |
| `scroll` | 0x1980 | how far the course has scrolled in that screen, in 1/128 of a pixel: 64 a frame, always |
| `pass` | 0x1b1e | how many times the course was finished |
| `stage` | | areas passed, 0 to 9: `screen` in twelves, and 10 more for each `pass`; 0 outside a game |
| `credit`, `start_ships` | 0x1b2a, 0x1b18 | 1 and 3 from a credit's first launch to the end of CONTINUE?, 0 on the title and in the demos |
| `playing` | | `credit` 1 with `start_ships` 3: the RAM test at power-on writes 1, 2, 4, ... through all of the RAM |
| `game_over` | | no plane left, in a game |
| `cleared` | | `pass` above 0, in a game |
| `x`, `y` | 0x12c8, 0x12c6 | the plane, in 1/128 of a pixel of the upright screen, x from the left, y from the bottom |

- **A lost plane goes back to a checkpoint**, in the same area: a screen wipe, then the course again
  from there. There is one for almost every screen but the last four of an area, which go back to
  the area's eighth.
- **A plane that is hit burns for 64 frames** (0x1308 counts them), still flying and shooting, and
  then explodes. `lives` falls with the explosion. The HUD takes the plane off only at the restart,
  about 310 frames later.
- **`stage` is the game's own AREA.** The ranking after a game writes it out: ended on screen 11 it
  says AREA 01-10, on 12 02-00, on 23 02-10, on 24 03-00, on 60 06-00, on 108 10-00, and in the
  second pass 11-01. No checkpoint lies before the first screen of its area: planes lost from more than
  200 places, one every 512 frames of the course, never took `stage` back.
- **It counts areas passed, not bosses beaten.** The course scrolls at one speed, 1024 frames a
  screen, whatever happens on it. The rises come on the runway behind each area's boss.
- **An extra plane won while the last one explodes** (at 70,000 points and every 200,000) would save
  the game, but the episode has ended by then.
- **The game goes on after the last area**, from the first one again, with a bonus of a million
  points. An episode ends at `cleared`, there.
- The attract demos lose planes too, with `credit` 0.
- **Not mapped:** a flag for a boss on screen.

The test's whole game holds 0x1308 at 0: the plane burns on and never explodes. So in the check
around the end of every area, a plane explodes 64 frames after each of the places it starts from.

**Proof.** The test reads the HUD off the picture of five random games, each digit once it has
settled for 40 frames, but for the 420 after a lost plane: 27,571 score digits, none different from
the RAM, none left of the number, and the planes' icons after each of the 10 lost planes that leave
some. By eye, the pictures of all 18 lost planes of 6 games match, GAME OVER with them.

## Credits

GAME OVER shows 190 frames after `game_over` turns 1, then the ranking, then CONTINUE?, up from at
most 689 frames after `game_over` to about 1850. A score above 32,000 gets a name entry before it,
which waits for over a minute without input: a coin and Start end it. So the script presses Start
twice, and the first does nothing without a name entry. It was tried after five games of 3,930 to
272,930 points. The next plane starts 152 to 161 frames after the second Start and answers the d-pad
69 frames later; the script waits 250. The game goes on at the checkpoint with 3 planes and the
score at 0.

With more than one credit, a rise of `stage` can be paid after the last plane: the course scrolls on
under GAME OVER, so a plane lost on an area's last screen is continued in the next area. It is paid
once.

A run that may finish the course needs `credits=1`: the env can't yet tell a clear from a GAME OVER
(docs/games.md, "Credits").
