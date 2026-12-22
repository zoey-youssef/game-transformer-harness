//! The ROM sweep (docs/testing.md, "ROM sweep", which says what it checks and how to run
//! it): every game's RAM rules and display maths on its real core and the user's ROM,
//! checked against the numbers recorded in `rom_sweep.toml` beside this file. Local only:
//! CI has no ROMs.
//!
//! The parent finds each game's ROM in the `--rom-dir`s and runs every game that has one in
//! a child process of its own (one core per process, docs/architecture.md): power-on, the
//! reset script, then seeded random input until the episode ends or [`FRAMES`] frames have
//! run, applying `gth_play::session::lost_a_life` on every frame and showing the frame at
//! [`SHOW_AT`] through `gth_android::display::Display`. Then, from the reset's end, it tries
//! the d-pad and each button ([`answers`]), and makes two recordings
//! ([`record_runs`]), which other processes replay. `--child <game> <rom dir> <seed>` runs
//! one game alone and prints its report as JSON; with `--trace` it also prints every change
//! of the watched variables to stderr, and with `--record-to <dir>` it writes the
//! recordings there. `--verify <dir> <rom dir>` replays one.
//!
//! Exit status: 0 when every selected game ran and passed; 1 when a game failed, was
//! skipped (no ROM, no core, or not the pinned core) or has a stale expectation, or a
//! `--rom-dir` or `--data-dir` is missing; 2 on a bad argument or another setup error.

use std::collections::{BTreeMap, HashMap};
use std::num::NonZeroU32;
use std::path::{Path, PathBuf};
use std::process::{Command, ExitCode};
use std::sync::Mutex;
use std::time::Instant;

use gth_android::display::Display;
use gth_android::events::Event as AppEvent;
use gth_config::{GameConfig, RetroButton};
use gth_core::{Core, Rng};
use gth_play::game::{Failure, GamePaths, core_library, load, pinned_core, reset_state, verify};
use gth_play::session::{RecordSettings, RewindMode, Session, lost_a_life};
use gth_record::{Recorder, RecorderKind, RecordingInfo};
use serde::{Deserialize, Serialize};

/// Frames a game plays at most after its reset (10 minutes at 60 fps).
const FRAMES: u64 = 36_000;
/// The default seed of a game's random input.
const SEED: u64 = 1;
/// The frame whose picture is shown through the display maths, unless the reset ends later
/// (then its last frame): late enough for every core to have left its boot resolution.
const SHOW_AT: u64 = 600;
/// How long an input is held to see whether the picture answers it: past the tune some games
/// play before they let the player move.
const ANSWER_FRAMES: u32 = 600;
/// Frames of random input in each of the two recordings. The second starts where the first
/// ends, and has to start in play: ALE stops emulating at the game over and keeps showing the
/// last picture, which its savestates don't hold. No game here is over this early.
const RECORD_FRAMES: usize = 900;
/// Frames between two checks of a recording: closer than the players' 60, so a picture
/// that is wrong for a moment is seen.
const CHECKS_EVERY: NonZeroU32 = NonZeroU32::new(10).unwrap();
/// The expectations, beside this file.
const EXPECTED: &str = concat!(env!("CARGO_MANIFEST_DIR"), "/examples/rom_sweep.toml");

/// A warning a game is known to give: a rule gap, written by hand into `rom_sweep.toml` with
/// the reason, so it stays visible. Any other warning fails the game, and so does a pinned
/// one that no longer happens.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct KnownWarning {
    /// The warning's text, exactly as the sweep prints it.
    warning: String,
    /// Why it happens and what would fix it.
    reason: String,
}

/// What one game did, as recorded in `rom_sweep.toml` (numbers only).
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Outcome {
    /// The seed of the random input after the reset.
    seed: u64,
    /// Frames from power-on at which a death was counted (an automatic rewind would start).
    deaths: Vec<u64>,
    /// The first frame the episode's `terminate` condition held, if it did.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    game_over: Option<u64>,
    /// The first frame `playing` read 1, for a game with `playing`.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    first_playing: Option<u64>,
    /// The shown picture (cropped and rotated), width and height, at frame [`SHOW_AT`] (or
    /// the reset's end, if later).
    shown: [u32; 2],
    /// The width-to-height ratio the phone shows it at, to 4 decimals.
    aspect: f64,
    /// Whether the players rewind automatically on a death.
    auto_rewind: bool,
    /// The inputs that change the picture at the reset's end, of the d-pad's four and the game's
    /// own buttons: the ones a policy or player has from the first frame.
    answers: Vec<String>,
    /// The warnings this game is known to give (only in `rom_sweep.toml`; `--record` keeps
    /// them as they were).
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    known_warnings: Vec<KnownWarning>,
}

