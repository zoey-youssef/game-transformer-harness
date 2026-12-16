//! Sprite streams against the test core's marker list (docs/libretro.md, "Test core"), which
//! is buffered after each frame and drawn in the next, as Psikyo's lists are.

use std::collections::BTreeMap;

use gth_config::SpriteHw;
use gth_core::Core;
use gth_libretro_sys::*;
use gth_sprites::{Error, MaskCodes, Sprite, SpriteStream, VISIBLE};
use gth_test_support::serial;

fn load(sprites: &str) -> Core {
    let options = BTreeMap::from([("gth_testcore_sprites".to_owned(), sprites.to_owned())]);
    Core::load(
        gth_test_support::testcore_path(),
        None,
        &std::env::temp_dir(),
        &options,
        0,
    )
    .expect("load the test core")
}

const RIGHT: u16 = 1 << RETRO_DEVICE_ID_JOYPAD_RIGHT;
const LEFT: u16 = 1 << RETRO_DEVICE_ID_JOYPAD_LEFT;
const UP: u16 = 1 << RETRO_DEVICE_ID_JOYPAD_UP;
const DOWN: u16 = 1 << RETRO_DEVICE_ID_JOYPAD_DOWN;
const B: u16 = 1 << RETRO_DEVICE_ID_JOYPAD_B;
const SELECT: u16 = 1 << RETRO_DEVICE_ID_JOYPAD_SELECT;
const MAGENTA: u32 = 0x00FF_00FF;

fn pixel(core: &Core, x: usize, y: usize) -> u32 {
    core.with_frame(|frame| {
        let at = y * frame.pitch + 4 * x;
        u32::from_ne_bytes(frame.data[at..at + 4].try_into().unwrap())
    })
}

fn boxes(sprites: &[Sprite]) -> Vec<(i16, i16, u16, u16)> {
    sprites
        .iter()
        .map(|s| (s.x, s.y, s.width, s.height))
        .collect()
}

/// Reading before a frame gives the markers that frame draws, wherever the square has moved
/// in that frame.
#[test]
fn a_read_before_a_frame_gives_the_sprites_it_draws() {
    let _serial = serial();
    let mut core = load("on");
    let stream = SpriteStream::bind(SpriteHw::Testcore, &mut core).unwrap();
    assert_eq!(stream.screen(), [320, 240]);
    let mut sprites = Vec::new();
    stream.read(&mut core, &mut sprites).unwrap();
    // The square starts at (152, 112): its marker is the 4x4 at its centre.
    assert_eq!(boxes(&sprites), [(158, 118, 4, 4)]);
    assert_eq!(sprites[0].flags, VISIBLE);

    for frame in 0..4 {
        let buttons = if frame % 2 == 0 {
            RIGHT | SELECT
        } else {
            RIGHT
        };
        stream.read(&mut core, &mut sprites).unwrap();
        core.run_frames(1, buttons);
        for sprite in &sprites {
            let (x, y) = (sprite.x as usize, sprite.y as usize);
            for (dx, dy) in [(0, 0), (3, 3)] {
                assert_eq!(
                    pixel(&core, x + dx, y + dy),
                    MAGENTA,
                    "frame {frame}: {sprite:?}"
                );
            }
        }
    }
    // Two frames added a life each, and the square moved 8 pixels right.
    stream.read(&mut core, &mut sprites).unwrap();
    assert_eq!(
        boxes(&sprites),
        [(166, 118, 4, 4), (4, 10, 4, 4), (10, 10, 4, 4)]
    );
    assert_eq!(sprites[2].code, 2);
}

/// The list derives from what savestates hold, so after a load it is the saved run's.
#[test]
fn a_loaded_state_gives_its_own_list() {
    let _serial = serial();
    let mut core = load("on");
    let stream = SpriteStream::bind(SpriteHw::Testcore, &mut core).unwrap();
    core.run_frames(3, RIGHT | SELECT);
    let state = core.serialize().unwrap();
    let mut saved = Vec::new();
    stream.read(&mut core, &mut saved).unwrap();
    core.run_frames(5, 0);
    core.reset();
    let mut sprites = Vec::new();
    stream.read(&mut core, &mut sprites).unwrap();
    assert_ne!(sprites, saved);
    core.unserialize(&state).unwrap();
    stream.read(&mut core, &mut sprites).unwrap();
    assert_eq!(sprites, saved);
}

/// A core without the area interface, or without the board's areas, has no stream, and the
/// error says why.
#[test]
fn binding_fails_with_the_reason() {
    let _serial = serial();
    let mut core = load("off");
    assert!(!core.has_areas());
    let error = SpriteStream::bind(SpriteHw::Testcore, &mut core)
        .err()
        .unwrap();
    assert!(matches!(error, Error::Unavailable { .. }));
    assert!(
        error.to_string().contains("no named-area interface"),
        "{error}"
    );
    drop(core);

    let mut core = load("on");
    assert!(core.area("no such area").is_none());
    let error = SpriteStream::bind(SpriteHw::Psikyo, &mut core)
        .err()
        .unwrap();
    assert!(
        error
            .to_string()
            .contains("no psikyo sprite stream from core gth-testcore"),
        "{error}"
    );
    assert!(
        error
            .to_string()
            .contains("no area \"Psikyo sprite lists\""),
        "{error}"
    );
}

