# gth dump

`gth dump` (the package `python/gtharness/dump/`) writes one frame's video memory, registers and
screenshot as plain files, for tools outside the harness to read. This page defines their formats.
[ppu](https://github.com/zoey-youssef/vk_ppu), whose renderers are tested on them, reads the
files and links here; the harness never depends on ppu. `gth dump` needs one of our core forks:
`genesis_plus_gx` for Genesis and Sega CD, `mednafen_pce_fast` for PC Engine and PC Engine CD,
`snes9x` for Super Nintendo. The ids it reads are listed in [libretro.md](libretro.md), "Private
memory ids". It tells the system by which ids the core answers, and PC Engine CD from PC Engine
by the CD's RAM in the core's memory map. Any other core is an error.

```sh
gth dump DATA_DIR RECORDING --frame F --out DIR    # replay RECORDING to frame F
gth dump DATA_DIR RECORDING --scan --out FILE.csv  # per-frame counters, for picking frames
gth dump DATA_DIR --rom ROM --core NAME --frames N [--core-option KEY=VALUE ...] --out DIR
```

- **`--frame F`**: replays the recording with its own `game.toml`, plus the dump's framing
  options ("PC Engine framing", "Super Nintendo"). Frame 1 is the first frame after the start
  state. The content is found by SHA-1 under `--rom-dir`, `GTH_ROM_DIR` or the user config's
  `rom_dir`.
- **`--rom`**: runs the ROM from power-on for `N` frames with no input, then dumps the last
  frame. This is for ppu's free test ROMs. The dump's framing options apply, `--core-option`
  sets core options over them, and the others keep the core's defaults.
- **`--scan`**: replays the whole recording and writes one CSV row per frame:
  - `frame`, `width` and `height`.
  - `sprites`: the number of sprites on screen.
  - Genesis only: `h40`, `hscroll_mode`, `window` and `hint`.
  - Sega CD only: `wordram_mode` and `gron`.
  - PCE: `hint` is CR's raster interrupt bit.
  - Super Nintendo only: `bg_mode`, the background mode (0-7) at the frame's end.

  A cell that doesn't apply to the system is empty. It replays with the same framing options
  as `--frame`, so `width` and `height` are a dump's. A desync stops the scan with exit 2 and
  leaves the rows written so far in the CSV.
- The core is the one `cores.lock` names in `DATA_DIR/cores/`, or the one at `--core-path`.
  The exit status is 0 when the files are written, and 2 on a usage, config, replay or write
  error.
- Dumping into a directory that holds an earlier dump replaces it: the files this dump
  doesn't write (a PCE dump's `sat.bin` before a Genesis one) are removed.

## Files

Every dump writes `screenshot.png` and `info.txt`.

`screenshot.png` is the core's frame at its own size: no crop, rotation or resize. It is 8-bit
RGB with filter 0 on every row and zlib at level 9, so the same pixels give the same bytes (with
the same zlib).

`info.txt` holds `key=value` lines in this order:
- `formatVersion`: `2` ("Format version" below).
- `console`: `Genesis`, `Sega CD`, `PC Engine`, `PC Engine CD` or `SNES`.
- `core` and `libraryVersion`.
- `pin`: the `cores.lock` commit when the library is the pinned build, else `unpinned`. A
  recording takes it from its own `meta.toml`, unless `--core-path` names the library.
- `recording` or `rom`.
- `coreOptions`: the options the dump set over the recording's (for `--rom`, every option it
  passed), as comma-separated `key=value` pairs, or empty.
- `pictureOptions`: in the same form, the values the frame was drawn with of the core options that
  change the picture from the same memory and registers, whoever set them: the sprite limit lifted
  (`genesis_plus_gx_no_sprite_limit`, `pce_fast_nospritelimit`), borders, filters, the palette.
  Each system lists its own (`picture_options` in its module), and ones the core doesn't have are
  left out.
- `frame`, `width` and `height`.
- PC Engine and PC Engine CD only: `firstLine`, the VDC line of row 0.
- `rows` and `rowBytes`: the size of the register rows, `registers.bin` on PC Engine and Super
  Nintendo, and `line-registers.bin` on Genesis (with `perLine=yes` only).
- Super Nintendo only: `field`, the interlace field the frame drew, 0 or 1.
- With `perLine=yes`, `paletteWrites`, `vramWrites`, on Genesis `vsramWrites` and on Super
  Nintendo `oamWrites`: the number of rows in each `*-writes.bin`.
- `perLine`: `yes` when the files show what each line was drawn with, `no` when they hold only
  the frame's end ("Mid-frame changes" below). Sega CD's `wordram.bin` and `asic.bin` always hold
  the frame's end.