/// What a child reports: the outcome, the rule violations it saw, and its run time.
#[derive(Debug, Serialize, Deserialize)]
struct Report {
    outcome: Outcome,
    violations: Vec<String>,
    /// Deaths the rules may miss, reported without failing (docs/testing.md, "ROM sweep").
    warnings: Vec<String>,
    /// Where the replays of its recordings first differed (the parent's to fill).
    #[serde(default)]
    desyncs: Vec<String>,
    frames: u64,
    seconds: f64,
}

struct Args {
    data_dir: PathBuf,
    rom_dirs: Vec<PathBuf>,
    games_dir: PathBuf,
    games: Vec<String>,
    jobs: usize,
    record: bool,
    /// Print every change of the watched variables (with one `--game`).
    trace: bool,
    /// Child mode: run this game from this ROM directory and print a [`Report`].
    child: Option<(String, PathBuf, u64)>,
    /// The directory a child writes its recordings to; without it, it makes none.
    record_to: Option<PathBuf>,
    /// Verify mode: replay this recording with this ROM directory.
    verify: Option<(PathBuf, PathBuf)>,
}

impl Args {
    fn paths(&self, rom_dir: &Path) -> GamePaths {
        GamePaths {
            games_dir: self.games_dir.clone(),
            data_dir: self.data_dir.clone(),
            rom_dir: Some(rom_dir.to_owned()),
            core: None,
        }
    }
}

fn parse_args() -> Result<Args, String> {
    let mut args = Args {
        data_dir: PathBuf::new(),
        rom_dirs: Vec::new(),
        games_dir: Path::new(env!("CARGO_MANIFEST_DIR")).join("../../games"),
        games: Vec::new(),
        jobs: 4,
        record: false,
        trace: false,
        child: None,
        record_to: None,
        verify: None,
    };
    let mut data_dir = None;
    let mut it = std::env::args().skip(1);
    while let Some(arg) = it.next() {
        let mut value = || it.next().ok_or(format!("{arg} needs a value"));
        match arg.as_str() {
            "--data-dir" => data_dir = Some(PathBuf::from(value()?)),
            "--rom-dir" => args.rom_dirs.push(PathBuf::from(value()?)),
            "--games-dir" => args.games_dir = PathBuf::from(value()?),
            "--game" => args.games.push(value()?),
            "--jobs" => {
                args.jobs = value()?
                    .parse()
                    .ok()
                    .filter(|&n| n > 0)
                    .ok_or("--jobs needs a whole number above 0")?;
            }
            "--record" => args.record = true,
            "--trace" => args.trace = true,
            "--child" => {
                let game = value()?;
                let rom_dir = PathBuf::from(value()?);
                let seed = value()?.parse().map_err(|_| "--child: bad seed")?;
                args.child = Some((game, rom_dir, seed));
            }
            "--record-to" => args.record_to = Some(PathBuf::from(value()?)),
            "--verify" => {
                let recording = PathBuf::from(value()?);
                args.verify = Some((recording, PathBuf::from(value()?)));
            }
            other => return Err(format!("unknown argument {other}")),
        }
    }
    args.data_dir = data_dir.ok_or("--data-dir is required (it holds cores/ and system/)")?;
    if args.child.is_none() && args.verify.is_none() && args.rom_dirs.is_empty() {
        return Err("give at least one --rom-dir".into());
    }
    Ok(args)
}

/// The report in a child's output. Cores print there too (Snes9x does, and C's buffer may only
/// come out when the child exits, after the report), so it's the line that parses as one.
fn read_report(stdout: &[u8]) -> Result<Report, String> {
    let text = String::from_utf8_lossy(stdout);
    text.lines()
        .find_map(|line| serde_json::from_str(line).ok())
        .ok_or_else(|| format!("no report in the child's output: {}", text.trim()))
}

