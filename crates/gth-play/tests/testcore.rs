//! gth-play on the test core (docs/libretro.md, "Test core"): the headless smoke replays
//! without desync, `gth-verify` verifies and rerecords it, the session's hotkeys keep
//! recordings whole, and the latency probe sees a press on the frame it is pressed.

use std::num::NonZeroU32;
use std::path::{Path, PathBuf};
use std::process::Command;

use gth_config::{CoreLock, CoresLock, RetroButton};
use gth_play::session::{Event, RecordSettings, Session};
use gth_play::{latency, smoke};
use gth_record::{RecorderKind, Recording, Replayer};
use gth_test_support::{TempDir, games_dir, load_testcore, serial, testcore_game};

#[test]
fn headless_smoke_replays_without_desync() {
    let _serial = serial();
    let out = TempDir::new("play-test");
    // Through the gth-play binary (feature `desktop`), else the library.
    #[cfg(feature = "desktop")]
    let dir = {
        let output = Command::new(env!("CARGO_BIN_EXE_gth-play"))
            .arg("--headless-smoke")
            .arg("--core")
            .arg(gth_test_support::testcore_path())
            .arg("--games-dir")
            .arg(games_dir())
            .arg("--out")
            .arg(&out.0)
            .output()
            .unwrap();
        assert!(
            output.status.success(),
            "{}",
            String::from_utf8_lossy(&output.stderr)
        );
        PathBuf::from(String::from_utf8(output.stdout).unwrap().trim())
    };
    #[cfg(not(feature = "desktop"))]
    let dir = smoke::run(gth_test_support::testcore_path(), &games_dir(), &out.0).unwrap();
    assert!(dir.starts_with(&out.0));
    let name = dir.file_name().unwrap().to_str().unwrap();
    assert!(name.starts_with("testcore-"), "{name}");
    number(&dir); // asserts the name ends in a 4-digit number

    let recording = Recording::open(&dir).unwrap();
    assert_eq!(recording.meta.frames, u64::from(smoke::FRAMES));
    assert_eq!(
        recording.meta.steps,
        u64::from(smoke::FRAMES),
        "frameskip 1"
    );
    assert_eq!(recording.meta.recorder, RecorderKind::Scripted);
    assert_eq!(recording.meta.harness["version"], env!("CARGO_PKG_VERSION"));
    let masks: Vec<u16> = recording.inputs.iter().map(|i| i.buttons).collect();
    let expected: Vec<u16> = (0..smoke::FRAMES).map(smoke::smoke_mask).collect();
    assert_eq!(
        masks, expected,
        "no frame added by the mid-recording hotkeys"
    );
    assert!(
        expected
            .iter()
            .all(|m| m & 0x30 != 0x30 && m & 0xc0 != 0xc0),
        "opposite directions never stored"
    );
    let directions: std::collections::BTreeSet<u16> = expected.iter().map(|m| m & 0xf0).collect();
    assert_eq!(
        directions.len(),
        9,
        "all 8 directions and neutral: {directions:?}"
    );

    let mut replayer = Replayer::new(recording, load_testcore(&testcore_game(), None)).unwrap();
    assert_eq!(replayer.run_to_end().unwrap(), u64::from(smoke::FRAMES));

    // `--verify` does the same from the command line.
    #[cfg(feature = "desktop")]
    {
        let output = Command::new(env!("CARGO_BIN_EXE_gth-play"))
            .arg("--verify")
            .arg(&dir)
            .arg("--data-dir")
            .arg(&out.0)
            .arg("--core")
            .arg(gth_test_support::testcore_path())
            .output()
            .unwrap();
        assert!(
            output.status.success(),
            "{}",
            String::from_utf8_lossy(&output.stderr)
        );
        let stdout = String::from_utf8(output.stdout).unwrap();
        assert!(
            stdout.contains("600 frames replayed, no desync"),
            "{stdout}"
        );
    }
}

/// Runs `gth-verify` with `args`; returns its exit code and stderr.
fn gth_verify(args: &[&std::ffi::OsStr]) -> (Option<i32>, String) {
    let output = Command::new(env!("CARGO_BIN_EXE_gth-verify"))
        .args(args)
        .output()
        .unwrap();
    (
        output.status.code(),
        String::from_utf8_lossy(&output.stderr).into_owned(),
    )
}

