//! [`Recorder`]: writes a recording while the caller runs the core through it.

use std::collections::BTreeMap;
use std::fs::File;
use std::io::{BufWriter, Write};
use std::num::NonZeroU32;
use std::path::{Path, PathBuf};
use std::time::{SystemTime, UNIX_EPOCH};

use gth_config::{CoreLock, GameConfig, RamValue};
use gth_core::{Core, Rng};

use crate::files::{CHECKS_BIN, GAME_TOML, INPUTS_BIN, META_TOML, START_STATE};
use crate::format::{Check, INPUTS_MAGIC, Input, MAX_STATE_BYTES, over_limit};
use crate::meta::{
    BranchMeta, ContentMeta, CoreMeta, CreditMeta, FORMAT_VERSION, Meta, PracticeMeta,
    RecorderKind, RewindMeta, StartMeta,
};
use crate::{Error, Result, content_meta, io_error};

/// zstd level for every file: small enough output for tiny inputs, fast enough to compress a
/// megabyte start state at each episode start (docs/recording-format.md, "Compression").
/// `Recording::open` caps the zstd window at 2^23; levels above 19 exceed it.
pub(crate) const ZSTD_LEVEL: i32 = 9;

/// What the caller states about a recording, kept in `meta.toml`. Every field is required, so
/// who made a recording and under which license is never left to a default.
#[derive(Debug, Clone)]
pub struct RecordingInfo {
    pub game_id: String,
    pub recorder: RecorderKind,
    pub player: String,
    pub license: String,
    /// The harness build (`_native.build_info()`).
    pub harness: BTreeMap<String, String>,
    /// The core's `cores.lock` entry, if the caller has one.
    pub core_lock: Option<CoreLock>,
    /// Frames between two checks: smaller finds a desync closer to its cause and costs a
    /// frame and RAM hash each time (24 bytes plus 9 per RAM variable).
    pub checks_every: NonZeroU32,
}

type Encoder = zstd::Encoder<'static, BufWriter<File>>;

/// Writes a recording directory (`<id>.gthrec/`, docs/recording-format.md) from the state the
/// core is in when it is created. Run every frame of the recording through
/// [`run`](Self::run), then [`finish`](Self::finish), which writes `meta.toml`: a directory
/// without it is an incomplete recording that [`Recording::open`](crate::Recording::open)
/// refuses.
///
/// The recorder doesn't own the core, so the caller must not run it other than through
/// [`run`](Self::run) (nor load a state) until it has finished.
///
/// Any error in [`run`](Self::run) or [`rewind`](Self::rewind) is terminal: the core may
/// have run a frame the recording doesn't hold, so later calls fail with [`Error::Failed`]
/// and the directory stays incomplete.
///
/// A step that would take the recording past the size limits [`Recording::open`] enforces
/// (docs/recording-format.md, "Size limits") is not such an error: it fails with
/// [`Error::Mismatch`] before any of it runs, and [`finish`](Self::finish) still completes
/// the recording as it was.
///
/// [`Recording::open`]: crate::Recording::open
///
/// The inputs and checks are also kept in memory (3 bytes a frame, and a check every
/// `checks_every` frames), for [`inputs`](Self::inputs) and to rewrite the files on a
/// rewind.
pub struct Recorder {
    dir: PathBuf,
    meta: Meta,
    ram: BTreeMap<String, RamValue>,
    /// `inputs.bin` and `checks.bin`; `None` only while a rewind reopens them.
    files: Option<Files>,
    inputs: Vec<Input>,
    checks: Vec<Check>,
    /// Scratch for one encoded check.
    check: Vec<u8>,
    /// A write failed: refuse to go on (see the type's docs).
    failed: bool,
    /// Makes the next input write fail, to test the above.
    #[cfg(test)]
    fail_next_write: bool,
}

fn encoder(path: &Path) -> Result<Encoder> {
    let file = File::create(path).map_err(io_error(path))?;
    zstd::Encoder::new(BufWriter::new(file), ZSTD_LEVEL).map_err(io_error(path))
}

const NO_FILES: &str = "only a failed rewind leaves no files, and it fails the recorder";

