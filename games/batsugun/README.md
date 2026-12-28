# Batsugun

Toaplan's last vertical shooter (arcade, 1993), on FBNeo. This file says where each part of
`game.toml` comes from. The runs that check it are those of every game in `tests/pce_ram.toml`
(docs/games.md, "RAM variables of a PC Engine game", and "Arcade games" there):
`tests/test_pce_ram.py`, with this game's numbers in that table.

## Buttons

- The shot (`b`) fires one burst when pressed and nothing while held: **it has to be tapped**. From
  2 frames on and 2 off to 4 and 4 it fires without gaps; 1 and 1, 2 and 4, and 8 and 8 leave gaps.
- The bomb (`a`) takes one off `bombs`.

## RAM variables

Offsets in `system_ram`, host-endian 16-bit words: a 68k word is `le` at its even offset, a long is
read with `swap16`, and a byte sits at its address with the last bit flipped. Each has a search
script in `searches/`.

| Variable | Offset | What it holds |
|---|---|---|
| `score_bcd` | 0x1096 | the HUD's number, eight BCD digits in a 68k long |
| `score` | | the same in a game, 0 outside it |
| `lives` | 0x139a | ships with the one in play, 3 at the start, 0 from the frame the last is lost; the HUD draws one icon fewer |
| `bombs` | 0x1414 | the HUD's; 3 with a new ship |
| `area` | 0x13aa | stages passed, 0 to 5; 5 at ALL STAGES CLEAR |
| `stage` | | the same in a game, 0 outside it |
| `mode` | 0x11fc | 7 in play, 8 at CONTINUE? and GAME OVER, others on the title, in the demo and the rankings |
| `playing` | | `mode` 7 or 8 |
| `game_over` | | `mode` 8 with no ship left, before the ending |
| `cleared` | | `area` 5 in a game |
| `x`, `y` | 0x13fa, 0x13f8 | the ship, in 1/128 of a pixel of the upright screen, x from the left, y from the bottom |

- **`stage` counts stages passed, not bosses beaten**: the game goes on after a while without the
  boss beaten. With the ship protected and never firing it rises at frames 12364 and 24388, against
  8259 and 24019 in the test's whole game.
- **A lost ship comes back in place**, a moment later, and the stage goes on: no checkpoints.
- 0x141f protects the ship while it isn't 0. The test's whole game holds it, and loses no ship.
- The attract demo has `mode` 0 to 5, and loses no ship in the runs watched. It scores and moves `area`,
  so `score` and `stage` count only in a game: a recording that runs through a demo pays for neither.

**Proof.** The test reads the HUD off the picture of five random games, each digit once it has
settled for 40 frames: 33,929 score digits, none different from the RAM, none left of the number,
and the ship icons after each of the 10 lost ships that leave some. By eye, the pictures of all 18
lost ships of 6 games match, GAME OVER with them.

## Credits

CONTINUE? takes a coin and Start from the first frame of `game_over` to about 1180 frames later;
then the shot takes a pilot. After that the same presses bring no game for 800 frames more (measured
in stages 2 and 3). The game goes on in the same stage with 3 ships and the score at 1: its last
digit counts the continues.

A run that may reach the ending needs `credits=1`: the env can't yet tell a clear from a GAME OVER
(docs/games.md, "Credits").