/// Flips A in frame `frame`'s mask (1-based) of the recording in `dir`.
fn tamper(dir: &Path, frame: usize) {
    let file = dir.join("inputs.bin");
    let mut data = zstd::decode_all(std::fs::read(&file).unwrap().as_slice()).unwrap();
    let at = 8 + 3 * (frame - 1);
    let buttons = u16::from_le_bytes([data[at], data[at + 1]]) ^ RetroButton::A.bit();
    data[at..at + 2].copy_from_slice(&buttons.to_le_bytes());
    std::fs::write(&file, zstd::encode_all(data.as_slice(), 3).unwrap()).unwrap();
}

#[test]
fn gth_verify_rerecords_the_smoke_with_the_same_inputs() {
    let _serial = serial();
    let out = TempDir::new("play-test");
    let dir = smoke::run(
        gth_test_support::testcore_path(),
        &games_dir(),
        &out.0.join("smoke"),
    )
    .unwrap();
    let name = dir.file_name().unwrap();
    let core = gth_test_support::testcore_path().as_os_str();
    let data = out.0.as_os_str();
    let rerecords = out.0.join("rerecords");
    let rerecord = |from: &Path| {
        gth_verify(&[
            "--rerecord".as_ref(),
            from.as_os_str(),
            "--out".as_ref(),
            rerecords.as_os_str(),
            "--data-dir".as_ref(),
            data,
            "--core".as_ref(),
            core,
            "--player".as_ref(),
            "tester".as_ref(),
            "--license".as_ref(),
            "CC0-1.0".as_ref(),
        ])
    };
    assert_eq!(rerecord(&dir), (Some(0), String::new()));
    let made = rerecords.join(name);
    let (original, again) = (
        Recording::open(&dir).unwrap(),
        Recording::open(&made).unwrap(),
    );
    assert_eq!(
        std::fs::read(made.join("inputs.bin")).unwrap(),
        std::fs::read(dir.join("inputs.bin")).unwrap(),
        "the same masks and steps"
    );
    assert_eq!(again.checks, original.checks, "the same emulation");
    assert_eq!(again.meta.recorder, RecorderKind::Scripted);
    assert_eq!(
        again.meta.player,
        format!("tester, rerecord of {}", name.to_str().unwrap())
    );
    assert_eq!(again.meta.license, "CC0-1.0");
    assert_eq!(
        (
            again.meta.checks_every,
            again.meta.steps,
            again.meta.core.lock.as_ref()
        ),
        (original.meta.checks_every, original.meta.steps, None)
    );
    let verify = |dir: &Path| {
        gth_verify(&[
            "--verify".as_ref(),
            dir.as_os_str(),
            "--data-dir".as_ref(),
            data,
            "--core".as_ref(),
            core,
        ])
    };
    assert_eq!(verify(&made), (Some(0), String::new()));

    // A second rerecord into the same place is refused, and the first is kept.
    let (code, stderr) = rerecord(&dir);
    assert_eq!(code, Some(2), "{stderr}");
    assert!(Recording::open(&made).is_ok());

    // A replay that differs exits 1: verify names the frames, rerecord keeps its recording.
    tamper(&dir, 100);
    let (code, stderr) = verify(&dir);
    assert_eq!(code, Some(1), "{stderr}");
    assert!(stderr.contains("between frames 61 and 120"), "{stderr}");
    std::fs::remove_dir_all(&made).unwrap();
    let (code, stderr) = rerecord(&dir);
    assert_eq!(code, Some(1), "{stderr}");
    assert!(stderr.contains("in 61..=120"), "{stderr}");
    assert!(Recording::open(&made).is_ok(), "kept");

    // Anything else exits 2.
    let (code, stderr) = verify(&out.0.join("missing.gthrec"));
    assert_eq!(code, Some(2), "{stderr}");
    let (code, stderr) = gth_verify(&["--rerecord".as_ref(), dir.as_os_str()]);
    assert_eq!(code, Some(2), "{stderr}");
    assert!(stderr.contains("--out is required"), "{stderr}");
    let (code, stderr) = gth_verify(&["--play".as_ref()]);
    assert_eq!(code, Some(2), "{stderr}");
}

