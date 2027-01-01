//! [`Session`]: the headless half of the player. It runs the core one frame at a time,
//! records through `gth-record`, and handles the hotkeys (save and load state, pause,
//! recording, rewind). The window, audio and controllers (the binary) only feed it masks.

use std::collections::{BTreeMap, VecDeque};
use std::num::NonZeroU32;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU32, Ordering};
use std::time::{SystemTime, UNIX_EPOCH};

use gth_config::{CoreLock, GameConfig};
use gth_core::Core;
use gth_record::{
    BranchMeta, ContentMeta, PracticeMeta, RECORDING_SUFFIX, Recorder, RecorderKind, RecordingInfo,
    RewindCause, RewindMeta,
};

/// Frames between two ring-buffer savestates while recording. A rewind loads the latest
/// one at or before its frame and replays the input log forward, so this bounds that replay
/// (docs/human-play.md, "Rewind", has the measurements behind it).
pub const SNAPSHOT_EVERY: u64 = 30;

/// Rewinds the ring buffer covers back to back: two deaths inside one rewind length of each
/// other rewind past the first one's branch frame.
pub const RING_REWINDS: u64 = 4;

/// How and where recordings are made. Every field is required (as in `RecordingInfo`), so
/// who recorded and under which license is never a default.
#[derive(Debug, Clone)]
pub struct RecordSettings {
    /// Recordings go to `<dir>/<game_id>-<UTC time>-<pid>-<n>.gthrec`, as `RetroEnv`'s.
    pub dir: PathBuf,
    pub recorder: RecorderKind,
    pub player: String,
    pub license: String,
    pub checks_every: NonZeroU32,
    /// The core's `cores.lock` entry, kept as `[core.lock]`: only when the loaded core file
    /// is the build the lock pins (`game::pinned_core`), as `RetroEnv` does, else `None`.
    pub core_lock: Option<CoreLock>,
    /// Frames a rewind goes back (`--rewind-seconds`), 0 for no rewinds. It decides which
    /// frames the main recording keeps and where each clip starts, so it is required too.
    pub rewind_frames: u64,
}

/// What rewinds this session does (docs/human-play.md, "Rewind").
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum RewindMode {
    /// `rewind_frames` is 0.
    Off,
    /// The rewind hotkey only, with the reason there is no automatic rewind.
    ManualOnly(String),
    /// On a lost life (see [`lost_a_life`]), and on the hotkey.
    Auto,
}

/// What a hotkey (or a rewind) did, for the player to show.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Event {
    Paused(bool),
    StateSaved(PathBuf),
    StateLoaded,
    RecordingStarted(PathBuf),
    RecordingFinished(PathBuf),
    /// The recording was rewound from frame `from` to `to` (and the session paused); `clip`
    /// holds the frames in between.
    Rewound {
        from: u64,
        to: u64,
        cause: RewindCause,
        clip: PathBuf,
    },
    /// Something failed during a frame that play goes on through (an automatic rewind, or a
    /// ring savestate); the message says what, and whether the recording stopped.
    Warning(String),
}

/// One game being played.
pub struct Session {
    core: Core,
    game: GameConfig,
    game_id: String,
    content: Option<PathBuf>,
    /// `content`'s identity, from the first recording on: hashing it takes far longer than
    /// the rest of a recording's start, and the core keeps what it loaded.
    identity: Option<ContentMeta>,
    settings: RecordSettings,
    recorder: Option<Recorder>,
    /// The practice slot, also kept in `<dir>/<game_id>.state`.
    slot: Option<Vec<u8>>,
    paused: bool,
    /// Whether `lives` is watched: the game has it and the core's memory holds it.
    lives: bool,
    /// Whether `playing` is watched: the game has it (and `lives` is watched).
    playing: bool,
    /// Whether `game_over` is watched: the game has it (and `lives` is watched).
    game_over: bool,
    /// Whether `cleared` is watched: the game has it (and `lives` is watched).
    cleared: bool,
    /// Why there is no `lives` to watch, when there isn't.
    no_lives: Option<String>,
    /// The running recording's rewind state.
    rewind: Option<Rewinding>,
    /// When the running recording ends by itself ([`record_run`](Session::record_run)).
    run_end: Option<RunEnd>,
    /// Events of automatic rewinds, for [`take_events`](Session::take_events).
    events: Vec<Event>,
}

/// Rewind state of the running recording.
struct Rewinding {
    /// Savestates `(frames, state)` of the recording, oldest first, one every
    /// [`SNAPSHOT_EVERY`] frames and one at its start.
    ring: VecDeque<(u64, Vec<u8>)>,
    /// The watched values after the last frame.
    watch: Watch,
    /// Clips made from the recording, to number their names.
    clips: u32,
}

/// Watches a run ([`Session::record_run`]) for its game over.
struct RunEnd {
    /// `episode.terminate` has not held at least once since the run's start, so from here it
    /// means game over. `gth_record::shard::Playing` arms alike, but from the first input on
    /// and once per observation; this looks at every frame.
    armed: bool,
    /// Frames to record once the game is over.
    after: u64,
    /// Frames still to record, from the game over on.
    left: Option<u64>,
}

