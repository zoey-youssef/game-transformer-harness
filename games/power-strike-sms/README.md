# Power Strike

Compile's vertical shooter, Aleste in Japan, as Sega published it for the Master System in 1988, on
Genesis Plus GX. This file says where each part of `game.toml` comes from. The runs that check it are
those of every game in `tests/pce_ram.toml` (docs/games.md, "RAM variables of a PC Engine game", and
"Master System games" there): `tests/test_pce_ram.py`, with this game's numbers in that table.

## Buttons

- The shot (`b`, button 1) goes on firing while held. Over 8,000 frames of random play with the ships
  filled up, three seeds, it scored 20,200 to 28,120 points held, 28,880 to 38,740 tapped 2 frames on
  and 2 off, and 17,410 to 17,990 at 8 and 8.
- `a` (`aux1`, button 2) fires the numbered weapon, a second gun beside the shot. The HUD has its number
  above the ships and, for most of them, what is left of it between the two. A numbered item brings
  another.
- There is no bomb.

## RAM variables

Offsets in `system_ram`, the 8 KB at $C000. Each plain variable has a search script in `searches/`.

| Variable | Offset | What it holds |
|---|---|---|
| `points` | 0xef8 | the score in tens, eight BCD digits, the highest first; the HUD adds a 0. The first two are always 0. It stays on the title and runs in the demos |
| `score` | | `points` in a game, 0 outside one, and after a lost game that the game pays for its last boss |
| `ships` | 0x812 | ships with the one in play, 3 at the start, 0 from the frame the last is lost; it falls on the hit. The HUD draws the ones in reserve |
| `lives` | | `ships` in a game, but still 1 after the last one is lost, until GAME OVER; 0 outside a game |
| `round` | 0x843 | the round, 1 to 6, 0 at the ending. It stays on the title |
| `stage` | | rounds cleared: 0 in ROUND 1, 6 from the last boss's fall on. On the title and in the menu too, where it says which round CONTINUE GAME goes back to |
| `screen` | 0x50 | 1 in play, in the demos too, 8 on the title, 17 in the menu |
| `flags` | 0x810 | 128 in a demo (`demo`), 2 from GAME OVER until the title (`over`), 8 from the last boss's fall on (`won`), others for a frame or as a round ends |
| `playing` | | `screen` 1 and no `demo`, until the title comes back |
| `game_over` | | `over` in a game |
| `cleared` | | `won` in a game with a ship left, and no GAME OVER |
| `x`, `y` | 0x402, 0x401 | the ship, in pixels from the left and the top |

- **A lost ship comes back** where the round has got to, which goes on: no checkpoints.
- **`stage` counts rounds passed, not bosses beaten.** With the ship kept alive and never firing,
  ROUND 1 to 5 end all the same, 13,500 to 32,700 frames after their start, whether the ship moves or
  not. Only ROUND 6 needs its boss beaten: it doesn't end in 60,000 frames without a shot.
- **Extra ships** come at 20,000 points, 100,000 and every 100,000 from there.
- **The last ship counts as lost at GAME OVER**, some 110 to 130 frames after the hit, not at it: the
  points its last shots make may still win an extra ship, and the game then goes on with that one.
  `choices` in the table has such a game. The ship won back is never taken off `lives`, so the reward
  doesn't count it as lost.
- **The last boss may fall just after the last ship.** That is a GAME OVER, without an ending, and
  `cleared` stays 0. The game still pays its 2,000,000 points and fills up the ships with them, which
  neither `score` nor `lives` shows.
- **`cleared` is the last boss's fall.** The game pays 2,000,000 points about 250 frames later, which an
  episode leaves out: they would count as 58 rounds.
- **Not mapped**: a boss flag and the scroll. Each round has several fortresses that stop the scroll,
  and not only the boss at its end.

**Proof.** The test reads the HUD off the picture of five random games, each digit once it has settled
for 40 frames: 15,786 score digits, none different from the RAM, none left of the number, and the ships'
number after each of the 10 lost ships that leave some. 747 digits weren't clear: the game draws the
score with its sprites, which it drops where too many share a line. By eye, the pictures of all 18 lost
ships of 6 games match, the 6 last ones among them. In the whole game, 720 ships lost, each takes `lives`
down by one.

## Reward

A round +1, a ship -1, and 0.000029 a point: in three whole games of random play with the ships filled
up, the 18 rounds paid 34,600 points each in the median, which comes to 1.0. The last round pays about
six times that, 203,610 and up: at its boss, random play goes on scoring until it happens to win.

## Credits

After GAME OVER the title has CONTINUE GAME, already chosen, as often as it's asked: the same round from
its start, with 3 ships and the score at 0. **ROUND 6 is the exception**: its continue goes back to ROUND
5 (`odd` in the table), so with more than one credit ROUND 5 is paid again after each of them. No other
continue pays a cleared round twice, in a person's recording either. A press counts from about 20 frames
after GAME OVER comes up. Left alone, the title comes back after about 1,600 frames.

A run that may reach the ending needs `credits=1`: the env can't yet tell a clear from a GAME OVER
(docs/games.md, "Credits").

## Speed

About 5,800 frames a second in one training environment on a busy Mac, where Gunbird does 3,800.
