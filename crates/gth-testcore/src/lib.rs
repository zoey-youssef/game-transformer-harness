//! A tiny deterministic libretro core that tests and CI load instead of real cores and ROMs.
//!
//! What it draws, where the score lives and what a savestate holds: docs/libretro.md,
//! "Test core". libretro calls a core from one thread at a time, and the core keeps its
//! state in process-globals because the callbacks carry no user pointer. Like a real core, it
//! is a singleton: one process can't run two instances of the same core file.

use std::ffi::{CStr, c_char, c_uint, c_void};
use std::sync::{Mutex, MutexGuard, PoisonError};

use gth_libretro_sys::*;

const WIDTH: usize = 320;
const HEIGHT: usize = 240;
const SQUARE: usize = 16;
const SQUARE_COLOUR: u32 = 0x00FF_FFFF;
/// Height of the strip of 16 button cells, each `WIDTH / 16` wide, at the top of the frame.
const STRIP: usize = 8;
const RAM_SIZE: usize = 0x100;
/// RAM offset of the score: 8 BCD digits in 4 bytes, most significant byte first.
const SCORE: usize = 0;
/// RAM offset of the last PRNG output, a little-endian u32 (zero without content).
const RNG_OUT: usize = 4;
/// RAM offset of a lives counter for rewind tests: Select held adds one, L held takes one
/// (stopping at zero); nothing else changes it.
const LIVES: usize = 8;
/// RAM offset of the frames not drawn, with `gth_testcore_skips`.
const UNDRAWN: usize = 9;
/// Offset in a savestate's RAM (its last byte, zero in RAM itself) of the frames run without
/// sound, with `gth_testcore_skips`.
const SILENT: usize = RAM_SIZE - 1;
/// frame (u64), x, y (i32), rng (u32), RAM; all little-endian.
const STATE_SIZE: usize = 8 + 4 + 4 + 4 + RAM_SIZE;
const SAMPLE_RATE: usize = 48_000;
const FPS: usize = 60;
/// Stereo samples per `retro_run`.
const FRAME_SAMPLES: usize = SAMPLE_RATE / FPS;
static SILENCE: [i16; 2 * FRAME_SAMPLES] = [0; 2 * FRAME_SAMPLES];

const STEP_KEY: &CStr = c"gth_testcore_step";
const DUPE_KEY: &CStr = c"gth_testcore_dupe";
const LAG_KEY: &CStr = c"gth_testcore_lag";
/// Core option `gth_testcore_skips`: keep other state when the host says a frame won't be seen
/// or heard, as some real cores do, for `gth bench --split` to find.
const SKIPS_KEY: &CStr = c"gth_testcore_skips";
const SPRITES_KEY: &CStr = c"gth_testcore_sprites";
/// The sprite list's area name (`GTH_ENVIRONMENT_SET_AREA_INTERFACE`) with
/// `gth_testcore_sprites = "on"`: the list the next frame draws.
const SPRITES_AREA: &CStr = c"gth_testcore sprites";
/// The area name with `gth_testcore_sprites = "after"`: the list the last drawn frame drew,
/// for a board read after the frame.
const DRAWN_AREA: &CStr = c"gth_testcore drawn sprites";
/// Markers in the sprite list: one for the square, then up to 8 for lives.
const MAX_SPRITES: usize = 9;
/// Bytes per sprite list entry: x, y (i16), width, height (u8); all little-endian.
const SPRITE_SIZE: usize = 6;
/// The sprite list: a count byte, then `MAX_SPRITES` entries.
const SPRITES_SIZE: usize = 1 + MAX_SPRITES * SPRITE_SIZE;
const MARKER: usize = 4;
/// The owner plane's area name: per pixel of the last drawn frame, a native-endian u16 code
/// of what drew it, as our FBNeo fork's Psikyo owner plane (docs/libretro.md, "Test core").
const OWNER_AREA: &CStr = c"gth_testcore owner plane";
/// The control that offers [`OWNER_AREA`], 0 (the default) or 1, as our FBNeo fork's.
const OWNER_CONTROL: &CStr = c"owner plane";
/// A counter: the frames drawn since the load, so tests see which frames the host hid.
const DRAWN_CONTROL: &CStr = c"frames drawn";
/// What the plane holds from [`OWNER_CONTROL`] being turned on until a frame is drawn.
const OWNER_NOT_DRAWN: u16 = 0xFFFF;
/// Owner codes: the background, then the square and the button cells as two "tilemap
/// layers"; a marker's code is 1 + its index in the list.
const OWNER_BACKDROP: u16 = 0;
const OWNER_SQUARE: u16 = 0xFF00;
const OWNER_BUTTONS: u16 = 0xFF01;
/// Magenta: red 0xFF, which the background never has, and green 0, which no button cell has.
const MARKER_COLOUR: u32 = 0x00FF_00FF;
/// Core option `gth_testcore_video`, read at load: fake video memory under our Genesis Plus
/// GX or PCE Fast fork's memory ids (docs/libretro.md, "Private memory ids"), for `gth dump`.
const VIDEO_KEY: &CStr = c"gth_testcore_video";
/// Core option `gth_testcore_line_log`, read at load: a fake line log (`gth_line_log.h`) beside
/// `gth_testcore_video`'s memory, so `gth dump` has mid-frame changes to write.
const LINE_LOG_KEY: &CStr = c"gth_testcore_line_log";
/// Core option `gth_testcore_initial_scanline`: stands in for PCE Fast's
/// `pce_fast_initial_scanline`, which `gth dump` reads to place the frame's rows. The frame
/// stays 320x240 whatever its value.
const INITIAL_SCANLINE_KEY: &CStr = c"gth_testcore_initial_scanline";
/// Core option `gth_testcore_log`: at load, one line of each level through the host's log
/// callback, called unchecked as PCE Fast does; the load fails if the host declines it.
const LOG_KEY: &CStr = c"gth_testcore_log";
/// Core option `gth_testcore_sound`, read at load: samples that tell every sample, frame and
/// channel apart ([`frame_sound`]) instead of silence.
const SOUND_KEY: &CStr = c"gth_testcore_sound";
/// Bytes of VRAM, the same under both systems.
const VRAM_SIZE: usize = 0x10000;

const VERSION: &CStr =
    match CStr::from_bytes_with_nul(concat!(env!("CARGO_PKG_VERSION"), "\0").as_bytes()) {
        Ok(version) => version,
        Err(_) => panic!("version has a NUL"),
    };

/// The colour of button `id`'s cell while it is held. Red is 0xFF, which the background never
/// has, and each id gets its own green and blue.
const fn button_colour(id: usize) -> u32 {
    0x00FF_0000 | (id as u32 * 0x1010)
}

#[derive(Clone, Copy)]
struct Callbacks {
    environment: retro_environment_t,
    video: retro_video_refresh_t,
    audio_batch: retro_audio_sample_batch_t,
    input_poll: retro_input_poll_t,
    input_state: retro_input_state_t,
}

const NO_CALLBACKS: Callbacks = Callbacks {
    environment: None,
    video: None,
    audio_batch: None,
    input_poll: None,
    input_state: None,
};

static CALLBACKS: Mutex<Callbacks> = Mutex::new(NO_CALLBACKS);

/// The loaded game. Never locked while a host callback runs, so the host may call back into
/// the core (for example `retro_get_memory_data` from its video callback).
static GAME: Mutex<Option<Game>> = Mutex::new(None);

fn lock<T>(mutex: &Mutex<T>) -> MutexGuard<'_, T> {
    mutex.lock().unwrap_or_else(PoisonError::into_inner)
}

/// Frame `frame`'s interleaved stereo samples with `gth_testcore_sound`: the left channel counts
/// up by one a sample, on from frame to frame (its first sample is `800 * frame`, wrapped to 16
/// bits), and the right is its bitwise complement, so the two never match.
fn frame_sound(frame: u64) -> Vec<i16> {
    let first = frame.wrapping_mul(FRAME_SAMPLES as u64);
    (0..FRAME_SAMPLES as u64)
        .flat_map(|i| {
            let left = first.wrapping_add(i) as i16;
            [left, !left]
        })
        .collect()
}

