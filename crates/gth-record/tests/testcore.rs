//! Recording and replaying the test core (docs/libretro.md, "Test core") as games.toml's
//! `testcore` game, with random inputs.

use std::collections::BTreeMap;
use std::io::Read;
use std::num::NonZeroU32;
use std::path::{Path, PathBuf};

use gth_config::{GameConfig, MemoryId, RetroButton};
use gth_core::Core;
use gth_record::{
    Error, FORMAT_VERSION, Recorder, RecorderKind, Recording, RecordingInfo, Replayer,
};
use gth_test_support::{TempDir, load_testcore, serial, testcore_game};

/// Writes content (it seeds the test core's PRNG, so RAM changes every frame) into `dir`.
fn content(dir: &Path) -> PathBuf {
    let path = dir.join("testcore.gthc");
    std::fs::write(&path, b"gth-record test content\n").unwrap();
    path
}

fn info(checks_every: u32) -> RecordingInfo {
    RecordingInfo {
        game_id: "testcore".into(),
        recorder: RecorderKind::Scripted,
        player: "random".into(),
        license: "CC0-1.0".into(),
        harness: BTreeMap::from([("version".into(), "test".into())]),
        core_lock: None,
        checks_every: NonZeroU32::new(checks_every).unwrap(),
    }
}

/// xorshift64, so the random inputs are the same on every run.
struct Rng(u64);

impl Rng {
    fn next(&mut self) -> u64 {
        self.0 ^= self.0 << 13;
        self.0 ^= self.0 >> 7;
        self.0 ^= self.0 << 17;
        self.0
    }
}

/// Records `frames` frames of random buttons, in steps of 1 to 6 frames, from the game's
/// start (its reset script); returns the recording's directory and the final RAM.
fn record(dir: &Path, frames: u64, checks_every: u32, rng: &mut Rng) -> (PathBuf, Vec<u8>) {
    record_game(&testcore_game(), dir, frames, checks_every, rng)
}

/// [`record`] with `game` in place of the testcore game.
fn record_game(
    game: &GameConfig,
    dir: &Path,
    frames: u64,
    checks_every: u32,
    rng: &mut Rng,
) -> (PathBuf, Vec<u8>) {
    let mut core = load_testcore(game, Some(&content(dir)));
    core.run_inputs(&game.reset_inputs().unwrap());
    let path = dir.join("rec.gthrec");
    let mut recorder = Recorder::create(
        &path,
        &mut core,
        game,
        Some(&content(dir)),
        info(checks_every),
    )
    .unwrap();
    while recorder.frames() < frames {
        let step = (1 + rng.next() % 6).min(frames - recorder.frames()) as u32;
        // Any buttons, d-pad included: the recording is the RetroPad mask, not the action.
        let buttons = rng.next() as u16;
        recorder.run(&mut core, step, buttons).unwrap();
    }
    let path = recorder.finish(&mut core).unwrap();
    let ram = core.memory(MemoryId::SystemRam.id()).unwrap().to_vec();
    (path, ram)
}

fn replay(path: &Path, content: &Path) -> gth_record::Result<Replayer> {
    let game = testcore_game();
    Replayer::new(Recording::open(path)?, load_testcore(&game, Some(content)))
}

#[test]
fn five_thousand_random_frames_replay_without_desync() {
    let _serial = serial();
    let dir = TempDir::new("record-test");
    let (path, ram) = record(&dir.0, 5000, 60, &mut Rng(1));
    let recording = Recording::open(&path).unwrap();
    assert_eq!(recording.meta.frames, 5000);
    assert_eq!(recording.meta.format_version, FORMAT_VERSION);
    assert_eq!(recording.meta.checks_every, 60);
    // 83 every 60 frames plus one after frame 5000.
    assert_eq!(recording.checks.len(), 84);
    assert_eq!(
        recording.meta.content.as_ref().unwrap().file,
        "testcore.gthc"
    );
    assert_eq!(recording.meta.core.library_name, "gth-testcore");
    let steps = recording.meta.steps;
    // Each check holds every [ram] value in name order, the sum (`total`) among them.
    let column = |name: &str| recording.game.ram.keys().position(|n| n == name).unwrap();
    let [total, score, odd] = ["total", "score", "score_odd"].map(column);
    for check in &recording.checks {
        let (score, odd) = (check.ram[score].unwrap(), check.ram[odd].unwrap());
        assert_eq!(odd, score % 2);
        assert_eq!(check.ram[total], Some(7 + 2 * score - odd));
    }

    let mut replayer = replay(&path, &content(&dir.0)).unwrap();
    let mut replayed_steps = 0;
    while let Some((_, frames)) = replayer.step().unwrap() {
        assert!((1..=6).contains(&frames));
        replayed_steps += 1;
    }
    assert_eq!((replayer.frame(), replayed_steps), (5000, steps));
    drop(replayer);
    let mut replayer = replay(&path, &content(&dir.0)).unwrap();
    assert_eq!(replayer.run_to_end().unwrap(), 5000);
    drop(replayer);
    // The replay ends in the recorded state, not just one that hashes the same at checks.
    let game = testcore_game();
    let mut core = load_testcore(&game, Some(&content(&dir.0)));
    let recording = Recording::open(&path).unwrap();
    core.unserialize(&recording.start_state).unwrap();
    for input in &recording.inputs {
        core.run_frames(1, input.buttons);
    }
    assert_eq!(core.memory(MemoryId::SystemRam.id()).unwrap(), ram);
}

#[test]
fn run_to_stops_at_a_frame_inside_a_step_with_its_memory() {
    let _serial = serial();
    let dir = TempDir::new("record-test");
    let (path, _) = record(&dir.0, 300, 60, &mut Rng(2));
    let mut replayer = replay(&path, &content(&dir.0)).unwrap();
    assert_eq!(replayer.run_to(123).unwrap(), 123);
    let ram = replayer.memory(MemoryId::SystemRam.id()).unwrap().to_vec();
    assert_eq!(replayer.run_to(100).unwrap(), 123, "never runs backwards");
    assert_eq!(replayer.run_to(10_000).unwrap(), 300, "stops at the end");
    drop(replayer);
    let game = testcore_game();
    let mut core = load_testcore(&game, Some(&content(&dir.0)));
    let recording = Recording::open(&path).unwrap();
    core.unserialize(&recording.start_state).unwrap();
    for input in &recording.inputs[..123] {
        core.run_frames(1, input.buttons);
    }
    assert_eq!(core.memory(MemoryId::SystemRam.id()).unwrap(), ram);
}

#[test]
fn a_replay_keeps_its_sound_while_captured() {
    let _serial = serial();
    let dir = TempDir::new("record-test");
    let (path, _) = record(&dir.0, 100, 10, &mut Rng(9));
    let mut replayer = replay(&path, &content(&dir.0)).unwrap();
    let mut audio = Vec::new();
    replayer.run_to(10).unwrap();
    replayer.take_audio(&mut audio);
    assert!(audio.is_empty(), "off after loading");
    replayer.set_audio_capture(true);
    replayer.run_to(13).unwrap();
    replayer.take_audio(&mut audio);
    assert_eq!(audio.len(), 3 * 2 * 800, "stereo, 800 samples a frame");
    assert_eq!(replayer.run_to_end().unwrap(), 100, "no desync");
    replayer.take_audio(&mut audio);
    assert_eq!(audio.len(), 90 * 2 * 800);
}

#[test]
fn a_sticky_recording_keeps_the_effective_masks_and_replays_without_desync() {
    let _serial = serial();
    let dir = TempDir::new("record-test");
    let game = testcore_game();
    let mut core = load_testcore(&game, Some(&content(&dir.0)));
    core.run_inputs(&game.reset_inputs().unwrap());
    let path = dir.0.join("sticky.gthrec");
    let mut recorder =
        Recorder::create(&path, &mut core, &game, Some(&content(&dir.0)), info(1)).unwrap();
    let mut inputs = Rng(11);
    let mut sticky = gth_core::Rng::new(0);
    let mut held = Vec::new();
    for _ in 0..500 {
        let buttons = inputs.next() as u16;
        let frames = 1 + (inputs.next() % 4) as u32;
        let before = recorder.frames();
        recorder
            .run_sticky(&mut core, frames, buttons, 0.25, &mut sticky)
            .unwrap();
        assert_eq!(recorder.frames(), before + u64::from(frames));
        held.push((buttons, core.last_buttons()));
    }
    let path = recorder.finish(&mut core).unwrap();
    drop(core);

    let recording = Recording::open(&path).unwrap();
    // Split the recorded frames into steps at their step-end flags.
    let mut steps = vec![Vec::new()];
    for input in &recording.inputs {
        steps.last_mut().unwrap().push(input.buttons);
        if input.step_end {
            steps.push(Vec::new());
        }
    }
    steps.pop();
    assert_eq!(steps.len(), held.len());
    let mut stuck = 0;
    for (frames, &(asked, last)) in steps.iter().zip(&held) {
        assert_eq!(*frames.last().unwrap(), last, "the mask the core ran last");
        stuck += frames.iter().filter(|&&mask| mask != asked).count();
    }
    assert!(
        stuck > 0,
        "stuck frames are recorded with the mask they repeated"
    );
    // A check after every frame: the replay, with no RNG, runs exactly what was recorded.
    let mut replayer = replay(&path, &content(&dir.0)).unwrap();
    assert_eq!(
        replayer.run_to_end().unwrap(),
        recording.meta.frames,
        "no desync"
    );
}

