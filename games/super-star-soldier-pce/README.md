# Super Star Soldier (PC Engine)

Kaneko and Hudson's vertical shooter (HuCard, 1990), in its USA dump. It runs on
`mednafen_pce_fast` with no BIOS. This file says where each part of `game.toml` comes from. The
runs that check it are those of every PC Engine game (docs/games.md, "RAM variables of a PC
Engine game"): `tests/test_pce_ram.py`, with this game's numbers in `tests/pce_ram.toml`.

## Buttons

- II (`b`, the shot) fires, and keeps firing while held.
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
| `score` | 0x1f01 to 0x1f03 | BCD, in hundreds, least significant byte first. No encoding reads that, so `score_hundreds`, `score_ten_thousands` and `score_millions` read a byte each and `score` adds them up. The HUD's last two digits are always 0 |
| `lives` | 0x6f | the ships in reserve, the HUD's number: 2 at the start, 0 while the last ship plays |
| `game_over` | 0x1f1b | 1 from the moment the last ship is gone, when GAME OVER comes up, until a continue |
| `playing` | 0xf0b | 1 from Run on the title. After a game it stays 1 on the title, where no ship can be lost, until the demo starts |
| `stage` | 0x1f13 | stages cleared: 0 in STAGE 1, 7 in STAGE 8, 8 from STAGE 8's clear through the ending |
| `cleared` | | `stage` at 8 while `playing`: the demo shows stage 8 too |
| `shield` | 0x6a | hits the shield still takes: 3 from a new one, 0 without |

- **The attract demo** loses ships and gets them back, with `lives` going down and up as in a
  game and `stage` at 0, 2, 5 and 8, so without `playing` it would count lost ships and a clear.
- **Points add ships**: seven in the whole game of the test, up to 9 in reserve.
- The shield keeps the ship alive for the test's whole game: 3 written into it every 20 frames.

The pictures of 15 lost ships (5 games of random play, `pce_ram.py losses`) show the `lives` and the
`score` the variables hold, and GAME OVER where `game_over` is 1. Those pictures are taken where the
variables change, so they can't show a ship the variables miss. For that, the HUD's digits were read
off every frame of 20 more games and of the test's whole game in review, with a script that isn't
kept: `lives` fell where the HUD's number did, 40 times out of 40, and the score was never apart for
longer than the HUD takes to follow (16 frames).

## Credits

After GAME OVER a screen shows the score and CONTINUE / GAME OVER, with the cursor on CONTINUE. It
takes Run from 923 frames after `game_over` turns 1 and waits for as long as was tried (2000
frames), so the test leaves it by GAME OVER to watch the demo after a game. The next ship answers
the d-pad 228 to 248 frames after Run, by stage, in the same stage, with 2 ships in reserve and the
score at 0. The test continues three times in a row; no limit was looked for.

Like Gunhed, the game needs `credits=1` for a run that may reach the ending: the env can't yet tell
a clear from a GAME OVER (docs/games.md, "Credits").
