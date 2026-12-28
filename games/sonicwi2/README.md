# Aero Fighters 2

Video System's vertical shooter on the Neo Geo (arcade, 1994; Sonic Wings 2 in Japan), on FBNeo. This
file says where each part of `game.toml` comes from. The runs that check it are those of every game in
`tests/pce_ram.toml` (docs/games.md, "RAM variables of a PC Engine game", and "Arcade games" there):
`tests/test_pce_ram.py`, with this game's numbers in that table.

## Buttons

- The shot (`b`) fires once a press and nothing more while held: **it has to be tapped**. In eight random
  runs of 8,000 frames with the ships refilled, tapping 1 frame on and 1 off, 2 and 2, 2 and 6 or 4 and 4
  scored 21,900 to 22,900 on average (standard deviation 1,300 to 3,800), and holding it 4,100, as much as
  not firing.
- The bomb (`a`) is the plane's special weapon and takes one off `bombs`.
- The reset takes the first plane on the select screen, the F-117. Each plane shoots differently.

## RAM variables

Offsets in `system_ram`, host-endian 16-bit words: a 68k word is `le` at its even offset, a long is
read with `swap16`, and a byte sits at its address with the last bit flipped. Each has a search
script in `searches/`.

| Variable | Offset | What it holds |
|---|---|---|
| `score_e6`, `score_e4`, `score_e2`, `score_e0` | 0xe43b, 0xe43a, 0xe43d, 0xe43c | the HUD's number, eight BCD digits in a 68k long, two in each byte, read as plain bytes. 0xe436 holds the same, but sometimes a frame late |
| `score` | | the number they make in a game, 0 outside it. After 99,999,950 it starts over |
| `reserve` | 0xe43e | ships in reserve, the HUD's icons: 2 at the start, 255 from the last ship's explosion |
| `lives` | | `reserve` plus the ship in play: 3 at the start, 0 at GAME OVER |
| `bombs` | 0xe456 | the HUD's; 2 with a new ship |
| `area` | 0xe410 | stages passed: 0 in STAGE 1, 19 in STAGE 20, the last; 255 as a game is set up |
| `stage` | | the same in a game, 0 outside it and during the set-up |
| `mode` | 0xfdb7 | the Neo Geo BIOS's player mode (68k 0x10fdb6): 1 in play, 2 at CONTINUE?, 3 from its end or the ending's until the title, 0 on the title and in the demo |
| `slot` | 0xe414 | the low byte of the ship's address: 54 or 182, the other one after every lost ship; 0 without a ship |
| `playing` | | `mode` 1 to 3 |
| `game_over` | | a game with no ship left |
| `cleared` | | `mode` 3 with a ship left: the scene after the last boss is over |
| `x`, `y` | 0x4c64 or 0x4ce4, 0x4c60 or 0x4ce0 | the ship's tail, by `slot`, in pixels from the left, and up from the top (so negative) |

- **`stage` counts stages passed, not bosses beaten**: a boss leaves after a while. With the ships
  refilled and never firing it rises at frames 8014, 15938, 17812, 27944 and 37704.
- **Twenty stages**: STAGE 11 to 20 are the first ten again and follow without a break. The ending comes
  after STAGE 20 only.
- **A lost ship comes back in place** 31 frames later, and the stage goes on: no checkpoints.
- **`score` is a sum and no `bcd` variable**: the RAM test at power-on leaves bytes that are no digits in
  the score (frames 17 to 246). A `bcd` variable fails to read then, and a recording from power-on, as a
  person's is, could not be exported. A plain byte always reads: it is six too many for every ten of its
  two digits, which the sum takes off. The RAM test leaves values over 3 in `mode`, so all of this is 0
  until a game runs.
- Before STAGE 1, on the plane select, `reserve` is 0 and then 255, and `area` 255: `area` and `slot` keep
  that out of `lives`, `stage` and `game_over`.
- Nothing found keeps the ship safe from one stage to the next. (A new ship is, while 0x4c9c, or
  0x4d1c in the other slot, is 3: to about 250 frames after the loss.) So the test's whole game fills
  `reserve` up, and loses 237 ships.
- **Not mapped**: a boss flag and the scroll; no cheap one turned up.

**Proof.** The test reads the HUD off the picture of five random games, each digit once it has settled
for 40 frames: 95,639 score digits, none different from the RAM, none left of the number, and the ship
icons after each of the 10 lost ships that leave some. It loses two ships from each of 155 places around
every stage's end. By eye, the pictures of 12 lost ships of 4 games match, the 4 GAME OVERs among them.

## Credits

CONTINUE? takes a coin and Start, from 23 to 980 frames after the last ship is lost, and the next ship
comes in at once, in the same stage, with 3 ships. The score stays; its last digit counts the
continues.

A run that may reach the ending needs `credits=1`: the env can't yet tell a clear from a GAME OVER
(docs/games.md, "Credits").