/// Errors are strings: the player shows them and carries on or quits.
pub type Result<T> = std::result::Result<T, String>;

impl Session {
    /// `core` has loaded `game` (`content` is the path it loaded, for the recording's
    /// identity).
    pub fn new(
        core: Core,
        game: GameConfig,
        game_id: &str,
        content: Option<PathBuf>,
        settings: RecordSettings,
    ) -> Session {
        let mut core = core;
        let no_lives = if game.ram.contains_key("lives") {
            // The others too: watching `lives` without the variables the
            // game says decide a death would rewind when it shouldn't, or not when it
            // should (see `lost_a_life`). Each is checked alone, with the variables it is a
            // sum of, so the error names it.
            (["lives", "playing", "game_over", "cleared"].into_iter())
                .filter(|name| game.ram.contains_key(*name))
                .find_map(|name| {
                    core.check_ram_value(name, &game.ram)
                        .err()
                        .map(|error| format!("cannot read `{name}`: {error}"))
                })
        } else {
            Some("the game has no `lives` RAM variable".to_owned())
        };
        let lives = no_lives.is_none();
        let playing = lives && game.ram.contains_key("playing");
        let game_over = lives && game.ram.contains_key("game_over");
        let cleared = lives && game.ram.contains_key("cleared");
        Session {
            core,
            game,
            game_id: game_id.to_owned(),
            content,
            identity: None,
            settings,
            recorder: None,
            slot: None,
            paused: false,
            lives,
            playing,
            game_over,
            cleared,
            no_lives,
            rewind: None,
            run_end: None,
            events: Vec::new(),
        }
    }

    /// What rewinds this session does, for the player to say at start.
    pub fn rewind_mode(&self) -> RewindMode {
        match (&self.no_lives, self.settings.rewind_frames) {
            (_, 0) => RewindMode::Off,
            (Some(why), _) => RewindMode::ManualOnly(why.clone()),
            (None, _) => RewindMode::Auto,
        }
    }

    /// Whether deaths count only in play: the session watches the game's `playing`, the
    /// `watches_playing` argument of [`lost_a_life`].
    pub fn watches_playing(&self) -> bool {
        self.playing
    }

    /// The events of automatic rewinds since the last call, oldest first.
    pub fn take_events(&mut self) -> Vec<Event> {
        std::mem::take(&mut self.events)
    }

    pub fn core(&self) -> &Core {
        &self.core
    }

    /// The core, to take its audio and frame. Don't run it or load states through this
    /// while recording: the recording would miss those frames.
    pub fn core_mut(&mut self) -> &mut Core {
        &mut self.core
    }

    pub fn is_paused(&self) -> bool {
        self.paused
    }

    /// Clips made from the running recording so far (0 when not recording).
    pub fn rewinds(&self) -> u32 {
        self.rewind.as_ref().map_or(0, |r| r.clips)
    }

    /// The running recording's directory and frames so far.
    pub fn recording(&self) -> Option<(&Path, u64)> {
        self.recorder.as_ref().map(|r| (r.dir(), r.frames()))
    }

    /// Runs one frame with `buttons` held (recorded, when recording), unless paused.
    /// Returns whether a frame ran. A failed recording write ends the recording, which
    /// stays incomplete, and is returned as the error; play goes on.
    ///
    /// While recording, a life lost in the frame ([`lost_a_life`]) rewinds (see
    /// [`rewind`](Self::rewind)); its event waits in [`take_events`](Self::take_events), as
    /// does an [`Event::Warning`] if the rewind or a ring savestate fails: the frame has run
    /// either way. Only a failed recording write is the error.
    ///
    /// A run ([`record_run`](Self::record_run)) ends here when its game is over: the
    /// recording is finished, its [`Event::RecordingFinished`] waits in `take_events`, and
    /// the session is paused.
    pub fn run_frame(&mut self, buttons: u16) -> Result<bool> {
        if self.paused {
            return Ok(false);
        }
        let Some(recorder) = &mut self.recorder else {
            self.core.run_frames(1, buttons);
            return Ok(true);
        };
        if let Err(error) = recorder.run(&mut self.core, 1, buttons) {
            self.stop_recording();
            return Err(format!("recording failed and stays incomplete: {error}"));
        }
        let frames = recorder.frames();
        if self.run_ended() {
            self.paused = true;
            let finished = self.toggle_recording()?;
            self.events.push(finished);
            return Ok(true);
        }
        if self.settings.rewind_frames == 0 {
            return Ok(true);
        }
        // Lives first, so a failed savestate can't delay a death by a frame.
        let watch = self.watch();
        let watches_playing = self.watches_playing();
        let rewinding = self.rewinding();
        let dropped = lost_a_life(rewinding.watch, watch, watches_playing);
        rewinding.watch = watch;
        if dropped {
            match self.rewind_by(RewindCause::Lives) {
                // The core is back at the branch: no savestate of the death frame.
                Ok(event) => {
                    self.events.push(event);
                    return Ok(true);
                }
                Err(error) => self.events.push(Event::Warning(error)),
            }
        }
        if self.rewind.is_some() && frames.is_multiple_of(SNAPSHOT_EVERY) {
            match self.core.serialize() {
                Ok(state) => {
                    let depth = self.ring_depth();
                    let rewinding = self.rewinding();
                    rewinding.ring.push_back((frames, state));
                    while rewinding.ring.len() > depth {
                        rewinding.ring.pop_front();
                    }
                }
                Err(error) => self.events.push(Event::Warning(format!(
                    "no rewind savestate at frame {frames}, rewinds may reach less far: {error}"
                ))),
            }
        }
        Ok(true)
    }

