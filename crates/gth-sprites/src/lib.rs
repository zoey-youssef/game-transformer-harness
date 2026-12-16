//! Sprite-list labels (docs/recording-format.md, "Sprite labels"): each frame's hardware
//! sprite table, decoded from what the core gives (named state areas, docs/libretro.md,
//! "Named areas", or the core's memory) into one record per sprite. They are training
//! targets only, never a policy's input.
//!
//! [`SpriteStream::bind`] finds a board's sources once after the game is loaded and fails
//! with a reason when the core can't give them (a core without the area interface, a game on
//! another board, or a board whose decoder isn't written yet). Each board's module binds
//! itself, so a board can read named areas (the FBNeo fork's) or a core's memory
//! (`Core::memory`, the memory map) as its core offers; docs/sprite-boards/ has one doc per
//! board.
//!
//! Each board also says when its buffer holds a frame's list ([`ReadTiming`]): before the
//! frame runs, when the driver draws from a list it buffered earlier (Psikyo), or after, when
//! the buffer is the list the frame just drew (Cave's decoded list, every console's sprite
//! table). A caller labels frame `f` by calling [`SpriteStream::before_frame`] before it runs
//! and [`SpriteStream::after_frame`] after, which read only at the board's timing, so the
//! list then in hand is frame `f`'s, whatever the observation rate.
//!
//! A board whose core also keeps an owner plane (our FBNeo fork's Psikyo renderer, the test
//! core) gives sprite masks too: [`SpriteStream::bind_masks`] finds the plane, and
//! [`SpriteStream::read_mask`], after a frame, copies who drew each of its pixels
//! ([`MaskCodes`]).

mod cave68k;
mod genesis;
mod gp9001;
mod nes;
mod pce;
mod pgm;
mod psikyo;
mod testcore;
mod toaplan1;

use gth_config::SpriteHw;
use gth_core::Core;

/// Bytes per record in a shard's sprite chunks: [`Sprite::encode`]'s layout.
pub const RECORD_SIZE: usize = 18;

/// The record's fields in [`Sprite::encode`]'s order, each with its numpy array-interface
/// type (`<` little-endian, `|` a single byte): what a reader builds its record type from
/// (Python's `gtharness.shards.SPRITE_DTYPE`). Packed, so the sizes add up to
/// [`RECORD_SIZE`].
pub const RECORD_FIELDS: [(&str, &str); 10] = [
    ("x", "<i2"),
    ("y", "<i2"),
    ("width", "<u2"),
    ("height", "<u2"),
    ("code", "<u4"),
    ("palette", "<u2"),
    ("cols", "|u1"),
    ("rows", "|u1"),
    ("priority", "|u1"),
    ("flags", "|u1"),
];

/// [`Sprite::flags`]: the sprite is mirrored left to right.
pub const FLIP_X: u8 = 1 << 0;
/// [`Sprite::flags`]: the sprite is mirrored top to bottom.
pub const FLIP_Y: u8 = 1 << 1;
/// [`Sprite::flags`]: the box overlaps the screen. Boards keep sprites in their list that
/// are entirely off screen; their records stay, in list order, with this bit clear.
/// It says where the box is, not that anything shows: transparent tiles, or a sprite under a
/// higher tilemap, still count.
pub const VISIBLE: u8 = 1 << 2;
/// [`Sprite::flags`]: the board scaled the sprite, so `width`/`height` aren't `cols * 16` by
/// `rows * 16` (Psikyo's zoom).
pub const ZOOMED: u8 = 1 << 3;

/// One sprite as the frame draws it. Coordinates are the core's native screen pixels, before
/// any crop, rotation or resize ([`SpriteStream::screen`]).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub struct Sprite {
    /// The box's top-left corner; negative or past the screen when it hangs off an edge.
    pub x: i16,
    pub y: i16,
    /// The box's size in screen pixels, as drawn (after zoom).
    pub width: u16,
    pub height: u16,
    /// The board's tile code for the first tile (Psikyo: the 17-bit tile LUT index).
    pub code: u32,
    /// The board's palette number (Psikyo: 0-31).
    pub palette: u16,
    /// Tiles across and down (Psikyo: 1-8 each).
    pub cols: u8,
    pub rows: u8,
    /// The board's priority level (Psikyo: 0-3, FBNeo's layer order).
    pub priority: u8,
    /// [`FLIP_X`], [`FLIP_Y`], [`VISIBLE`], [`ZOOMED`].
    pub flags: u8,
}

