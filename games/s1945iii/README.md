# Strikers 1945 III

Psikyo's vertical shooter (arcade, 1999; Strikers 1999 in Japan), on its SH-2 board and FBNeo
(`s1945iii.zip`). Its engine is the one of Gunbird 2 and Strikers 1945 II, with other offsets. This
file says where each part of `game.toml` comes from. The runs that check it are those of every game
in `tests/pce_ram.toml` (docs/games.md, "RAM variables of a PC Engine game", and "Arcade games"
there): `tests/test_pce_ram.py`, with this game's numbers in that table.

It runs as the Japanese version, Strikers 1999, the region this repo takes for arcade games
(`[core_options]`; FBNeo's default is International Ver B). What differs from the international
version: the notice that it is for use in Japan, so the title comes about 300 frames later, the
title itself, and Japanese texts, as the tips at CONTINUE?. Play doesn't, as far as measured: with
each version's own reset, which both start in the same stage, the test's five random games and its
whole game, both loops, lose every ship and clear every stage on the same frames, with the same
scores. Ver A scores as Ver B all along two runs of 6,000 frames. Shmups Wiki says that the
international version starts at a higher rank; nothing here shows it.

## Buttons

- The shot (`b`) **may be held**, unlike in Gunbird 2 and the two Strikers before: it goes on
  firing. Held for a while and let go, it is the Super Shot, which takes from the gauge at the
  bottom. Over 6,000 frames of random play with the ships filled up, three seeds, it scored 33,900
  to 47,000 held throughout, 13,300 to 40,200 tapped at rates from 1 frame on and 1 off to 8 and 8,
  and 42,000 to 82,700 held 120 frames and let go for 2, the most of any rate tried.
- The bomb (`a`) takes one off `bombs`.

## Reset

Coin, Start and the first plane. The d-pad and both buttons answer 120 frames after the plane is
taken, and the reset ends there. The moment the game starts picks the first stage; the
script always takes as long, so it is always the same one.

## RAM variables

Offsets in `system_ram`, host-endian 32-bit words: an SH-2 long is `le` at its address, a word `le`
at its address with the bit of 2 flipped, a byte at its address with the last two flipped. Each
plain variable has a search script in `searches/`.

| Variable | Offset | What it holds |
|---|---|---|
| `points` | 0xa2920 | the first player's score, a long. A continue starts it from 0 again, plus 1 for each continue so far |
| `score` | | `points` in a game, 0 outside one |
| `ships` | 0xa291e | the game's own count, with the ship in play: 3 at the start. A lost ship that isn't the last comes off 91 frames after the hit, as the next one arrives |
| `respawn` | 0xa2e6e | a word that counts down from 90 to 0 over those frames, and starts from 90 as the last ship is lost too; 65535 otherwise |
| `lives` | | `ships`, less one while `respawn` runs: it falls on the hit itself. The HUD draws one icon fewer |
| `bombs` | 0xa291c | 2 for a new ship |
| `power` | 0xa2956 | the shot's level, 0 for a new ship, seen up to 3. It also drops by one now and then with no ship lost |
| `clears` | 0x97d2d | stages cleared: 8 once the first loop is, 16 at the ending. The attract demos set it too |
| `mode` | 0x97bf0 | 10 in play, 8 for a frame or so between stages, 3 at both endings, 6 in the rankings after a game, 5 and 9 before the launch, 0 from power-on and 2 after a game on the title and in the demos |
| `demo` | 0x97bf4 | 1 in the attract demos |
| `music` | 0x97ade | the tune: 1 to 8 a stage's; 9, 12 and 13 a boss's; 31 the last boss's first form's; 10 after a boss, 14 the ending's, 255 none |
| `boss` | | 1 in play while a boss's tune is on |
| `stage` | | `clears` in a game, 0 outside one |
| `playing` | | `demo` 0 and `mode` 10, 8 or 3: from the launch, through the scenes, GAME OVER and the endings |
| `game_over` | | `playing` with no ship left |
| `cleared` | | `playing` with `clears` 16 |
| `x`, `y` | 0xa2902, 0xa2906 | the ship, in pixels of the upright screen, x from the left, y from the bottom |

- **A lost ship comes back in place** and the stage goes on: no checkpoints. `y` is -60 from the hit
  until the next one flies in, but only if there is a next one: it stays where the last ship was
  hit, so find hits by `lives`.
- **An extra ship comes at 600,000 points**, once: with `points` set just under a mark, `ships` went
  from 3 to 4 as it passed 600,000, and not at 200,000 to 500,000; set above it, one came at once
  and none at the marks up to 3,000,000. The proof's whole game can't show it, since it keeps
  setting `ships` to 3.
- **An episode goes through both loops**, 16 stages, about 140,000 frames of random play with the
  ships filled up.
- **`boss` follows the music**: in a whole game it came on once in each of the 16 stages and stayed
  until the boss's fall. It starts with the tune, not with the boss, which shows within about 480
  frames. By eye, a boss follows each of the 16 starts and blows up at each of the 16 ends.
- **The last boss has a first form with a tune of its own**, 31, in both loops: a pod in a ring, from
  which the winged boss hatches as tune 13 takes over. Both are one fight of `boss`. No tune but
  those in the table plays in a whole game.
- **The repo's test plays the first two stages' fights only**, both with tune 9. For 12, 13 and 31 it
  checks, without the ROM, that `boss` is 1 on them, as `pin` heard them in the whole game. That a
  boss is on the picture then was checked by eye.

**What `game.toml` can't hold: `scroll`.** From 0x97a00 to 0x98000 and from 0xa2800 to 0xa3000,
where the variables are, no word goes steadily one way through the first three stages and stands in
their boss fights. Two of them count frames.

**Proof.** `pin` played it all; the test, to stay near 5 minutes, plays the whole game only up to
the second stage's end (`tested`). It reads the HUD off the picture of five random games, each digit
once it has settled for 40 frames: 33,004 score digits, none different from the RAM, none left of
the number, and the ship icons after each of the 10 lost ships that leave some (from 100 frames on,
as the icons go with `ships`). By eye, the pictures of all 18 lost ships of 6 games match, GAME OVER
with them. In the whole game, 230 ships lost, each takes `lives` down by one.

## Reward

A stage +1, a ship -1, and 0.000017 a point: in five whole games of random play with the ships
filled up, the 80 stages paid 17,800 to 382,400 points each, 59,400 in the median, which comes to
1.0. The last stage pays far more, 355,800 and up.

## Credits

CONTINUE? takes a coin and Start from some moment between 30 and 60 frames after GAME OVER up to
950, and the ship answers 60 frames after Start. The game goes on in the same stage with 3 ships.

A run that may reach the ending needs `credits=1`: the env can't yet tell a clear from a GAME OVER
(docs/games.md, "Credits").

## Speed

About 610 frames a second in one training environment on a busy Mac, where Gunbird does 2,500. As
with Gunbird 2, on the same board, the time goes to emulating the SH-2 (`games/gunbird2/README.md`,
"Speed").
