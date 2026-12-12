# gth dump

`gth dump` (the package `python/gtharness/dump/`) writes one frame's video memory, registers and
screenshot in the formats of ppu's dump tools, so ppu can read frames played in the harness
the way it reads its own extractors' output. It needs our `genesis_plus_gx` or
`mednafen_pce_fast` fork. The ids it reads are listed in [libretro.md](libretro.md), "Private
memory ids". It tells the system by which ids the core answers. Any other core is an error.

```sh
gth dump DATA_DIR RECORDING --frame F --out DIR    # replay RECORDING to frame F
gth dump DATA_DIR RECORDING --scan --out FILE.csv  # per-frame counters, for picking frames
gth dump DATA_DIR --rom ROM --core NAME --frames N [--core-option KEY=VALUE ...] --out DIR
```

- **`--frame F`**: replays the recording with its own `game.toml`, plus the dump's framing
  options ("PC Engine framing"). Frame 1 is the first frame after the start state. The
  content is found by SHA-1 under `--rom-dir`, `GTH_ROM_DIR` or the user config's `rom_dir`.
- **`--rom`**: runs the ROM from power-on for `N` frames with no input, then dumps the last
  frame. This is for ppu's free test ROMs. The dump's framing options apply, `--core-option`
  sets core options over them, and the others keep the core's defaults.
- **`--scan`**: replays the whole recording and writes one CSV row per frame:
  - `frame`, `width` and `height`.
  - `sprites`: the number of sprites on screen.
  - Genesis only: `h40`, `hscroll_mode`, `window` and `hint`.
  - Sega CD only: `wordram_mode` and `gron`.
  - PCE: `hint` is CR's raster interrupt bit.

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
RGB with filter 0 on every row and zlib at level 9, as ppu's gpgx-frame writes it. The same
pixels therefore give the same bytes.

`info.txt` holds `key=value` lines in this order:
- `formatVersion`: `1` ("Format version" below).
- `console`: `Genesis`, `Sega CD` or `PC Engine`.
- `core` and `libraryVersion`.
- `pin`: the `cores.lock` commit when the library is the pinned build, else `unpinned`. A
  recording takes it from its own `meta.toml`, unless `--core-path` names the library.
- `recording` or `rom`.
- `coreOptions`: the options the dump set over the recording's (for `--rom`, every option it
  passed), as comma-separated `key=value` pairs, or empty.
- `frame`, `width` and `height`.
- PCE only: `firstLine`, `rows` and `rowBytes`.
- `perLine=no`.
- Any `warning=` lines.

| System | Files |
|---|---|
| Genesis | `vram.bin` (64 KB in VDP address order), `cram.bin` (64 bus words `0000BBB0GGG0RRR0`), `vsram.bin` (40 words), all big-endian; `registers.bin` (VDP registers 0-23). As ppu's `genesis-savestate.rkt` writes them (ppu `tools/dump/genesis.md`). |
| PC Engine | `vram.bin` (64 KB), `palette.bin` (512 words), `sat.bin` (64 entries), little-endian words; `registers.bin`, one 32-byte row per screenshot row (ppu README, "PC Engine"). |
| Sega CD | The Genesis files, with a warning that word RAM and ASIC state aren't dumped yet. |

### Format version

