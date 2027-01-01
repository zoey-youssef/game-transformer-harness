# Super Aleste

Compile's vertical shooter for the Super Famicom, published by Toho in 1992 (Space Megaforce in
America), on Snes9x. This file says where each part of `game.toml` comes from. The runs that check it
are those of every game in `tests/pce_ram.toml` (docs/games.md, "RAM variables of a PC Engine game", and
"Super Nintendo games" there): `tests/test_pce_ram.py`, with this game's numbers in that table.

## Buttons

- The shot (`y`; the console's A fires too) goes on firing while held. Over 8,000 frames of random play
  with a protected ship, three seeds, it scored 122,770 to 139,580 points held, 116,200 to 161,420
  tapped 1 frame on and 1 off, and 107,850 to 135,850 at 8 and 8.
- `b` drops a bomb. A ship starts with 3; the next one works once the last has burnt out, after about
  100 frames.
- `x` (`aux1`) changes how the weapon in use fires, as R does: the first one shoots three ahead, or one
  ahead and one back.
- Left out: Select changes the ship's speed (four of them, one further with each press), and the action
  space has no Select. L and Start pause.
- The reset takes GAME START. The menu's other lines are SHORT GAME, a score attack over four areas, and
  OPTION, with HARD RANK and HYPER MODE. `choices` in the table plays them.

## RAM variables

Offsets in `system_ram`, the 128 KB at $7E0000. Each plain variable has a search script in `searches/`.

| Variable | Offset | What it holds |
|---|---|---|
| `points_low`, `points_high` | 0x58, 0x5a | the score, eight BCD digits, the lowest two first |
| `score` | | the two in a game, 0 outside one |
| `reserve` | 0x157 | ships in reserve, the HUD's icons: 2 at the start. BCD. It falls on the hit |
| `dead` | 0x53, bit 3 | from the last ship's loss to the next launch |
| `lives` | | `reserve` plus the ship in play: 3 at the start, 0 from the frame the last is lost |
| `bombs` | 0x152 | bombs left, the HUD's red icons. BCD |
| `area` | 0x242 | the area, 1 to 12. It goes up as the next one starts, some 700 frames after AREA CLEAR comes up |
| `short` | 0x53, bit 0 | SHORT GAME |
| `fallen` | 0x776 at 131 | the last boss's core, from its fall until the ending comes up |
| `story` | 0x137 at 6 | the story, the title and the ending are on the screen |
| `left` | 0x54, bit 6 | from GAME OVER until the next game has started |
| `stage` | | areas cleared: 0 in AREA 1, 12 from the last boss's fall on, 0 outside a game |
| `ship` | 0x700 | the ship's object: 0, 1, 10 or 15 in a game and in its continue menu, 173 to 175 in the story, on the title and in the ending, 85 at power-on |
| `demo` | 0x53, bit 7 | from an attract demo's start to the next launch |
| `playing` | | `ship` below 16 and no `demo`; through the ending too, to the title |
| `game_over` | | `dead` in a game |
| `cleared` | | in AREA 12 with a ship left, `fallen`, or `story` with no GAME OVER (`left`); on SHORT GAME's results screen, its "AREA 5" |
| `x`, `y` | 0x821, 0x881 | the ship, in pixels from the left and the top |

- **Where a lost ship comes back**: with a yellow ship icon, on the spot, and the area goes on. With a
  white one, at the last checkpoint. A game starts with one of each and uses the yellow one first; an
  item brings more. 0x153 counts the yellow ones and isn't mapped, so the config can't tell them apart.
- **Extra ships** come at 50,000 points, 200,000, 500,000 and every 500,000 from there, and now and then
  from an item.
- **Areas 3, 6 and 11 end without a shot**: a protected ship that never fires gets past them in 5,956 to
  7,874 frames (area 3 only at times), so surviving them pays a stage. The other nine didn't end in
  30,000 frames, moving or not.
- **`cleared` is the last boss's fall**, 8 frames before the 1,000,000 points it pays, which an episode
  leaves out: they would count as 3 areas. The ending goes back to the title; there is no second loop.
- **A flash in the last fight looks like the boss's fall.** It sets 0x2b4 to 51 as the real one does, up
  to some 2,500 frames early, and the boss fights on. `fallen` comes only with the real one: in 28 plays to the end `cleared`
  turned 1 once, always 8 frames before the points. They are 24 plays of AREA 12 with different random
  input, 6 of them with the early flash, three whole games, and one in HYPER MODE. `tests/test_super_aleste.py`
  plays one whole game with the early flash, and its AREA 12 twice more with it, and needs the points to
  follow `cleared` each time. The whole game of `tests/test_pce_ram.py` stops before AREA 12.
- **The last ship lost just as the last boss falls**, from some 100 frames before to 8 after it, reads as
  GAME OVER, though the game goes on to its ending, in which `stage` and `score` come back. It took a hit
  written into the RAM to get there: 1,744 random plays of the fight's end never lost a ship so late.
- **SHORT GAME ends with its results**: 50,000 points for each ship in reserve, which it takes, so a
  recording that goes on shows a lost ship there when one was left.
- **The scroll crushes the ship** between a wall and the bottom edge, whatever protects it. 0xbe0
  protects it from shots and enemies, counting down. The test's whole game holds that and puts `y` back
  at 130 every 5 frames, and loses no ship. At every 20 frames it lost 2.
- **Not mapped**: a boss flag, the scroll, the weapon and its level.

**Proof.** The test reads the HUD off the picture of five random games, each digit once it has settled
for 40 frames: 78,356 score digits, none different from the RAM, none left of the number, and the ships
after each of the 10 lost ships that leave some. 7,626 digits weren't clear: enemies fly over the HUD,
and the screen goes dark before a checkpoint (`hud.steady`). By eye, the pictures of all 18 lost ships of
6 games match, the 6 last ones, with their GAME OVER, among them.

## Reward

An area +1, a ship -1, and 0.0000027 a point: in three whole games of random play with a protected ship,
the 36 areas paid 89,410 to 785,600 points each, 363,000 in the median, which comes to 1.0.

## Credits

After GAME OVER a menu offers POINT CONTINUE (from the last checkpoint), AREA CONTINUE (from the start of
the area) and GAME OVER. The script takes the first: 3 ships and the score at 0, as often as it's asked.
Start brings the menu from about 130 frames after the last loss; without it the menu comes after some
900, and it waits for good. The script brought the game back in the same area 90 times out of 90, the
last ship lost at places around every area's end.

A run that may reach the ending needs `credits=1`: the env can't yet tell a clear from a GAME OVER
(docs/games.md, "Credits").

## Speed

About 2,000 frames a second in one training environment on a busy Mac, where Gunbird does 3,600.
