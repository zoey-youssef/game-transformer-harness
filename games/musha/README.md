# M.U.S.H.A.

Compile's vertical shooter (Genesis, USA, 1990), on Genesis Plus GX. It may be trained on
like any other game: none is held out of training (decided by Zoey, 2026-12-27). This file says where
each part of `game.toml` comes from. The runs that check it are those of every game in
`tests/pce_ram.toml` (docs/games.md, "RAM variables of a PC Engine game", and "Mega Drive games"
there): `tests/test_pce_ram.py`, with this game's numbers in that table.

## Buttons

- The shot (`a`, the console's C) goes on firing while held. Tapping it brought no clear gain.
- The special weapon (`b`, the console's B) does nothing until one is picked up, then fires while
  held, together with the shot. It is no bomb with a stock, so there is no `bombs`.
- The console's A (`y`, `aux1`) changes the pods' formation, one further with each press: the HUD's
  FORM.
- The core gives the shot to RetroPad A. Pressing only `b`, a player never fires, and the first boss
  stays for good.

## RAM variables

Offsets in `system_ram`, host-endian 16-bit words: a 68k word is `le` at its even offset, a long is
read with `swap16`, and a byte sits at its address with the last bit flipped. Each has a search
script in `searches/`.

| Variable | Offset | What it holds |
|---|---|---|
| `points` | 0xd124 | the score in tens, eight BCD digits in a 68k long; the HUD fills it up to nine digits with zeros. The demos score too |
| `score` | | `points` in a game, 0 outside it |
| `lives` | 0xd112 | ships with the one in play: 3 at the start, 0 from the last one's loss. The HUD shows one less |
| `pods` | 0xd11e | the pods in reserve, the HUD's number |
| `area` | 0xfe02 | the stage, 1 to 7, as CONTINUE keeps it: the title and the demos leave it |
| `place` | 0xf624 | the same in a game; 8 once the last boss is beaten, 9 in the staff roll. The demos move it |
| `stage` | | `area`, and 8 from the last boss's fall on |
| `mode` | 0xf601 | 8 in a stage, of a game or a demo; 0 and 16 on the titles, 20 in the staff roll |
| `demo` | 0xf783 | 255 in the attract demos, 0 in a game |
| `ship` | 0xe000 | 11 from the last ship's loss through GAME OVER, 0 while a stage loads, 242 on the title and as a game starts |
| `playing` | | `mode` 8, no `demo`, and a ship left (with `ship` not 242) or `ship` 11 |
| `game_over` | | the same with no ship left and `ship` 11 |
| `cleared` | | `place` 8 |
| `x`, `y` | 0xe008, 0xe004 | the ship, in pixels from the left and the top |

- **`stage` rises when the boss is beaten**, in every stage: a ship protected from the start of the
  stage and never firing doesn't pass STAGE 1 to 4 and 7 in 60,000 frames. In 5 and 6 it may, by ramming
  the boss, and gets the boss's bonus (1,000,000 points or more). In the test's whole game `stage` rises
  at frames 33650, 51933, 69878, 90971, 114893 and 134528, and the last boss falls at 170862.
- **The game goes on after `cleared`**: a docking scene with enemies, where ships can still be lost, to
  GAME OVER even, and where points come in plenty (100 million in one run). An episode ends before it,
  so none of that counts.
- **A lost ship comes back in place**, and the stage goes on: no checkpoints.
- **0xfff0 looks like the demo's number**, 0 in a game from the reset. It keeps its value after a
  demo, so a game started then would read as one. 0xf783 doesn't.
- **A new game loads with `mode` 8** for about 15 frames, with no ship if one was played before,
  or with a demo's ships and score. `ship` keeps both apart from play and GAME OVER.
- 0xe01f protects the ship, counting down. The test's whole game holds it, and loses no ship.
- The attract demos lose ships too, with `playing` 0.
- **Not mapped**: a boss flag and the scroll; no cheap one turned up.

**Proof.** The test reads the HUD off the picture of five random games, each digit once it has
settled for 40 frames: 57,130 score digits, none different from the RAM, and the ships' number after
each of the 11 lost ships that leave some. By eye, the pictures of all 13 lost ships of 4 games match,
the 4 GAME OVERs among them. Ships lost from 49 places around the ends of the stages never take
`stage` back.

## Reward

`stage_clear = 1.0`, `life_loss = -1.0`, `score = 0.00000046` (docs/games.md, "Reward").

- **Points**: three whole games of random play with the ship kept alive paid 1,294,050 to
  3,413,890 a stage before the last one, and about 16,458,410 in that. The median
  over all 21 is 2,170,300 (`points` in the table), so 1.00 at this weight (0.84 for the median
  without the last stages).
- **The last stage** pays its +1 as `cleared` turns 1, which ends the episode.
- The last stage's 16,000,000 come with its boss and pay about 7.5. The 100,000,000 that the ending
  adds come after `cleared`, so outside the episode.

## Credits

After a GAME OVER in STAGE 2 or later the title has a third entry, CONTINUE, with the cursor on it. It
starts the stage the game ended in, with 3 ships and the score at 0, as often as it's asked. After
STAGE 1 the title has only GAME START, and the same script starts that stage again.

The first Start leaves the logo and the opening for the title. It counts from 780 to 1070 frames after
the last ship is lost, in every stage, and again once the title is up; the second does from 120 frames
after it. The script brought the game back in the same stage 49 times out of 49, the last ship lost at
places around every stage's end.

A run that may reach the ending needs `credits=1`: the env can't yet tell a clear from a GAME OVER
(docs/games.md, "Credits").
