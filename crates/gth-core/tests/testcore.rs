//! The host against the test core (docs/libretro.md, "Test core"), loaded from its built
//! library as a real core would be.

use std::collections::BTreeMap;
use std::collections::hash_map::DefaultHasher;
use std::hash::{Hash, Hasher};
use std::path::Path;

use gth_core::{AvEnable, Core, Error, Rng};
use gth_libretro_sys::*;
use gth_test_support::{TempDir, serial};

const WIDTH: usize = 320;
const HEIGHT: usize = 240;

fn load(content: Option<&Path>) -> Core {
    load_with(content, &[]).expect("load the test core")
}

fn load_with(content: Option<&Path>, options: &[(&str, &str)]) -> gth_core::Result<Core> {
    load_settled(content, options, 0)
}

fn load_settled(
    content: Option<&Path>,
    options: &[(&str, &str)],
    settle_frames: u32,
) -> gth_core::Result<Core> {
    let options = (options.iter())
        .map(|&(k, v)| (k.to_owned(), v.to_owned()))
        .collect();
    Core::load(
        gth_test_support::testcore_path(),
        content,
        &std::env::temp_dir(),
        &options,
        settle_frames,
    )
}

const fn bit(id: u32) -> u16 {
    1 << id
}
const RIGHT: u16 = bit(RETRO_DEVICE_ID_JOYPAD_RIGHT);
const DOWN: u16 = bit(RETRO_DEVICE_ID_JOYPAD_DOWN);
const A: u16 = bit(RETRO_DEVICE_ID_JOYPAD_A);
const START: u16 = bit(RETRO_DEVICE_ID_JOYPAD_START);

/// The last frame as XRGB8888 pixels.
fn pixels(core: &Core) -> Vec<u32> {
    core.with_frame(|frame| {
        assert_eq!((frame.width, frame.height), (WIDTH, HEIGHT));
        assert_eq!(frame.format, gth_frame::PixelFormat::Xrgb8888);
        let (pixels, _) = frame.data.as_chunks::<4>();
        pixels.iter().map(|&p| u32::from_ne_bytes(p)).collect()
    })
}

fn square(pixels: &[u32]) -> (usize, usize) {
    let index = pixels
        .iter()
        .position(|&p| p == 0x00FF_FFFF)
        .expect("square drawn");
    (index % WIDTH, index / WIDTH)
}

fn frame_hash(core: &Core) -> u64 {
    let mut hasher = DefaultHasher::new();
    core.with_frame(|frame| frame.data.hash(&mut hasher));
    hasher.finish()
}

fn ram(core: &mut Core) -> Vec<u8> {
    core.memory(RETRO_MEMORY_SYSTEM_RAM)
        .expect("system RAM")
        .to_vec()
}

#[test]
fn reports_system_and_av_info() {
    let _serial = serial();
    let core = load(None);
    let info = core.system_info();
    assert_eq!(info.library_name, "gth-testcore");
    assert_eq!(info.library_version, env!("CARGO_PKG_VERSION"));
    assert_eq!(info.valid_extensions, "gthc|cue");
    let av = core.av_info();
    assert_eq!((av.base_width, av.base_height), (320, 240));
    assert_eq!((av.fps, av.sample_rate), (60.0, 48_000.0));
    assert_eq!(core.path(), gth_test_support::testcore_path());
}

#[test]
fn frames_show_the_held_buttons_and_count() {
    let _serial = serial();
    let mut core = load(None);
    assert!(
        pixels(&core).iter().all(|&p| p == 0),
        "black before the first frame"
    );
    core.run_frames(1, A | START);
    let frame = pixels(&core);
    let cell = |id: u32| frame[id as usize * 20 + 10];
    assert_eq!(cell(RETRO_DEVICE_ID_JOYPAD_A), 0x00FF_0000 | (8 * 0x1010));
    assert_eq!(
        cell(RETRO_DEVICE_ID_JOYPAD_START),
        0x00FF_0000 | (3 * 0x1010)
    );
    assert_eq!(cell(RETRO_DEVICE_ID_JOYPAD_B), 0x0100, "unheld: background");
    assert_eq!(frame[WIDTH * 100], 0x0100, "green is frame number 1");
    assert_eq!(ram(&mut core)[..4], [0, 0, 0, 1], "A scored once");
    assert_eq!(core.audio_frames(), 800);
}

#[test]
fn run_frames_advances_n_frames_and_keeps_the_last() {
    let _serial = serial();
    let mut core = load(None);
    core.run_frames(4, RIGHT | DOWN);
    let frame = pixels(&core);
    assert_eq!(frame[WIDTH * 100], 0x0400, "frame 4");
    assert_eq!(
        square(&frame),
        (152 + 8, 112 + 8),
        "moved 2 pixels per frame"
    );
    core.run_frames(3, A);
    assert_eq!(pixels(&core)[WIDTH * 200], 0x0700);
    assert_eq!(ram(&mut core)[..4], [0, 0, 0, 3]);
    assert_eq!(core.frames_run(), 7);
    assert_eq!(core.audio_frames(), 7 * 800);
    core.run_frames(0, A);
    assert_eq!(core.frames_run(), 7, "0 frames runs nothing");
}

#[test]
fn audio_is_kept_only_while_captured() {
    let _serial = serial();
    let mut core = load(None);
    let mut audio = Vec::new();
    core.run_frames(1, 0);
    core.take_audio(&mut audio);
    assert!(audio.is_empty(), "headless drops audio");
    assert!(!core.captures_audio());
    core.set_audio_capture(true);
    assert!(core.captures_audio());
    core.run_frames(1, 0);
    core.set_audio_capture(true);
    core.run_frames(1, 0);
    core.take_audio(&mut audio);
    assert_eq!(
        audio,
        vec![0; 2 * 2 * 800],
        "two frames of silent stereo, kept when capture is set again"
    );
    core.take_audio(&mut audio);
    assert_eq!(audio.len(), 2 * 2 * 800, "taken once");
    core.set_audio_capture(false);
    assert!(!core.captures_audio());
    core.run_frames(1, 0);
    core.take_audio(&mut audio);
    assert_eq!(audio.len(), 2 * 2 * 800);
    assert_eq!(core.audio_frames(), 4 * 800, "counted either way");
}