struct Game {
    /// `retro_run` calls since load or reset.
    frame: u64,
    x: i32,
    y: i32,
    /// xorshift32 state seeded from the content; 0 means no PRNG (loaded without content).
    rng: u32,
    /// Boxed so the pointer handed to the host stays put until `retro_unload_game`.
    ram: Box<[u8; RAM_SIZE]>,
    /// Core option `gth_testcore_step`: pixels the square moves per frame. Not saved, as
    /// options aren't in real cores' savestates either.
    step: i32,
    /// Core option `gth_testcore_dupe`: on frames with no button held, send no new frame
    /// (`NULL`, "repeat the previous one"), if the host allows it. Not saved either.
    dupe: bool,
    /// Core option `gth_testcore_lag`: draw the background's red from `previous`, as FBNeo's
    /// Toaplan drivers draw with the palette they computed after the previous frame.
    lag: bool,
    /// Core option `gth_testcore_skips`: count the frames not drawn in RAM ([`UNDRAWN`]), which
    /// moves the background's green, and those without sound in `silent`.
    skips: bool,
    /// Counted with `skips`, and only in savestates ([`SILENT`]): neither RAM nor the picture
    /// shows it.
    silent: u8,
    /// With `skips`: sound is off, as the host last answered. Declining doesn't turn it back on
    /// but forgets that it is off (`told_silent`), so the next answer "sound on" does only if it
    /// comes straight after: the fault of `genesis_plus_gx`.
    muted: bool,
    told_silent: bool,
    /// The low 7 bits of the previous frame's number, set after each frame (drawn or not) and
    /// 0 at load: state the core derives while running and its savestates don't hold.
    previous: u8,
    /// Core option `gth_testcore_sprites`, read at load: keep and draw a buffered sprite list
    /// (`on` or `after`).
    sprites_on: bool,
    /// `gth_testcore_sprites = "after"`: expose `drawn` (as [`DRAWN_AREA`]) instead of
    /// `sprites`.
    expose_drawn: bool,
    /// The sprite list the next frame draws, which `buffer_sprites` derives from the saved
    /// state (square position, lives) as hardware buffers sprite RAM at vblank. Boxed so the
    /// area handed to the host stays put until `retro_unload_game`.
    sprites: Box<[u8; SPRITES_SIZE]>,
    /// The list the last drawn frame drew, copied from `sprites` as it draws them. Not
    /// derived from the saved state: after a load it holds what the process last drew until
    /// the next frame draws, and a repeated frame leaves the list of the frame it repeats.
    /// Boxed, as `sprites` is.
    drawn: Box<[u8; SPRITES_SIZE]>,
    /// Who drew each pixel of the last drawn frame (`OWNER_*`, or 1 + a marker's index),
    /// exposed with `sprites_on` once [`OWNER_CONTROL`] is on; boxed, as the sprite list is, so
    /// the area stays put.
    owner: Box<[u16]>,
    /// [`OWNER_CONTROL`]: expose `owner`.
    owner_on: bool,
    /// [`DRAWN_CONTROL`].
    frames_drawn: i64,
    /// Core option `gth_testcore_sound`, read at load.
    sound: bool,
    /// The fake video memory of `gth_testcore_video`, if on; derived from the frame number.
    video: Option<Video>,
    pixels: Vec<u32>,
}

/// `gth_testcore_video`: which fork's memory ids the core fakes.
#[derive(Clone, Copy, PartialEq, Eq)]
enum VideoSystem {
    Off,
    Genesis,
    /// The Genesis's, with the Mega-CD's beside them.
    SegaCd,
    Pce,
    /// The PC Engine's, with the CD unit's RAM in the memory map.
    PceCd,
}

/// Fake video memory: each area by its memory id. Boxed slices that are never reallocated, so
/// the pointers handed to the host stay put until `retro_unload_game`.
struct Video {
    system: VideoSystem,
    log: LineLog,
    areas: Vec<(c_uint, Box<[u8]>)>,
}

/// The Genesis's areas: each one's memory id and size.
const GENESIS_AREAS: [(c_uint, usize); 4] = [
    (RETRO_MEMORY_VIDEO_RAM, VRAM_SIZE),
    (GTH_MEMORY_GENESIS_REG, 32),
    (GTH_MEMORY_GENESIS_CRAM, 128),
    (GTH_MEMORY_GENESIS_VSRAM, 80),
];
/// The PC Engine CD's 64 KB of RAM, which PCE Fast has in its memory map only with a disc.
/// Always zero here.
static CD_RAM: [u8; 0x10000] = [0; 0x10000];
/// Where it is: bank $80, as PCE Fast maps it.
const CD_RAM_START: usize = 0x80 * 0x2000;
/// The Mega-CD's word RAM: 256 KB in either mode.
const WORD_RAM_SIZE: usize = 0x40000;

/// `gth_testcore_line_log`: what the fake line log says the frame did.
#[derive(Clone, Copy, PartialEq, Eq)]
enum LineLog {
    /// No log, as a core without one.
    Off,
    /// Every line drawn from the frame-end registers, and no writes.
    Still,
    /// Registers and memory that change on line [`SPLIT_LINE`].
    Split,
}

/// The displayed line on which [`LineLog::Split`] changes everything: its writes come after the
/// line is drawn, so they show from the next one.
const SPLIT_LINE: usize = 100;
/// Room for each memory's writes in the fake log.
const LOG_CAPACITY: usize = 8;
/// `gth_line_log.h`: the header, and the header's per-memory part.
const LOG_HEADER_SIZE: usize = 48 + 4 * LOG_MEMORY_SIZE;
const LOG_MEMORY_SIZE: usize = 24;
/// `gth_log_line_info` and `gth_log_entry`.
const LOG_LINE_SIZE: usize = 16;
const LOG_ENTRY_SIZE: usize = 8;

/// One memory of the fake log: its contents at the frame's end, and the writes that made them so,
/// as (displayed line, word, the word's value before the write).
struct LoggedMemory {
    end: Vec<u16>,
    writes: Vec<(usize, usize, u16)>,
}

/// Lays out a line log as `gth_line_log.h` (gth-libretro-sys) defines it. `rows` holds the
/// register row of each line that has one, and whether it was drawn; `first_displayed` is the row
/// of displayed line 0; `memories` goes by `GTH_LOG_*`, with empty ones the system doesn't have.
fn line_log(
    first_line: usize,
    first_displayed: usize,
    rows: &[Option<Vec<u16>>],
    memories: &[LoggedMemory; 4],
) -> Vec<u8> {
    let fields = rows.iter().flatten().next().map_or(0, Vec::len);
    let registers = LOG_HEADER_SIZE;
    let lines = registers + rows.len() * fields * 2;
    let mut log = vec![0; lines + rows.len() * LOG_LINE_SIZE];
    for (r, row) in rows.iter().enumerate() {
        let Some(row) = row else { continue };
        for (f, &value) in row.iter().enumerate() {
            put_word(&mut log[registers..], r * fields + f, value);
        }
        let info = &mut log[lines + r * LOG_LINE_SIZE..];
        for (m, memory) in memories.iter().enumerate() {
            let before = |&&(line, ..): &&(usize, usize, u16)| first_displayed + line < r;
            put_word(info, m, memory.writes.iter().filter(before).count() as u16);
        }
        put_word(info, 4, 1); // GTH_LOG_LINE_DRAWN
    }
    for (m, memory) in memories.iter().enumerate() {
        if memory.end.is_empty() {
            continue;
        }
        let copy = log.len();
        let entries = copy + memory.end.len() * 2;
        log.resize(entries + LOG_CAPACITY * LOG_ENTRY_SIZE, 0);
        let mut words = memory.end.clone();
        // Undo the writes from the last, so each one's value is what the next one found.
        for (i, &(line, index, before)) in memory.writes.iter().enumerate().rev() {
            let entry = &mut log[entries + i * LOG_ENTRY_SIZE..];
            put_word(entry, 0, (first_line + first_displayed + line) as u16);
            put_word(entry, 1, 8 + i as u16);
            put_word(entry, 2, index as u16);
            put_word(entry, 3, words[index]);
            words[index] = before;
        }
        for (w, &value) in words.iter().enumerate() {
            put_word(&mut log[copy..], w, value);
        }
        let count = memory.writes.len();
        let sizes = [memory.end.len() * 2, copy, entries, LOG_CAPACITY, count, 0];
        for (i, value) in sizes.into_iter().enumerate() {
            put_u32(&mut log[48 + m * LOG_MEMORY_SIZE..], i, value as u32);
        }
    }
    let header = [
        GTH_LINE_LOG_MAGIC,
        GTH_LINE_LOG_VERSION,
        log.len() as u32,
        1, // started
        first_line as u32,
        rows.len() as u32,
        fields as u32 * 2,
        registers as u32,
        lines as u32,
    ];
    for (i, value) in header.into_iter().enumerate() {
        put_u32(&mut log, i, value);
    }
    log
}

