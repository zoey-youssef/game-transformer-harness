//! The game thread (docs/android.md, "Runtime" and "Threading"): one thread owns the core,
//! the session, the display target and the audio device, and everything else talks to it
//! through [`Runtime`]: commands in (a channel), input in (an atomic mask), events out (a
//! queue). No JNI here, so host tests drive it with the test core
//! (`tests/testcore.rs`).
//!
//! Recording follows plan decision D5: play is always recorded. A recording starts when
//! play starts or resumes, and finishes on pause (the pause menu, the app going to the
//! background, `close`) and every [`SPLIT_SECONDS`](crate::config::SPLIT_SECONDS), where
//! the next one starts at once from the current state. A rewind and the player's own pause
//! (a tap, the pause hotkey) keep the recording open instead ([`State::Held`]), so a
//! credit stays one recording across its deaths, as on the desktop (docs/human-play.md,
//! "Rewind"), and the pause menu can still rewind.

use std::any::Any;
use std::panic::{AssertUnwindSafe, catch_unwind};
use std::path::{Path, PathBuf};
use std::sync::Arc;
use std::sync::mpsc::{Receiver, Sender, TryRecvError, channel};
use std::thread::JoinHandle;
use std::time::{Duration, Instant};

use gth_config::{CoreLock, GameConfig};
use gth_core::Core;
use gth_play::game;
use gth_play::session::{RecordSettings, RewindMode, Session};
use gth_record::RecorderKind;

use crate::audio::AudioOut;
use crate::bindings::Hotkey;
use crate::config::{CHECKS_EVERY, OpenConfig, SPLIT_SECONDS};
use crate::display::{Display, Target};
use crate::events::{Event, Events};
use crate::input::Input;
use crate::resume::Resume;

/// What the game thread is asked to do. Each is handled between two frames.
enum Command {
    Surface(Option<Box<dyn Target>>),
    Pause,
    Hold,
    Resume,
    /// The pause hotkey: pause when running, resume otherwise.
    TogglePause,
    Rewind,
    Close,
}

/// A command and, for callers that wait, a sender dropped once it is handled.
type Message = (Command, Option<Sender<()>>);

/// Where play is.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum State {
    /// No frames run and no recording is open. The state at open: the app calls
    /// `Native.resume` once the Play screen is ready.
    Paused,
    /// Frames run at the core's rate and are recorded.
    Running,
    /// Paused by a rewind: the recording stays open and `resume` goes on in it.
    Held,
}

/// An open game. One per process (one core per process, docs/architecture.md):
/// `jni.rs` keeps the only one.
pub struct Runtime {
    commands: Sender<Message>,
    input: Arc<Input>,
    events: Arc<Events>,
    bindings_dir: PathBuf,
    thread: Option<JoinHandle<()>>,
}

impl Runtime {
    /// `Native.open`: finds the game's ROM by hash and loads its core (slow: call it off
    /// the UI thread), loads the resume state if there is one, and starts the game thread,
    /// paused.
    pub fn open(config: OpenConfig) -> Result<Runtime, String> {
        let loaded = game::load(&config.game_id, &config.game_paths())?;
        let core_lock = game::pinned_core(&config.lock, &loaded.game, &loaded.core_path)?;
        let split_frames = (f64::from(SPLIT_SECONDS) * loaded.core.av_info().fps).round() as u64;
        Runtime::start(
            config,
            loaded.core,
            loaded.game,
            Some(loaded.content),
            core_lock,
            split_frames,
        )
    }