/// A recording's number, `<n>` in `<game>-<time>-<pid>-<nnnn>.gthrec`. Numbers count the
/// process's recordings, so they depend on which tests ran before.
fn number(dir: &Path) -> u32 {
    let name = dir.file_name().unwrap().to_str().unwrap();
    let digits = name
        .strip_suffix(".gthrec")
        .unwrap()
        .rsplit('-')
        .next()
        .unwrap();
    assert_eq!(digits.len(), 4, "{name}");
    digits.parse().unwrap()
}

fn settings(out: &Path, core_lock: Option<CoreLock>, rewind_frames: u64) -> RecordSettings {
    RecordSettings {
        dir: out.to_owned(),
        recorder: RecorderKind::Human,
        player: "test".into(),
        license: "CC0-1.0".into(),
        checks_every: NonZeroU32::new(7).unwrap(),
        core_lock,
        rewind_frames,
    }
}

fn session(out: &Path, core_lock: Option<CoreLock>) -> Session {
    Session::new(
        load_testcore(&testcore_game(), None),
        testcore_game(),
        "testcore",
        None,
        settings(out, core_lock, 0),
    )
}

#[test]
fn sessions_in_one_process_never_reuse_a_recording_name() {
    let _serial = serial();
    let out = TempDir::new("play-test");
    // Two sessions one after the other, as the Android app closes a game and opens it
    // again: their first recordings start well within one second, so only the number
    // tells them apart.
    let mut dirs = Vec::new();
    for _ in 0..2 {
        let mut session = session(&out.0, None);
        let Event::RecordingStarted(dir) = session.toggle_recording().unwrap() else {
            panic!("started");
        };
        session.run_frame(0).unwrap();
        assert_eq!(session.close().unwrap(), Some(dir.clone()));
        dirs.push(dir);
    }
    assert_ne!(dirs[0], dirs[1]);
    assert_eq!(number(&dirs[1]), number(&dirs[0]) + 1);
}

#[test]
fn session_hotkeys_keep_recordings_whole() {
    let _serial = serial();
    let out = TempDir::new("play-test");
    let mut session = session(&out.0, None);
    let a = RetroButton::A.bit();

    assert!(
        session
            .load_state()
            .unwrap_err()
            .contains("no state saved yet")
    );
    for _ in 0..10 {
        assert!(session.run_frame(RetroButton::Right.bit()).unwrap());
    }
    let Event::StateSaved(state_file) = session.save_state().unwrap() else {
        panic!("saved");
    };
    assert_eq!(state_file, out.0.join("testcore.state"));
    let Event::RecordingStarted(first) = session.toggle_recording().unwrap() else {
        panic!("started");
    };
    for _ in 0..20 {
        session.run_frame(a).unwrap();
    }
    assert_eq!(session.toggle_pause(), Event::Paused(true));
    assert!(!session.run_frame(a).unwrap(), "no frame while paused");
    assert_eq!(session.toggle_pause(), Event::Paused(false));
    session.run_frame(0).unwrap();
    assert_eq!(session.recording().unwrap().1, 21);
    // Loading a state finishes the recording first: it can't hold the jump.
    let events = session.load_state().unwrap();
    assert_eq!(
        events,
        [Event::RecordingFinished(first.clone()), Event::StateLoaded]
    );
    assert!(session.recording().is_none());
    let recording = Recording::open(&first).unwrap();
    assert_eq!(recording.meta.frames, 21);
    assert_eq!(recording.meta.recorder, RecorderKind::Human);
    assert_eq!(recording.meta.player, "test");
    assert_eq!(recording.inputs[0].buttons, a);
    assert_eq!(recording.inputs[20].buttons, 0);

    // A second recording from the loaded state gets the next number, and close finishes it.
    let Event::RecordingStarted(second) = session.toggle_recording().unwrap() else {
        panic!("started");
    };
    assert_eq!(number(&second), number(&first) + 1);
    session.run_frame(a).unwrap();
    assert_eq!(session.close().unwrap(), Some(second.clone()));
    assert_eq!(session.close().unwrap(), None);
    // The slot is the state saved before the first recording, which is where both start.
    let start = Recording::open(&second).unwrap().start_state;
    assert_eq!(start, recording.start_state);
    assert_eq!(std::fs::read(&state_file).unwrap(), start);

    drop(session);
    for dir in [first, second] {
        let mut replayer = Replayer::new(
            Recording::open(&dir).unwrap(),
            load_testcore(&testcore_game(), None),
        )
        .unwrap();
        replayer.run_to_end().unwrap();
    }
}