/// Writes host-order u32 `value` at u32 `index` of `area`.
fn put_u32(area: &mut [u8], index: usize, value: u32) {
    area[4 * index..4 * index + 4].copy_from_slice(&value.to_ne_bytes());
}

/// `area`'s host-order u16 words.
fn words(area: &[u8]) -> Vec<u16> {
    let (pairs, _) = area.as_chunks::<2>();
    pairs.iter().map(|&pair| u16::from_ne_bytes(pair)).collect()
}

/// Writes host-order u16 `value` at word `index` of `area`.
fn put_word(area: &mut [u8], index: usize, value: u16) {
    area[2 * index..2 * index + 2].copy_from_slice(&value.to_ne_bytes());
}

impl Video {
    fn new(system: VideoSystem, log: LineLog) -> Option<Self> {
        let sizes: &[(c_uint, usize)] = match system {
            VideoSystem::Off => return None,
            VideoSystem::Genesis => &GENESIS_AREAS,
            VideoSystem::SegaCd => &[
                GENESIS_AREAS[0],
                GENESIS_AREAS[1],
                GENESIS_AREAS[2],
                GENESIS_AREAS[3],
                (GTH_MEMORY_SCD_WORD_RAM_2M, WORD_RAM_SIZE),
                (GTH_MEMORY_SCD_WORD_RAM_1M, WORD_RAM_SIZE),
                (GTH_MEMORY_SCD_REGS, 512),
                (GTH_MEMORY_SCD_GFX_STATE, 28),
            ],
            VideoSystem::Pce | VideoSystem::PceCd => &[
                (RETRO_MEMORY_VIDEO_RAM, VRAM_SIZE),
                (GTH_MEMORY_PCE_SAT, 512),
                (GTH_MEMORY_PCE_PALETTE, 1024),
                (GTH_MEMORY_PCE_REGISTERS, 48),
            ],
        };
        let areas = sizes
            .iter()
            .map(|&(id, size)| (id, vec![0; size].into_boxed_slice()))
            .collect();
        let mut video = Video { system, log, areas };
        if log != LineLog::Off {
            // Its size doesn't depend on the frame, so `fill` writes over it in place.
            let data = video.line_log().into_boxed_slice();
            video.areas.push((GTH_MEMORY_LINE_LOG, data));
        }
        Some(video)
    }

    /// The fake line log of the areas as they are: they hold the frame's end.
    fn line_log(&mut self) -> Vec<u8> {
        let split = self.log == LineLog::Split;
        let system = self.system;
        let mut logged = |id, writes: &[(usize, usize, u16)]| LoggedMemory {
            end: words(self.area(id)),
            writes: if split { writes.to_vec() } else { Vec::new() },
        };
        let none = || LoggedMemory {
            end: Vec::new(),
            writes: Vec::new(),
        };
        // VRAM word $10 changes twice, so the order of the writes shows.
        let vram = [(SPLIT_LINE - 50, 0x10, 0x1111), (SPLIT_LINE, 0x10, 0x2222)];
        let vram = logged(RETRO_MEMORY_VIDEO_RAM, &vram);
        match system {
            VideoSystem::Off => Vec::new(),
            VideoSystem::Genesis | VideoSystem::SegaCd => {
                let cram = logged(GTH_MEMORY_GENESIS_CRAM, &[(SPLIT_LINE, 5, 0x0FF)]);
                let vsram = logged(GTH_MEMORY_GENESIS_VSRAM, &[(SPLIT_LINE, 1, 0x3333)]);
                let reg = self.area(GTH_MEMORY_GENESIS_REG)[..24].to_vec();
                let row = |line: usize| {
                    let mut row = vec![0; 32];
                    for (field, &value) in row.iter_mut().zip(&reg) {
                        *field = u16::from(value);
                    }
                    row[24..28].copy_from_slice(&[1, 2, 3, 4]); // the scrolls
                    if split && line <= SPLIT_LINE {
                        row[7] = 0x21; // the backdrop
                        row[24] = 0x50;
                    }
                    row
                };
                // 224 displayed lines, in a log with room for 240.
                let rows: Vec<_> = (0..240).map(|r| (r < 224).then(|| row(r))).collect();
                line_log(0, 0, &rows, &[cram, vram, vsram, none()])
            }
            VideoSystem::Pce | VideoSystem::PceCd => {
                let palette = logged(GTH_MEMORY_PCE_PALETTE, &[(SPLIT_LINE, 5, 0x0FF)]);
                let vdc = words(self.area(GTH_MEMORY_PCE_REGISTERS));
                let row = |r: usize| {
                    // Row 0 is VDC line 14, and the display is lines 17 to 256.
                    let line = r.checked_sub(3).filter(|&line| line < 240);
                    let mut row = vec![0; 16];
                    row[..5].copy_from_slice(&vdc[0x05..0x0A]);
                    row[5..10].copy_from_slice(&vdc[0x0A..0x0F]);
                    if split && line.is_some_and(|line| line <= SPLIT_LINE) {
                        row[2] = 0x155; // BXR
                        row[3] = 0x0AA; // BYR
                    }
                    if line.is_none() {
                        row[2] = 0x3FF; // the last frame's, say: a blank line doesn't show it
                    }
                    row[10] = row[2];
                    row[11] = row[3] + line.unwrap_or(0) as u16; // not wrapped, as the VDC's
                    row[12] = if line.is_some() { 8 } else { 0 };
                    row[13] = line.unwrap_or(0) as u16;
                    row
                };
                let rows: Vec<_> = (0..249).map(|r| Some(row(r))).collect();
                line_log(14, 3, &rows, &[palette, vram, none(), none()])
            }
        }
    }

    fn area(&mut self, id: c_uint) -> &mut [u8] {
        let (_, area) = (self.areas.iter_mut())
            .find(|(area_id, _)| *area_id == id)
            .expect("an id of this system");
        area
    }

