# Armed Police Batrider

Raizing's vertical shooter (arcade, 1998, Toaplan GP9001), on FBNeo, as the American version: the
set at hand holds only the European and American programs, not the Japanese one. This file says
where each part of `game.toml` comes from. The runs that check it are those of every game in
`tests/pce_ram.toml` (docs/games.md, "RAM variables of a PC Engine game", and "Arcade games"
there): `tests/test_pce_ram.py`, with this game's numbers in that table.

## Buttons

- The shot (`b`) fires while held. Tapping does about the same: in 8,000 protected frames of random
  play (eight seeds) the shot held scored 295,522 on average, tapped 1 frame on and 1 off 306,920,
  2 and 2 297,568, 4 and 4 292,693, 8 and 8 293,913.
- `a` drops a bomb. Fragments make up new ones.
- `y` changes the options' formation, but only with the guest planes of Battle Garegga.
- The reset takes the NORMAL course, five rounds long, and the first team. The rounds after the
  first came in the same order in both whole games compared, two seeds of random play.

## RAM variables

Offsets in `system_ram`, host-endian 16-bit words: a 68k word is `le` at its even offset, a long is
read with `swap16`, and a byte sits at its address with the last bit flipped. Each has a search
script in `searches/`, but for the team's flags, single bits, and `course`, which is the same in all
the savestates a search may use.

| Variable | Offset | What it holds |
|---|---|---|
| `points` | 0x3156 | the score, a binary 68k long; the demos score too |
| `score` | | `points` in a game, 0 outside it |
| `first_down`, `second_down`, `third_down` | 0x307c, 0x307e, 0x3080 | the team in the order it flies in: 16 times the member, or more with guest planes, with bit 0 set once it is lost, which is as the next one arrives |
| `lost_y` | 0x3152 | the member's speed while it flies, 272 to 544, and for single frames up to 1152 in a team with guests; from the hit until the next one arrives, where it was lost, 2048 or more |
| `asking` | 0x156a2 | 255 from CONTINUE? until a continue or the title |
| `lives` | | the members not down, less one from the hit to the next one's arrival: 3 at the start. The last one counts until CONTINUE? |
| `bombs` | 0x3175 | the bombs the HUD draws at the left: 1 at the start, and 3 and 4 as the next two ships arrived with none used. 0x3174 counts the fragments towards the next one |
| `screen` | 0x1569c | 0 in a game and its menus, 32 in the rankings, 96 in the staff roll, 128 in the demos, 160 on the title |
| `area` | 0x156a8 | the round, from 1; 0 in the menus, 128 or more on the title, in the rankings and from the staff roll |
| `course` | 0x156a9 | 0 TRAINING, 2 NORMAL, 4 ADVANCE, 6 SPECIAL (only bosses) |
| `scene` | 0x24ce | 16 from the fall of a round's last boss |
| `playing` | | `screen` 0, and `area` from 1 to 127 |
| `game_over` | | from CONTINUE?, about 100 frames after the last hit, until a continue |
| `cleared` | | `scene` 16 in the course's last round: 3, 5, 7 or 9, in the order above |
| `stage` | | rounds cleared, up to 9 |
| `x`, `y` | 0x316a, 0x3168 | the ship in the field, in 1/128 of a pixel, x from the left, y from the bottom. The field is wider than the screen, which scrolls with the ship |

- **`area` alone is 1 in the demos too**, and `screen` alone 0 in the menus.
- **0x2403 and 0x3179 are traps**: the first is 255 in a game and 0 in every demo, the second turns
  1 at GAME OVER, but a continue puts neither back.
- **The ending**: `cleared` turns 1 after the last boss's fall, 340 to 370 frames before the staff
  roll. There is no second loop. All four courses were played to their end.
- **Extra ships**: one every 1,500,000 points, as the DIP switch says. It brings a lost member
  back, at the end of the list, and **does nothing with the whole team left**. 0x315a holds the
  next score that earns one.
- **The last ship isn't lost on the hit** but when CONTINUE? comes up: a shot still in the air can
  bring a member back, and then the game goes on. The lost and the returned one cancel out:
  `lives` stays at 1, and nothing is paid.
- **Rank**: the DIP switch is at Normal. The rank isn't mapped.
- 0x3176 protects a new ship, counting down from 240: held, no ship is lost.
- The attract demo loses ships, with `playing` 0.

**Proof.** The test reads the HUD off the picture of five random games: 33,049 score digits, each
once it has settled for 40 frames, none different from the RAM, none left of the number, and the
members after each of the 10 lost ones that leave some, 140 frames after the loss. 34 ships lost
around the ends of the rounds change nothing but `lives`, and so do 32 continues. These start
around the same frames, but all three members have to be lost first, so they come later. `choices`
in the table adds the other two teams, TEAM EDIT, with guest planes too, the other three courses to
their end, and two extra ships.

## Reward

`stage_clear = 1.0`, `life_loss = -1.0`, `score = 0.0000024` (docs/games.md, "Reward").

- **Points**: three whole games of random play with the ship kept alive paid 267,940 to 1,061,680 a
  round, a median of 420,570 over the 15 rounds (`points` in the table), so 1.01 at this weight.
- A good player earns many times more. Log `reward_terms`.

## Credits

CONTINUE? takes a coin and Start as soon as `game_over` is 1 (the script waits 30 frames); then the
team stands at the top of the screen and the shot takes it, or ten seconds do. The game goes on in
the same place with all three. The score starts again from the number of continues: 1 after the
first.

A run that may reach the ending needs `credits=1`: the env can't yet tell a clear from a GAME OVER
(docs/games.md, "Credits").

## Speed

About 3,200 frames a second in one process, while other work ran.