/// The test core's samples of frames `frames` with `gth_testcore_sound` on (docs/libretro.md,
/// "Test core"), interleaved.
fn sound(frames: std::ops::RangeInclusive<i32>) -> Vec<i16> {
    (800 * frames.start()..800 * (frames.end() + 1))
        .flat_map(|sample| [sample as i16, !(sample as i16)])
        .collect()
}

#[test]
fn captured_audio_is_every_sample_in_order() {
    let _serial = serial();
    let mut core = load_with(None, &[("gth_testcore_sound", "on")]).unwrap();
    core.run_frames(1, 0);
    core.set_audio_capture(true);
    let mut audio = Vec::new();
    core.run_frames(3, 0);
    core.take_audio(&mut audio);
    assert!(audio == sound(2..=4));
    assert_eq!(audio[..4], [1600, -1601, 1601, -1602], "left, right");
    core.run_frames(50, 0);
    core.take_audio(&mut audio);
    assert!(audio == sound(2..=54), "appended, past the 16-bit wrap");
    // An emptied buffer trades places with the host's, with nothing of either left behind.
    for frame in 55..=57 {
        audio.clear();
        core.run_frames(1, 0);
        core.take_audio(&mut audio);
        assert!(audio == sound(frame..=frame), "frame {frame} alone");
    }
}

#[test]
fn a_hiding_step_draws_only_the_frames_shown() {
    let _serial = serial();
    let mut core = load_settled(None, &[], 2).unwrap();
    let run = |core: &mut Core, hide: bool, keep: bool, setting: Option<AvEnable>| {
        core.reset();
        core.set_keep_previous_frame(keep);
        core.set_av_enable(setting);
        let (drawn, audio) = (core.control("frames drawn").unwrap(), core.audio_frames());
        let (mut rng, mut seen) = (Rng::new(7), Vec::new());
        for frames in [4, 1, 2, 3, 7] {
            if hide {
                core.run_sticky_hiding(frames, A, 0.5, &mut rng);
            } else {
                core.run_sticky(frames, A, 0.5, &mut rng);
            }
            assert_eq!(core.av_enable(), setting, "back in place");
            let shown = core.with_frames(|frame, previous| {
                (
                    frame.data.to_vec(),
                    previous.map(|frame| frame.data.to_vec()),
                )
            });
            seen.push((shown, ram(core), core.serialize().unwrap(), rng.next_f64()));
        }
        let drawn = core.control("frames drawn").unwrap() - drawn;
        (seen, drawn, core.audio_frames() - audio)
    };
    for (keep, hidden_run) in [(false, 5), (true, 1 + 2 * 4)] {
        let all = run(&mut core, false, keep, None);
        let hiding = run(&mut core, true, keep, None);
        assert!(all.0 == hiding.0, "same frames shown, game and draws");
        assert_eq!((all.1, hiding.1), (17, hidden_run));
        assert_eq!(all.2, hiding.2, "hidden frames still sound");
    }
    let silent = Some(AvEnable {
        video: true,
        audio: false,
    });
    assert_eq!(
        run(&mut core, true, false, silent).2,
        0,
        "unless sound is off"
    );
}

#[test]
fn av_enable_tells_the_core_what_is_used_of_a_frame() {
    let _serial = serial();
    let mut core = load_settled(None, &[], 2).unwrap();
    assert!(!core.asks_av_enable(), "settle frames don't count as a run");
    core.run_frames(1, A);
    assert!(core.asks_av_enable());
    assert_eq!(core.av_enable(), None);
    let first = (ram(&mut core), core.serialize().unwrap());
    let (drawn, audio) = (frame_hash(&core), core.audio_frames());

    let hidden = AvEnable {
        video: false,
        audio: true,
    };
    core.set_av_enable(Some(hidden));
    assert_eq!(core.av_enable(), Some(hidden));
    core.run_frames(1, START);
    assert_eq!(
        frame_hash(&core),
        drawn,
        "no picture drawn: the last one stays"
    );
    assert_eq!(core.audio_frames(), audio + 800);

    core.set_av_enable(Some(AvEnable {
        video: true,
        audio: false,
    }));
    core.run_frames(1, START);
    assert_ne!(frame_hash(&core), drawn);
    assert_eq!(core.audio_frames(), audio + 800, "no sound made");
    let skipped = (ram(&mut core), core.serialize().unwrap());

    core.reset();
    core.set_av_enable(None);
    core.run_frames(1, A);
    assert!((ram(&mut core), core.serialize().unwrap()) == first);
    core.run_frames(2, START);
    assert!(
        (ram(&mut core), core.serialize().unwrap()) == skipped,
        "the game ran the same"
    );
}

#[test]
fn av_enable_is_never_answered_while_saving_or_loading() {
    let _serial = serial();
    let mut core = load(None);
    core.run_frames(2, A);
    let unset = core.serialize().unwrap();
    for (video, audio) in [(true, true), (false, true), (true, false), (false, false)] {
        core.set_av_enable(Some(AvEnable { video, audio }));
        // The test core refuses the state if it is answered, before and after a run.
        core.unserialize(&unset).unwrap();
        core.reset();
        core.run_frames(2, A);
        core.serialize().unwrap();
        core.unserialize(&unset).unwrap();
        assert!(core.serialize().unwrap() == unset);
    }
}

#[test]
fn skips_option_keeps_other_state_for_frames_not_drawn_or_heard() {
    let _serial = serial();
    let mut core = load_with(None, &[("gth_testcore_skips", "on")]).unwrap();
    let start = core.serialize().unwrap();
    let mut run = |video, audio| {
        core.unserialize(&start).unwrap();
        core.set_av_enable(Some(AvEnable { video, audio }));
        core.run_frames(3, A);
        core.set_av_enable(None);
        // The state holds what was counted, so it survives a round trip.
        let state = core.serialize().unwrap();
        core.unserialize(&state).unwrap();
        assert!(core.serialize().unwrap() == state);
        core.run_frames(1, A);
        (frame_hash(&core), ram(&mut core), state)
    };
    let normal = run(true, true);
    assert!(run(true, true) == normal);
    let undrawn = run(false, true);
    assert!(undrawn.0 != normal.0 && undrawn.2 != normal.2);
    assert_eq!((normal.1[9], undrawn.1[9]), (0, 3));
    let silent = run(true, false);
    assert!(silent.0 == normal.0 && silent.1 == normal.1 && silent.2 != normal.2);
    // Its fault: declined straight after "off" (the last frame of that run), it stays off.
    assert!(run(true, true).2 != normal.2);
}

