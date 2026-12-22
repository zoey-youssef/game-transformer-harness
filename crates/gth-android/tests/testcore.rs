//! The game thread on the test core, without JNI or a phone: play, splits, pause, the
//! resume state and the display target (docs/android.md, "Tests"). Each test takes
//! `serial()`: one core per process (docs/testing.md).

use std::path::{Path, PathBuf};
use std::sync::mpsc::{Receiver, Sender, channel};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use gth_android::config::{CHECKS_EVERY, OpenConfig};
use gth_android::display::Target;
use gth_android::events::Event;
use gth_android::keys::AndroidKey;
use gth_android::runtime::Runtime;
use gth_config::RetroButton;
use gth_record::{RecorderKind, Recording, Replayer};
use gth_test_support::{TempDir, games_dir, load_testcore, serial, testcore_game};

fn config(dir: &Path, rewind_seconds: f64) -> OpenConfig {
    OpenConfig {
        game_id: "testcore".to_owned(),
        games_dir: games_dir(),
        data_dir: dir.join("data"),
        rom_dir: dir.join("roms"),
        lock: dir.join("cores.lock"),
        recordings_dir: dir.join("recordings"),
        states_dir: dir.join("states"),
        bindings_dir: dir.join("bindings"),
        player: "tester".to_owned(),
        license: "CC0-1.0".to_owned(),
        rewind_seconds,
    }
}

/// The test core as `Native.open` would start it, split every `split_frames` frames.
fn start(dir: &Path, split_frames: u64) -> Runtime {
    Runtime::start(
        config(dir, 0.0),
        load_testcore(&testcore_game(), None),
        testcore_game(),
        None,
        None,
        split_frames,
    )
    .unwrap()
}

/// A target that records what it was shown: (width, height) of each present.
struct FakeTarget {
    view: (usize, usize),
    presents: Arc<Mutex<Vec<(usize, usize)>>>,
}

impl Target for FakeTarget {
    fn view_size(&self) -> (usize, usize) {
        self.view
    }

    fn present(&mut self, pixels: &[u32], width: usize, height: usize) -> Result<(), String> {
        assert_eq!(pixels.len(), width * height);
        self.presents.lock().unwrap().push((width, height));
        Ok(())
    }
}

/// A target whose every present panics, as a bug in the window code would.
struct PanickingTarget;

impl Target for PanickingTarget {
    fn view_size(&self) -> (usize, usize) {
        (1080, 2520)
    }

    fn present(&mut self, _: &[u32], _: usize, _: usize) -> Result<(), String> {
        panic!("the window broke");
    }
}

/// A target whose presents stop the game thread: each says so on `parked`, then waits until
/// the test drops the other end of `gate`.
struct GatedTarget {
    parked: Sender<()>,
    gate: Receiver<()>,
}

impl Target for GatedTarget {
    fn view_size(&self) -> (usize, usize) {
        (1, 1)
    }

    fn present(&mut self, _: &[u32], _: usize, _: usize) -> Result<(), String> {
        let _ = self.parked.send(());
        let _ = self.gate.recv();
        Ok(())
    }
}

/// Drains the runtime's events into `seen` until `done` holds, failing after 20 s.
fn wait_for(runtime: &Runtime, seen: &mut Vec<Event>, done: impl Fn(&[Event]) -> bool) {
    let deadline = Instant::now() + Duration::from_secs(20);
    loop {
        seen.extend(runtime.events().drain());
        if done(seen) {
            return;
        }
        assert!(
            Instant::now() < deadline,
            "timed out; events so far: {seen:?}"
        );
        std::thread::sleep(Duration::from_millis(5));
    }
}

/// The events of `runtime`'s open, once its game thread has started: that thread warns
/// "no sound" (there is no audio device off Android) at a time of its own, so a check of
/// the open's events right after [`start`] races it (a flake under load). Waits for that
/// warning and leaves it out, so the open's other events can be checked exactly.
fn open_events(runtime: &Runtime) -> Vec<Event> {
    let no_sound =
        |e: &Event| matches!(e, Event::Warning { message } if message.starts_with("no sound: "));
    let mut seen = Vec::new();
    wait_for(runtime, &mut seen, |seen| seen.iter().any(no_sound));
    seen.retain(|e| !no_sound(e));
    seen
}