    /// [`open`](Self::open) after the game is loaded: `core` has loaded `game` from
    /// `content`, `core_lock` is what recordings keep as `[core.lock]`, and a recording is
    /// split every `split_frames` frames (at least 1). Tests call this with the test core.
    pub fn start(
        config: OpenConfig,
        mut core: Core,
        game: GameConfig,
        content: Option<PathBuf>,
        core_lock: Option<CoreLock>,
        split_frames: u64,
    ) -> Result<Runtime, String> {
        let input = Arc::new(Input::default());
        let events = Arc::new(Events::default());
        let resume = Resume::new(&config.states_dir, &config.game_id);
        // Before any recording exists: a recording can't hold a state load.
        if let Err(reason) = resume.load(&mut core) {
            events.push(Event::ResumeDiscarded { reason });
        }
        let av = core.av_info();
        if !av.fps.is_finite() || av.fps <= 0.0 {
            return Err(format!(
                "{}: the core's frame rate is {}",
                config.game_id, av.fps
            ));
        }
        core.set_audio_capture(true);
        let settings = RecordSettings {
            dir: config.recordings_dir.clone(),
            recorder: RecorderKind::Human,
            player: config.player.clone(),
            license: config.license.clone(),
            checks_every: CHECKS_EVERY,
            core_lock,
            rewind_frames: config.rewind_frames(av.fps),
        };
        let display = Display::new(&game);
        let session = Session::new(core, game, &config.game_id, content, settings);
        if let RewindMode::ManualOnly(why) = session.rewind_mode() {
            // The player would otherwise wait for a rewind on a death that never comes.
            events.push(Event::Warning {
                message: format!(
                    "no automatic rewind on a lost life ({why}): rewind with R3 or the \
                     pause menu"
                ),
            });
        }
        let game_loop = Game {
            session,
            display,
            audio: None,
            sample_rate: av.sample_rate,
            resume,
            input: input.clone(),
            events: events.clone(),
            state: State::Paused,
            period: Duration::from_secs_f64(1.0 / av.fps),
            next_frame: Instant::now(),
            split_frames: split_frames.max(1),
            since_split: 0,
            frames: 0,
            late_frames: 0,
            lost_underruns: 0,
            sound_lost: false,
            samples: Vec::new(),
        };
        let (commands, receiver) = channel();
        let thread = std::thread::Builder::new()
            .name("gth-game".to_owned())
            .spawn(move || game_loop.run(&receiver))
            .map_err(|error| format!("cannot start the game thread: {error}"))?;
        Ok(Runtime {
            commands,
            input,
            events,
            bindings_dir: config.bindings_dir,
            thread: Some(thread),
        })
    }

    /// The controllers' state, updated straight from the UI thread.
    pub fn input(&self) -> &Input {
        &self.input
    }

    pub fn events(&self) -> &Events {
        &self.events
    }

    /// Where `Native.controllerAdded` finds bindings files.
    pub fn bindings_dir(&self) -> &Path {
        &self.bindings_dir
    }

    /// `Native.setSurface`. Returns at once; the next frame is shown on it (the current
    /// one right away while paused).
    pub fn set_surface(&self, target: Box<dyn Target>) {
        self.send(Command::Surface(Some(target)));
    }

    /// `Native.clearSurface`. Returns once the game thread has dropped the window, as
    /// `SurfaceHolder.Callback.surfaceDestroyed` requires.
    pub fn clear_surface(&self) {
        self.send_and_wait(Command::Surface(None));
    }

    /// `Native.pause`. Returns once the recording is finished and the resume state is on
    /// disk, so `Activity.onPause` can return knowing nothing is lost if the process dies.
    pub fn pause(&self) {
        self.input.release_all();
        self.send_and_wait(Command::Pause);
    }

    /// `Native.hold`: the player's pause (a tap on the screen). Stops play but keeps the
    /// recording open ([`State::Held`]), so the pause menu can rewind; `resume` goes on in
    /// it and `pause` finishes it. Returns at once.
    pub fn hold(&self) {
        self.input.release_all();
        self.send(Command::Hold);
    }

    /// `Native.resume`.
    pub fn resume(&self) {
        self.send(Command::Resume);
    }

    /// `Native.rewind` (the pause menu's button).
    pub fn rewind(&self) {
        self.send(Command::Rewind);
    }