#[test]
fn savestate_round_trip_reproduces_frames_and_ram() {
    let _serial = serial();
    let content = std::env::temp_dir().join(format!("gth-core-test-{}.gthc", std::process::id()));
    std::fs::write(&content, b"seed").unwrap();
    let mut core = load(Some(&content));
    std::fs::remove_file(&content).unwrap();
    let inputs = [A, RIGHT, A | DOWN, 0, START, A];
    for &buttons in &inputs {
        core.run_frames(2, buttons);
    }
    let state = core.serialize().unwrap();
    let play = |core: &mut Core| {
        inputs.map(|buttons| {
            core.run_frames(3, buttons);
            (frame_hash(core), ram(core))
        })
    };
    let first = play(&mut core);
    assert_ne!(first[0].1[4..8], [0; 4], "content seeds the PRNG");
    core.unserialize(&state).unwrap();
    assert!(
        pixels(&core).iter().all(|&p| p == 0),
        "a state holds no frame"
    );
    assert!(first == play(&mut core));
    let error = core.unserialize(&state[..10]).unwrap_err();
    assert!(matches!(error, Error::Savestate { .. }), "{error}");
}

#[test]
fn deterministic_over_1000_frames_from_a_state() {
    let _serial = serial();
    let mut core = load(None);
    core.run_frames(5, RIGHT);
    let state = core.serialize().unwrap();
    let run = |core: &mut Core| {
        let mut hasher = DefaultHasher::new();
        for i in 0..1000u32 {
            // A varied but fixed input sequence.
            let buttons = (i.wrapping_mul(2_654_435_761) >> 16) as u16;
            core.run_frames(1, buttons);
            frame_hash(core).hash(&mut hasher);
            ram(core).hash(&mut hasher);
        }
        hasher.finish()
    };
    let first = run(&mut core);
    core.unserialize(&state).unwrap();
    assert_eq!(first, run(&mut core));
}

#[test]
fn reset_returns_to_the_loaded_state() {
    let _serial = serial();
    let mut core = load(None);
    core.run_frames(1, A | RIGHT);
    let first = (frame_hash(&core), ram(&mut core));
    core.run_frames(10, A);
    core.reset();
    core.run_frames(1, A | RIGHT);
    assert!(first == (frame_hash(&core), ram(&mut core)));
}

/// The background's red: with the lag option, the previous frame's number (docs/libretro.md).
fn red(core: &Core) -> u32 {
    pixels(core)[0] >> 16 & 0xFF
}

/// Settle frames run unseen: after every load (at `Core::load`, on `reset` and on
/// `unserialize`) the next frame's red is the settle frame's number, whatever ran before,
/// and the settle frames add nothing to `frames_run`, `audio_frames` or captured audio.
#[test]
fn settle_frames_run_unseen_after_every_load() {
    let _serial = serial();
    let mut core = load_settled(None, &[("gth_testcore_lag", "on")], 1).unwrap();
    assert_eq!(
        (core.frames_run(), core.audio_frames()),
        (0, 0),
        "load settled"
    );
    core.run_frames(1, 0);
    assert_eq!(
        red(&core),
        1,
        "settled at load: unsettled, no frame ran before it (0)"
    );
    core.run_frames(5, 0);
    core.reset();
    core.run_frames(1, 0);
    assert_eq!(
        red(&core),
        1,
        "settled on reset: unsettled, the previous frame's 6"
    );
    core.set_audio_capture(true);
    core.run_frames(9, 0);
    let state = core.serialize().unwrap();
    core.take_audio(&mut Vec::new());
    core.run_frames(20, 0);
    let counters = (core.frames_run(), core.audio_frames());
    assert_eq!(counters, (36, 36 * 800));
    core.unserialize(&state).unwrap();
    assert_eq!((core.frames_run(), core.audio_frames()), counters);
    let mut audio = Vec::new();
    core.take_audio(&mut audio);
    assert_eq!(
        audio.len(),
        20 * 2 * 800,
        "the settle frame's audio is dropped"
    );
    core.run_frames(1, 0);
    assert_eq!(
        red(&core),
        11,
        "settled: unsettled, the previous frame's 30"
    );
}

/// `soft_reset` is the core's `retro_reset` even when `reset` would restore the load state:
/// the test core's keeps its RAM (the score) and starts the square over.
#[test]
fn soft_reset_keeps_what_the_core_keeps() {
    let _serial = serial();
    let mut core = load(None);
    core.run_frames(1, A | RIGHT);
    let first = frame_hash(&core);
    core.run_frames(2, A);
    let kept = ram(&mut core);
    assert_ne!(kept[..4], [0; 4], "A scored");
    core.soft_reset();
    assert!(core.resets_to_load_state(), "a soft reset drops nothing");
    assert_eq!(ram(&mut core), kept, "the test core's reset keeps RAM");
    assert!(
        pixels(&core).iter().all(|&p| p == 0),
        "a soft reset clears the frame"
    );
    core.run_frames(1, RIGHT);
    assert_ne!(
        frame_hash(&core),
        first,
        "the frame shows the kept state (the PRNG, drawn in blue)"
    );
    core.reset();
    core.run_frames(1, A | RIGHT);
    assert_eq!(
        frame_hash(&core),
        first,
        "reset still restores the load state"
    );
}

#[test]
fn reset_restores_the_load_snapshot() {
    let _serial = serial();
    let mut core = load(None);
    assert!(
        core.resets_to_load_state(),
        "the test core serializes from the start"
    );
    core.run_frames(3, A);
    core.reset();
    assert_eq!(ram(&mut core)[..4], [0; 4]);
    assert!(
        pixels(&core).iter().all(|&p| p == 0),
        "reset clears the frame"
    );
}