/// Shows `runtime`'s picture on a [`FakeTarget`] and returns its presents, for
/// [`wait_for_frames`].
fn watch_frames(runtime: &Runtime) -> Arc<Mutex<Vec<(usize, usize)>>> {
    let presents = Arc::new(Mutex::new(Vec::new()));
    runtime.set_surface(Box::new(FakeTarget {
        view: (1, 1),
        presents: presents.clone(),
    }));
    presents
}

/// Waits until at least `frames` more frames have run, failing after 20 s. A sleep can't
/// promise that on a loaded machine. The game thread presents once per frame, and once
/// more without a frame on a new surface or a rewind, so this waits for one extra present.
fn wait_for_frames(presents: &Mutex<Vec<(usize, usize)>>, frames: usize) {
    let count = || presents.lock().unwrap().len();
    let target = count() + frames + 1;
    let deadline = Instant::now() + Duration::from_secs(20);
    while count() < target {
        assert!(Instant::now() < deadline, "timed out waiting for frames");
        std::thread::sleep(Duration::from_millis(5));
    }
}

fn finished(events: &[Event]) -> Vec<PathBuf> {
    events
        .iter()
        .filter_map(|event| match event {
            Event::RecordingFinished { dir } => Some(dir.clone()),
            _ => None,
        })
        .collect()
}

#[test]
fn play_is_recorded_in_splits_that_each_replay() {
    let _serial = serial();
    let dir = TempDir::new("android-test");
    let mut runtime = start(&dir.0, 30);
    let presents = Arc::new(Mutex::new(Vec::new()));
    runtime.set_surface(Box::new(FakeTarget {
        view: (1080, 2520),
        presents: presents.clone(),
    }));
    runtime
        .input()
        .add(&dir.0.join("bindings"), 5, "Test Pad")
        .unwrap();
    runtime.input().key(5, AndroidKey::ButtonB.code(), true);

    // Nothing runs or records until the app says so.
    std::thread::sleep(Duration::from_millis(100));
    let mut events = runtime.events().drain();
    assert!(
        !events
            .iter()
            .any(|e| matches!(e, Event::RecordingStarted { .. } | Event::Paused { .. })),
        "{events:?}"
    );
    runtime.resume();
    wait_for(&runtime, &mut events, |seen| finished(seen).len() >= 2);
    runtime.pause();
    events.extend(runtime.events().drain());

    // `pause` returned, so everything is on disk: every recording started is finished.
    let started = events
        .iter()
        .filter(|e| matches!(e, Event::RecordingStarted { .. }))
        .count();
    let dirs = finished(&events);
    assert_eq!(started, dirs.len(), "{events:?}");
    assert!(dirs.len() >= 3, "two splits and the pause: {events:?}");
    let on_disk = std::fs::read_dir(dir.0.join("recordings")).unwrap().count();
    assert_eq!(on_disk, dirs.len(), "nothing incomplete or stray is left");
    let Some(Event::Stats { frames, .. }) = events.last() else {
        panic!("the last event of a pause is Stats: {events:?}");
    };
    assert_eq!(events[events.len() - 2], Event::Paused { paused: true });

    runtime.close();
    drop(runtime);

    // Each split is a whole recording of its own that replays, and together they hold
    // every frame that ran, with the button held throughout.
    let mut total = 0;
    for (i, recording_dir) in dirs.iter().enumerate() {
        let recording = Recording::open(recording_dir).unwrap();
        assert_eq!(recording.meta.recorder, RecorderKind::Human);
        assert_eq!(recording.meta.checks_every, CHECKS_EVERY.get());
        if i + 1 < dirs.len() {
            assert_eq!(recording.meta.frames, 30, "a split is exactly its length");
        }
        assert!(
            recording
                .inputs
                .iter()
                .all(|input| input.buttons == RetroButton::A.bit()),
            "the template binds BUTTON_B to RetroPad A"
        );
        total += recording.meta.frames;
        let mut replayer = Replayer::new(recording, load_testcore(&testcore_game(), None)).unwrap();
        replayer.run_to_end().unwrap();
    }
    assert_eq!(total, *frames);

    // The picture: announced once, and shown at the largest whole scale that fits the
    // view's width. The testcore game is 320x240 cropped to 320x232 and turned: 232x320.
    let videos: Vec<&Event> = events
        .iter()
        .filter(|e| matches!(e, Event::Video { .. }))
        .collect();
    let [
        Event::Video {
            width: 232,
            height: 320,
            aspect,
        },
    ] = videos[..]
    else {
        panic!("one Video event of the shown size: {videos:?}");
    };
    assert!((aspect - 232.0 / 320.0).abs() < 0.01, "{aspect}");
    let presents = presents.lock().unwrap();
    assert!(presents.len() as u64 >= *frames);
    assert!(
        presents.iter().all(|&size| size == (232 * 4, 320 * 4)),
        "{presents:?}"
    );
}