/// A `cores.lock` pinning the test core as `gth_testcore`, with this platform's hash taken
/// from the build at `core` (as the cores workflow writes a release's lock), written to
/// `<dir>/cores.lock`.
fn write_lock(dir: &Path, core: &Path) -> PathBuf {
    let unfilled = CoresLock::parse(
        "build = \"test\"\n\
         android_build = \"test\"\n\
         [cores.gth_testcore]\n\
         repo = \"https://example.invalid/gth-testcore\"\n\
         commit = \"0123456789abcdef0123456789abcdef01234567\"\n\
         library_version = \"test\"\n\
         [cores.gth_testcore.artifacts]\n",
        "test lock",
    )
    .unwrap();
    let target = gth_build_info::build_info()["target"];
    let builds = dir.join("builds");
    std::fs::create_dir_all(builds.join(target)).unwrap();
    let name = gth_config::library_file("gth_testcore", target);
    std::fs::copy(core, builds.join(target).join(name)).unwrap();
    let lock = unfilled
        .with_builds(&builds, &[target], &["gth_testcore"])
        .unwrap();
    let path = dir.join("cores.lock");
    std::fs::write(&path, lock.to_toml()).unwrap();
    path
}

/// The `[core.lock]` of a one-frame recording made with `core_lock`.
fn record_one(out: &Path, core_lock: Option<CoreLock>) -> Option<toml::Table> {
    let mut session = session(out, core_lock);
    let Event::RecordingStarted(dir) = session.toggle_recording().unwrap() else {
        panic!("started");
    };
    session.run_frame(0).unwrap();
    session.close().unwrap();
    Recording::open(&dir).unwrap().meta.core.lock
}

#[test]
fn recordings_keep_the_pin_of_a_pinned_core() {
    let _serial = serial();
    let out = TempDir::new("play-test");
    let lock_path = write_lock(&out.0, gth_test_support::testcore_path());
    let pinned = gth_play::game::pinned_core(
        &lock_path,
        &testcore_game(),
        gth_test_support::testcore_path(),
    )
    .unwrap()
    .expect("the test core is the build the lock pins");
    let lock = record_one(&out.0.join("pinned"), Some(pinned)).expect("[core.lock]");
    assert_eq!(
        lock["commit"].as_str(),
        Some("0123456789abcdef0123456789abcdef01234567")
    );
    assert_eq!(
        lock["repo"].as_str(),
        Some("https://example.invalid/gth-testcore")
    );

    // Any other file is unpinned, and its recordings keep no [core.lock].
    let other = out.0.join("other_core");
    let mut bytes = std::fs::read(gth_test_support::testcore_path()).unwrap();
    bytes.push(0);
    std::fs::write(&other, bytes).unwrap();
    let unpinned = gth_play::game::pinned_core(&lock_path, &testcore_game(), &other).unwrap();
    assert_eq!(unpinned, None);
    assert_eq!(record_one(&out.0.join("unpinned"), unpinned), None);

    // So is a core the lock doesn't name.
    let mut renamed = testcore_game();
    renamed.core = "fbneo".into();
    let path = gth_test_support::testcore_path();
    assert_eq!(
        gth_play::game::pinned_core(&lock_path, &renamed, path),
        Ok(None)
    );
    // The lock is named by the caller, so a missing one is an error, not "unpinned".
    let error = gth_play::game::pinned_core(&out.0.join("missing.lock"), &testcore_game(), path);
    assert!(error.unwrap_err().contains("missing.lock"));

    // And playing needs one (and a rewind length): the binary (feature `desktop`) refuses
    // before opening a window.
    #[cfg(feature = "desktop")]
    {
        let output = Command::new(env!("CARGO_BIN_EXE_gth-play"))
            .args(["testcore", "--games-dir"])
            .arg(games_dir())
            .args(["--data-dir"])
            .arg(&out.0)
            .args(["--out"])
            .arg(&out.0)
            .args([
                "--player",
                "test",
                "--license",
                "CC0-1.0",
                "--checks-every",
                "60",
            ])
            .output()
            .unwrap();
        assert!(!output.status.success());
        let stderr = String::from_utf8_lossy(&output.stderr);
        assert!(stderr.contains("--rewind-seconds is required"), "{stderr}");
        let output = Command::new(env!("CARGO_BIN_EXE_gth-play"))
            .args(["testcore", "--games-dir"])
            .arg(games_dir())
            .args(["--data-dir"])
            .arg(&out.0)
            .args(["--out"])
            .arg(&out.0)
            .args([
                "--player",
                "test",
                "--license",
                "CC0-1.0",
                "--checks-every",
                "60",
                "--rewind-seconds",
                "3",
            ])
            .output()
            .unwrap();
        assert!(!output.status.success());
        let stderr = String::from_utf8_lossy(&output.stderr);
        assert!(stderr.contains("--lock is required"), "{stderr}");
    }
}