/// Rewrites one frame's buttons in `inputs.bin` (frame 1-based), toggling A, which the test
/// core scores on.
fn tamper(path: &Path, frame: usize) {
    let file = path.join("inputs.bin");
    let mut data = zstd::decode_all(std::fs::read(&file).unwrap().as_slice()).unwrap();
    let at = 8 + 3 * (frame - 1);
    let buttons = u16::from_le_bytes([data[at], data[at + 1]]) ^ RetroButton::A.bit();
    data[at..at + 2].copy_from_slice(&buttons.to_le_bytes());
    std::fs::write(&file, zstd::encode_all(data.as_slice(), 3).unwrap()).unwrap();
}

#[test]
fn a_tampered_input_is_detected_at_its_frame() {
    let _serial = serial();
    // (checks every, tampered frame, first and last frame of the desync's range)
    let cases = [
        (1, 777, 777, 777),
        (60, 777, 721, 780),
        (60, 1990, 1981, 2000),
    ];
    for (checks_every, tampered, first_detected, detected) in cases {
        let dir = TempDir::new("record-test");
        let (path, _) = record(&dir.0, 2000, checks_every, &mut Rng(7));
        tamper(&path, tampered);
        let mut replayer = replay(&path, &content(&dir.0)).unwrap();
        match replayer.run_to_end() {
            Err(Error::Desync {
                first,
                frame,
                detail,
            }) => {
                let range = (first, frame);
                assert_eq!(
                    range,
                    (first_detected, detected),
                    "{checks_every}: {detail}"
                );
                assert!(detail.starts_with("RAM variable score"), "{detail}");
            }
            other => panic!("every {checks_every}: expected a desync, got {other:?}"),
        }
    }
}

/// The testcore game with `settle_frames` and the test core's lag option (docs/libretro.md,
/// "Test core") as given.
fn game_settled(settle_frames: u32, lag: bool) -> GameConfig {
    let mut game = testcore_game();
    game.settle_frames = settle_frames;
    game.core_options.insert(
        "gth_testcore_lag".into(),
        if lag { "on" } else { "off" }.into(),
    );
    game
}

/// Like [`replay`], with `game`'s core options and settle frames.
fn replay_game(game: &GameConfig, path: &Path, content: &Path) -> gth_record::Result<Replayer> {
    Replayer::new(Recording::open(path)?, load_testcore(game, Some(content)))
}

#[test]
fn settle_frames_make_a_core_with_state_outside_its_savestates_replay() {
    let _serial = serial();
    // The lag option draws the first frame after a load from the frames run before it, which
    // the replay's fresh core hasn't run: without settling, the first check's frame differs.
    let dir = TempDir::new("record-test");
    let unsettled = game_settled(0, true);
    let (path, _) = record_game(&unsettled, &dir.0, 300, 1, &mut Rng(5));
    match replay_game(&unsettled, &path, &content(&dir.0))
        .unwrap()
        .run_to_end()
    {
        Err(Error::Desync {
            first,
            frame,
            detail,
        }) => {
            assert_eq!((first, frame), (1, 1));
            assert!(detail.contains("frame"), "{detail}");
        }
        other => panic!("expected a desync on the first frame, got {other:?}"),
    }
    // Settling one frame after each load (as games/testcore does) makes it replay.
    let dir = TempDir::new("record-test");
    let settled = game_settled(1, true);
    let (path, _) = record_game(&settled, &dir.0, 300, 1, &mut Rng(5));
    let mut replayer = replay_game(&settled, &path, &content(&dir.0)).unwrap();
    assert_eq!(replayer.run_to_end().unwrap(), 300, "every frame checked");
    drop(replayer);
    // A core loaded with other settle frames than the recording's game is refused.
    let error = replay_game(&unsettled, &path, &content(&dir.0))
        .err()
        .unwrap();
    assert!(matches!(error, Error::Mismatch { .. }), "{error}");
    assert!(
        error.to_string().contains("settles for 0 frames"),
        "{error}"
    );
}

/// So a receiver from before titles, which refuses unknown fields, still reads it
/// (docs/upload.md, "Checking").
#[test]
fn a_recording_doesnt_keep_the_games_title() {
    let _serial = serial();
    let dir = TempDir::new("record-test");
    let game = game_settled(1, false);
    assert!(game.title.is_some());
    let (path, _) = record_game(&game, &dir.0, 60, 60, &mut Rng(3));
    let toml = std::fs::read_to_string(path.join("game.toml")).unwrap();
    assert_eq!(toml, game.recorded_toml());
    assert!(!toml.contains("title"), "{toml}");
    let mut replayer = replay_game(&game, &path, &content(&dir.0)).unwrap();
    assert_eq!(replayer.run_to_end().unwrap(), 60);
}

#[test]
fn version_1_recordings_replay_with_no_settle_frames() {
    let _serial = serial();
    let dir = TempDir::new("record-test");
    let game = game_settled(0, false);
    let (path, _) = record_game(&game, &dir.0, 200, 60, &mut Rng(9));
    // Rewrite it as version 1 wrote it: no settle_frames in game.toml.
    let toml = std::fs::read_to_string(path.join("game.toml")).unwrap();
    let v1_toml = toml.replacen("settle_frames = 0\n", "", 1);
    assert_ne!(v1_toml, toml);
    std::fs::write(path.join("game.toml"), &v1_toml).unwrap();
    let meta = std::fs::read_to_string(path.join("meta.toml")).unwrap();
    let sha1 = |text: &str| gth_config::sha1_hex(text.as_bytes());
    let meta = meta
        .replacen("format_version = 2", "format_version = 1", 1)
        .replacen(&sha1(&toml), &sha1(&v1_toml), 1);
    std::fs::write(path.join("meta.toml"), meta).unwrap();

    let recording = Recording::open(&path).unwrap();
    assert_eq!(recording.meta.format_version, 1);
    let untitled = GameConfig {
        title: None,
        ..game.clone()
    };
    assert_eq!(recording.game, untitled, "migrated to settle_frames = 0");
    let mut replayer = replay_game(&game, &path, &content(&dir.0)).unwrap();
    assert_eq!(replayer.run_to_end().unwrap(), 200);
}

#[test]
fn other_format_versions_and_inconsistent_files_are_refused() {
    let _serial = serial();
    let dir = TempDir::new("record-test");
    let (path, _) = record(&dir.0, 100, 60, &mut Rng(3));
    let meta = std::fs::read_to_string(path.join("meta.toml")).unwrap();
    let edit = |from: &str, to: &str| {
        assert!(meta.contains(from), "{from}");
        std::fs::write(path.join("meta.toml"), meta.replacen(from, to, 1)).unwrap();
    };
    let open_error = || Recording::open(&path).unwrap_err().to_string();

    edit("format_version = 2", "format_version = 999");
    let error = open_error();
    assert!(
        error.contains("format version 999; this build reads versions 1 to 2"),
        "{error}"
    );
    edit("format_version = 2", "format_version = 0");
    assert!(open_error().contains("format version 0"));
    // A future version's new fields don't hide the version.
    edit("format_version = 2", "format_version = 3\nnew_field = 1");
    assert!(open_error().contains("format version 3"));
    edit("frames = 100", "frames = 101");
    assert!(open_error().contains("inputs.bin has 100 frames"));
    edit("checks_every = 60", "checks_every = 50");
    assert!(open_error().contains("check frames"));
    edit("game_id", "unknown = 1\ngame_id");
    assert!(open_error().contains("unknown field"));

    edit("library_version = \"", "library_version = \"other ");
    let error = replay(&path, &content(&dir.0)).err().unwrap();
    assert!(matches!(error, Error::Mismatch { .. }), "{error}");
    assert!(
        error
            .to_string()
            .contains("recorded with core gth-testcore other"),
        "{error}"
    );

    std::fs::write(path.join("meta.toml"), &meta).unwrap();
    let game_toml = path.join("game.toml");
    let text = std::fs::read_to_string(&game_toml).unwrap();
    std::fs::write(&game_toml, text.replace("frames = 3", "frames = 4")).unwrap();
    assert!(open_error().contains("game.toml doesn't have the SHA-1"));
    std::fs::write(&game_toml, text).unwrap();

    let other = dir.0.join("other.gthc");
    std::fs::write(&other, b"other content").unwrap();
    let recording = Recording::open(&path).unwrap();
    let error = Replayer::load(
        recording,
        gth_test_support::testcore_path(),
        Some(&other),
        &std::env::temp_dir(),
    )
    .err()
    .unwrap();
    assert!(error.to_string().contains("content"), "{error}");

    let recording = Recording::open(&path).unwrap();
    let error = Replayer::load(
        recording,
        gth_test_support::testcore_path(),
        None,
        &std::env::temp_dir(),
    )
    .err()
    .unwrap();
    assert!(matches!(error, Error::Mismatch { .. }), "{error}");
    assert!(error.to_string().contains("none was given"), "{error}");

    std::fs::remove_file(path.join("meta.toml")).unwrap();
    assert!(open_error().contains("incomplete"));
}