    /// Savestates the ring keeps: [`RING_REWINDS`] rewinds back, plus one for the savestate
    /// before the oldest branch frame.
    pub fn ring_depth(&self) -> usize {
        let frames = RING_REWINDS.saturating_mul(self.settings.rewind_frames);
        usize::try_from(frames.div_ceil(SNAPSHOT_EVERY))
            .unwrap_or(usize::MAX)
            .saturating_add(1)
    }

    fn rewinding(&mut self) -> &mut Rewinding {
        self.rewind
            .as_mut()
            .expect("a recording with rewinds on has its rewind state")
    }

    /// The watched `lives`, `playing`, `game_over` and `cleared` now, each when watched and
    /// its bytes decode: what [`lost_a_life`] compares between frames to count a death. A
    /// variable is watched when the game names it and the core can read all four (what the
    /// game names of them); otherwise nothing is
    /// ([`RewindMode::ManualOnly`]). Tools that run the core themselves, like the ROM sweep,
    /// read it to count deaths as the session does.
    pub fn watch(&mut self) -> Watch {
        let mut read = |name, watched: bool| {
            let value = watched.then(|| self.core.read_ram_value(name, &self.game.ram));
            value.and_then(|value| value.ok())
        };
        Watch {
            lives: read("lives", self.lives),
            playing: read("playing", self.playing),
            game_over: read("game_over", self.game_over),
            cleared: read("cleared", self.cleared),
        }
    }

    /// Ends the running recording without finishing it (it stays incomplete).
    fn stop_recording(&mut self) {
        self.recorder = None;
        self.rewind = None;
        self.run_end = None;
    }

    /// After a recorded frame: whether the run is over and its last frames are recorded.
    /// Always false for a recording that isn't a run.
    fn run_ended(&mut self) -> bool {
        let Some(mut end) = self.run_end.take() else {
            return false;
        };
        end.left = match end.left {
            Some(left) => Some(left.saturating_sub(1)),
            None => {
                let over = self.terminated();
                let game_over = over && end.armed;
                end.armed |= !over;
                game_over.then_some(end.after)
            }
        };
        let ended = end.left == Some(0);
        self.run_end = Some(end);
        ended
    }

    /// Whether the game's `episode.terminate` holds now. Values that don't decode on this
    /// frame (`record_run` checked that they can be read) are no game over.
    fn terminated(&mut self) -> bool {
        let values: gth_core::Result<BTreeMap<String, i64>> =
            (self.game.episode.terminate.variables().into_iter())
                .map(|name| {
                    let value = self.core.read_ram_value(name, &self.game.ram)?;
                    Ok((name.to_owned(), value))
                })
                .collect();
        values.is_ok_and(|values| self.game.terminated(&values).unwrap_or(false))
    }

    /// Rewinds the running recording by `rewind_frames` (to its start, or to just after the
    /// ring buffer's oldest savestate, if that's later), and pauses so the player can take over
    /// from there. The frames rewound over become a clip, a side recording labelled with
    /// the branch (`[branch]`, docs/recording-format.md), and the recording itself is
    /// truncated to the branch frame (`[[rewind]]`), so it stays one run from its start.
    ///
    /// Fails with nothing changed when not recording, rewinds are off, or there is nothing
    /// to rewind. If making the clip fails, the game goes back to where it was and the clip
    /// is removed. If the recording itself can't be rewritten, it stays incomplete.
    pub fn rewind(&mut self) -> Result<Event> {
        self.rewind_by(RewindCause::Manual)
    }

