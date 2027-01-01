# Battle Garegga

Raizing's vertical shooter (arcade, 1996, Toaplan GP9001), on FBNeo, as the Japanese version, which
is the set's default. This file says where each part of `game.toml` comes from. The runs that check
it are those of every game in `tests/pce_ram.toml` (docs/games.md, "RAM variables of a PC Engine
game", and "Arcade games" there): `tests/test_pce_ram.py`, with this game's numbers in that table.

## Buttons

- The shot (`b`) fires while held, at 8.6 shots a second. **Tapped fast it fires faster**, and the
  game keeps the highest rate reached until a continue ([Shmups
  Wiki](https://shmups.wiki/library/Battle_Garegga)). In 8,000 protected frames of random play
  (eight seeds) the shot held scored 185,080 on average, tapped 1 frame on and 1 off 308,117, 2 and
  2 231,722, 4 and 4 123,667, 8 and 8 152,991. A faster shot raises the rank sooner too.
- `a` fires the special weapon, for which the fragments at the bottom of the screen are spent.
- `y` changes the options' formation, once there are options.
- The scripts take the first plane, the Silver Sword, with A (`b`).

## RAM variables

Offsets in `system_ram`, host-endian 16-bit words: a 68k word is `le` at its even offset, a long is
read with `swap16`, and a byte sits at its address with the last bit flipped. Each but `started`,
which other bytes equal, has a search script in `searches/`.

| Variable | Offset | What it holds |
|---|---|---|
| `points` | 0x166c | the score, a binary 68k long; the demos score too |
| `score` | | `points` in a game, 0 outside it |
| `reserve` | 0x1687 | the ships the HUD draws, 2 at the start. One comes off as the next ship arrives, 74 to 80 frames after the hit |
| `lost_y` | 0x1668 | the plane's speed while it flies, 304 to 416 by plane and by the button that took it; from the hit until the next ship arrives, where the ship was lost, 2048 or more |
| `asking` | 0xa6ac | 255 from CONTINUE? until a continue or the title |
| `lives` | | `reserve`, and one more while the ship flies: 3 at the start, one less from the hit. The last ship counts until CONTINUE? |
| `bombs` | 0x1685 | fragments for the special weapon: 20 with a new ship, 40 make a full one |
| `started` | 0xab | 255 from Start on the title to the end of GAME OVER or the ending; 0 in the demos and on every other screen |
| `chosen` | 0x15b4 | the frame count as the plane was chosen: 0 before, on the title and in the rankings |
| `area` | 0xa6b2 | the stage, 1 to 7; 0 in the demos and on the plane select, 143 on the title, in the rankings and from the fade after the last boss |
| `playing` | | `started`, `chosen`, and `area` not 0: from the first picture of stage 1 |
| `game_over` | | from CONTINUE?, 73 to 89 frames after the last hit, until a continue |
| `cleared` | | `area` 143 with the other two |
| `stage` | | stages cleared, 0 to 7 |
| `x`, `y` | 0x1616, 0x15c4 | the ship in the field, in 1/128 of a pixel, x from the left, y from the bottom. The field is wider than the screen, which scrolls with the ship |

- **`chosen` can be 0 in a game** if the plane is taken as the count, 16 bits wide, passes 0: once
  in 18 minutes, for one frame. The reset script's count is always the same, 3,004 or less.
- **The ending** comes after COMPLETED!, about ten seconds after the last boss's fall. The game
  then shows the staff and the ranking: there is no second loop.
- **Extra ships** by score: one every 1,000,000 points, as the DIP switch says. The test's whole
  game wins three.
- **The last ship isn't lost on the hit** but when CONTINUE? comes up: a shot still in the air can
  reach the next extra ship, and then the game goes on. That ship and the extra one cancel out:
  `lives` stays at 1, and nothing is paid.
- **Rank**: the DIP switch is at Normal. The rank goes up with time, shots, items and the special
  weapon, and down with a lost ship (Shmups Wiki). It isn't mapped.
- 0x1689 protects a new ship, counting down from 240: held, no ship is lost.
- The attract demo loses ships, with `playing` 0.

**Proof.** The test reads the HUD off the picture of five random games: 34,429 score digits, each
once it has settled for 40 frames, none different from the RAM, none left of the number, and the
ships after each of the 10 lost ones that leave some, 100 frames after the loss. `choices` in the
table adds credits with other planes, each taken with another button, and an extra ship won as the
last one goes down.

## Reward

`stage_clear = 1.0`, `life_loss = -1.0`, `score = 0.0000021` (docs/games.md, "Reward").

- **Points**: five whole games of random play with the ship kept alive paid 135,040 to 1,226,970 a
  stage, a median of 474,650 over the 35 stages (`points` in the table), so 1.00 at this weight.
- **Medals** pay 100 to 10,000, one step more for each in a row, and random play drops most of
  them: a player who keeps the chain earns many times more. Log `reward_terms`.

## Credits

CONTINUE? takes a coin and Start as soon as `game_over` is 1 (the script waits 30 frames), and for
about 1,180 frames; then the shot takes a plane from those at the top of the screen, which start on
the one just flown. The game goes on in the same place with 3 ships. The score starts again from
the number of continues: 1 after the first.

A run that may reach the ending needs `credits=1`: the env can't yet tell a clear from a GAME OVER
(docs/games.md, "Credits").

## Speed

About 2,800 frames a second in one process, while other work ran.