    /// Fills the areas from frame number `frame` (docs/libretro.md, "Test core"), so they
    /// follow from what savestates hold.
    fn fill(&mut self, frame: u64) {
        let n = frame as u16;
        let odd = !frame.is_multiple_of(2);
        // Up to 8 sprites, all on screen.
        let sprites = 1 + (frame % 8) as usize;
        let system = self.system;
        let vram = self.area(RETRO_MEMORY_VIDEO_RAM);
        for w in 0..VRAM_SIZE / 2 {
            put_word(vram, w, (w as u16).wrapping_add(n));
        }
        match system {
            VideoSystem::Off => {}
            VideoSystem::Genesis | VideoSystem::SegaCd => {
                // The sprite table at VDP $F000 (register 5 = $78), 2x2 cells each, linked.
                for i in 0..sprites {
                    let link = if i + 1 < sprites { i as u16 + 1 } else { 0 };
                    let at = 0xF000 / 2 + 4 * i;
                    put_word(vram, at, 128 + 16 * i as u16);
                    put_word(vram, at + 1, 0x0500 | link);
                    put_word(vram, at + 2, i as u16);
                    put_word(vram, at + 3, 128 + 16 * i as u16);
                }
                let reg = self.area(GTH_MEMORY_GENESIS_REG);
                reg.fill(0);
                // Register 0 bit 4 (H interrupt) on odd frames; register 11 cycles the hscroll
                // mode; register 12 is H32 every third frame, else H40; register 18 sets a
                // window on even frames.
                reg[..19].copy_from_slice(&[
                    0x04 | if odd { 0x10 } else { 0 },
                    0x74,
                    0x30,
                    0x2C,
                    0x07,
                    0x78,
                    0,
                    0,
                    0,
                    0,
                    0xFF,
                    (frame % 4) as u8,
                    if frame.is_multiple_of(3) { 0 } else { 0x81 },
                    0x3F,
                    0,
                    0x02,
                    0x01,
                    0,
                    if odd { 0 } else { 0x05 },
                ]);
                let cram = self.area(GTH_MEMORY_GENESIS_CRAM);
                for i in 0..64 {
                    put_word(cram, i, (i as u16 * 7).wrapping_add(n) & 0x1FF);
                }
                // All 16 bits, as the core stores them.
                let vsram = self.area(GTH_MEMORY_GENESIS_VSRAM);
                for i in 0..40 {
                    put_word(vsram, i, (i as u16).wrapping_mul(0x1234).wrapping_add(n));
                }
            }
            VideoSystem::Pce | VideoSystem::PceCd => {
                let sat = self.area(GTH_MEMORY_PCE_SAT);
                sat.fill(0);
                // 16x16 sprites: Y, X, pattern, attributes.
                for i in 0..sprites {
                    put_word(sat, 4 * i, 64 + 16 * i as u16);
                    put_word(sat, 4 * i + 1, 32 + 16 * i as u16);
                    put_word(sat, 4 * i + 2, 2 * i as u16);
                }
                let palette = self.area(GTH_MEMORY_PCE_PALETTE);
                for i in 0..512 {
                    put_word(palette, i, (i as u16 * 5).wrapping_add(n) & 0x1FF);
                }
                let registers = self.area(GTH_MEMORY_PCE_REGISTERS);
                registers.fill(0);
                // CR: background, sprites and the vertical blank interrupt, with the RCR
                // interrupt (bit 2) on odd frames. VSR $0F02 and VDR $EF: 240 lines from
                // VDC line 17; HDR $1F: 256 pixels.
                let vdc: [(usize, u16); 13] = [
                    (0x05, 0x00C8 | if odd { 0x0004 } else { 0 }),
                    (0x06, 0x0080),
                    (0x07, n & 0x3FF),
                    (0x08, n.wrapping_mul(2) & 0x1FF),
                    (0x09, 0x0010),
                    (0x0A, 0x0202),
                    (0x0B, 0x031F),
                    (0x0C, 0x0F02),
                    (0x0D, 0x00EF),
                    (0x0E, 0x0004),
                    (0x0F, 0x0010),
                    (0x12, 0x0000),
                    (0x13, 0x7F00),
                ];
                for (register, value) in vdc {
                    put_word(registers, register, value);
                }
                registers[0x28] = 0x05;
                registers[0x29] = 0x20;
                registers[0x2A] = 0x00;
            }
        }
        if system == VideoSystem::SegaCd {
            self.fill_sega_cd(frame);
        }
        if self.log != LineLog::Off {
            let log = self.line_log();
            self.area(GTH_MEMORY_LINE_LOG).copy_from_slice(&log);
        }
    }

    /// The Mega-CD's areas for frame number `frame`. Both word RAM buffers are filled, with
    /// different words, though only the current mode's means anything: the other is stale, as
    /// the real core's is.
    fn fill_sega_cd(&mut self, frame: u64) {
        let n = frame as u16;
        let one_megabit = !frame.is_multiple_of(2);
        let word_ram = self.area(GTH_MEMORY_SCD_WORD_RAM_2M);
        for w in 0..WORD_RAM_SIZE / 2 {
            let high = (w >> 16) as u16 * 0x5A5A;
            put_word(word_ram, w, (w as u16 ^ high).wrapping_add(n));
        }
        // Bank 0's 65536 words, then bank 1's.
        let word_ram = self.area(GTH_MEMORY_SCD_WORD_RAM_1M);
        for w in 0..WORD_RAM_SIZE / 2 {
            let bank = (w >> 16) as u16 * 0xA5A5;
            put_word(word_ram, w, (!(w as u16) ^ bank).wrapping_add(n));
        }
        // Every register differs from the others. Word 1 ($FF8002) has the mode (bit 2: 1M) on
        // odd frames and a priority mode (bits 3-4). Word $2C ($FF8058) has GRON (bit 15) every
        // 4th frame.
        let regs = self.area(GTH_MEMORY_SCD_REGS);
        for i in 0..256 {
            put_word(regs, i, (i as u16 * 0x0101) ^ 0x5A00);
        }
        let mode = if one_megabit { 1 << 2 } else { 0 };
        let priority = (frame % 3) as u16;
        put_word(regs, 0x01, 0x2A00 | priority << 3 | mode);
        let gron = u16::from(frame.is_multiple_of(4));
        put_word(regs, 0x2C, gron << 15 | 3);
        // `gfx_context_save`'s fields, in its order and sizes (docs/libretro.md).
        let gfx = self.area(GTH_MEMORY_SCD_GFX_STATE);
        put_u32(gfx, 0, 0x0012_3400 + u32::from(n)); // cycles
        put_u32(gfx, 1, 0x00A1_B2C3); // cyclesPerLine
        put_u32(gfx, 2, 0x007F_FFFE); // dotMask
        gfx[12] = 0x0C; // stampShift
        gfx[13] = 0x07; // mapShift
        put_word(gfx, 7, 0x1D2E); // bufferOffset
        put_u32(gfx, 4, 0x0002_4680); // bufferStart
        put_u32(gfx, 5, 0x0001_5678); // tracePtr
        put_u32(gfx, 6, 0x0003_8000); // mapPtr
    }
}

impl Game {
    fn new(seed: u32, options: Options) -> Self {
        let mut game = Game {
            frame: 0,
            x: 0,
            y: 0,
            rng: seed,
            ram: Box::new([0; RAM_SIZE]),
            step: options.step,
            dupe: options.dupe,
            lag: options.lag,
            skips: options.skips,
            silent: 0,
            muted: false,
            told_silent: false,
            previous: 0,
            sprites_on: options.sprites != SpriteList::Off,
            expose_drawn: options.sprites == SpriteList::Drawn,
            sprites: Box::new([0; SPRITES_SIZE]),
            drawn: Box::new([0; SPRITES_SIZE]),
            owner: vec![OWNER_BACKDROP; WIDTH * HEIGHT].into_boxed_slice(),
            owner_on: false,
            frames_drawn: 0,
            sound: options.sound,
            video: Video::new(options.video, options.line_log),
            pixels: vec![0; WIDTH * HEIGHT],
        };
        game.reset();
        game
    }

    /// Fills the sprite list from the current state: a 4x4 marker at the square's centre and
    /// one at (4 + 6 * i, 10) for each of the first 8 lives.
    fn buffer_sprites(&mut self) {
        let lives = usize::from(self.ram[LIVES]).min(MAX_SPRITES - 1);
        let centre = (SQUARE - MARKER) as i32 / 2;
        let markers = std::iter::once((self.x + centre, self.y + centre))
            .chain((0..lives).map(|i| (4 + 6 * i as i32, STRIP as i32 + 2)));
        self.sprites.fill(0);
        let mut count = 0;
        for (entry, (x, y)) in self.sprites[1..]
            .as_chunks_mut::<SPRITE_SIZE>()
            .0
            .iter_mut()
            .zip(markers)
        {
            entry[0..2].copy_from_slice(&(x as i16).to_le_bytes());
            entry[2..4].copy_from_slice(&(y as i16).to_le_bytes());
            entry[4] = MARKER as u8;
            entry[5] = MARKER as u8;
            count += 1;
        }
        self.sprites[0] = count;
    }

    /// A soft reset, like a console's reset button: the frame number and the square start
    /// over, but the RAM (score) and the PRNG keep their values.
    fn reset(&mut self) {
        self.frame = 0;
        self.x = ((WIDTH - SQUARE) / 2) as i32;
        self.y = ((HEIGHT - SQUARE) / 2) as i32;
        self.buffer_sprites();
        self.fill_video();
    }

    fn fill_video(&mut self) {
        if let Some(video) = &mut self.video {
            video.fill(self.frame);
        }
    }

