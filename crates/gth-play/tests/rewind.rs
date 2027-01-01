//! gth-play's rewind on the test core (docs/human-play.md, "Rewind"): a drop of the test
//! core's lives byte (docs/libretro.md, "Test core") or the hotkey rewinds the recording,
//! which still verifies as one run, and the rewound frames replay as a clip to the death.

use std::num::NonZeroU32;
use std::path::{Path, PathBuf};
#[cfg(feature = "desktop")]
use std::process::Command;

use gth_config::{GameConfig, RetroButton};
use gth_play::game::GamePaths;
use gth_play::session::{Event, RING_REWINDS, RecordSettings, RewindMode, SNAPSHOT_EVERY, Session};
use gth_record::{BranchMeta, RecorderKind, Recording, Replayer, RewindCause, RewindMeta};
use gth_test_support::{TempDir, games_dir, load_testcore, serial, testcore_game_with};

/// The testcore game, with its lives byte as `lives` when `lives`.
fn game(lives: bool) -> GameConfig {
    let game = testcore_game_with(if lives { &[("lives", 8)] } else { &[] });
    assert_eq!(game.ram.contains_key("lives"), lives);
    game
}

fn session(out: &Path, rewind_frames: u64, lives: bool) -> Session {
    session_of(out, rewind_frames, game(lives))
}

fn session_of(out: &Path, rewind_frames: u64, game: GameConfig) -> Session {
    let core = load_testcore(&game, None);
    let settings = RecordSettings {
        dir: out.to_owned(),
        recorder: RecorderKind::Human,
        player: "test".into(),
        license: "CC0-1.0".into(),
        checks_every: NonZeroU32::new(7).unwrap(),
        core_lock: None,
        rewind_frames,
    };
    Session::new(core, game, "testcore", None, settings)
}

const SELECT: u16 = 1 << 2;
const A: u16 = 1 << 8;
const L: u16 = 1 << 10;

/// Inputs that change the state every frame: moves and score (A), varying with `seed`.
fn mask(frame: u64, seed: u64) -> u16 {
    let a = RetroButton::A.bit();
    let dirs = [
        RetroButton::Right.bit(),
        RetroButton::Down.bit(),
        RetroButton::Left.bit(),
        RetroButton::Up.bit(),
    ];
    let x = frame.wrapping_mul(0x9e37_79b9).wrapping_add(seed);
    dirs[(x >> 3) as usize % 4] | if x & 4 == 0 { a } else { 0 }
}

/// Runs `masks` one frame each and returns the events of automatic rewinds.
fn play(session: &mut Session, masks: impl IntoIterator<Item = u16>) -> Vec<Event> {
    let mut events = Vec::new();
    for buttons in masks {
        assert!(session.run_frame(buttons).unwrap(), "not paused");
        events.extend(session.take_events());
    }
    events
}

fn recording_dir(session: &Session) -> PathBuf {
    session.recording().unwrap().0.to_owned()
}

fn rewound(event: &Event) -> (u64, u64, RewindCause, PathBuf) {
    match event {
        Event::Rewound {
            from,
            to,
            cause,
            clip,
        } => (*from, *to, *cause, clip.clone()),
        other => panic!("not a rewind: {other:?}"),
    }
}

fn name(path: &Path) -> String {
    path.file_name().unwrap().to_str().unwrap().to_owned()
}

/// Replays a recording as `gth-play --verify` does: from its start state, failing on a
/// desync at any check. Returns its frames. No other core may be loaded.
fn verify(dir: &Path) -> u64 {
    let paths = GamePaths {
        games_dir: games_dir(),
        data_dir: std::env::temp_dir(),
        rom_dir: None,
        core: Some(gth_test_support::testcore_path().into()),
    };
    gth_play::game::verify(dir, &paths).unwrap()
}

/// `lives` before the first and after the last frame of a recording's replay.
fn lives_at_ends(dir: &Path) -> (i64, i64) {
    let recording = Recording::open(dir).unwrap();
    let core = load_testcore(&recording.game, None);
    let mut replayer = Replayer::new(recording, core).unwrap();
    let first = replayer.read_ram_vars().unwrap()["lives"];
    replayer.run_to_end().unwrap();
    (first, replayer.read_ram_vars().unwrap()["lives"])
}

