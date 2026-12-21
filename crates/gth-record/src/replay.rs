//! [`Recording`] (a recording read and validated) and [`Replayer`] (re-runs it on a core).

use std::collections::BTreeMap;
use std::fs::File;
use std::io::Read;
use std::path::{Path, PathBuf};

use gth_config::GameConfig;
use gth_core::Core;

use crate::files::{CHECKS_BIN, GAME_TOML, INPUTS_BIN, META_TOML, START_STATE};
use crate::format::{Check, Input, MAX_LOG_BYTES, MAX_STATE_BYTES, checks_len, inputs_len};
use crate::meta::Meta;
use crate::{Error, Result, content_identity, format_error, io_error};

/// A complete recording, read into memory and checked for consistency: format version,
/// file hashes and sizes, and that its inputs and checks agree with `meta.toml`.
#[derive(Debug, Clone)]
pub struct Recording {
    pub dir: PathBuf,
    pub meta: Meta,
    /// The game config the recording was made with (its `game.toml`).
    pub game: GameConfig,
    pub start_state: Vec<u8>,
    pub inputs: Vec<Input>,
    pub checks: Vec<Check>,
}

fn read(path: &Path) -> Result<Vec<u8>> {
    std::fs::read(path).map_err(io_error(path))
}

/// A stored `game.toml` from format `version` as today's gth-config reads it. Version 1
/// predates `settle_frames`: its recordings were made loading states as they are, which is
/// `settle_frames = 0` (a top-level key, so it goes before the first table).
fn migrate_game_toml(version: u32, text: String) -> String {
    if version == 1 {
        format!("settle_frames = 0\n{text}")
    } else {
        text
    }
}

/// The largest window a file's zstd header may ask the decoder to allocate (8 MiB, above
/// the recorder's level).
const MAX_WINDOW_LOG: u32 = 23;

/// Notes whether reading the compressed file itself failed, which is an I/O error rather
/// than a bad recording.
struct Source {
    file: File,
    failed: bool,
}

impl Read for Source {
    fn read(&mut self, buf: &mut [u8]) -> std::io::Result<usize> {
        self.file.read(buf).inspect_err(|error| {
            self.failed |= error.kind() != std::io::ErrorKind::Interrupted;
        })
    }
}

/// Decompresses the file at `path`, failing with [`Error::Format`] once it expands past
/// `limit` bytes, so a small crafted file can't exhaust memory.
fn decompress(path: &Path, limit: u64) -> Result<Vec<u8>> {
    let mut source = Source {
        file: File::open(path).map_err(io_error(path))?,
        failed: false,
    };
    let bad = |reason: String| format_error(path, format!("cannot decompress: {reason}"));
    // All at once, one byte over to see an excess: growing would reach twice the limit.
    let mut data = Vec::new();
    let capacity = usize::try_from(limit + 1).map_err(|_| bad("too large".into()))?;
    data.try_reserve_exact(capacity)
        .map_err(|error| bad(error.to_string()))?;
    let read = zstd::Decoder::new(&mut source).and_then(|mut decoder| {
        decoder.window_log_max(MAX_WINDOW_LOG)?;
        decoder.take(limit + 1).read_to_end(&mut data)
    });
    if let Err(error) = read {
        return Err(if source.failed {
            io_error(path)(error)
        } else {
            bad(error.to_string())
        });
    }
    if data.len() as u64 > limit {
        let name = path.file_name().unwrap_or_default().to_string_lossy();
        return Err(format_error(
            path,
            format!("{name} expands past its limit of {limit} bytes"),
        ));
    }
    Ok(data)
}

/// [`decompress`] for `inputs.bin` and `checks.bin`, whose exact size `len` follows from
/// `meta.toml`: one above the ceiling is refused without decompressing anything.
fn decompress_log(path: &Path, len: u64) -> Result<Vec<u8>> {
    if len > MAX_LOG_BYTES {
        let name = path.file_name().unwrap_or_default().to_string_lossy();
        return Err(format_error(
            path,
            format!("{name} would be {len} bytes; the most is {MAX_LOG_BYTES}"),
        ));
    }
    decompress(path, len)
}

