# Super Star Soldier (PC Engine)

Kaneko and Hudson's vertical shooter (HuCard, 1990), in its USA dump. It runs on
`mednafen_pce_fast` with no BIOS. This file says where each part of `game.toml` comes from. The
runs that check it are those of every PC Engine game (docs/games.md, "RAM variables of a PC
Engine game"): `tests/test_pce_ram.py`, with this game's numbers in `tests/pce_ram.toml`.

## Buttons

- II (`b`, the shot) fires, and keeps firing while held. Tapping it is worse: in 8,000 protected
  frames of random play (six seeds) the shot held scored 67,417 on average, tapped 2 frames on and
  2 off 62,133, 8 and 8 51,467.
- I (`a`) turns the options (the small ships an item gives) by a quarter, from the ship's sides to
  its front and back. Without options it does nothing. It isn't a bomb, and the game has none,
  so its slot is `aux1`, as for the options' formation in Armed Police Batrider. Seen by playing
  on from 100 moments of a game with a press of I and without.
- Select changes the ship's speed, and no policy can press it (docs/actions.md).

## Reset

Run on the title starts NORMAL GAME. The ship answers the d-pad 230 frames after Run; the script
waits 248.

## RAM variables

Offsets in the 8 KB work RAM. Each byte has a search script in `searches/`.

| Variable | Offset | What it holds |
|---|---|---|
| `score` | 0x1f01 to 0x1f03 | BCD, in hundreds, least significant byte first. No encoding reads that, so `score_hundreds`, `score_ten_thousands` and `score_millions` read a byte each and `score` adds them up, in a game; 0 outside it, and while `set_up` is 0 with `ship` and `area` 0. The HUD's last two digits are always 0 |
| `lives` | 0x6f | the ships in reserve, the HUD's number: 2 at the start, 0 while the last ship plays |
| `game_over` | 0x1f1b | 1 from the moment the last ship is gone, when GAME OVER comes up, until a continue |
| `started` | 0xf0b | 1 from Run on the title. After a game it stays 1 on the title until the demo starts, with that game's `area` and score still in RAM |
| `mode` | 0x1f19 | 0 in NORMAL GAME, 1 and 2 in the 2 and 5 minute games |
| `playing` | | `started` 1 and `mode` 0, but not on the title after a game: `ship` is 255 from the last ship's loss to the next start, and `game_over` turns 0 on the way to the title. `mode` follows the title's cursor, so without that the last game would be paid again as Select comes back to NORMAL GAME. After the ending `started` is 0 |
| `area` | 0x1f13 | stages cleared: 0 in STAGE 1, 7 in STAGE 8, 8 from STAGE 8's clear through the ending |
| `part` | 0x25, 0x26 | which part of the stage plays: 544 in the last boss's last one, in stage 8 |
| `core` | 0x98 | the type of the object in slot 9: 156 is the boss's core, in that part |
| `ship` | 0x63 | 5 and more from a hit until the next ship, 0 to 4 otherwise |
| `set_up` | 0x54 | the high byte of the pointer to the stage's data (0x53 is the low one): 96 to 100 in every stage, from a table in the ROM by `area`. 0 from the game's reset until a stage is set up: the reset clears the RAM up to 0x1eff, so this, `started` and `ship` too, and keeps `score` and `area` |
| `stage` | | `area` while `playing`, and 8 from `cleared` on; else 0 |
| `cleared` | | `part` 544 without the core, in stage 8 with a ship in play, or `area` 8; only while `playing`, as the demo shows stage 8 too |
| `shield` | 0x6a | hits the shield still takes: 3 from a new one, 0 without |

- **The attract demo** loses ships and gets them back, with `lives` going down and up as in a
  game and `area` at 0, 2, 5 and 8, so without `playing` it would count lost ships and a clear.
- **Only NORMAL GAME is play.** Select on the title, which no policy can press, also offers
  2 and 5 minute games (8 in `area`, as in the ending). They pay nothing, and no variable says that they
  are played or cleared; the apps don't rewind their lost ships either.
- **The clear counts from the last boss's fall.** The game's own STAGE 8 CLEAR (`area` 8) comes 523
  frames later, or never: the game has 40 slots for objects (their types are at 0x90 to 0xb7), and
  the boss sheds red clusters that fill them. Without a free slot at the fall the object that runs
  the clear is never made, and the ship flies on for good.
  - In 19 of 38 plays of the last fight no slot was free and no clear came. With three slots freed a
    frame before the fall, all of them cleared. In the fight that was followed the slots were full
    about 70 seconds into the boss's last form, so a quick kill should be safe.
  - It looks like the original game's own fault and not the emulator's, since it follows from the
    game's table alone, but no console and no other core was tried.
  - **A ship that explodes as the boss falls** gets no clear, from the game either: with ships left
    stage 8 starts again, and the boss's next fall counts; on the last ship it is GAME OVER.
  - **Between the fall and STAGE 8 CLEAR** no ship was lost in 380 plays without the shield, so a
    recording that goes on pays nothing more.
- **A new game after the game's own reset** keeps the last one's score for 51 frames after Run, when
  `started` and `playing` are 1 already, so it would be paid again. `set_up` is 0 on them. The game
  resets itself after the ending, and **Run held with Select added resets it at any time**, in a stage
  or at GAME OVER. `ship` alone is no sign: it is 0 as each stage starts and as some new ships appear,
  with the points on. By the menu after GAME OVER there is no reset, and `ship` is 255 until Run.
- **Points add ships**: seven in the whole game of the test, up to 9 in reserve.
- The shield keeps the ship alive for the test's whole game: 3 written into it every 20 frames.

The pictures of 15 lost ships (5 games of random play, `pce_ram.py losses`) show the `lives` and the
`score` the variables hold, and GAME OVER where `game_over` is 1. Those pictures are taken where the
variables change, so they can't show a ship the variables miss. For that, the HUD's digits were read
off every frame of 20 more games and of the test's whole game in review, with a script that isn't
kept: `lives` fell where the HUD's number did, 40 times out of 40, and the score was never apart for
longer than the HUD takes to follow (16 frames).

## Reward

`stage_clear = 1.0`, `life_loss = -1.0`, `score = 0.0000048` (docs/games.md, "Reward").

- **Points**: three whole games of random play with the ship kept alive paid 115,300 to
  444,000 a stage before the last one, and about 2,586,100 in that. The median
  over all 24 is 203,400 (`points` in the table), so 0.98 at this weight (0.88 for
  the median without the last stages).
- **The last stage** pays its +1 as `cleared` turns 1, which ends the episode.

## Credits

After GAME OVER a screen shows the score and CONTINUE / GAME OVER, with the cursor on CONTINUE. It
takes Run from 923 frames after `game_over` turns 1 and waits for as long as was tried (2000
frames), so the test leaves it by GAME OVER to watch the demo after a game. The next ship answers
the d-pad 228 to 248 frames after Run, by stage, in the same stage, with 2 ships in reserve and the
score at 0. The test continues three times in a row; no limit was looked for.

Like Gunhed, the game needs `credits=1` for a run that may reach the ending: the env can't yet tell
a clear from a GAME OVER (docs/games.md, "Credits").
