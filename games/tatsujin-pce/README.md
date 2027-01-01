# Tatsujin (PC Engine)

Taito's version of Toaplan's vertical shooter (HuCard, 1992; Truxton elsewhere), in its Japanese
dump, whose text is in English. It runs on `mednafen_pce_fast` with no BIOS. This file says where
each part of `game.toml` comes from. The runs that check it are those of every PC Engine game
(docs/games.md, "RAM variables of a PC Engine game"): `tests/test_pce_ram.py`, with this game's
numbers in `tests/pce_ram.toml`.

## Buttons

- II (`b`, the shot) fires, and keeps firing while held.
- I (`a`, the bomb) sets off a bomb, the big skull, and `bombs` goes down by one. Seen by playing on
  from 100 moments of a game with a press of I and without: the picture differed in all of them.

## Reset

Run on the title starts the game. The ship takes off and answers the d-pad 462 frames later; the
script waits 481.

## RAM variables

Offsets in the 8 KB work RAM. Each byte but `score_millions` has a search script in `searches/`.

| Variable | Offset | What it holds |
|---|---|---|
| `score` | 0x3b to 0x3e | BCD, low byte first, every digit of the HUD's number. No encoding reads that order, so `score_units` to `score_millions` read a byte each, as plain numbers, and `score` adds them up, less six for every ten (below) |
| `lives` | 0x54 | ships in reserve, the HUD's `A=`: 2 at the start. The HUD stops at 9, the byte doesn't. It falls as the next ship comes up, about 195 frames after a ship is hit |
| `bombs` | 0x56 | the HUD's `B=`, 3 with each new ship. The HUD stops at 9, the byte doesn't |
| `credits` | 0x50 | credits left: 4 in the first game, one less after each continue, 5 on the title and in the demos |
| `playing` | | 1 from the launch of a credit's first ship to the end of GAME OVER: `credits` below 5, with `tune` 1, or 2 with no ship left |
| `place` | 0x52 | the stage the scroll has reached, 0 to 4, which isn't always a stage cleared (below) |
| `area` | 0x92 | the part of the stage; 18 from before the stage 2 boss until the scroll has passed it, then 30 |
| `routine` | 0x1ff | the bottom of the stack, so which main routine runs: 227 on the title, between a start or a continue and its stage, and for 68 frames in the ending. Between that and the stage's 228 or 229 it holds other numbers for 7 to 15 frames; a new game has cleared `place` by then |
| `stage` | | stages passed since the start, 0 to 4: `place`, less one while it is 2 with `area` 18. 0 outside a game (`credits` 5), and in a new one (`credits` 4) before its launch (`tune` not 1) while `routine` is 227 |
| `ending` | 0xa4 | 73 as the staff roll starts, up to 76 later. It stays 76 in the pass after it |
| `cleared` | | `ending` above 0, in a game, until the second pass is launched: there `ending` is 76 and `tune` 1 again |
| `tune` | 0x16b4 | a byte of the sound driver: 1 in a game, 2 from GAME OVER to the next launch and in the ending, 0 before the first game |
| `game_over` | | `tune` 2 with no ship in reserve, in a game, with `ending` 0 or, in the second pass, 76. It turns 1 about 50 frames after the last ship is hit, which `lives` doesn't count |

- **The first launch isn't a lost ship.** A new game and a continue set `lives` to 3, and it falls
  to 2 as the first ship comes up, about 180 frames later. `playing` is 0 until then, or every start
  would count a loss; the ROM sweep found that.
- **`place` turns 2 with the stage 2 boss still there**, about 1330 frames before it was beaten in
  the test's whole game. A ship lost in between goes back to where `place` is 1, and it turns 2
  again, which as `stage` would count one stage for each ship. `area` turns 30 about 700 frames
  after that kill, at the same frame when nothing is fired, and stays 18 through every loss before
  that. At the ends of stages 1, 3 and 4 a ship lost from 20 frames after the change on comes back in
  the next stage. The test loses ships around all of them.
- **`stage` counts stages passed, not bosses beaten.** It follows the scroll, and the game goes on
  whether or not the boss is beaten: with the ship protected and never firing, it rises at the
  same frame for stage 2, and the boss's 30,000 points never come. In the test's whole game the
  bosses of stages 1 and 3 scroll off the screen whole, and only stage 2's was seen beaten before
  the rise. So the `stage_clear` reward pays for getting through a stage alive.
- **It is right for one credit (`credits=1`).** A continue can take it back by one, and the same rise
  is then paid again ("Credits" below).
- **The game starts over after the ending**, at stage 0 with the ships and the score kept, and
  `lives` goes up by one and down again there, which isn't a lost ship. An episode ends at
  `cleared`, before that. People play on, so `cleared` is 0 and `game_over` works in the second pass
  too (`tests/test_tatsujin_pce.py`). In an ending reached on the last ship `game_over` also turns
  1, 1380 frames after `cleared`.
- **`tune` as the sign of GAME OVER** was checked further, since it is only the sound's: from 40
  moments all over the first pass, random play lost the last ship, and `tune` turned 2 six
  frames after the game counted it (0x43, the ships lost) each time, never before, and was 1
  again after a continue. 0x43 itself says nothing about GAME OVER once ships are won.
- **The score may hold a digit above 9.** In the test's whole game, played on into the second pass, points
  were once added in binary: 0x57 and 0x25 gave 0x7c in 0x3c, where 0x82 was right, for 59 frames until
  the next points. Nothing is lost: `score` reads it as 82. It is the only time in 300,000 frames, and
  none came in the first passes played, but read as `bcd` it would stop a recording's export.
- **`score_millions`** counts up to 3 in a run of three passes, as the HUD does, but the first pass
  ends at 846,280 points, so no script finds it.
- **The attract demos** set `lives` to 3 and take one off as the ship comes up, and lose no ship in
  the runs watched. `credits` is 5 in them, after a game too. They move `place`, and a new game keeps the
  last one's for about 80 frames, until `routine` leaves 227, so `stage` leaves out both.
- 0x57 protects the ship while it isn't 0 (the demos set it). The test's whole game holds it at 100.

The pictures of 15 lost ships (5 games of random play, `pce_ram.py losses`) show the same `lives`
and score, and GAMEOVER where `game_over` is 1. Those pictures are taken where the variables change,
so they can't show a ship the variables miss. For that, the HUD's digits were read off every frame
of 20 more games and of the test's whole game in review, with a script that isn't kept: `lives` fell
where the HUD's number did, 40 times out of 40, and the score was never apart for longer than the
HUD takes to follow (16 frames).

## Credits

After GAME OVER the title asks CONTINUE PLAY, with a countdown and the cursor on YES. It takes Run
from 181 frames after `game_over` turns 1, to about 800; later presses find the title and start a
new game. A continue goes on with 2 ships in reserve and the score at 0, and the ship answers the
d-pad 184 to 226 frames after Run, by stage.

A continue mostly goes on in the same stage. When the last ship is lost near the end of stage 2 or 3,
shortly before or after `stage` rises, it can restart before the boss instead: `stage` is then one
lower and rises a second time, about 4700 frames later (34 of 82 continues from places around the
end of stage 2). A spare ship lost there doesn't do that. Training with more than one credit
would pay that stage twice.

There are four continues. At the fifth GAME OVER the title comes back with no choice, and the
same presses start a new game at stage 0: **`credits` has to be 5 or less**.

Like Gunhed, the game also needs `credits=1` for a run that may reach the ending: the env can't yet tell
a clear from a GAME OVER (docs/games.md, "Credits").