#[test]
fn each_load_gets_a_fresh_save_dir_removed_on_drop() {
    let _serial = serial();
    let core = load(None);
    let first = core.save_dir().to_owned();
    assert!(first.is_dir());
    assert_ne!(first, std::env::temp_dir());
    std::fs::write(first.join("nvram"), b"saved").unwrap();
    drop(core);
    assert!(!first.exists(), "removed with its files");
    let core = load(None);
    assert_ne!(core.save_dir(), first);
    assert!(
        core.save_dir().read_dir().unwrap().next().is_none(),
        "empty"
    );
}

#[test]
fn memory_map_reads_the_system_ram() {
    let _serial = serial();
    let mut core = load(None);
    core.run_frames(12, A);
    let regions = core.memory_regions();
    assert_eq!(regions.len(), 1);
    assert_eq!((regions[0].start, regions[0].len), (0, 256));
    assert_eq!(regions[0].flags, RETRO_MEMDESC_SYSTEM_RAM);
    assert_eq!(core.read_mapped(0, 4), Some(&[0, 0, 0, 0x12][..]));
    assert_eq!(core.read_mapped(252, 4).map(<[u8]>::len), Some(4));
    assert_eq!(core.read_mapped(253, 4), None, "past the end");
    assert_eq!(core.read_mapped(usize::MAX, 2), None);
    assert!(core.memory(RETRO_MEMORY_SAVE_RAM).is_none());
    assert!(core.read_mapped(0x10_0000, 1).is_none(), "no CD RAM");
    drop(core);

    let mut core = load_with(None, &[("gth_testcore_video", "pcecd")]).expect("load");
    assert_eq!(core.memory_regions().len(), 2);
    assert_eq!(core.read_mapped(0, 4), Some(&[0; 4][..]));
    assert_eq!(
        core.read_mapped(0x10_0000, 0x10000),
        Some(&[0; 0x10000][..])
    );
    assert_eq!(
        core.read_mapped(0x10_FFFF, 2),
        None,
        "past the CD RAM's end"
    );
}

fn word(area: &[u8], index: usize) -> u16 {
    u16::from_ne_bytes([area[2 * index], area[2 * index + 1]])
}

#[test]
fn video_option_fakes_the_forks_video_memory_from_the_frame_number() {
    let _serial = serial();
    let mut core = load(None);
    assert!(
        core.memory(RETRO_MEMORY_VIDEO_RAM).is_none(),
        "off by default"
    );
    assert!(core.memory(GTH_MEMORY_GENESIS_REG).is_none());
    drop(core);

    let mut core = load_with(None, &[("gth_testcore_video", "genesis")]).expect("load");
    let sizes = [
        (RETRO_MEMORY_VIDEO_RAM, 65536),
        (GTH_MEMORY_GENESIS_REG, 32),
        (GTH_MEMORY_GENESIS_CRAM, 128),
    ];
    for (id, size) in sizes.into_iter().chain([(GTH_MEMORY_GENESIS_VSRAM, 80)]) {
        assert_eq!(core.memory(id).map(<[u8]>::len), Some(size), "{id:#x}");
    }
    assert!(
        core.memory(GTH_MEMORY_PCE_REGISTERS).is_none(),
        "no PCE ids"
    );
    core.run_frames(5, 0);
    let vram = core.memory(RETRO_MEMORY_VIDEO_RAM).expect("vram").to_vec();
    assert_eq!(word(&vram, 0x100), 0x105, "word w is w + frame");
    // 1 + 5 % 8 = 6 linked sprites at $F000.
    assert_eq!(word(&vram, 0xF000 / 2 + 1), 0x0501);
    assert_eq!(
        word(&vram, 0xF000 / 2 + 4 * 5 + 1),
        0x0500,
        "the last links to 0"
    );
    let reg = core.memory(GTH_MEMORY_GENESIS_REG).expect("reg").to_vec();
    assert_eq!(
        (reg[0], reg[11], reg[12]),
        (0x14, 1, 0x81),
        "odd frame, mode 1, H40"
    );
    let state = core.serialize().expect("save");
    core.run_frames(1, 0);
    assert_eq!(
        core.memory(GTH_MEMORY_GENESIS_REG).expect("reg")[0],
        0x04,
        "even frame"
    );
    core.unserialize(&state).expect("load");
    assert_eq!(
        core.memory(RETRO_MEMORY_VIDEO_RAM),
        Some(&vram[..]),
        "a load refills it"
    );
    drop(core);

    let mut core = load_with(None, &[("gth_testcore_video", "segacd")]).expect("load");
    let sizes = [
        (RETRO_MEMORY_VIDEO_RAM, 65536),
        (GTH_MEMORY_GENESIS_REG, 32),
        (GTH_MEMORY_SCD_WORD_RAM_2M, 262144),
        (GTH_MEMORY_SCD_WORD_RAM_1M, 262144),
        (GTH_MEMORY_SCD_REGS, 512),
    ];
    for (id, size) in sizes.into_iter().chain([(GTH_MEMORY_SCD_GFX_STATE, 28)]) {
        assert_eq!(core.memory(id).map(<[u8]>::len), Some(size), "{id:#x}");
    }
    core.run_frames(3, 0);
    let regs = core.memory(GTH_MEMORY_SCD_REGS).expect("regs").to_vec();
    assert_eq!(word(&regs, 1), 0x2A04, "1M mode on odd frames");
    let banks = core
        .memory(GTH_MEMORY_SCD_WORD_RAM_1M)
        .expect("banks")
        .to_vec();
    assert_eq!(
        (word(&banks, 1), word(&banks, 0x10001)),
        (0x0001, 0x5A5E),
        "bank 0's word 1 and bank 1's"
    );
    core.run_frames(1, 0);
    let regs = core.memory(GTH_MEMORY_SCD_REGS).expect("regs").to_vec();
    assert_eq!(
        (word(&regs, 1), word(&regs, 0x2C)),
        (0x2A08, 0x8003),
        "2M mode, GRON"
    );
    drop(core);

    let mut core = load_with(None, &[("gth_testcore_video", "pce")]).expect("load");
    let sizes = [
        (RETRO_MEMORY_VIDEO_RAM, 65536),
        (GTH_MEMORY_PCE_SAT, 512),
        (GTH_MEMORY_PCE_PALETTE, 1024),
    ];
    for (id, size) in sizes.into_iter().chain([(GTH_MEMORY_PCE_REGISTERS, 48)]) {
        assert_eq!(core.memory(id).map(<[u8]>::len), Some(size), "{id:#x}");
    }
    assert!(
        core.memory(GTH_MEMORY_GENESIS_REG).is_none(),
        "no Genesis ids"
    );
    core.run_frames(3, 0);
    let registers = core
        .memory(GTH_MEMORY_PCE_REGISTERS)
        .expect("registers")
        .to_vec();
    assert_eq!(
        word(&registers, 0x05),
        0x00CC,
        "CR with the RCR interrupt on odd frames"
    );
    assert_eq!(
        (word(&registers, 0x07), word(&registers, 0x08)),
        (3, 6),
        "BXR, BYR"
    );
    let sat = core.memory(GTH_MEMORY_PCE_SAT).expect("sat").to_vec();
    assert_eq!(
        (word(&sat, 4 * 3), word(&sat, 4 * 3 + 1)),
        (112, 80),
        "4 sprites"
    );
    assert_eq!(word(&sat, 4 * 4), 0, "no fifth");
}