    /// A hotkey from a controller (`Native.key`).
    pub fn hotkey(&self, hotkey: Hotkey) {
        self.send(match hotkey {
            Hotkey::Pause => Command::TogglePause,
            Hotkey::Rewind => Command::Rewind,
        });
    }

    /// `Native.close`: pauses (finishing the recording, saving the resume state), stops
    /// the thread and unloads the core. Events pushed on the way stay in
    /// [`events`](Self::events) until this `Runtime` is dropped.
    pub fn close(&mut self) {
        if let Some(thread) = self.thread.take() {
            self.send(Command::Close);
            // The thread catches its own panics and reports them as `Fatal`.
            let _ = thread.join();
        }
    }

    fn send(&self, command: Command) {
        // A send fails only when the thread is gone: nothing is left to command.
        let _ = self.commands.send((command, None));
    }

    fn send_and_wait(&self, command: Command) {
        let (done, wait) = channel();
        if self.commands.send((command, Some(done))).is_ok() {
            // Returns when the thread drops `done`: after handling it, or by dying.
            let _ = wait.recv();
        }
    }
}

impl Drop for Runtime {
    fn drop(&mut self) {
        self.close();
    }
}

/// The game thread's state. Everything here is touched by that thread only.
struct Game {
    session: Session,
    display: Display,
    /// Opened on the thread (the device's stream can't move between threads).
    audio: Option<AudioOut>,
    sample_rate: f64,
    resume: Resume,
    input: Arc<Input>,
    events: Arc<Events>,
    state: State,
    /// One frame's time at the core's rate.
    period: Duration,
    next_frame: Instant,
    split_frames: u64,
    /// Frames since the running recording started.
    since_split: u64,
    frames: u64,
    late_frames: u64,
    /// Underruns of audio devices lost since open (a reopened device counts from 0).
    lost_underruns: u64,
    /// The device went away and no other could be opened: `resume` tries once more.
    sound_lost: bool,
    /// One frame's audio, reused.
    samples: Vec<i16>,
}

impl Game {
    /// The thread's body. A panic in the display, audio or session code must not just end
    /// the thread: the picture would freeze with nothing said. It is reported as
    /// [`Event::Fatal`], and what play there was is still made durable if the session
    /// allows it. (A panic inside one of gth-core's `extern "C"` libretro callbacks can't
    /// unwind to here: it aborts the process.)
    fn run(mut self, commands: &Receiver<Message>) {
        // `AssertUnwindSafe`: after a panic nothing here is used again except by the
        // last `pause` below, which is itself guarded.
        if let Err(payload) = catch_unwind(AssertUnwindSafe(|| self.play(commands))) {
            self.events.push(Event::Fatal {
                message: format!("the game stopped: {}", panic_text(payload.as_ref())),
            });
        }
        let last = catch_unwind(AssertUnwindSafe(|| {
            // Whatever panicked may be the target: don't show on it again.
            self.display.set_target(None);
            self.pause();
        }));
        if last.is_err() {
            self.warn("the last recording may be incomplete".to_owned());
        }
    }

    /// Runs until `Close` or until every [`Runtime`] sender is gone.
    fn play(&mut self, commands: &Receiver<Message>) {
        // A core with no sound (ALE) reports no rate: silent, not a warning.
        if self.sample_rate > 0.0
            && let Err(error) = self.open_audio()
        {
            self.warn(format!("no sound: {error}"));
        }
        loop {
            // Running: take what is waiting, then run a frame. Otherwise sleep on the
            // channel: a paused game uses no CPU.
            let message = if self.state == State::Running {
                match commands.try_recv() {
                    Ok(message) => Some(message),
                    Err(TryRecvError::Empty) => None,
                    Err(TryRecvError::Disconnected) => break,
                }
            } else {
                match commands.recv() {
                    Ok(message) => Some(message),
                    Err(_) => break,
                }
            };
            match message {
                Some((Command::Close, _done)) => break,
                Some((command, _done)) => self.handle(command),
                None => {
                    self.frame();
                    self.pace();
                }
            }
        }
    }

