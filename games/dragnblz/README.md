# Dragon Blaze

Psikyo's vertical shooter (arcade, 2000), on its SH-2 board and FBNeo (`dragnblz.zip`). Its engine is
the one of Gunbird 2, Strikers 1945 II and III, with other offsets. This file says where each part of
`game.toml` comes from. The runs that check it are those of every game in `tests/pce_ram.toml`
(docs/games.md, "RAM variables of a PC Engine game", and "Arcade games" there):
`tests/test_pce_ram.py`, with this game's numbers in that table.

It runs as the Japanese version, the region this repo takes for arcade games (`[core_options]`;
FBNeo's default is World). That one shows a notice at boot, so the title comes later, and Japanese
texts. Two runs of 6,000 frames of the same random play give the same score, position and lives all
along in both versions, started at the same frame.

## Buttons

- The shot (`b`) **may be held**: it goes on firing. Held for a while and let go, it is the magic
  shot, which takes from the gauge at the bottom. Over 6,000 frames of random play with the ships
  filled up, three seeds, it scored 24,100 to 35,100 held throughout, 9,900 to 17,500 tapped at
  rates from 1 frame on and 1 off to 20 and 2, and 23,300 to 34,800 held 60 to 120 frames and let go
  for 2.
- The bomb (`a`) takes one off `bombs`. The whole picture, HUD and all, flashes red while it burns.
- The third button (`y`) sends the dragon ahead, and calls it back to its rider. Random play presses
  only the shot, so none of the numbers here covers it.

## Reset

Coin, Start and the first rider. The d-pad and the bomb answer 60 frames after the rider is taken;
the reset ends after 120. The first stage is always the same one, as the script always takes as
long.

## RAM variables

Offsets in `system_ram`, host-endian 32-bit words: an SH-2 long is `le` at its address, a word `le`
at its address with the bit of 2 flipped, a byte at its address with the last two flipped. Each
plain variable has a search script in `searches/`.

| Variable | Offset | What it holds |
|---|---|---|
| `points` | 0xa1134 | the first player's score, a long. A continue starts it from 0 again, plus 1 for each continue so far |
| `score` | | `points` in a game, 0 outside one |
| `ships` | 0xa1132 | the game's own count, with the ship in play: 3 at the start. A lost ship that isn't the last comes off 91 frames after the hit, as the next one arrives |
| `respawn` | 0xa170e | a word that counts down from 90 to 0 over those frames, and starts from 90 as the last ship is lost too; 65535 otherwise |
| `lives` | | `ships`, less one while `respawn` runs: it falls on the hit itself. The HUD draws one icon fewer |
| `bombs` | 0xa1130 | 2 for a new ship |
| `power` | 0xa116a | the shot's level, 0 for a new ship, seen up to 3 |
| `clears` | 0x96bc1 | stages cleared: 7 once the first loop is, 14 at the ending. The attract demos set it too |
| `mode` | 0x96aa4 | 10 in play, 8 between stages, 3 at both endings, 6 in the rankings after a game, 5 and 9 before the launch, 0 from power-on and 2 after a game on the title and in the demos |
| `demo` | 0x96aa8 | 1 in the attract demos |
| `boss_state` | 0xac8d0 | 1 from a boss's arrival until the next stage begins |
| `boss` | | 1 in play from a boss's arrival until its stage is cleared |
| `stage` | | `clears` in a game, 0 outside one |
| `playing` | | `demo` 0 and `mode` 10, 8 or 3: from the launch, through the scenes, GAME OVER and the endings |
| `game_over` | | `playing` with no ship left |
| `cleared` | | `playing` with `clears` 14 |
| `x`, `y` | 0xa10fa, 0xa10fe | the ship, in pixels of the upright screen, x from the left, y from the bottom |

- **A lost ship comes back in place** and the stage goes on: no checkpoints. `y` is -32 from the hit
  until the next one flies in, but only if there is a next one: it stays where the last ship was
  hit, so find hits by `lives`.
- **An extra ship comes at 600,000 points**, once: with `points` set just under a mark, `ships` went
  from 3 to 4 as it passed 600,000, and not at 200,000 to 500,000; set above it, one came at once
  and none at the marks up to 3,000,000. The proof's whole game can't show it, since it keeps
  setting `ships` to 3.
- **An episode goes through both loops**, 14 stages, about 138,000 frames of random play with the
  ships filled up.
- **`boss` is a flag of the game's own**, not its music as in the sister games. In a whole game it
  came on once in each of the 14 stages. By eye, a boss or its forerunners are on the picture 120
  frames after each start. It stays on over the boss's fall, until `clears` goes up.

**What `game.toml` can't hold: `scroll`.** From 0x96800 to 0x97000 and from 0xa1000 to 0xa1800, where
most of the variables are, no word goes steadily one way through the first three stages and stands in
their boss fights. Two of them count frames.

**Proof.** `pin` played it all; the test, to stay near 5 minutes, plays the whole game only up to
the second stage's end (`tested`). It reads the HUD off the picture of five random games, each digit
once it has settled for 40 frames: 41,588 score digits, none different from the RAM, none left of
the number, and the ship icons after each of the 10 lost ships that leave some (from 100 frames on,
as the icons go with `ships`). The 1,450 frames in which a bomb tints the HUD aren't read: the test
knows them by the "1P:" beside the score (`hud.mark`). By eye, the pictures of all 18 lost ships of 6
games match, GAME OVER with them. In the whole game, 255 ships lost, each takes `lives` down by one.

## Reward

A stage +1, a ship -1, and 0.000028 a point: in five whole games of random play with the ships
filled up, the 70 stages paid 16,200 to 361,300 points each, 35,650 in the median, which comes to
1.0. The last stage pays far more, 321,800 and up.

## Credits

CONTINUE? takes a coin and Start from some moment between 30 and 60 frames after GAME OVER up to
1,050, and the ship answers 60 frames after Start. The game goes on in the same stage with 3 ships.

A run that may reach the ending needs `credits=1`: the env can't yet tell a clear from a GAME OVER
(docs/games.md, "Credits").

## Speed

About 540 frames a second in one training environment on a busy Mac, where Gunbird does 2,500. As
with Gunbird 2, on the same board, the time goes to emulating the SH-2 (`games/gunbird2/README.md`,
"Speed").