#[test]
fn a_lives_drop_rewinds_and_its_clip_replays_to_the_death() {
    let _serial = serial();
    let out = TempDir::new("play-rewind");
    let mut session = session(&out.0, 45, true);
    assert_eq!(session.rewind_mode(), RewindMode::Auto);
    assert!(matches!(
        session.toggle_recording(),
        Ok(Event::RecordingStarted(_))
    ));
    let main = recording_dir(&session);
    // A life, then play to frame 106: no rewind, the count only went up.
    let mut masks: Vec<u16> = vec![SELECT];
    masks.extend((1..106).map(|f| mask(f, 1)));
    assert_eq!(play(&mut session, masks.clone()), []);
    // The death on frame 107: back 45 frames, to 62.
    masks.push(L | mask(106, 1));
    let events = play(&mut session, [L | mask(106, 1)]);
    let [event] = &events[..] else {
        panic!("{events:?}")
    };
    let (from, to, cause, clip) = rewound(event);
    assert_eq!((from, to, cause), (107, 62, RewindCause::Lives));
    assert_eq!(
        session.recording().unwrap().1,
        62,
        "truncated to the branch"
    );
    assert!(session.is_paused(), "a rewind pauses");
    assert!(!session.run_frame(0).unwrap());
    session.toggle_pause();
    // Play on differently from frame 62 (no death this time).
    let after: Vec<u16> = (62..120).map(|f| mask(f, 2)).collect();
    assert_eq!(play(&mut session, after.clone()), []);
    assert_eq!(session.close().unwrap(), Some(main.clone()));
    drop(session);

    let recording = Recording::open(&main).unwrap();
    assert_eq!(
        recording.meta.rewind,
        [RewindMeta {
            frame: 62,
            cause: RewindCause::Lives,
            clip: name(&clip),
        }]
    );
    assert_eq!(recording.meta.branch, None);
    let spliced: Vec<u16> = masks[..62].iter().chain(&after).copied().collect();
    let logged: Vec<u16> = recording.inputs.iter().map(|i| i.buttons).collect();
    assert_eq!(logged, spliced);
    assert_eq!(verify(&main), 62 + 58);

    let clip_recording = Recording::open(&clip).unwrap();
    assert_eq!(
        clip_recording.meta.branch,
        Some(BranchMeta {
            parent: name(&main),
            frame: 62,
            cause: RewindCause::Lives,
        })
    );
    assert_eq!(clip_recording.meta.rewind, []);
    let clip_inputs: Vec<u16> = clip_recording.inputs.iter().map(|i| i.buttons).collect();
    assert_eq!(clip_inputs, masks[62..107], "the frames up to the death");
    assert!(name(&clip).starts_with(name(&main).trim_end_matches(".gthrec")));
    assert_eq!(verify(&clip), 45);
    assert_eq!(lives_at_ends(&clip), (1, 0), "the clip ends on the death");

    // Its start state is the main recording's, replayed to the branch frame.
    let core = load_testcore(&recording.game, None);
    let mut replayer = Replayer::new(recording, core).unwrap();
    for _ in 0..62 {
        replayer.run_frame().unwrap();
    }
    let ram = replayer.read_ram_vars().unwrap();
    drop(replayer);
    let mut core = load_testcore(&clip_recording.game, None);
    core.unserialize(&clip_recording.start_state).unwrap();
    assert_eq!(core.read_ram_vars(&clip_recording.game.ram).unwrap(), ram);
}

/// The test core's lives byte wraps when Select is held at 255, as power-on RAM the game
/// clears does (Zanac's `lives` goes 255 to 0 on its fifth frame): no death, so no rewind,
/// else that recording rewinds to its start on every resume (`lost_a_life`).
#[test]
fn a_drop_of_more_than_one_life_does_not_rewind() {
    let _serial = serial();
    let out = TempDir::new("play-rewind");
    let mut session = session(&out.0, 45, true);
    session.toggle_recording().unwrap();
    // 255 lives, then the wrap to 0: no rewind.
    assert_eq!(play(&mut session, vec![SELECT; 256]), []);
    // A real death still rewinds.
    assert_eq!(play(&mut session, [SELECT, SELECT]), []);
    let events = play(&mut session, [L]);
    let [event] = &events[..] else {
        panic!("{events:?}")
    };
    assert_eq!(rewound(event).2, RewindCause::Lives);
    session.close().unwrap();
}