    fn rewind_by(&mut self, cause: RewindCause) -> Result<Event> {
        let Some(recorder) = &self.recorder else {
            return Err("nothing to rewind: not recording".into());
        };
        if self.settings.rewind_frames == 0 {
            return Err("rewind is off (--rewind-seconds 0)".into());
        }
        let death = recorder.frames();
        let oldest = self
            .rewinding()
            .ring
            .front()
            .map_or(death, |(frame, _)| *frame);
        // Past frame 0, the oldest savestate's frame plus what `seek` must replay after it.
        let reachable = if oldest == 0 {
            0
        } else {
            oldest + self.seek_frames()
        };
        let branch = death
            .saturating_sub(self.settings.rewind_frames)
            .max(reachable);
        if branch >= death {
            return Err(format!(
                "nothing to rewind: at frame {death}, the oldest reachable"
            ));
        }
        let clip = match self.make_clip(branch, death, cause) {
            Ok(clip) => clip,
            Err(error) => {
                let restored = self.seek(death);
                // The replays' samples aren't the player's to hear.
                self.core.take_audio(&mut Vec::new());
                if let Err(restore) = restored {
                    self.stop_recording();
                    return Err(format!(
                        "rewind failed ({error}) and so did going back ({restore}): the \
                         recording stops and stays incomplete"
                    ));
                }
                return Err(format!("rewind failed, play goes on: {error}"));
            }
        };
        let clip_name = file_name(&clip);
        let rewound = self.seek(branch).and_then(|()| {
            let recorder = self.recorder.as_mut().expect("checked above");
            recorder
                .rewind(RewindMeta {
                    frame: branch,
                    cause,
                    clip: clip_name,
                })
                .map_err(|e| e.to_string())
        });
        if let Err(error) = rewound {
            self.stop_recording();
            return Err(format!(
                "cannot rewind the recording, which stops and stays incomplete: {error}"
            ));
        }
        let watch = self.watch();
        let rewinding = self.rewinding();
        rewinding.ring.retain(|(frame, _)| *frame <= branch);
        rewinding.watch = watch;
        // The replays' samples aren't the player's to hear.
        self.core.take_audio(&mut Vec::new());
        self.paused = true;
        Ok(Event::Rewound {
            from: death,
            to: branch,
            cause,
            clip,
        })
    }

    /// Frames `seek` replays after a savestate at least: one, so the core has drawn the
    /// frame shown (a loaded savestate clears the picture), plus the game's settle frames.
    /// The first frame after a settled load shows what settling ran, not the frame before
    /// the state (docs/games.md, `settle_frames`); the frames after it are the recording's.
    fn seek_frames(&self) -> u64 {
        1 + u64::from(self.core.settle_frames())
    }

    /// Puts the core in the recording's state after `frame` frames: loads the ring's latest
    /// savestate at least [`seek_frames`](Self::seek_frames) before it and replays the
    /// logged inputs from there, so the core draws the frame shown at `frame` as the
    /// recording did. The start savestate (frame 0) serves any frame, with no margin: the
    /// recording began from that same settled load, as the replayer does, so the frames
    /// after it are the recording's (and at frame 0 itself, neither has a picture yet).
    fn seek(&mut self, frame: u64) -> Result<()> {
        let seek_frames = self.seek_frames();
        let rewinding = self.rewind.as_ref().expect("seeking while rewinding");
        let (from, state) = rewinding
            .ring
            .iter()
            .rev()
            .find(|(at, _)| *at == 0 || *at + seek_frames <= frame)
            .ok_or_else(|| format!("no savestate before frame {frame}"))?;
        self.core.unserialize(state).map_err(|e| e.to_string())?;
        let recorder = self.recorder.as_ref().expect("seeking while recording");
        for input in &recorder.inputs()[*from as usize..frame as usize] {
            self.core.run_frames(1, input.buttons);
        }
        Ok(())
    }

    /// Records frames `branch..death` of the running recording again, from the state at
    /// `branch`, as a clip beside it; returns the clip's directory. Leaves the core at
    /// `death` on success.
    fn make_clip(&mut self, branch: u64, death: u64, cause: RewindCause) -> Result<PathBuf> {
        self.seek(branch)?;
        let main = self
            .recorder
            .as_ref()
            .expect("making a clip while recording");
        let parent = file_name(main.dir());
        let stem = parent.strip_suffix(RECORDING_SUFFIX).unwrap_or(&parent);
        let rewinding = self.rewind.as_mut().expect("making a clip while rewinding");
        rewinding.clips += 1;
        let dir = main.dir().with_file_name(format!(
            "{stem}-rewind-{:03}{RECORDING_SUFFIX}",
            rewinding.clips
        ));
        // Steps of the logged frames: each runs one mask (`Recorder::run`).
        let mut steps: Vec<(u32, u16)> = Vec::new();
        let mut open = false;
        for input in &main.inputs()[branch as usize..death as usize] {
            match steps.last_mut() {
                Some((frames, _)) if open => *frames += 1,
                _ => steps.push((1, input.buttons)),
            }
            open = !input.step_end;
        }
        let info = self.recording_info();
        let identity = self.identity.clone();
        let cannot =
            |error: gth_record::Error| format!("cannot record the clip {}: {error}", dir.display());
        // A failed create made nothing to remove (and `dir` may be someone else's).
        let mut clip =
            Recorder::create_identified(&dir, &mut self.core, &self.game, identity, info)
                .map_err(cannot)?;
        let made = (|| {
            clip.set_branch(BranchMeta {
                parent: parent.clone(),
                frame: branch,
                cause,
            });
            for &(frames, buttons) in &steps {
                clip.run(&mut self.core, frames, buttons)?;
            }
            clip.finish(&mut self.core)
        })();
        made.map_err(|error| {
            let _ = std::fs::remove_dir_all(&dir);
            cannot(error)
        })
    }