impl Recording {
    /// Reads the recording in `dir`. Fails with [`Error::Format`] if it is incomplete (no
    /// `meta.toml`), from another format version, or inconsistent.
    pub fn open(dir: &Path) -> Result<Recording> {
        let bad = |reason: String| format_error(dir, reason);
        let meta_path = dir.join(META_TOML);
        if !meta_path.is_file() {
            return Err(bad(
                "no meta.toml: the recording is incomplete (never finished)".into(),
            ));
        }
        let text = String::from_utf8(read(&meta_path)?)
            .map_err(|_| bad("meta.toml isn't UTF-8".into()))?;
        let meta = Meta::parse(&text, dir)?;

        let game_toml = String::from_utf8(read(&dir.join(GAME_TOML))?)
            .map_err(|_| bad("game.toml isn't UTF-8".into()))?;
        if gth_config::sha1_hex(game_toml.as_bytes()) != meta.game_config_sha1 {
            return Err(bad("game.toml doesn't have the SHA-1 in meta.toml".into()));
        }
        let game = GameConfig::parse(
            &migrate_game_toml(meta.format_version, game_toml),
            &dir.join(GAME_TOML).display().to_string(),
        )?;

        let start_state = decompress(&dir.join(START_STATE), meta.start.size.min(MAX_STATE_BYTES))?;
        if start_state.len() as u64 != meta.start.size
            || gth_config::sha1_hex(&start_state) != meta.start.sha1
        {
            return Err(bad(
                "start.state doesn't have the size and SHA-1 in meta.toml".into(),
            ));
        }

        let data = decompress_log(&dir.join(INPUTS_BIN), inputs_len(meta.frames))?;
        let inputs = Input::decode_all(&data, dir)?;
        let steps = inputs.iter().filter(|input| input.step_end).count() as u64;
        if inputs.len() as u64 != meta.frames || steps != meta.steps {
            return Err(bad(format!(
                "inputs.bin has {} frames in {steps} steps, meta.toml says {} in {}",
                inputs.len(),
                meta.frames,
                meta.steps
            )));
        }
        if inputs.last().is_some_and(|input| !input.step_end) {
            return Err(bad("inputs.bin ends inside a step".into()));
        }

        if meta.checks_every == 0 {
            return Err(bad("checks_every is 0".into()));
        }
        let every = u64::from(meta.checks_every);
        let len = checks_len(meta.frames.div_ceil(every), game.ram.len());
        let data = decompress_log(&dir.join(CHECKS_BIN), len)?;
        let checks = Check::decode_all(&data, game.ram.len(), dir)?;
        // Check i follows frame (i + 1) * every, and a last one the last frame.
        let expected = (1..=meta.frames.div_ceil(every)).map(|i| (i * every).min(meta.frames));
        if !checks.iter().map(|check| check.frame).eq(expected) {
            return Err(bad(format!(
                "checks.bin's check frames aren't every {} of {} frames and the last",
                meta.checks_every, meta.frames
            )));
        }
        Ok(Recording {
            dir: dir.to_owned(),
            meta,
            game,
            start_state,
            inputs,
            checks,
        })
    }
}

/// Where [`Replayer::run_until_terminated`] stopped.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Stopped {
    /// Frames replayed in all.
    pub frame: u64,
    /// The game's RAM variables after that frame, by name.
    pub ram: BTreeMap<String, i64>,
    /// Whether `episode.terminate` held there; false when the cap or the recording's end
    /// stopped the replay first.
    pub terminated: bool,
}

/// Re-runs a [`Recording`] on a core, step by step, comparing every check: the first one that
/// differs is an [`Error::Desync`] naming the frames since the previous check. The core is
/// the replayer's own, so nothing else can run it in between; render frames from
/// [`core`](Self::core).
pub struct Replayer {
    recording: Recording,
    core: Core,
    /// Frames replayed.
    frame: u64,
    /// Index of the next check to compare.
    next_check: usize,
    /// Whether checks compare frame hashes: not after [`load_with_options`](Self::load_with_options)
    /// changed an option.
    compare_frames: bool,
}

impl Replayer {
    /// Loads the core at `core_path` with the recording's core options and the content, and
    /// replays from the start state. Fails with [`Error::Mismatch`] if the content (its SHA-1,
    /// or for an `in_parent` clone its parent archive's, or whether there is any) or the
    /// core's name and version differ from the recording's.
    pub fn load(
        recording: Recording,
        core_path: &Path,
        content_path: Option<&Path>,
        system_dir: &Path,
    ) -> Result<Replayer> {
        Self::load_with_options(
            recording,
            core_path,
            content_path,
            system_dir,
            &BTreeMap::new(),
        )
    }

