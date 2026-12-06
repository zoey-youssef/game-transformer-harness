//! Pins the ROM sweep's copy of the variables `Session` watches for deaths
//! (`examples/rom_sweep/watch.rs`, docs/testing.md "ROM sweep") to `Session` itself: on the
//! test core, for each kind of game the selection tells apart, the first death the sweep
//! counts is the frame of `Session`'s first automatic rewind. `Session` keeps its selection
//! private, so this compares behaviour.

#[path = "../examples/rom_sweep/watch.rs"]
#[allow(dead_code)]
mod watch;

use std::num::NonZeroU32;
use std::path::{Path, PathBuf};

use gth_config::{GameConfig, RetroButton};
use gth_core::Core;
use gth_play::session::{Event, RecordSettings, RewindMode, Session, lost_a_life};
use gth_record::{RecorderKind, RewindCause};
use watch::Watcher;

/// The testcore game with these one-byte `le` variables of its system RAM (as
/// gth-play's tests/rewind.rs makes them).
fn game_with(vars: &[(&str, u32)]) -> GameConfig {
    let path = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../games/testcore/game.toml");
    let text = std::fs::read_to_string(path).unwrap();
    let vars: String = vars
        .iter()
        .map(|(name, offset)| {
            format!(
                "[ram.{name}]\nmemory = \"system_ram\"\noffset = {offset}\nsize = 1\n\
                 encoding = \"le\"\n\n"
            )
        })
        .collect();
    let text = text.replace("[episode]", &format!("{vars}[episode]"));
    GameConfig::parse(&text, "testcore").unwrap()
}

fn core(game: &GameConfig) -> Core {
    Core::load(
        gth_test_support::testcore_path(),
        None,
        &std::env::temp_dir(),
        &game.core_options,
        game.settle_frames,
    )
    .unwrap()
}

/// The frame of `Session`'s first automatic rewind over `masks` (recording, as the
/// players do), and its rewind mode.
fn session_death(game: &GameConfig, masks: &[u16], out: &Path) -> (Option<u64>, RewindMode) {
    let settings = RecordSettings {
        dir: out.to_owned(),
        recorder: RecorderKind::Human,
        player: "test".into(),
        license: "CC0-1.0".into(),
        checks_every: NonZeroU32::new(7).unwrap(),
        core_lock: None,
        rewind_frames: 45,
    };
    let mut session = Session::new(core(game), game.clone(), "testcore", None, settings);
    let mode = session.rewind_mode();
    session.toggle_recording().unwrap();
    for &buttons in masks {
        assert!(session.run_frame(buttons).unwrap(), "not paused");
        for event in session.take_events() {
            if let Event::Rewound {
                from,
                cause: RewindCause::Lives,
                ..
            } = event
            {
                return (Some(from), mode);
            }
        }
    }
    (None, mode)
}

/// The first frame the sweep counts a death at over `masks`, and whether it would rewind
/// automatically.
fn sweep_death(game: &GameConfig, masks: &[u16], auto_rewind: bool) -> Option<u64> {
    let mut core = core(game);
    let watcher = Watcher::new(game, auto_rewind);
    let mut before = watcher.read(&mut core);
    for (frame, &buttons) in (1..).zip(masks) {
        core.run_frames(1, buttons);
        let after = watcher.read(&mut core);
        if lost_a_life(before, after, watcher.watches_playing()) {
            return Some(frame);
        }
        before = after;
    }
    None
}

#[test]
fn the_sweep_counts_the_deaths_session_rewinds_on() {
    // One core per process: this test runs its cases one after another.
    let (select, a, l) = (
        RetroButton::Select.bit(),
        RetroButton::A.bit(),
        RetroButton::L.bit(),
    );
    // The test core: Select adds a life (byte 8), L takes one; byte 3 (the score's last)
    // reads 1 after one frame of A, standing in for `playing` and `game_over`
    // (docs/libretro.md, "Test core").
    let masks = [select, select, 0, l, 0, a, 0, l, 0, select, l, 0];
    let cases: [(&str, &[(&str, u32)]); 8] = [
        ("lives only", &[("lives", 8)]),
        ("lives and playing", &[("lives", 8), ("playing", 3)]),
        ("lives and game_over", &[("lives", 8), ("game_over", 3)]),
        // Byte 9 stays 0: only `game_over` can count a death.
        ("game_over, steady lives", &[("lives", 9), ("game_over", 3)]),
        // A `playing` the core can't read: manual rewinds only.
        ("unreadable playing", &[("lives", 8), ("playing", 4096)]),
        ("no lives", &[("playing", 3)]),
        // Without readable `lives` nothing is watched, so `game_over` going to 1 under A
        // (frame 6) counts no death.
        (
            "game_over, unreadable lives",
            &[("lives", 4096), ("game_over", 3)],
        ),
        ("game_over, no lives", &[("game_over", 3)]),
    ];
    let out = std::env::temp_dir().join(format!("gth-rom-sweep-watch-{}", std::process::id()));
    let mut deaths = Vec::new();
    for (name, vars) in cases {
        let game = game_with(vars);
        let _ = std::fs::remove_dir_all(&out);
        std::fs::create_dir_all(&out).unwrap();
        let (want, mode) = session_death(&game, &masks, &PathBuf::from(&out));
        let got = sweep_death(&game, &masks, mode == RewindMode::Auto);
        assert_eq!(
            got, want,
            "{name}: the sweep's death frame vs Session's rewind"
        );
        deaths.push(got);
    }
    let _ = std::fs::remove_dir_all(&out);
    // The cases tell the selection apart: lives alone at the first L, in play only at the
    // second, game_over going to 1 under A, and none without readable lives.
    assert_eq!(
        deaths,
        [Some(4), Some(8), Some(4), Some(6), None, None, None, None]
    );
}