#[test]
fn files_that_expand_past_their_limits_are_refused() {
    let _serial = serial();
    let dir = TempDir::new("record-test");
    let (path, _) = record(&dir.0, 100, 60, &mut Rng(4));
    let meta_path = path.join("meta.toml");
    let meta = std::fs::read_to_string(&meta_path).unwrap();
    let open_error = || Recording::open(&path).unwrap_err().to_string();
    // `len` zero bytes, a few KB compressed.
    let bomb = |len: u64| {
        let mut encoder = zstd::Encoder::new(Vec::new(), 3).unwrap();
        std::io::copy(&mut std::io::repeat(0).take(len), &mut encoder).unwrap();
        let data = encoder.finish().unwrap();
        assert!(data.len() < 16 << 10, "{}", data.len());
        data
    };
    let refused = |name: &str, len: u64, limit: u64| {
        let file = path.join(name);
        let original = std::fs::read(&file).unwrap();
        std::fs::write(&file, bomb(len)).unwrap();
        let error = open_error();
        let expected = format!("{name} expands past its limit of {limit} bytes");
        assert!(error.contains(&expected), "{error}");
        std::fs::write(&file, original).unwrap();
    };

    let recording = Recording::open(&path).unwrap();
    let state = recording.start_state.len() as u64;
    let vars = recording.game.ram.len() as u64;
    refused("start.state", 8 << 20, state);
    refused("inputs.bin", 8 << 20, 8 + 3 * 100);
    refused("checks.bin", 8 << 20, 12 + 2 * (24 + 9 * vars));

    // A lying start size is capped at 64 MiB.
    let size = format!("size = {state}");
    assert!(meta.contains(&size));
    std::fs::write(&meta_path, meta.replacen(&size, "size = 1099511627776", 1)).unwrap();
    refused("start.state", (64 << 20) + 1, 64 << 20);

    // The largest frame count allowed still bounds inputs.bin; a larger one is refused.
    let frames = |n: u64| {
        assert!(meta.contains("frames = 100"));
        let text = meta.replacen("frames = 100", &format!("frames = {n}"), 1);
        std::fs::write(&meta_path, text).unwrap();
    };
    frames(1 << 24);
    refused("inputs.bin", 64 << 20, 8 + 3 * (1 << 24));
    for n in [(1 << 24) + 1, i64::MAX as u64] {
        frames(n);
        let error = open_error();
        assert!(error.contains("the most is 16777216"), "{error}");
    }
    std::fs::write(&meta_path, &meta).unwrap();
    Recording::open(&path).unwrap();

    // checks.bin's size past the ceiling, behind a real inputs.bin of 2^24 frames: one step,
    // ending on the last.
    frames(1 << 24);
    let text = std::fs::read_to_string(&meta_path).unwrap();
    let steps = format!("steps = {}", recording.meta.steps);
    assert!(text.contains(&steps) && text.contains("checks_every = 60"));
    let text =
        text.replacen(&steps, "steps = 1", 1)
            .replacen("checks_every = 60", "checks_every = 1", 1);
    std::fs::write(&meta_path, text).unwrap();
    let mut inputs = vec![0; 8 + 3 * (1 << 24)];
    inputs[..8].copy_from_slice(b"GTHINPUT");
    *inputs.last_mut().unwrap() = 1;
    let inputs = zstd::encode_all(inputs.as_slice(), 3).unwrap();
    std::fs::write(path.join("inputs.bin"), inputs).unwrap();
    let len = 12 + (1u64 << 24) * (24 + 9 * vars);
    let error = open_error();
    let expected = format!("checks.bin would be {len} bytes; the most is 268435456");
    assert!(error.contains(&expected), "{error}");
}

#[test]
fn the_recorder_stops_where_open_would_refuse() {
    let _serial = serial();
    let dir = TempDir::new("record-test");
    // So many RAM variables that checks.bin reaches its 256 MiB ceiling within 300 frames.
    let mut game = testcore_game();
    let var = game.ram["score"].clone();
    let vars = 100_000;
    for i in game.ram.len()..vars {
        game.ram.insert(format!("filler{i}"), var.clone());
    }
    let most = ((256u64 << 20) - 12) / (24 + 9 * vars as u64);
    let most = u32::try_from(most).unwrap();
    let content = content(&dir.0);
    let mut core = load_testcore(&game, Some(&content));
    let path = dir.0.join("big.gthrec");
    let mut recorder = Recorder::create(&path, &mut core, &game, Some(&content), info(1)).unwrap();
    recorder.run(&mut core, most - 1, 0).unwrap();
    // Two frames would pass the ceiling: none of the step runs, and one still fits.
    let error = recorder.run(&mut core, 2, 0).unwrap_err();
    assert!(matches!(error, Error::Mismatch { .. }), "{error}");
    assert!(error.to_string().contains("checks.bin would be"), "{error}");
    assert_eq!(recorder.frames(), u64::from(most - 1));
    recorder.run(&mut core, 1, 0).unwrap();
    assert!(recorder.run(&mut core, 1, 0).is_err());
    let path = recorder.finish(&mut core).unwrap();
    let recording = Recording::open(&path).unwrap();
    assert_eq!(recording.meta.frames, u64::from(most));
}

#[test]
fn a_core_that_repeats_its_frame_replays_the_same_frames() {
    let _serial = serial();
    let dir = TempDir::new("record-test");
    let mut game = testcore_game();
    // The test core sends no new frame while no button is held.
    game.core_options
        .insert("gth_testcore_dupe".into(), "on".into());
    let content = content(&dir.0);
    let mut core = load_testcore(&game, Some(&content));
    // Ends on a frame with no button, which repeats the last one drawn (A held).
    core.run_inputs(&game.reset_inputs().unwrap());
    let path = dir.0.join("dupe.gthrec");
    let mut recorder = Recorder::create(&path, &mut core, &game, Some(&content), info(1)).unwrap();
    // Repeated frames, checked every frame, then drawn ones.
    recorder.run(&mut core, 3, 0).unwrap();
    recorder.run(&mut core, 3, RetroButton::A.bit()).unwrap();
    let path = recorder.finish(&mut core).unwrap();
    drop(core);
    let recording = Recording::open(&path).unwrap();
    assert_eq!(recording.game.core_options["gth_testcore_dupe"], "on");
    let mut replayer = Replayer::load(
        recording,
        gth_test_support::testcore_path(),
        Some(&content),
        &std::env::temp_dir(),
    )
    .unwrap();
    assert_eq!(replayer.run_to_end().unwrap(), 6);
}

#[test]
fn a_minute_at_60_fps_is_under_100_kb() {
    let _serial = serial();
    let dir = TempDir::new("record-test");
    let game = testcore_game();
    let mut core = load_testcore(&game, Some(&content(&dir.0)));
    let path = dir.0.join("minute.gthrec");
    let mut recorder = Recorder::create(&path, &mut core, &game, None, info(60)).unwrap();
    let mut rng = Rng(11);
    // A policy at frameskip 4: a random action every 4 frames, as RetroEnv records.
    let table = gth_config::ActionSpace::new(&game.buttons).joypad_table();
    for _ in 0..3600 / 4 {
        let action = (rng.next() % table.len() as u64) as usize;
        recorder.run(&mut core, 4, table[action]).unwrap();
    }
    let path = recorder.finish(&mut core).unwrap();
    let size: u64 = std::fs::read_dir(&path)
        .unwrap()
        .map(|entry| entry.unwrap().metadata().unwrap().len())
        .sum();
    assert!(size < 100_000, "{size} bytes");
    let recording = Recording::open(&path).unwrap();
    assert_eq!((recording.meta.frames, recording.meta.steps), (3600, 900));
    assert_eq!(recording.meta.content, None);
    assert_eq!(recording.meta.fps, 60.0);
}

/// A shard's members, by name.
fn shard_members(path: &Path) -> BTreeMap<String, Vec<u8>> {
    let data = std::fs::read(path).unwrap();
    let archive = rawzip::ZipArchive::from_slice(&data).unwrap();
    let mut members = BTreeMap::new();
    let mut entries = archive.entries();
    while let Some(entry) = entries.next_entry().unwrap() {
        assert_eq!(entry.compression_method(), rawzip::CompressionMethod::STORE);
        let name = String::from_utf8_lossy(entry.file_path().as_ref()).into_owned();
        let local = archive.get_entry(entry.wayfinder()).unwrap();
        members.insert(name, local.data().to_vec());
    }
    members
}

/// An `.npy` member's data, after its header.
fn npy_data(member: &[u8]) -> &[u8] {
    let header_len = u16::from_le_bytes([member[8], member[9]]) as usize;
    &member[10 + header_len..]
}