impl Sprite {
    /// Appends the record: `x`, `y` (i16), `width`, `height` (u16), `code` (u32), `palette`
    /// (u16), `cols`, `rows`, `priority`, `flags` (u8), little-endian and packed.
    pub fn encode(&self, out: &mut Vec<u8>) {
        out.extend_from_slice(&self.x.to_le_bytes());
        out.extend_from_slice(&self.y.to_le_bytes());
        out.extend_from_slice(&self.width.to_le_bytes());
        out.extend_from_slice(&self.height.to_le_bytes());
        out.extend_from_slice(&self.code.to_le_bytes());
        out.extend_from_slice(&self.palette.to_le_bytes());
        out.extend_from_slice(&[self.cols, self.rows, self.priority, self.flags]);
    }

    /// Whether the box overlaps a `width` x `height` screen.
    fn overlaps(&self, [width, height]: [u32; 2]) -> bool {
        let (x, y) = (i64::from(self.x), i64::from(self.y));
        x < i64::from(width)
            && y < i64::from(height)
            && x + i64::from(self.width) > 0
            && y + i64::from(self.height) > 0
    }
}

/// What the codes of a board's owner plane mean ([`SpriteStream::read_mask`]): each native
/// pixel holds the code of what the frame drew last there, after priority.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct MaskCodes {
    /// Nothing but the background colour reached the pixel.
    pub backdrop: u16,
    /// A sprite's pixel holds `first_sprite + i` for the list's entry `i` (the list read
    /// before the frame, [`SpriteStream::read`]).
    pub first_sprite: u16,
    /// The board's other layers (Psikyo's tilemaps), by name.
    pub layers: Vec<(&'static str, u16)>,
}

impl MaskCodes {
    /// Whether `code` is one of these for a list of `sprites` entries.
    fn valid(&self, code: u16, sprites: usize) -> bool {
        code == self.backdrop
            || (code >= self.first_sprite && usize::from(code - self.first_sprite) < sprites)
            || self.layers.iter().any(|&(_, layer)| layer == code)
    }
}

/// A board's owner plane: its area's name and what its codes mean.
pub(crate) struct MaskArea {
    pub name: &'static str,
    pub codes: MaskCodes,
}

/// Why a game has no sprite stream, or a read failed.
#[derive(Debug, thiserror::Error)]
pub enum Error {
    /// The core can't give the board's sprite list.
    #[error("no {hw} sprite stream from core {core}: {reason}")]
    Unavailable {
        hw: &'static str,
        core: String,
        reason: String,
    },
    /// The board's areas hold something its decoder doesn't expect.
    #[error("{hw} sprite list in core {core} is corrupt: {reason}")]
    Corrupt {
        hw: &'static str,
        core: String,
        reason: String,
    },
}

pub type Result<T, E = Error> = std::result::Result<T, E>;

/// When a board's buffer holds a frame's sprite list (docs/recording-format.md, "Sprite
/// labels"). An after-frame read of frame `f` is the same read as a before-frame read of
/// frame `f + 1` (nothing runs between them), so a wrong timing labels every frame with its
/// neighbour's list.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ReadTiming {
    /// Between frames, the buffer holds the list the *next* frame draws: read it before frame
    /// `f` runs to label `f` (Psikyo, whose driver draws a list it buffered a vblank before).
    BeforeFrame,
    /// Between frames, the buffer holds the list the frame that just ran drew: read it after
    /// frame `f` runs to label `f`.
    AfterFrame,
}

/// A board's decoder, bound to a loaded core.
trait Board: Send {
    /// Appends the sprites of the frame [`Board::timing`] says (the next one, or the one that
    /// just ran) to `out`, in the board's list order, with every field but [`VISIBLE`] set.
    fn read(&self, core: &mut Core, out: &mut Vec<Sprite>) -> Result<(), String>;

    /// When the buffer [`Board::read`] decodes holds a frame's list.
    fn timing(&self) -> ReadTiming;

    /// `[width, height]` of the board's screen, which the coordinates are in.
    fn screen(&self) -> [u32; 2];

    /// The board's owner plane, if its decoder knows one: a `width * height` array of
    /// native-endian u16 codes over [`Board::screen`], rows top to bottom.
    fn mask_area(&self) -> Option<MaskArea>;
}