    /// As [`load`](Self::load), with `options` set over the recording's core options: for
    /// options that change only what the core outputs, such as PCE Fast's scanlines for
    /// `gth dump`. If one differs from the recording's `game.toml`, checks stop comparing
    /// frame hashes, since the frames differ by design; they still compare the RAM variables
    /// and the RAM hash, so an option that changes the emulation still desyncs.
    pub fn load_with_options(
        recording: Recording,
        core_path: &Path,
        content_path: Option<&Path>,
        system_dir: &Path,
        options: &BTreeMap<String, String>,
    ) -> Result<Replayer> {
        let mismatch = |reason: String| Error::Mismatch {
            path: recording.dir.clone(),
            reason,
        };
        match (&recording.meta.content, content_path) {
            (Some(expected), Some(path)) if !expected.tracks.is_empty() => {
                let layout = gth_config::cue_layout_sha1(path)?;
                if Some(&layout) != expected.layout_sha1.as_ref() {
                    return Err(mismatch(format!(
                        "the cue sheet {}'s layout (its tracks, modes, indexes and gaps) has \
                         SHA-1 {layout}, the recording's disc {} has {}",
                        path.display(),
                        expected.file,
                        expected.layout_sha1.as_deref().unwrap_or("none")
                    )));
                }
                let tracks = gth_config::disc_tracks(path)?;
                if tracks.len() != expected.tracks.len() {
                    return Err(mismatch(format!(
                        "the cue sheet {} names {} files, the recording's disc {} has {} tracks",
                        path.display(),
                        tracks.len(),
                        expected.file,
                        expected.tracks.len()
                    )));
                }
                for (track, recorded) in tracks.iter().zip(&expected.tracks) {
                    let sha1 = gth_config::sha1_file(track)?;
                    if sha1 != recorded.sha1 {
                        return Err(mismatch(format!(
                            "track {} has SHA-1 {sha1}, the recording's {} has {}",
                            track.display(),
                            recorded.file,
                            recorded.sha1
                        )));
                    }
                }
            }
            (Some(expected), Some(path)) => {
                let file = content_identity(&recording.game, path);
                let sha1 = gth_config::sha1_file(&file)?;
                if Some(&sha1) != expected.sha1.as_ref() {
                    return Err(mismatch(format!(
                        "content {} has SHA-1 {sha1}, the recording's {} has {}",
                        file.display(),
                        expected.file,
                        expected.sha1.as_deref().unwrap_or("none")
                    )));
                }
            }
            (Some(expected), None) => {
                return Err(mismatch(format!(
                    "the recording was made with content {}, and none was given",
                    expected.file
                )));
            }
            (None, Some(path)) => {
                return Err(mismatch(format!(
                    "the recording was made without content, and {} was given",
                    path.display()
                )));
            }
            (None, None) => {}
        }
        let mut core_options = recording.game.core_options.clone();
        let mut changed = false;
        for (key, value) in options {
            changed |= core_options.get(key) != Some(value);
            core_options.insert(key.clone(), value.clone());
        }
        let core = Core::load(
            core_path,
            content_path,
            system_dir,
            &core_options,
            recording.game.settle_frames,
        )?;
        let mut replayer = Replayer::new(recording, core)?;
        replayer.compare_frames = !changed;
        Ok(replayer)
    }

    /// Replays `recording` on `core`, which must have loaded the recording's game with its
    /// core options. Fails with [`Error::Mismatch`] if the core's name or version differ (a
    /// replay only reproduces on the same core build) or it settles after loads for another
    /// number of frames than the game's `settle_frames`, and with [`gth_core::Error::Ram`] if a
    /// RAM variable isn't in the core's memory.
    pub fn new(recording: Recording, mut core: Core) -> Result<Replayer> {
        let info = core.system_info();
        let recorded = &recording.meta.core;
        if info.library_name != recorded.library_name
            || info.library_version != recorded.library_version
        {
            return Err(Error::Mismatch {
                path: recording.dir.clone(),
                reason: format!(
                    "recorded with core {} {}, replayed with {} {}",
                    recorded.library_name,
                    recorded.library_version,
                    info.library_name,
                    info.library_version
                ),
            });
        }
        if core.settle_frames() != recording.game.settle_frames {
            return Err(Error::Mismatch {
                path: recording.dir.clone(),
                reason: format!(
                    "the core settles for {} frames after loads, the game for {}",
                    core.settle_frames(),
                    recording.game.settle_frames
                ),
            });
        }
        core.check_ram_vars(&recording.game.ram)?;
        core.unserialize(&recording.start_state)?;
        Ok(Replayer {
            recording,
            core,
            frame: 0,
            next_check: 0,
            compare_frames: true,
        })
    }