#[test]
fn a_recording_exports_to_a_shard_of_its_steps() {
    let _serial = serial();
    let dir = TempDir::new("record-test");
    let game = testcore_game();
    let space = gth_config::ActionSpace::new(&game.buttons);
    let table = space.joypad_table();
    let mut core = load_testcore(&game, Some(&content(&dir.0)));
    core.run_inputs(&game.reset_inputs().unwrap());
    let path = dir.0.join("export.gthrec");
    let mut recorder =
        Recorder::create(&path, &mut core, &game, Some(&content(&dir.0)), info(60)).unwrap();
    // Two idle steps, then random actions at frameskip 4, one of them with start held.
    let mut rng = Rng(3);
    let mut masks = vec![0, 0];
    masks.extend((0..60).map(|_| table[(rng.next() % table.len() as u64) as usize]));
    masks[30] |= RetroButton::Start.bit();
    for &mask in &masks {
        recorder.run(&mut core, 4, mask).unwrap();
    }
    recorder.finish(&mut core).unwrap();
    drop(core);

    let options = |steps| gth_record::ShardOptions {
        obs_height: 60,
        obs_width: 80,
        crop: Some(gth_frame::Rect {
            x: 0,
            y: 0,
            width: 320,
            height: 232,
        }),
        rotation: gth_frame::Rotation::Cw90,
        interpolation: gth_frame::Filter::Area,
        maxpool: false,
        color: gth_frame::Color::Rgb,
        steps,
        chunk_samples: NonZeroU32::new(16).unwrap(),
        sprites: false,
        sprite_masks: false,
        harness: BTreeMap::from([("version".into(), "test".into())]),
    };
    let out = dir.0.join("export.npz");
    let mut replayer = replay(&path, &content(&dir.0)).unwrap();
    let summary = gth_record::export(
        &mut replayer,
        &options(gth_record::Steps::Recorded),
        &mut gth_record::KeepAll,
        &out,
    )
    .unwrap();
    drop(replayer);
    // A sample per observation that has a following frame: steps 0-60 of 62. The frame after
    // step 29's observation holds start, so that sample has no label.
    assert_eq!(
        (
            summary.samples,
            summary.frames,
            summary.unlabelled,
            summary.filtered
        ),
        (60, 62 * 4, 1, 0)
    );
    assert_eq!(summary.frame_chunks, 4);
    assert_eq!(summary.bytes, std::fs::metadata(&out).unwrap().len());
    assert!(!dir.0.join("export.npz.partial").exists());

    let members = shard_members(&out);
    let meta: gth_record::ShardMeta = serde_json::from_slice(&members["meta.json"]).unwrap();
    assert_eq!(meta.shard_version, gth_record::SHARD_VERSION);
    assert_eq!(meta.source_id, "export.gthrec");
    assert_eq!(
        (
            meta.samples,
            meta.frames,
            meta.frame_chunks,
            meta.chunk_samples
        ),
        (60, 248, 4, 16)
    );
    assert_eq!(
        (meta.frameskip, meta.orientation, meta.obs_size),
        (Some(4), 90, [60, 80])
    );
    assert_eq!(meta.ram_names, game.ram.keys().cloned().collect::<Vec<_>>());
    assert_eq!(
        (meta.sprite_hw, meta.sprite_screen, meta.sprite_chunks),
        (None, None, None)
    );
    assert!(!members.keys().any(|name| name.starts_with("sprite")));
    assert_eq!(
        (meta.label_source.as_str(), meta.filter.as_str()),
        ("replay", "all")
    );

    // Sample j: step j's last frame, labelled with step j + 1's action (the one chosen after
    // seeing it), in two segments around the unlabelled sample.
    let observed: Vec<usize> = (0..61).filter(|&j| j != 29).collect();
    let direction = npy_data(&members["direction.npy"]);
    let buttons = npy_data(&members["buttons.npy"]);
    let episode_frame = npy_data(&members["episode_frame.npy"]);
    let segment = npy_data(&members["segment.npy"]);
    for (sample, &j) in observed.iter().enumerate() {
        let action = space.action_of(masks[j + 1]).unwrap();
        assert_eq!(direction[sample], action.direction as u8);
        assert_eq!(buttons[sample], action.buttons);
        let frame = u64::from_le_bytes(episode_frame[sample * 8..][..8].try_into().unwrap());
        assert_eq!(frame, (j as u64 + 1) * 4);
        let id = u32::from_le_bytes(segment[sample * 4..][..4].try_into().unwrap());
        assert_eq!(id, u32::from(j > 29), "sample {sample}");
    }
    assert_eq!(npy_data(&members["ram.npy"]).len(), 60 * game.ram.len() * 8);
    // Every replayed frame's action; the frames holding start have none.
    let frame_direction = npy_data(&members["frame_direction.npy"]);
    let frame_buttons = npy_data(&members["frame_buttons.npy"]);
    let frame_labelled = npy_data(&members["frame_labelled.npy"]);
    assert_eq!(frame_labelled.len(), 248);
    for frame in 0..248 {
        let mask = masks[frame / 4];
        match space.action_of(mask) {
            Some(action) => {
                assert_eq!(frame_direction[frame], action.direction as u8);
                assert_eq!(frame_buttons[frame], action.buttons);
                assert_eq!(frame_labelled[frame], 1);
            }
            None => {
                assert_eq!(frame / 4, 30);
                assert_eq!((frame_labelled[frame], frame_buttons[frame]), (0, 0));
            }
        }
    }

    // Frames: the direct replay's, rendered by the same pipeline.
    let mut pipeline = gth_frame::Pipeline::new(
        60,
        80,
        options(gth_record::Steps::Recorded).crop,
        gth_frame::Rotation::Cw90,
        gth_frame::Filter::Area,
        gth_frame::Color::Rgb,
    )
    .unwrap();
    let mut rendered = Vec::new();
    let mut replayer = replay(&path, &content(&dir.0)).unwrap();
    while replayer.step().unwrap().is_some() {
        let mut frame = vec![0; pipeline.out_len()];
        replayer
            .core()
            .with_frame(|f| pipeline.render(f, &mut frame))
            .unwrap();
        rendered.push(frame);
    }
    drop(replayer);
    let expected: Vec<u8> = observed.iter().flat_map(|&j| rendered[j].clone()).collect();
    let decode = |members: &BTreeMap<String, Vec<u8>>, chunks: u32, samples: usize| {
        let mut decoded = Vec::new();
        for chunk in 0..chunks {
            let n = (samples - chunk as usize * 16).min(16);
            let mut out = vec![0; n * pipeline.out_len()];
            let data = &members[&gth_record::chunk_name(chunk)];
            gth_record::decode_frames(data, &mut out, &out_path(&dir)).unwrap();
            decoded.extend(out);
        }
        decoded
    };
    assert!(
        decode(&members, 4, 60) == expected,
        "decoded frames differ from the replay's"
    );

    // Every 8 frames over 4-frame steps: observation m is step 2m + 1's last frame, and its
    // label is the action of the frame right after it (step 2m + 2's), never a later one.
    let every8 = dir.0.join("every8.npz");
    let mut replayer = replay(&path, &content(&dir.0)).unwrap();
    let k = gth_record::Steps::Every(NonZeroU32::new(8).unwrap());
    let summary = gth_record::export(
        &mut replayer,
        &options(k),
        &mut gth_record::KeepAll,
        &every8,
    )
    .unwrap();
    drop(replayer);
    // 31 observations, the last without a following frame; m = 14 is followed by start.
    assert_eq!((summary.samples, summary.unlabelled), (29, 1));
    let members8 = shard_members(&every8);
    let observed8: Vec<usize> = (0..30).filter(|&m| m != 14).collect();
    let direction8 = npy_data(&members8["direction.npy"]);
    let buttons8 = npy_data(&members8["buttons.npy"]);
    for (sample, &m) in observed8.iter().enumerate() {
        let action = space.action_of(masks[2 * m + 2]).unwrap();
        assert_eq!(
            (direction8[sample], buttons8[sample]),
            (action.direction as u8, action.buttons)
        );
    }
    let expected8: Vec<u8> = observed8
        .iter()
        .flat_map(|&m| rendered[2 * m + 1].clone())
        .collect();
    assert!(decode(&members8, 2, 29) == expected8);
    let meta8: gth_record::ShardMeta = serde_json::from_slice(&members8["meta.json"]).unwrap();
    assert_eq!(meta8.frameskip, Some(8));
    assert_eq!(
        (meta8.maxpool, meta8.grayscale, meta8.channels),
        (false, false, 3)
    );

    // Max-pooled gray: each observation is the gray of the per-channel maximum of its step's
    // last two frames, one byte a pixel, as a core keeping its previous frame renders it.
    let pooled = dir.0.join("pooled.npz");
    let mut replayer = replay(&path, &content(&dir.0)).unwrap();
    let gray_options = gth_record::ShardOptions {
        maxpool: true,
        color: gth_frame::Color::Gray,
        ..options(gth_record::Steps::Recorded)
    };
    let summary = gth_record::export(
        &mut replayer,
        &gray_options,
        &mut gth_record::KeepAll,
        &pooled,
    )
    .unwrap();
    drop(replayer);
    assert_eq!(summary.samples, 60);
    let members_pooled = shard_members(&pooled);
    let meta_pooled: gth_record::ShardMeta =
        serde_json::from_slice(&members_pooled["meta.json"]).unwrap();
    assert_eq!(
        (
            meta_pooled.maxpool,
            meta_pooled.grayscale,
            meta_pooled.channels
        ),
        (true, true, 1)
    );
    let mut gray = gth_frame::Pipeline::new(
        60,
        80,
        gray_options.crop,
        gth_frame::Rotation::Cw90,
        gth_frame::Filter::Area,
        gth_frame::Color::Gray,
    )
    .unwrap();
    assert_eq!(gray.out_len(), 60 * 80);
    let mut core = load_testcore(&game, Some(&content(&dir.0)));
    core.set_keep_previous_frame(true);
    let mut replayer = Replayer::new(Recording::open(&path).unwrap(), core).unwrap();
    let (mut pooled_frames, mut unpooled) = (Vec::new(), 0);
    while replayer.step().unwrap().is_some() {
        let (mut frame, mut last) = (vec![0; gray.out_len()], vec![0; gray.out_len()]);
        replayer
            .core()
            .with_frames(|f, previous| {
                gray.render(f, &mut last)?;
                gray.render_max(f, previous.unwrap(), &mut frame)
            })
            .unwrap();
        unpooled += usize::from(frame == last);
        pooled_frames.push(frame);
    }
    drop(replayer);
    let expected_pooled: Vec<u8> = observed
        .iter()
        .flat_map(|&j| pooled_frames[j].clone())
        .collect();
    let mut decoded = Vec::new();
    for chunk in 0..meta_pooled.frame_chunks {
        let n = (60 - chunk as usize * 16).min(16);
        let mut out = vec![0; n * gray.out_len()];
        let data = &members_pooled[&gth_record::chunk_name(chunk)];
        gth_record::decode_frames(data, &mut out, &pooled).unwrap();
        decoded.extend(out);
    }
    assert!(
        decoded == expected_pooled,
        "decoded pooled frames differ from the replay's"
    );
    assert!(
        unpooled < pooled_frames.len(),
        "pooling never changed an observation of the test core"
    );

    // Every 4 frames is the recorded rate here. The playing filter keeps the observation
    // before the first input through game over: the first terminate after one that didn't.
    let every = dir.0.join("every.npz");
    let mut replayer = replay(&path, &content(&dir.0)).unwrap();
    let k = gth_record::Steps::Every(NonZeroU32::new(4).unwrap());
    let summary = gth_record::export(
        &mut replayer,
        &options(k),
        &mut gth_record::Playing::default(),
        &every,
    )
    .unwrap();
    drop(replayer);
    let ram = npy_data(&members["ram.npy"]);
    let names: Vec<String> = game.ram.keys().cloned().collect();
    let terminated = |sample: usize| {
        let values = (names.iter().enumerate())
            .map(|(i, name)| {
                let at = (sample * names.len() + i) * 8;
                (
                    name.clone(),
                    i64::from_le_bytes(ram[at..at + 8].try_into().unwrap()),
                )
            })
            .collect();
        game.terminated(&values).unwrap()
    };
    let first = observed.iter().position(|&j| masks[j + 1] != 0).unwrap();
    let armed = (first..60).find(|&s| !terminated(s)).unwrap();
    let game_over = (armed..60).find(|&s| terminated(s)).unwrap();
    assert!(
        observed[game_over] < 29,
        "the test core's game ends before the unlabelled sample"
    );
    assert_eq!(summary.samples, (game_over + 1 - first) as u64);
    assert_eq!(summary.filtered, 60 - summary.samples);
    let members_every = shard_members(&every);
    assert_eq!(
        npy_data(&members_every["direction.npy"]),
        &direction[first..=game_over]
    );
    let meta: gth_record::ShardMeta = serde_json::from_slice(&members_every["meta.json"]).unwrap();
    assert!(meta.terminated && meta.filter == "playing");
    // The all shard goes on past game over, so its last sample isn't terminated.
    assert_eq!(meta_terminated(&out), terminated(59));
}