fn main() -> ExitCode {
    let args = match parse_args() {
        Ok(args) => args,
        Err(error) => {
            eprintln!("rom_sweep: {error}");
            return ExitCode::from(2);
        }
    };
    if let Some((game, rom_dir, seed)) = &args.child {
        return match child(&args, game, rom_dir, *seed) {
            Ok(report) => {
                // On a line of its own: the core may have printed half a line ("read_report").
                println!(
                    "\n{}",
                    serde_json::to_string(&report).expect("serializable")
                );
                ExitCode::SUCCESS
            }
            Err(error) => {
                eprintln!("{game}: {error}");
                ExitCode::from(2)
            }
        };
    }
    if let Some((recording, rom_dir)) = &args.verify {
        return match verify(recording, &args.paths(rom_dir)) {
            Ok(_) => ExitCode::SUCCESS,
            Err(failure) => {
                eprintln!("{failure}");
                ExitCode::from(match failure {
                    Failure::Desync(_) => 1,
                    Failure::Setup(_) => 2,
                })
            }
        };
    }
    match parent(&args) {
        Ok(true) => ExitCode::SUCCESS,
        Ok(false) => ExitCode::from(1),
        Err(error) => {
            eprintln!("rom_sweep: {error}");
            ExitCode::from(2)
        }
    }
}

/// The d-pad and the game's own buttons, without Start and Select (which pause or credit).
fn random_buttons(game: &GameConfig) -> Vec<u16> {
    game.buttons
        .keys()
        .filter(|b| !matches!(b, RetroButton::Start | RetroButton::Select))
        .map(|b| b.bit())
        .collect()
}

/// No direction, the four and the four diagonals.
fn directions() -> [u16; 9] {
    use RetroButton::{Down, Left, Right, Up};
    let (u, d, l, r) = (Up.bit(), Down.bit(), Left.bit(), Right.bit());
    [0, u, d, l, r, u | l, u | r, d | l, d | r]
}

/// Random play: a direction and buttons, each held for 4 to 20 frames; one mask a frame.
fn random_input(game: &GameConfig, seed: u64) -> impl Iterator<Item = u16> + use<> {
    let buttons = random_buttons(game);
    let directions = directions();
    let mut rng = Rng::new(seed);
    let mut held = (0u16, 0u32); // (mask, frames left)
    std::iter::from_fn(move || {
        if held.1 == 0 {
            let pick = |rng: &mut Rng, n: usize| (rng.next_u64() % n as u64) as usize;
            let mut mask = directions[pick(&mut rng, directions.len())];
            for &bit in &buttons {
                if rng.next_u64().is_multiple_of(2) {
                    mask |= bit;
                }
            }
            held = (mask, 4 + pick(&mut rng, 17) as u32);
        }
        held.1 -= 1;
        Some(held.0)
    })
}

/// How a game's reset starts, as [`child`] found it.
enum ResetStart {
    Script(Vec<(u16, u32)>),
    State(Vec<u8>),
}

impl ResetStart {
    /// Whether the script is the stub of a game whose reset isn't written yet (docs/games.md):
    /// no press at all. An empty one is a real reset: the core loads into play (`ale`).
    fn is_stub(&self) -> bool {
        matches!(self, ResetStart::Script(steps)
            if !steps.is_empty() && steps.iter().all(|&(mask, _)| mask == 0))
    }

    /// Takes `core` to the end of the reset.
    fn run(&self, core: &mut Core) -> Result<(), String> {
        core.reset();
        match self {
            ResetStart::Script(steps) => core.run_inputs(steps),
            ResetStart::State(state) => core.unserialize(state).map_err(|e| e.to_string())?,
        }
        Ok(())
    }
}

/// Replays a game's [`RECORDINGS`] in `dir`, each in a process of its own started by
/// `command`, and adds a warning and the first difference to `report` for each that desyncs.
fn replay(
    command: &impl Fn() -> Command,
    dir: &Path,
    rom_dir: &Path,
    report: &mut Report,
) -> Result<(), String> {
    for (name, warning) in RECORDINGS {
        let output = command()
            .arg("--verify")
            .arg(dir.join(name))
            .arg(rom_dir)
            .output()
            .map_err(|e| e.to_string())?;
        let stderr = String::from_utf8_lossy(&output.stderr);
        match output.status.code() {
            Some(0) => {}
            Some(1) => {
                report.warnings.push(warning.to_owned());
                let last = stderr.lines().last().unwrap_or_default();
                report.desyncs.push(last.to_owned());
            }
            _ => return Err(format!("replaying {name}: {}: {stderr}", output.status)),
        }
    }
    Ok(())
}