#[test]
fn one_core_per_process() {
    let _serial = serial();
    let core = load(None);
    let error = Core::load(
        gth_test_support::testcore_path(),
        None,
        Path::new("."),
        &BTreeMap::new(),
        0,
    )
    .err()
    .expect("second load fails");
    assert!(matches!(error, Error::CoreLoad { .. }));
    assert!(
        error.to_string().contains("another core is loaded"),
        "{error}"
    );
    drop(core);
    let mut core = load(None);
    core.run_frames(1, 0);
    assert_eq!(
        pixels(&core)[WIDTH * 100],
        0x0100,
        "a fresh core after the first unloads"
    );
}

#[test]
fn load_failures_release_the_claim() {
    let _serial = serial();
    let missing = Core::load(
        Path::new("no/such/core.so"),
        None,
        Path::new("."),
        &BTreeMap::new(),
        0,
    );
    assert!(matches!(missing, Err(Error::CoreLoad { .. })));
    let content = Path::new("no/such/content.gthc");
    let error = Core::load(
        gth_test_support::testcore_path(),
        Some(content),
        Path::new("."),
        &BTreeMap::new(),
        0,
    )
    .err()
    .expect("missing content fails");
    assert!(matches!(error, Error::Content { .. }), "{error}");
    assert!(
        error.to_string().contains("need_fullpath is false"),
        "{error}"
    );
    drop(load(None));
}

#[test]
fn core_options_are_set_before_the_core_reads_them() {
    let _serial = serial();
    let mut core = load_with(None, &[("gth_testcore_step", "4")]).unwrap();
    core.run_frames(1, RIGHT);
    assert_eq!(square(&pixels(&core)), (152 + 4, 112), "4 pixels per frame");
    assert_eq!(core.option("gth_testcore_step").as_deref(), Some("4"));
    assert_eq!(
        core.option("gth_testcore_lag").as_deref(),
        Some("off"),
        "the default"
    );
    assert_eq!(core.option("no_such_option"), None);
    drop(core);
    for (options, reason) in [
        (
            &[("gth_testcore_step", "3")],
            "isn't one of the core's values",
        ),
        (&[("no_such_option", "1")], "has no option no_such_option"),
    ] {
        let error = load_with(None, options).err().expect("bad option fails");
        assert!(matches!(error, Error::CoreLoad { .. }));
        assert!(error.to_string().contains(reason), "{error}");
    }
    drop(load(None)); // the failed loads released the claim
}

#[test]
fn run_inputs_plays_a_script() {
    let _serial = serial();
    let mut core = load(None);
    core.run_inputs(&[(A, 3), (0, 2), (A | RIGHT, 1)]);
    assert_eq!(core.frames_run(), 6);
    assert_eq!(ram(&mut core)[..4], [0, 0, 0, 4]);
    assert_eq!(square(&pixels(&core)), (154, 112));
}

/// Whether the last frame shows A held (its cell red).
fn shows_a(core: &Core) -> bool {
    pixels(core)[RETRO_DEVICE_ID_JOYPAD_A as usize * 20 + 10] & 0x00FF_0000 == 0x00FF_0000
}

#[test]
fn sticky_frames_repeat_the_previous_frame_at_the_given_rate() {
    let _serial = serial();
    let mut core = load(None);
    let mut rng = gth_core::Rng::new(0);
    // The agent alternates A and nothing every frame, so a frame holding what the agent didn't
    // ask for is one that stuck, and the frame shows what the core saw.
    let frames = 4000;
    let mut stuck = 0;
    for i in 0..frames {
        let buttons = if i % 2 == 0 { A } else { 0 };
        let previous = core.last_buttons();
        core.run_sticky(1, buttons, 0.25, &mut rng);
        let held = core.last_buttons();
        assert!(held == buttons || held == previous, "frame {i}");
        assert_eq!(
            shows_a(&core),
            held == A,
            "frame {i}: the core saw the effective mask"
        );
        if held != buttons {
            stuck += 1;
        }
    }
    // A frame sticks only when the previous one held the other mask: when the previous frame
    // stuck, it held this frame's mask already. So a frame differs with probability
    // 0.25 * P(previous differed from this one), and with alternating masks the stationary rate
    // of "held != asked" is q = 0.25 * (1 - q), q = 0.2. The count isn't binomial: a differing
    // frame is never followed by another, so the indicators are a two-state chain with lag-1
    // correlation -0.25 and an asymptotic variance 0.6 times the binomial's. 5 binomial sigma
    // is therefore a looser bound than 5 sigma.
    let q = 0.2;
    let sigma = (f64::from(frames) * q * (1.0 - q)).sqrt();
    let expected = f64::from(frames) * q;
    assert!(
        (f64::from(stuck) - expected).abs() < 5.0 * sigma,
        "{stuck} stuck frames, expected {expected} +- {}",
        5.0 * sigma
    );
}

#[test]
fn sticky_frames_stick_at_the_given_rate_per_frame() {
    let _serial = serial();
    let mut core = load(None);
    let mut rng = gth_core::Rng::new(1);
    // Holding A for a step after a step of nothing: each frame of the step keeps nothing with
    // probability 0.25 until one frame takes A, so the first frame sticks with p = 0.25.
    let steps = 2000;
    let mut first_stuck = 0;
    for _ in 0..steps {
        core.run_frames(1, 0);
        core.run_sticky(1, A, 0.25, &mut rng);
        if core.last_buttons() == 0 {
            first_stuck += 1;
        }
    }
    let p = 0.25;
    let sigma = (f64::from(steps) * p * (1.0 - p)).sqrt();
    let expected = f64::from(steps) * p;
    assert!(
        (f64::from(first_stuck) - expected).abs() < 5.0 * sigma,
        "{first_stuck} of {steps} stuck, expected {expected} +- {}",
        5.0 * sigma
    );
}

