# libretro FFI

`crates/gth-libretro-sys` is the hand-written FFI for the part of
[`libretro.h`](https://github.com/libretro/libretro-common/blob/master/include/libretro.h)
the harness uses. It has no bindgen and no build script, so CI needs no libclang. The header
commit it was transcribed from is in the crate's doc comment.

## What it holds

- `RETRO_API_VERSION` (1), joypad device and button ids, memory ids, region ids.
- Environment commands: pixel format, system and save directories, memory maps, legacy core
  options (`SET_VARIABLES`, `GET_VARIABLE`, `GET_VARIABLE_UPDATE`, `SET_VARIABLE`) and
  `GET_CORE_OPTIONS_VERSION`, input descriptors, log interface, `GET_CAN_DUPE`,
  `SET_SUPPORT_NO_GAME`. Each constant's doc comment names the type `data` points to.
- `RETRO_ENVIRONMENT_PRIVATE` and the harness's own command in that range,
  `GTH_ENVIRONMENT_SET_AREA_INTERFACE` with `gth_area_interface` (below, "Named areas"); not
  in `libretro.h`.
- Our core forks' private memory ids, `GTH_MEMORY_*` (below, "Private memory ids"); not in
  `libretro.h` either.
- The structs those commands and the entry points use, `#[repr(C)]`.
- The callback types the host passes to the core (`retro_*_t`, `Option<extern "C" fn>` so they
  are nullable), and one function-pointer type per exported entry point (`retro_*_fn`, the
  type of symbol `retro_*`) for the host to load by name.

Core options v1/v2 structs are not defined: a host answers `GET_CORE_OPTIONS_VERSION` with 0
and cores fall back to `SET_VARIABLES`. Cheats and `retro_load_game_special` are left out.

## Extending it

1. Copy the item from the header at the recorded commit (or a newer one, then update the commit
   in the crate doc and check the items already there didn't change).
2. Keep the C name. `unsigned` is `c_uint`, `bool` is `bool`, `size_t` is `usize`, enums whose
   range reaches `INT_MAX` are `c_int` aliases with constants, nullable function pointers are
   `Option<unsafe extern "C" fn(..)>`.
3. Say in the doc comment what `data` points to and who owns it.
4. Add new structs to the layout test (`struct_layouts_match_c`), with sizes and offsets worked
   out by hand from the C declaration.

C-variadic functions (the log callback) can be called from stable Rust but not defined, so the
host's is a small C file ("Core logs" below).

## Host

`gth-core` (`src/host.rs`) answers these environment commands and declines the rest (`false`,
which cores read as "not supported"):

| Command | Answer |
|---|---|
| `GET_CAN_DUPE` | `true`: a `NULL` frame keeps the last one |
| `SET_PIXEL_FORMAT` | accepts `0RGB1555`, `XRGB8888` and `RGB565` |
| `GET_SYSTEM_DIRECTORY` | the `system_dir` given to `Core::load` (BIOS files, read-only in practice) |
| `GET_SAVE_DIRECTORY` | a fresh temporary directory per `Core`, removed when it drops, so NVRAM, high scores and memory cards never carry over between loads or race between processes |
| `SET_VARIABLES`, `GET_VARIABLE`, `SET_VARIABLE` | each option starts at the value `Core::load` was given for it (a game's `core_options`), or else its default (the first listed value); the core may set one. `Core::load` fails if a given option isn't declared or its value isn't listed |
| `GET_VARIABLE_UPDATE` | always `false`: the host never changes options |
| `GET_AUDIO_VIDEO_ENABLE` | `false` unless `Core::set_av_enable` is set and a `retro_run` is in progress: then whether the frame's picture and sound will be used. Never answered while saving or loading, where the answer picks the state's format in some cores. Only the cost split (docs/performance.md, "Cost split") and `hide_unseen_frames` (below, "Hidden frames") set it |
| `GET_CORE_OPTIONS_VERSION` | 0 |
| `SET_MEMORY_MAPS` | copies the descriptors; `read_mapped` reads a region as contiguous from `start` (mirrors aren't resolved) |
| `GTH_ENVIRONMENT_SET_AREA_INTERFACE` | copies the core's `get_area` (below, "Named areas"); `false` for another `version` |
| `GTH_ENVIRONMENT_SET_CONTROL_INTERFACE` | copies the core's `get_control` and `set_control` (below, "Controls"); `false` for another `version` |
| `SET_INPUT_DESCRIPTORS`, `SET_SUPPORT_NO_GAME` | `true`, ignored |
| `GET_LOG_INTERFACE` | a callback that prints warnings and errors ("Core logs" below) |

RAM variables (docs/games.md) are read with `Core::read_ram`, from a core memory
(`retro_get_memory_data`) or the memory map, and fail with `Error::Ram` naming the variable
when the bytes aren't there. `Core::check_ram_vars` checks that every variable's bytes are
there without decoding them; memory sizes and maps are fixed once the game is loaded, so
after that check a read can fail only on bytes that don't decode. `Core::run_inputs` plays a scripted input sequence, such as a
game's reset script.

Input is port 0's joypad only, answered per button and for `RETRO_DEVICE_ID_JOYPAD_MASK`.
Audio is counted and dropped, unless `Core::set_audio_capture(true)` keeps the interleaved
stereo samples for `Core::take_audio` (gth-play plays them; Python reads them with
`audio_capture` and `take_audio`, docs/native.md, "Core"). Content is read into memory unless
the core sets `need_fullpath`, and stays alive until the game is unloaded; an unreadable file is
`Error::Content`. A `need_fullpath` core gets only the path, which needn't exist: FBNeo
loads a clone in a merged set from `<dir>/<clone>.zip` through its parent's zip.

### Core logs

`gth-core`'s `src/log.c` (compiled by its `build.rs`) is the log callback every core gets. It
prints warnings and errors on stderr, as the core worded them, and drops debug and info lines.
The host never declines `GET_LOG_INTERFACE`: PCE Fast calls the callback without checking that it
has one, so without it any disc crashes the process while loading.

A message isn't a failure. These come with loads that succeed, and are harmless:

- FBNeo, on every load: `Frontend doesn't support RETRO_ENVIRONMENT_GET_SAVESTATE_CONTEXT` and
  `hiscore.dat requires this feature to work in a runahead context`.
- PCE Fast, for a cue sheet with a `CATALOG` line: `Unsupported CUE sheet directive: "CATALOG"`.

### Named areas

Some labels live in a core's own buffers, outside system RAM and the memory map: Psikyo's
buffered sprite lists, for instance. Our FBNeo
fork (docs/cores.md, "Forks") and the test core hand the host a lookup of their state areas
with a private environment command, `GTH_ENVIRONMENT_SET_AREA_INTERFACE`
(`RETRO_ENVIRONMENT_PRIVATE | 0x4754`, in the range `libretro.h` reserves for frontend- and
core-private commands), at `retro_load_game`:

```c
struct gth_area_interface {
    unsigned version;  /* 1 */
    bool (*get_area)(const char *name, const void **data, size_t *size);
};
```

The host copies the struct. `get_area` returns the one area with that name, `false` for none
or several; in FBNeo the areas are what `BurnAcb` sees in a scan with neither `ACB_READ` nor
`ACB_WRITE` (like `CheevosInit`'s, which copies nothing), named by `ScanVar`/`BurnArea::szName`:
the ones a savestate holds, plus our fork's `Psikyo owner plane`, which the Psikyo driver
offers only to such a scan, and only once asked to keep it ("Controls", below). No savestate
holds that one, since the renderer rebuilds it every drawn frame (docs/cores.md, "Forks"). The
command changes nothing else, and a frontend that doesn't know it answers `false`, so the fork
stays a drop-in core.

`Core::area(name)` and `Core::areas([names])` give the bytes, borrowed from the `Core` like
`Core::memory`; `None` when the core gave no interface (`Core::has_areas`), has no such area or
several. Each name is looked up once per load and its address cached, so use only areas whose
storage is fixed while the game is loaded (allocated at init, or static), not a pointer a
driver moves between banks.

### Controls

A fork's own settings and counters, for what a core option doesn't fit: a tool turns them on for
one run, they change no game and no savestate, and recordings don't list them. Our FBNeo fork
and the test core hand them over at `retro_load_game` with a second private command,
`GTH_ENVIRONMENT_SET_CONTROL_INTERFACE` (`RETRO_ENVIRONMENT_PRIVATE | 0x4755`):

```c
struct gth_control_interface {
    unsigned version;  /* 1 */
    bool (*get_control)(const char *name, int64_t *value);
    bool (*set_control)(const char *name, int64_t value);
};
```

Both answer `false` for a name they don't know, and `set_control` also for a counter or a value
the setting doesn't take. Every load starts at the defaults. `Core::control(name)` reads one
(`None`: no such control) and `Core::set_control(name, value)` sets one, returning whether the
core took it; in Python `Core` and `RetroEnv` have both, and `set_control` raises `ValueError`
instead.

| Control | Core | Values |
|---|---|---|
| `owner plane` | FBNeo (Psikyo games), test core | 1 keeps the board's owner plane and offers its area, 0 (default) neither. Until a frame is drawn after turning it on, the plane holds `0xFFFF`, a code no board has, so reading it too early fails instead of giving empty masks. `SpriteStream::bind_masks` turns it on, so sprite-mask exports need nothing more; code that reads the area itself (`RetroEnv.area`) turns it on first |
| `frames drawn` | test core | counter: the frames it drew since the load, to test what the host hid |
| `wait loops` | FBNeo | 1 (default) skips the known wait and copy loops of the 68000 and the Z80, 0 runs them, 2 runs them and compares with what the skip would have done (docs/cores.md, "Wait loops") |
| `wait loops known`, `wait loop skips`, `wait loop passes`, `wait loop mismatches` | FBNeo | counters since the load, for the 68000: loops known for the loaded program, skips made (or compared), the loop passes they stood for, and the differences found |
| `z80 wait loops known`, `z80 wait loop skips`, `z80 wait loop passes`, `z80 wait loop mismatches` | FBNeo, from `4556781` on | the same for the Z80; a build without them answers `None` |

### Hidden frames

With `hide_unseen_frames=True`, `RetroEnv` has each step tell the core, through
`GET_AUDIO_VIDEO_ENABLE`, not to draw the frames its observation doesn't use: all but the last,
or all but the last two with `maxpool` (`Core::run_sticky_hiding`; at a frame skip of 4, frames
1 and 2). They still run in full, sound included. Nothing hides frames unless it passes that
argument: training does it in its own environment settings. It is refused with `record`;
replays, exports, `gth` commands and `gth-play` never do it, and `gth bench --split` only for its
"hidden frames" measurement.

A core may keep something from frame to frame in its drawing code, so the argument is allowed
only for the cores and games in `gtharness.cores.HIDES_FRAMES`, and raises `ValueError` for any
other. FBNeo is the only core there, with Gunbird, Strikers 1945, Ketsui, DoDonPachi Dai-Ou-Jou and
its Black Label: over 542,843 recorded frames, showing the last one and the last two of every
four, every shown picture and every frame's RAM and savestate were those of a run that drew
everything. Samurai Aces is there too, compared over 64,000 frames of play, a whole loop of its
stages: every step's picture and RAM, and a savestate every 200 steps. Battle Garegga isn't: RAM and
savestates match, but the Toaplan driver computes the palette at the end of drawing, for the next frame to use,
so about 40% of the pictures shown had old colours. To add a game, add it to the list and run
`tests/test_hidden_frames.py` with its ROM; then compare whole recordings or a whole loop of play
the same way, since its scripted play sees only the first stage.

`Core::reset` restores a savestate taken right after loading, so every reset starts from the
same state. `retro_reset` is the console's reset button, and many cores keep RAM or NVRAM
through it, so it is only the fallback for cores that can't serialize at load time (some
report a savestate size of 0 until their first frame) or that refuse that state on a reset
(the snapshot is then dropped); `Core::resets_to_load_state` says which one a core gets.
`Core::soft_reset` calls `retro_reset` whatever the core: the start of a chained episode
(docs/evaluation.md, `start.later_episodes`), which continues from where the last one ended.
It runs no settle frames (below), which follow only savestate loads: a chained episode of a
game with `settle_frames` skips them (the ALE games have none).

`Core::load` takes the game's `settle_frames` (docs/games.md, "Settle frames"): after every
savestate load, the load snapshot's included, the core runs that many frames with no button
held and loads the state again, for cores whose first frame after a load would otherwise
depend on what ran before it. Settle frames aren't counted in `frames_run` or
`audio_frames`, their audio is dropped, and the frame is cleared after them as after any
load. `settle_frames_run_unseen_after_every_load` (crates/gth-core/tests/testcore.rs) checks
this on the test core's lag option, at load, on reset and on `unserialize`.

### Private memory ids

Our Genesis Plus GX, PCE Fast and Snes9x forks (docs/cores.md, "Forks") expose a frame's video state
through `retro_get_memory_data`, read with `Core::memory(id)` like any core memory (any `u32`
id reaches the core; `None` when it returns `NULL` or size 0). `libretro.h` gives the standard
ids the low byte (`RETRO_MEMORY_MASK`) and leaves the rest to cores, so the private ids are
`0x4754xxxx` ("GT"), unique across our cores. Each is a read-only view of the core's own
storage, or a copy the core makes outside its serialize path: none is in a savestate, so they
change no state's size or contents. Don't write through them. "Host order"
is little-endian on every platform the harness builds for.

The ids' only definition in code is `gth-libretro-sys`'s `GTH_MEMORY_*` constants
(`GTH_MEMORY_GENESIS_REG`, ...). The test core uses those, and Python reads them as
`_native.MEMORY_*` (`_native.MEMORY_GENESIS_REG`), so never write an id's number elsewhere. A
new id goes there, in gth-py's `core.rs` and `_native.pyi`, and in the tables below.

Genesis Plus GX (`genesis_plus_gx`):

| Id | Name | Bytes | Contents |
|---|---|---|---|
| `RETRO_MEMORY_VIDEO_RAM` (3) | `vram` | 65536 | VDP VRAM as 32768 host-order u16 words, so each word's bytes are swapped relative to the VDP's big-endian view (VDP byte `a` is at `a ^ 1`) |
| `0x47540010` | `reg` | 32 | VDP registers by number, one byte each: 0-23 are the VDP's, 24-31 unused |
| `0x47540011` | `cram` | 128 | CRAM as 64 host-order u16, **packed** as the core keeps it, not the VDP's bus format: 9 bits `BBBGGGRRR` (bits 8-6 blue, 5-3 green, 2-0 red). The bus word `0000BBB0GGG0RRR0` is `((p & 0x1C0) << 3) \| ((p & 0x38) << 2) \| ((p & 7) << 1)`; convert in the reader, not the core |
| `0x47540012` | `vsram` | 80 | VSRAM's 40 used entries as host-order u16, as written: the core stores all 16 bits, and the VDP uses the low 10 (11 in interlace mode 2), so mask in the reader |
| `0x47540018` | `word_ram_2m` | 262144 | Mega-CD word RAM in 2M mode (`scd.word_ram_2M`), host-order u16 words |
| `0x47540019` | `word_ram_1m` | 262144 | Mega-CD word RAM in 1M mode (`scd.word_ram`): bank 0's 128 KB, then bank 1's, host-order u16 words. Which of the two ids holds current data follows the mode bit (`$FF8002` bit 2, `MODE`) |
| `0x4754001A` | `scd_regs` | 512 | the Mega-CD gate array's registers (`scd.regs`, `$FF8000`-`$FF81FF`) as 256 host-order u16 |
| `0x4754001B` | `gfx_state` | 28 | the graphics ASIC's state as `gfx_context_save()` writes it into a savestate, host-order: `cycles` u32, `cyclesPerLine` u32, `dotMask` u32, `stampShift` u8, `mapShift` u8, `bufferOffset` u16, `bufferStart` u32, then `tracePtr` and `mapPtr` as u32 byte offsets into `word_ram_2m`. Once set, both offsets are below `0x40000`: the core masks them when the ASIC starts and in `gfx_context_load` (trace `& 0x3FFF8`, map `& ~((1 << (2 * mapShift + 1)) - 1) & 0x3FFFF`), and the trace pointer wraps to 0 at the end of word RAM. Refreshed at the end of every `retro_run` and on every read, so it is current after a savestate load too. Before the ASIC first runs, its pointers are unset and their offsets meaningless, and usually past `0x40000` |

The four Mega-CD ids are `NULL` (size 0) unless the core emulates the Mega-CD
(`system_hw == SYSTEM_MCD`: a CD image, or Mode 1 without a disc: a cartridge whose header
lists the CD hardware or that forces it, the Mega-CD add-on option, or the BIOS alone). Most
cartridge games have none of them, and a non-`NULL` id doesn't mean a CD game.

PCE Fast (`mednafen_pce_fast`), all `NULL` (size 0) before a game is loaded, and the same for a
HuCard and a disc. With a disc its memory map also has the Super System Card's 192 KB of RAM at
`0xD0000` and the CD unit's 64 KB at `0x100000`; `gth dump` tells the two apart by the second:

| Id | Name | Bytes | Contents |
|---|---|---|---|
| `RETRO_MEMORY_VIDEO_RAM` (3) | `vram` | 65536 | VDC VRAM as 32768 host-order u16 words (VDC word address `w` is bytes `2w`, `2w + 1`); upstream exposes it too |
| `0x47540020` | `sat` | 512 | the VDC's sprite attribute table (`vdc->SAT`, the copy the VRAM-SAT DMA fills from `SATB`) as 256 host-order u16: per sprite Y, X, pattern, attributes |
| `0x47540021` | `palette` | 1024 | the VCE colour table as 512 host-order u16, 9 bits `GGGRRRBBB` (bits 8-6 green, 5-3 red, 2-0 blue): entries 0-255 background, 256-511 sprites |
| `0x47540022` | `registers` | 48 | packed on every read, host-order: `0x00` 20 u16, VDC registers `0x00`-`0x13` by number (`MAWR`, `MARR`, `0x02` the VRAM read buffer `VRR`, `0x03`/`0x04` 0, `CR`, `RCR`, `BXR`, `BYR`, `MWR`, `HSR`, `HDR`, `VSR`, `VDR`, `VCR`, `DCR`, `SOUR`, `DESR`, `LENR`, `SATB`); `0x28` u8 the VDC address register (low 5 bits); `0x29` u8 the VDC status; `0x2A` u8 the VCE control register as written; `0x2B` 0; `0x2C` u16 the VCE colour table address; `0x2E` u16 0 |

Snes9x (`snes9x`), all `NULL` (size 0) before a game is loaded:

| Id | Name | Bytes | Contents |
|---|---|---|---|
| `RETRO_MEMORY_VIDEO_RAM` (3) | `vram` | 65536 | VRAM as the PPU addresses it: 32768 little-endian words; upstream exposes it too |
| `0x47540030` | `cgram` | 512 | 256 colours as host-order u16, `0bbbbbgggggrrrrr` |
| `0x47540031` | `oam` | 544 | the 512-byte low table (128 sprites of X, Y, tile, attributes), then the 32-byte high table (2 bits a sprite) |
| `0x47540032` | `registers` | 144 | one register row of 72 host-order u16 ("The line log" below), as of now, packed on every read |

All three cores, and any other that logs its lines:

| Id | Name | Bytes | Contents |
|---|---|---|---|
| `0x47540001` | `line_log` | by core | what each line of the last frame was drawn with: "The line log" below. Genesis Plus GX has none (`NULL`) for systems other than the Mega Drive and Mega-CD |

#### The line log

The log holds what the ids above can't show, since they are a frame's final state: each line's
registers, and every write that changed video memory once the display had started, with how many
of them each line was drawn with. `gth dump` writes it out (docs/dump.md, "Mid-frame changes").

- `crates/gth-libretro-sys/include/gth_line_log.h` defines the layout and the functions a core
  fills it with. It is the master copy: each fork has an identical one. All offsets are in the
  log itself, so every core's log, whatever its size, is read by the same code
  (`python/gtharness/dump/line_log.py`).
- `GTH_LINE_LOG_MAGIC` and `GTH_LINE_LOG_VERSION` in `gth-libretro-sys` are the header's (a test
  compares them), and the reader refuses a log with others.
- It is always on: it costs a copy of video memory a frame and a few words a line, which is lost
  in the noise of the cores' speed (about 1% on Snes9x).
- It is in static storage and in no savestate. It is emptied at each `retro_run`, and by
  `unserialize`, so after a load there is no log until a frame has run.

A memory's words are as its own id gives them (Genesis CRAM packed, for example). The register
rows are each core's own `uint16` fields:

| Core | Row 0 | Rows | Fields |
|---|---|---|---|
| `genesis_plus_gx` | displayed line 0 | 240; those past the display's height aren't drawn | 0-23 the VDP registers; 24, 25 the line's hscroll words for planes A and B; 26, 27 VSRAM words 0 and 1; 28-31 zero. `drawn[3]` counts the VRAM writes when the line's sprites were read, and the state bit `UNKNOWN_SPRITES` marks a line whose sprites that doesn't explain (docs/dump.md, "Genesis") |
| `snes9x` | scanline 1 | 239 | 0-51 the last byte written to each of `$2100`-`$2133`; 52-59 the scrolls, BG1's H and V to BG4's; 60-67 `M7A`-`M7D`, `M7X`, `M7Y`, `M7HOFS`, `M7VOFS`; 68 the fixed colour, `0bbbbbgggggrrrrr`; 69 the first sprite in priority order, with bit 15 when it moves with the line; 70 the interlace field; 71 zero. Fields 52-67 are those the line latched at its dot 128 (32 or 8 in a few games). The others are those it was drawn with: a write to `$2102`, `$2103` or `$2133` (but for bits 0, 1 and 3), or OAM's address moving, also shows in earlier lines the core still had queued (docs/dump.md, "Super Nintendo"). `line` in a write is the scanline, 1 for row 0 |
| `mednafen_pce_fast` | VDC line 14 | 249 | 0-9 `CR`, `RCR`, `BXR`, `BYR`, `MWR`, `HSR`, `HDR`, `VSR`, `VDR`, `VCR`; 10, 11 the latched X scroll and background row (not wrapped); 12 bit 2 burst mode, bit 3 displayed; 13 the display line, 0 outside it; 14 the VCE control register; 15 zero |

The ids hold the known patterns of ppu's free test ROMs (`genesis-test-rom.rkt`'s output,
`pce-test.s` and `snes-test.s`, built locally and never committed: docs/roms.md).

## Test core

`crates/gth-testcore` is a deterministic libretro core (a `cdylib`) that stands in for real
cores in tests and CI: video, input, RAM, core options and savestates, with no ROM.

- **Content** is optional (`SET_SUPPORT_NO_GAME`). Content bytes, passed in memory
  (`need_fullpath = false`, extensions `gthc` and `cue`), only seed the PRNG. A `.cue` path is a disc
  (docs/games.md, "Discs"): the core reads the files its `FILE` lines name from beside it,
  as a CD core does, and seeds the PRNG with their bytes joined in order, so a changed track
  changes the game; loading fails if the sheet names none or one can't be read.
- **Video**: 320x240 `XRGB8888` at 60 fps; `retro_load_game` fails if the host refuses the
  format. Each frame: the background's green is the low byte of the frame number (the number
  of `retro_run` calls since load or reset, so the first frame is 1) and its blue is the PRNG
  state's low byte (0 without content); a strip of 16 cells, 20x8 each, across the top, cell
  `id` coloured `0xFF0000 | id * 0x1010` while joypad button `id` is held; a 16x16 white
  square, starting at (152, 112), that the d-pad moves by the `gth_testcore_step` core option
  (`2|1|4` pixels, default 2) per frame, clamped to the screen. With the `gth_testcore_dupe`
  core option `on` (default `off`) and a host that answers `GET_CAN_DUPE`, a frame with no
  button held sends no new picture (`NULL`, repeat the previous one), as cores do on static
  screens. The core asks `GET_AUDIO_VIDEO_ENABLE` every frame: with video off it draws nothing
  and sends `NULL` too, and with audio off it sends no samples. It also asks in
  `retro_serialize` and `retro_unserialize`, and refuses the state if it is answered.
  With the `gth_testcore_skips` core option `on` (default `off`), it keeps other state for what it
  skips, as some real cores do: byte 9 of RAM counts the frames not drawn, and each adds 16 to
  the background's green; the last byte of a savestate counts those without sound, which
  neither RAM nor the picture shows. It also has `genesis_plus_gx`'s fault: once told that
  sound is off, a declined question leaves it off (and still counting) and makes it forget that
  it was told, so a later "sound on" doesn't help. Only "sound on" straight after "off" does.
  With the `gth_testcore_lag` core option `on` (default `off`), the background's red is the
  low 7 bits of the previous frame's number (drawn or repeated; 0 when none has run since
  load), which savestates don't hold: like FBNeo's Toaplan drivers, which draw with the
  palette computed after the previous frame, the first frame after a load shows what the
  process ran before it (docs/games.md, `settle_frames`).