    fn handle(&mut self, command: Command) {
        match command {
            Command::Surface(target) => {
                let shows = target.is_some();
                self.display.set_target(target);
                if shows {
                    self.show();
                }
            }
            Command::Pause => self.pause(),
            Command::Hold if self.state == State::Running => self.hold(),
            Command::Hold => {}
            Command::Resume => self.resume(),
            Command::TogglePause if self.state == State::Running => self.hold(),
            Command::TogglePause => self.resume(),
            Command::Rewind => self.rewind(),
            Command::Close => unreachable!("handled by the loop"),
        }
    }

    /// One frame: input, emulation (recorded), the session's own events, sound, picture,
    /// and the split.
    fn frame(&mut self) {
        match self.session.run_frame(self.input.mask()) {
            Ok(true) => {
                self.frames += 1;
                self.since_split += 1;
            }
            Ok(false) => {}
            Err(error) => {
                // The recording stopped and stays incomplete (a full disk): stop playing
                // rather than play on unrecorded.
                self.warn(error);
                self.pause();
                return;
            }
        }
        for event in self.session.take_events() {
            self.events.push(event.into());
        }
        if self.session.is_paused() {
            // A death rewound the recording, and the session paused itself.
            self.hold();
            self.show();
            return;
        }
        self.session.core_mut().take_audio(&mut self.samples);
        if self.audio.as_ref().is_some_and(AudioOut::lost) {
            self.reopen_audio();
        }
        if let Some(audio) = &mut self.audio {
            audio.push(&self.samples);
        }
        self.samples.clear();
        self.show();
        if self.since_split >= self.split_frames {
            self.split();
        }
    }

    /// Sleeps until the next frame is due. More than a frame behind (the thread was
    /// descheduled, the phone throttled), it skips ahead instead of running frames in a
    /// burst, and counts a late frame, as the desktop does (docs/human-play.md, "Display").
    // TODO(B2b): measure on the phone before changing anything (E1 reports late frames
    // over 20 minutes per core). If `sleep`'s wake-up jitter shows as judder, sleep to
    // about 1 ms before the deadline and spin the rest, or pace from Choreographer's vsync
    // when the display's rate is a multiple of the core's. The contract to keep: the core
    // runs at its own rate, and no frame is dropped or doubled for the display.
    fn pace(&mut self) {
        self.next_frame += self.period;
        let now = Instant::now();
        if now > self.next_frame + self.period {
            self.late_frames += 1;
            self.next_frame = now;
        } else if let Some(wait) = self.next_frame.checked_duration_since(now) {
            std::thread::sleep(wait);
        }
    }

    fn show(&mut self) {
        for event in self.display.show(self.session.core()) {
            self.events.push(event);
        }
    }

    /// Starts play: from [`State::Paused`] a new recording starts at the current state;
    /// from [`State::Held`] the open recording goes on.
    fn resume(&mut self) {
        match self.state {
            State::Running => return,
            State::Held => {}
            State::Paused => match self.session.toggle_recording() {
                Ok(event) => {
                    self.events.push(event.into());
                    self.since_split = 0;
                }
                Err(error) => {
                    // Never play unrecorded: stay paused and say why.
                    self.warn(error);
                    return;
                }
            },
        }
        if self.sound_lost {
            self.reopen_audio();
        }
        if self.session.is_paused() {
            self.session.toggle_pause();
        }
        self.state = State::Running;
        self.next_frame = Instant::now();
        self.events.push(Event::Paused { paused: false });
    }