/// The two streamed files of a recording being written.
struct Files {
    inputs: Encoder,
    checks: Encoder,
}

impl Files {
    /// Creates (or empties) `inputs.bin` and `checks.bin` in `dir` and writes their headers.
    fn create(dir: &Path, ram_vars: usize) -> Result<Files> {
        let path = dir.join(INPUTS_BIN);
        let mut inputs = encoder(&path)?;
        inputs.write_all(INPUTS_MAGIC).map_err(io_error(&path))?;
        let path = dir.join(CHECKS_BIN);
        let mut checks = encoder(&path)?;
        checks
            .write_all(&Check::header(ram_vars))
            .map_err(io_error(&path))?;
        Ok(Files { inputs, checks })
    }
}

impl Recorder {
    /// Starts a recording in the new directory `dir` (its parent is created if missing; `dir`
    /// itself must not exist), from the core's current state, which it reloads (as a replay
    /// does, so both start with no frame drawn). `game` is the config the core runs (copied
    /// into the recording), and `content` the path the core loaded, whose SHA-1 (or for an
    /// `in_parent` clone, its parent archive's) goes into `meta.toml`.
    pub fn create(
        dir: &Path,
        core: &mut Core,
        game: &GameConfig,
        content: Option<&Path>,
        info: RecordingInfo,
    ) -> Result<Recorder> {
        let content = content.map(|path| content_meta(game, path)).transpose()?;
        Recorder::create_identified(dir, core, game, content, info)
    }

    /// [`create`](Self::create) with the content's identity ([`content_meta`]) already known,
    /// so the content isn't read: that takes most of a short recording's start (a disc is
    /// hundreds of megabytes). `content` must be what the core loaded.
    pub fn create_identified(
        dir: &Path,
        core: &mut Core,
        game: &GameConfig,
        content: Option<ContentMeta>,
        info: RecordingInfo,
    ) -> Result<Recorder> {
        let mismatch = |reason: &str| Error::Mismatch {
            path: dir.to_owned(),
            reason: reason.to_owned(),
        };
        if info.game_id.is_empty() || info.player.is_empty() || info.license.is_empty() {
            return Err(mismatch("game_id, player and license must not be empty"));
        }
        if core.settle_frames() != game.settle_frames {
            return Err(mismatch(
                "the core settles after loads for another number of frames than the game's settle_frames",
            ));
        }
        let state = core.serialize()?;
        if state.len() as u64 > MAX_STATE_BYTES {
            return Err(mismatch(&format!(
                "the start state is {} bytes; the most is {MAX_STATE_BYTES}",
                state.len()
            )));
        }
        // The replay starts by loading this state, which clears the frame: a core that repeats
        // its frame (dupes) until the first check would otherwise hash the last frame drawn
        // before recording here and a black one there. Recording from the reloaded state also
        // finds a core whose savestates don't restore everything now rather than at replay.
        core.unserialize(&state)?;
        if let Some(parent) = dir.parent() {
            std::fs::create_dir_all(parent).map_err(io_error(parent))?;
        }
        std::fs::create_dir(dir).map_err(io_error(dir))?;

        let game_toml = game.recorded_toml();
        let path = dir.join(GAME_TOML);
        std::fs::write(&path, &game_toml).map_err(io_error(&path))?;
        let path = dir.join(START_STATE);
        let compressed = zstd::encode_all(state.as_slice(), ZSTD_LEVEL).map_err(io_error(&path))?;
        std::fs::write(&path, compressed).map_err(io_error(&path))?;

        let files = Files::create(dir, game.ram.len())?;

        let system = core.system_info();
        let meta = Meta {
            format_version: FORMAT_VERSION,
            game_id: info.game_id,
            game_config_sha1: gth_config::sha1_hex(game_toml.as_bytes()),
            recorder: info.recorder,
            player: info.player,
            license: info.license,
            created_unix: SystemTime::now()
                .duration_since(UNIX_EPOCH)
                .map_or(0, |d| d.as_secs()),
            fps: core.av_info().fps,
            frames: 0,
            steps: 0,
            checks_every: info.checks_every.get(),
            core: CoreMeta {
                name: game.core.clone(),
                library_name: system.library_name.clone(),
                library_version: system.library_version.clone(),
                lock: info.core_lock.map(|lock| {
                    toml::Table::try_from(lock).expect("a CoreLock serializes to a table")
                }),
            },
            content,
            start: StartMeta {
                sha1: gth_config::sha1_hex(&state),
                size: state.len() as u64,
            },
            harness: info.harness,
            branch: None,
            rewind: Vec::new(),
            credit: None,
            practice: None,
        };
        Ok(Recorder {
            dir: dir.to_owned(),
            meta,
            ram: game.ram.clone(),
            files: Some(files),
            inputs: Vec::new(),
            checks: Vec::new(),
            check: Vec::new(),
            failed: false,
            #[cfg(test)]
            fail_next_write: false,
        })
    }

