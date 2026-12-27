# Final Soldier (PC Engine)

Hudson's vertical shooter (HuCard, 1991), in its Japanese dump, whose text is in English. It runs
on `mednafen_pce_fast` with no BIOS. This file says where each part of `game.toml` comes from. The
runs that check it are those of every PC Engine game (docs/games.md, "RAM variables of a PC Engine
game"): `tests/test_pce_ram.py`, with this game's numbers in `tests/pce_ram.toml`.

## Buttons

- II (`b`, the shot) fires, and keeps firing while held.
- I (`a`, the bomb) blows up the helper craft in a spiral of blasts across the screen, and does
  nothing without a helper. Seen by playing on from 100 moments of a game with a press of I and
  without: the picture differed in 91.
- Select changes the ship's speed (the arrows under the score), and no policy can press it
  (docs/actions.md).

## Reset

Run skips the intro, and Run on the title starts NORMAL GAME. The ship takes off and answers the
d-pad 213 frames after that Run; the script waits 222.

## RAM variables

Offsets in the 8 KB work RAM. Each byte has a search script in `searches/`.

| Variable | Offset | What it holds |
|---|---|---|
| `score` | 0xfd to 0xff | BCD, high byte first, in hundreds: `score_millions` is the first byte and `score_hundreds` the other two, since no search view reads three. The HUD's last two digits are always 0, and it follows a few frames later |
| `lives` | 0xfc | ships in reserve, as the HUD shows them: 2 at the start |
| `scene` | 0x1e | 3 in a stage, 2 while one is set up, 4 on the menu after GAME OVER, 5 in the ending, 0 and 1 in the intro and on the title |
| `game_over` | 0x1e | `scene` 4. It comes about 65 frames after the last ship is hit, which `lives` doesn't count, much as `lives` falls about 40 frames after the others are |
| `playing` | 0xc5 | 1 from Run on the title until the game is left on the menu, so in the ending and at GAME OVER too. In the demos 0, and 255 as one fades out |
| `stage` | 0xd0 | 1 to 7, up by one while the next stage is set up. It stays 7 in the ending, so the last clear is `cleared` alone |
| `cleared` | | `scene` 5 with `playing` |

- **After the ending** `scene` is 4 again, on a "GOOD JOB!! GAME OVER" screen, so `game_over` turns
  1 there as well. An episode ends at `cleared`, about 5500 frames before that.
- **The attract demos** lose ships, `lives` going down as in a game, and stop before the last one.
  `playing` was watched in those after a game as well (`pce_ram.py timing --down 2` leaves the menu
  by GAME OVER), and the test leaves the menu, which waits for good, in the same way.
- **Points add ships**: four in the whole game of the test, 6 in reserve at the end.
- The timer of a new ship's protection (0xdc, 119 frames) keeps the ship alive for the test's whole
  game: 100 written into it every 20 frames.

The pictures of 15 lost ships (5 games of random play, `pce_ram.py losses`) show the same `lives`
and score, and the menu after GAME OVER where `game_over` is 1. Those pictures are taken where the
variables change, so they can't show a ship the variables miss. For that, the HUD's digits were read
off every frame of 20 more games and of the test's whole game in review, with a script that isn't
kept: `lives` fell where the HUD's number did, 40 times out of 40, and the score was never apart for
longer than the HUD takes to follow (16 frames).

## Credits

The menu after GAME OVER takes Run from 65 frames after `game_over` turns 1, with the cursor on
CONTINUE, and waits for good. The stage starts again with 2 ships in reserve and the score at 0. The
ship answers the d-pad 58 to 62 frames after Run in stages 2 to 7, and 223 in stage 1, where it
takes off first. The script waits 100, so a continue in stage 1 goes on with about 120 frames in
which presses do nothing. The test continues three times in a row; no limit was looked for.

Like Gunhed, the game needs `credits=1` for a run that may reach the ending: the env can't yet tell
a clear from a GAME OVER (docs/games.md, "Credits").