    fn update(&mut self, buttons: u16) {
        let held = |id: c_uint| i32::from((buttons >> id) & 1 == 1);
        self.frame = self.frame.wrapping_add(1);
        let dx = held(RETRO_DEVICE_ID_JOYPAD_RIGHT) - held(RETRO_DEVICE_ID_JOYPAD_LEFT);
        let dy = held(RETRO_DEVICE_ID_JOYPAD_DOWN) - held(RETRO_DEVICE_ID_JOYPAD_UP);
        self.x = (self.x + dx * self.step).clamp(0, (WIDTH - SQUARE) as i32);
        self.y = (self.y + dy * self.step).clamp(0, (HEIGHT - SQUARE) as i32);
        if held(RETRO_DEVICE_ID_JOYPAD_A) == 1 {
            bcd_increment(&mut self.ram[SCORE..SCORE + 4]);
        }
        let lives = &mut self.ram[LIVES];
        if held(RETRO_DEVICE_ID_JOYPAD_SELECT) == 1 {
            *lives = lives.wrapping_add(1);
        }
        if held(RETRO_DEVICE_ID_JOYPAD_L) == 1 {
            *lives = lives.saturating_sub(1);
        }
        if self.rng != 0 {
            self.rng ^= self.rng << 13;
            self.rng ^= self.rng >> 17;
            self.rng ^= self.rng << 5;
            self.ram[RNG_OUT..RNG_OUT + 4].copy_from_slice(&self.rng.to_le_bytes());
        }
    }

    /// Background: green is the frame number's low byte (plus 16 per frame not drawn, with
    /// `skips`), blue the PRNG's, and with the lag
    /// option red is `previous` (below 0x80, so never a button cell's 0xFF).
    fn render(&mut self, buttons: u16) {
        self.frames_drawn += 1;
        let red = if self.lag {
            u32::from(self.previous)
        } else {
            0
        };
        let green = (self.frame as u8).wrapping_add(self.ram[UNDRAWN].wrapping_mul(16));
        let background = red << 16 | u32::from(green) << 8 | u32::from(self.rng as u8);
        self.pixels.fill(background);
        self.owner.fill(OWNER_BACKDROP);
        let cell = WIDTH / 16;
        for id in (0..16).filter(|id| (buttons >> id) & 1 == 1) {
            for row in 0..STRIP {
                let start = row * WIDTH + id * cell;
                self.pixels[start..start + cell].fill(button_colour(id));
                self.owner[start..start + cell].fill(OWNER_BUTTONS);
            }
        }
        let (x, y) = (self.x as usize, self.y as usize);
        for row in y..y + SQUARE {
            self.pixels[row * WIDTH + x..row * WIDTH + x + SQUARE].fill(SQUARE_COLOUR);
            self.owner[row * WIDTH + x..row * WIDTH + x + SQUARE].fill(OWNER_SQUARE);
        }
        if self.sprites_on {
            // The list buffered after the previous frame, on top of everything, in list
            // order: a later marker covers an earlier one where they overlap.
            let count = usize::from(self.sprites[0]);
            for (index, entry) in self.sprites[1..]
                .as_chunks::<SPRITE_SIZE>()
                .0
                .iter()
                .take(count)
                .enumerate()
            {
                let x = i16::from_le_bytes([entry[0], entry[1]]) as usize;
                let y = i16::from_le_bytes([entry[2], entry[3]]) as usize;
                let (w, h) = (usize::from(entry[4]), usize::from(entry[5]));
                for row in y..y + h {
                    self.pixels[row * WIDTH + x..row * WIDTH + x + w].fill(MARKER_COLOUR);
                    self.owner[row * WIDTH + x..row * WIDTH + x + w].fill(1 + index as u16);
                }
            }
            *self.drawn = *self.sprites;
        }
    }

    fn save(&self) -> Vec<u8> {
        let mut state = Vec::with_capacity(STATE_SIZE);
        state.extend_from_slice(&self.frame.to_le_bytes());
        state.extend_from_slice(&self.x.to_le_bytes());
        state.extend_from_slice(&self.y.to_le_bytes());
        state.extend_from_slice(&self.rng.to_le_bytes());
        state.extend_from_slice(&self.ram[..]);
        state[STATE_SIZE - RAM_SIZE + SILENT] = self.silent;
        state
    }

    /// `None`, changing nothing, if `state` is short or has the square off screen.
    fn restore(&mut self, state: &[u8]) -> Option<()> {
        let (frame, state) = state.split_first_chunk()?;
        let (x, state) = state.split_first_chunk()?;
        let (y, state) = state.split_first_chunk()?;
        let (rng, state) = state.split_first_chunk()?;
        let (ram, _) = state.split_first_chunk()?;
        let x = i32::from_le_bytes(*x);
        let y = i32::from_le_bytes(*y);
        if !(0..=(WIDTH - SQUARE) as i32).contains(&x)
            || !(0..=(HEIGHT - SQUARE) as i32).contains(&y)
        {
            return None;
        }
        self.frame = u64::from_le_bytes(*frame);
        (self.x, self.y) = (x, y);
        self.rng = u32::from_le_bytes(*rng);
        *self.ram = *ram;
        self.silent = std::mem::take(&mut self.ram[SILENT]);
        self.buffer_sprites();
        self.fill_video();
        Some(())
    }
}

/// Adds 1 to big-endian packed BCD, wrapping from all nines to zero.
fn bcd_increment(digits: &mut [u8]) {
    for byte in digits.iter_mut().rev() {
        let (high, low) = (*byte >> 4, *byte & 0xF);
        if low < 9 {
            *byte = high << 4 | (low + 1);
            return;
        }
        if high < 9 {
            *byte = (high + 1) << 4;
            return;
        }
        *byte = 0;
    }
}

/// A disc, as a CD core reads one: the files its cue sheet's `FILE` lines name (quoted or
/// not), beside it, read in order and joined. `None` if the sheet or a track can't be read
/// or it names none. Its own parser, not gth-config's: the test core stands in for a CD
/// core, which reads the sheet independently of the harness.
fn read_disc(cue: &std::path::Path) -> Option<Vec<u8>> {
    let sheet = std::fs::read_to_string(cue).ok()?;
    let dir = cue.parent()?;
    let mut tracks = Vec::new();
    let mut any = false;
    for line in sheet.lines() {
        let Some((keyword, rest)) = line.trim().split_once(char::is_whitespace) else {
            continue;
        };
        if !keyword.eq_ignore_ascii_case("FILE") {
            continue;
        }
        let rest = rest.trim_start();
        let name = match rest.strip_prefix('"') {
            Some(quoted) => quoted.split_once('"')?.0,
            None => rest.split_whitespace().next()?,
        };
        tracks.extend(std::fs::read(dir.join(name)).ok()?);
        any = true;
    }
    any.then_some(tracks)
}

/// FNV-1a of the content, never 0 (0 turns the PRNG off).
fn seed_from(content: &[u8]) -> u32 {
    let hash = content.iter().fold(0x811C_9DC5_u32, |hash, &byte| {
        (hash ^ u32::from(byte)).wrapping_mul(0x0100_0193)
    });
    hash.max(1)
}

/// Calls the host's environment callback; `false` if there is none or it declines `cmd`.
///
/// # Safety
/// `data` points to what the header documents for `cmd`, valid for the call.
unsafe fn environment<T>(cmd: c_uint, data: *mut T) -> bool {
    let Some(callback) = lock(&CALLBACKS).environment else {
        return false;
    };
    // SAFETY: the host gave us this callback for exactly this use, and the caller guarantees
    // `data` matches `cmd`.
    unsafe { callback(cmd, data.cast()) }
}

/// `gth_testcore_log`'s lines: a message of each level, with arguments to format. `false` if
/// the host declines the log interface.
fn log_each_level() -> bool {
    let mut callback = retro_log_callback { log: None };
    // SAFETY: GET_LOG_INTERFACE takes a `retro_log_callback *`; `callback` outlives the call.
    let answered = unsafe { environment(RETRO_ENVIRONMENT_GET_LOG_INTERFACE, &mut callback) };
    let (true, Some(log)) = (answered, callback.log) else {
        return false;
    };
    for (level, name) in [
        (RETRO_LOG_DEBUG, c"debug"),
        (RETRO_LOG_INFO, c"info"),
        (RETRO_LOG_WARN, c"warning"),
        (RETRO_LOG_ERROR, c"error"),
    ] {
        let format = c"gth-testcore %s, level %d of %.1f\n";
        // SAFETY: a printf-style callback, whose arguments match the format: a C string, an
        // int and a double.
        unsafe { log(level, format.as_ptr(), name.as_ptr(), level, 3.0f64) };
    }
    true
}