#[test]
fn sticky_runs_are_deterministic_for_a_seed() {
    let _serial = serial();
    let mut core = load(None);
    let state = core.serialize().unwrap();
    let mut run = |seed: u64| {
        core.unserialize(&state).unwrap();
        let mut rng = gth_core::Rng::new(seed);
        let mut masks = Vec::new();
        for i in 0..300u32 {
            let buttons = [A, RIGHT, A | DOWN, 0][(i / 4 % 4) as usize];
            core.run_sticky(1, buttons, 0.25, &mut rng);
            masks.push(core.last_buttons());
        }
        (masks, frame_hash(&core), ram(&mut core))
    };
    let first = run(5);
    assert_eq!(run(5), first, "same seed, same frames");
    assert_ne!(run(6).0, first.0, "another seed sticks elsewhere");
}

#[test]
fn sticky_prob_0_draws_nothing_and_runs_the_buttons() {
    let _serial = serial();
    let mut core = load(None);
    let mut rng = gth_core::Rng::new(9);
    core.run_frames(1, A);
    core.run_sticky(5, RIGHT, 0.0, &mut rng);
    assert_eq!(rng, gth_core::Rng::new(9), "no draws");
    assert_eq!(core.last_buttons(), RIGHT);
    assert_eq!(core.frames_run(), 6);
}

#[test]
fn the_frame_before_the_first_after_a_load_or_reset_holds_nothing() {
    let _serial = serial();
    let mut core = load(None);
    let mut rng = gth_core::Rng::new(0);
    assert_eq!(core.last_buttons(), 0, "after loading");
    let state = core.serialize().unwrap();
    // Probability 1 always repeats the previous frame, so the frames show what that was.
    core.run_frames(1, A);
    core.reset();
    assert_eq!(core.last_buttons(), 0, "after a reset");
    core.run_sticky(3, A, 1.0, &mut rng);
    assert!(!shows_a(&core), "the reset left nothing to repeat");
    core.run_frames(1, A);
    core.unserialize(&state).unwrap();
    assert_eq!(core.last_buttons(), 0, "after a savestate load");
    core.run_sticky(1, A, 1.0, &mut rng);
    assert!(!shows_a(&core));
    core.run_frames(0, A);
    assert_eq!(core.last_buttons(), 0, "0 frames hold nothing");
}

#[test]
fn reads_ram_variables_from_memory_and_the_map() {
    let _serial = serial();
    let mut core = load(None);
    core.run_frames(123, A);
    let config = gth_config::GameConfig::parse(
        r#"
core = "gth_testcore"
settle_frames = 0
orientation = 0
content = { file = "x.gthc", size = 0, sha1 = "0000000000000000000000000000000000000000", crc32 = "00000000" }
buttons = { a = "shot" }
reset = { script = [{ press = [], frames = 1 }] }
episode = { terminate = "score > 0" }
[ram]
score = { memory = "system_ram", offset = 0, size = 4, encoding = "bcd", scale = 10 }
mapped = { address = 2, size = 2, encoding = "be" }
swapped = { address = 2, size = 2, encoding = "be", swap16 = true }
past_end = { memory = "system_ram", offset = 254, size = 4, encoding = "le" }
unmapped = { address = 0x1000, size = 1, encoding = "le" }
save = { memory = "save_ram", offset = 0, size = 1, encoding = "le" }
odd = { memory = "system_ram", offset = 3, size = 1, encoding = "le", mask = 1 }
total = { sum = [{ var = "mapped", times = 2 }, { times = 1000, when = "odd" }, { when = "score < 0" }] }
broken = { sum = [{ var = "score" }, { when = "unmapped > 0" }] }
"#,
        "test config",
    )
    .unwrap();
    let ram = &config.ram;
    assert_eq!(core.read_ram_value("score", ram).unwrap(), 1230);
    assert_eq!(core.read_ram_value("mapped", ram).unwrap(), 0x0123);
    assert_eq!(core.read_ram_value("swapped", ram).unwrap(), 0x2301);
    // Score 123: its last BCD byte, 0x23, is odd.
    assert_eq!(core.read_ram_value("odd", ram).unwrap(), 1);
    assert_eq!(
        core.read_ram_value("total", ram).unwrap(),
        2 * 0x0123 + 1000
    );
    for (name, reason) in [
        ("past_end", "past the end of SystemRam (256 bytes)"),
        ("unmapped", "aren't in one memory map region"),
        ("save", "exposes no SaveRam"),
    ] {
        let error = core.read_ram_value(name, ram).unwrap_err();
        assert!(matches!(error, Error::Ram { .. }));
        assert!(
            error
                .to_string()
                .starts_with(&format!("cannot read RAM variable {name}: ")),
            "{error}"
        );
        assert!(error.to_string().contains(reason), "{error}");
    }
    // A sum whose condition reads a variable out of reach: the error names that variable.
    for error in [
        core.read_ram_value("broken", ram).unwrap_err(),
        core.check_ram_value("broken", ram).unwrap_err(),
    ] {
        assert!(
            error.to_string().contains("RAM variable unmapped: "),
            "{error}"
        );
    }
    core.check_ram_value("total", ram).unwrap();
    let error = core.read_ram_value("nothing", ram).unwrap_err();
    assert!(error.to_string().contains("[ram] table"), "{error}");
    let mut vars = ram.clone();
    vars.retain(|name, _| ["score", "mapped", "odd", "total"].contains(&name.as_str()));
    let values = core.read_ram_vars(&vars).unwrap();
    assert_eq!(
        values,
        BTreeMap::from([
            ("mapped".into(), 0x0123),
            ("odd".into(), 1),
            ("score".into(), 1230),
            ("total".into(), 1582),
        ])
    );
    assert!(core.read_ram_vars(ram).is_err());
    core.check_ram_vars(&vars).unwrap();
    let error = core.check_ram_vars(ram).unwrap_err();
    assert!(matches!(error, Error::Ram { .. }), "{error}");
}

