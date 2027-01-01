# Gley Lancer

Masaya's horizontal shooter (Mega Drive, Japan, 1992), on Genesis Plus GX. This file says where each
part of `game.toml` comes from. The runs that check it are those of every game in `tests/pce_ram.toml`
(docs/games.md, "RAM variables of a PC Engine game", and "Mega Drive games" there):
`tests/test_pce_ram.py`, with this game's numbers in that table.

## Buttons

- The shot (`b`) goes on firing while held. Tapping it brought no more points.
- While held, the console's C (`a`, `aux1`) keeps the aim of the Movers, the ship's two gun pods.
  Without it they turn with the ship's moves. Without a Mover it does nothing.
- The console's A (`y`, `aux2`) changes the ship's speed, one further with each press: the HUD's
  arrows.
- There is no bomb. The reset takes the first Mover system on the select screen, NORMAL.

## RAM variables

Offsets in `system_ram`, host-endian 16-bit words: a 68k word is `le` at its even offset, a long is
read with `swap16`, and a byte sits at its address with the last bit flipped. Each has a search
script in `searches/`.

| Variable | Offset | What it holds |
|---|---|---|
| `points` | 0xbe94 | the score in hundreds, eight BCD digits in a 68k long |
| `score` | | `points`, and 0 while `demo` is set, since the demos score too |
| `reserve` | 0xbe9c | ships in reserve, the HUD's number: 4 at the start, 0 with the last ship out, 255 from GAME OVER to the next credit |
| `lives` | | `reserve` plus the ship in play: 5 at the start, 0 at GAME OVER |
| `place` | 0xbe99 | stages passed (below): 0 in STAGE 1, 11 in the ending. The demos move it |
| `stage` | | `place`, and 0 while `demo` is set |
| `scene` | 0x8110 | the low word of the address of the routine that runs the scene (below) |
| `demo` | 0xbeb6 | the attract demo, 1 to 4, then 1 again. It stays set on the title after one, until the next game starts; 0 in a game |
| `playing` | | no `demo`, and a `scene` of a game |
| `game_over` | | `reserve` 255 |
| `cleared` | | `stage` at 11 |
| `x`, `y` | 0xd684, 0xd688 | the ship, in pixels from the left and the top |

The values of `scene` that were seen:

| Scene | Values |
|---|---|
| a stage comes up, is played and ends, with the talk between stages | 0x1560 to 0x1d0e |
| a ship is lost and the stage goes back to the checkpoint | 0x35ce, 0x3e34, 0x3ef4, then 0x16fe |
| GAME OVER, 240 frames | 0x3600 |
| name entry; CONTINUE? | 0x3fb4; 0x4092 |
| boot, logos, opening, title, Mover select | 0x1500, 0x241e to 0x24f0, 0x4ec4 to 0x52a8 |
| the first scene of a demo, one frame before `demo` is set | 0x1940 |

- **`stage` counts stages passed. In two of the eleven that takes no boss beaten:**
  - STAGE 4 (`stage` 3) ends in a room whose walls close in, and is over at a fixed time: with the ship
    protected, 18,834 frames after a start 240 frames into the stage, whatever it does.
  - In STAGE 10 (`stage` 9) the ship chases a capsule with the boss alongside. A boss that isn't beaten
    flies off, and the stage is passed all the same, without the bonus.
- In the other nine the boss has to go. A ship protected from the start of the stage and never firing
  doesn't pass STAGE 1, 5 and 11 in 60,000 frames. In the rest it may, by ramming the boss, and gets the
  boss's bonus (20,000 points or more).
- The test's whole game clears the eleven stages at frames 10023 to 177885.
- **A lost ship goes back to a checkpoint**: the screen goes dark, START, and the stage goes on from
  there about 350 frames after the loss. `reserve` falls about 60 to 70 frames after the hit.
- 0xc2f0 protects the ship, counting down. The test's whole game holds it, and loses no ship.
- No ship was lost in the attract demos of 24,000 frames without input.
- **Not mapped**: a boss flag and the scroll; no cheap one turned up.

**Proof.** The test reads the HUD off the picture of five random games, each digit once it has
settled for 40 frames: 99,658 score digits, none different from the RAM, none left of the number, and
the ships' number after each of the 20 lost ships that leave some. It leaves out the 400 frames after
a loss, when the HUD goes dark with the screen. By eye, the pictures of all 15 lost ships of 3 games
match, the 3 GAME OVERs among them.

## Credits

CONTINUE? comes back as often as it's asked, at the same stage, with the score at 0 and 4 ships in
reserve. A score that enters the ranking brings a name entry before it (12,900 points did, 9,500
didn't). Eight presses of the shot end that, and the next ones take YES at CONTINUE? and NO at
MOVER CHANGE?. Without a name entry the first eight already do, and the rest are shots in play. The
script brought the game back in the same stage 81 times out of 81, the last ship lost at places
around every stage's end, high scores among them. The presses count from 268 to at least 1980 frames
after GAME OVER.

A run that may reach the ending needs `credits=1`: the env can't yet tell a clear from a GAME OVER
(docs/games.md, "Credits").