- **Sprites**: with the `gth_testcore_sprites` core option `on` (default `off`, read at load;
  `after` below),
  the core registers the area interface (above, "Named areas") with two areas, `gth_testcore
  sprites` and `gth_testcore owner plane` (below), and keeps a buffered marker list: after
  each frame (and on load, reset and `unserialize`) it lists a 4x4 marker at the square's
  centre and one at (4 + 6i, 10) for each
  of the first 8 lives (byte 8 of RAM), and the next frame draws them magenta (`0xFF00FF`) on
  top. The list derives from what savestates hold, so a load restores it. Layout: a count
  byte, then 9 entries of x, y (i16) and width, height (u8), little-endian. As with Psikyo's
  lists, reading it between frames gives what the next frame draws. The second area, `gth_testcore
  owner plane`, is an owner plane like our FBNeo fork's Psikyo one (docs/recording-format.md,
  "Sprite masks"), offered once the `owner plane` control (above, "Controls") is on: 320 x 240
  native-endian u16 codes of what drew each pixel of the last drawn frame, 0 for the
  background, `0xFF00` for the square, `0xFF01` for a held button's cell and 1 + its index in
  the list for a marker, which a later marker covers where they overlap
  (the square's marker and a lives marker do when the square is near the top left). A
  repeated frame (`gth_testcore_dupe`) leaves it as the frame it repeats drew it. With the
  option `after` the core draws the same, but offers `gth_testcore drawn sprites` in place of
  `gth_testcore sprites`: the same layout, holding the list the last drawn frame drew, as a
  board read after the frame does (docs/recording-format.md, "Sprite labels", read timing). It
  isn't derived from the saved state, so after a load it holds whatever the process last
  drew until the next frame draws, and a repeated frame leaves the list of the frame it
  repeats. With the option `off` nothing
  changes.
- **Video memory**: with the `gth_testcore_video` core option `genesis`, `segacd`, `pce` or
  `pcecd` (default `off`, read at load), `retro_get_memory_data` also answers our Genesis Plus
  GX or PCE Fast fork's ids (above, "Private memory ids") with fake contents of the same sizes, for
  `gth dump` (docs/dump.md). They are recomputed from the frame number after each frame and
  on load, reset and `unserialize`, so a load restores them. Words are host-order u16. VRAM
  word w holds w + frame (wrapping), then a sprite table of 1 + frame % 8 sprites is written
  over it. Genesis: the table is at VDP $F000 (register 5 = $78), linked 2x2-cell sprites at
  x = y = 128 + 16i; register 0 has bit 4 (H interrupt) on odd frames, register 11 is
  frame % 4 (the hscroll mode), register 12 is 0 (H32) every third frame and $81 (H40)
  otherwise, register 18 is 5 (a window) on even frames; CRAM entry i is (7i + frame) & $1FF
  and VSRAM word i (all 16 bits) is $1234i + frame. Sega CD: the Genesis's, and gate-array word
  i is $0101i ^ $5A00, but $FF8002 is $2A00 with bit 2 (1M mode) on odd frames and frame % 3 in
  bits 3-4, and $FF8058 is 3 with bit 15 (GRON) every fourth frame; 2M word RAM word w is
  (w & $FFFF) ^ $5A5A (the XOR in its second half only) + frame, and word i of 1M bank b is
  ~i ^ $A5A5 (the XOR in bank 1 only) + frame, both filled in either mode; the ASIC's state is
  constant but for `cycles`, $123400 + frame. PCE: SAT entry i is a 16x16 sprite at
  y = 64 + 16i, x = 32 + 16i; the VDC registers are CR $C8 (with bit 2, the RCR interrupt, on
  odd frames), RCR $80, BXR frame & $3FF, BYR 2 * frame & $1FF, MWR $10, HSR $0202, HDR
  $031F, VSR $0F02, VDR $EF, VCR 4; palette entry i is (5i + frame) & $1FF. PC Engine CD: the
  same, with 64 KB of zeros at $100000 in the memory map, where PCE Fast has the CD's RAM. The
  320x240 frame doesn't change. `gth_testcore_initial_scanline` (`3|0`) stands in for PCE Fast's
  `pce_fast_initial_scanline`, which `gth dump` reads to place the frame's rows; the core
  ignores it.
- **Line log**: with fake video memory, the `gth_testcore_line_log` core option (default `off`,
  read at load) adds a line log (above) whose end is that memory. `still`: no writes, and every
  displayed line has the frame-end registers (PCE lines outside the display have BXR $3FF, which
  a dump must not show). `split`: up to displayed line 100 the registers differ
  (Genesis and Sega CD: register 7 is $21 and the first hscroll $50; PCE: BXR $155, BYR $AA), and
  writes after line 100 is drawn change CRAM or palette word 5 from $FF, VSRAM word 1 from $3333
  and VRAM word $10 from $2222, which a write after line 50 had changed from $1111.
- **Log**: with the `gth_testcore_log` core option `on` (default `off`, read at load), the load
  logs one line of each level, with arguments to format, through the host's callback ("Core
  logs"), and fails if the host gives none.
- **Input**: port 0 joypad, queried per button (not with `RETRO_DEVICE_ID_JOYPAD_MASK`).
- **Audio**: 800 stereo samples per `retro_run` (48 kHz), through the batch callback: silent, or
  with the `gth_testcore_sound` core option `on` (default `off`, read at load) numbered, so a test
  can check every sample and channel. Sample i of frame f is then 800f + i, wrapped to 16 bits,
  on the left, and its bitwise complement on the right.
- **RAM**: `RETRO_MEMORY_SYSTEM_RAM` is 256 bytes, also registered with `SET_MEMORY_MAPS` at
  address 0. Bytes 0-3 are the score, 8 packed BCD digits with the most significant byte
  first, which goes up by 1 on every frame A is held and wraps after 99999999. Bytes 4-7 are
  the last PRNG output (xorshift32 seeded with FNV-1a of the content, little-endian; zero
  without content). Byte 8 is a lives counter for rewind tests: +1 (wrapping) on every frame
  Select is held, then -1 (stopping at 0) on every frame L is held. Byte 9 is
  `gth_testcore_skips`' (above). The rest stays zero. No save RAM.
- **Savestates**: 276 bytes, the frame number, square position, PRNG state and system RAM. The
  options are not saved, and a state that is short or puts the square off screen is
  refused. `retro_reset` is a soft reset, like a console's reset button: the frame number and
  the square start over, but RAM (so the score) and the PRNG keep their values.

- **One instance per process**: like real cores, it keeps its state in process-globals
  (libretro callbacks carry no user pointer), so one process can't run two instances of the
  same core file. The host enforces one core per process anyway (architecture.md).

Its unit tests (`src/tests.rs`) call the exported functions directly with a fake host behind
the callbacks. `tests/cdylib.rs` loads the built library by path, as the host will, to check
the file name and the exports on each OS.

### Loading the test core in tests

Tests that load the core as a library get its path from `gth_test_support::testcore_path()`
(`crates/gth-test-support`, a dev-dependency). `cargo test` doesn't build a cdylib-only
package's library, so the helper runs `cargo build -p gth-testcore` itself (with `--release`
when the tests are optimized; not `--target`) and takes the path from cargo's JSON output,
which also works with any `CARGO_TARGET_DIR`.