#[test]
fn testcore_shows_a_press_on_its_own_frame() {
    let _serial = serial();
    let mut core = load_testcore(&testcore_game(), None);
    core.run_frames(5, 0);
    let state = core.serialize().unwrap();
    for button in [RetroButton::A, RetroButton::Start, RetroButton::Up] {
        assert_eq!(
            latency::frames_to_response(&mut core, &state, button.bit(), 10).unwrap(),
            Some(1),
            "{button:?}"
        );
    }
    assert_eq!(
        latency::frames_to_response(&mut core, &state, 0, 10).unwrap(),
        None
    );
}

/// `--rewind-seconds` past the ring's cap is refused before a window opens (the bounds
/// themselves are the binary's unit test).
// Runs the gth-play binary, which needs the desktop feature.
#[cfg(feature = "desktop")]
#[test]
fn a_rewind_length_past_the_cap_is_refused() {
    let out = TempDir::new("play-test");
    let output = Command::new(env!("CARGO_BIN_EXE_gth-play"))
        .args(["testcore", "--games-dir"])
        .arg(games_dir())
        .args(["--data-dir"])
        .arg(&out.0)
        .args(["--out"])
        .arg(&out.0)
        .args([
            "--player",
            "test",
            "--license",
            "CC0-1.0",
            "--checks-every",
            "60",
            "--rewind-seconds",
            "1e17",
        ])
        .output()
        .unwrap();
    assert!(!output.status.success());
    let stderr = String::from_utf8_lossy(&output.stderr);
    assert!(stderr.contains("from 0 to 600"), "{stderr}");
}

/// `--record-from-reset`: whatever was played before, the recording starts at the state a
/// fresh core has after the game's reset (what `gth reference-scores` checks), paused.
#[test]
fn a_recording_from_the_reset_starts_where_an_episode_does() {
    let _serial = serial();
    let out = TempDir::new("play-test");
    let mut session = session(&out.0, None);
    for _ in 0..10 {
        session.run_frame(RetroButton::A.bit()).unwrap();
    }
    assert_eq!(
        gth_play::game::reset_state(&testcore_game(), "testcore", &out.0).unwrap(),
        None,
        "a script reset reads no state"
    );
    let error = session.record_from_reset(Some(b"state")).unwrap_err();
    assert!(error.contains("resets by script"), "{error}");
    assert!(session.recording().is_none());

    let events = session.record_from_reset(None).unwrap();
    let [Event::RecordingStarted(dir), Event::Paused(true)] = events.as_slice() else {
        panic!("{events:?}");
    };
    let dir = dir.clone();
    assert!(!session.run_frame(0).unwrap(), "paused at the reset");
    let error = session.record_from_reset(None).unwrap_err();
    assert!(error.contains("a recording is running"), "{error}");
    session.toggle_pause();
    for _ in 0..5 {
        session.run_frame(RetroButton::A.bit()).unwrap();
    }
    session.close().unwrap();
    drop(session);

    let mut fresh = load_testcore(&testcore_game(), None);
    fresh.reset();
    fresh.run_inputs(&testcore_game().reset_inputs().unwrap());
    let expected = fresh.serialize().unwrap();
    drop(fresh);
    let recording = Recording::open(&dir).unwrap();
    assert_eq!(recording.start_state, expected);
    assert_eq!(recording.meta.frames, 5);
    let mut replayer = Replayer::new(recording, load_testcore(&testcore_game(), None)).unwrap();
    assert_eq!(replayer.run_to_end().unwrap(), 5);
}