/// The core options' values.
#[derive(Clone, Copy)]
struct Options {
    step: i32,
    dupe: bool,
    lag: bool,
    skips: bool,
    sprites: SpriteList,
    video: VideoSystem,
    line_log: LineLog,
    sound: bool,
}

/// `gth_testcore_sprites`: no sprite list, or which list the area interface exposes.
#[derive(Clone, Copy, PartialEq, Eq)]
enum SpriteList {
    Off,
    /// `on`: the list the next frame draws ([`SPRITES_AREA`]).
    Buffered,
    /// `after`: the list the last drawn frame drew ([`DRAWN_AREA`]).
    Drawn,
}

/// An option's value, or `None` if the host doesn't have it.
fn read_option(key: &CStr) -> Option<&'static [u8]> {
    let mut variable = retro_variable {
        key: key.as_ptr(),
        value: std::ptr::null(),
    };
    // SAFETY: GET_VARIABLE takes a `retro_variable *`; `variable` outlives the call.
    if !unsafe { environment(RETRO_ENVIRONMENT_GET_VARIABLE, &mut variable) }
        || variable.value.is_null()
    {
        return None;
    }
    // SAFETY: the host set `value` to a NUL-terminated string it keeps alive at least until
    // the next environment call, and the value is only compared before then.
    Some(unsafe { CStr::from_ptr(variable.value) }.to_bytes())
}

/// The options, with the defaults (step 2, the others off) for any the host
/// doesn't have. Dupe is also off if the host can't repeat frames (`GET_CAN_DUPE`).
fn read_options() -> Options {
    let step = match read_option(STEP_KEY) {
        Some(b"1") => 1,
        Some(b"4") => 4,
        _ => 2,
    };
    let mut can_dupe = false;
    // SAFETY: GET_CAN_DUPE takes a `bool *`; `can_dupe` outlives the call.
    let can_dupe =
        unsafe { environment(RETRO_ENVIRONMENT_GET_CAN_DUPE, &mut can_dupe) } && can_dupe;
    let dupe = can_dupe && read_option(DUPE_KEY) == Some(b"on");
    let lag = read_option(LAG_KEY) == Some(b"on");
    let skips = read_option(SKIPS_KEY) == Some(b"on");
    let sprites = match read_option(SPRITES_KEY) {
        Some(b"on") => SpriteList::Buffered,
        Some(b"after") => SpriteList::Drawn,
        _ => SpriteList::Off,
    };
    let line_log = match read_option(LINE_LOG_KEY) {
        Some(b"still") => LineLog::Still,
        Some(b"split") => LineLog::Split,
        _ => LineLog::Off,
    };
    let video = match read_option(VIDEO_KEY) {
        Some(b"genesis") => VideoSystem::Genesis,
        Some(b"segacd") => VideoSystem::SegaCd,
        Some(b"pce") => VideoSystem::Pce,
        Some(b"pcecd") => VideoSystem::PceCd,
        _ => VideoSystem::Off,
    };
    Options {
        step,
        dupe,
        lag,
        skips,
        sprites,
        video,
        line_log,
        sound: read_option(SOUND_KEY) == Some(b"on"),
    }
}

// Entry points, in header order. Signatures are checked against gth-libretro-sys at the end.

/// # Safety
/// `callback` is null or callable until the core is unloaded.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn retro_set_environment(callback: retro_environment_t) {
    lock(&CALLBACKS).environment = callback;
    let mut no_game = true;
    // SAFETY: SET_SUPPORT_NO_GAME takes a `const bool *`; `no_game` outlives the call.
    unsafe { environment(RETRO_ENVIRONMENT_SET_SUPPORT_NO_GAME, &mut no_game) };
    let mut variables = [
        retro_variable {
            key: STEP_KEY.as_ptr(),
            value: c"Square step in pixels; 2|1|4".as_ptr(),
        },
        retro_variable {
            key: DUPE_KEY.as_ptr(),
            value: c"Repeat the frame while no button is held; off|on".as_ptr(),
        },
        retro_variable {
            key: LAG_KEY.as_ptr(),
            value: c"Draw red from the previous frame, which states don't hold; off|on".as_ptr(),
        },
        retro_variable {
            key: SKIPS_KEY.as_ptr(),
            value: c"Keep other state for frames the host won't show or play; off|on".as_ptr(),
        },
        retro_variable {
            key: SPRITES_KEY.as_ptr(),
            value: c"Draw a buffered sprite list and expose it as a named area: the list the next \
                     frame draws (on) or the one the last frame drew (after); off|on|after"
                .as_ptr(),
        },
        retro_variable {
            key: VIDEO_KEY.as_ptr(),
            value: c"Fake video memory under a fork's memory ids; off|genesis|pce|segacd|pcecd"
                .as_ptr(),
        },
        retro_variable {
            key: LINE_LOG_KEY.as_ptr(),
            value: c"With fake video memory, a line log of a frame that changes nothing while it \
                     is drawn (still) or changes on one line (split); off|still|split"
                .as_ptr(),
        },
        retro_variable {
            key: INITIAL_SCANLINE_KEY.as_ptr(),
            value: c"PCE Fast's initial scanline, for gth dump; 3|0".as_ptr(),
        },
        retro_variable {
            key: LOG_KEY.as_ptr(),
            value: c"Log one line of each level at load; off|on".as_ptr(),
        },
        retro_variable {
            key: SOUND_KEY.as_ptr(),
            value: c"Make sound that numbers its samples instead of silence; off|on".as_ptr(),
        },
        retro_variable {
            key: std::ptr::null(),
            value: std::ptr::null(),
        },
    ];
    // SAFETY: SET_VARIABLES takes a `{NULL, NULL}`-terminated `retro_variable` array, which
    // the host copies; the strings are 'static.
    unsafe { environment(RETRO_ENVIRONMENT_SET_VARIABLES, variables.as_mut_ptr()) };
}

#[unsafe(no_mangle)]
pub extern "C" fn retro_set_video_refresh(callback: retro_video_refresh_t) {
    lock(&CALLBACKS).video = callback;
}

#[unsafe(no_mangle)]
pub extern "C" fn retro_set_audio_sample(_callback: retro_audio_sample_t) {}

#[unsafe(no_mangle)]
pub extern "C" fn retro_set_audio_sample_batch(callback: retro_audio_sample_batch_t) {
    lock(&CALLBACKS).audio_batch = callback;
}

#[unsafe(no_mangle)]
pub extern "C" fn retro_set_input_poll(callback: retro_input_poll_t) {
    lock(&CALLBACKS).input_poll = callback;
}

#[unsafe(no_mangle)]
pub extern "C" fn retro_set_input_state(callback: retro_input_state_t) {
    lock(&CALLBACKS).input_state = callback;
}

#[unsafe(no_mangle)]
pub extern "C" fn retro_init() {}

#[unsafe(no_mangle)]
pub extern "C" fn retro_deinit() {
    *lock(&GAME) = None;
    // The library may stay loaded for a later session, which must not reach this host.
    *lock(&CALLBACKS) = NO_CALLBACKS;
}

#[unsafe(no_mangle)]
pub extern "C" fn retro_api_version() -> c_uint {
    RETRO_API_VERSION
}

/// # Safety
/// `info` is valid for writes.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn retro_get_system_info(info: *mut retro_system_info) {
    // SAFETY: the caller passes a writable `retro_system_info`; the strings are 'static.
    unsafe {
        info.write(retro_system_info {
            library_name: c"gth-testcore".as_ptr(),
            library_version: VERSION.as_ptr(),
            valid_extensions: c"gthc|cue".as_ptr(),
            need_fullpath: false,
            block_extract: false,
        });
    }
}

/// # Safety
/// `info` is valid for writes.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn retro_get_system_av_info(info: *mut retro_system_av_info) {
    let geometry = retro_game_geometry {
        base_width: WIDTH as c_uint,
        base_height: HEIGHT as c_uint,
        max_width: WIDTH as c_uint,
        max_height: HEIGHT as c_uint,
        aspect_ratio: 4.0 / 3.0,
    };
    let timing = retro_system_timing {
        fps: FPS as f64,
        sample_rate: SAMPLE_RATE as f64,
    };
    // SAFETY: the caller passes a writable `retro_system_av_info`.
    unsafe { info.write(retro_system_av_info { geometry, timing }) };
}