/// Plays with a button held and stops with `stop` while the game thread is kept busy. The
/// button must count until that thread handles the command: released any earlier, a frame
/// that starts in between is recorded without what the player held.
fn the_buttons_count_until_play_stops(stop: fn(&Runtime)) {
    let _serial = serial();
    let dir = TempDir::new("android-test");
    let mut runtime = start(&dir.0, 100_000);
    runtime
        .input()
        .add(&dir.0.join("bindings"), 5, "Test Pad")
        .unwrap();
    runtime.input().key(5, AndroidKey::ButtonB.code(), true);
    let presents = watch_frames(&runtime);
    runtime.resume();
    wait_for_frames(&presents, 3);

    let (parked, is_parked) = channel();
    let (open_gate, gate) = channel();
    runtime.set_surface(Box::new(GatedTarget { parked, gate }));
    is_parked.recv_timeout(Duration::from_secs(20)).unwrap();
    // `pause` waits for the game thread, so it needs a thread of its own. Nothing shows from
    // outside that `stop` has sent its command, so this watches the buttons for a while: too
    // short a while could only miss a bug, never fail correct code.
    let released_early = std::thread::scope(|scope| {
        scope.spawn(|| stop(&runtime));
        let deadline = Instant::now() + Duration::from_millis(500);
        let mut released = false;
        while !released && Instant::now() < deadline {
            std::thread::sleep(Duration::from_millis(5));
            released = runtime.input().mask() == 0;
        }
        drop(open_gate); // before any assert: the scope waits for `stop`
        released
    });
    assert!(!released_early, "released before the game thread stopped");

    let mut events = Vec::new();
    wait_for(&runtime, &mut events, |seen| {
        seen.contains(&Event::Paused { paused: true })
    });
    assert_eq!(runtime.input().mask(), 0, "released once play has stopped");
    runtime.close();
    events.extend(runtime.events().drain());
    drop(runtime);
    let dirs = finished(&events);
    assert_eq!(dirs.len(), 1, "{events:?}");
    let recording = Recording::open(&dirs[0]).unwrap();
    assert!(recording.meta.frames >= 3);
    assert!(
        recording
            .inputs
            .iter()
            .all(|input| input.buttons == RetroButton::A.bit()),
        "held in every frame"
    );
}

#[test]
fn the_buttons_count_until_a_pause_stops_play() {
    the_buttons_count_until_play_stops(Runtime::pause);
}

#[test]
fn the_buttons_count_until_a_hold_stops_play() {
    the_buttons_count_until_play_stops(Runtime::hold);
}

