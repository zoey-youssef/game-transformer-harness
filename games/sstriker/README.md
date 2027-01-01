# Sorcer Striker

Raizing's vertical shooter (arcade, 1993; Mahou Daisakusen in Japan), on FBNeo. This file says where
each part of `game.toml` comes from. The runs that check it are those of every game in
`tests/pce_ram.toml` (docs/games.md, "RAM variables of a PC Engine game", and "Arcade games" there):
`tests/test_pce_ram.py`, with this game's numbers in that table.

## Buttons

- The shot (`b`) fires once when pressed and nothing while held: **it has to be tapped**. From 2
  frames on and 2 off to 8 and 8 it fires steadily; 1 and 1 fires less often.
- The bomb (`a`) takes one off `bombs`.

## RAM variables

Offsets in `system_ram`, host-endian 16-bit words: a 68k word is `le` at its even offset, a long is
read with `swap16`, and a byte sits at its address with the last bit flipped. Each has a search
script in `searches/`.

| Variable | Offset | What it holds |
|---|---|---|
| `points` | 0x496 | the HUD's number, eight BCD digits in a 68k long |
| `score` | | `points` from the first launch to the end of the game, `cleared` with it, else 0: the RAM test at power-on writes `points` too |
| `lives` | 0x4a4 | ships **in reserve**, the HUD's number: 2 at the start, 0 with the last ship out, when the HUD draws nothing |
| `bombs` | 0x173c | the HUD's; 3 with a new ship |
| `area` | 0x4e4 | stages passed: 5 in STAGE 6, 6 in the fight at the castle after it |
| `stage` | | `area` when `score` is `points`, and on the character select, else 0 |
| `mode` | 0x4a0 | 7 in play, 8 at CONTINUE?, 13 in the scene after the last fight, others on the title, in the demos and the rankings |
| `launched` | 0x1748 | 8 or 12 from the launch of a credit's first ship until the last is lost, 0 on the character select and at CONTINUE? |
| `playing` | | `mode` 7 with `launched`, or `game_over` |
| `game_over` | | not `launched`, with `mode` 8, or with `mode` 7 and no ship left |
| `cleared` | | `mode` 13 |
| `x`, `y` | 0x171a, 0x1718 | the ship, in 1/128 of a pixel of the upright screen; x starts 136 pixels left of it, y 100 below |

- **`stage` counts stages passed, not bosses beaten**: the game goes on after a while without the
  boss beaten. With the ship protected and never firing it rises at frames 17760 and 39936, against
  13683 and 33006 in the test's whole game.
- **A lost ship comes back in place**, and the stage goes on: no checkpoints.
- **The first launch isn't a lost ship.** A credit sets `lives` to 3 and the launch takes it to 2.
  `playing` is 0 until then.
- **The last ship** clears `launched` one frame before `mode` turns 8. `game_over` turns 1 on that
  first frame, or the loss would fall in a frame without `playing`.
- **The RAM test at power-on** writes one value after another to every byte, 8 among them, so `mode`
  alone would read as a game over then.
- 0x1717 looks like the sign of a launched ship in pictures taken now and then (4, and 6 on the
  select screen), but in play it flickers between 2 and 4.
- **The game goes on after the ending**, with STAGE 7. An episode ends at `cleared`, before that.
- 0x173a protects a new ship, counting down from 240. The test's whole game holds it, and loses no
  ship.
- The attract demos lose ships too, with `playing` 0.

**Proof.** The test reads the HUD off the picture of five random games, each digit once it has
settled for 40 frames: 32,248 score digits, none different from the RAM, none left of the number,
and the ships' number after each of the 10 lost ships that leave some. By eye, the pictures of all
18 lost ships of 6 games match, the empty HUD of the last ship and the game over with them.

## Credits

**Train with `credits=1`.** A last ship lost in the "Stage clear" scene can't be continued:
CONTINUE? counts down over it, but no press brings the stage back, at any wait up to 700 frames
(seen at stage 2's end, from frame 32406 of the test's whole game). The env then raises
`HarnessError`, since `terminate` still holds after the script.

A score that enters the ranking, whose fifth place is 163,000 at first, brings a name entry before
CONTINUE?. Four presses of the shot end it, and do nothing without one, so the script has them
between the coin and Start. It brought the game back in the same stage 87 times out of 87, from 0 to
3,000,000 points: 6 random games, the last ship lost at 49 places around the stages' ends, and 32
with the score written in.

CONTINUE? takes these presses from the first frame of `game_over` to about 580 frames later; from
about 720 on they start a new game in stage 0 (measured in stages 2 and 3, without a name entry).
Then the shot takes a character. The ship is out 24 frames later and answers the d-pad after 54
(measured in stages 1 to 3; the script waits 60). The game goes on in the same stage with 2 ships in
reserve and the score at 0.

`stage` stays as it is on the character select of a continue, so that a person's recording isn't paid the
cleared stages again. A new game has set `area` to 0 before its own select comes up.

A run that may reach the ending needs `credits=1`: the env can't yet tell a clear from a GAME OVER
(docs/games.md, "Credits").