/// The inputs that change the picture from the reset's end: each is held for
/// [`ANSWER_FRAMES`] from the same state, and answers if a frame differs from the run that
/// holds nothing. That run is made twice, and frames on which the two differ don't count: a
/// core that doesn't resume a state exactly would seem to answer everything.
fn answers(core: &mut Core, game: &GameConfig, reset: &ResetStart) -> Result<Vec<String>, String> {
    reset.run(core)?;
    let state = core.serialize().map_err(|e| e.to_string())?;
    let mut pictures = |mask: u16| -> Result<Vec<String>, String> {
        core.unserialize(&state).map_err(|e| e.to_string())?;
        Ok((0..ANSWER_FRAMES)
            .map(|_| {
                core.run_frames(1, mask);
                core.with_frame(|frame| gth_config::sha1_hex(frame.data))
            })
            .collect())
    };
    let (idle, again) = (pictures(0)?, pictures(0)?);
    use RetroButton::{Down, Left, Right, Up};
    let mut found = Vec::new();
    for button in [Up, Down, Left, Right]
        .into_iter()
        .chain(game.buttons.keys().copied())
    {
        let held = pictures(button.bit())?;
        let differs = |frame: usize| idle[frame] == again[frame] && held[frame] != idle[frame];
        if (0..idle.len()).any(differs) {
            found.push(format!("{button:?}").to_lowercase());
        }
    }
    Ok(found)
}

/// The two recordings of a game: their files' names, and the warning for one that desyncs. The
/// warnings leave out the frame, which may differ from run to run for a core that doesn't
/// repeat; the row's detail has it.
const RECORDINGS: [(&str, &str); 2] = [
    (
        "power-on.gthrec",
        "a recording from power-on doesn't replay in a fresh process",
    ),
    (
        "play.gthrec",
        "a recording started in play doesn't replay in a fresh process",
    ),
];

/// Records [`RECORDINGS`] into `dir`: the reset and then [`RECORD_FRAMES`] of random input
/// from the state right after loading (or from a savestate reset's state), and as many frames
/// from where that ended. The second is what a player gets who resumes, rewinds or practises:
/// it needs the core to save everything the game has set up by then.
fn record_runs(
    core: &mut Core,
    game: &GameConfig,
    game_id: &str,
    content: &Path,
    reset: &ResetStart,
    seed: u64,
    dir: &Path,
) -> Result<(), String> {
    let mut input = random_input(game, seed);
    core.reset();
    let mut script = match reset {
        ResetStart::Script(steps) => steps.clone(),
        ResetStart::State(state) => {
            core.unserialize(state).map_err(|e| e.to_string())?;
            Vec::new()
        }
    };
    for (name, _) in RECORDINGS {
        let info = RecordingInfo {
            game_id: game_id.to_owned(),
            recorder: RecorderKind::Scripted,
            player: "rom_sweep".into(),
            license: "CC0-1.0".into(),
            checks_every: CHECKS_EVERY,
            core_lock: None,
            harness: gth_build_info::build_info_owned(),
        };
        let mut recorder = Recorder::create(&dir.join(name), core, game, Some(content), info)
            .map_err(|e| e.to_string())?;
        let random = input.by_ref().take(RECORD_FRAMES).map(|mask| (mask, 1));
        for (mask, frames) in script.drain(..).chain(random) {
            recorder
                .run(core, frames, mask)
                .map_err(|e| e.to_string())?;
        }
        recorder.finish(core).map_err(|e| e.to_string())?;
    }
    Ok(())
}

