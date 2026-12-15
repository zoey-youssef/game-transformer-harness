# Winds of Thunder

The side-scrolling shooter by Red and Hudson Soft for the PC Engine Super CD-ROM² (1993, Japan),
released in America as *Lords of Thunder*. It runs on `mednafen_pce_fast`, the HuCards' core, from
its disc: a cue sheet and 23 tracks (docs/games.md, "Discs"). `game.toml` here is the config; this
file says where each part of it comes from, so it can be checked again (for example after a core
bump).

`[content]`, `[[bios]]`, the buttons and the reset are final. The rest is a stub: there are no RAM
variables, no `[reward]`, and episodes never end (`terminate = "0"`). The RAM work is a later
task.

The game isn't used for training yet.

## Disc

The tracks are Redump's for *Winds of Thunder (Japan)* (its datfile of 2026-06-14). Tracks 02
and 23 are data (Mode 1, 2352-byte sectors) and the others CD-DA. The cue sheet isn't hashed
(docs/games.md, "Discs"). The core prints `Unsupported CUE sheet directive: "CATALOG"` for
Redump's on every load: it ignores that line, and nothing is wrong.

## System Card

A Super CD-ROM² game boots from the Super System Card 3.0, `syscard3.pce` (the Japanese one; its
hashes are those in libretro-database's `System.dat`). PCE Fast picks the file by its core option
`pce_fast_cdbios`, which `core_options` pins to `System Card 3`, its default. Without the file the
core refuses the disc.

## Buttons

The core maps RetroPad B to button II, A to button I and Start to Run.

- **II** (`b`, `shot`) fires, and held it keeps firing.
- **I** (`a`, `bomb`) uses a bomb, on the press only. The game starts with some.
- **Run** pauses, so a policy has no use for it. `gth capture --script random-play` presses it
  every 480 frames, as it does for every game, so about half of such a recording is paused. Use
  other inputs for this game, as `tests/test_winds_of_thunder.py` does. Random inputs soon lose
  the ship, though: of that test's 3,000 frames about the first 1,900 are in the stage, and the
  rest are GAME OVER, the continue screen and the menus.
- Select, Y, X, L and R change nothing on screen. L2 is the core's own switch between the 2-button
  and the 6-button pad, so don't map it.

## Reset

From power-on the System Card waits for Run. The script (3,458 frames) presses Run for 4 frames at
each step and takes whatever each menu starts on:

1. After 200 frames, at PUSH RUN BUTTON: the disc boots (its first read takes about 140 frames)
   into a long intro.
2. After 600: skips the intro.
3. After 600: skips the scene before the title.
4. After 400, at the title, on START: the map of the stages.
5. After 400: the stage under the cursor.
6. After 400: the armour on show, then the shop.
7. After 600: leaves the shop with nothing bought. The stage loads from the disc and fades in.
8. 230 idle frames. The ship first answers the d-pad and the shot on the 226th.

## Savestates

`settle_frames = 0`: a load is exact, also while the drive reads. The core's states hold the CD
drive with its data FIFO, the CD-DA position, ADPCM and the System Card's RAM.
`tests/test_winds_of_thunder.py` saves two kinds of state, and a fresh core continues each one for
300 frames with the same frames and, byte for byte, the same savestates:

- five in the stage, which the test checks have the stage's HUD, a ship that answers the d-pad and
  music playing from the disc;
- one every 60 frames while the drive reads data: as the disc boots, as the stage loads, and in
  the read after a GAME OVER. The stage itself reads no data in that run.

Only what the core's states and picture hold is compared, not the sound.

## Dumps

`gth dump` writes a HuCard's files, with `console=PC Engine CD` in `info.txt` (docs/dump.md, "PC
Engine CD"). The stage scrolls its background in strips, so its frames need the rows of
`registers.bin`, not one scroll.