/// The testcore game with its `episode.terminate` replaced: its own needs the content, which
/// seeds `prng`.
fn ending_when(terminate: &str) -> gth_config::GameConfig {
    let text = testcore_game().to_toml();
    let changed = text.replace("score >= 20 && prng != 0", terminate);
    assert_ne!(changed, text);
    gth_config::GameConfig::parse(&changed, "testcore").unwrap()
}

/// A session of the game over at score 20. A scores 1 a frame, and the reset leaves 3.
fn run_session(out: &Path) -> Session {
    let game = ending_when("score >= 20");
    let core = load_testcore(&game, None);
    Session::new(core, game, "testcore", None, settings(out, None, 0))
}

/// Runs `session`'s frames with `buttons` held until it pauses itself, at most `cap`;
/// returns the frames run and the events.
fn run_until_paused(session: &mut Session, buttons: u16, cap: u64) -> (u64, Vec<Event>) {
    let mut frames = 0;
    while !session.is_paused() && frames < cap {
        assert!(session.run_frame(buttons).unwrap());
        frames += 1;
    }
    (frames, session.take_events())
}

#[test]
fn a_run_ends_by_itself_after_game_over() {
    let _serial = serial();
    let out = TempDir::new("play-test");
    let mut session = run_session(&out.0);
    let a = RetroButton::A.bit();
    const AFTER: u64 = 10;
    let mut dirs = Vec::new();
    for _ in 0..2 {
        let events = session.record_run(None, AFTER).unwrap();
        let [Event::RecordingStarted(dir), Event::Paused(true)] = events.as_slice() else {
            panic!("{events:?}");
        };
        session.toggle_pause();
        let (frames, events) = run_until_paused(&mut session, a, 100);
        assert_eq!(events, [Event::RecordingFinished(dir.clone())]);
        assert_eq!(frames, 17 + AFTER);
        assert!(session.recording().is_none());
        assert!(!session.run_frame(a).unwrap(), "paused");
        dirs.push(dir.clone());
    }

    // A run stopped by hand before its game over is a recording too, and its end is forgotten:
    // the recording after it goes on past a game over.
    session.record_run(None, AFTER).unwrap();
    session.toggle_pause();
    session.run_frame(a).unwrap();
    assert!(session.close().unwrap().is_some());
    session.toggle_recording().unwrap();
    assert_eq!(run_until_paused(&mut session, a, 60), (60, vec![]));
    session.close().unwrap();
    drop(session);

    let game = ending_when("score >= 20");
    for dir in dirs {
        let recording = Recording::open(&dir).unwrap();
        assert_eq!(recording.meta.frames, 17 + AFTER);
        let mut replayer = Replayer::new(recording, load_testcore(&game, None)).unwrap();
        let stopped = replayer.run_until_terminated(&game, u64::MAX).unwrap();
        assert_eq!((stopped.frame, stopped.terminated), (17, true));
        assert_eq!(replayer.run_to_end().unwrap(), 17 + AFTER);
    }
}

#[test]
fn a_run_ends_at_game_over_itself_when_asked_for_no_frames_after() {
    let _serial = serial();
    let out = TempDir::new("play-test");
    let mut session = run_session(&out.0);
    session.record_run(None, 0).unwrap();
    session.toggle_pause();
    let (frames, _) = run_until_paused(&mut session, RetroButton::A.bit(), 100);
    assert_eq!(frames, 17);
}