/// Runs one game (in its own process) and reports what it did.
fn child(args: &Args, game_id: &str, rom_dir: &Path, seed: u64) -> Result<Report, String> {
    let started = Instant::now();
    let loaded = load(game_id, &args.paths(rom_dir))?;
    let game = loaded.game.clone();
    let content = loaded.content.clone();
    let settings = RecordSettings {
        dir: std::env::temp_dir(),
        recorder: RecorderKind::Scripted,
        player: "rom_sweep".into(),
        license: "CC0-1.0".into(),
        checks_every: NonZeroU32::new(60).expect("non-zero"),
        core_lock: None,
        // Not recording: only for the rewind mode a player would get.
        rewind_frames: 1,
    };
    let mut session = Session::new(loaded.core, game.clone(), game_id, None, settings);
    let auto_rewind = session.rewind_mode() == RewindMode::Auto;
    // Deaths count as the session counts them: from the variables it watches
    // (`Session::watch`), never recording, so the core runs straight through `core_mut`.
    let watches_playing = session.watches_playing();

    let (reset, reset_start) = match game.reset_inputs() {
        Some(inputs) => (inputs.clone(), ResetStart::Script(inputs)),
        None => {
            let state = reset_state(&game, game_id, &args.data_dir)?
                .ok_or("a savestate reset without a state")?;
            session
                .core_mut()
                .unserialize(&state)
                .map_err(|e| e.to_string())?;
            (Vec::new(), ResetStart::State(state))
        }
    };
    let reset_frames: u64 = reset.iter().map(|&(_, n)| u64::from(n)).sum();
    let reset_masks = reset
        .iter()
        .flat_map(|&(mask, n)| std::iter::repeat_n(mask, n as usize));

    let mut display = Display::new(&game);
    let show_at = reset_frames.max(SHOW_AT);
    let mut shown = None;
    let mut violations = Vec::new();
    let mut warnings = Vec::new();
    let mut outcome_deaths = Vec::new();
    let (mut game_over_at, mut first_playing) = (None, None);
    let mut before = session.watch();
    let mut frame = 0u64;
    for mask in reset_masks.chain(random_input(&game, seed)) {
        if frame >= reset_frames + FRAMES {
            break;
        }
        session.core_mut().run_frames(1, mask);
        frame += 1;
        let after = session.watch();
        if args.trace && after != before {
            eprintln!("frame {frame}: {before:?} -> {after:?}");
        }
        let died = lost_a_life(before, after, watches_playing);
        if died {
            outcome_deaths.push(frame);
            if frame <= reset_frames {
                violations.push(format!(
                    "a death counted at frame {frame}, before the reset ends at {reset_frames} \
                     (lives {:?} -> {:?})",
                    before.lives, after.lives
                ));
            }
        }
        let in_play = !watches_playing || before.playing == Some(1);
        if let (Some(was), Some(now)) = (before.lives, after.lives)
            && frame > reset_frames
            && now < was
            && in_play
            && !died
        {
            violations.push(format!(
                "lives fell {was} -> {now} in play at frame {frame} without a death counted"
            ));
        }
        if let (Some(was), Some(now)) = (before.lives, after.lives)
            && frame > reset_frames
            && now < was
            && !in_play
        {
            warnings.push(format!(
                "lives fell {was} -> {now} at frame {frame} with `playing` {}: not counted",
                before
                    .playing
                    .map_or("unreadable".to_owned(), |p| p.to_string())
            ));
        }
        if first_playing.is_none() && after.playing == Some(1) {
            first_playing = Some(frame);
        }
        if frame == show_at {
            shown = video(&mut display, session.core());
            // A stub without RAM variables has no rules to play for: the picture is all.
            if game.ram.is_empty() {
                break;
            }
        }
        if !game.ram.is_empty() && frame > reset_frames {
            let values = session
                .core_mut()
                .read_ram_vars(&game.ram)
                .map_err(|e| e.to_string())?;
            if game.terminated(&values).map_err(|e| e.to_string())? {
                game_over_at = Some(frame);
                break;
            }
        }
        before = after;
    }
    if shown.is_none() {
        shown = video(&mut display, session.core()); // the game ended before `show_at`
    }
    let (shown, aspect) = shown.ok_or("the core showed no frame")?;
    if game.ram.contains_key("lives") && !auto_rewind {
        violations.push(format!(
            "the game has `lives` but no automatic rewind: {:?}",
            session.rewind_mode()
        ));
    }
    if let Some(end) = game_over_at
        && auto_rewind
        && outcome_deaths.last() != Some(&end)
    {
        warnings.push(format!(
            "the game ended at frame {end} without a death counted there{}: the death \
             that ends the game doesn't rewind",
            outcome_deaths
                .last()
                .map_or(String::new(), |f| format!(" (the last at {f})"))
        ));
    }
    let answers = answers(session.core_mut(), &game, &reset_start)?;
    if answers.is_empty() && !reset_start.is_stub() {
        violations.push("nothing answers at the reset's end: no direction and no button".into());
    }
    if let Some(dir) = &args.record_to {
        let core = session.core_mut();
        record_runs(core, &game, game_id, &content, &reset_start, seed, dir)
            .map_err(|error| format!("recording its runs: {error}"))?;
    }
    Ok(Report {
        outcome: Outcome {
            seed,
            deaths: outcome_deaths,
            game_over: game_over_at,
            first_playing,
            shown,
            aspect,
            auto_rewind,
            answers,
            known_warnings: Vec::new(),
        },
        violations,
        warnings,
        desyncs: Vec::new(),
        frames: frame,
        seconds: started.elapsed().as_secs_f64(),
    })
}