    fn recording_info(&self) -> RecordingInfo {
        RecordingInfo {
            game_id: self.game_id.clone(),
            recorder: self.settings.recorder,
            player: self.settings.player.clone(),
            license: self.settings.license.clone(),
            harness: gth_build_info::build_info_owned(),
            core_lock: self.settings.core_lock.clone(),
            checks_every: self.settings.checks_every,
        }
    }

    pub fn toggle_pause(&mut self) -> Event {
        self.paused = !self.paused;
        Event::Paused(self.paused)
    }

    /// The practice slot's file.
    pub fn state_path(&self) -> PathBuf {
        self.settings.dir.join(format!("{}.state", self.game_id))
    }

    /// Saves the state into the slot and its file (so it outlives the session and
    /// `gth-play --measure-latency` can use it). A recording goes on.
    pub fn save_state(&mut self) -> Result<Event> {
        let state = self.core.serialize().map_err(|e| e.to_string())?;
        let path = self.state_path();
        std::fs::create_dir_all(&self.settings.dir)
            .and_then(|()| std::fs::write(&path, &state))
            .map_err(|error| format!("cannot write {}: {error}", path.display()))?;
        self.slot = Some(state);
        Ok(Event::StateSaved(path))
    }

    /// Loads the slot, or the slot's file from an earlier session. A recording can't hold a
    /// state load, so a running one is finished first (its events come first).
    pub fn load_state(&mut self) -> Result<Vec<Event>> {
        let state = match &self.slot {
            Some(state) => state.clone(),
            None => {
                let path = self.state_path();
                std::fs::read(&path)
                    .map_err(|error| format!("no state saved yet ({}: {error})", path.display()))?
            }
        };
        let mut events = Vec::new();
        if self.recorder.is_some() {
            events.push(self.toggle_recording()?);
        }
        self.core.unserialize(&state).map_err(|e| e.to_string())?;
        self.slot = Some(state);
        events.push(Event::StateLoaded);
        Ok(events)
    }

    /// Puts the game where an evaluation episode starts, as `RetroEnv.reset` does before its
    /// first observation: the state right after loading (`Core::reset`), then the game's
    /// reset script, or `reset_state` ([`game::reset_state`](crate::game::reset_state)) for a
    /// savestate reset. Then starts a recording there and pauses, so the player unpauses
    /// when ready: a reference credit's start (docs/human-play.md, "Reference credits").
    /// Fails if a recording is running, or `reset_state` doesn't fit the game's reset.
    pub fn record_from_reset(&mut self, reset_state: Option<&[u8]>) -> Result<Vec<Event>> {
        if self.recorder.is_some() {
            return Err("a recording is running: finish it before recording from the reset".into());
        }
        self.core.reset();
        match (self.game.reset_inputs(), reset_state) {
            (Some(script), None) => self.core.run_inputs(&script),
            (None, Some(state)) => self
                .core
                .unserialize(state)
                .map_err(|error| format!("cannot load the reset state: {error}"))?,
            (Some(_), Some(_)) => return Err("the game resets by script, not a state".into()),
            (None, None) => return Err("the game resets from a state, and none was given".into()),
        }
        let started = self.toggle_recording()?;
        self.paused = true;
        Ok(vec![started, Event::Paused(true)])
    }

    /// Whether the game's end can be seen: its `episode.terminate` reads some variable. When
    /// it doesn't (`"0"`, a game whose RAM isn't mapped yet), a run never ends by itself, and
    /// the player has to be given a way to end it.
    pub fn sees_game_over(&self) -> bool {
        !self.game.episode.terminate.variables().is_empty()
    }

    /// Records one run: as [`record_from_reset`](Self::record_from_reset), and the recording
    /// finishes by itself `after` frames after the game is over, pausing the session (see
    /// [`run_frame`](Self::run_frame)). The game is over on the first frame where its
    /// `episode.terminate` holds after it has not held since the run's start.
    ///
    /// A game whose `episode.terminate` is a stub (`"0"`) never ends its run: see
    /// [`sees_game_over`](Self::sees_game_over).
    ///
    /// Fails with nothing started if the session rewinds, which would make a run two
    /// timelines, or if the core can't read what `episode.terminate` needs.
    pub fn record_run(&mut self, reset_state: Option<&[u8]>, after: u64) -> Result<Vec<Event>> {
        if self.settings.rewind_frames > 0 {
            return Err("a run is recorded without rewinds".into());
        }
        for name in self.game.episode.terminate.variables() {
            (self.core.check_ram_value(name, &self.game.ram))
                .map_err(|error| format!("cannot tell when a run is over: {error}"))?;
        }
        let events = self.record_from_reset(reset_state)?;
        self.run_end = Some(RunEnd {
            armed: false,
            after,
            left: None,
        });
        Ok(events)
    }

    /// Recordings started from now on, and the practice slot's file, go to `dir`.
    pub fn set_recordings_dir(&mut self, dir: PathBuf) {
        self.settings.dir = dir;
    }

