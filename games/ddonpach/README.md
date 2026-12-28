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
| `score` | 0x161e | the score in tens, eight BCD digits in a 68k long. The HUD's last digit, which counts the continues, is kept elsewhere and left out |
| `lives` | 0x1964 | ships with the one in play, 3 at the start, 0 from the frame the last is lost; the HUD draws one icon fewer |
| `bombs` | 0x2cb1 | the HUD's yellow Bs. There are 3 places for them at the start and one more with each lost ship |
| `stage` | 0x1978 | areas cleared, 0 to 6; 6 once AREA 6 is |
| `mode` | 0x17a6 | 7 in play, 8 at CONTINUE?, others on the title, in the demos and the rankings |
| `playing` | | `mode` 7 or 8 |
| `game_over` | | `mode` 8 with no ship left |
| `cleared` | | `stage` 6 in play |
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

## Credits

CONTINUE? takes a coin and Start from the first frame of `game_over` to about 1180 frames later;
then the shot takes a ship and a style. From about 1420 frames on the same presses start a new game
in stage 0 (measured in stages 2 and 3). The game goes on in the same area with 3 ships and the
score at 0.

A run that may reach the ending needs `credits=1`: the env can't yet tell a clear from a GAME OVER
(docs/games.md, "Credits").