    pub fn recording(&self) -> &Recording {
        &self.recording
    }

    pub fn core(&self) -> &Core {
        &self.core
    }

    /// The core, for reads that need `&mut` (named areas, `gth_sprites`). Running frames or
    /// loading states through it would desync the replay, so it stays in the crate.
    pub(crate) fn core_mut(&mut self) -> &mut Core {
        &mut self.core
    }

    /// The core, given up: for a caller that goes on from where the replay is, such as
    /// recording the recording's inputs again from its start state (`gth-verify --rerecord`).
    /// What the core runs from here is no longer checked against the recording.
    pub fn into_core(self) -> Core {
        self.core
    }

    /// Whether checks compare frame hashes ([`load_with_options`](Self::load_with_options)).
    pub fn compares_frames(&self) -> bool {
        self.compare_frames
    }

    /// Frames replayed so far.
    pub fn frame(&self) -> u64 {
        self.frame
    }

    /// Replays the next agent step and returns its first frame's buttons (under sticky
    /// actions, a step's frames may differ) and its frame count, or `None` at the end of the
    /// recording.
    pub fn step(&mut self) -> Result<Option<(u16, u32)>> {
        let mut first = None;
        let mut frames = 0;
        while let Some(input) = self.run_frame()? {
            first.get_or_insert(input.buttons);
            frames += 1;
            if input.step_end {
                break;
            }
        }
        Ok(first.map(|buttons| (buttons, frames)))
    }

    /// Replays the next frame and returns its input, or `None` at the end of the recording.
    /// Step boundaries are the caller's to track (`Input::step_end`).
    pub fn run_frame(&mut self) -> Result<Option<Input>> {
        let Some(input) = self.recording.inputs.get(self.frame as usize).copied() else {
            return Ok(None);
        };
        self.core.run_frames(1, input.buttons);
        self.frame += 1;
        self.verify_check()?;
        Ok(Some(input))
    }

    /// Decodes the recording's RAM variables (its `game.toml`'s) from the core now, by name.
    /// For rewards, labels and validation, never a policy's input.
    pub fn read_ram_vars(&mut self) -> Result<BTreeMap<String, i64>> {
        Ok(self.core.read_ram_vars(&self.recording.game.ram)?)
    }

    /// Replays frame by frame, verifying checks, until `game`'s `episode.terminate` first
    /// holds after a frame, the replay has run `cap` frames in all, or the recording ends,
    /// whichever comes first. `game` gives the RAM variables and the condition: it may be
    /// another config of the same game than the recording's own (today's `games/<id>`), so
    /// its variables are checked against the core's memory first ([`gth_core::Error::Ram`]).
    /// For scoring a replayed episode (`gtharness.reference`), never a policy's input.
    pub fn run_until_terminated(&mut self, game: &GameConfig, cap: u64) -> Result<Stopped> {
        self.core.check_ram_vars(&game.ram)?;
        while self.frame < cap && self.run_frame()?.is_some() {
            let ram = self.core.read_ram_vars(&game.ram)?;
            if game.terminated(&ram)? {
                return Ok(Stopped {
                    frame: self.frame,
                    ram,
                    terminated: true,
                });
            }
        }
        Ok(Stopped {
            frame: self.frame,
            ram: self.core.read_ram_vars(&game.ram)?,
            terminated: false,
        })
    }

    /// Replays frame by frame, verifying checks, until `frame` frames have run in all or the
    /// recording ends; returns the number of frames replayed in all. Stops inside an agent
    /// step if `frame` is there (for dumps of one frame, `gtharness.dump`).
    pub fn run_to(&mut self, frame: u64) -> Result<u64> {
        while self.frame < frame && self.run_frame()?.is_some() {}
        Ok(self.frame)
    }

    /// The core's memory area `id` now (as [`Core::memory`]): a libretro id or a core's
    /// private one. For dumps and labels, never a policy's input.
    pub fn memory(&mut self, id: u32) -> Option<&[u8]> {
        self.core.memory(id)
    }

    /// `len` bytes of the core's memory map at `address` now (as [`Core::read_mapped`]).
    pub fn read_mapped(&mut self, address: usize, len: usize) -> Option<&[u8]> {
        self.core.read_mapped(address, len)
    }

