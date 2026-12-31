# Soldier Blade (PC Engine)

Hudson's vertical shooter (HuCard, 1992), in its USA dump. It runs on `mednafen_pce_fast` with no
BIOS. This file says where each part of `game.toml` comes from. The runs that check it are those of
every PC Engine game (docs/games.md, "RAM variables of a PC Engine game"):
`tests/test_pce_ram.py`, with this game's numbers in `tests/pce_ram.toml`.

## Buttons

- II (`b`, the shot) fires, and keeps firing while held.
- I (`a`, the bomb) spends the power-up in stock on a special attack: the helper's charge, green
  spheres or a wide beam, by the power-up's colour. It does nothing without one. Seen by playing on
  from 100 moments of a game with a press of I and without: the picture differed in 95, and `bombs`
  went down by one.
- Select changes the ship's speed (LOW and HIGH in the corner), and no policy can press it
  (docs/actions.md).

## Reset

Run skips the intro, and Run on the title starts NORMAL GAME. The ship is launched from a carrier
and answers the d-pad 829 frames after that Run; the script waits 847.

## RAM variables

Offsets in the 8 KB work RAM. Each byte but `score_e7` has a search script in `searches/`.

| Variable | Offset | What it holds |
|---|---|---|
| `score` | 0x15dc to 0x15e1 | a digit a byte, from the hundreds up. No encoding reads the lowest digit first, so `score_e2` to `score_e7` read a digit each and `score` adds them up. The HUD's last two digits are always 0 |
| `lives` | 0x16aa | the ships with the one in play, one more than the HUD shows: 3 at the start |
| `game_over` | | `lives` at 0 in a game, from the hit that takes the last ship. A ship written into `lives` after that doesn't bring the game back, so the episode can end there |
| `bombs` | 0x1750 | power-ups in stock, 0 to 3, the icons under the ships |
| `stage` | 0x456 | the operation, 1 to 7, up by one about 110 frames before the next one's picture. It stays 7 in the ending, so the last clear is `cleared` alone |
| `scene` | 0x455 | 0 while an operation plays, 1 on the title, 7 in the intro, 8 then 4 in the ending |
| `demo` | 0x1f | 1 from the start of an attract demo until Run is pressed |
| `story` | 0x15eb | 1 in the ending |
| `playing` | | `scene` 0 and `demo` 0, with `stage` above 0, since `scene` is 0 in the first frames from power-on too |
| `cleared` | | `scene` 8 or `story` 1: `scene` moves on to 4 later, and `story` turns 1 about 150 frames after `scene` turns 8 |

- **The attract demo** ends with a lost ship, `lives` going down as in a game. `story` is 2 in the
  demos from power-on, which looks like the flag for them, but it stays 0 in the first demo after
  a game. The number of the demo (0x15e5) isn't one either: it stays set in a game started from the
  title after a demo.
- **`score_e7`** was seen by writing 9999900 into the digits: the next points made the HUD show
  10000200 and the byte 1. No run gets there, so no script finds it.
- **Points add ships**: seven in the whole game of the test, 9 on the HUD at the end.
- The timer of a new ship's protection (0x9d, 90 frames) keeps the ship alive for the test's whole
  game: 90 written into it every 20 frames.

The pictures of 15 lost ships (5 games of random play, `pce_ram.py losses`) show one ship less than
`lives`, the score, and GAME OVER where `game_over` is 1. Those pictures are taken where the
variables change, so they can't show a ship the variables miss. For that, the HUD's digits were read
off every frame of 20 more games and of the test's whole game in review, with a script that isn't
kept: `lives` fell where the HUD's number did, 40 times out of 40, and the score was never apart for
longer than the HUD takes to follow (16 frames).

## Credits

After GAME OVER the title comes back with the cursor on CONTINUE. It mostly takes Run from 318 to
320 frames after `game_over` turns 1, but in 5 of 98 GAME OVERs around the ends of the operations
only from 354 to 400 (why isn't known). An earlier press is lost, and the episode would sit on the
title, so the script waits 450. Any wait from 400 to 1250 worked in all of 49, but the title doesn't
stay for good: without input the intro and the demo follow, and CONTINUE is there again on each
title. The operation starts again with 3 ships and the score at 0. The ship answers the d-pad 209 to
225 frames after Run in operations 2 to 5, 827 in operation 1, which has the launch scene, 731 in
operation 6 and 499 in operation 7. After Run the script waits 250, so a continue in those three
goes on with up to 580 frames in which presses do nothing. The test continues three times in a row;
no limit was looked for.

Like Gunhed, the game needs `credits=1` for a run that may reach the ending: the env can't yet tell
a clear from a GAME OVER (docs/games.md, "Credits").