fn meta_terminated(path: &Path) -> bool {
    let meta: gth_record::ShardMeta =
        serde_json::from_slice(&shard_members(path)["meta.json"]).unwrap();
    meta.terminated
}

fn out_path(dir: &TempDir) -> PathBuf {
    dir.0.join("export.npz")
}

#[test]
fn an_export_that_fails_leaves_no_shard() {
    let _serial = serial();
    let dir = TempDir::new("record-test");
    let game = testcore_game();
    let mut core = load_testcore(&game, Some(&content(&dir.0)));
    let path = dir.0.join("idle.gthrec");
    let mut recorder = Recorder::create(&path, &mut core, &game, None, info(60)).unwrap();
    recorder.run(&mut core, 10, 0).unwrap();
    recorder.finish(&mut core).unwrap();
    drop(core);
    let out = dir.0.join("bad.npz");
    let mut replayer = Replayer::new(
        Recording::open(&path).unwrap(),
        load_testcore(&game, Some(&content(&dir.0))),
    )
    .unwrap();
    let options = gth_record::ShardOptions {
        obs_height: 60,
        obs_width: 80,
        // Wider than the test core's 320-pixel frame.
        crop: Some(gth_frame::Rect {
            x: 0,
            y: 0,
            width: 400,
            height: 10,
        }),
        rotation: gth_frame::Rotation::None,
        interpolation: gth_frame::Filter::Area,
        maxpool: false,
        color: gth_frame::Color::Rgb,
        steps: gth_record::Steps::Every(NonZeroU32::new(1).unwrap()),
        chunk_samples: NonZeroU32::new(8).unwrap(),
        sprites: false,
        sprite_masks: false,
        harness: BTreeMap::new(),
    };
    let error =
        gth_record::export(&mut replayer, &options, &mut gth_record::KeepAll, &out).unwrap_err();
    assert!(matches!(error, Error::Mismatch { .. }), "{error}");
    assert!(error.to_string().contains("crop"), "{error}");
    assert!(!out.exists() && !dir.0.join("bad.npz.partial").exists());
    // Exporting needs a replay from the start.
    let error =
        gth_record::export(&mut replayer, &options, &mut gth_record::KeepAll, &out).unwrap_err();
    assert!(error.to_string().contains("already started"), "{error}");
}

#[test]
fn a_rewound_recording_replays_as_one_run() {
    use gth_record::{RewindCause, RewindMeta};
    let _serial = serial();
    let dir = TempDir::new("record-test");
    let game = testcore_game();
    let content = content(&dir.0);
    let mut core = load_testcore(&game, Some(&content));
    core.run_inputs(&game.reset_inputs().unwrap());
    let path = dir.0.join("rec.gthrec");
    let mut recorder = Recorder::create(&path, &mut core, &game, Some(&content), info(7)).unwrap();
    let mut rng = Rng(3);
    let mut random_steps = |recorder: &mut Recorder, core: &mut Core, steps: usize| {
        for _ in 0..steps {
            let frames = (1 + rng.next() % 6) as u32;
            recorder.run(core, frames, rng.next() as u16).unwrap();
        }
    };
    random_steps(&mut recorder, &mut core, 10);
    let branch = recorder.frames();
    let state = core.serialize().unwrap();
    random_steps(&mut recorder, &mut core, 10);
    let rewind = |frame, clip: &str| RewindMeta {
        frame,
        cause: RewindCause::Manual,
        clip: clip.into(),
    };
    // Only the end of a step, and not past the end.
    let end = recorder.frames();
    let mid_step = (branch + 1..end)
        .find(|&frame| !recorder.inputs()[frame as usize - 1].step_end)
        .unwrap();
    assert!(matches!(
        recorder.rewind(rewind(mid_step, "x")),
        Err(Error::Mismatch { .. })
    ));
    assert!(matches!(
        recorder.rewind(rewind(end + 1, "x")),
        Err(Error::Mismatch { .. })
    ));
    // A rewind to a later frame, then one to an earlier frame: the first leaves the timeline.
    random_steps(&mut recorder, &mut core, 3);
    let later = recorder.frames();
    let later_state = core.serialize().unwrap();
    random_steps(&mut recorder, &mut core, 5);
    core.unserialize(&later_state).unwrap();
    recorder.rewind(rewind(later, "later.gthrec")).unwrap();
    random_steps(&mut recorder, &mut core, 5);
    core.unserialize(&state).unwrap();
    recorder.rewind(rewind(branch, "branch.gthrec")).unwrap();
    assert_eq!(recorder.frames(), branch);
    assert_eq!(recorder.inputs().len() as u64, branch);
    assert_eq!(recorder.rewinds(), [rewind(branch, "branch.gthrec")]);
    random_steps(&mut recorder, &mut core, 10);
    let frames = recorder.frames();
    let path = recorder.finish(&mut core).unwrap();
    drop(core);

    // The checks (RAM hash and frame hash) after the rewinds came from the rewound states:
    // replaying the spliced log from the start reproduces them, the last one included.
    let recording = Recording::open(&path).unwrap();
    assert_eq!(recording.meta.frames, frames);
    assert_eq!(recording.meta.rewind, [rewind(branch, "branch.gthrec")]);
    assert_eq!(recording.meta.branch, None);
    let mut replayer = replay(&path, &content).unwrap();
    assert_eq!(replayer.run_to_end().unwrap(), frames);
}

/// The testcore game with its sprite list on (docs/libretro.md, "Test core").
fn sprite_game() -> GameConfig {
    let mut game = testcore_game();
    game.sprite_hw = Some(gth_config::SpriteHw::Testcore);
    game.core_options
        .insert("gth_testcore_sprites".into(), "on".into());
    game
}

fn sprite_options(steps: gth_record::Steps) -> gth_record::ShardOptions {
    gth_record::ShardOptions {
        obs_height: 30,
        obs_width: 40,
        crop: None,
        rotation: gth_frame::Rotation::None,
        interpolation: gth_frame::Filter::Area,
        maxpool: false,
        color: gth_frame::Color::Rgb,
        steps,
        chunk_samples: NonZeroU32::new(64).unwrap(),
        sprites: true,
        sprite_masks: false,
        harness: BTreeMap::new(),
    }
}