/// With a `playing` variable, a life lost while it isn't 1 doesn't rewind. The test core
/// has no play flag, so the score's last byte stands in: 1 after one frame of A.
#[test]
fn a_life_lost_outside_play_does_not_rewind() {
    let _serial = serial();
    let out = TempDir::new("play-rewind");
    let mut session = session_of(
        &out.0,
        45,
        testcore_game_with(&[("lives", 8), ("playing", 3)]),
    );
    assert_eq!(session.rewind_mode(), RewindMode::Auto);
    session.toggle_recording().unwrap();
    // Two lives and one lost with `playing` 0: no rewind.
    assert_eq!(play(&mut session, [SELECT, SELECT, 0, L, 0]), []);
    // `playing` 1, and the last life lost: a rewind.
    assert_eq!(play(&mut session, [A, 0]), []);
    let events = play(&mut session, [L]);
    let [event] = &events[..] else {
        panic!("{events:?}")
    };
    assert_eq!(rewound(event).2, RewindCause::Lives);
    session.close().unwrap();
}

/// An ending that puts `lives` to 0 on the last ship doesn't rewind, and the recording goes
/// on; a last ship lost in a second loop, where `cleared` is still 1, does. The score's last
/// byte stands in for the game: an ending at 1, a second loop from 2.
#[test]
fn an_ending_does_not_rewind() {
    let _serial = serial();
    let out = TempDir::new("play-rewind");
    let text = testcore_game_with(&[("lives", 8), ("points", 3)]).to_toml();
    let vars = "[ram.playing]\nsum = [{ when = \"points < 9\" }]\n\
                [ram.game_over]\nsum = [{ when = \"points > 1 && lives == 0\" }]\n\
                [ram.cleared]\nsum = [{ when = \"points > 0\" }]\n\n";
    let text = text.replacen("[episode]", &format!("{vars}[episode]"), 1);
    let mut session = session_of(&out.0, 45, GameConfig::parse(&text, "ending").unwrap());
    assert_eq!(session.rewind_mode(), RewindMode::Auto);
    session.toggle_recording().unwrap();
    assert_eq!(play(&mut session, [SELECT, A, 0]), []);
    assert_eq!(session.watch().cleared, Some(1));
    assert_eq!(play(&mut session, [L, 0]), []);
    assert_eq!(session.watch().lives, Some(0));
    assert_eq!(session.recording().unwrap().1, 5);
    // The second loop, with a ship again.
    assert_eq!(play(&mut session, [SELECT, A, 0]), []);
    assert_eq!(session.watch().cleared, Some(1));
    let events = play(&mut session, [L]);
    let [event] = &events[..] else {
        panic!("{events:?}")
    };
    assert_eq!(rewound(event).2, RewindCause::Lives);
    session.close().unwrap();
}

/// `Session::watch` reads what the session counts deaths from, recording or not: the
/// game's `lives`, `playing`, `game_over` and `cleared` when the core can read them all, and nothing
/// when it can't (manual rewinds only).
#[test]
fn watch_reads_the_variables_deaths_count_from() {
    let _serial = serial();
    let out = TempDir::new("play-rewind");
    let mut session = session_of(
        &out.0,
        45,
        testcore_game_with(&[("lives", 8), ("playing", 3), ("game_over", 3)]),
    );
    assert!(session.watches_playing());
    play(&mut session, [SELECT, SELECT, A]);
    let watch = session.watch();
    assert_eq!(
        (watch.lives, watch.playing, watch.game_over),
        (Some(2), Some(1), Some(1))
    );
    session.close().unwrap();
    drop(session);

    // A `playing`, `game_over` or `cleared` the core can't read: nothing is watched.
    for name in ["playing", "game_over", "cleared"] {
        let mut session = session_of(
            &out.0,
            45,
            testcore_game_with(&[("lives", 8), (name, 4096)]),
        );
        assert!(
            matches!(session.rewind_mode(), RewindMode::ManualOnly(_)),
            "{name}"
        );
        assert!(!session.watches_playing());
        play(&mut session, [SELECT]);
        assert_eq!(session.watch(), Default::default(), "{name}");
        session.close().unwrap();
    }
}

