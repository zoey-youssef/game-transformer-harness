# Dogyuun

Toaplan's vertical shooter (arcade, 1992, Toaplan GP9001), on FBNeo, as the Japanese version. This
file says where each part of `game.toml` comes from. The runs that check it are those of every game
in `tests/pce_ram.toml` (docs/games.md, "RAM variables of a PC Engine game", and "Arcade games"
there): `tests/test_pce_ram.py`, with this game's numbers in that table.

## Buttons

- The shot (`b`) fires while held. Tapping scores more: in 8,000
  protected frames of random play (eight seeds) the shot held scored 46,615 on average, tapped 1
  frame on and 1 off 53,407, 2 and 2 the same, 4 and 4 57,110, 8 and 8 60,048.
- `a` uses the module the ship carries, once it has one: a bomb, or a burst of speed.
- `y` is a tractor beam: held, it grabs small enemies and containers; pressed again, it drops them
  and the module (Shmups Wiki).

## RAM variables

Offsets in `system_ram`, host-endian 16-bit words: a 68k word is `le` at its even offset, a long is
read with `swap16`, and a byte sits at its address with the last bit flipped. Each but
`hit`, a single bit, and `loops`, which is 0 in all the savestates a search may use, has a search
script in `searches/`.

| Variable | Offset | What it holds |
|---|---|---|
| `points` | 0x342 | the score, eight BCD digits in a 68k long; the demos score too |
| `score` | | `points` in a game, 0 outside it |
| `ships` | 0x3e8 | the ships with the one in play. One comes off about 40 frames after the hit, as the picture goes dark |
| `hit` | 0x2a5a | the high bit of the ship's state: on from the frame after the hit until `ships` falls |
| `scene` | 0x427 | the scene, counted over the stages: 27 from the end of the last boss's explosions until the second loop |
| `lives` | | `ships`, one less from the hit on: 3 at the start. The last ship counts until `ships` is 0 |
| `mode` | 0x3c8 | 7 in a game and under GAME OVER, 9 at CONTINUE?, 1 to 5 and 10 to 12 everywhere else |
| `area` | 0x408 | the stages cleared in this loop, 0 to 9; it goes up under STAGE COMPLETED. 10 in the scene before stage 1 |
| `loops` | 0x40a | the loops done: 1 from the end of the staff roll |
| `playing` | | `mode` 7 or 9 |
| `game_over` | | `ships` 0 in a game: until a continue |
| `cleared` | | `scene` 27 or `loops` not 0 in a game |
| `stage` | | the stages cleared, over the loops; 10 from `cleared` on |
| `x`, `y` | 0x2a82, 0x2a80 | the ship, in 1/128 of a pixel of the upright screen, x from the left, y from the bottom |

- **A lost ship goes back** to the start of its part of the stage.
- **The ending**: after stage 10 come a scene and the staff roll, in which the ship can't be lost,
  and then a second loop. `cleared` turns 1 about 670 frames after the last boss starts to explode, as
  the picture goes dark, and the second loop starts 4,311 frames later.
- **The robot of stage 10** can be boarded, and takes hits for the ship. 0x2a5d also turns on for
  those, and now and then for a frame in other stages, so it can't say that a ship is lost.
- **No bombs variable.** The ship carries one module or none, and I found no byte that says so.
- **Extra ship** by score: one at 200,000 points, as the DIP switch says. Points still come in
  while the ship explodes, so the last ship's can bring it, and then the game goes on. That ship and
  the extra one cancel out: `lives` stays at 1, and nothing is paid.
- **Rank** climbs higher than in the European version (Shmups Wiki). The DIP switch is at B, normal.
  The rank isn't mapped.
- **0x2a5b keeps the ship alive** at 0: its high bit says that the ship can be hit, so it has to go
  back to 0x80 to end that (`freed` in the table). **Other holds only look right**: 0x2a8a at 0
  freezes the ship, and 0x2a5d at 0 keeps it from shooting.
- The attract demo loses no ship, and `playing` is 0 in it.

**Proof.** The test reads the HUD off the picture of five random games: 18,363 score digits, each
once it has settled for 40 frames, none different from the RAM, none left of the number, and the
ships after each of the 10 lost ones that leave some, 260 frames after the loss. Ships lost from 78
frames change nothing but `lives`, and so do 78 continues, each back in the same stage. 73 of the
frames are around the ends of the stages. From the other five, random play soon takes a hit that
costs no ship, which `lives` may not count. `choices` in the table adds a game started with a coin
during the second demo, and the extra ship won as the last one goes down. The test plays the first
two stages; the whole game was played when its numbers were measured.

## Reward

`stage_clear = 1.0`, `life_loss = -1.0`, `score = 0.000013` (docs/games.md, "Reward").

- **Points**: three whole games of random play with the ship kept alive paid 38,170 to 314,940 a
  stage, a median of 78,685 over the 30 stages (`points` in the table), so 1.02 at this weight. The
  fifth, sixth and eighth stages paid the most, up to 4.
- Log `reward_terms`.

## Credits

CONTINUE? takes a coin and Start. A score that ranks asks for a name first, and the script enters
three letters with the shot. Without a name entry those presses fall on CONTINUE? and take three off
its countdown, which a fifth would end. The game goes on from the start of that part of the stage
with three ships, and the score starts again from 0.

A run that may reach the ending needs `credits=1`: the env can't yet tell a clear from a GAME OVER
(docs/games.md, "Credits").

## Speed

About 3,100 frames a second in one process, while other work ran.