/// The candidates as `(location, view, value)`, for exact comparisons.
fn candidates(search: &gth_core::RamSearch) -> Vec<(gth_config::Location, String, i64)> {
    (search.candidates())
        .map(|c| (c.location, c.view.to_string(), c.value))
        .collect()
}

fn script(text: &str) -> gth_config::SearchScript {
    gth_config::SearchScript::parse(text, "test script").unwrap()
}

#[test]
fn ram_search_finds_the_bcd_score_from_a_scripted_session() {
    use gth_config::{Location, MemoryId};
    let _serial = serial();
    let dir = TempDir::new("ramsearch-score");
    let content = dir.join("seed.gthc");
    std::fs::write(&content, b"seed").unwrap();
    // With content the PRNG changes RAM bytes 4..8 every frame, which `equal` drops.
    let mut core = load(Some(&content));
    let steps = r#"
[[step]]
press = ["a"]
frames = 150
expect = "increased"
[[step]]
frames = 60
expect = "equal"
[[step]]
press = ["a"]
frames = 7
expect = "increased"
[[step]]
expect = "equals"
value = 157
"#;
    let system_ram = |offset| Location::Memory {
        memory: MemoryId::SystemRam,
        offset,
    };
    let spaces: [(&str, &dyn Fn(usize) -> Location); 2] = [
        ("system_ram", &system_ram),
        ("memory_map", &Location::Address),
    ];
    for (space, at) in spaces {
        core.reset();
        let text = format!("space = \"{space}\"\nviews = [\"all\"]\n{steps}");
        let (search, counts) = gth_core::RamSearch::run_script(&mut core, &script(&text), &dir)
            .expect("run the script");
        assert!(
            counts.windows(2).all(|pair| pair[0] >= pair[1]),
            "{counts:?}"
        );
        // The score, 00 00 01 57: all four bytes as BCD, and the low two (equal while the
        // score is below 10000).
        assert_eq!(
            candidates(&search),
            [(at(2), "bcd2".into(), 157), (at(0), "bcd4".into(), 157)],
            "{space}"
        );
        let bcd4 = search.candidates().last().unwrap();
        assert_eq!(core.read_ram("score", &bcd4.ram_var()).unwrap(), 157);
        // Watching the score (bcd2 first) while A is held shows it count up, frame by frame.
        let values = search.watch(&mut core, &[(A, 3)], 1).unwrap();
        assert_eq!(values, [[Some(158)], [Some(159)], [Some(160)]]);
    }
}

#[test]
fn ram_search_steps_without_expect_drop_bcd_that_stops_decoding() {
    let _serial = serial();
    let dir = TempDir::new("ramsearch-rebase");
    let content = dir.join("seed.gthc");
    std::fs::write(&content, b"seed").unwrap();
    let mut core = load(Some(&content));
    // The PRNG bytes change every frame, so some stop being BCD by the last step.
    let text = r#"
space = "system_ram"
views = ["bcd1"]
[[step]]
frames = 30
[[step]]
frames = 30
"#;
    let (search, counts) = gth_core::RamSearch::run_script(&mut core, &script(text), &dir).unwrap();
    assert!(counts[2] < counts[0], "{counts:?}");
    assert_eq!(
        candidates(&search).len(),
        counts[2],
        "every candidate decodes"
    );
}

#[test]
fn ram_search_narrows_on_savestate_pairs() {
    use gth_config::{Location, MemoryId};
    let _serial = serial();
    let dir = TempDir::new("ramsearch-states");
    let mut core = load(None);
    core.run_frames(3, A);
    std::fs::write(dir.join("after.state"), core.serialize().unwrap()).unwrap();
    core.run_frames(2, A);
    std::fs::write(dir.join("before.state"), core.serialize().unwrap()).unwrap();
    core.run_frames(10, A);
    // Like a death: the value drops from `before` (5) to `after` (3).
    let text = r#"
space = "system_ram"
views = ["bcd4"]
[[step]]
state = "before.state"
[[step]]
state = "after.state"
expect = "decreased"
[[step]]
expect = "equals"
value = 3
"#;
    let (search, counts) = gth_core::RamSearch::run_script(&mut core, &script(text), &dir).unwrap();
    // Every window holding byte 3 decreased (5 -> 3, 500 -> 300, ...); only one reads 3.
    assert_eq!(counts, [253, 253, 4, 1]);
    let offset0 = Location::Memory {
        memory: MemoryId::SystemRam,
        offset: 0,
    };
    assert_eq!(candidates(&search), [(offset0, "bcd4".into(), 3)]);

    let missing = text.replace("after.state", "missing.state");
    let error = gth_core::RamSearch::run_script(&mut core, &script(&missing), &dir)
        .err()
        .expect("a missing savestate fails");
    assert!(matches!(error, Error::RamSearch { .. }), "{error}");
    assert!(error.to_string().contains("missing.state"), "{error}");
}

#[test]
fn ram_search_needs_the_memory() {
    let _serial = serial();
    let mut core = load(None);
    let views = ["bcd4".parse().unwrap()];
    let space = gth_config::Space::Memory(gth_config::MemoryId::SaveRam);
    let error = gth_core::RamSearch::new(&mut core, space, &views)
        .err()
        .expect("the test core has no save RAM");
    assert_eq!(
        error.to_string(),
        "RAM search: the core exposes no save_ram"
    );
    let error = gth_core::RamSearch::new(&mut core, space, &[])
        .err()
        .expect("no views");
    assert!(error.to_string().contains("views"), "{error}");

    // A watch longer than the cap fails before running a frame.
    let space = gth_config::Space::Memory(gth_config::MemoryId::SystemRam);
    let search = gth_core::RamSearch::new(&mut core, space, &views).unwrap();
    let half = gth_core::RamSearch::MAX_WATCH_FRAMES / 2 + 1;
    let error = (search.watch(&mut core, &[(A, half), (0, half)], 1)).expect_err("too many frames");
    assert!(error.to_string().contains("watch at most"), "{error}");
    // So does one whose values (candidates times frames) pass the cap.
    let frames = (gth_core::RamSearch::MAX_WATCH_VALUES / search.len() as u64 + 1) as u32;
    assert!(frames <= gth_core::RamSearch::MAX_WATCH_FRAMES);
    let error =
        (search.watch(&mut core, &[(A, frames)], search.len())).expect_err("too many values");
    assert!(error.to_string().contains("values"), "{error}");
    assert_eq!(core.frames_run(), 0);
}