    /// Records a try at a practice spot: finishes a running recording (the try before),
    /// loads `state`, the spot's savestate, and starts a recording there labelled with
    /// `spot`, its name in the player's list (`[practice]`, docs/recording-format.md), so it
    /// is never taken for a run from the game's reset. Doesn't pause: a player who asks for
    /// another try wants to play. The practice slot is left alone.
    ///
    /// Fails if the session rewinds (a clip wouldn't say it is practice), or if the core
    /// refuses the state: play then goes on where it was, not recorded. If the try before was
    /// finished by then, its event waits in [`take_events`](Self::take_events).
    pub fn record_practice(&mut self, state: &[u8], spot: &str) -> Result<Vec<Event>> {
        if self.settings.rewind_frames > 0 {
            return Err("practice is recorded without rewinds".into());
        }
        if spot.is_empty() {
            return Err("a practice spot needs a name".into());
        }
        let finished = match self.recorder {
            Some(_) => Some(self.toggle_recording()?),
            None => None,
        };
        match self.start_practice(state, spot) {
            Ok(started) => Ok(finished.into_iter().chain(started).collect()),
            Err(error) => {
                self.events.extend(finished);
                Err(error)
            }
        }
    }

    /// The part of [`record_practice`](Self::record_practice) after the try before.
    fn start_practice(&mut self, state: &[u8], spot: &str) -> Result<[Event; 2]> {
        self.core.unserialize(state).map_err(|e| e.to_string())?;
        let started = self.toggle_recording()?;
        let recorder = self.recorder.as_mut().expect("just started");
        let practice = PracticeMeta {
            spot: spot.to_owned(),
            state_sha1: gth_config::sha1_hex(state),
        };
        recorder.set_practice(practice).map_err(|e| e.to_string())?;
        self.paused = false;
        Ok([Event::StateLoaded, started])
    }

    /// Starts a recording from the current state (written into it), or finishes the
    /// running one.
    pub fn toggle_recording(&mut self) -> Result<Event> {
        if let Some(recorder) = self.recorder.take() {
            self.rewind = None;
            self.run_end = None;
            let dir = recorder
                .finish(&mut self.core)
                .map_err(|error| format!("cannot finish the recording: {error}"))?;
            return Ok(Event::RecordingFinished(dir));
        }
        let name = recording_name(&self.game_id, unix_now(), next_number());
        let dir = self.settings.dir.join(name);
        let info = self.recording_info();
        let cannot = |error: gth_record::Error| format!("cannot start a recording: {error}");
        if let (None, Some(content)) = (&self.identity, &self.content) {
            let identity = gth_record::content_meta(&self.game, content).map_err(cannot)?;
            self.identity = Some(identity);
        }
        let identity = self.identity.clone();
        let recorder =
            Recorder::create_identified(&dir, &mut self.core, &self.game, identity, info)
                .map_err(cannot)?;
        if self.settings.rewind_frames > 0 {
            // `create` reloaded the state it wrote, so this is the recording's start state.
            let state = self
                .core
                .serialize()
                .map_err(|error| format!("cannot snapshot the start for rewinds: {error}"))?;
            let watch = self.watch();
            self.rewind = Some(Rewinding {
                ring: VecDeque::from([(0, state)]),
                watch,
                clips: 0,
            });
        }
        self.recorder = Some(recorder);
        Ok(Event::RecordingStarted(dir))
    }

    /// Finishes a running recording, returning it. Call before dropping the session: a
    /// dropped recorder leaves its recording incomplete.
    pub fn close(&mut self) -> Result<Option<PathBuf>> {
        match self.recorder {
            Some(_) => match self.toggle_recording()? {
                Event::RecordingFinished(dir) => Ok(Some(dir)),
                _ => unreachable!("a running recording finishes"),
            },
            None => Ok(None),
        }
    }
}

/// The RAM variables a frame's death is read from, after a frame; `None` when not watched or
/// not decodable.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub struct Watch {
    pub lives: Option<i64>,
    pub playing: Option<i64>,
    pub game_over: Option<i64>,
    pub cleared: Option<i64>,
}

