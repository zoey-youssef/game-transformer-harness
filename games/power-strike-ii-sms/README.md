# Power Strike II

Compile's vertical shooter for the Master System, published by Sega in Europe in 1993, on Genesis Plus
GX. This file says where each part of `game.toml` comes from. The runs that check it are those of every
game in `tests/pce_ram.toml` (docs/games.md, "RAM variables of a PC Engine game", and "Master System
games" there): `tests/test_pce_ram.py`, with this game's numbers in that table. The Game Gear's Power
Strike II is another game.

**It runs at 50 frames a second**, as a European console does: the core sees a European cartridge
(`region_detect` is on its default, `auto`). A step of the same frame skip is a fifth longer than in
the 60 Hz games.

## Buttons

- The shot (`b`, button 1) goes on firing while held. Let go after about 240 frames or more, the ship
  fires a charged shot. Over 8,000 frames of random play with a protected ship, three seeds, it scored
  12,400 to 14,990 points held, 13,680 to 15,470 tapped 1 frame on and 1 off, and 7,870 to 11,230 at 8
  and 8.
- `a` (`aux1`, button 2) changes the ship's speed: four of them, one further with each press, then the
  slowest again, which a game starts with.
- There is no bomb. The reset keeps the menu's first choice, TYPE 0 (SHELL UP), of the weapons people can
  choose from. `choices` in the table plays one with TYPE 3, the BURNER.

## RAM variables

Offsets in `system_ram`, the 8 KB at $C000. Each plain variable has a search script in `searches/`.

| Variable | Offset | What it holds |
|---|---|---|
| `points_low`, `points_high` | 0x390, 0x392 | the score in tens, six BCD digits, the lowest two first; the HUD adds a 0. Three bytes: the fourth holds other things after a continue |
| `score` | | the two in a game, 0 outside one |
| `reserve` | 0x314 | ships in reserve, the HUD's number: 2 at the start. It falls on the hit |
| `dead` | 0x310, bit 3 | from the last ship's loss to the next game |
| `lives` | | `reserve` plus the ship in play: 3 at the start, 0 from the frame the last is lost |
| `round` | 0x313 | the stage, 1 to 8 |
| `beaten` | 0x310, bit 2 | as a stage ends, 490 frames; in the last one 1,678, from the boss's fall on |
| `stage` | | stages cleared: 0 in STAGE 1, 8 from the last boss's fall on, 0 outside a game |
| `scene` | 0x3fd | 13 from the menu's cursor on GAME START on (it goes back to 6 when the cursor moves on), 12 from the continue menu on and in the game that goes on from it, 15 once the menu is left with GAME OVER, 6 in the main menu, 0 before |
| `demo` | 0x304 | 2 from an attract demo to the launch of the next game |
| `playing` | | `scene` 12 or 13 and no `demo`: in the menu too while the cursor is on GAME START, with 3 `lives` and a `score` of 0 |
| `game_over` | | `dead` in a game |
| `cleared` | | `beaten` in STAGE 8 with a ship left: the boss may fall after the last one, which is a GAME OVER |
| `x`, `y` | 0x1004, 0x1005 | the ship, in pixels from the left and the top |

- **A lost ship comes back** where the stage has got to, which goes on: no checkpoints.
- **Every stage needs its boss beaten**: a protected ship that never fires doesn't end any of the eight
  in 50,000 frames, moving or not.
- **Extra ships** come at 20,000 points, 100,000, 200,000 and every 200,000 from there, and now and then
  from an item. A boss pays 50,000 to 300,000 points at once, so that two may come in one frame
  (`extend_every` in the table).
- **`cleared` is the last boss's fall.** The game pays 1,000,000 points 193 frames later, which an
  episode leaves out: they would count as 7 stages. After the credits the first stage starts again.
- 0x1014 protects the ship, counting down. The test's whole game holds it, and loses no ship.
- **Not mapped**: a boss flag and the scroll.

**Proof.** The test reads the HUD off the picture of five random games, each digit once it has settled
for 40 frames: 27,289 score digits, none different from the RAM, none left of the number, and the
ships' number after each of the 10 lost ships that leave some. 1,558 digits weren't clear: the HUD is
made of sprites, which the console drops where too many share a line (`hud.steady`). By eye, the
pictures of all 18 lost ships of 6 games match, the 6 last ones among them.

## Reward

A stage +1, a ship -1, and 0.0000072 a point: in five whole games of random play with a protected ship,
the 40 stages paid 8,850 to 377,460 points each, 139,000 in the median, which comes to 1.0. The last
one pays the least.

## Credits

After GAME OVER a menu asks CONTINUE or GAME OVER, with CONTINUE chosen: the same stage from its start,
with 3 ships and the score at 0, as often as it's asked. A press counts from about 190 frames after the
last loss; without one the menu comes after 480, and it waits for good. The script brought the game back
in the same stage 57 times out of 57, the last ship lost at places around every stage's end.

A run that may reach the ending needs `credits=1`: the env can't yet tell a clear from a GAME OVER
(docs/games.md, "Credits").

## Speed

About 9,300 frames a second in one training environment on a busy Mac, where Gunbird does 4,100.