/// `lives` and `playing` as sums: the session reads the variables they add up, so a death
/// counts as with plain ones, and one it can't read stops automatic rewinds.
#[test]
fn a_death_counts_through_sums() {
    let _serial = serial();
    let out = TempDir::new("play-rewind");
    let game = |spares: u32| {
        let text = testcore_game_with(&[("spares", spares), ("last", 3)]).to_toml();
        let sums = "[ram.lives]\nsum = [{ var = \"spares\" }, { when = \"last < 2\" }]\n\
                    [ram.playing]\nsum = [{ when = \"last > 0 && last < 3\" }]\n\n";
        let text = text.replacen("[episode]", &format!("{sums}[episode]"), 1);
        GameConfig::parse(&text, "sums").unwrap()
    };
    let mut session = session_of(&out.0, 45, game(8));
    assert_eq!(session.rewind_mode(), RewindMode::Auto);
    assert!(session.watches_playing());
    session.toggle_recording().unwrap();
    // One spare, then score 1: `playing` turns 1, `lives` (spare and ship) stays 2.
    assert_eq!(play(&mut session, [SELECT, A, 0]), []);
    assert_eq!(
        (session.watch().lives, session.watch().playing),
        (Some(2), Some(1))
    );
    // Score 2: the ship's term stops counting, so `lives` falls with no spare lost.
    let events = play(&mut session, [A]);
    let [event] = &events[..] else {
        panic!("{events:?}")
    };
    assert_eq!(rewound(event).2, RewindCause::Lives);
    session.close().unwrap();
    drop(session);

    let mut session = session_of(&out.0, 45, game(4096));
    assert!(matches!(session.rewind_mode(), RewindMode::ManualOnly(why)
            if why.contains("`lives`") && why.contains("variable spares")));
    session.close().unwrap();
}

// Runs the gth-play binary, which needs the desktop feature.
#[cfg(feature = "desktop")]
#[test]
fn the_hotkey_rewinds_a_game_without_lives_and_the_cli_verifies_it() {
    let _serial = serial();
    let out = TempDir::new("play-rewind");
    let mut session = session(&out.0, 45, false);
    assert!(matches!(session.rewind_mode(), RewindMode::ManualOnly(why) if why.contains("lives")));
    assert!(session.rewind().unwrap_err().contains("not recording"));
    session.toggle_recording().unwrap();
    let main = recording_dir(&session);
    // Select then L would be a death with a lives variable; here it's nothing.
    let masks: Vec<u16> = [SELECT, L]
        .into_iter()
        .chain((2..100).map(|f| mask(f, 3)))
        .collect();
    assert_eq!(play(&mut session, masks.clone()), []);
    let (from, to, cause, clip) = rewound(&session.rewind().unwrap());
    assert_eq!((from, to, cause), (100, 55, RewindCause::Manual));
    assert!(session.is_paused());
    session.toggle_pause();
    play(&mut session, (55..90).map(|f| mask(f, 4)));
    session.close().unwrap();
    drop(session);

    let recording = Recording::open(&clip).unwrap();
    assert_eq!(recording.meta.branch.unwrap().cause, RewindCause::Manual);
    assert_eq!(verify(&clip), 45);
    let output = Command::new(env!("CARGO_BIN_EXE_gth-play"))
        .arg("--verify")
        .arg(&main)
        .arg("--data-dir")
        .arg(&out.0)
        .arg("--core")
        .arg(gth_test_support::testcore_path())
        .output()
        .unwrap();
    let stdout = String::from_utf8_lossy(&output.stdout);
    assert!(
        output.status.success() && stdout.contains("90 frames replayed, no desync"),
        "{stdout}{}",
        String::from_utf8_lossy(&output.stderr)
    );
}

#[test]
fn a_rewind_stops_at_the_recording_start() {
    let _serial = serial();
    let out = TempDir::new("play-rewind");
    let mut session = session(&out.0, 45, true);
    session.toggle_recording().unwrap();
    let main = recording_dir(&session);
    play(&mut session, (0..20).map(|f| mask(f, 5)));
    let (from, to, _, clip) = rewound(&session.rewind().unwrap());
    assert_eq!((from, to), (20, 0));
    assert_eq!(session.recording().unwrap().1, 0);
    let error = session.rewind().unwrap_err();
    assert!(error.contains("nothing to rewind"), "{error}");
    session.toggle_pause();
    play(&mut session, (0..10).map(|f| mask(f, 6)));
    session.close().unwrap();
    drop(session);
    assert_eq!(verify(&main), 10);
    assert_eq!(verify(&clip), 20);
    assert_eq!(
        Recording::open(&clip).unwrap().meta.branch.unwrap().frame,
        0
    );
}

