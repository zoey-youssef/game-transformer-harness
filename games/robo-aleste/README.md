# Robo Aleste

Compile's vertical shooter for the Sega CD (1992, USA, published by Tengen), the American
release of *Dennin Aleste*. It runs on `genesis_plus_gx` from its disc: a cue sheet and 17
tracks (docs/games.md, "Discs"). `game.toml` here is the config; this file says where each
part of it comes from, so it can be checked again (for example after a core bump).

**Held out.** Robo Aleste is an Aleste-series game by Compile, the series of Power Strike,
which JOWA-8bit holds out. It may serve rendering work (ppu), dumps, labels and held-out
evaluation, but never the training data of JOWA-8bit, its 16-bit successors or any model
whose weights those reuse. A plan that trains on the game pool lists it as excluded.

The config is a stub past the reset: `[content]`, `[[bios]]`, the region and the reset are
final; the buttons are provisional; there are no RAM variables, no `[reward]`, and episodes
never end (`terminate = "0"`). The RAM work is a later task.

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

The core maps RetroPad B to the Genesis B button, Y to A and A to C. From stage 1, B and Y
held each fire (shots appear within 90 frames); A and X show nothing in that time. So `b` is
`shot`, `y` `aux1` and `a` `bomb`, provisionally: what each button does (the main shot, the
sub-weapon, anything A needs to act) is for the RAM work to find.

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

Where the ship first answers the d-pad isn't measured yet (a stub); the script ends in play.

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