    /// The recording's directory.
    pub fn dir(&self) -> &Path {
        &self.dir
    }

    /// Frames recorded so far.
    pub fn frames(&self) -> u64 {
        self.meta.frames
    }

    /// The inputs recorded so far, frame by frame.
    pub fn inputs(&self) -> &[Input] {
        &self.inputs
    }

    /// The rewinds spliced in so far (`[[rewind]]` in `meta.toml`).
    pub fn rewinds(&self) -> &[RewindMeta] {
        &self.meta.rewind
    }

    /// Labels the recording as a side recording branched off another (`[branch]` in
    /// `meta.toml`, docs/recording-format.md).
    pub fn set_branch(&mut self, branch: BranchMeta) {
        self.meta.branch = Some(branch);
    }

    /// Labels the recording as a try at a practice spot (`[practice]` in `meta.toml`,
    /// docs/recording-format.md). Fails with [`Error::Mismatch`] if the spot has no name.
    pub fn set_practice(&mut self, practice: PracticeMeta) -> Result<()> {
        if practice.spot.is_empty() {
            return Err(Error::Mismatch {
                path: self.dir.clone(),
                reason: "a practice spot needs a name".into(),
            });
        }
        self.meta.practice = Some(practice);
        Ok(())
    }

    /// Sets the credit the recording starts on (`[credit] start`, 1 unless set): a recording
    /// whose start state was taken after a continue.
    pub fn set_start_credit(&mut self, credit: u32) -> Result<()> {
        if credit == 0 {
            return Err(Error::Mismatch {
                path: self.dir.clone(),
                reason: "credits count from 1, not 0".into(),
            });
        }
        self.credit_meta().start = credit;
        Ok(())
    }

    /// Marks a continue at the current frame (`[credit] continues`): the next frame run is
    /// the first of the continue's script, on the next credit.
    pub fn mark_continue(&mut self) -> Result<()> {
        self.check_not_failed()?;
        let frames = self.meta.frames;
        if self.credit_meta().continues.last() == Some(&frames) {
            return Err(Error::Mismatch {
                path: self.dir.clone(),
                reason: format!("a second continue at frame {frames}, with no frame between"),
            });
        }
        self.credit_meta().continues.push(frames);
        Ok(())
    }

    fn credit_meta(&mut self) -> &mut CreditMeta {
        self.meta.credit.get_or_insert_with(|| CreditMeta {
            start: 1,
            continues: Vec::new(),
        })
    }

    /// The credit of the next frame run.
    pub fn credit(&self) -> u32 {
        self.meta.credit_of_frame(self.meta.frames)
    }