#[test]
fn a_second_death_inside_the_window_rewinds_past_the_first_branch() {
    let _serial = serial();
    let out = TempDir::new("play-rewind");
    let mut session = session(&out.0, 45, true);
    session.toggle_recording().unwrap();
    let main = recording_dir(&session);
    let mut first: Vec<u16> = vec![SELECT, SELECT];
    first.extend((2..99).map(|f| mask(f, 7)));
    first.push(L);
    let events = play(&mut session, first);
    let (from, to, _, clip1) = rewound(&events[0]);
    assert_eq!((events.len(), from, to), (1, 100, 55));
    session.toggle_pause();
    // Ten frames on, the second life goes: back to 21, before the first branch.
    let mut second: Vec<u16> = (55..65).map(|f| mask(f, 8)).collect();
    second.push(L);
    let events = play(&mut session, second);
    let (from, to, _, clip2) = rewound(&events[0]);
    assert_eq!((events.len(), from, to), (1, 66, 21));
    session.toggle_pause();
    play(&mut session, (21..80).map(|f| mask(f, 9)));
    session.close().unwrap();
    drop(session);

    let recording = Recording::open(&main).unwrap();
    assert_eq!(
        recording.meta.rewind,
        [RewindMeta {
            frame: 21,
            cause: RewindCause::Lives,
            clip: name(&clip2),
        }],
        "the first rewind's frame left the timeline"
    );
    assert_eq!(verify(&main), 80);
    // Both clips stay; the first is labelled with a frame of the replaced timeline.
    assert_ne!(clip1, clip2);
    assert_eq!(
        Recording::open(&clip1).unwrap().meta.branch.unwrap().frame,
        55
    );
    assert_eq!(verify(&clip1), 45);
    assert_eq!(lives_at_ends(&clip1), (2, 1));
    assert_eq!(verify(&clip2), 45);
    // The first death was rewound away, so the second costs the second of two lives too.
    assert_eq!(lives_at_ends(&clip2), (2, 1));

    // A rerecord keeps the labels of the rewinds and the clip's branch, and verifies.
    let paths = GamePaths {
        games_dir: games_dir(),
        data_dir: std::env::temp_dir(),
        rom_dir: None,
        core: Some(gth_test_support::testcore_path().into()),
    };
    let rerecords = out.0.join("rerecords");
    for dir in [&main, &clip1] {
        let made = gth_play::game::rerecord(dir, &rerecords, &paths, "test", "CC0-1.0").unwrap();
        assert_eq!(made, rerecords.join(name(dir)));
        let (original, again) = (
            Recording::open(dir).unwrap(),
            Recording::open(&made).unwrap(),
        );
        assert_eq!(again.inputs, original.inputs);
        assert_eq!(again.meta.rewind, original.meta.rewind);
        assert_eq!(again.meta.branch, original.meta.branch);
        assert_eq!(verify(&made), original.meta.frames);
    }
}

/// A death one frame past the rewind window branches at frame 1, which only the start
/// savestate precedes by less than 1 + settle_frames: that savestate serves it, as the
/// recording began from the same settled load.
#[test]
fn a_death_just_past_the_window_rewinds_to_frame_one_from_the_start_state() {
    let _serial = serial();
    let out = TempDir::new("play-rewind");
    let rewind = 45;
    let mut session = session(&out.0, rewind, true);
    session.toggle_recording().unwrap();
    let main = recording_dir(&session);
    let mut masks: Vec<u16> = vec![SELECT, SELECT];
    masks.extend((2..rewind).map(|f| mask(f, 13)));
    masks.push(L);
    let events = play(&mut session, masks);
    let (from, to, cause, clip) = rewound(&events[0]);
    assert_eq!(
        (events.len(), from, to, cause),
        (1, rewind + 1, 1, RewindCause::Lives)
    );
    assert_eq!(session.recording().unwrap().1, 1);
    session.toggle_pause();
    play(&mut session, (1..60).map(|f| mask(f, 14)));
    session.close().unwrap();
    drop(session);
    assert_eq!(verify(&main), 60);
    assert_eq!(verify(&clip), rewind);
    assert_eq!(
        Recording::open(&clip).unwrap().meta.branch.unwrap().frame,
        1
    );
    // From frame 1, after the first Select: the second adds a life, L takes it.
    assert_eq!(lives_at_ends(&clip), (1, 1));
}

