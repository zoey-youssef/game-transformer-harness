//! Finding a game's files and loading its core, as `RetroEnv.from_game` does
//! (docs/roms.md): the content under the ROM directory, BIOS files in `<data>/system/`, the
//! core in `<data>/cores/`.

use std::env::consts::DLL_SUFFIX;
use std::path::{Path, PathBuf};

use gth_config::{CoreLock, CoresLock, GameConfig};
use gth_core::Core;

/// Where a game's files are. Every path is the caller's choice, with no hidden default but
/// the ROM directory's (`GTH_ROM_DIR` or the user config, as everywhere in the harness).
#[derive(Debug, Clone)]
pub struct GamePaths {
    /// The directory of game configs: `<games_dir>/<game_id>/game.toml`.
    pub games_dir: PathBuf,
    /// Holds `system/` and `cores/`.
    pub data_dir: PathBuf,
    /// `None`: `GTH_ROM_DIR` or the user config's `rom_dir`.
    pub rom_dir: Option<PathBuf>,
    /// `None`: `<data_dir>/cores/<core>_libretro<suffix>`.
    pub core: Option<PathBuf>,
}

/// A loaded game.
pub struct Loaded {
    pub core: Core,
    pub game: GameConfig,
    pub content: PathBuf,
    pub core_path: PathBuf,
    pub system_dir: PathBuf,
}

/// Where a data directory keeps core `core`: `cores/<core>_libretro<suffix>` (Python's
/// `core_library`).
pub fn core_library(data_dir: &Path, core: &str) -> PathBuf {
    data_dir
        .join("cores")
        .join(format!("{core}_libretro{DLL_SUFFIX}"))
}

/// The game's core's entry in the `cores.lock` at `lock_path` when `core_path` is the build
/// that lock pins for this platform (by SHA-256), else `None`: what a recording keeps as
/// `[core.lock]`, decided as `RetroEnv` decides it (`CoresLock::pinned`). A lock that is
/// missing or doesn't parse is an error, since the caller named it.
pub fn pinned_core(
    lock_path: &Path,
    game: &GameConfig,
    core_path: &Path,
) -> Result<Option<CoreLock>, String> {
    let lock = CoresLock::load(lock_path).map_err(|e| e.to_string())?;
    let target = gth_build_info::build_info()["target"];
    Ok(lock.pinned(&game.core, target, core_path).cloned())
}

/// The game's reset savestate (`[reset] state`, docs/games.md) from
/// `<data_dir>/states/<game_id>/`, checked against its SHA-1, as `RetroEnv.from_game` reads
/// it; `None` for a script reset.
pub fn reset_state(
    game: &GameConfig,
    game_id: &str,
    data_dir: &Path,
) -> Result<Option<Vec<u8>>, String> {
    let gth_config::Reset::State(spec) = &game.reset else {
        return Ok(None);
    };
    let path = data_dir.join("states").join(game_id).join(&spec.file);
    let state = std::fs::read(&path)
        .map_err(|error| format!("{game_id}: no reset state {}: {error}", path.display()))?;
    spec.check(&state)
        .map_err(|error| format!("{game_id}: {error}"))?;
    Ok(Some(state))
}

/// Reads `<games_dir>/<game_id>/game.toml`.
pub fn load_config(games_dir: &Path, game_id: &str) -> Result<GameConfig, String> {
    GameConfig::load(&games_dir.join(game_id).join("game.toml")).map_err(|e| e.to_string())
}

/// Finds the game's content (and checks its parents and BIOS files), then loads its core.
pub fn load(game_id: &str, paths: &GamePaths) -> Result<Loaded, String> {
    let game = load_config(&paths.games_dir, game_id)?;
    let roms = match &paths.rom_dir {
        Some(dir) => dir.clone(),
        None => gth_config::rom_dir()
            .map_err(|e| e.to_string())?
            .ok_or_else(|| {
                format!(
                    "{game_id}: no ROM directory: pass --rom-dir, or set GTH_ROM_DIR or rom_dir in \
                 the user config ({})",
                    gth_config::user_config_path()
                        .map_or("none".into(), |p| p.display().to_string())
                )
            })?,
    };
    let error = |e: gth_config::Error| format!("{game_id}: {e}");
    let content = game.find_content(&roms).map_err(error)?.ok_or_else(|| {
        format!(
            "{game_id}: {} (by SHA-1) isn't in {}",
            game.content.file,
            roms.display()
        )
    })?;
    let names = |specs: Vec<&gth_config::FileSpec>| {
        specs
            .iter()
            .map(|s| s.file.as_str())
            .collect::<Vec<_>>()
            .join(", ")
    };
    let parents = game.missing_parents(&content).map_err(error)?;
    if !parents.is_empty() {
        return Err(format!(
            "{game_id}: parent sets missing beside {}: {}",
            content.display(),
            names(parents)
        ));
    }
    let system_dir = paths.data_dir.join("system");
    let bios = game.missing_bios(&system_dir).map_err(error)?;
    if !bios.is_empty() {
        return Err(format!(
            "{game_id}: BIOS files missing from {}: {}",
            system_dir.display(),
            names(bios)
        ));
    }
    let core_path = paths
        .core
        .clone()
        .unwrap_or_else(|| core_library(&paths.data_dir, &game.core));
    let core = Core::load(
        &core_path,
        Some(&content),
        &system_dir,
        &game.core_options,
        game.settle_frames,
    )
    .map_err(|e| format!("{game_id}: cannot load {}: {e}", core_path.display()))?;
    Ok(Loaded {
        core,
        game,
        content,
        core_path,
        system_dir,
    })
}