#[test]
fn the_resume_state_carries_play_across_opens_and_is_refused_when_stale() {
    let _serial = serial();
    let dir = TempDir::new("android-test");
    let state = dir.0.join("states/testcore.resume");
    let meta = dir.0.join("states/testcore.resume.toml");

    // A first session: play a little, then close without pausing first.
    let mut runtime = start(&dir.0, 100_000);
    let events = open_events(&runtime);
    assert!(events.is_empty(), "no resume state yet: {events:?}");
    let presents = watch_frames(&runtime);
    runtime.resume();
    let mut events = Vec::new();
    wait_for(&runtime, &mut events, |seen| {
        seen.iter()
            .any(|e| matches!(e, Event::RecordingStarted { .. }))
    });
    wait_for_frames(&presents, 12);
    runtime.close();
    events.extend(runtime.events().drain());
    assert_eq!(
        finished(&events).len(),
        1,
        "close finishes the recording: {events:?}"
    );
    drop(runtime);
    let saved = std::fs::read(&state).unwrap();
    assert!(meta.is_file());

    // The next open goes on from it: the core's state is the saved one, not power-on.
    let mut runtime = start(&dir.0, 100_000);
    let events = open_events(&runtime);
    assert!(events.is_empty(), "loaded without complaint: {events:?}");
    runtime.close();
    drop(runtime);
    assert_eq!(
        std::fs::read(&state).unwrap(),
        saved,
        "reopening and closing changes nothing"
    );
    let mut fresh = load_testcore(&testcore_game(), None);
    assert_ne!(
        fresh.serialize().unwrap(),
        saved,
        "the saved state isn't the power-on state"
    );
    drop(fresh);

    // A state from another core version is refused, reported and deleted.
    let text = std::fs::read_to_string(&meta).unwrap();
    let version = text
        .lines()
        .find(|line| line.starts_with("library_version"))
        .unwrap()
        .to_owned();
    std::fs::write(
        &meta,
        text.replace(&version, "library_version = \"0.0.0-other\""),
    )
    .unwrap();
    let mut runtime = start(&dir.0, 100_000);
    let events = open_events(&runtime);
    let [Event::ResumeDiscarded { reason }] = &events[..] else {
        panic!("{events:?}");
    };
    assert!(reason.contains("0.0.0-other"), "{reason}");
    assert!(!state.exists() && !meta.exists());
    runtime.close();
    drop(runtime);

    // So is a state file cut short (its hash no longer matches). Reopening at once is
    // fine: recording numbers count the process's recordings, so names never clash.
    let mut runtime = start(&dir.0, 100_000);
    runtime.resume();
    runtime.pause();
    runtime.close();
    drop(runtime);
    let saved = std::fs::read(&state).unwrap();
    std::fs::write(&state, &saved[..saved.len() / 2]).unwrap();
    let mut runtime = start(&dir.0, 100_000);
    let events = open_events(&runtime);
    assert!(
        matches!(&events[..], [Event::ResumeDiscarded { reason }] if reason.contains("damaged")),
        "{events:?}"
    );
    runtime.close();
}

#[test]
fn a_rewind_holds_the_recording_open_and_resume_goes_on_in_it() {
    let _serial = serial();
    let dir = TempDir::new("android-test");
    let mut runtime = Runtime::start(
        config(&dir.0, 0.5),
        load_testcore(&testcore_game(), None),
        testcore_game(),
        None,
        None,
        100_000,
    )
    .unwrap();
    runtime
        .input()
        .add(&dir.0.join("bindings"), 1, "Test Pad")
        .unwrap();
    let presents = watch_frames(&runtime);
    runtime.resume();
    let mut events = Vec::new();
    wait_for(&runtime, &mut events, |seen| {
        seen.iter()
            .any(|e| matches!(e, Event::RecordingStarted { .. }))
    });
    wait_for_frames(&presents, 72); // well past the 30 frames of rewind
    // The rewind hotkey (R3 in the template), as `Native.key` forwards it.
    let action = runtime
        .input()
        .key(1, AndroidKey::ButtonThumbR.code(), true);
    let gth_android::bindings::KeyAction::Hotkey(hotkey) = action else {
        panic!("{action:?}");
    };
    runtime.hotkey(hotkey);
    wait_for(&runtime, &mut events, |seen| {
        seen.iter().any(|e| matches!(e, Event::Rewound { .. }))
    });
    let clip = events
        .iter()
        .find_map(|e| match e {
            Event::Rewound {
                clip,
                cause: "manual",
                ..
            } => Some(clip.clone()),
            _ => None,
        })
        .expect("a manual rewind");
    assert!(
        finished(&events).is_empty(),
        "the recording stays open: {events:?}"
    );

    // Resume goes on in the same recording; pause then finishes that one recording.
    runtime.resume();
    wait_for_frames(&presents, 12);
    runtime.pause();
    events.extend(runtime.events().drain());
    let started = events
        .iter()
        .filter(|e| matches!(e, Event::RecordingStarted { .. }))
        .count();
    let dirs = finished(&events);
    assert_eq!((started, dirs.len()), (1, 1), "{events:?}");
    runtime.close();
    drop(runtime);
    for recording_dir in [&dirs[0], &clip] {
        let recording = Recording::open(recording_dir).unwrap();
        Replayer::new(recording, load_testcore(&testcore_game(), None))
            .unwrap()
            .run_to_end()
            .unwrap();
    }
    assert_eq!(Recording::open(&dirs[0]).unwrap().meta.rewind.len(), 1);
}