    /// Whether to keep the sound of the frames replayed from now on for
    /// [`take_audio`](Self::take_audio), as [`Core::set_audio_capture`]: off after loading.
    /// Capture only reads what the core makes, so it can't desync the replay. Samples pile up
    /// without a limit until taken, about 192 kB per emulated second at 48 kHz.
    pub fn set_audio_capture(&mut self, capture: bool) {
        self.core.set_audio_capture(capture);
    }

    /// Appends the sound kept since the last call to `out`, as [`Core::take_audio`].
    pub fn take_audio(&mut self, out: &mut Vec<i16>) {
        self.core.take_audio(out);
    }

    /// Replays the rest of the recording; returns the number of frames replayed in all.
    pub fn run_to_end(&mut self) -> Result<u64> {
        while self.step()?.is_some() {}
        Ok(self.frame)
    }

    fn verify_check(&mut self) -> Result<()> {
        let Some(expected) = self.recording.checks.get(self.next_check) else {
            return Ok(());
        };
        if expected.frame != self.frame {
            return Ok(());
        }
        self.next_check += 1;
        let actual = Check::take(&mut self.core, self.frame, &self.recording.game.ram);
        let names = self.recording.game.ram.keys();
        let detail = names
            .zip(actual.ram.iter().zip(&expected.ram))
            .find(|(_, (a, e))| a != e)
            .map(|(name, (a, e))| format!("RAM variable {name} is {a:?}, recorded {e:?}"))
            .or_else(|| (actual.ram_hash != expected.ram_hash).then(|| "RAM hash differs".into()))
            .or_else(|| {
                (self.compare_frames && actual.frame_hash != expected.frame_hash)
                    .then(|| "frame hash differs".into())
            });
        match detail {
            Some(detail) => Err(Error::Desync {
                first: self
                    .next_check
                    .checked_sub(2)
                    .map_or(1, |previous| self.recording.checks[previous].frame + 1),
                frame: self.frame,
                detail,
            }),
            None => Ok(()),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// A file of this test process, removed on drop.
    struct TempFile(std::path::PathBuf);

    impl TempFile {
        fn new(name: &str, data: &[u8]) -> TempFile {
            let name = format!("gth-record-{name}-{}", std::process::id());
            let path = std::env::temp_dir().join(name);
            std::fs::write(&path, data).unwrap();
            TempFile(path)
        }
    }

    impl Drop for TempFile {
        fn drop(&mut self) {
            let _ = std::fs::remove_file(&self.0);
        }
    }

    #[test]
    fn a_file_may_reach_its_limit_but_not_pass_it() {
        let data = zstd::encode_all(&[7u8; 100][..], 3).unwrap();
        let file = TempFile::new("limit", &data);
        assert_eq!(decompress(&file.0, 100).unwrap(), [7u8; 100]);
        let error = decompress(&file.0, 99).unwrap_err().to_string();
        assert!(error.contains("past its limit of 99 bytes"), "{error}");
    }

    #[test]
    fn a_log_above_the_ceiling_is_refused() {
        let data = zstd::encode_all(&[7u8; 100][..], 3).unwrap();
        let file = TempFile::new("ceiling", &data);
        assert!(decompress_log(&file.0, MAX_LOG_BYTES).is_ok());
        let error = decompress_log(&file.0, MAX_LOG_BYTES + 1)
            .unwrap_err()
            .to_string();
        assert!(error.contains("the most is 268435456"), "{error}");
    }

    #[test]
    fn a_window_above_the_cap_is_refused() {
        let mut encoder = zstd::Encoder::new(Vec::new(), 3).unwrap();
        encoder.window_log(MAX_WINDOW_LOG + 1).unwrap();
        std::io::Write::write_all(&mut encoder, &[7u8; 100]).unwrap();
        let file = TempFile::new("window", &encoder.finish().unwrap());
        let error = decompress(&file.0, 100).unwrap_err();
        assert!(matches!(error, crate::Error::Format { .. }), "{error}");
    }

    #[test]
    fn a_file_that_cannot_be_read_is_an_io_error() {
        // A directory opens on Unix and fails at the first read; Windows refuses to open it.
        let error = decompress(&std::env::temp_dir(), 100).unwrap_err();
        assert!(matches!(error, crate::Error::Io { .. }), "{error}");
    }
}