#[test]
fn a_game_with_a_stub_condition_never_ends_its_run() {
    let _serial = serial();
    let out = TempDir::new("play-test");
    let game = ending_when("0");
    let settings = settings(&out.0, None, 0);
    let mut session = Session::new(load_testcore(&game, None), game, "testcore", None, settings);
    assert!(!session.sees_game_over());
    session.record_run(None, 0).unwrap();
    session.toggle_pause();
    let (frames, events) = run_until_paused(&mut session, RetroButton::A.bit(), 100);
    assert_eq!((frames, events), (100, vec![]));
    // Ended by hand, it is a recording like any other.
    let dir = session.close().unwrap().unwrap();
    drop(session);
    assert_eq!(Recording::open(&dir).unwrap().meta.frames, 100);
    assert!(run_session(&out.0).sees_game_over());
}

/// `episode.terminate` holding from the start (as a lives count not set yet makes it) is no
/// game over until it has stopped holding.
#[test]
fn a_condition_that_holds_from_the_start_is_no_game_over() {
    let _serial = serial();
    let out = TempDir::new("play-test");
    let game = ending_when("score < 6 || score >= 12");
    let settings = settings(&out.0, None, 0);
    let mut session = Session::new(load_testcore(&game, None), game, "testcore", None, settings);
    session.record_run(None, 0).unwrap();
    session.toggle_pause();
    let (frames, _) = run_until_paused(&mut session, RetroButton::A.bit(), 100);
    assert_eq!(frames, 9, "from score 3 to 12, past the start's 3 to 5");
}

#[test]
fn a_run_is_refused_with_rewinds_or_without_its_ram() {
    let _serial = serial();
    let out = TempDir::new("play-test");
    let rewinding = settings(&out.0, None, 60);
    let mut session = Session::new(
        load_testcore(&testcore_game(), None),
        testcore_game(),
        "testcore",
        None,
        rewinding,
    );
    let error = session.record_run(None, 0).unwrap_err();
    assert!(error.contains("without rewinds"), "{error}");
    drop(session);

    let text = testcore_game().to_toml();
    let far = text.replacen("offset = 0\n", "offset = 1000000000\n", 1);
    assert_ne!(far, text);
    let game = gth_config::GameConfig::parse(&far, "testcore").unwrap();
    let settings = settings(&out.0, None, 0);
    let mut session = Session::new(load_testcore(&game, None), game, "testcore", None, settings);
    let error = session.record_run(None, 0).unwrap_err();
    assert!(error.contains("cannot tell when a run is over"), "{error}");
    assert!(session.recording().is_none());
    drop(session);
    assert_eq!(std::fs::read_dir(&out.0).unwrap().count(), 0);
}