/// A game's sprite stream: its board's decoder and screen, bound to the loaded core.
pub struct SpriteStream {
    hw: SpriteHw,
    board: Box<dyn Board>,
    screen: [u32; 2],
    /// The owner plane, once [`SpriteStream::bind_masks`] has found it.
    mask: Option<MaskArea>,
}

impl SpriteStream {
    /// Binds `hw`'s decoder to `core`, which has loaded the game. Fails with
    /// [`Error::Unavailable`] if the core can't give the board's sources (for a board read
    /// through named areas: a core without the area interface, such as a stock core or a fork
    /// older than it, docs/cores.md, "Forks", or one without the board's areas), if the
    /// board's decoder isn't written yet, or if the core draws a frame of another size than
    /// the board's screen (rotated).
    pub fn bind(hw: SpriteHw, core: &mut Core) -> Result<SpriteStream> {
        let unavailable = |core: &Core, reason: String| Error::Unavailable {
            hw: hw.name(),
            core: core_name(core),
            reason,
        };
        let board = match hw {
            SpriteHw::Psikyo => psikyo::bind(core),
            SpriteHw::Testcore => testcore::bind(core),
            SpriteHw::Toaplan1 => toaplan1::bind(core),
            SpriteHw::Gp9001 => gp9001::bind(core),
            SpriteHw::Cave68k => cave68k::bind(core),
            SpriteHw::Pgm => pgm::bind(core),
            SpriteHw::Nes => nes::bind(core),
            SpriteHw::Pce => pce::bind(core),
            SpriteHw::Genesis => genesis::bind(core),
        };
        let board = board.map_err(|reason| unavailable(core, reason))?;
        // The coordinates are the board's; the frame must be drawn in the same space (not
        // rotated, as FBNeo's vertical mode would), or VISIBLE and any mapping would be off.
        let screen = board.screen();
        let av = core.av_info();
        if [av.base_width, av.base_height] != screen {
            return Err(unavailable(
                core,
                format!(
                    "the core draws {}x{}, not the board's {}x{} (rotated?)",
                    av.base_width, av.base_height, screen[0], screen[1]
                ),
            ));
        }
        Ok(SpriteStream {
            hw,
            board,
            screen,
            mask: None,
        })
    }

    /// Asks `core` to keep the board's owner plane, for [`SpriteStream::read_mask`] after the
    /// next frame, and returns what its codes mean. Fails with [`Error::Unavailable`] if the
    /// board has none or the core doesn't give it (a fork build older than the plane:
    /// docs/cores.md, "Forks").
    pub fn bind_masks(&mut self, core: &mut Core) -> Result<&MaskCodes> {
        let unavailable = |core: &Core, reason: String| Error::Unavailable {
            hw: self.hw.name(),
            core: core_name(core),
            reason,
        };
        let Some(mask) = self.board.mask_area() else {
            return Err(unavailable(
                core,
                "the board's decoder has no owner plane for sprite masks".into(),
            ));
        };
        // A core without the control is one that always keeps its plane, or has none: the area
        // says which.
        if core.control(OWNER_PLANE).is_some() && !core.set_control(OWNER_PLANE, 1) {
            return Err(unavailable(
                core,
                format!("the core refuses to keep its owner plane (control \"{OWNER_PLANE}\")"),
            ));
        }
        let found = area(core, mask.name, self.mask_len() * 2).map(|_| ());
        found.map_err(|r| unavailable(core, r))?;
        Ok(&self.mask.insert(mask).codes)
    }

    /// Pixels in an owner plane: the screen's.
    fn mask_len(&self) -> usize {
        self.screen[0] as usize * self.screen[1] as usize
    }