- Any `warning=` lines.

The other files depend on the system (below).

### Mid-frame changes

Games change registers, colours and video memory while the picture is drawn: a raster split, or
Truxton's animation tiles, uploaded below the sprites that show the old ones. Our core forks log
those changes (the line log, [libretro.md](libretro.md)), and the dump is then `perLine=yes`:

- Each memory file (VRAM, the palette, VSRAM) holds the memory **as the first displayed line
  started**, not as the frame ended. On Genesis it can start a line earlier ("Genesis" below).
- A `*-writes.bin` beside it lists every later write that changed it, in order.
- `line-writes.bin` says how many of those writes each line was drawn with.
- The register rows hold the registers each line was drawn with.

So to draw line `i`, take its register row, and each memory's file with the first `n` of its
writes applied, `n` from row `i` of `line-writes.bin`. Applying all of them gives the memory at
the frame's end. A frame that changes nothing while it is drawn has empty `*-writes.bin` files,
and its other files are byte for byte what `perLine=no` gives.

Every system uses the same two formats, little-endian on all of them:

`*-writes.bin` has one 8-byte row per write, four `uint16`. It is the layout of Mesen's
`palette-writes.bin`, but with only writes that changed a value (Mesen's has every one).

| # | Field | Value |
|---|---|---|
| 0 | `line` | the line it happened on: Genesis counts displayed lines, PC Engine VDC lines as `firstLine` does, Super Nintendo scanlines (row 0 is scanline 1) |
| 1 | `dot` | where on it, in pixels of the line's dot clock from the line's start (not from the picture's left edge) |
| 2 | `index` | which 16-bit word of the memory file |
| 3 | `value` | the whole word after the write, as a number: the memory file holds it in its own byte order |

A byte write is logged as the word it left. The line and dot are the emulator's: a DMA that runs
during the display is done a line at a time, so its writes share a dot. To know what a line
shows, use `line-writes.bin`, never `line`: whether a write on line `i` still reaches it
depends on the core.

`line-writes.bin` has one 8-byte row per register row, four `uint16`: how many of each memory's
writes the line was drawn with.

| # | Memory | Its file |
|---|---|---|
| 0 | the palette | `palette-writes.bin` (Super Nintendo: `cgram-writes.bin`) |
| 1 | VRAM | `vram-writes.bin` |
| 2 | scroll RAM (Genesis VSRAM) | `vsram-writes.bin` |
| 3 | the sprite table | Genesis: `vram-writes.bin` (below); Super Nintendo: `oam-writes.bin` |

A count for a memory the system doesn't have is 0.

A dump is `perLine=no`, with the values at the frame's end and none of these files, when the core
keeps no log (a build from before the line log) or logged no line of the frame (Genesis: drawn
in a Master System mode, as while a game boots; Super Nintendo: in forced blank throughout).
Nothing in such a dump flags a frame that changed while it was drawn.

A `warning=` line says what a `perLine=yes` dump doesn't explain:
- writes that didn't fit the log (65535 per memory), or a memory whose writes don't lead to its
  contents at the frame's end;
- lines with no register row (Genesis: drawn in a Master System mode, in a frame that has other
  lines);
- lines that drew sprites the log doesn't explain (Genesis, below);
- lines that changed partway along (Genesis: the display turned on or off within the line), whose
  row holds only one part's registers;
- on Super Nintendo, lines whose first sprite isn't the one their `OAMADD` gives, and an
  interlaced screenshot ("Super Nintendo" below).

### Genesis

Every file is in the VDP's own order: byte `n` is the byte at VDP address `n`, and each 16-bit
word is big-endian (high byte first), as the 68K writes it.

| File | Bytes | Contents |
|---|---|---|
| `vram.bin` | 65536 | VRAM: tiles, the plane A, B and window nametables, the sprite table, the hscroll table |
| `cram.bin` | 128 | CRAM: 64 colours (4 palettes of 16), each a word `0000 BBB0 GGG0 RRR0` |
| `vsram.bin` | 80 | VSRAM: 40 vertical scroll words, for planes A and B in each of 20 two-cell columns |
| `registers.bin` | 24 | VDP registers 0 to 23, register `n` at byte `n`: line 0's with `perLine=yes` (the first row's that a line filled), else the frame's end |

With `perLine=yes` there are also:

| File | Bytes | Contents |
|---|---|---|
| `line-registers.bin` | 64 per row | one row per displayed line, `rows` of them (below) |
| `palette-writes.bin`, `vram-writes.bin`, `vsram-writes.bin` | 8 per write | the writes to CRAM, VRAM and VSRAM ("Mid-frame changes"). `index` is the word number, so VDP address / 2 |
| `line-writes.bin` | 8 per row | the writes each line was drawn with ("Mid-frame changes") |

Each row of `line-registers.bin` is 32 little-endian `uint16` fields:

| # | Field | Value |
|---|---|---|
| 0-23 | `REG0`-`REG23` | the VDP registers the line was drawn with, one byte each |
| 24-25 | `HSCROLL_A`, `HSCROLL_B` | the line's two words of the hscroll table, by register 11's mode |
| 26-27 | `VSCROLL_A`, `VSCROLL_B` | VSRAM words 0 and 1: the whole line's vertical scroll, or with register 11 bit 2 (scroll by column) only the first column's |
| 28-31 | | 0 |

The four scrolls repeat what is in VRAM and VSRAM, for readers that want only them.

The VDP reads a line's sprites from the table one line early. Field 3 of `line-writes.bin` is the
number of `vram-writes.bin` rows the line's sprite list was read with: positions, sizes, links and
tile numbers come from that VRAM, and the tiles' pixels from field 1's. The registers that list
was read with (the table's base, the screen's width) are the row above's, or row 0's own for line
0. Three cases need care:

- **Line 0's sprites are read in the blank line before it.** A game that changes the table in
  that line (one that waits for the vertical blank flag to clear, for example) still shows the
  old sprites on line 0. The memory files then hold the memory as line 0's sprites were read,
  and the writes from there on are listed, with the blank line's number: 261, or 312 in PAL.
  Otherwise the files start at line 0, whatever else that blank line wrote.
- **Nothing is read while the display is off.** The line on which it comes back on in mid-frame
  draws the list of some earlier line, or of the last frame. Its field 3 means nothing, and a
  `warning=` line counts such lines.
- **The display goes off and back on in one line's horizontal blank.** When it comes back late in
  the blank, the core draws at most 128 pixels of sprites on that line, and reads the next line's
  list from the first 32 sprites only. No register in either row shows it, so the same warning
  counts both lines, even if they had no sprites to lose.

Values are as the core stores them, so readers mask unused bits themselves:

- A VSRAM word keeps all 16 bits. The VDP uses the low 10, or 11 in interlace mode 2.
- In H40 the window and sprite table bases ignore register 3 bit 1 and register 5 bit 0.

The VDP's internal copy of part of the sprite table isn't dumped. It differs from the table in
VRAM only if a game rewrites that without the VDP seeing it.

### Sega CD

The Genesis files, mid-frame changes included, and two more:

| File | Bytes | Contents |
|---|---|---|
| `wordram.bin` | 262144 | word RAM in 2M order, whichever mode it is in: byte `n` is at sub-CPU address `$080000 + n` in 2M mode. Big-endian, as the 68Ks write it |
| `asic.bin` | 56 | the graphics ASIC's registers and the core's render state (below) |

Both hold the frame's end, even with `perLine=yes`: the line log doesn't cover the CD side.

In 1M mode word RAM is two 128 KB banks. They are interleaved into 2M order as the hardware maps
them: 2M word `2i` is bank 0's word `i`, and `2i + 1` is bank 1's. The core keeps a buffer for
each mode, and the one not in use is stale, so the dump reads the one that `$FF8002` bit 2 picks.
The ASIC only renders in 2M mode, so a 1M dump is for checking, not for rendering its output.

`asic.bin` is big-endian:

| Offset | Bytes | Contents |
|---|---|---|
| `0x00` | 2 | `$FF8002`, the memory mode: bit 2 is 1M mode, bits 3-4 the priority mode (off, underwrite, overwrite) |
| `0x02` | 8 x 2 | `$FF8058` to `$FF8066`: stamp data size (bit 15 is GRON, busy), stamp map base, image buffer V cell size, start address, offset, H dot size, V dot size, trace vector base |
| `0x12` | 2 | 0 |
| `0x14` | 9 x 4 | Genesis Plus GX's render state, a `uint32` each: `cycles` (the sub-CPU cycle of the next line's render), `cyclesPerLine`, `dotMask`, `stampShift`, `mapShift`, `bufferOffset`, `bufferStart` (in dots from word RAM's start), then the trace vector and stamp map pointers (byte offsets into 2M word RAM) |

With GRON set, the ASIC has drawn only part of the image buffer, and the render state says how
far it got. Values are as the core stores them, and unused bits aren't masked.

Until the ASIC first runs, the core's two pointers are unset. Their offsets are then written as 0,
since the core gives an address that changes from run to run. A savestate from that time holds
such an address, cut to word RAM's size when it is loaded, so after a load the offsets mean
nothing until the ASIC runs.

The formats are the ones ppu's `genesis-savestate.rkt` writes from a savestate, which keeps unset
pointers' addresses.

### PC Engine

Every word is little-endian.

| File | Bytes | Contents |
|---|---|---|
| `vram.bin` | 65536 | VRAM: 32768 words in address order |
| `palette.bin` | 1024 | the VCE's 512 colours, each a word `0000000g ggrrrbbb`: 0-255 background, 256-511 sprites |
| `sat.bin` | 512 | the VDC's sprite attribute table, as last copied from VRAM by the SATB DMA: 64 sprites of 4 words (Y, X, pattern, attributes) |
| `registers.bin` | 32 per row | one row per screenshot row: row `i` is VDC line `firstLine + i` ("PC Engine framing") |
| `palette-writes.bin`, `vram-writes.bin` | 8 per write | `perLine=yes` only: the writes to the palette and VRAM ("Mid-frame changes") |
| `line-writes.bin` | 8 per row | `perLine=yes` only: the writes each row was drawn with ("Mid-frame changes") |

`sat.bin` is always as the frame ended. The VDC copies it in vertical blank, which the core runs
before the picture, so it is also what the picture was drawn with.

Each row of `registers.bin` is 16 `uint16` fields. A line outside the display has a row too, and
the screenshot shows it blank: `FLAGS` bit 3 tells them apart.

| # | Field | Value |
|---|---|---|
| 0 | `CR` | the control register (R05): bits 8-10 are 0, and `EX` (bits 4-5) 3 reads as 2 |
| 1 | `RCR` | the raster compare register (R06) |
| 2-3 | `BXR`, `BYR` | the scroll registers (R07, R08) |
| 4 | `MWR` | the memory width register (R09) |
| 5-9 | `HSR`, `HDR`, `VPR`, `VDW`, `VCR` | the display registers (R0A-R0E) |
| 10 | `SCROLL_X` | the X scroll the line is drawn with; outside the display, `BXR` |
| 11 | `SCROLL_Y` | the background row the line draws, 0-511: `(BYR + LINE) & 0x1FF` until something writes `BYR` during the display, which restarts the count from there; outside the display, `BYR` |
| 12 | `FLAGS` | bit 0 background on, bit 1 sprites on, bit 2 burst mode (both off), bit 3 the line is displayed |
| 13 | `LINE` | the VDC's line counter for the line: 0 is the first displayed line, and a raster interrupt comes on line `RCR - 64`; 0 outside the display |
| 14 | `MWR_LATCHED` | the `MWR` the line is drawn with: `MWR`, with its CG mode bit 7 |
| 15 | `VCE_CR` | the VCE's control register: bits 0-1 dot clock (0 = 5.37, 1 = 7.16, 2 = 10.74 MHz), bit 2 263 lines, bit 7 grayscale |

With `perLine=yes` each displayed line's row has the registers the line was drawn with. A line
outside the display shows none, and the ones above it run while the game may still be setting up
the frame, so their rows hold the first displayed line's registers. With `perLine=no` every row
is built from the frame-end registers, so rows differ only in `SCROLL_Y`, `LINE` and `FLAGS`
bit 3.

ppu's Mesen 2 script writes `registers.bin` and `palette-writes.bin` in these layouts too, with
its memory as of the first displayed line. ppu's `tools/dump/README.md` describes its dumps.
They differ from these in that:
- `MWR_LATCHED` bit 7 is always 0;
- on rows outside the display `LINE` keeps counting instead of being 0, and `SCROLL_Y` keeps the
  last latched value instead of `BYR`;
- `palette-writes.bin` also has the writes that changed nothing, and misses those through a bank
  that maps the VCE somewhere else;
- there is no `vram-writes.bin` or `line-writes.bin`: a warning counts the VRAM bytes that changed;
- the emulators themselves can disagree by a line: `mednafen_pce_fast` restarts the background's
  rows at each byte written to `BYR`. In ppu's `pce-test.s` the second byte lands after line 100
  is drawn, so lines 100 and 101 both draw row 1, and the lines below are a row behind Mesen's.

### PC Engine CD

The PC Engine's files, keys, framing and `--scan` columns, with nothing added: the CD unit adds
RAM and sound, and its games draw through the same video chips. Only `console` differs. CD games
are drawn from RAM that is loaded from the disc, so the dump has no CD state.

### Super Nintendo

Every word is little-endian. The files that ppu's Mesen 2 script writes too have its layouts.

| File | Bytes | Contents |
|---|---|---|
| `vram.bin` | 65536 | VRAM: 32768 words in address order |
| `cgram.bin` | 512 | 256 colours, each a word `0bbbbbgggggrrrrr` |
| `oam.bin` | 544 | the 512-byte low table (128 sprites of X, Y, tile, attributes), then the 32-byte high table (2 bits a sprite: bit 0 X's bit 8, bit 1 the size) |
| `registers.bin` | 90 per row | one row per line, `rows` of them: row `i` is scanline `i + 1`, 224 of them or 239 with SETINI's overscan bit |
| `cgram-writes.bin`, `vram-writes.bin`, `oam-writes.bin` | 8 per write | `perLine=yes` only: the writes to each memory ("Mid-frame changes"). `index` is the word number: the colour, the VRAM word address, or for OAM 0-255 in the low table and 256-271 in the high one |
| `line-writes.bin` | 8 per row | `perLine=yes` only: the writes each row was drawn with ("Mid-frame changes") |

Each row of `registers.bin` is 45 `uint16` fields. "Register" means the last byte written to it:

| # | Field | Value |
|---|---|---|
| 0 | `INIDISP` | bit 7 forced blank, bits 0-3 brightness |
| 1 | `OBSEL` | register |
| 2 | `OAMADD` | the word address last written (bits 0-8), bit 15 priority rotation |
| 3-4 | `BGMODE`, `MOSAIC` | registers |
| 5-8 | `BG1SC`-`BG4SC` | registers |
| 9-10 | `BG12NBA`, `BG34NBA` | registers |
| 11-18 | `BG1HOFS`, `BG1VOFS`, ... `BG4VOFS` | the scrolls, 10 bits |
| 19 | `M7SEL` | register |
| 20-23 | `M7A`-`M7D` | the 16-bit matrix |
| 24-25 | `M7X`, `M7Y` | the centre, 16 bits as written (the PPU uses the low 13, signed) |
| 26-27 | `M7HOFS`, `M7VOFS` | the Mode 7 scrolls, the low 13 bits as written |
| 28-30 | `W12SEL`, `W34SEL`, `WOBJSEL` | registers |
| 31-34 | `WH0`-`WH3` | registers |
| 35-36 | `WBGLOG`, `WOBJLOG` | registers |
| 37-40 | `TM`, `TS`, `TMW`, `TSW` | registers |
| 41-42 | `CGWSEL`, `CGADSUB` | registers |
| 43 | `COLDATA` | the fixed colour, a word `0bbbbbgggggrrrrr` rather than the register's format |
| 44 | `SETINI` | register |

Things to know when drawing from it:

- **The screenshot** is 256 pixels wide, or 512 when a line of the frame was drawn in high
  resolution (modes 5 and 6, or SETINI's pseudo-hires), and then every pixel of the other lines
  is there twice. When a line was drawn in mode 5 or 6 with SETINI's interlace bit, it is 448 or
  478 rows high and `rows` is half that: row `i`'s line is screenshot row `2 * i + field`, and
  the rows of the other field are what the last frame drew, which a `warning=` line says. The
  colours are 5 or 6 bits a channel, widened.
- **The first sprite.** With priority rotation the sprite drawn in front is `OAMADD`'s, until
  OAM is read or written and the address moves. A `warning=` line counts the displayed lines
  whose first sprite isn't `(OAMADD >> 1) & 127` (or 0 without rotation).
- **Colour math rounds differently.** The PPU adds or subtracts two colours, then dims the result
  to `INIDISP`'s brightness. Snes9x dims both colours first, rounding each, and clips a sum at the
  dimmed white. When it halves a difference, it also clears the lowest of the subtracted colour's
  5 bits first, in red and blue but not in green. So a renderer that follows the PPU can be one
  level of 31 off this screenshot: in lines with colour math below brightness 15 (a fade), and at
  any brightness where a difference is halved.
- **The core option `snes9x_overscan`** crops a 239-line picture to 224 rows by default. The dump
  sets it to `auto`, so that a screenshot row is a line, and refuses another value.

This core doesn't time the picture as Mesen does. ppu's `tools/dump/README.md` describes its
Mesen dumps; these differ in that:

- **Snes9x draws a line all at once**, with the registers and memory of dot 128 (H counter; scroll
  and Mode 7 are latched there too). A write before that dot shows on the whole line, where
  Mesen's dump gives the line the values at dot 23 and its picture changes partway along the
  line. A write after it shows from the next line on, in both. HDMA runs between lines, so it is
  the same in both. In ppu's `snes-test.s` the V-IRQ handler writes `TM` and `COLDATA` early on
  scanline 112, so row 111 has them here and row 112 is the first in Mesen's dump: the only
  values of its 224 rows that differ.
- **A few games' lines are drawn at dot 32 or dot 8 instead**, which the core chooses by the
  cartridge's title ("Render Position" in its `memmap.cpp`). Their writes between that dot and 128
  show from the next line on.
- **Some writes show on lines above them.** The core queues lines and draws them when a write is
  about to change the picture, but not for these, so every line still queued is drawn with the new
  value, and its row has it. That reaches back to the last write that did draw the queue, or to the
  top of the picture:
  - `OAMADD`, and with priority rotation the sprite order it sets. The address also moves as OAM is
    read or written, which changes the order in the same way. Without rotation it changes
    nothing in the picture.
  - `SETINI`, but for bits 0, 1 and 3. Bit 6 (Mode 7's second layer) and bit 2 (239 lines) change
    the picture; bits 4, 5 and 7 change nothing in it.

  The rows and the screenshot agree, so a renderer that draws from the rows matches the
  screenshot, but the row where such a field changes isn't the line the game wrote it on, and no
  warning says so. Mesen's rows change at the write. Every other register's do here too, by the
  dots above.
- `cgram-writes.bin` has only the writes that changed a colour. Its `dot` is the core's cycle
  count over 4, which can be a dot or so from Mesen's, and it always has the colour CGADD names:
  Snes9x doesn't redirect a write made while the PPU draws, as the hardware and Mesen do.
- `cgram.bin`, `vram.bin` and `oam.bin` are the memories as the first line out of forced blank
  was drawn, its own writes before that dot included.
- `vram-writes.bin`, `oam-writes.bin` and `line-writes.bin` are only in these dumps, and so are
  `info.txt`'s `field`, `vramWrites` and `oamWrites`.
- A recording's start state doesn't hold the other field of an interlaced picture, so the rows of
  that field can be blank in the first frame after it.

### Format version

`formatVersion` (`FORMAT_VERSION` in the package) is one number for every system. Raise it, and
change the readers (ppu's `tools/dump/`), when:

- something a dump already had changes its meaning, layout or size, or goes away;
- a system's dumps gain a file: readers may refuse files they don't know, as ppu's
  `import-scene.py` does.

One change broke the second rule: Sega CD dumps gained `wordram.bin` and `asic.bin` (2026-12-15)
and stayed at version 2. Raising it would have changed every other system's `info.txt` and made
readers refuse their dumps, while ppu's `import-scene.py` had never taken a Sega CD dump: it
refused the console, and every one had a warning that the two files were missing. A Sega CD dump
without both files is from before then, and readers must refuse it.

A new system doesn't raise it, since no reader has dumps of it yet. Neither does a new
`info.txt` key, so readers must ignore keys they don't know. A dump without the key is from before it was added
(2026-12-12) and has version 1's formats.

| Version | Change |
|---|---|
| 1 | every file holds the frame's end (`perLine=no`) |
| 2 | `perLine=yes`: the memory files hold the display's start and the register rows each line's values, with the new files of "Mid-frame changes" and Genesis's `line-registers.bin`. A `perLine=no` dump has version 1's files unchanged |

## PC Engine framing

Output row `r` of `mednafen_pce_fast` is VDC line `14 + pce_fast_initial_scanline + r`.
`info.txt`'s `firstLine` is that row-0 line, and `rows` equals `height`. A line is displayed
when `VDS + VSW <= line < VDS + VSW + VDW + 1`, and its `LINE` counts from that start.

| Options (initial, last) | Rows | First line | Notes |
|---|---|---|---|
| 3, 242 | 240 | 17 | The core's defaults, which games and recordings keep. |
| 0, 241 | 242 | 14 | Mesen's framing, so rows line up with ppu's Mesen dumps. `gth dump` sets it. |

`gth dump` sets 0 and 241 itself (`framing_options` in `dump/pce.py`), only for the dump's own
core, and records them in `info.txt`'s `coreOptions`. Games' `game.toml` files don't set them, so
recordings, observations and evaluation protocols keep the core's default framing.

A replay loads the core with these options over the recording's own
(`Replayer::load_with_options`, recording-format.md). They change only which lines the core
outputs, so the replay's checks still compare the RAM variables and the RAM hash at every
check, and a desync still stops the dump. They don't compare frame hashes, since the frames
differ by design. The options are set at load rather than just before the dumped frame
because pce_fast reads option changes at the end of `retro_run`, which would leave the next
frame in the old framing. The test core's `gth_testcore_initial_scanline` option stands in
for pce_fast's (libretro.md, "Test core"), and gth dump sets it to 0 too.

## Adding a system

The package has one module per system (`genesis.py`, `sega_cd.py`, `pce.py`, `pce_cd.py`,
`snes.py`). To add one:

1. If the core exposes new memory, define its ids once, in Rust, and document them
   ([libretro.md](libretro.md), "Private memory ids").
2. If games change the system's registers or memory mid-frame, log that in the core ("Logging a
   new core's lines" below).
3. Write `dump/<system>.py`, defining `SYSTEM`, a `System` (`dump/system.py`). It holds:
   - the `console` name and the ids that tell the system from the others, with an address that
     its memory map must hold (`mapped`) if another system's core answers the same ids;
   - the files it writes and the `--scan` columns it fills;
   - the framing options to set, by core, and the options that change the picture;
   - `read`, which returns the files, the system's own `info.txt` keys and any warnings;
   - `scan`, which returns the columns.
4. Add its line to `SYSTEMS` in `dump/table.py`. `system_of`, the `--scan` header, the framing
   options and the files a reused directory is cleared of all come from that table. `SYSTEMS`
   is tried in order, so a system whose core also answers another's ids goes before it, as
   Sega CD does before Genesis and PC Engine CD before PC Engine. Otherwise it goes last,
   which puts its new `--scan` columns last.
5. Describe its files above, and test it against fake memory in the test core
   (`gth_testcore_video`, libretro.md) or a fake source (`tests/test_dump.py`). Give it a
   blank source in that file's `FAKE_SOURCES` too: a test over every system in `SYSTEMS` fails
   until it has one. Test each rule that changes or derives a value on input made to show it,
   as the PC Engine's rows are: the pinned bytes below catch only what their frames use.

### Logging a new core's lines

The line log has one format for every core, so a new one adds no id, no binding and no parser:

1. Copy `crates/gth-libretro-sys/include/gth_line_log.h` into the fork, unchanged. Its header
   comment says when to call each function, and it bounds and counts everything itself. Keep the
   log in static storage, and nothing of it in the savestate.
2. Return the log for `GTH_MEMORY_LINE_LOG`. It has room for four memories: the palette, VRAM, a
   scroll RAM and a sprite table (the Super Nintendo's OAM).
3. Choose the register row: the registers as the line was drawn, with scroll and other latched
   values resolved. Keep the core's raw values, and convert in Python, where they can be tested.
   Document the fields in libretro.md.
4. In `read`, call `line_log.read_log`. It returns `None` without a log: write the frame-end
   files with `perLine=no` then. Otherwise write each memory's `start`, `writes_file` and
   `drawn`, convert the rows, and add `LineLog.warnings` and `count_keys`.
5. Test it three ways: the test core's fake log for the conversions; a small program made in the
   test that writes on a known line, with the screenshot to say where it shows
   (`tests/test_line_log_cores.py`, `tests/test_snes_core.py`); and real frames redrawn line by
   line from the dump.

Change the header only in the harness, raising `GTH_LINE_LOG_VERSION` when the layout or a field's
meaning changes, then copy it to each fork. The harness refuses a log of another version, so the
forks' pins move with it.

## Checks

`tests/test_dump.py` checks the following:

- **Test core (CI).** It checks every format against the test core's fake memory
  (`gth_testcore_video`). The checks cover the CRAM conversion, the Sega CD's files, PCE rows for
  both initial scanlines, the framing options over a recording's (the dump and a full replay with
  them pass their checks), `--scan` and `--rom`, a reused output directory, and the CLI's errors.
- **PC Engine rows (CI).** Each rule for `registers.bin`'s fields is checked on registers made
  to show it: CR's cleared bits and `EX` 3, the burst flag, `MWR_LATCHED`'s CG mode bit, the
  `VCE_CR` bits kept, and `SCROLL_Y` and `LINE` in and outside the display.
- **Sega CD (CI).** The test core's fake Mega-CD is in 1M mode on odd frames and 2M on even
  ones, and its two word RAM buffers differ. Every word of `wordram.bin` and field of `asic.bin`
  is checked in both modes, and the other files against a Genesis dump of the same frame.
  Detection, the mode bit, the interleave and unset ASIC pointers are checked on a fake source.
- **PC Engine CD (CI).** The test core's `pcecd` is its `pce` with the CD's RAM in the memory
  map. Dumps of both, from `--rom` and from a recording, must differ in `console` only.
- **Line log (CI).** The test core's fake log (`gth_testcore_line_log`): `still` gives the files
  of a core with no log byte for byte, and `split` changes registers and every memory after line
  100, which must show in the rows, the writes and the counts from line 101. Damaged logs give
  each warning, and one of another version is an error.
- **Pinned bytes.** `tests/dump_digests.json` holds the SHA-256 of every file of the test
  core's dumps and scans (the screenshot's is of its pixels), so a refactor
  that changes those bytes fails. It covers only the values those frames hold: the test core's
  registers don't reach every rule, which is why the PC Engine's have their own test. A
  deliberate format change updates it in the same commit. The same check
  runs on one frame each of a Truxton and a Gunhed recording when `GTH_RECORDINGS_DIR` names a
  directory of the user's recordings (`<game>/<name>.gthrec`, as `gth receive`'s `verified/`);
  it skips without them, as on CI, and after a core bump, since a recording replays only on the
  build it was made with.
- **Lines on real cores (skip without them).** `tests/test_line_log_cores.py` makes a small
  program for each console that changes colours, scrolls and VRAM on lines 60 and 100. The log
  must place each write on its line, and the rows must change where the screenshot does. The
  Genesis one also runs as a Mega-CD boot ROM, which needs no BIOS or disc, since the core runs
  Sega CD frames in a loop of its own. Three more check the sprites of line 0 and of a display
  turned back on, and a Master System mode.
- **Super Nintendo rows (CI).** Each rule for `registers.bin`'s fields, an interlaced picture's
  rows, the first-sprite warning, the overscan option and the scan's sprite count are checked on
  a fake source.
- **Super Nintendo frames on the real core (CI: its `snes9x` job builds the pin).**
  `tests/test_snes_core.py` dumps programs made in the test (`tests/snes_images.py`). One changes
  registers, a colour, VRAM and OAM on known lines, and every line of the screenshot is redrawn
  from its row and the memories with its writes applied. Others pin which rows a write to
  `OAMADD`, `SETINI` or an ordinary register shows in, the dot a line is drawn at by title, and
  239-line and interlaced dumps. With ppu's checkout in `GTH_PPU_DIR` and cc65 it also runs ppu's
  `snes-test.s` against its `check.py`, which must find exactly the two row 111 values above.
- **The log's C header (CI).** `tests/test_line_log_header.py` compiles and runs
  `gth_line_log_test.c`: a full log, rows out of range, a reset, the layout.
- **Real cores (skip without them).** These run with the user's ROMs and, for the two ppu
  checks, with ppu's checkout in `GTH_PPU_DIR`:
  - Gunhed: a recording made with its default framing (240 rows) dumps 242 rows from line
    14, and the whole recording replays with the dump's options without a desync.
  - Winds of Thunder: a stage frame of a disc's recording has the PC Engine's files under
    `PC Engine CD`, with no warnings (`tests/test_winds_of_thunder.py`).
  - ppu's `tools/dump/test/pce-test.s`, assembled with cc65's `ca65` and `ld65`,
    against the values its check.py expects of Mesen's dump: the memory at the display's start,
    the writes of the raster handler, and the scroll split on line 100, where the screenshot
    confirms the one row by which this core falls behind Mesen ("PC Engine").
  - Byte for byte against ppu's `gpgx-dump.sh`, which dumps the frame's end: the screenshot, each
    Genesis memory with its writes applied, and the last line's registers. The test records 20
    frames of `games/lightening-force` from a state saved raw (`retro_serialize`) from our
    fork and marked as upstream's format, 1.7.6, which is the newest ppu reads (cores.md,
    "Forks"). It then runs `gpgx-dump.sh` from that state, which builds ppu's upstream core the
    first time. The entry is a content-only stub. Move the check to TF3 or Truxton once one is
    capture-ready.
  - The same for Sega CD, with `wordram.bin` and `asic.bin` compared whole: `games/robo-aleste`
    while the ASIC draws the BIOS's logo, as the disc boots (the only frames in 1M mode, up to
    stage 1) and in stage 1. It needs the BIOS files too ([roms.md](roms.md)).

## Native glue

The package is pure Python over thin `_native` bindings with no logic of their own
(native.md):
- `memory(id)` and `read_mapped(address, len)` on `Core` and `Replayer`.
- `native_frame()`: the last frame as `uint8[h, w, 3]` at the core's size, converted by
  gth-frame's `to_rgb8`.
- `option(key)`: a core option's current value.
- `Replayer.run_to(frame)`.
- `Replayer(..., core_options)`: gth-record's `load_with_options`, for the framing options.

ppu's plan (research-dump.md) said "no native code". Replay, however, keeps gth-record's
checks only in Rust, and frames reached Python only at the fixed observation size. The
bindings are the amendment that resolves both.