/// The test core's game has no `lives` (like Ketsui or Thunder Force III): open says there is no
/// automatic rewind, and the player's pause (`Native.hold`, a tap) keeps the recording
/// open so the pause menu's Rewind works. After the app leaves the screen (`pause`), the
/// recording is finished and Rewind says why it can't, instead of doing nothing.
#[test]
fn without_lives_the_pause_menu_rewinds_after_the_players_pause() {
    let _serial = serial();
    let dir = TempDir::new("android-test");
    let mut runtime = Runtime::start(
        config(&dir.0, 0.5),
        load_testcore(&testcore_game(), None),
        testcore_game(),
        None,
        None,
        100_000,
    )
    .unwrap();
    let presents = watch_frames(&runtime);
    let mut events = Vec::new();
    wait_for(&runtime, &mut events, |seen| {
        seen.iter().any(
            |e| matches!(e, Event::Warning { message } if message.contains("no automatic rewind")),
        )
    });
    runtime.resume();
    wait_for_frames(&presents, 72); // well past the 30 frames of rewind
    runtime.hold();
    // Paused, with the numbers as every pause sends them.
    wait_for(&runtime, &mut events, |seen| {
        seen.iter()
            .any(|e| matches!(e, Event::Paused { paused: true }))
            && seen.iter().any(|e| matches!(e, Event::Stats { .. }))
    });
    runtime.rewind(); // the pause menu's button
    wait_for(&runtime, &mut events, |seen| {
        seen.iter().any(|e| {
            matches!(
                e,
                Event::Rewound {
                    cause: "manual",
                    ..
                }
            )
        })
    });
    assert!(
        finished(&events).is_empty(),
        "still one open recording: {events:?}"
    );

    // The app leaves the screen: the recording is finished, and Rewind says why it can't.
    runtime.pause();
    runtime.rewind();
    wait_for(&runtime, &mut events, |seen| {
        seen.iter().any(
            |e| matches!(e, Event::Warning { message } if message.starts_with("nothing to rewind")),
        )
    });
    runtime.close();
    drop(runtime);
    let dirs = finished(&events);
    assert_eq!(dirs.len(), 1, "{events:?}");
    let recording = Recording::open(&dirs[0]).unwrap();
    assert_eq!(recording.meta.rewind.len(), 1);
    Replayer::new(recording, load_testcore(&testcore_game(), None))
        .unwrap()
        .run_to_end()
        .unwrap();
}

/// With rewind off, the button says so instead of doing nothing.
#[test]
fn with_rewind_off_the_rewind_button_says_so() {
    let _serial = serial();
    let dir = TempDir::new("android-test");
    let mut runtime = start(&dir.0, 100_000); // rewind_seconds 0
    runtime.resume();
    runtime.rewind();
    let mut events = Vec::new();
    wait_for(&runtime, &mut events, |seen| {
        seen.iter().any(
            |e| matches!(e, Event::Warning { message } if message.starts_with("rewind is off")),
        )
    });
    assert!(
        !events.iter().any(
            |e| matches!(e, Event::Warning { message } if message.contains("no automatic rewind"))
        ),
        "no automatic-rewind warning when rewind is off: {events:?}"
    );
    runtime.close();
}