    /// Appends the owner plane of the frame that just ran to `out`, as little-endian u16
    /// codes, `width * height` of them over [`SpriteStream::screen`], rows top to bottom.
    /// `sprites` is that frame's list (read before it or after it, at the board's
    /// [`ReadTiming`]), whose indices the sprite codes are:
    /// a code that is neither one of them nor another [`MaskCodes`] code fails with
    /// [`Error::Corrupt`] (a plane out of step with the list). The plane is what the frame
    /// drew: a frame the core didn't draw (repeated) leaves the one before, and until the core
    /// draws one after [`SpriteStream::bind_masks`] the plane holds a code no board has.
    ///
    /// # Panics
    /// If [`SpriteStream::bind_masks`] hasn't succeeded.
    pub fn read_mask(&self, core: &mut Core, sprites: &[Sprite], out: &mut Vec<u8>) -> Result<()> {
        let mask = self.mask.as_ref().expect("bind_masks first");
        let corrupt = |core: &Core, reason: String| Error::Corrupt {
            hw: self.hw.name(),
            core: core_name(core),
            reason,
        };
        let plane = match area(core, mask.name, self.mask_len() * 2) {
            Ok(plane) => plane,
            Err(reason) => return Err(corrupt(core, reason)),
        };
        let start = out.len();
        out.reserve(plane.len());
        let mut bad = None;
        for (i, pixel) in plane.as_chunks::<2>().0.iter().enumerate() {
            let code = u16::from_ne_bytes(*pixel);
            if bad.is_none() && !mask.codes.valid(code, sprites.len()) {
                bad = Some((i, code));
            }
            out.extend_from_slice(&code.to_le_bytes());
        }
        if let Some((i, code)) = bad {
            out.truncate(start);
            let width = self.screen[0] as usize;
            return Err(corrupt(
                core,
                format!(
                    "owner plane pixel ({}, {}) has code {code:#06x}, which is no layer's and \
                     no sprite's of the {} listed",
                    i % width,
                    i / width,
                    sprites.len()
                ),
            ));
        }
        Ok(())
    }

    pub fn hw(&self) -> SpriteHw {
        self.hw
    }

    /// `[width, height]` of the screen the coordinates are in: the board's, which
    /// [`SpriteStream::bind`] checked is the core's frame as it draws it, before the game's
    /// crop and orientation.
    pub fn screen(&self) -> [u32; 2] {
        self.screen
    }

    /// When the board's buffer holds a frame's list.
    pub fn timing(&self) -> ReadTiming {
        self.board.timing()
    }

    /// Call before each frame runs: with [`ReadTiming::BeforeFrame`], replaces `out` with the
    /// list that frame draws ([`SpriteStream::read`]); otherwise does nothing. With
    /// [`SpriteStream::after_frame`] after the frame, `out` then holds the frame's list.
    pub fn before_frame(&self, core: &mut Core, out: &mut Vec<Sprite>) -> Result<()> {
        match self.timing() {
            ReadTiming::BeforeFrame => self.read(core, out),
            ReadTiming::AfterFrame => Ok(()),
        }
    }

    /// Call after each frame runs: with [`ReadTiming::AfterFrame`], replaces `out` with the
    /// list the frame drew ([`SpriteStream::read`]); otherwise does nothing.
    pub fn after_frame(&self, core: &mut Core, out: &mut Vec<Sprite>) -> Result<()> {
        match self.timing() {
            ReadTiming::AfterFrame => self.read(core, out),
            ReadTiming::BeforeFrame => Ok(()),
        }
    }

    /// Replaces `out` with the list the board's buffer holds now, between frames: the list
    /// the next frame (the next `retro_run`) draws with [`ReadTiming::BeforeFrame`], the one
    /// the frame that just ran drew with [`ReadTiming::AfterFrame`]. Labelling callers use
    /// [`SpriteStream::before_frame`] and [`SpriteStream::after_frame`], which read at the
    /// board's timing.
    pub fn read(&self, core: &mut Core, out: &mut Vec<Sprite>) -> Result<()> {
        out.clear();
        self.board
            .read(core, out)
            .map_err(|reason| Error::Corrupt {
                hw: self.hw.name(),
                core: core_name(core),
                reason,
            })?;
        for sprite in out.iter_mut() {
            sprite.flags &= !VISIBLE;
            if sprite.overlaps(self.screen) {
                sprite.flags |= VISIBLE;
            }
        }
        Ok(())
    }
}

fn core_name(core: &Core) -> String {
    let info = core.system_info();
    format!("{} {}", info.library_name, info.library_version)
}

/// The control that turns a core's owner plane on (docs/libretro.md, "Controls"): keeping it
/// costs time, so cores that have the control don't until asked.
const OWNER_PLANE: &str = "owner plane";

/// Why a stub board's `bind` fails: its decoder is a later task's (docs/sprite-boards/).
pub(crate) const NOT_WRITTEN: &str = "decoder not written";