`formatVersion` (`FORMAT_VERSION` in the package) is one number for every system. Raise it, and
change the readers (ppu's `tools/dump/`), when something a dump already had changes its
meaning, layout or size, or goes away. A new system, file or key doesn't raise it, so readers
must ignore keys they don't know. A dump without the key is from before it was added
(2026-12-12) and has version 1's formats.

### Where these differ from ppu's own extractors

- **Frame-end values.** Memory and registers are read at the end of the frame (`perLine=no`).
  ppu's Mesen dumps read them from the first displayed line and log changes during the frame.
  A frame that changes registers mid-frame, such as a raster split, therefore shows only its
  final values.
- **VSRAM is unmasked.** It is written as the core stores it, all 16 bits, which matches
  `genesis-savestate.rkt`. Readers mask it themselves.
- **PCE `registers.bin` rows.** Every row is built from the frame-end registers:
  - `SCROLL_X` is `BXR`.
  - On a displayed line, `SCROLL_Y` is `(BYR + LINE) & 0x1FF`. Elsewhere it is `BYR`, and
    `LINE` is 0.
  - `MWR_LATCHED` is `MWR`, including the CG-mode bit 7, which Mesen 2.1.1 leaves at 0.
  - CR's bits 8-10 are cleared, and `EX` 3 reads as 2, as in Mesen's dumps.

  No `palette-writes.bin` is written.

## PC Engine framing

Output row `r` of `mednafen_pce_fast` is VDC line `14 + pce_fast_initial_scanline + r`.
`info.txt`'s `firstLine` is that row-0 line, and `rows` equals `height`. A line is displayed
when `VDS + VSW <= line < VDS + VSW + VDW + 1`, and its `LINE` counts from that start.

| Options (initial, last) | Rows | First line | Notes |
|---|---|---|---|
| 3, 242 | 240 | 17 | The core's defaults, which games and recordings keep. |
| 0, 241 | 242 | 14 | Mesen's framing, so rows line up with ppu's Mesen dumps. `gth dump` sets it. |

`gth dump` sets 0 and 241 itself (`framing_options` in `dump/pce.py`), only for the dump's own core,
and records them in `info.txt`'s `coreOptions`. Games' `game.toml` files don't set them, so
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

The package has one module per system (`genesis.py`, `sega_cd.py`, `pce.py`). To add one:

1. If the core exposes new memory, define its ids once, in Rust, and document them
   ([libretro.md](libretro.md), "Private memory ids").
2. Write `dump/<system>.py`, defining `SYSTEM`, a `System` (`dump/system.py`). It holds:
   - the `console` name and the ids that tell the system from the others;
   - the files it writes and the `--scan` columns it fills;
   - the framing options to set, by core;
   - `read`, which returns the files, the system's own `info.txt` keys and any warnings;
   - `scan`, which returns the columns.
3. Add its line to `SYSTEMS` in `dump/table.py`. `system_of`, the `--scan` header, the framing
   options and the files a reused directory is cleared of all come from that table. `SYSTEMS`
   is tried in order, so a system whose core also answers another's ids goes before it, as
   Sega CD does before Genesis. Otherwise it goes last, which puts its new `--scan` columns
   last.
4. Describe its files above, and test it against fake memory in the test core
   (`gth_testcore_video`, libretro.md) or a fake source (`tests/test_dump.py`).

## Checks

`tests/test_dump.py` checks the following:

- **Test core (CI).** It checks every format against the test core's fake memory
  (`gth_testcore_video`). The checks cover the CRAM conversion, PCE rows for both initial
  scanlines, the framing options over a recording's (the dump and a full replay with them
  pass their checks), `--scan` and `--rom`, a reused output directory, and the CLI's errors.
- **Sega CD (CI).** The test core doesn't fake the Mega-CD's ids, so its detection, scan
  columns and warning are checked on a fake source in Python.
- **Pinned bytes.** `tests/dump_digests.json` holds the SHA-256 of every file of the test
  core's dumps and scans (the screenshot's is of its pixels), so a refactor can't change a
  format unnoticed. A deliberate format change updates it in the same commit. The same check
  runs on one frame each of a Truxton and a Gunhed recording when `GTH_RECORDINGS_DIR` names a
  directory of the user's recordings (`<game>/<name>.gthrec`, as `gth receive`'s `verified/`);
  it skips without them, as on CI, and after a core bump, since a recording replays only on the
  build it was made with.
- **Real cores (skip without them).** These run with the user's ROMs and, for the two ppu
  checks, with ppu's checkout in `GTH_PPU_DIR`:
  - Gunhed: a recording made with its default framing (240 rows) dumps 242 rows from line
    14, and the whole recording replays with the dump's options without a desync.
  - ppu's `tools/dump/test/pce-test.s`, assembled with cc65's `ca65` and `ld65`. Only the
    patterns that hold at the frame's end are checked: VRAM `$7000`-`$7002`, colour 100, SAT
    sprite 0, the fixed registers, 224 displayed rows from row 14, and the frame-end
    `BXR = c + 12`, `BYR = 0`. The per-line, palette-write and warning checks in check.py's
    `pce` mode are Mesen-specific and are left out.
  - Byte for byte against ppu's `gpgx-dump.sh` on all five Genesis files. The test records 20
    frames of `games/lightening-force` from a state saved raw (`retro_serialize`) from our
    fork. It then runs `gpgx-dump.sh` from that state, which builds ppu's upstream core the
    first time. The entry is a content-only stub. Move the check to TF3 or Truxton once one is
    capture-ready.

## Native glue

The package is pure Python over thin `_native` bindings with no logic of their own
(native.md):
- `memory(id)` on `Core` and `Replayer`.
- `native_frame()`: the last frame as `uint8[h, w, 3]` at the core's size, converted by
  gth-frame's `to_rgb8`.
- `option(key)`: a core option's current value.
- `Replayer.run_to(frame)`.
- `Replayer(..., core_options)`: gth-record's `load_with_options`, for the framing options.

ppu's plan (research-dump.md) said "no native code". Replay, however, keeps gth-record's
checks only in Rust, and frames reached Python only at the fixed observation size. The
bindings are the amendment that resolves both.