/// A split starts the next recording with an empty rewind ring (decided: docs/android.md,
/// "Splits"): a rewind soon after reaches back only to the split, never into the finished
/// recording, which stays as it was.
#[test]
fn a_rewind_after_a_split_reaches_back_only_to_the_split() {
    let _serial = serial();
    let dir = TempDir::new("android-test");
    // Ten seconds of rewind, a split every 120 frames (2 s at the test core's 60 fps).
    let mut runtime = Runtime::start(
        config(&dir.0, 10.0),
        load_testcore(&testcore_game(), None),
        testcore_game(),
        None,
        None,
        120,
    )
    .unwrap();
    let presents = watch_frames(&runtime);
    runtime.resume();
    let mut events = Vec::new();
    wait_for(&runtime, &mut events, |seen| !finished(seen).is_empty());
    wait_for_frames(&presents, 1); // into the next split
    runtime.rewind();
    wait_for(&runtime, &mut events, |seen| {
        seen.iter().any(|e| matches!(e, Event::Rewound { .. }))
    });
    let (from, to) = events
        .iter()
        .find_map(|e| match e {
            Event::Rewound { from, to, .. } => Some((*from, *to)),
            _ => None,
        })
        .unwrap();
    assert_eq!(to, 0, "back to the split's first frame: {events:?}");
    assert!(
        from > 0 && from < 120,
        "from inside the second split: {events:?}"
    );
    runtime.pause();
    events.extend(runtime.events().drain());
    runtime.close();
    drop(runtime);

    let dirs = finished(&events);
    assert_eq!(dirs.len(), 2, "{events:?}");
    let first = Recording::open(&dirs[0]).unwrap();
    assert_eq!(first.meta.frames, 120);
    assert!(
        first.meta.rewind.is_empty(),
        "the finished split is untouched"
    );
    assert_eq!(Recording::open(&dirs[1]).unwrap().meta.rewind.len(), 1);
    for recording_dir in &dirs {
        Replayer::new(
            Recording::open(recording_dir).unwrap(),
            load_testcore(&testcore_game(), None),
        )
        .unwrap()
        .run_to_end()
        .unwrap();
    }
}

/// A panic on the game thread ends play, but not silently: the app is told why, and what
/// was played until then is a complete recording.
#[test]
fn a_panic_on_the_game_thread_is_reported_and_the_recording_is_kept() {
    let _serial = serial();
    let dir = TempDir::new("android-test");
    let mut runtime = start(&dir.0, 100_000);
    let presents = watch_frames(&runtime);
    runtime.resume();
    let mut events = Vec::new();
    wait_for(&runtime, &mut events, |seen| {
        seen.iter()
            .any(|e| matches!(e, Event::RecordingStarted { .. }))
    });
    wait_for_frames(&presents, 6); // a few frames in the recording

    runtime.set_surface(Box::new(PanickingTarget));
    wait_for(&runtime, &mut events, |seen| {
        seen.iter().any(|e| matches!(e, Event::Stats { .. }))
    });
    let fatal = events
        .iter()
        .find_map(|e| match e {
            Event::Fatal { message } => Some(message.as_str()),
            _ => None,
        })
        .unwrap_or_else(|| panic!("a Fatal event: {events:?}"));
    assert!(fatal.contains("the window broke"), "{fatal}");

    // The thread is gone: the calls that wait for it return instead of hanging.
    runtime.pause();
    runtime.clear_surface();
    runtime.close();
    drop(runtime);

    let dirs = finished(&events);
    assert_eq!(dirs.len(), 1, "{events:?}");
    let recording = Recording::open(&dirs[0]).unwrap();
    assert!(recording.meta.frames > 0);
    let mut replayer = Replayer::new(recording, load_testcore(&testcore_game(), None)).unwrap();
    replayer.run_to_end().unwrap();
    assert!(dir.0.join("states/testcore.resume").exists());
}