/// The owner plane the test core's frame should leave, built from what it draws (docs/
/// libretro.md, "Test core"): held buttons' cells, then the square at `square`, then the
/// markers of `sprites` in list order, each over what came before.
fn expected_plane(buttons: u16, square: (usize, usize), sprites: &[Sprite]) -> Vec<u16> {
    let (width, height) = (320, 240);
    let mut plane = vec![0u16; width * height];
    let mut fill = |x: usize, y: usize, w: usize, h: usize, code: u16| {
        for row in y..y + h {
            plane[row * width + x..row * width + x + w].fill(code);
        }
    };
    for id in (0..16).filter(|id| (buttons >> id) & 1 == 1) {
        fill(id * 20, 0, 20, 8, 0xFF01);
    }
    fill(square.0, square.1, 16, 16, 0xFF00);
    for (i, sprite) in sprites.iter().enumerate() {
        let (x, y) = (sprite.x as usize, sprite.y as usize);
        fill(
            x,
            y,
            sprite.width.into(),
            sprite.height.into(),
            1 + i as u16,
        );
    }
    plane
}

fn codes_at(plane: &[u8], x: usize, y: usize) -> u16 {
    let at = 2 * (y * 320 + x);
    u16::from_le_bytes([plane[at], plane[at + 1]])
}

/// After a frame, the owner plane says what drew each pixel, where a marker covers an
/// earlier marker, the square and a button cell overlap: the plane is the frame's own, read
/// with the list read before it.
#[test]
fn the_owner_plane_follows_the_draw_order() {
    let _serial = serial();
    let mut core = load("on");
    let mut stream = SpriteStream::bind(SpriteHw::Testcore, &mut core).unwrap();
    let codes = stream.bind_masks(&mut core).unwrap().clone();
    assert_eq!(
        codes,
        MaskCodes {
            backdrop: 0,
            first_sprite: 1,
            layers: vec![("square", 0xFF00), ("buttons", 0xFF01)],
        }
    );
    // One life, then the square into the top left corner and 2 pixels down: its marker, at
    // (6, 8), overlaps the first lives marker at (4, 10).
    core.run_frames(1, SELECT);
    core.run_frames(80, LEFT | UP);
    core.run_frames(1, DOWN);
    let (mut sprites, mut after) = (Vec::new(), Vec::new());
    let (mut plane, mut first) = (Vec::new(), None);
    for buttons in [B, B | RIGHT, 0] {
        stream.read(&mut core, &mut sprites).unwrap();
        core.run_frames(1, buttons);
        plane.clear();
        stream.read_mask(&mut core, &sprites, &mut plane).unwrap();
        // The list buffered after the frame has the square's marker at its new centre.
        stream.read(&mut core, &mut after).unwrap();
        let square = (after[0].x as usize - 6, after[0].y as usize - 6);
        let expected: Vec<u8> = expected_plane(buttons, square, &sprites)
            .iter()
            .flat_map(|code| code.to_le_bytes())
            .collect();
        assert_eq!(plane.len(), expected.len());
        assert!(plane == expected, "buttons {buttons:#x}: the planes differ");
        first.get_or_insert_with(|| (boxes(&sprites), plane.clone()));
    }
    // The first frame: B held, the square at (0, 2) and the markers from the list before it.
    let (boxes, plane) = first.unwrap();
    assert_eq!(boxes, [(6, 8, 4, 4), (4, 10, 4, 4)]);
    assert_eq!(codes_at(&plane, 7, 9), 1);
    assert_eq!(
        codes_at(&plane, 7, 10),
        2,
        "the later marker covers the earlier"
    );
    assert_eq!(codes_at(&plane, 3, 3), 0xFF00, "the square covers B's cell");
    assert_eq!(codes_at(&plane, 18, 3), 0xFF01);
    assert_eq!(codes_at(&plane, 20, 20), 0);
}

/// A plane out of step with the list (a sprite code past its end) is refused, and a board
/// whose core lacks the plane has no masks.
#[test]
fn a_plane_out_of_step_with_the_list_is_corrupt() {
    let _serial = serial();
    let mut core = load("on");
    let mut stream = SpriteStream::bind(SpriteHw::Testcore, &mut core).unwrap();
    assert!(core.area("gth_testcore owner plane").is_none());
    stream.bind_masks(&mut core).unwrap();
    let mut plane = vec![7];
    // Asked for, but no frame drawn since: refused, never an empty plane.
    let error = stream.read_mask(&mut core, &[], &mut plane).unwrap_err();
    assert!(error.to_string().contains("code 0xffff"), "{error}");
    core.run_frames(1, 0);
    let error = stream.read_mask(&mut core, &[], &mut plane).unwrap_err();
    assert!(matches!(error, Error::Corrupt { .. }), "{error}");
    assert!(
        error
            .to_string()
            .contains("code 0x0001, which is no layer's"),
        "{error}"
    );
    assert_eq!(plane, [7], "nothing appended");
}