/// Fails, saying why, if `core` has no named-area interface: the check of every board read
/// through named areas, before it looks up its own.
pub(crate) fn require_areas(core: &Core) -> Result<(), String> {
    if core.has_areas() {
        return Ok(());
    }
    Err(
        "the core has no named-area interface (GTH_ENVIRONMENT_SET_AREA_INTERFACE: our FBNeo \
         fork's, docs/libretro.md)"
            .into(),
    )
}

/// Area `name` of `core`, checked to be `len` bytes.
fn area<'a>(core: &'a mut Core, name: &str, len: usize) -> Result<&'a [u8], String> {
    let area = core
        .area(name)
        .ok_or_else(|| format!("the core has no area \"{name}\""))?;
    if area.len() != len {
        return Err(format!(
            "area \"{name}\" is {} bytes, not {len}",
            area.len()
        ));
    }
    Ok(area)
}

fn i16_at(bytes: &[u8], at: usize) -> i16 {
    i16::from_ne_bytes([bytes[at], bytes[at + 1]])
}

fn i32_at(bytes: &[u8], at: usize) -> i32 {
    i32::from_ne_bytes(bytes[at..at + 4].try_into().expect("4 bytes"))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn records_are_packed_little_endian() {
        let sprite = Sprite {
            x: -3,
            y: 0x0102,
            width: 32,
            height: 0x0304,
            code: 0x0001_2345,
            palette: 31,
            cols: 2,
            rows: 8,
            priority: 3,
            flags: FLIP_X | VISIBLE,
        };
        let mut out = Vec::new();
        sprite.encode(&mut out);
        assert_eq!(
            out,
            [
                0xFD, 0xFF, 0x02, 0x01, 32, 0, 0x04, 0x03, 0x45, 0x23, 0x01, 0, 31, 0, 2, 8, 3, 5
            ]
        );
        assert_eq!(out.len(), RECORD_SIZE);

        // RECORD_FIELDS describes the same bytes: each field, read at its offset with its
        // type, is the sprite's value.
        let mut offset = 0;
        for (name, typestr) in RECORD_FIELDS {
            let size: usize = typestr[2..].parse().unwrap();
            let bytes = &out[offset..offset + size];
            let value = match typestr {
                "<i2" => i64::from(i16::from_le_bytes([bytes[0], bytes[1]])),
                "<u2" => i64::from(u16::from_le_bytes([bytes[0], bytes[1]])),
                "<u4" => i64::from(u32::from_le_bytes(bytes.try_into().unwrap())),
                "|u1" => i64::from(bytes[0]),
                _ => panic!("{name}: type {typestr}"),
            };
            let expected = match name {
                "x" => i64::from(sprite.x),
                "y" => i64::from(sprite.y),
                "width" => i64::from(sprite.width),
                "height" => i64::from(sprite.height),
                "code" => i64::from(sprite.code),
                "palette" => i64::from(sprite.palette),
                "cols" => i64::from(sprite.cols),
                "rows" => i64::from(sprite.rows),
                "priority" => i64::from(sprite.priority),
                "flags" => i64::from(sprite.flags),
                _ => panic!("unknown field {name}"),
            };
            assert_eq!(value, expected, "{name}");
            offset += size;
        }
        assert_eq!(offset, RECORD_SIZE);
    }

    #[test]
    fn mask_codes_are_the_backdrop_a_layer_or_a_listed_sprite() {
        let codes = MaskCodes {
            backdrop: 0,
            first_sprite: 1,
            layers: vec![("a", 0xFF00), ("b", 0xFF01)],
        };
        let valid: Vec<u16> = [0, 1, 2, 3, 4, 0xFF00, 0xFF01, 0xFF02, 0xFFFF]
            .into_iter()
            .filter(|&code| codes.valid(code, 3))
            .collect();
        assert_eq!(valid, [0, 1, 2, 3, 0xFF00, 0xFF01]);
        assert!(!codes.valid(1, 0));
    }

    #[test]
    fn visible_means_the_box_overlaps_the_screen() {
        let at = |x, y| Sprite {
            x,
            y,
            width: 16,
            height: 16,
            ..Sprite::default()
        };
        let screen = [320, 224];
        assert!(at(0, 0).overlaps(screen));
        assert!(at(-15, -15).overlaps(screen));
        assert!(at(319, 223).overlaps(screen));
        assert!(!at(-16, 0).overlaps(screen));
        assert!(!at(0, -16).overlaps(screen));
        assert!(!at(320, 0).overlaps(screen));
        assert!(!at(0, 224).overlaps(screen));
    }
}