/// Whether the frame between `before` and `after` lost a life, so an automatic rewind is due
/// (docs/human-play.md, "Rewind"): `lives` went down by exactly one, or `game_over` went
/// from 0 to 1; and, for a game with a `playing` variable (`watches_playing`), `playing`
/// was 1 before the frame. An ending isn't a death (below).
///
/// `game_over` catches a game that ends with lives left, loses more than one at once, or
/// doesn't count the last life in `lives`: Atari Gravitar's `lives` goes 2 to 0 when the
/// fuel runs out, and Gunhed's (the spare ships) stays 0 when the last ship is lost. The ALE
/// games' is written by ALE, and Gunhed's is its mode byte with `equals = 64`, so neither
/// reads 1 from power-on RAM.
///
/// Some games play their ending with `playing` 1, and it may look like a death: Batsugun's
/// staff roll and Battle Garegga's ranking end with `lives` put to 0, which on the last ship is
/// a drop of one, and Final Soldier shows GAME OVER after its staff roll. Play rewound there
/// can't get past it: the same change comes again. But `cleared` alone doesn't mean an ending:
/// DonPachi, Same! Same! Same! and MUSHA go on with it at 1, and ships are lost. What tells
/// them apart is that a last ship lost takes `lives` to 0 and turns `game_over` 1 on the same
/// frame, and an ending does one of the two. So these aren't deaths, in a game with a
/// `game_over`:
///
/// - `lives` down to 0 without `game_over`, when `cleared` was 1 before the frame or `playing`
///   is 0 after it (DoDonPachi III's `cleared` is over before its ending is);
/// - `game_over` without a drop of `lives`, when `cleared` was 1.
///
/// So where `lives` counts the spare ships, `cleared` must be over before play goes on, or the
/// loss of the last spare reads as an ending (Tatsujin's is over at the next launch).
///
/// `playing` and the drop of exactly one keep the rule to play. A core's RAM at power-on holds what the game
/// hasn't written yet (fceumm fills it with 0xFF, FBNeo's Psikyo games hold other values),
/// and the game then clears it: Zanac's `lives` goes 255 to 0 five frames after power-on,
/// Gunbird's 202 to 0, which no death does. `playing` is read before the frame because a
/// game may stop play on the frame of its last death, and it must be exactly 1, because the
/// same power-on RAM may hold a nonzero `playing` (fceumm's is 0xFF; Zanac's `playing`
/// reads 0 there only through its `equals`). A game without `playing` counts every drop of
/// one, including any in its title or attract demo.
pub fn lost_a_life(before: Watch, after: Watch, watches_playing: bool) -> bool {
    let one_down = matches!(
        (before.lives, after.lives),
        (Some(was), Some(now)) if now.checked_add(1) == Some(was)
    );
    let game_ended = before.game_over == Some(0) && after.game_over == Some(1);
    let cleared = before.cleared == Some(1);
    let ending = if one_down {
        let all_gone = after.lives == Some(0) && after.game_over == Some(0);
        all_gone && (cleared || after.playing == Some(0))
    } else {
        cleared
    };
    (one_down || game_ended) && !ending && (!watches_playing || before.playing == Some(1))
}

fn file_name(path: &Path) -> String {
    path.file_name()
        .map_or_else(String::new, |name| name.to_string_lossy().into_owned())
}

/// Recordings numbered in this process. Process-wide, not per [`Session`]: the Android app
/// closes a game and opens it again in the same process, and a new session counting from 0
/// in the same second would name its first recording as the last session did.
static STARTED: AtomicU32 = AtomicU32::new(0);

/// The number of the next recording this process names (a name taken by a failed start is
/// skipped, never reused).
fn next_number() -> u32 {
    STARTED.fetch_add(1, Ordering::Relaxed)
}

fn unix_now() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map_or(0, |d| d.as_secs())
}

/// `<game_id>-<YYYYmmddTHHMMSSZ>-<pid>-<nnnn>.gthrec`, as `RetroEnv` names its recordings.
pub fn recording_name(game_id: &str, unix_seconds: u64, number: u32) -> String {
    format!(
        "{game_id}-{}-{}-{number:04}{RECORDING_SUFFIX}",
        utc_stamp(unix_seconds),
        std::process::id()
    )
}

