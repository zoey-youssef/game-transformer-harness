# Robo Aleste

Compile's vertical shooter for the Sega CD (1992, USA, published by Tengen), the American
release of *Dennin Aleste*. It runs on `genesis_plus_gx` from its disc: a cue sheet and 17
tracks (docs/games.md, "Discs"). `game.toml` here is the config; this file says where each
part of it comes from, so it can be checked again (for example after a core bump).

It may be trained on like any other game: none is held out of training (decided by Zoey,
2026-12-27).

The runs that check the RAM variables are those of every game in `tests/pce_ram.toml`
(docs/games.md, "RAM variables of a PC Engine game", and "Mega Drive games" and "Mega-CD games"
there): `tests/test_pce_ram.py`, with this game's numbers in that table.

## Disc

The tracks are Redump's for *Robo Aleste (USA)*, disc 59313 (track sizes, CRC-32s and SHA-1s
from its page), which the user's dump matches: Track 01 is the data track (Mode 1, 2352-byte
sectors) and 02-17 are CD-DA music. The cue sheet isn't hashed (docs/games.md, "Discs");
Redump's names each track in a `FILE` line with an `INDEX 00` pregap for the audio tracks.

## BIOS and region

The USA disc boots on the USA BIOS, `bios_CD_U.bin` (`[[bios]]`, the hashes of the user's
dump; it reports itself as version 1.10). Genesis Plus GX picks the BIOS for the region it
runs in, so `core_options` pins `genesis_plus_gx_region_detect = "ntsc-u"`: with all three
BIOS files in the system directory (docs/roms.md, "Data directory") the BIOS it boots doesn't
depend on detection (auto detection also picks USA for this disc). The
Europe disc (Redump 25916) would need `bios_CD_E.bin` and `pal`, the Japanese *Dennin
Aleste* `bios_CD_J.bin` and `ntsc-j`.

## Buttons

The core maps RetroPad B to the Genesis B button, Y to A and A to C.

- **B** (`shot`) fires while held. Tapping it scores more: in 8,000 protected frames of random play
  (six seeds) the shot held scored 431,726 on average, tapped 1 frame on and 1 off 575,751, 2 and 2
  569,503, 4 and 4 428,933, 8 and 8 424,488.
- **Y** (`aux1`) fires too, and the two small robots beside the ship attack. The same runs score
  less with it: 308,233 held, and 346,131 together with B.
- **A** (`aux2`) takes the next of eight speeds, the arrows on the HUD; after the eighth comes the
  first.
- X does nothing. Start pauses.

## Reset

From power-on with nothing held, the BIOS shows its logo, boots the disc by itself, and the
game shows the Sega and Tengen logos and a long animated intro from about frame 1800. The
script (3,876 frames):

1. 2,400 idle frames, then Start (4 frames): skips the intro; the title (PRESS START BUTTON)
   loads from the disc and shows by about frame 2,850.
2. 400 idle, Start: the GAME START / OPTIONS menu.
3. 400 idle, Start, 60 idle, Start: the menu takes two presses to start the game (one alone
   leaves the menu up for at least 1,500 frames). B, A and C there go back to the title,
   which after a while runs the attract demo (its HUD reads PRESS START BUTTON).
4. 600 idle frames: stage 1 loads from the disc for about 300 frames (a black screen), then
   starts under the pilot's opening dialogue, with the ship on screen.

The ship flies and answers the d-pad when the script ends.

## RAM variables

The game runs on the Mega-CD's own 68000, and keeps its variables in that CPU's RAM: 512 KB that
the core maps at 0x80020000 (`address` in `game.toml`, `map` in the table). They are host-endian
16-bit words: a 68k word is `le` at its even address, a long is read with `swap16`, and a byte sits
at its address with the last bit flipped. `system_ram`, the console's 64 KB, has copies of the
score and the ships, but the score there is 0 while pictures show between stages.
Each has a search script in `searches/`, but for `score_e7`, which is 0 in all the savestates a
search may use.

| Variable | Address | What it holds |
|---|---|---|
| `score_e7`, `score_e5`, `score_e3`, `score_e1` | 0x8003ff09, 0x8003ff08, 0x8003ff0b, 0x8003ff0a | the HUD's score without its last 0, two BCD digits a byte, read as plain bytes: before the game loads, the RAM holds others, and a recording from power-on reads those too. The demos score as well |
| `score` | | those digits in a game, 0 outside it |
| `reserve` | 0x8003ff14 | the HUD's ships, without the one in play. One comes off as the next ship appears, 91 frames after the hit. From a stage's end to the next one's start the ship in play counts here too |
| `down` | 0x8003ff39 | 1 from a hit until the next ship, or the next game: a byte of a pointer, 127 then |
| `last` | 0x8003ff28 | 1 from the last ship's hit on, and from a boss's fall to the next stage |
| `over` | 0x8003ff26 | 1 as a stage is over until the next one loads, at the ending, and on the title after GAME OVER |
| `change` | 0x8003ff56 | 1 as a stage is over until the next one starts, and through the ending |
| `active` | 0x8003ff4e | 1 from a stage's start to its end, and through GAME OVER |
| `demo` | 0x8003ff44 | 1 in the attract demos |
| `request` | 0x8003ff4c | what the Mega-CD's CPU asks the console's for, 0x8006 on the frame before a game sets up its ships. After CONTINUE `active` is 1 by then, and the three ships a demo on the title left in `reserve` would read as a lost one |
| `area` | 0x8003ff58 | the stages cleared, 0 to 11, as CONTINUE keeps it: it stays through the title and its demos. 0x8003ff30 is the same in a game, and 0 in a demo |
| `lives` | | the ships with the one in play, one less from the hit on: 3 at the start |
| `playing` | | a stage, the pictures between stages, GAME OVER and the ending |
| `game_over` | | the last ship is down: from its hit until GAME OVER goes, about 1,086 frames |
| `cleared` | | the end of the twelfth stage, and the ending with its staff roll |
| `stage` | | the stages cleared, 12 from `cleared` on |
| `x`, `y` | 0x800819b2, 0x800819b4 | the ship, in pixels of the screen plus 128, from the left and the top; anything while pictures show between stages |