#[unsafe(no_mangle)]
pub extern "C" fn retro_set_controller_port_device(_port: c_uint, _device: c_uint) {}

#[unsafe(no_mangle)]
pub extern "C" fn retro_reset() {
    if let Some(game) = lock(&GAME).as_mut() {
        game.reset();
    }
}

#[unsafe(no_mangle)]
pub extern "C" fn retro_run() {
    let callbacks = *lock(&CALLBACKS);
    if let Some(poll) = callbacks.input_poll {
        // SAFETY: a host callback with no arguments.
        unsafe { poll() };
    }
    let mut buttons = 0u16;
    if let Some(state) = callbacks.input_state {
        for id in 0..16 {
            // SAFETY: a host callback taking plain integers.
            if unsafe { state(0, RETRO_DEVICE_JOYPAD, 0, id) } != 0 {
                buttons |= 1 << id;
            }
        }
    }
    let mut options_changed = false;
    // SAFETY: GET_VARIABLE_UPDATE takes a `bool *`; `options_changed` outlives the call.
    let options =
        (unsafe { environment(RETRO_ENVIRONMENT_GET_VARIABLE_UPDATE, &mut options_changed) }
            && options_changed)
            .then(read_options);

    // What the host will use of this frame; unanswered, all of it.
    let mut enable = RETRO_AV_ENABLE_VIDEO | RETRO_AV_ENABLE_AUDIO;
    let mut can_dupe = false;
    // SAFETY: GET_AUDIO_VIDEO_ENABLE takes an `int *` and GET_CAN_DUPE a `bool *`; both outlive
    // the calls.
    let answered = unsafe {
        environment(RETRO_ENVIRONMENT_GET_CAN_DUPE, &mut can_dupe);
        environment(RETRO_ENVIRONMENT_GET_AUDIO_VIDEO_ENABLE, &mut enable)
    };
    let unseen = can_dupe && enable & RETRO_AV_ENABLE_VIDEO == 0;

    let (pixels, sound) = {
        let mut guard = lock(&GAME);
        let Some(game) = guard.as_mut() else { return };
        if let Some(options) = options {
            (game.step, game.dupe, game.lag) = (options.step, options.dupe, options.lag);
            game.skips = options.skips;
        }
        game.update(buttons);
        if game.skips {
            let undrawn = &mut game.ram[UNDRAWN];
            *undrawn = undrawn.wrapping_add(unseen.into());
            let unheard = enable & RETRO_AV_ENABLE_AUDIO == 0;
            if answered && game.told_silent != unheard {
                game.muted = unheard;
            }
            game.told_silent = unheard;
            game.silent = game.silent.wrapping_add(game.muted.into());
        }
        let pixels = if unseen || game.dupe && buttons == 0 {
            std::ptr::null()
        } else {
            game.render(buttons);
            game.pixels.as_ptr()
        };
        game.previous = (game.frame & 0x7F) as u8;
        game.buffer_sprites();
        game.fill_video();
        (pixels, game.sound.then(|| frame_sound(game.frame)))
    };
    if let Some(video) = callbacks.video {
        // SAFETY: `pixels` is null (repeat the frame, which the host allowed) or WIDTH *
        // HEIGHT XRGB8888 pixels, rows WIDTH * 4 bytes apart. The buffer is only freed when
        // GAME is replaced or cleared (`retro_load_game`, `retro_unload_game`,
        // `retro_deinit`), none of which a host may call from inside its video callback.
        unsafe { video(pixels.cast(), WIDTH as c_uint, HEIGHT as c_uint, WIDTH * 4) };
    }
    if let Some(audio) = callbacks.audio_batch
        && enable & RETRO_AV_ENABLE_AUDIO != 0
    {
        let samples = sound.as_deref().unwrap_or(&SILENCE);
        // SAFETY: `samples` holds FRAME_SAMPLES interleaved stereo frames and outlives the call.
        unsafe { audio(samples.as_ptr(), FRAME_SAMPLES) };
    }
}

/// Whether the host answers `GET_AUDIO_VIDEO_ENABLE` now. It mustn't while a state is saved or
/// loaded: some cores pick the state's format by the answer, so this one refuses the state.
fn answers_av_enable() -> bool {
    let mut enable = 0;
    // SAFETY: GET_AUDIO_VIDEO_ENABLE takes an `int *`; `enable` outlives the call.
    unsafe { environment(RETRO_ENVIRONMENT_GET_AUDIO_VIDEO_ENABLE, &mut enable) }
}

#[unsafe(no_mangle)]
pub extern "C" fn retro_serialize_size() -> usize {
    STATE_SIZE
}

/// # Safety
/// `data` is valid for writes of `len` bytes.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn retro_serialize(data: *mut c_void, len: usize) -> bool {
    if answers_av_enable() {
        return false;
    }
    let guard = lock(&GAME);
    let Some(game) = guard.as_ref() else {
        return false;
    };
    if len < STATE_SIZE {
        return false;
    }
    // SAFETY: the caller guarantees `len >= STATE_SIZE` writable bytes at `data`.
    let out = unsafe { std::slice::from_raw_parts_mut(data.cast::<u8>(), STATE_SIZE) };
    out.copy_from_slice(&game.save());
    true
}

/// # Safety
/// `data` is valid for reads of `len` bytes.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn retro_unserialize(data: *const c_void, len: usize) -> bool {
    if answers_av_enable() {
        return false;
    }
    let mut guard = lock(&GAME);
    let Some(game) = guard.as_mut() else {
        return false;
    };
    if len < STATE_SIZE {
        return false;
    }
    // SAFETY: the caller guarantees `len >= STATE_SIZE` readable bytes at `data`.
    let state = unsafe { std::slice::from_raw_parts(data.cast::<u8>(), STATE_SIZE) };
    game.restore(state).is_some()
}

#[unsafe(no_mangle)]
pub extern "C" fn retro_cheat_reset() {}

#[unsafe(no_mangle)]
pub extern "C" fn retro_cheat_set(_index: c_uint, _enabled: bool, _code: *const c_char) {}

/// # Safety
/// `game` is null or points to a valid `retro_game_info` whose `data` holds `size` bytes.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn retro_load_game(game: *const retro_game_info) -> bool {
    if read_option(LOG_KEY) == Some(b"on") && !log_each_level() {
        return false;
    }
    let mut format = RETRO_PIXEL_FORMAT_XRGB8888;
    // SAFETY: SET_PIXEL_FORMAT takes a `const retro_pixel_format *`; `format` outlives it.
    if !unsafe { environment(RETRO_ENVIRONMENT_SET_PIXEL_FORMAT, &mut format) } {
        return false;
    }
    // SAFETY: the caller guarantees `game` is null or valid.
    let content = match unsafe { game.as_ref() } {
        Some(info) if !info.data.is_null() && info.size > 0 => {
            // SAFETY: the caller guarantees `data` holds `size` bytes for this call.
            unsafe { std::slice::from_raw_parts(info.data.cast::<u8>(), info.size) }
        }
        _ => &[],
    };
    // SAFETY: the caller guarantees `game` is null or valid.
    let path = unsafe { game.as_ref() }
        .filter(|info| !info.path.is_null())
        // SAFETY: a non-null `path` is a C string, valid for this call.
        .map(|info| unsafe { CStr::from_ptr(info.path) });
    let disc;
    let content = match path.and_then(|path| path.to_str().ok()) {
        Some(path) if path.to_ascii_lowercase().ends_with(".cue") => {
            let Some(tracks) = read_disc(std::path::Path::new(path)) else {
                return false;
            };
            disc = tracks;
            &disc[..]
        }
        _ => content,
    };
    let seed = if content.is_empty() {
        0
    } else {
        seed_from(content)
    };

    let options = read_options();
    let mut new_game = Game::new(seed, options);
    let ram = new_game.ram.as_mut_ptr();
    *lock(&GAME) = Some(new_game);
    if options.sprites != SpriteList::Off {
        let mut interface = gth_area_interface {
            version: GTH_AREA_INTERFACE_VERSION,
            get_area: Some(get_area),
        };
        // SAFETY: the command takes a `const gth_area_interface *`, which the host copies.
        unsafe { environment(GTH_ENVIRONMENT_SET_AREA_INTERFACE, &mut interface) };
    }
    let mut controls = gth_control_interface {
        version: GTH_CONTROL_INTERFACE_VERSION,
        get_control: Some(get_control),
        set_control: Some(set_control),
    };
    // SAFETY: the command takes a `const gth_control_interface *`, which the host copies.
    unsafe { environment(GTH_ENVIRONMENT_SET_CONTROL_INTERFACE, &mut controls) };
    let descriptor = retro_memory_descriptor {
        flags: RETRO_MEMDESC_SYSTEM_RAM,
        ptr: ram.cast(),
        offset: 0,
        start: 0,
        select: 0,
        disconnect: 0,
        len: RAM_SIZE,
        addrspace: std::ptr::null(),
    };
    let cd_ram = retro_memory_descriptor {
        flags: RETRO_MEMDESC_CONST,
        ptr: CD_RAM.as_ptr().cast_mut().cast(),
        start: CD_RAM_START,
        len: CD_RAM.len(),
        ..descriptor
    };
    let mut descriptors = [descriptor, cd_ram];
    let mut map = retro_memory_map {
        descriptors: descriptors.as_mut_ptr(),
        num_descriptors: if options.video == VideoSystem::PceCd {
            2
        } else {
            1
        },
    };
    // SAFETY: SET_MEMORY_MAPS takes a `const retro_memory_map *`; the host copies the map, and
    // the RAM it points to lives until `retro_unload_game` (`CD_RAM`, which is marked
    // read-only, is 'static).
    unsafe { environment(RETRO_ENVIRONMENT_SET_MEMORY_MAPS, &mut map) };
    true
}