/// Why [`verify`] or [`rerecord`] failed: the replay differs from the recording (`gth-verify`
/// exits 1), or anything else, from a missing ROM to a core of another version (exit 2).
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Failure {
    Desync(String),
    Setup(String),
}

impl std::fmt::Display for Failure {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Failure::Desync(message) | Failure::Setup(message) => f.write_str(message),
        }
    }
}

impl From<String> for Failure {
    fn from(message: String) -> Failure {
        Failure::Setup(message)
    }
}

impl From<gth_record::Error> for Failure {
    fn from(error: gth_record::Error) -> Failure {
        match error {
            gth_record::Error::Desync { .. } => Failure::Desync(error.to_string()),
            _ => Failure::Setup(error.to_string()),
        }
    }
}

/// The recording's content found under the ROM directory as [`load`] finds a game's, or
/// `None` for a recording made without content.
fn recording_content(
    recording: &gth_record::Recording,
    paths: &GamePaths,
) -> Result<Option<PathBuf>, String> {
    if recording.meta.content.is_none() {
        return Ok(None);
    }
    let game = &recording.game;
    let roms = match &paths.rom_dir {
        Some(dir) => dir.clone(),
        None => gth_config::rom_dir()
            .map_err(|e| e.to_string())?
            .ok_or("no ROM directory: pass --rom-dir, or set GTH_ROM_DIR")?,
    };
    let content = game
        .find_content(&roms)
        .map_err(|e| e.to_string())?
        .ok_or_else(|| {
            format!(
                "{} (by SHA-1) isn't in {}",
                game.content.file,
                roms.display()
            )
        })?;
    Ok(Some(content))
}

/// Opens the recording in `dir` and loads it on its core, at its start state, with the
/// content found as [`recording_content`] finds it; also returns that content.
fn load_replayer(
    dir: &Path,
    paths: &GamePaths,
) -> Result<(gth_record::Replayer, Option<PathBuf>), Failure> {
    let recording = gth_record::Recording::open(dir)?;
    let content = recording_content(&recording, paths)?;
    let core_path = paths
        .core
        .clone()
        .unwrap_or_else(|| core_library(&paths.data_dir, &recording.game.core));
    let system_dir = paths.data_dir.join("system");
    let replayer =
        gth_record::Replayer::load(recording, &core_path, content.as_deref(), &system_dir)?;
    Ok((replayer, content))
}

/// Replays the recording in `dir` with zero desyncs (its content found as [`load`] finds a
/// game's, if it has any) and returns its frames.
pub fn verify(dir: &Path, paths: &GamePaths) -> Result<u64, Failure> {
    let (mut replayer, _) = load_replayer(dir, paths)?;
    Ok(replayer.run_to_end()?)
}

/// The agent steps of `inputs` as (frames, buttons), as [`Recorder::run`](gth_record::Recorder::run)
/// takes them; an error for a step whose frames hold different buttons (sticky actions),
/// which `run` can't record.
fn steps(inputs: &[gth_record::Input]) -> Result<Vec<(u32, u16)>, String> {
    let mut steps: Vec<(u32, u16)> = Vec::new();
    let mut open = false;
    for (frame, input) in inputs.iter().enumerate() {
        match steps.last_mut() {
            Some((frames, buttons)) if open => {
                if *buttons != input.buttons {
                    return Err(format!(
                        "frame {} holds other buttons than its step's first frame (sticky \
                         actions): rerecording records one mask a step",
                        frame + 1
                    ));
                }
                *frames += 1;
            }
            _ => steps.push((1, input.buttons)),
        }
        open = !input.step_end;
    }
    Ok(steps)
}