    /// Truncates the recording to its first `rewind.frame` frames (and their checks) and
    /// records the rewind (`[[rewind]]`), dropping earlier rewinds to later frames, which
    /// are no longer on its timeline. The caller must already have put the core in the state
    /// after those frames, as running them from the start state would: the recording goes on
    /// from there and must replay as one run.
    ///
    /// Fails with [`Error::Mismatch`], changing nothing, if the recording has fewer frames or
    /// the frame isn't the end of an agent step. A failed rewrite of the files is terminal,
    /// as in [`run`](Self::run).
    pub fn rewind(&mut self, rewind: RewindMeta) -> Result<()> {
        self.check_not_failed()?;
        let frames = rewind.frame;
        let mid_step = frames
            .checked_sub(1)
            .and_then(|last| self.inputs.get(last as usize))
            .is_some_and(|input| !input.step_end);
        if frames > self.meta.frames || mid_step {
            return Err(Error::Mismatch {
                path: self.dir.clone(),
                reason: format!(
                    "cannot rewind to frame {frames} of {}: past the end or inside a step",
                    self.meta.frames
                ),
            });
        }
        self.inputs.truncate(frames as usize);
        self.checks.retain(|check| check.frame <= frames);
        self.meta.frames = frames;
        self.meta.steps = self.inputs.iter().filter(|input| input.step_end).count() as u64;
        self.meta.rewind.retain(|earlier| earlier.frame <= frames);
        if let Some(credit) = &mut self.meta.credit {
            // A continue at `frames` hasn't run a frame of its script yet: it goes too.
            credit.continues.retain(|&n| n < frames);
        }
        self.meta.rewind.push(rewind);
        let result = self.rewrite();
        self.failed = result.is_err();
        result
    }

    /// Rewrites `inputs.bin` and `checks.bin` from the in-memory logs.
    fn rewrite(&mut self) -> Result<()> {
        // Drop the old encoders before the files are recreated: their buffers flush into
        // the files on drop, which must happen before the truncation, not after it.
        drop(self.files.take());
        let mut files = Files::create(&self.dir, self.ram.len())?;
        let path = self.dir.join(INPUTS_BIN);
        for input in &self.inputs {
            files
                .inputs
                .write_all(&input.encode())
                .map_err(io_error(&path))?;
        }
        let path = self.dir.join(CHECKS_BIN);
        for check in &self.checks {
            self.check.clear();
            check.encode(&mut self.check);
            files
                .checks
                .write_all(&self.check)
                .map_err(io_error(&path))?;
        }
        self.files = Some(files);
        Ok(())
    }

    fn files(&mut self) -> &mut Files {
        self.files.as_mut().expect(NO_FILES)
    }

    /// Runs one agent step: `frames` frames with `buttons` held, as
    /// [`Core::run_frames`] does, recording each and checking every `checks_every` frames.
    /// `frames == 0` runs and records nothing.
    pub fn run(&mut self, core: &mut Core, frames: u32, buttons: u16) -> Result<()> {
        self.check_not_failed()?;
        self.check_room(frames)?;
        let result = self.record(core, frames, buttons, None);
        self.failed = result.is_err();
        result
    }

    /// Runs one agent step with sticky actions, as [`Core::run_sticky`] does, recording each
    /// frame's effective buttons (the ones the core saw), so the recording replays without
    /// `rng`.
    pub fn run_sticky(
        &mut self,
        core: &mut Core,
        frames: u32,
        buttons: u16,
        sticky_prob: f64,
        rng: &mut Rng,
    ) -> Result<()> {
        self.check_not_failed()?;
        self.check_room(frames)?;
        let result = self.record(core, frames, buttons, Some((sticky_prob, rng)));
        self.failed = result.is_err();
        result
    }

    fn check_not_failed(&self) -> Result<()> {
        if self.failed {
            return Err(Error::Failed {
                path: self.dir.clone(),
            });
        }
        Ok(())
    }

    /// Refuses a step of `frames` more frames that would leave a recording too big to open.
    fn check_room(&self, frames: u32) -> Result<()> {
        let total = self.meta.frames.saturating_add(u64::from(frames));
        match over_limit(total, self.meta.checks_every, self.ram.len()) {
            None => Ok(()),
            Some(why) => Err(Error::Mismatch {
                path: self.dir.clone(),
                reason: format!(
                    "the recording is full at {} frames; with {frames} more, {why}",
                    self.meta.frames
                ),
            }),
        }
    }