fn export_sprites(
    game: &GameConfig,
    path: &Path,
    content: &Path,
    steps: gth_record::Steps,
    out: &Path,
) -> gth_record::Result<gth_record::ShardSummary> {
    let mut replayer = replay_game(game, path, content)?;
    gth_record::export(
        &mut replayer,
        &sprite_options(steps),
        &mut gth_record::KeepAll,
        out,
    )
}

/// Every replayed frame's sprite list (docs/recording-format.md, "Sprite labels"): frame index
/// i's records are the list read before frame i + 1 ran, the same at every observation rate.
#[test]
fn a_shard_holds_every_frame_s_sprite_list() {
    let _serial = serial();
    let dir = TempDir::new("record-test");
    let game = sprite_game();
    let frames = u64::from(gth_record::SPRITE_CHUNK_FRAMES) + 300;
    let (path, _) = record_game(&game, &dir.0, frames, 60, &mut Rng(9));
    let content = content(&dir.0);
    let every = |k| gth_record::Steps::Every(NonZeroU32::new(k).unwrap());
    let out = dir.0.join("sprites.npz");
    let summary = export_sprites(&game, &path, &content, every(4), &out).unwrap();
    let members = shard_members(&out);
    let meta: gth_record::ShardMeta = serde_json::from_slice(&members["meta.json"]).unwrap();
    assert_eq!(meta.sprite_hw.as_deref(), Some("testcore"));
    assert_eq!(meta.sprite_screen, Some([320, 240]));
    assert_eq!(
        (meta.sprite_chunk_frames, meta.sprite_chunks),
        (Some(gth_record::SPRITE_CHUNK_FRAMES), Some(2))
    );

    // The direct replay's lists, read before each frame.
    let recording = Recording::open(&path).unwrap();
    let mut core = load_testcore(&game, Some(&content));
    core.unserialize(&recording.start_state).unwrap();
    let stream =
        gth_sprites::SpriteStream::bind(gth_config::SpriteHw::Testcore, &mut core).unwrap();
    let mut list = Vec::new();
    let (mut offsets, mut records) = (vec![0u64], Vec::new());
    for input in &recording.inputs {
        stream.read(&mut core, &mut list).unwrap();
        list.iter().for_each(|sprite| sprite.encode(&mut records));
        offsets.push(offsets.last().unwrap() + list.len() as u64);
        core.run_frames(1, input.buttons);
    }
    drop(core);
    assert_eq!(offsets.len() as u64, frames + 1);
    // Lives (the markers after the square's) change during the recording.
    assert!(offsets.windows(2).any(|w| w[1] - w[0] > 1));
    assert_eq!(summary.sprites, *offsets.last().unwrap());

    let shard_offsets: Vec<u64> = npy_data(&members["sprite_offsets.npy"])
        .as_chunks::<8>()
        .0
        .iter()
        .map(|b| u64::from_le_bytes(*b))
        .collect();
    assert_eq!(shard_offsets, offsets);
    let chunk_frames = gth_record::SPRITE_CHUNK_FRAMES as usize;
    let mut decoded = Vec::new();
    for chunk in 0..2 {
        let first = offsets[chunk * chunk_frames];
        let end = offsets[((chunk + 1) * chunk_frames).min(frames as usize)];
        decoded.extend(
            gth_record::decode_sprites(
                &members[&gth_record::sprite_chunk_name(chunk as u32)],
                (end - first) as usize,
                &out,
            )
            .unwrap(),
        );
    }
    assert_eq!(decoded, records);

    // The sprite members don't depend on the observation rate.
    for steps in [every(1), every(7), gth_record::Steps::Recorded] {
        let other = dir.0.join("other.npz");
        export_sprites(&game, &path, &content, steps, &other).unwrap();
        let other_members = shard_members(&other);
        for (name, data) in &members {
            if name.starts_with("sprite") {
                assert_eq!(&other_members[name], data, "{name} at {steps:?}");
            }
        }
        std::fs::remove_file(&other).unwrap();
    }
}

/// `sprites: true` fails, saying why and leaving no shard, when the game has no `sprite_hw`
/// or the core can't give its list.
#[test]
fn a_sprite_export_without_a_sprite_stream_says_why() {
    let _serial = serial();
    let dir = TempDir::new("record-test");
    let content = content(&dir.0);
    let out = dir.0.join("none.npz");
    let every = gth_record::Steps::Every(NonZeroU32::new(1).unwrap());

    let plain = testcore_game();
    let (path, _) = record_game(&plain, &dir.0, 20, 60, &mut Rng(2));
    let error = export_sprites(&plain, &path, &content, every, &out).unwrap_err();
    assert!(matches!(error, Error::Mismatch { .. }), "{error}");
    assert!(error.to_string().contains("no sprite_hw"), "{error}");
    assert!(!out.exists() && !dir.0.join("none.npz.partial").exists());

    // sprite_hw set, but the core never offered its areas (the sprites option is off).
    let mut no_areas = testcore_game();
    no_areas.sprite_hw = Some(gth_config::SpriteHw::Testcore);
    std::fs::remove_dir_all(&path).unwrap();
    let (path, _) = record_game(&no_areas, &dir.0, 20, 60, &mut Rng(2));
    let error = export_sprites(&no_areas, &path, &content, every, &out).unwrap_err();
    assert!(
        error
            .to_string()
            .contains("no testcore sprite stream from core gth-testcore"),
        "{error}"
    );
    assert!(
        error.to_string().contains("named-area interface"),
        "{error}"
    );
    assert!(!out.exists());
}

/// Each board binds itself: the named-area check is the area-reading boards' own, so a board
/// whose decoder isn't written says so on any core, with or without the area interface.
#[test]
fn a_board_without_a_decoder_says_so_on_any_core() {
    use gth_config::SpriteHw;
    let _serial = serial();
    let dir = TempDir::new("record-test");
    let content = content(&dir.0);
    for game in [testcore_game(), sprite_game()] {
        let has_areas = game.core_options.contains_key("gth_testcore_sprites");
        let mut core = load_testcore(&game, Some(&content));
        assert_eq!(core.has_areas(), has_areas);
        for hw in SpriteHw::ALL {
            let result = gth_sprites::SpriteStream::bind(hw, &mut core);
            let expected = match hw {
                SpriteHw::Testcore if has_areas => None,
                SpriteHw::Psikyo | SpriteHw::Testcore if !has_areas => {
                    Some("named-area interface".to_owned())
                }
                SpriteHw::Psikyo => Some("no area \"Psikyo sprite lists\"".to_owned()),
                _ => Some(format!(
                    "no {} sprite stream from core gth-testcore {}: decoder not written",
                    hw.name(),
                    env!("CARGO_PKG_VERSION")
                )),
            };
            match (result, expected) {
                (Ok(_), None) => {}
                (Err(error), Some(expected)) => {
                    assert!(matches!(error, gth_sprites::Error::Unavailable { .. }));
                    assert!(error.to_string().contains(&expected), "{hw:?}: {error}");
                }
                (result, expected) => panic!("{hw:?}: {:?}, expected {expected:?}", result.err()),
            }
        }
        drop(core);
    }
}