#[test]
fn probe_reports_the_system_info_and_unloads() {
    let _serial = serial();
    let path = gth_test_support::testcore_path();
    let info = Core::probe(path, &std::env::temp_dir()).expect("probe the test core");
    assert_eq!(info.library_name, "gth-testcore");
    assert_eq!(info.library_version, env!("CARGO_PKG_VERSION"));

    let mut core = load(None);
    core.run_frames(1, 0);
    assert_eq!(
        pixels(&core)[WIDTH * 100],
        0x0100,
        "the probe left no state"
    );
    let error = Core::probe(path, Path::new(".")).expect_err("a core is loaded");
    assert!(
        error.to_string().contains("another core is loaded"),
        "{error}"
    );
    drop(core);
    let missing = Core::probe(Path::new("no/such/core.so"), Path::new("."));
    assert!(matches!(missing, Err(Error::CoreLoad { .. })));
    Core::probe(path, Path::new(".")).expect("the failed probe released the claim");
}

/// The test core's area interface (docs/libretro.md, "Named areas"): registered only with its
/// sprites option on, giving its one area by name.
#[test]
fn named_areas_come_from_the_core_s_interface() {
    let _serial = serial();
    let mut core = load(None);
    assert!(!core.has_areas());
    assert!(core.area("gth_testcore sprites").is_none());
    drop(core);

    let mut core = load_with(None, &[("gth_testcore_sprites", "on")]).unwrap();
    assert!(core.has_areas());
    // A count byte and 9 six-byte entries; one marker, the square's, at load.
    let area = core.area("gth_testcore sprites").unwrap();
    assert_eq!((area.len(), area[0]), (55, 1));
    assert!(core.area("gth_testcore sprite").is_none());
    assert!(core.area("nul\0in name").is_none());
    let [first, again] = core
        .areas(["gth_testcore sprites", "gth_testcore sprites"])
        .unwrap();
    assert_eq!(first.as_ptr(), again.as_ptr());
    assert!(core.areas(["gth_testcore sprites", "missing"]).is_none());
}

/// The test core's one control (docs/libretro.md, "Controls"): registered with its areas, it
/// refuses what it doesn't know, and turning it on makes an area appear that a lookup before
/// didn't find.
#[test]
fn controls_come_from_the_core_s_interface() {
    let _serial = serial();
    let mut core = load(None);
    assert_eq!(core.control("owner plane"), None);
    assert!(!core.set_control("owner plane", 1));
    drop(core);

    let mut core = load_with(None, &[("gth_testcore_sprites", "on")]).unwrap();
    let plane = "gth_testcore owner plane";
    assert_eq!(core.control("owner plane"), Some(0));
    assert!(core.area(plane).is_none(), "only on request");
    assert!(!core.set_control("owner plane", 2));
    assert!(!core.set_control("no such control", 1));
    assert!(!core.set_control("nul\0in name", 1));
    assert_eq!(core.control("no such control"), None);
    assert_eq!(core.control("owner plane"), Some(0), "nothing changed");

    assert!(core.set_control("owner plane", 1));
    assert_eq!(core.control("owner plane"), Some(1));
    let not_drawn = core.area(plane).expect("turned on");
    assert!(not_drawn.iter().all(|byte| *byte == 0xFF), "no frame yet");
    core.run_frames(1, 0);
    assert!(core.area(plane).unwrap().contains(&0));
    assert!(core.set_control("owner plane", 0));
    assert!(core.area(plane).is_none());
    drop(core);
    let mut core = load_with(None, &[("gth_testcore_sprites", "on")]).unwrap();
    assert_eq!(core.control("owner plane"), Some(0), "per load");
}

/// The kept previous frame's green: its frame number's low byte.
fn previous_green(core: &Core) -> u32 {
    core.with_frames(|_, previous| {
        let previous = previous.expect("kept");
        assert_eq!((previous.width, previous.height), (WIDTH, HEIGHT));
        let (pixels, _) = previous.data.as_chunks::<4>();
        u32::from_ne_bytes(pixels[WIDTH * 100]) >> 8 & 0xFF
    })
}

fn green(core: &Core) -> u32 {
    pixels(core)[WIDTH * 100] >> 8 & 0xFF
}

#[test]
fn the_previous_frame_is_the_one_before_the_last() {
    let _serial = serial();
    let mut core = load(None);
    assert!(
        core.with_frames(|_, previous| previous.is_none()),
        "off after loading"
    );
    core.run_frames(2, 0);
    core.set_keep_previous_frame(true);
    assert!(core.keeps_previous_frame());
    assert_eq!(
        (previous_green(&core), green(&core)),
        (2, 2),
        "starts as a copy"
    );
    core.run_frames(3, 0);
    assert_eq!((previous_green(&core), green(&core)), (4, 5));
    core.run_frames(1, A);
    assert_eq!((previous_green(&core), green(&core)), (5, 6));
    core.reset();
    assert_eq!(
        (previous_green(&core), green(&core)),
        (0, 0),
        "black after a reset"
    );
    core.run_frames(1, 0);
    assert_eq!((previous_green(&core), green(&core)), (0, 1));
    core.set_keep_previous_frame(false);
    assert!(core.with_frames(|_, previous| previous.is_none()));
    core.run_frames(1, 0);
    assert_eq!(green(&core), 2);
}

#[test]
fn a_duped_frame_is_its_own_previous_frame() {
    let _serial = serial();
    let mut core = load_with(None, &[("gth_testcore_dupe", "on")]).unwrap();
    core.set_keep_previous_frame(true);
    core.run_frames(2, A);
    assert_eq!((previous_green(&core), green(&core)), (1, 2));
    // No button held: the core sends no new frame, so both show frame 2.
    core.run_frames(1, 0);
    assert_eq!((previous_green(&core), green(&core)), (2, 2));
    core.run_frames(1, A);
    assert_eq!((previous_green(&core), green(&core)), (2, 4));
}