#[test]
fn rewinds_stop_at_the_oldest_savestate_in_the_ring() {
    let _serial = serial();
    let out = TempDir::new("play-rewind");
    let rewind = 40;
    let mut session = session(&out.0, rewind, false);
    session.toggle_recording().unwrap();
    let main = recording_dir(&session);
    play(&mut session, (0..300).map(|f| mask(f, 10)));
    // The ring keeps RING_REWINDS rewinds and one more savestate: 7, from frame 120.
    let depth = (RING_REWINDS * rewind).div_ceil(SNAPSHOT_EVERY) + 1;
    let oldest = 300 - (depth - 1) * SNAPSHOT_EVERY;
    assert_eq!(oldest, 120);
    let mut rewinds = Vec::new();
    while let Ok(event) = session.rewind() {
        let (from, to, _, _) = rewound(&event);
        rewinds.push((from, to));
    }
    assert_eq!(
        rewinds,
        [
            (300, 260),
            (260, 220),
            (220, 180),
            (180, 140),
            (140, oldest + 2)
        ],
        "1 + settle_frames past the oldest savestate, so the frame there is the recording's"
    );
    session.toggle_pause();
    play(&mut session, (0..30).map(|f| mask(f, 11)));
    session.close().unwrap();
    drop(session);
    let recording = Recording::open(&main).unwrap();
    assert_eq!(recording.meta.rewind.len(), 1);
    assert_eq!(recording.meta.rewind[0].frame, oldest + 2);
    assert_eq!(verify(&main), oldest + 2 + 30);
}

/// Finishing right after a rewind checks the frame shown at the branch, which the core
/// must have drawn, not a cleared picture from a loaded savestate: 122 isn't a multiple of
/// 7, so the final check holds the picture's hash.
#[test]
fn a_recording_finished_at_the_oldest_reachable_frame_verifies() {
    let _serial = serial();
    let out = TempDir::new("play-rewind");
    let mut session = session(&out.0, 40, false);
    session.toggle_recording().unwrap();
    let main = recording_dir(&session);
    play(&mut session, (0..300).map(|f| mask(f, 12)));
    while session.rewind().is_ok() {}
    // The oldest savestate is at 120, and a seek replays 1 + settle_frames (1) after it.
    assert_eq!(session.recording().unwrap().1, 122);
    session.close().unwrap();
    drop(session);
    assert_eq!(verify(&main), 122);
}

/// A clip that can't be made leaves play where it was: the death frame's picture redrawn,
/// so finishing there verifies, and the directory in the clip's way untouched.
#[test]
fn a_failed_automatic_rewind_warns_and_play_goes_on() {
    let _serial = serial();
    let out = TempDir::new("play-rewind");
    let mut session = session(&out.0, 45, true);
    session.toggle_recording().unwrap();
    let main = recording_dir(&session);
    let stem = name(&main);
    let taken = out.0.join(format!(
        "{}-rewind-001.gthrec",
        stem.trim_end_matches(".gthrec")
    ));
    std::fs::create_dir(&taken).unwrap();
    std::fs::write(taken.join("mine"), "not the player's").unwrap();
    let mut masks: Vec<u16> = vec![SELECT];
    masks.extend((1..99).map(|f| mask(f, 13)));
    masks.push(L);
    let events = play(&mut session, masks);
    let [Event::Warning(warning)] = &events[..] else {
        panic!("{events:?}")
    };
    assert!(warning.contains("play goes on"), "{warning}");
    assert!(!session.is_paused());
    assert_eq!(session.recording().unwrap().1, 100, "not rewound");
    session.close().unwrap();
    drop(session);
    assert!(taken.join("mine").exists());
    assert_eq!(verify(&main), 100);
}