/// Records the inputs of the recording in `dir` again on this machine: loads it as
/// [`verify`] does, then records the same masks and agent steps (and the same `[branch]`,
/// `[practice]` and `[[rewind]]` labels, at the same frames) from its start state as this
/// machine's core saves it, with the original's `checks_every`. The rerecording goes to
/// `out/<the original's directory name>` (so rewind clips still name their parents), labelled
/// `recorder = "scripted"` and `player = "<player>, rerecord of <name>"`, with no
/// `[core.lock]`.
///
/// Returns its directory. Its checks are then compared with the original's, which they
/// equal when this machine emulates the inputs exactly as the original's did: the first
/// that differs is a [`Failure::Desync`], and the rerecording is kept (it is a sound
/// recording of what this machine ran). On any other failure after it was started (a full
/// disk mid-way, a rerecording that doesn't open), the rerecording is removed.
pub fn rerecord(
    dir: &Path,
    out: &Path,
    paths: &GamePaths,
    player: &str,
    license: &str,
) -> Result<PathBuf, Failure> {
    let (replayer, content) = load_replayer(dir, paths)?;
    let original = replayer.recording().clone();
    let name = dir
        .file_name()
        .ok_or_else(|| format!("{} names no recording directory", dir.display()))?
        .to_string_lossy()
        .into_owned();
    let steps = steps(&original.inputs).map_err(|e| format!("cannot rerecord {name}: {e}"))?;
    let mut core = replayer.into_core();
    let target = out.join(&name);
    let info = gth_record::RecordingInfo {
        game_id: original.meta.game_id.clone(),
        recorder: gth_record::RecorderKind::Scripted,
        player: format!("{player}, rerecord of {name}"),
        license: license.to_owned(),
        harness: gth_build_info::build_info_owned(),
        core_lock: None,
        checks_every: std::num::NonZeroU32::new(original.meta.checks_every)
            .expect("Recording::open refuses checks_every 0"),
    };
    let cannot =
        |error: gth_record::Error| Failure::Setup(format!("cannot rerecord {name}: {error}"));
    // `create` refuses a `target` that exists (it may be someone else's), but can fail after
    // making it (a full disk), so it's removed only if it wasn't there before: a retry
    // mustn't find a half-made one.
    let existed = target
        .try_exists()
        .map_err(|e| format!("cannot rerecord {name}: {}: {e}", target.display()))?;
    let remove = || {
        if !existed {
            let _ = std::fs::remove_dir_all(&target);
        }
    };
    let mut recorder =
        gth_record::Recorder::create(&target, &mut core, &original.game, content.as_deref(), info)
            .map_err(|error| {
                remove();
                cannot(error)
            })?;
    let made = (|| {
        if let Some(branch) = &original.meta.branch {
            recorder.set_branch(branch.clone());
        }
        if let Some(practice) = &original.meta.practice {
            recorder.set_practice(practice.clone())?;
        }
        let mut rewinds = original.meta.rewind.iter().peekable();
        let mut frame = 0u64;
        for &(frames, buttons) in &steps {
            while let Some(rewind) = rewinds.next_if(|r| r.frame == frame) {
                recorder.rewind(rewind.clone())?;
            }
            recorder.run(&mut core, frames, buttons)?;
            frame += u64::from(frames);
        }
        for rewind in rewinds {
            recorder.rewind(rewind.clone())?;
        }
        recorder.finish(&mut core)
    })();
    let (made, rerecorded) = made
        .and_then(|made| gth_record::Recording::open(&made).map(|opened| (made, opened)))
        .map_err(|error| {
            remove();
            cannot(error)
        })?;
    let differs = original
        .checks
        .iter()
        .zip(&rerecorded.checks)
        .position(|(a, b)| a != b)
        .or((original.checks.len() != rerecorded.checks.len())
            .then(|| original.checks.len().min(rerecorded.checks.len())));
    if let Some(i) = differs {
        let first = i.checked_sub(1).map_or(1, |p| original.checks[p].frame + 1);
        let frame = original
            .checks
            .get(i)
            .or(rerecorded.checks.get(i))
            .map_or(0, |c| c.frame);
        return Err(Failure::Desync(format!(
            "{} differs from {}: its check after frame {frame} isn't the original's, so the \
             first frame that differs is in {first}..={frame} (the rerecording is kept)",
            made.display(),
            dir.display()
        )));
    }
    Ok(made)
}

#[cfg(test)]
mod tests {
    use super::*;
    use gth_record::Input;

    fn input(buttons: u16, step_end: bool) -> Input {
        Input { buttons, step_end }
    }

    #[test]
    fn steps_group_frames_of_any_length() {
        let inputs = [
            input(1, true),
            input(2, false),
            input(2, false),
            input(2, true),
            input(0, false),
            input(0, true),
        ];
        assert_eq!(steps(&inputs), Ok(vec![(1, 1), (3, 2), (2, 0)]));
        assert_eq!(steps(&[]), Ok(vec![]));
    }

    #[test]
    fn a_sticky_step_is_refused_with_its_frame() {
        let inputs = [input(1, true), input(4, false), input(5, true)];
        let error = steps(&inputs).unwrap_err();
        assert!(
            error.starts_with("frame 3 ") && error.contains("sticky"),
            "{error}"
        );
    }
}