#[test]
fn practice_tries_start_at_the_spot_and_say_so() {
    let _serial = serial();
    let out = TempDir::new("play-test");
    let mut session = session(&out.0, None);
    let a = RetroButton::A.bit();
    for _ in 0..5 {
        session.run_frame(a).unwrap();
    }
    let spot = session.core_mut().serialize().unwrap();
    let mut dirs = Vec::new();
    for frames in [4, 1, 3] {
        session.toggle_pause();
        let events = session.record_practice(&spot, "Boss: 20s in").unwrap();
        // A second try finishes the first.
        let (finished, started) = events.split_at(events.len() - 2);
        assert_eq!(
            finished,
            (dirs.last().cloned().map(Event::RecordingFinished))
                .into_iter()
                .collect::<Vec<_>>()
        );
        let [Event::StateLoaded, Event::RecordingStarted(dir)] = started else {
            panic!("{events:?}");
        };
        dirs.push(dir.clone());
        assert!(!session.is_paused());
        for _ in 0..frames {
            session.run_frame(a).unwrap();
        }
    }
    // A state the core refuses ends the try before it and starts none.
    assert!(session.record_practice(b"not a state", "Boss").is_err());
    assert!(session.recording().is_none());
    let last = Event::RecordingFinished(dirs.last().unwrap().clone());
    assert_eq!(session.take_events(), [last], "still reported");
    assert!(session.record_practice(&spot, "").is_err(), "no name");
    assert!(session.recording().is_none());
    // A recording made otherwise isn't practice, also after a try.
    let Event::RecordingStarted(run) = session.toggle_recording().unwrap() else {
        panic!("started");
    };
    session.run_frame(a).unwrap();
    session.close().unwrap();
    drop(session);

    assert_eq!(Recording::open(&run).unwrap().meta.practice, None);
    let mut starts = Vec::new();
    for (dir, frames) in dirs.iter().zip([4, 1, 3]) {
        let recording = Recording::open(dir).unwrap();
        let practice = recording.meta.practice.as_ref().unwrap();
        assert_eq!(practice.spot, "Boss: 20s in");
        assert_eq!(practice.state_sha1, gth_config::sha1_hex(&spot));
        starts.push(recording.start_state.clone());
        let mut replayer = Replayer::new(recording, load_testcore(&testcore_game(), None)).unwrap();
        assert_eq!(replayer.run_to_end().unwrap(), frames);
    }
    assert!(starts.iter().all(|s| *s == starts[0]), "the same start");

    // A rerecord keeps the label.
    let paths = gth_play::game::GamePaths {
        games_dir: games_dir(),
        data_dir: out.0.clone(),
        rom_dir: None,
        core: Some(gth_test_support::testcore_path().into()),
    };
    let again =
        gth_play::game::rerecord(&dirs[0], &out.0.join("again"), &paths, "p", "CC0-1.0").unwrap();
    assert_eq!(
        Recording::open(&again).unwrap().meta.practice,
        Recording::open(&dirs[0]).unwrap().meta.practice
    );
}

#[test]
fn practice_is_refused_with_rewinds() {
    let _serial = serial();
    let out = TempDir::new("play-test");
    let mut session = Session::new(
        load_testcore(&testcore_game(), None),
        testcore_game(),
        "testcore",
        None,
        settings(&out.0, None, 60),
    );
    let state = session.core_mut().serialize().unwrap();
    let error = session.record_practice(&state, "Boss").unwrap_err();
    assert!(error.contains("without rewinds"), "{error}");
}

/// The session hashes its content once and keeps the identity: every recording it makes must
/// still name the content, the first and the later ones, practice tries and rewind clips.
#[test]
fn every_recording_of_a_session_names_its_content() {
    let _serial = serial();
    let out = TempDir::new("play-test");
    let content = out.0.join("testcore.gthc");
    std::fs::write(&content, b"gth-play test content\n").unwrap();
    let game = testcore_game();
    let expected = gth_record::content_meta(&game, &content).unwrap();
    let a = RetroButton::A.bit();
    let mut dirs = Vec::new();
    for rewind_frames in [0, 4] {
        let mut session = Session::new(
            load_testcore(&game, Some(&content)),
            game.clone(),
            "testcore",
            Some(content.clone()),
            settings(&out.0, None, rewind_frames),
        );
        for _ in 0..2 {
            let Event::RecordingStarted(dir) = session.toggle_recording().unwrap() else {
                panic!("started");
            };
            dirs.push(dir);
            for _ in 0..10 {
                session.run_frame(a).unwrap();
            }
            if rewind_frames > 0 {
                let Event::Rewound { clip, .. } = session.rewind().unwrap() else {
                    panic!("rewound");
                };
                dirs.push(clip);
                session.toggle_pause();
            }
            session.close().unwrap();
        }
        if rewind_frames == 0 {
            let spot = session.core_mut().serialize().unwrap();
            for _ in 0..2 {
                session.record_practice(&spot, "Boss").unwrap();
                dirs.push(session.recording().unwrap().0.to_owned());
                session.run_frame(a).unwrap();
            }
            session.close().unwrap();
        }
    }
    assert_eq!(dirs.len(), 2 + 2 + 4);
    for dir in dirs {
        let meta = Recording::open(&dir).unwrap().meta;
        assert_eq!(meta.content.as_ref(), Some(&expected), "{}", dir.display());
    }
}