    fn record(
        &mut self,
        core: &mut Core,
        frames: u32,
        buttons: u16,
        mut sticky: Option<(f64, &mut Rng)>,
    ) -> Result<()> {
        for i in 0..frames {
            let held = match &mut sticky {
                Some((sticky_prob, rng)) => core.sticky_buttons(buttons, *sticky_prob, rng),
                None => buttons,
            };
            core.run_frames(1, held);
            let input = Input {
                buttons: held,
                step_end: i + 1 == frames,
            };
            let path = self.dir.join(INPUTS_BIN);
            #[cfg(test)]
            if std::mem::take(&mut self.fail_next_write) {
                return Err(io_error(&path)(std::io::Error::other("injected failure")));
            }
            self.files()
                .inputs
                .write_all(&input.encode())
                .map_err(io_error(&path))?;
            self.inputs.push(input);
            self.meta.frames += 1;
            if self
                .meta
                .frames
                .is_multiple_of(u64::from(self.meta.checks_every))
            {
                self.write_check(core)?;
            }
        }
        if frames > 0 {
            self.meta.steps += 1;
        }
        Ok(())
    }

    fn write_check(&mut self, core: &mut Core) -> Result<()> {
        let check = Check::take(core, self.meta.frames, &self.ram);
        self.check.clear();
        check.encode(&mut self.check);
        let path = self.dir.join(CHECKS_BIN);
        self.files
            .as_mut()
            .expect(NO_FILES)
            .checks
            .write_all(&self.check)
            .map_err(io_error(&path))?;
        self.checks.push(check);
        Ok(())
    }

    /// Checks the state after the last frame (unless a periodic check just did), closes the
    /// files and writes `meta.toml`, which completes the recording. Returns its directory.
    /// Fails with [`Error::Failed`], writing nothing, if a [`run`](Self::run) failed.
    pub fn finish(mut self, core: &mut Core) -> Result<PathBuf> {
        self.check_not_failed()?;
        if !self
            .meta
            .frames
            .is_multiple_of(u64::from(self.meta.checks_every))
        {
            self.write_check(core)?;
        }
        let files = self.files.take().expect(NO_FILES);
        for (encoder, name) in [(files.inputs, INPUTS_BIN), (files.checks, CHECKS_BIN)] {
            let path = self.dir.join(name);
            let mut writer = encoder.finish().map_err(io_error(&path))?;
            writer.flush().map_err(io_error(&path))?;
        }
        let frames = self.meta.frames;
        if let Some(credit) = &mut self.meta.credit {
            // A continue with none of its script recorded never happened here.
            credit.continues.retain(|&n| n < frames);
            if credit.start == 1 && credit.continues.is_empty() {
                self.meta.credit = None;
            }
        }
        let path = self.dir.join(META_TOML);
        std::fs::write(&path, self.meta.to_toml()).map_err(io_error(&path))?;
        Ok(self.dir)
    }
}

#[cfg(test)]
mod tests {
    use std::sync::{Mutex, MutexGuard, PoisonError};

    use super::*;

    /// One core per process: the tests that load one take turns.
    static SERIAL: Mutex<()> = Mutex::new(());