/// The shown size and aspect (to 4 decimals) of the core's current frame, as the phone's
/// display announces them.
fn video(display: &mut Display, core: &gth_core::Core) -> Option<([u32; 2], f64)> {
    display
        .show(core)
        .into_iter()
        .find_map(|event| match event {
            AppEvent::Video {
                width,
                height,
                aspect,
            } => Some(([width, height], (f64::from(aspect) * 1e4).round() / 1e4)),
            _ => None,
        })
}

/// A game's line in the summary.
struct Row {
    game: String,
    status: String,
    detail: String,
}

/// Why a game didn't run: each makes the sweep fail, as a sweep that skipped a game hasn't
/// checked it.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
enum Skip {
    NoRom,
    NoCore,
    Unpinned,
}

impl Skip {
    fn name(self) -> &'static str {
        match self {
            Skip::NoRom => "no ROM",
            Skip::NoCore => "no core",
            Skip::Unpinned => "core not the pinned build",
        }
    }
}

fn parent(args: &Args) -> Result<bool, String> {
    let started = Instant::now();
    // A directory that isn't there would only skip every game: a failed sweep, said first.
    for dir in &args.rom_dirs {
        if !dir.is_dir() {
            println!("FAILED: --rom-dir {} isn't a directory", dir.display());
            return Ok(false);
        }
    }
    if !args.data_dir.join("cores").is_dir() {
        println!(
            "FAILED: --data-dir {} has no cores/ (give the main checkout's data/, where \
             `gth cores fetch` puts them)",
            args.data_dir.display()
        );
        return Ok(false);
    }
    let expected: BTreeMap<String, Outcome> = match std::fs::read_to_string(EXPECTED) {
        Ok(text) => toml::from_str(&text).map_err(|e| format!("{EXPECTED}: {e}"))?,
        Err(_) if args.record => BTreeMap::new(),
        Err(error) => return Err(format!("{EXPECTED}: {error}")),
    };
    let mut ids: Vec<String> = std::fs::read_dir(&args.games_dir)
        .map_err(|e| format!("{}: {e}", args.games_dir.display()))?
        .filter_map(|entry| {
            let entry = entry.ok()?;
            entry
                .path()
                .join("game.toml")
                .is_file()
                .then(|| entry.file_name().to_string_lossy().into_owned())
        })
        // The test core's game is no ROM: CI runs it on every push.
        .filter(|id| id != "testcore")
        .collect();
    ids.sort();
    for wanted in &args.games {
        if !ids.contains(wanted) {
            return Err(format!("no game {wanted} in {}", args.games_dir.display()));
        }
    }
    // Expectations of games that are gone: stale, whichever games run.
    let stale: Vec<&String> = expected.keys().filter(|id| !ids.contains(id)).collect();
    ids.retain(|id| args.games.is_empty() || args.games.contains(id));

    let lock = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../cores.lock");
    // Whether each core file is the pinned build, hashed once per core (the Atari games
    // share one).
    let mut pinned: HashMap<PathBuf, bool> = HashMap::new();
    // Find each game's ROM (and core) first; the games that have both run in parallel.
    let mut rows = BTreeMap::new();
    let mut skips: BTreeMap<Skip, usize> = BTreeMap::new();
    let mut runnable = Vec::new();
    for id in &ids {
        let game = gth_play::game::load_config(&args.games_dir, id)?;
        let mut found = None;
        for dir in &args.rom_dirs {
            if game.find_content(dir).ok().flatten().is_some() {
                found = Some(dir.clone());
                break;
            }
        }
        let core = core_library(&args.data_dir, &game.core);
        let skip = match (&found, core.is_file()) {
            (None, _) => Some((Skip::NoRom, "no ROM in any --rom-dir".to_owned())),
            (_, false) => Some((Skip::NoCore, format!("no core {}", core.display()))),
            _ => {
                // The recorded frames hold for the pinned build only, as ROM tests' values do.
                let is_pinned = match pinned.get(&core) {
                    Some(&known) => known,
                    None => {
                        let known = pinned_core(&lock, &game, &core)?.is_some();
                        pinned.insert(core.clone(), known);
                        known
                    }
                };
                (!is_pinned).then(|| {
                    (
                        Skip::Unpinned,
                        format!("{} isn't the build cores.lock pins", core.display()),
                    )
                })
            }
        };
        match (skip, found) {
            (Some((kind, why)), _) => {
                *skips.entry(kind).or_default() += 1;
                rows.insert(
                    id.clone(),
                    Row {
                        game: id.clone(),
                        status: "SKIPPED".into(),
                        detail: why,
                    },
                );
            }
            (None, Some(dir)) => runnable.push((id.clone(), dir)),
            (None, None) => unreachable!(),
        }
    }

    let exe = std::env::current_exe().map_err(|e| e.to_string())?;
    let command = || {
        let mut command = Command::new(&exe);
        command.arg("--data-dir").arg(&args.data_dir);
        command.arg("--games-dir").arg(&args.games_dir);
        command
    };
    // The recordings, each removed once replayed.
    let scratch = std::env::temp_dir().join(format!("gth-rom-sweep-{}", std::process::id()));
    std::fs::create_dir(&scratch).map_err(|e| format!("{}: {e}", scratch.display()))?;
    let queue = Mutex::new(runnable.into_iter());
    let results = Mutex::new(Vec::new());
    std::thread::scope(|scope| {
        for _ in 0..args.jobs {
            scope.spawn(|| {
                loop {
                    let Some((id, dir)) = queue.lock().expect("unpoisoned").next() else {
                        return;
                    };
                    let seed = expected.get(&id).map_or(SEED, |e| e.seed);
                    let recordings = scratch.join(&id);
                    let output = command()
                        .arg("--child")
                        .arg(&id)
                        .arg(&dir)
                        .arg(seed.to_string())
                        .arg("--record-to")
                        .arg(&recordings)
                        .output();
                    let result = match output {
                        Err(error) => Err(error.to_string()),
                        Ok(out) if !out.status.success() => Err(format!(
                            "child failed ({}): {}",
                            out.status,
                            String::from_utf8_lossy(&out.stderr).trim()
                        )),
                        Ok(out) => read_report(&out.stdout).and_then(|mut report| {
                            replay(&command, &recordings, &dir, &mut report)?;
                            Ok(report)
                        }),
                    };
                    let _ = std::fs::remove_dir_all(&recordings);
                    results.lock().expect("unpoisoned").push((id, result));
                }
            });
        }
    });

    let _ = std::fs::remove_dir_all(&scratch);

    let mut recorded = expected.clone();
    let mut ran = 0;
    let mut failed = 0;
    for (id, result) in results.into_inner().expect("unpoisoned") {
        ran += 1;
        let (status, detail) = match result {
            Err(error) => (false, error),
            Ok(report) => {
                let mut detail = summary(&report);
                for desync in &report.desyncs {
                    detail.push_str(&format!("; {desync}"));
                }
                let known = expected.get(&id).map_or(&[][..], |e| &e.known_warnings[..]);
                let mut problems = report.violations.clone();
                for warning in &report.warnings {
                    if known.iter().any(|k| &k.warning == warning) {
                        detail.push_str(&format!("; known warning: {warning}"));
                    } else {
                        problems.push(format!(
                            "warning not in rom_sweep.toml's known_warnings: {warning}"
                        ));
                    }
                }
                for k in known {
                    if !report.warnings.contains(&k.warning) {
                        problems.push(format!(
                            "a known warning no longer happens (remove it from \
                             rom_sweep.toml): {}",
                            k.warning
                        ));
                    }
                }
                if args.record {
                    let mut outcome = report.outcome.clone();
                    outcome.known_warnings = known.to_vec();
                    recorded.insert(id.clone(), outcome);
                } else {
                    match expected.get(&id) {
                        None => problems.push("no recorded expectation (run with --record)".into()),
                        Some(want) => problems.extend(differences(want, &report.outcome)),
                    }
                }
                if problems.is_empty() {
                    (true, detail)
                } else {
                    (false, format!("{detail}; {}", problems.join("; ")))
                }
            }
        };
        if !status {
            failed += 1;
        }
        rows.insert(
            id.clone(),
            Row {
                game: id,
                status: if status { "pass" } else { "FAIL" }.into(),
                detail,
            },
        );
    }
    for id in &stale {
        rows.insert(
            (*id).clone(),
            Row {
                game: (*id).clone(),
                status: "STALE".into(),
                detail: format!(
                    "an expectation for a game with no games/{id}/game.toml{}",
                    if args.record { " (removed)" } else { "" }
                ),
            },
        );
        recorded.remove(*id);
    }

    println!("| game | result | detail |\n|---|---|---|");
    for row in rows.values() {
        println!("| {} | {} | {} |", row.game, row.status, row.detail);
    }
    let skipped: usize = skips.values().sum();
    let ok = failed == 0 && skipped == 0 && stale.is_empty();
    let mut why = Vec::new();
    if failed > 0 {
        why.push(format!("{failed} failed"));
    }
    if skipped > 0 {
        let reasons: Vec<String> = skips
            .iter()
            .map(|(kind, n)| format!("{n} {}", kind.name()))
            .collect();
        why.push(format!("{skipped} skipped ({})", reasons.join(", ")));
    }
    if !stale.is_empty() {
        why.push(format!("{} stale expectations", stale.len()));
    }
    println!(
        "\n{ran} of {} games ran in {:.1} s: {}",
        ids.len(),
        started.elapsed().as_secs_f64(),
        if ok {
            "all passed".to_owned()
        } else {
            format!("FAILED ({})", why.join(", "))
        }
    );
    if args.record {
        let text = format!(
            "# The ROM sweep's expectations (crates/gth-android/examples/rom_sweep/main.rs,\n\
             # docs/testing.md \"ROM sweep\"), written by `--record` but for `known_warnings`,\n\
             # which are written by hand. Frames count from power-on; review a diff here before\n\
             # committing it.\n\n{}",
            toml::to_string(&recorded).map_err(|e| e.to_string())?
        );
        std::fs::write(EXPECTED, text).map_err(|e| format!("{EXPECTED}: {e}"))?;
        println!("recorded {EXPECTED}");
    }
    Ok(ok)
}

