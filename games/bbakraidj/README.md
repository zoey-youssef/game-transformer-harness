# Battle Bakraid Unlimited

Eighting's vertical shooter (arcade, 1999, Toaplan GP9001), on FBNeo, as the Japanese version. The
Unlimited version shows more digits of the score than the first one. This file says where each part
of `game.toml` comes from. The runs that check it are those of every game in `tests/pce_ram.toml`
(docs/games.md, "RAM variables of a PC Engine game", and "Arcade games" there):
`tests/test_pce_ram.py`, with this game's numbers in that table.

## Buttons

- The shot (`b`) fires while held. In 8,000 protected frames of random play (eight seeds) it scored
  100,657 on average held, 145,975 tapped 1 frame on and 1 off, 88,346 at 2 and 2, 77,845 at 4 and
  4, 84,378 at 8 and 8. Single seeds run from 32,290 to 237,540, so this settles nothing.
- `a` drops a bomb. Fragments make up new ones.
- `y` changes the options' formation, once there are options.
- The reset takes the NORMAL course, six rounds long, and the first plane, the Sky Dragon.

## RAM variables

Offsets in `system_ram`, host-endian 16-bit words: a 68k word is `le` at its even offset, a long is
read with `swap16`, and a byte sits at its address with the last bit flipped. Each has a search
script in `searches/`, but for the ships' flags, single bits, and for `asking` and `course`, which
are the same in all the savestates a search may use.

| Variable | Offset | What it holds |
|---|---|---|
| `points` | 0xb1aa | the score, a binary 68k long; the demos score too |
| `score` | | `points` in a game, 0 outside it |
| `first_down` to `fifth_down` | 0xb078 to 0xb080, every second | five places for ships in the order they fly in. Bit 0 is set where there is none, or once it is lost, which is as the next one arrives. A game starts with the last two empty. A TEAM EDIT game has three places, and the fifth means nothing |
| `fourth` | 0xb07e | the fourth place, whole: 255 in a TEAM EDIT game, where the list ends |
| `shield` | 0xb1bc | counts down from 240 as a ship arrives, and is 255 from the hit until the next one arrives: held, no ship is lost |
| `lives` | | the places with a ship, less one while `shield` is 255: 3 at the start, 0 from the last one's hit |
| `bombs` | 0xb1bb | the bombs the HUD draws at the left. 0xb1ba counts the fragments towards the next one |
| `screen` | 0x14fbe | 0 in a game and its menus, 32 in the rankings, 96 in the staff roll, 128 in the demos, 160 on the title |
| `asking` | 0x14fc4 | 255 from CONTINUE? until a continue or the title |
| `area` | 0x14fca | the round, from 1; 0 in the menus, 128 or more on the title and in the ranking after the ending |
| `course` | 0x14fcb | 0 TRAINING, 2 NORMAL, 4 ADVANCE, 6 ONLY BOSS |
| `scene` | 0xa4d8 | 16 from the fall of a round's last boss |
| `playing` | | `screen` 0, and `area` from 1 to 127 |
| `game_over` | | the last ship lost, until a continue |
| `cleared` | | `scene` 16 in the course's last round: 4, 6, 8 or 8, in the order above |
| `stage` | | rounds cleared, up to 8 |
| `x`, `y` | 0xb1a6, 0xb1a4 | the ship in the field, in 1/128 of a pixel, x from the left, y from the bottom. The field is wider than the screen, which scrolls with the ship |

- **0xa403 and 0x14fc1 are traps.** Both are 255 in a game and not in a demo, but the first is 0
  after a continue, and the second keeps the demo's number in a game whose coin fell during it.
- **The ending**: `cleared` turns 1 after the last boss's fall, about six seconds before the staff
  roll. There is no second loop. All four courses were played to their end.
- **Extra ships**: at every 2,000,000 points, as the DIP switch says, but as an item: a red badge
  falls, and the ship has to touch it. It takes the first place without a ship off the list and
  puts a new ship at the end, so there are five at most. In a TEAM EDIT game it only replaces a
  lost one.
- **TEAM EDIT**, three planes of one's choice, isn't in the menus: hold up while the shot takes the
  course.
- **Rank**: the DIP switch is at Normal. The rank isn't mapped.
- The attract demo loses ships, with `playing` 0.

**Proof.** The test reads the HUD off the picture of five random games: 25,175 score digits, each
once it has settled for 40 frames, none different from the RAM, none left of the number, and the
ships after each of the 10 lost ones that leave some, 140 frames after the loss. 43 ships lost
around the ends of the rounds change nothing but `lives`, and so do 41 continues. These start
around the same frames, but all ships have to be lost first, so they come later. `choices` in the
table adds another plane, TEAM EDIT, the other three courses to their end, and two extra ships.

## Reward

`stage_clear = 1.0`, `life_loss = -1.0`, `score = 0.0000035` (docs/games.md, "Reward").

- **Points**: three whole games of random play with the ship kept alive paid 47,260 to 1,348,070 a
  round, a median of 285,915 over the 18 rounds (`points` in the table), so 1.00 at this weight.
  The sixth round, a row of bosses, paid over a million each time, so about 4.
- A good player earns many times more. Log `reward_terms`.

## Credits

CONTINUE? takes a coin and Start (the script waits 160 frames for it); then the shot takes a plane.
The game goes on in the same place with three ships. The score starts again from the number of
continues: 1 after the first.

A run that may reach the ending needs `credits=1`: the env can't yet tell a clear from a GAME OVER
(docs/games.md, "Credits").

## Speed

About 3,800 frames a second in one process, while other work ran.