/// Each kept sample's owner plane (docs/recording-format.md, "Sprite masks"): the plane of
/// the frame its observation shows, chunked as the frames, whose sprite codes index the list
/// read before that frame.
#[test]
fn a_shard_holds_each_sample_s_owner_plane() {
    let _serial = serial();
    let dir = TempDir::new("record-test");
    let game = sprite_game();
    let frames = 400;
    let (path, _) = record_game(&game, &dir.0, frames, 60, &mut Rng(5));
    let content = content(&dir.0);
    let out = dir.0.join("masks.npz");
    let options = gth_record::ShardOptions {
        chunk_samples: NonZeroU32::new(16).unwrap(),
        sprite_masks: true,
        ..sprite_options(gth_record::Steps::Every(NonZeroU32::new(3).unwrap()))
    };
    let mut replayer = replay_game(&game, &path, &content).unwrap();
    let summary =
        gth_record::export(&mut replayer, &options, &mut gth_record::KeepAll, &out).unwrap();
    drop(replayer);
    let members = shard_members(&out);
    let meta: gth_record::ShardMeta = serde_json::from_slice(&members["meta.json"]).unwrap();
    assert_eq!(meta.shard_version, gth_record::SHARD_VERSION);
    assert_eq!(
        meta.sprite_mask_codes,
        Some(gth_record::SpriteMaskCodes {
            backdrop: 0,
            first_sprite: 1,
            layers: BTreeMap::from([("buttons".into(), 0xFF01), ("square".into(), 0xFF00)]),
        })
    );
    let episode_frame: Vec<u64> = npy_data(&members["episode_frame.npy"])
        .as_chunks::<8>()
        .0
        .iter()
        .map(|b| u64::from_le_bytes(*b))
        .collect();
    assert_eq!(episode_frame.len() as u64, summary.samples);
    // Some samples are dropped as unlabelled, so the planes follow the kept samples.
    assert!(
        summary.unlabelled > 0,
        "the recording presses start or select"
    );

    // The direct replay's planes after each frame, with the list read before it.
    let recording = Recording::open(&path).unwrap();
    let mut core = load_testcore(&game, Some(&content));
    core.unserialize(&recording.start_state).unwrap();
    let mut stream =
        gth_sprites::SpriteStream::bind(gth_config::SpriteHw::Testcore, &mut core).unwrap();
    stream.bind_masks(&mut core).unwrap();
    let (mut list, mut planes) = (Vec::new(), BTreeMap::new());
    for (i, input) in recording.inputs.iter().enumerate() {
        stream.read(&mut core, &mut list).unwrap();
        core.run_frames(1, input.buttons);
        let frame = i as u64 + 1;
        if episode_frame.contains(&frame) {
            let mut plane = Vec::new();
            stream.read_mask(&mut core, &list, &mut plane).unwrap();
            planes.insert(frame, plane);
        }
    }
    drop(core);
    let expected: Vec<u8> = episode_frame
        .iter()
        .flat_map(|f| &planes[f])
        .copied()
        .collect();
    // Some planes show a sprite over the square (lives markers are drawn over it at times).
    assert!(
        expected
            .as_chunks::<2>()
            .0
            .iter()
            .any(|c| u16::from_le_bytes(*c) == 2)
    );

    let plane_len = 320 * 240 * 2;
    let mut decoded = Vec::new();
    for chunk in 0..meta.frame_chunks {
        assert!(members.contains_key(&gth_record::chunk_name(chunk)));
        let samples = (summary.samples as usize - 16 * chunk as usize).min(16);
        let mut out_chunk = vec![0; samples * plane_len];
        gth_record::decode_sprite_masks(
            &members[&gth_record::sprite_mask_chunk_name(chunk)],
            &mut out_chunk,
            &out,
        )
        .unwrap();
        decoded.extend(out_chunk);
    }
    assert!(!members.contains_key(&gth_record::sprite_mask_chunk_name(meta.frame_chunks)));
    assert!(
        decoded == expected,
        "the shard's planes differ from the replay's"
    );

    // Masks need the lists.
    let no_sprites = gth_record::ShardOptions {
        sprites: false,
        ..options
    };
    let mut replayer = replay_game(&game, &path, &content).unwrap();
    let error = gth_record::export(
        &mut replayer,
        &no_sprites,
        &mut gth_record::KeepAll,
        &out_path(&dir),
    )
    .unwrap_err();
    assert!(
        error
            .to_string()
            .contains("sprite masks need the sprite lists"),
        "{error}"
    );
}

/// A board read after the frame ([`gth_sprites::ReadTiming::AfterFrame`]: the test core with
/// `gth_testcore_sprites = "after"`, which exposes the list the last frame drew) labels each
/// frame with its own list: the shard's lists and owner planes are those of the same play
/// with the list read before the frame ("on"), byte for byte. Read at the wrong timing, every
/// frame would get its neighbour's list, which a direct replay shows differs.
#[test]
fn an_after_frame_board_labels_each_frame_with_its_own_list() {
    use gth_sprites::ReadTiming;
    let _serial = serial();
    let dir = TempDir::new("record-test");
    let content = content(&dir.0);
    let mut after = sprite_game();
    after
        .core_options
        .insert("gth_testcore_sprites".into(), "after".into());
    let options = gth_record::ShardOptions {
        chunk_samples: NonZeroU32::new(16).unwrap(),
        sprite_masks: true,
        ..sprite_options(gth_record::Steps::Every(NonZeroU32::new(3).unwrap()))
    };
    let mut shards = Vec::new();
    for (name, game) in [("before", sprite_game()), ("after", after.clone())] {
        let rec_dir = dir.0.join(name);
        std::fs::create_dir(&rec_dir).unwrap();
        let (path, _) = record_game(&game, &rec_dir, 400, 60, &mut Rng(5));
        let out = dir.0.join(format!("{name}.npz"));
        let mut replayer = replay_game(&game, &path, &content).unwrap();
        gth_record::export(&mut replayer, &options, &mut gth_record::KeepAll, &out).unwrap();
        drop(replayer);
        shards.push((path, shard_members(&out)));
    }
    let (before, after_members) = (&shards[0].1, &shards[1].1);
    let sprite_members: Vec<&String> = before
        .keys()
        .filter(|name| name.starts_with("sprite"))
        .collect();
    assert!(sprite_members.len() >= 3, "{sprite_members:?}");
    for name in sprite_members {
        assert!(after_members[name] == before[name], "{name} differs");
    }

    // The direct replay: the after-frame stream binds with its timing, and its list after
    // frame f is the before-frame list of f, not of f + 1 (which the square's moves change).
    let recording = Recording::open(&shards[1].0).unwrap();
    let mut core = load_testcore(&after, Some(&content));
    core.unserialize(&recording.start_state).unwrap();
    let stream =
        gth_sprites::SpriteStream::bind(gth_config::SpriteHw::Testcore, &mut core).unwrap();
    assert_eq!(stream.timing(), ReadTiming::AfterFrame);
    let mut lists = Vec::new();
    for input in &recording.inputs {
        let mut list = Vec::new();
        stream.before_frame(&mut core, &mut list).unwrap();
        assert!(
            list.is_empty(),
            "before_frame reads nothing for an after-frame board"
        );
        core.run_frames(1, input.buttons);
        stream.after_frame(&mut core, &mut list).unwrap();
        lists.push(list);
    }
    drop(core);
    let mut records = Vec::new();
    lists
        .iter()
        .flatten()
        .for_each(|sprite| sprite.encode(&mut records));
    let first_chunk = gth_record::decode_sprites(
        &after_members[&gth_record::sprite_chunk_name(0)],
        lists.iter().map(Vec::len).sum(),
        &dir.0,
    )
    .unwrap();
    assert_eq!(first_chunk, records);
    assert!(
        lists.windows(2).any(|w| w[0] != w[1]),
        "the lists change, so a one-frame shift would show"
    );
}

/// Records `frames` frames from the reset script's end, A (the test core's scoring button)
/// held on every frame for which `hold` is true, one frame per step as gth-play records.
fn record_holding(dir: &Path, frames: u64, hold: impl Fn(u64) -> bool) -> PathBuf {
    let game = testcore_game();
    let content = content(dir);
    let mut core = load_testcore(&game, Some(&content));
    core.run_inputs(&game.reset_inputs().unwrap());
    let path = dir.join(format!("hold-{frames}.gthrec"));
    let mut recorder = Recorder::create(&path, &mut core, &game, Some(&content), info(5)).unwrap();
    for frame in 0..frames {
        let buttons = if hold(frame) { RetroButton::A.bit() } else { 0 };
        recorder.run(&mut core, 1, buttons).unwrap();
    }
    recorder.finish(&mut core).unwrap()
}

#[test]
fn a_replay_stops_where_the_episode_first_terminates() {
    let _serial = serial();
    let dir = TempDir::new("record-test");
    let game = testcore_game();
    let content = content(&dir.0);
    // A held on every other frame: the score climbs past 20 well inside 200 frames.
    let path = record_holding(&dir.0, 200, |frame| frame % 2 == 0);

    // The first terminated frame, found frame by frame.
    let mut replayer = replay(&path, &content).unwrap();
    let first = loop {
        replayer
            .run_frame()
            .unwrap()
            .expect("terminates before the end");
        let ram = replayer.read_ram_vars().unwrap();
        if game.terminated(&ram).unwrap() {
            break (replayer.frame(), ram);
        }
    };
    drop(replayer);
    assert!(first.0 > 1 && first.0 < 200, "{first:?}");

    let mut replayer = replay(&path, &content).unwrap();
    let stopped = replayer.run_until_terminated(&game, 1_000).unwrap();
    assert_eq!(
        stopped,
        gth_record::Stopped {
            frame: first.0,
            ram: first.1.clone(),
            terminated: true
        }
    );
    assert_eq!(replayer.frame(), first.0, "nothing replayed past it");
    drop(replayer);

    // The cap comes first: stopped there, not terminated.
    let mut replayer = replay(&path, &content).unwrap();
    let capped = replayer.run_until_terminated(&game, first.0 - 1).unwrap();
    assert_eq!((capped.frame, capped.terminated), (first.0 - 1, false));
    assert!(capped.ram["score"] < first.1["score"]);
    drop(replayer);

    // The recording ends first: stopped at its last frame.
    let short = record_holding(&dir.0, first.0 - 1, |frame| frame % 2 == 0);
    let mut replayer = replay(&short, &content).unwrap();
    let ended = replayer.run_until_terminated(&game, 1_000).unwrap();
    assert_eq!((ended.frame, ended.terminated), (first.0 - 1, false));
    assert_eq!(
        ended.ram, capped.ram,
        "the same frames as the capped replay"
    );
    drop(replayer);

    // Another config's variables are checked against the core's memory first.
    let mut far = game.clone();
    let mut score = *far.ram["score"].plain().unwrap();
    score.location = gth_config::Location::Memory {
        memory: MemoryId::SystemRam,
        offset: 1 << 30,
    };
    far.ram
        .insert("score".into(), gth_config::RamValue::Plain(score));
    let mut replayer = replay(&path, &content).unwrap();
    assert!(matches!(
        replayer.run_until_terminated(&far, 1_000),
        Err(Error::Core(gth_core::Error::Ram { .. }))
    ));
}