fn summary(report: &Report) -> String {
    let o = &report.outcome;
    let orientation = if o.shown[0] < o.shown[1] {
        "portrait"
    } else {
        "landscape"
    };
    format!(
        "{} death{}{}, {}x{} {orientation} at {:.4}, answers {}, {} frames in {:.1} s",
        o.deaths.len(),
        if o.deaths.len() == 1 { "" } else { "s" },
        o.game_over
            .map_or(String::new(), |f| format!(", game over @{f}")),
        o.shown[0],
        o.shown[1],
        o.aspect,
        if o.answers.is_empty() {
            "nothing".to_owned()
        } else {
            o.answers.join(" ")
        },
        report.frames,
        report.seconds
    )
}

fn differences(want: &Outcome, got: &Outcome) -> Vec<String> {
    let mut out = Vec::new();
    let mut check = |what: &str, w: String, g: String| {
        if w != g {
            out.push(format!("{what}: expected {w}, got {g}"));
        }
    };
    check(
        "deaths",
        format!("{:?}", want.deaths),
        format!("{:?}", got.deaths),
    );
    check(
        "game over",
        format!("{:?}", want.game_over),
        format!("{:?}", got.game_over),
    );
    check(
        "first playing",
        format!("{:?}", want.first_playing),
        format!("{:?}", got.first_playing),
    );
    check(
        "shown size",
        format!("{:?}", want.shown),
        format!("{:?}", got.shown),
    );
    check(
        "aspect",
        format!("{:.4}", want.aspect),
        format!("{:.4}", got.aspect),
    );
    check(
        "automatic rewind",
        want.auto_rewind.to_string(),
        got.auto_rewind.to_string(),
    );
    check("answers", want.answers.join(" "), got.answers.join(" "));
    out
}