The library is `libgth_testcore.so` on Linux, `libgth_testcore.dylib` on macOS and
`gth_testcore.dll` on Windows, where the MSVC target also writes its import library
(`gth_testcore.dll.lib`) and debug symbols (`gth_testcore.pdb`) beside it. Code outside cargo
that copies or loads the core uses these names (`LIBRARY` in `tests/conftest.py`).

Python tests use the session fixture `testcore_path` (`tests/conftest.py`), which follows the
same rule (`cargo build -p gth-testcore --message-format=json`, path from the JSON) before any
test loads the core. It runs cargo directly rather than through a Rust helper under
`cargo run`, whose nested build could wait on the outer cargo's lock on Windows. pytest runs
in one process, so every test that loads the core closes it, even when it fails (the `env`
fixture or the `retro_env` context manager in `tests/test_env.py`): a leaked core makes every
later load fail with "another core is loaded".

Even a no-op `cargo build` links the library into place again (a new file at the same path),
so a process that loads it while another process builds can find it missing or half
written: "CoreLoad … dlopen failed", or a hang in `dlopen`. And on Windows a DLL that a
process has loaded can't be overwritten. So the helper builds once per process, under an
exclusive lock on `gth-testcore-build-<user>.lock` in the system's temporary directory (one
for every checkout, since worktrees can share a `CARGO_TARGET_DIR`), and, still under the
lock, copies the library to `gth-test-support/<hash of its contents>/` beside it, under the same
file name. A cargo run outside the lock (another worktree building into the same target
dir) can still replace the library during that read, so the read is retried until it gets
the whole file unchanged (10 tries, then a panic naming the library). That copy, which
nothing overwrites, is the path it returns, so core-loading test
binaries can run in parallel processes (as `cargo nextest` does, or across worktrees). Old
copies stay until `cargo clean`. `scripts/stress-testcore.py` runs many copies of one test
binary at once to check this (docs/testing.md, "Parallel test processes").

The pytest fixture loads cargo's own path, not a copy: don't run Rust core-loading tests
beside pytest in the same checkout.