- **A lost ship comes back in place**, and the stage goes on. No hit counts for about 230 frames
  after that, nor while a pilot talks, nor from a boss's fall to the next stage.
- **Stages** end with their boss alone: each of the twelve, played three times from its start with
  a protected ship that never fires, for 34,000 frames, ended only where the boss fell, at other
  frames each time, since a protected ship can ram it.
- **The last boss pays 60,000,000 points** as it falls, four times all the rest of a game, and with
  them come six ships. Its explosions take about 800 frames more, and then the screen goes black:
  `cleared`. In 36 games from the start of the last stage that took 794 to 822 frames, and in the
  4,000 after it no variable of the reward moved.
- **A last ship lost in those explosions** is GAME OVER, without the ending: forced 16 times.
- **Extra ships** at 100,000, 1,000,000, 5,000,000 and 10,000,000 points, then every 10,000,000. No
  points came in after the last ship's hit in 12 games with the score just below one.
- **The game ends** with the staff roll and the title, without a second loop.
- **Rank**: OPTIONS has the difficulty, which is NORMAL at power-on and left so, and two sound
  tests, but no number of ships. No rank variable is mapped.
- **The ship is kept alive** by a constant in the code, which is in RAM: the hit flag is compared
  with the 1 at offset 0x1787e, so at 2 no hit counts, and everything else a contact does still
  happens. **Other holds look right and aren't**: clearing the flag itself (0x619c6) lets a hit
  through now and then, and with the timer that protects a new ship (0x619d0) bosses take no harm
  from contact, and one stood for 140,000 frames.

**Proof.** The test reads the HUD off the picture of five random games: 32,985 score digits, each
once it has settled for 200 frames, none different from the RAM, and the ships after each of the 10
lost ones that leave some. Two ships lost from each of 91 frames around the ends of the stages change
nothing but `lives`, and a continue from each of them starts the same stage. The whole game was
played with the ship kept alive when its numbers were written down; the test plays the first two
stages. 24,000 frames from power-on, attract demos among them, score nothing and lose no ship.

## Reward

`stage_clear = 1.0`, `life_loss = -1.0`, `score = 0.00000089` (docs/games.md, "Reward").

- **Points**: three whole games of random play with the ship kept alive paid 421,100 to 3,081,970 a
  stage in the first eleven stages. The median over all 36 stages is 1,125,450 (`points` in the
  table), so 1.00 at this weight.
- **The last boss's 60,000,000** pay about 53 at once. They stay in, as Gunhed's clear bonus does:
  `score` is the HUD's number, and no episode pays them twice. Log `reward_terms`.
  They come about 800 frames before `cleared`: a last ship lost in between keeps them, so the reward
  hardly tells that GAME OVER from a finished game, and `cleared` does.
- **Stage 4** has one step of 1,000,010 points (0.89) in some runs.

## Credits

After GAME OVER the title comes up, and Start opens its menu. From the second stage on it has a
CONTINUE, with the cursor on it: it starts the stage again with three ships and no points, and
`stage` stays, so nothing is paid twice. In the first stage the same presses start a new game.

A run that may reach the ending needs `credits=1`: the env can't yet tell a clear from a GAME OVER
(docs/games.md, "Credits").

## Speed

About 3,200 frames a second in one process, while other work ran.

## Savestates

`settle_frames = 0`: the core's states hold the CD drive, the CD data controller, PCM and
CD-DA, the sub-CPU and its RAM. `tests/test_robo_aleste.py` saves states while the drive
reads (status PLAY or SEEK) during stage 1's load and in play, loads each into a fresh core,
and checks the frames it shows next.

The run after a load is exact: RAM, the CD registers and word RAM too. Saving again right
after a load gives the same bytes in the core that saved the state, but not in another one:
states hold host pointers, which move with the library. Exact runs need the core's build at
`9607ddf` or later (docs/cores.md, "Forks"). On older ones the frames were the same, but the
two CPUs ran a few cycles apart from the run that saved the state, so a RAM hash could differ
on some frames.

## CHD

A CHD of the disc (`chdman createcd` from the cue sheet) plays exactly as the cue/bin dump on
the pinned core (the same frames and RAM for 6,876 frames from power-on), but the harness has
no CHD content kind yet (docs/games.md, "Discs"): use the cue/bin dump.