    /// The test core, its game and a fresh directory for the test `name`.
    fn setup(name: &str) -> (MutexGuard<'static, ()>, Core, GameConfig, PathBuf) {
        let serial = SERIAL.lock().unwrap_or_else(PoisonError::into_inner);
        let path = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../games/testcore/game.toml");
        let game = GameConfig::load(&path).unwrap();
        let dir = std::env::temp_dir().join(format!("gth-record-{name}-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        let core = Core::load(
            gth_test_support::testcore_path(),
            None,
            &std::env::temp_dir(),
            &game.core_options,
            game.settle_frames,
        )
        .unwrap();
        (serial, core, game, dir)
    }

    fn info(checks_every: u32) -> RecordingInfo {
        RecordingInfo {
            game_id: "testcore".into(),
            recorder: RecorderKind::Scripted,
            player: "unit test".into(),
            license: "CC0-1.0".into(),
            harness: BTreeMap::new(),
            core_lock: None,
            checks_every: NonZeroU32::new(checks_every).unwrap(),
        }
    }

    #[test]
    fn a_failed_write_leaves_the_recording_incomplete() {
        let (_serial, mut core, game, dir) = setup("unit");
        let info = info(10);
        let recording = dir.join("failed.gthrec");
        let mut recorder = Recorder::create(&recording, &mut core, &game, None, info).unwrap();
        recorder.run(&mut core, 5, 0).unwrap();
        recorder.fail_next_write = true;
        let error = recorder.run(&mut core, 5, 0).unwrap_err();
        assert!(error.to_string().contains("injected failure"), "{error}");
        let error = recorder.run(&mut core, 5, 0).unwrap_err();
        assert!(matches!(error, Error::Failed { .. }), "{error}");
        let error = recorder.finish(&mut core).unwrap_err();
        assert!(matches!(error, Error::Failed { .. }), "{error}");
        assert!(!recording.join(META_TOML).exists());
        let error = crate::Recording::open(&recording).unwrap_err();
        assert!(error.to_string().contains("incomplete"), "{error}");
        std::fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn credits_are_marked_truncated_by_rewinds_and_kept_only_when_not_one() {
        let (_serial, mut core, game, dir) = setup("credits");
        let finish = |recorder: Recorder, core: &mut Core| {
            let path = recorder.finish(core).unwrap();
            crate::Recording::open(&path).unwrap().meta.credit
        };
        let mut recorder =
            Recorder::create(&dir.join("one.gthrec"), &mut core, &game, None, info(10)).unwrap();
        recorder.run(&mut core, 4, 0).unwrap();
        recorder.mark_continue().unwrap();
        assert_eq!(recorder.credit(), 2);
        assert_eq!(
            finish(recorder, &mut core),
            None,
            "a continue with no frames after"
        );

        let mut recorder =
            Recorder::create(&dir.join("two.gthrec"), &mut core, &game, None, info(10)).unwrap();
        recorder.set_start_credit(2).unwrap();
        recorder.run(&mut core, 4, 0).unwrap();
        recorder.mark_continue().unwrap();
        assert!(
            recorder.mark_continue().is_err(),
            "two continues at one frame"
        );
        recorder.run(&mut core, 3, 0).unwrap();
        recorder.mark_continue().unwrap();
        recorder.run(&mut core, 2, 0).unwrap();
        assert_eq!(recorder.credit(), 4);
        // A rewind to the second continue's frame undoes it.
        recorder
            .rewind(RewindMeta {
                frame: 7,
                cause: crate::RewindCause::Manual,
                clip: "clip.gthrec".into(),
            })
            .unwrap();
        assert_eq!(recorder.credit(), 3);
        recorder.run(&mut core, 1, 0).unwrap();
        let credit = finish(recorder, &mut core).unwrap();
        assert_eq!((credit.start, credit.continues), (2, vec![4]));
        assert!(
            Recorder::create(&dir.join("x.gthrec"), &mut core, &game, None, info(10))
                .unwrap()
                .set_start_credit(0)
                .is_err()
        );
        std::fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn a_step_past_the_frame_limit_is_refused_before_it_runs() {
        let (_serial, mut core, game, dir) = setup("full");
        let info = info(60);
        let recording = dir.join("full.gthrec");
        let mut recorder = Recorder::create(&recording, &mut core, &game, None, info).unwrap();
        // As if all but 5 of the frames allowed had run.
        recorder.meta.frames = crate::format::MAX_FRAMES - 5;
        let state = core.serialize().unwrap();
        let mut rng = Rng::new(1);
        for error in [
            recorder.run(&mut core, 6, 0).unwrap_err(),
            recorder
                .run_sticky(&mut core, 6, 0, 0.5, &mut rng)
                .unwrap_err(),
        ] {
            assert!(error.to_string().contains("recording is full"), "{error}");
        }
        assert_eq!(core.serialize().unwrap(), state);
        assert!(recorder.inputs().is_empty());
        // A step that fits still records.
        recorder.run(&mut core, 5, 0).unwrap();
        assert_eq!(recorder.frames(), crate::format::MAX_FRAMES);
        assert!(recorder.run(&mut core, 1, 0).is_err());
        drop(recorder);
        std::fs::remove_dir_all(&dir).unwrap();
    }
}