/// The harness's named-area lookup: [`SPRITES_AREA`] (or [`DRAWN_AREA`], with
/// `gth_testcore_sprites = "after"`) and [`OWNER_AREA`], while a game is loaded.
///
/// # Safety
/// `name` is a C string and `data`, `size` are writable, as gth-libretro-sys documents.
unsafe extern "C" fn get_area(
    name: *const c_char,
    data: *mut *const c_void,
    size: *mut usize,
) -> bool {
    if name.is_null() || data.is_null() || size.is_null() {
        return false;
    }
    // SAFETY: the caller passes a C string.
    let name = unsafe { CStr::from_ptr(name) };
    let guard = lock(&GAME);
    let Some(game) = guard.as_ref() else {
        return false;
    };
    let (ptr, len): (*const c_void, usize) = if name == SPRITES_AREA && !game.expose_drawn {
        (game.sprites.as_ptr().cast(), SPRITES_SIZE)
    } else if name == DRAWN_AREA && game.expose_drawn {
        (game.drawn.as_ptr().cast(), SPRITES_SIZE)
    } else if name == OWNER_AREA && game.owner_on {
        (game.owner.as_ptr().cast(), size_of_val(&*game.owner))
    } else {
        return false;
    };
    // SAFETY: the caller's out-pointers. The list and the plane are boxed, so they stay put
    // until the game is unloaded.
    unsafe {
        data.write(ptr);
        size.write(len);
    }
    true
}

/// The harness's controls, while a game is loaded: [`OWNER_CONTROL`], with the sprite list on, and
/// [`DRAWN_CONTROL`].
///
/// # Safety
/// `name` is a C string and `value` is writable, as gth-libretro-sys documents.
unsafe extern "C" fn get_control(name: *const c_char, value: *mut i64) -> bool {
    if name.is_null() || value.is_null() {
        return false;
    }
    // SAFETY: the caller passes a C string.
    let name = unsafe { CStr::from_ptr(name) };
    let guard = lock(&GAME);
    let Some(game) = guard.as_ref() else {
        return false;
    };
    let current = if name == OWNER_CONTROL && game.sprites_on {
        i64::from(game.owner_on)
    } else if name == DRAWN_CONTROL {
        game.frames_drawn
    } else {
        return false;
    };
    // SAFETY: the caller's out-pointer.
    unsafe { value.write(current) };
    true
}

/// Sets [`OWNER_CONTROL`], the only control that isn't a counter.
///
/// # Safety
/// `name` is a C string.
unsafe extern "C" fn set_control(name: *const c_char, value: i64) -> bool {
    // SAFETY: the caller passes a C string.
    if name.is_null() || unsafe { CStr::from_ptr(name) } != OWNER_CONTROL {
        return false;
    }
    let mut guard = lock(&GAME);
    let Some(game) = guard.as_mut() else {
        return false;
    };
    if !game.sprites_on {
        return false;
    }
    let on = match value {
        0 => false,
        1 => true,
        _ => return false,
    };
    if on && !game.owner_on {
        game.owner.fill(OWNER_NOT_DRAWN);
    }
    game.owner_on = on;
    true
}

#[unsafe(no_mangle)]
pub extern "C" fn retro_load_game_special(
    _game_type: c_uint,
    _info: *const retro_game_info,
    _num_info: usize,
) -> bool {
    false
}

#[unsafe(no_mangle)]
pub extern "C" fn retro_unload_game() {
    *lock(&GAME) = None;
}

#[unsafe(no_mangle)]
pub extern "C" fn retro_get_region() -> c_uint {
    RETRO_REGION_NTSC
}

/// A loaded game's memory `id`: system RAM, or with `gth_testcore_video` the fake video
/// memory's areas.
fn memory(game: &mut Game, id: c_uint) -> Option<&mut [u8]> {
    if id == RETRO_MEMORY_SYSTEM_RAM {
        return Some(&mut game.ram[..]);
    }
    let video = game.video.as_mut()?;
    let (_, area) = video.areas.iter_mut().find(|(area_id, _)| *area_id == id)?;
    Some(area)
}

/// System RAM (`RETRO_MEMORY_SYSTEM_RAM`) and the fake video memory's areas while a game is
/// loaded, else null. Every area is boxed, so it stays put until `retro_unload_game`.
#[unsafe(no_mangle)]
pub extern "C" fn retro_get_memory_data(id: c_uint) -> *mut c_void {
    let mut guard = lock(&GAME);
    let area = guard.as_mut().and_then(|game| memory(game, id));
    area.map_or(std::ptr::null_mut(), |area| area.as_mut_ptr().cast())
}

#[unsafe(no_mangle)]
pub extern "C" fn retro_get_memory_size(id: c_uint) -> usize {
    let mut guard = lock(&GAME);
    let area = guard.as_mut().and_then(|game| memory(game, id));
    area.map_or(0, |area| area.len())
}

// The exports have the types the host will load them as.
const _: gth_get_area_t = Some(get_area);
const _: gth_get_control_t = Some(get_control);
const _: gth_set_control_t = Some(set_control);
const _: retro_set_environment_fn = retro_set_environment;
const _: retro_set_video_refresh_fn = retro_set_video_refresh;
const _: retro_set_audio_sample_fn = retro_set_audio_sample;
const _: retro_set_audio_sample_batch_fn = retro_set_audio_sample_batch;
const _: retro_set_input_poll_fn = retro_set_input_poll;
const _: retro_set_input_state_fn = retro_set_input_state;
const _: retro_init_fn = retro_init;
const _: retro_deinit_fn = retro_deinit;
const _: retro_api_version_fn = retro_api_version;
const _: retro_get_system_info_fn = retro_get_system_info;
const _: retro_get_system_av_info_fn = retro_get_system_av_info;
const _: retro_set_controller_port_device_fn = retro_set_controller_port_device;
const _: retro_reset_fn = retro_reset;
const _: retro_run_fn = retro_run;
const _: retro_serialize_size_fn = retro_serialize_size;
const _: retro_serialize_fn = retro_serialize;
const _: retro_unserialize_fn = retro_unserialize;
const _: retro_load_game_fn = retro_load_game;
const _: retro_unload_game_fn = retro_unload_game;
const _: retro_get_region_fn = retro_get_region;
const _: retro_get_memory_data_fn = retro_get_memory_data;
const _: retro_get_memory_size_fn = retro_get_memory_size;

#[cfg(test)]
mod tests;