/// `YYYYmmddTHHMMSSZ` for a time in seconds since the Unix epoch.
pub fn utc_stamp(unix_seconds: u64) -> String {
    let (days, seconds) = (unix_seconds / 86_400, unix_seconds % 86_400);
    // Howard Hinnant's days_from_civil, inverted (civil_from_days), for days >= 0.
    let z = days as i64 + 719_468;
    let era = z / 146_097;
    let doe = z - era * 146_097;
    let yoe = (doe - doe / 1460 + doe / 36_524 - doe / 146_096) / 365;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let day = doy - (153 * mp + 2) / 5 + 1;
    let month = if mp < 10 { mp + 3 } else { mp - 9 };
    let year = yoe + era * 400 + i64::from(month <= 2);
    format!(
        "{year:04}{month:02}{day:02}T{:02}{:02}{:02}Z",
        seconds / 3600,
        seconds / 60 % 60,
        seconds % 60
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    fn watch(lives: i64, playing: Option<i64>) -> Watch {
        Watch {
            lives: Some(lives),
            playing,
            game_over: None,
            cleared: None,
        }
    }

    fn ale(lives: i64, game_over: i64) -> Watch {
        Watch {
            lives: Some(lives),
            playing: None,
            game_over: Some(game_over),
            cleared: None,
        }
    }

    #[test]
    fn game_over_going_to_one_is_a_lost_life() {
        // Atari Gravitar out of fuel: 2 lives to 0 as the game ends.
        assert!(lost_a_life(ale(2, 0), ale(0, 1), false));
        // A drop of one with the game going on, and the last life with the game ending,
        // are one death each.
        assert!(lost_a_life(ale(3, 0), ale(2, 0), false));
        assert!(lost_a_life(ale(1, 0), ale(0, 1), false));
        // Over already, or not over: no death.
        assert!(!lost_a_life(ale(0, 1), ale(0, 1), false));
        assert!(!lost_a_life(ale(3, 0), ale(3, 0), false));
        // Only 0 to 1 counts: an unread or other value is not ALE's flag.
        assert!(!lost_a_life(ale(2, 2), ale(0, 1), false));
        assert!(!lost_a_life(watch(2, None), ale(0, 1), false));
    }

    #[test]
    fn a_life_is_lost_when_lives_go_down_by_one() {
        assert!(lost_a_life(watch(3, None), watch(2, None), false));
        assert!(lost_a_life(watch(1, None), watch(0, None), false));
        assert!(!lost_a_life(watch(2, None), watch(2, None), false));
        assert!(
            !lost_a_life(watch(2, None), watch(3, None), false),
            "a life gained"
        );
        // Power-on RAM the game clears: Zanac's 0xFF, Gunbird's 202.
        assert!(!lost_a_life(watch(255, None), watch(0, None), false));
        assert!(!lost_a_life(watch(202, None), watch(0, None), false));
        assert!(!lost_a_life(watch(3, None), watch(1, None), false));
        let unread = Watch::default();
        assert!(!lost_a_life(unread, watch(2, None), false));
        assert!(!lost_a_life(watch(3, None), unread, false));
    }

    #[test]
    fn with_playing_a_life_is_lost_only_in_play() {
        // fceumm's power-on RAM: `lives` and `playing` 0xFF, then cleared on frame 5.
        assert!(!lost_a_life(watch(255, Some(255)), watch(0, Some(0)), true));
        assert!(!lost_a_life(watch(1, Some(255)), watch(0, Some(255)), true));
        // A drop outside play (a banner, a demo), or with `playing` unreadable.
        assert!(!lost_a_life(watch(3, Some(0)), watch(2, Some(0)), true));
        assert!(!lost_a_life(watch(3, None), watch(2, Some(1)), true));
        // Deaths: play goes on, or (the last one) stops on the same frame.
        assert!(lost_a_life(watch(3, Some(1)), watch(2, Some(1)), true));
        assert!(lost_a_life(watch(1, Some(1)), watch(0, Some(0)), true));
        // `playing` decides only for a game that has it.
        assert!(lost_a_life(watch(3, Some(0)), watch(2, Some(0)), false));
    }

    #[test]
    fn an_ending_loses_no_life() {
        let at = |lives, playing, game_over, cleared| Watch {
            game_over: Some(game_over),
            cleared: Some(cleared),
            ..watch(lives, Some(playing))
        };
        let lost = |before, after| lost_a_life(before, after, true);
        // `lives` put to 0 on the last ship: Batsugun, still playing; Battle Garegga; and
        // DoDonPachi III, whose `cleared` is over by then.
        assert!(!lost(at(1, 1, 0, 1), at(0, 1, 0, 1)));
        assert!(!lost(at(1, 1, 0, 1), at(0, 0, 0, 0)));
        assert!(!lost(at(1, 1, 0, 0), at(0, 0, 0, 0)));
        // Final Soldier's GAME OVER after the staff roll, with ships left or on the last
        // (its `lives` counts the spares).
        assert!(!lost(at(6, 1, 0, 1), at(6, 1, 1, 0)));
        assert!(!lost(at(0, 1, 0, 1), at(0, 1, 1, 0)));
        // Play that goes on with `cleared` 1: DonPachi's second loop, Same! Same! Same!'s.
        assert!(lost(at(3, 1, 0, 1), at(2, 1, 0, 1)));
        assert!(lost(at(1, 1, 0, 1), at(0, 1, 1, 0)));
        assert!(lost(at(1, 1, 0, 1), at(0, 1, 1, 1)));
        // Before the clear: the last ship, the last spare, and the last ship after it.
        assert!(lost(at(1, 1, 0, 0), at(0, 1, 1, 0)));
        assert!(lost(at(1, 1, 0, 0), at(0, 1, 0, 0)));
        assert!(lost(at(0, 1, 0, 0), at(0, 1, 1, 0)));
        // Only 1 is a clear: power-on RAM may hold anything.
        assert!(lost(at(1, 1, 0, 255), at(0, 1, 0, 255)));
    }

    #[test]
    fn utc_stamps() {
        assert_eq!(utc_stamp(0), "19700101T000000Z");
        assert_eq!(utc_stamp(951_782_400), "20000229T000000Z");
        assert_eq!(utc_stamp(1_795_689_296), "20261126T103456Z");
        assert_eq!(utc_stamp(4_107_542_399), "21000228T235959Z");
    }

    #[test]
    fn recording_names_follow_retroenv() {
        let name = recording_name("gunhed", 0, 7);
        assert_eq!(
            name,
            format!("gunhed-19700101T000000Z-{}-0007.gthrec", std::process::id())
        );
    }
}