#[test]
fn an_option_that_changes_only_the_frames_replays_without_frame_checks() {
    let _serial = serial();
    let dir = TempDir::new("record-test");
    let game = testcore_game();
    let content = content(&dir.0);
    let mut core = load_testcore(&game, Some(&content));
    core.run_inputs(&game.reset_inputs().unwrap());
    let path = dir.0.join("framing.gthrec");
    let mut recorder = Recorder::create(&path, &mut core, &game, Some(&content), info(2)).unwrap();
    recorder
        .run(&mut core, 6, RetroButton::Right.bit())
        .unwrap();
    let path = recorder.finish(&mut core).unwrap();
    drop(core);
    // Drawing the buffered sprite list changes the frames, not the RAM.
    let options = BTreeMap::from([("gth_testcore_sprites".to_string(), "on".to_string())]);

    let mut changed = game.clone();
    changed.core_options.extend(options.clone());
    let recording = Recording::open(&path).unwrap();
    let mut replayer = Replayer::new(recording, load_testcore(&changed, Some(&content))).unwrap();
    let error = replayer.run_to_end().err().unwrap();
    assert!(error.to_string().contains("frame hash differs"), "{error}");
    drop(replayer);

    let system = std::env::temp_dir();
    let open = |options: &BTreeMap<String, String>| {
        let recording = Recording::open(&path).unwrap();
        let testcore = gth_test_support::testcore_path();
        Replayer::load_with_options(recording, testcore, Some(&content), &system, options).unwrap()
    };
    let mut replayer = open(&options);
    assert!(!replayer.compares_frames());
    assert_eq!(
        replayer.core().option("gth_testcore_sprites").as_deref(),
        Some("on")
    );
    assert_eq!(replayer.run_to_end().unwrap(), 6);
    drop(replayer);

    // The recording's own value keeps the frame checks.
    let same = BTreeMap::from([(
        "gth_testcore_step".to_string(),
        game.core_options["gth_testcore_step"].clone(),
    )]);
    let mut replayer = open(&same);
    assert!(replayer.compares_frames());
    assert_eq!(replayer.run_to_end().unwrap(), 6);
    drop(replayer);

    // With frame checks off, the RAM checks still run: a tampered input desyncs.
    tamper(&path, 3);
    let mut replayer = open(&options);
    assert!(!replayer.compares_frames());
    let error = replayer.run_to_end().err().unwrap();
    assert!(error.to_string().contains("RAM variable"), "{error}");
}

/// The testcore game as a disc (docs/games.md, "Discs"): `disc.cue` naming two tracks, written
/// into `dir` with the hashes in its config. The test core seeds its PRNG with the tracks.
fn disc(dir: &Path) -> (GameConfig, PathBuf) {
    let tracks: [(&str, &[u8]); 2] = [
        ("Disc (Track 1).bin", b"a data track"),
        ("Disc (Track 2).bin", b"an audio track"),
    ];
    let mut game = testcore_game();
    game.content.file = "disc.cue".into();
    game.content.hashes = None;
    game.content.parents.clear();
    game.content.tracks = (tracks.iter())
        .map(|(file, bytes)| {
            std::fs::write(dir.join(file), bytes).unwrap();
            gth_config::Track {
                file: (*file).into(),
                size: bytes.len() as u64,
                sha1: gth_config::sha1_hex(bytes),
                crc32: "00000000".into(),
            }
        })
        .collect();
    let cue = dir.join("disc.cue");
    std::fs::write(
        &cue,
        "FILE \"Disc (Track 1).bin\" BINARY\n  TRACK 01 MODE1/2352\n    INDEX 01 00:00:00\n\
         FILE \"Disc (Track 2).bin\" BINARY\n  TRACK 02 AUDIO\n    INDEX 01 00:00:00\n",
    )
    .unwrap();
    // The config parses back: the disc kind is a valid game.toml.
    let game = GameConfig::parse(&game.to_toml(), "disc").unwrap();
    (game, cue)
}

#[test]
fn a_disc_records_its_tracks_and_replays_only_on_them() {
    let _serial = serial();
    let dir = TempDir::new("record-disc");
    let (game, cue) = disc(&dir.0);
    assert_eq!(
        gth_config::find_file(&dir.0, &game.content).unwrap(),
        Some(cue.clone())
    );
    let mut core = load_testcore(&game, Some(&cue));
    core.run_inputs(&game.reset_inputs().unwrap());
    let path = dir.0.join("rec.gthrec");
    let mut recorder = Recorder::create(&path, &mut core, &game, Some(&cue), info(30)).unwrap();
    let mut rng = Rng(9);
    while recorder.frames() < 600 {
        recorder.run(&mut core, 3, rng.next() as u16).unwrap();
    }
    let path = recorder.finish(&mut core).unwrap();
    drop(core);

    let recording = Recording::open(&path).unwrap();
    let content = recording.meta.content.as_ref().unwrap();
    assert_eq!((content.file.as_str(), &content.sha1), ("disc.cue", &None));
    let tracks: Vec<_> = (content.tracks.iter())
        .map(|track| (track.file.as_str(), track.sha1.as_str()))
        .collect();
    assert_eq!(
        tracks,
        [
            ("Disc (Track 1).bin", game.content.tracks[0].sha1.as_str()),
            ("Disc (Track 2).bin", game.content.tracks[1].sha1.as_str()),
        ]
    );
    let meta = std::fs::read_to_string(path.join("meta.toml")).unwrap();

    let load = |cue: &Path| {
        Replayer::load(
            Recording::open(&path).unwrap(),
            gth_test_support::testcore_path(),
            Some(cue),
            &std::env::temp_dir(),
        )
    };
    assert_eq!(load(&cue).unwrap().run_to_end().unwrap(), 600);

    // A renamed dump of the same disc replays: its own cue sheet names its own files.
    let renamed = dir.0.join("renamed");
    std::fs::create_dir(&renamed).unwrap();
    for (i, track) in game.content.tracks.iter().enumerate() {
        std::fs::copy(dir.0.join(&track.file), renamed.join(format!("t{i}.bin"))).unwrap();
    }
    let renamed_cue = renamed.join("Renamed.cue");
    let layout = "FILE t0.bin BINARY\n  TRACK 01 MODE1/2352\n    INDEX 01 00:00:00\n\
         FILE t1.bin BINARY\n  TRACK 02 AUDIO\n    INDEX 01 00:00:00\n";
    std::fs::write(&renamed_cue, layout).unwrap();
    assert_eq!(load(&renamed_cue).unwrap().run_to_end().unwrap(), 600);
    assert_eq!(
        content.layout_sha1.as_deref(),
        Some(gth_config::cue_layout_sha1(&cue).unwrap().as_str())
    );

    // The same tracks in another layout (here a 2-second pregap before track 2): refused.
    let pregap = layout.replace("AUDIO\n", "AUDIO\n    PREGAP 00:02:00\n");
    std::fs::write(&renamed_cue, &pregap).unwrap();
    let error = load(&renamed_cue).err().unwrap();
    assert!(matches!(error, Error::Mismatch { .. }), "{error}");
    assert!(
        error
            .to_string()
            .contains("layout (its tracks, modes, indexes and gaps)"),
        "{error}"
    );
    std::fs::write(&renamed_cue, layout).unwrap();

    // Another track, a cue sheet naming another number of files, or no content: refused.
    std::fs::write(renamed.join("t1.bin"), b"another audio track").unwrap();
    let error = load(&renamed_cue).err().unwrap();
    assert!(matches!(error, Error::Mismatch { .. }), "{error}");
    assert!(error.to_string().contains("t1.bin has SHA-1"), "{error}");
    std::fs::write(&renamed_cue, "FILE t0.bin BINARY\n  TRACK 01 MODE1/2352\n").unwrap();
    let error = load(&renamed_cue).err().unwrap().to_string();
    assert!(error.contains("layout"), "{error}");
    let error = Replayer::load(
        Recording::open(&path).unwrap(),
        gth_test_support::testcore_path(),
        None,
        &std::env::temp_dir(),
    )
    .err()
    .unwrap()
    .to_string();
    assert!(
        error.contains("made with content disc.cue, and none was given"),
        "{error}"
    );

    // The core reads the tracks: with one changed, it starts in another state.
    std::fs::write(&renamed_cue, layout).unwrap();
    let state = |cue: &Path| load_testcore(&game, Some(cue)).serialize().unwrap();
    assert_ne!(state(&renamed_cue), state(&cue), "the tracks seed the game");

    // meta.toml's content takes a SHA-1, or tracks and a layout: not both, not neither.
    let both = meta.replacen("[content]\n", "[content]\nsha1 = \"0\"\n", 1);
    let layout_sha1 = format!(
        "layout_sha1 = \"{}\"\n",
        content.layout_sha1.as_ref().unwrap()
    );
    assert!(meta.contains(&layout_sha1), "{meta}");
    for bad in [both, meta.replacen(&layout_sha1, "", 1)] {
        std::fs::write(path.join("meta.toml"), &bad).unwrap();
        let error = Recording::open(&path).err().unwrap().to_string();
        assert!(
            error.contains("either sha1 or (for a disc) tracks and layout_sha1"),
            "{error}"
        );
    }
}