    /// Stops play and makes everything durable: the recording is finished and the resume
    /// state saved before this returns. Does nothing when already paused.
    fn pause(&mut self) {
        if self.state == State::Paused {
            return;
        }
        match self.session.close() {
            Ok(Some(dir)) => self.events.push(Event::RecordingFinished { dir }),
            Ok(None) => {}
            Err(error) => self.warn(error),
        }
        if self.session.is_paused() {
            self.session.toggle_pause();
        }
        if let Err(error) = self.resume.save(self.session.core_mut()) {
            self.warn(error);
        }
        self.quiet();
        self.state = State::Paused;
        self.events.push(Event::Paused { paused: true });
        self.push_stats();
    }

    /// E1's numbers since open, sent with every pause and hold.
    fn push_stats(&mut self) {
        self.events.push(Event::Stats {
            frames: self.frames,
            late_frames: self.late_frames,
            audio_underruns: self.lost_underruns
                + self.audio.as_ref().map_or(0, AudioOut::underruns),
        });
    }

    /// The rewind hotkey or button. The session rewinds, keeps the clip and pauses itself.
    /// When it can't, a warning says why: the button never does nothing silently.
    fn rewind(&mut self) {
        if self.session.rewind_mode() == RewindMode::Off {
            self.warn("rewind is off for this game: choose a rewind length in Settings".into());
            return;
        }
        if self.state == State::Paused {
            self.warn(
                "nothing to rewind: play was stopped and its recording finished. Resume, \
                 then rewind"
                    .into(),
            );
            return;
        }
        match self.session.rewind() {
            Ok(event) => {
                self.events.push(event.into());
                self.hold();
                self.show();
            }
            Err(error) => self.warn(error),
        }
    }

    /// Stops play, keeping the recording open: after a rewind, and the player's pause.
    fn hold(&mut self) {
        self.state = State::Held;
        self.quiet();
        self.events.push(Event::Paused { paused: true });
        self.push_stats();
    }

    /// Finishes the running recording and starts the next from the current state, between
    /// two frames, so the two hold consecutive frames and nothing is lost between them.
    ///
    /// The new recording's rewind ring starts empty (gth-play keeps one per recording), so
    /// for `rewind_seconds` after a split a rewind reaches back only to the split. Decided
    /// so (docs/android.md, "Runtime"): carrying the ring would rewind into a finished,
    /// maybe uploaded recording; `tests/testcore.rs` pins it.
    fn split(&mut self) {
        for _ in 0..2 {
            match self.session.toggle_recording() {
                Ok(event) => self.events.push(event.into()),
                Err(error) => {
                    self.warn(error);
                    self.pause();
                    return;
                }
            }
        }
        self.since_split = 0;
    }

    /// Opens the default output device; `Err` says why there is none (play goes on
    /// silently).
    fn open_audio(&mut self) -> Result<(), String> {
        self.audio = Some(AudioOut::open(self.sample_rate)?);
        Ok(())
    }

    /// The device went away (headphones unplugged: AAudio disconnects the stream): open
    /// the new default route, so sound goes on there instead of stopping until the next
    /// open, and say how it went in one warning. One attempt per loss; when it fails (the
    /// route may still be switching) the game goes on silently and the next `resume`
    /// tries once more, so a pause and resume brings sound back without a retry loop.
    fn reopen_audio(&mut self) {
        if let Some(lost) = self.audio.take() {
            self.lost_underruns += lost.underruns();
        }
        let outcome = match self.open_audio() {
            Ok(()) => "sound moves to the new one".to_owned(),
            Err(error) => format!("no sound until the next resume ({error})"),
        };
        self.sound_lost = self.audio.is_none();
        self.warn(format!("the sound device changed: {outcome}"));
    }

    fn quiet(&mut self) {
        if let Some(audio) = &mut self.audio {
            audio.set_playing(false);
        }
    }

    fn warn(&self, message: String) {
        self.events.push(Event::Warning { message });
    }
}

/// What a panic said, for [`Event::Fatal`].
fn panic_text(payload: &(dyn Any + Send)) -> &str {
    payload
        .downcast_ref::<&str>()
        .copied()
        .or_else(|| payload.downcast_ref::<String>().map(String::as_str))
        .unwrap_or("an internal error")
}
