//! The player itself (docs/tv.md, "The app"): which menu is open, the game being played and
//! its recordings. [`App::tick`] takes the time and the buttons held and moves everything one
//! step; the program calls it and shows what [`App::view`] and [`App::picture`] say.

use std::num::NonZeroU32;
use std::path::PathBuf;
use std::sync::mpsc::{Receiver, channel};
use std::time::Duration;

use gth_config::RetroButton;
use gth_play::display::Screen;
use gth_play::game;
use gth_play::input::clean_opposites;
use gth_play::session::{Event, RecordSettings, Session};
use gth_record::RecorderKind;

use crate::buttons::{ButtonSetup, Layouts, Pad, Progress};
use crate::controls::{GameButtons, MenuControls, Play, PlayControls, Press};
use crate::games::{self, Game};
use crate::mac::Pairing;
use crate::picture::{Size, Turn};
use crate::practice::{self, Spot};
use crate::runs::{self, Run, WARM_UP_RUNS, standing};
use crate::setup::{Kind, Mode, Remembered, Setup};
use crate::uploads::Uploads;
use crate::view::{Item, Menu, View};

/// Frames between a recording's checks, as in every recording of the training set so far.
const CHECKS_EVERY: u32 = 60;

/// How long a run records past its game over.
const AFTER_GAME_OVER_SECONDS: f64 = 3.0;

/// How often the menus look for jobs that take the computer's time.
const LOOK_FOR_JOBS: Duration = Duration::from_secs(5);

/// How long a new display mode has to be confirmed.
pub const TRY_MODE: Duration = Duration::from_secs(15);

/// Between a menu and play: time to get a thumb in place.
pub const COUNTDOWN: Duration = Duration::from_secs(1);

const CHOOSE: &str = "Shot: choose · Bomb: back · L and R: turn the screen";

/// What one [`App::tick`] did.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub struct Tick {
    /// A game frame ran: there are samples for [`App::take_audio`].
    pub ran: bool,
    /// There is a new picture of the game, or one again after a menu without it.
    pub picture: bool,
}

/// Where the player is.
#[derive(Debug)]
enum Place {
    /// The very first start: which way is up?
    FirstTurn,
    Games {
        selected: usize,
    },
    Settings {
        selected: usize,
    },
    /// The display modes to choose from.
    Modes {
        selected: usize,
    },
    /// A mode on trial. It goes back by itself: whoever sees nothing can't choose.
    TryMode {
        mode: Mode,
        until: Duration,
        left: u64,
        selected: usize,
    },
    /// Whether to update now.
    Update {
        selected: usize,
    },
    /// Asking which button does what, and where that was asked for.
    Buttons {
        setup: ButtonSetup,
        back: Box<Place>,
    },
    /// A game's page, before and after its runs.
    Game {
        selected: usize,
    },
    /// A game's spots to practise.
    Spots {
        selected: usize,
    },
    /// Loading the game and starting a run or a try takes a moment and stops everything. It
    /// starts on the tick after `shown`, once the screen says so.
    Starting {
        what: What,
        shown: bool,
    },
    /// The game stands still for a moment, then goes on.
    Countdown {
        until: Duration,
        controls: PlayControls,
    },
    Playing {
        controls: PlayControls,
    },
    Paused {
        selected: usize,
    },
    /// Something went wrong; any button goes on.
    Trouble {
        message: String,
    },
}

/// What is played and recorded.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum What {
    /// From where the agent starts, to its game over.
    Run,
    /// From the spot with this index, until the player has had enough.
    Try(usize),
}

/// A game chosen from the list, and what is loaded of it.
struct Chosen {
    index: usize,
    /// `None` until its first run.
    loaded: Option<Loaded>,
    runs: Vec<Run>,
    /// Frames a second, from the last run's recording: the core says so only once it's loaded.
    fps: Option<f64>,
    spots: Vec<Spot>,
    /// Tries recorded since the game was chosen.
    tries: u32,
    /// What became of the last run.
    last: Option<String>,
}

struct Loaded {
    session: Session,
    screen: Screen,
    /// The size of the picture converted last; `None` before the first.
    picture: Option<(usize, usize)>,
    fps: f64,
    sample_rate: f64,
    reset_state: Option<Vec<u8>>,
    buttons: GameButtons,
    /// The core is the pinned build, so recordings say which made them.
    pinned: bool,
    run: Option<RunningRun>,
}

/// The run being recorded.
struct RunningRun {
    what: What,
    started: u64,
    played: bool,
}

/// An item of a game's page.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum GameItem {
    Play,
    Practice,
    Games,
}

const GAME: [GameItem; 3] = [GameItem::Play, GameItem::Practice, GameItem::Games];

/// An item of the pause menu.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum PauseItem {
    Continue,
    Again,
    End,
    Games,
    Quit,
}

const PAUSE: [(PauseItem, &str); 5] = [
    (PauseItem::Continue, "Continue"),
    (PauseItem::Again, "Start a new run"),
    (PauseItem::End, "End the run"),
    (PauseItem::Games, "Games"),
    (PauseItem::Quit, "Quit"),
];

const PAUSE_PRACTICE: [(PauseItem, &str); 5] = [
    (PauseItem::Continue, "Continue"),
    (PauseItem::Again, "Try again"),
    (PauseItem::End, "End practice"),
    (PauseItem::Games, "Games"),
    (PauseItem::Quit, "Quit"),
];

/// An entry of the list of games.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum Entry {
    Game(usize),
    Settings,
    Quit,
}

/// Whether a game can be played, once its files have been looked for.
#[derive(Debug, Clone, PartialEq, Eq)]
enum Status {
    Checking,
    Ready,
    Missing(String),
}

pub struct App {
    setup: Setup,
    remembered: Remembered,
    remembered_path: PathBuf,
    games: Vec<(Game, Status)>,
    checks: Receiver<(usize, Option<String>)>,
    place: Place,
    menu: MenuControls,
    chosen: Option<Chosen>,
    layouts: Layouts,
    /// The controllers at the last tick, and the RetroPad buttons held on them.
    pads: Vec<Pad>,
    held: u16,
    /// The RetroPad buttons held otherwise at the last tick.
    keys: u16,
    /// The controllers whose setup was left, by [`Pad::id`].
    left_unknown: Vec<usize>,
    /// Whether the window has the focus, and whether it had it at the last tick.
    focus: bool,
    had_focus: bool,
    /// Unix seconds at the last tick.
    unix: u64,
    /// `None` without a pairing, else the thread that sends recordings or why there's none.
    uploads: Option<Result<Uploads, String>>,
    /// The display modes the screen offers.
    modes: Vec<Mode>,
    /// The last one it turned down.
    refused: Option<Mode>,
    /// Jobs running beside the player, and when to look again.
    jobs: (Vec<String>, Duration),
    /// Lines about the program's timing, for the Settings page.
    report: Vec<String>,
    /// The program knows how to update itself.
    updatable: bool,
    update: bool,
    quit: bool,
}

impl App {
    /// `remembered` is the path of `remembered.toml`; `controllers.toml`,
    /// `pairing.json` and `uploads.toml` are beside it. Starts looking for the games' files on
    /// a thread of its own, since hashing them takes seconds.
    pub fn new(setup: Setup, remembered: PathBuf) -> Result<App, String> {
        let games = games::list(&setup.games_dir)?;
        let (send, checks) = channel();
        let (configs, paths): (Vec<_>, _) = (
            games.iter().map(|g| g.config.clone()).collect(),
            setup.clone(),
        );
        std::thread::spawn(move || {
            for (index, config) in configs.iter().enumerate() {
                if send.send((index, games::missing(config, &paths))).is_err() {
                    return; // the player has quit
                }
            }
        });
        let uploads = match Pairing::load(&remembered.with_file_name("pairing.json")) {
            Ok(None) => None,
            Ok(Some(pairing)) => Some(Uploads::start(
                pairing,
                setup.recordings.clone(),
                remembered.with_file_name("uploads.toml"),
            )),
            Err(error) => Some(Err(error)),
        };
        let layouts = Layouts::load(remembered.with_file_name("controllers.toml"));
        let remembered_path = remembered;
        let remembered = Remembered::load(&remembered_path);
        let failed = remembered_path.with_file_name("update-error.txt");
        let failed = (std::fs::read_to_string(&failed).ok())
            // Told once.
            .filter(|_| std::fs::remove_file(&failed).is_ok());
        Ok(App {
            place: if let Some(error) = failed {
                Place::Trouble {
                    message: format!("The update didn't work. {}", error.trim()),
                }
            } else if remembered.turn_chosen {
                let last = games.iter().position(|g| g.id == remembered.last_game);
                // Nothing has been looked for yet, so the list is all the games, in order.
                Place::Games {
                    selected: last.unwrap_or(0),
                }
            } else {
                Place::FirstTurn
            },
            setup,
            remembered,
            remembered_path,
            games: games.into_iter().map(|g| (g, Status::Checking)).collect(),
            checks,
            menu: MenuControls::new(0),
            chosen: None,
            layouts,
            pads: Vec::new(),
            held: 0,
            keys: 0,
            left_unknown: Vec::new(),
            focus: true,
            had_focus: true,
            unix: 0,
            uploads,
            modes: Vec::new(),
            refused: None,
            jobs: (Vec::new(), Duration::ZERO),
            report: Vec::new(),
            updatable: false,
            update: false,
            quit: false,
        })
    }

    /// Sends the recordings with `uploads`, whatever the pairing says.
    pub fn set_uploads(&mut self, uploads: Uploads) {
        self.uploads = Some(Ok(uploads));
    }

    /// How the whole picture is turned now.
    pub fn turn(&self) -> Turn {
        self.remembered.turn(self.kind())
    }

    pub fn size(&self) -> Size {
        self.remembered.size
    }

    /// The display modes to offer, best first: the screen's, and again if it's another screen.
    pub fn set_modes(&mut self, modes: Vec<Mode>) {
        self.modes = modes;
        self.refused = None;
        self.end_trial();
    }

    /// The screen didn't change to `mode`, and is in the one it was in. So the player goes on
    /// in that, and doesn't offer this one again before the next start. One that was kept stays
    /// remembered: the screen may take it then.
    pub fn refuse_mode(&mut self, mode: Mode) {
        self.modes.retain(|other| *other != mode);
        self.refused = Some(mode);
        self.end_trial();
    }

    /// Back to the list of modes, which has changed.
    fn end_trial(&mut self) {
        if matches!(self.place, Place::TryMode { .. } | Place::Modes { .. }) {
            self.open_modes(None);
        }
    }

    /// The display mode the screen should be in; `None` for the desktop's.
    pub fn mode(&self) -> Option<Mode> {
        match self.place {
            Place::TryMode { mode, .. } => Some(mode),
            // Another screen may not have the one remembered.
            _ => (self.remembered.mode).filter(|mode| self.modes.contains(mode)),
        }
    }

    /// Offers to update: the program can, once it has quit.
    pub fn set_updatable(&mut self) {
        self.updatable = true;
    }

    /// Whether the player has quit to update.
    pub fn updating(&self) -> bool {
        self.update
    }

    /// Whether the player has chosen to quit. Call [`close`](Self::close) then.
    pub fn quitting(&self) -> bool {
        self.quit
    }

    /// The game's frame rate while frames should run at it: in play, and as it is about to
    /// go on. `None` in menus.
    pub fn frame_rate(&self) -> Option<f64> {
        match self.place {
            Place::Countdown { .. } | Place::Playing { .. } => Some(self.loaded()?.fps),
            _ => None,
        }
    }

    /// The loaded game's sound, in samples a second.
    pub fn sample_rate(&self) -> Option<f64> {
        Some(self.loaded()?.sample_rate)
    }

    /// The game's last picture: width, height and RGB bytes.
    pub fn picture(&self) -> Option<(usize, usize, &[u8])> {
        // On a game's page the last run's end would only distract.
        if !matches!(
            self.place,
            Place::Countdown { .. } | Place::Playing { .. } | Place::Paused { .. }
        ) {
            return None;
        }
        let loaded = self.loaded()?;
        let (width, height) = loaded.picture?;
        Some((width, height, loaded.screen.rgb()))
    }

    /// Adds the samples of the frames run since the last call to `out` (interleaved stereo).
    pub fn take_audio(&mut self, out: &mut Vec<i16>) {
        if let Some(loaded) = self.loaded_mut() {
            loaded.session.core_mut().take_audio(out);
        }
    }

    /// Lines about the program's timing, to show on the Settings page.
    pub fn set_report(&mut self, lines: Vec<String>) {
        self.report = lines;
    }

    /// Whether the window has the focus, which it's taken to have until told otherwise. Without
    /// it, what is pressed is meant for another program: play stops, and nothing held counts
    /// until it's pressed again with the focus.
    pub fn set_focus(&mut self, focus: bool) {
        self.focus = focus;
        if !focus {
            // Also when it's back before the next step.
            self.had_focus = false;
            self.pause();
        }
    }

    /// Stops play and opens the pause menu. Does nothing in a menu.
    fn pause(&mut self) {
        if matches!(self.place, Place::Countdown { .. } | Place::Playing { .. }) {
            self.open(Place::Paused { selected: 0 });
        }
    }

    /// Ends the running recording, if any. Call before the program exits, however it does.
    pub fn close(&mut self) -> Result<(), String> {
        let ended = self.end_run();
        if let Some(chosen) = &mut self.chosen {
            chosen.loaded = None;
        }
        ended
    }

    /// One step, with the controllers as they are at `now` (any clock that only goes forward),
    /// the RetroPad buttons held otherwise (`keys`), and the Unix time. While
    /// [`frame_rate`](Self::frame_rate) is something, call it once per game frame; in menus,
    /// about as often as the screen refreshes.
    pub fn tick(&mut self, now: Duration, unix: u64, pads: &[Pad], keys: u16) -> Tick {
        let had_picture = self.picture().is_some();
        let ran = self.step(now, unix, pads, keys);
        let picture = ran || (!had_picture && self.picture().is_some());
        Tick { ran, picture }
    }

    /// Whether a game frame ran.
    fn step(&mut self, now: Duration, unix: u64, pads: &[Pad], keys: u16) -> bool {
        let before = std::mem::replace(&mut self.pads, pads.to_vec());
        let key_back = keys & !std::mem::replace(&mut self.keys, keys) & RetroButton::A.bit() != 0;
        let held = match self.focus {
            true => clean_opposites(self.layouts.mask(pads) | keys),
            false => 0,
        };
        self.held = held;
        self.unix = unix;
        // Whatever is open over it, such as the pause menu.
        let playing = matches!(self.place, Place::Starting { .. }) || self.playing().is_some();
        if let Some(Ok(uploads)) = &mut self.uploads {
            uploads.set_playing(playing);
        }
        let missing = |some: &[Pad], from: &[Pad]| {
            (some.iter()).any(|pad| from.iter().all(|other| other.id != pad.id))
        };
        let (gone, new) = (missing(&before, pads), missing(pads, &before));
        let focused = !std::mem::replace(&mut self.had_focus, self.focus) && self.focus;
        if gone {
            self.left_unknown
                .retain(|id| pads.iter().any(|pad| pad.id == *id));
            self.pause();
        }
        if gone || new || focused {
            // A controller that went away let go of nothing, and one that came back with a button
            // down pressed nothing.
            self.menu = MenuControls::new(held);
        }
        if focused && let Place::Buttons { setup, .. } = &mut self.place {
            setup.go_on(pads, now);
        }
        if !playing && now >= self.jobs.1 {
            self.jobs = (self.setup.running_jobs(), now + LOOK_FOR_JOBS);
        }
        while let Ok((index, missing)) = self.checks.try_recv() {
            self.checked(index, missing.map_or(Status::Ready, Status::Missing));
        }
        // Taken out so that `self` is free; every branch puts a place back.
        match std::mem::replace(&mut self.place, Place::FirstTurn) {
            Place::Playing { controls } => self.play(controls, now, held),
            Place::Countdown { until, controls } => {
                self.count_down(until, controls, now, held);
                false
            }
            Place::Starting { what, shown: false } => {
                self.place = Place::Starting { what, shown: true };
                false
            }
            Place::Starting { what, shown: true } => {
                let started = self.start(what).and_then(|()| match self.loaded_mut() {
                    Some(loaded) => loaded.preview(),
                    None => Ok(()),
                });
                match started {
                    Ok(()) => self.go_on(now),
                    Err(message) => self.trouble(message),
                }
                if !self.focus {
                    self.pause();
                }
                false
            }
            Place::Buttons { setup, back } if self.focus => {
                self.set_up_buttons(setup, back, key_back && !focused, now);
                false
            }
            Place::TryMode { until, mode, .. } if now >= until => {
                self.open_modes(Some(mode));
                false
            }
            place => {
                self.place = place;
                if let Place::TryMode { until, left, .. } = &mut self.place {
                    *left = (*until - now).as_secs_f64().ceil() as u64;
                }
                // What went down while the focus was away was no press.
                let before = if focused { pads } else { &before };
                if let Some(setup) = self.unknown_pressed(before, now) {
                    // It can't choose anything until it's set up.
                    self.ask_for_buttons(setup);
                    return false;
                }
                for press in self.menu.read(held, now) {
                    self.press(press, now);
                }
                false
            }
        }
    }

    /// Notes whether a game can be played. One that can't moves down the list; the cursor
    /// stays on the game it's on, or where it is if that one moved.
    fn checked(&mut self, index: usize, status: Status) {
        let entry = match &self.place {
            Place::Games { selected } => self.entries().get(*selected).copied(),
            _ => None,
        };
        let gone = status != Status::Ready && entry == Some(Entry::Game(index));
        self.games[index].1 = status;
        let entries = self.entries();
        if let Place::Games { selected } = &mut self.place {
            let now = entries.iter().position(|e| Some(*e) == entry);
            *selected = (now.filter(|_| !gone).unwrap_or(*selected)).min(entries.len() - 1);
        }
    }

    /// The setup for a controller without a layout, if a button of one was just pressed. One
    /// that the setup was left for isn't asked about again while another controller works, so
    /// that a device that is no controller can't keep that one from the menus.
    fn unknown_pressed(&self, before: &[Pad], now: Duration) -> Option<ButtonSetup> {
        // A display mode on trial goes back by itself, which the setup would hold up.
        if !self.focus || matches!(self.place, Place::TryMode { .. }) {
            return None;
        }
        let another = self.pads.iter().any(|pad| self.layouts.knows(pad));
        (self.layouts.unknown(before, &self.pads))
            .find(|pad| !(another && self.left_unknown.contains(&pad.id)))
            .map(|pad| ButtonSetup::new(pad, now))
    }

    /// Opens the setup over the place that is open, and goes back there after it.
    fn ask_for_buttons(&mut self, setup: ButtonSetup) {
        let back = Box::new(std::mem::replace(&mut self.place, Place::FirstTurn));
        self.place = Place::Buttons { setup, back };
    }

    /// `leave` is a press of the keyboard's back key: a controller that can't answer mustn't be
    /// the only way out.
    fn set_up_buttons(
        &mut self,
        mut setup: ButtonSetup,
        back: Box<Place>,
        leave: bool,
        now: Duration,
    ) {
        let progress = match leave {
            true => Progress::Cancelled,
            false => setup.step(&self.pads, now),
        };
        match progress {
            Progress::Asking => self.place = Place::Buttons { setup, back },
            Progress::Cancelled => {
                // One that went away may ask again when it's back.
                if self.pads.iter().any(|pad| pad.id == setup.id()) {
                    self.left_unknown.push(setup.id());
                }
                self.open(*back);
            }
            Progress::Done(layout) => {
                let kept = self.layouts.set(setup.model().to_owned(), layout);
                // The last answer is held still, and means something now.
                self.held = self.layouts.mask(&self.pads);
                self.open(*back);
                if let Err(error) = kept {
                    self.trouble(error);
                }
            }
        }
    }

    /// The list of display modes, at `mode`.
    fn open_modes(&mut self, mode: Option<Mode>) {
        let at = self.modes.iter().position(|other| Some(*other) == mode);
        self.open(Place::Modes {
            selected: at.map_or(0, |at| at + 1),
        });
    }

    fn kind(&self) -> Kind {
        match &self.chosen {
            Some(chosen) => Kind::of(&self.games[chosen.index].0.config),
            None => self.remembered.last,
        }
    }

    fn loaded(&self) -> Option<&Loaded> {
        self.chosen.as_ref()?.loaded.as_ref()
    }

    fn loaded_mut(&mut self) -> Option<&mut Loaded> {
        self.chosen.as_mut()?.loaded.as_mut()
    }

    /// Goes to `place`; buttons held now count in its menu once pressed again.
    fn open(&mut self, place: Place) {
        self.place = place;
        self.menu = MenuControls::new(self.held);
    }

    fn trouble(&mut self, message: String) {
        self.open(Place::Trouble { message });
    }

    /// Back to the game after a moment.
    fn go_on(&mut self, now: Duration) {
        let Some(loaded) = self.loaded() else { return };
        // From here on, so a button let go and pressed again in that moment counts.
        let controls = PlayControls::new(loaded.buttons, self.held);
        self.place = Place::Countdown {
            until: now + COUNTDOWN,
            controls,
        };
    }

    fn count_down(
        &mut self,
        until: Duration,
        mut controls: PlayControls,
        now: Duration,
        held: u16,
    ) {
        match controls.read(held, now) {
            Play::Menu => self.open(Place::Paused { selected: 0 }),
            _ if now >= until => self.place = Place::Playing { controls },
            _ => self.place = Place::Countdown { until, controls },
        }
    }

    /// Whether a game frame ran.
    fn play(&mut self, mut controls: PlayControls, now: Duration, held: u16) -> bool {
        let mask = match controls.read(held, now) {
            Play::Select(_) if matches!(self.playing(), Some(What::Try(_))) => {
                // At once and without a countdown: the hands are in place.
                self.place = Place::Playing { controls };
                if let Some(what) = self.playing()
                    && let Err(error) = self.end_run().and_then(|()| self.start(what))
                {
                    self.trouble(error);
                }
                return false;
            }
            // Select alone means nothing in a run.
            Play::Run(mask) | Play::Select(mask) => mask,
            Play::Freeze => {
                self.place = Place::Playing { controls };
                return false;
            }
            Play::Menu => {
                self.open(Place::Paused { selected: 0 });
                return false;
            }
        };
        self.place = Place::Playing { controls };
        let Some(loaded) = self.loaded_mut() else {
            self.open(Place::Games { selected: 0 });
            return false;
        };
        if let Some(run) = &mut loaded.run {
            run.played |= mask != 0;
        }
        let ran = loaded.session.run_frame(mask);
        let events = loaded.session.take_events();
        loaded.convert();
        if let Err(error) = ran {
            // Play on and the rest of the run would be lost without a word.
            loaded.run = None;
            self.trouble(format!("The run could not be recorded. {error}"));
            return true;
        }
        for event in events {
            // The only one without rewinds, which a run never has.
            if let Event::RecordingFinished(dir) = event {
                self.finished(dir, "game over");
                self.open(Place::Game { selected: 0 });
            }
        }
        true
    }

    /// What is being recorded.
    fn playing(&self) -> Option<What> {
        Some(self.loaded()?.run.as_ref()?.what)
    }

    /// Loads the chosen game if it isn't, and starts recording a run or a try.
    fn start(&mut self, what: What) -> Result<(), String> {
        let unix = self.unix;
        let Some(chosen) = &mut self.chosen else {
            return Err("no game is chosen".into());
        };
        if chosen.loaded.is_none() {
            chosen.loaded = Some(Loaded::open(&self.games[chosen.index].0, &self.setup)?);
        }
        let Some(loaded) = &mut chosen.loaded else {
            unreachable!("just loaded");
        };
        let id = &self.games[chosen.index].0.id;
        match what {
            What::Run => {
                (loaded.session).set_recordings_dir(self.setup.recordings.join(id));
                let after = (AFTER_GAME_OVER_SECONDS * loaded.fps).round() as u64;
                (loaded.session).record_run(loaded.reset_state.as_deref(), after)?;
                // It starts paused, for players that wait for a key; here the countdown does
                // that.
                loaded.session.toggle_pause();
            }
            What::Try(index) => {
                let spot = chosen.spots.get(index).ok_or("no such spot")?;
                let state = std::fs::read(&spot.state)
                    .map_err(|error| format!("cannot read {}: {error}", spot.state.display()))?;
                let dir = self.setup.recordings.join("practice").join(id);
                loaded.session.set_recordings_dir(dir);
                loaded.session.record_practice(&state, &spot.name)?;
            }
        }
        // Their events say nothing new.
        loaded.session.take_events();
        loaded.run = Some(RunningRun {
            what,
            started: unix,
            played: false,
        });
        // The reset script's sound isn't the player's to hear.
        loaded.session.core_mut().take_audio(&mut Vec::new());
        self.remembered.last = self.kind();
        if let Some(chosen) = &self.chosen {
            (self.remembered.last_game).clone_from(&self.games[chosen.index].0.id);
        }
        self.remember();
        Ok(())
    }

    /// Finishes the run being recorded, if there is one.
    fn end_run(&mut self) -> Result<(), String> {
        let Some(loaded) = self.loaded_mut() else {
            return Ok(());
        };
        let frames = loaded.session.recording().map_or(0, |(_, frames)| frames);
        match loaded.session.close() {
            Ok(None) => Ok(()),
            Ok(Some(dir)) if frames == 0 => {
                // Left before it began: no recording of anything.
                loaded.run = None;
                std::fs::remove_dir_all(&dir)
                    .map_err(|error| format!("cannot remove {}: {error}", dir.display()))
            }
            Ok(Some(dir)) => {
                self.finished(dir, "ended by hand");
                Ok(())
            }
            Err(error) => {
                loaded.run = None;
                Err(error)
            }
        }
    }

    /// Logs the run whose recording, `dir`, is complete.
    fn finished(&mut self, dir: PathBuf, how: &str) {
        let unix = self.unix;
        let Some(chosen) = &mut self.chosen else {
            return;
        };
        let Some(loaded) = &mut chosen.loaded else {
            return;
        };
        let Some(run) = loaded.run.take() else { return };
        if let What::Try(_) = run.what {
            chosen.tries += 1;
            chosen.last = Some(match chosen.tries {
                1 => "1 try saved.".into(),
                tries => format!("{tries} tries saved."),
            });
            return;
        }
        // The recording itself knows its length; read back, it's also known to be whole.
        let frames = match gth_record::Recording::open(&dir) {
            Ok(recording) => recording.meta.frames,
            Err(error) => {
                chosen.last = Some(format!("The last run's recording is damaged: {error}"));
                return;
            }
        };
        let run = Run {
            started: run.started,
            ended: unix,
            frames,
            played: run.played,
            name: (dir.file_name()).map_or_else(String::new, |n| n.to_string_lossy().into_owned()),
        };
        let time = clock(frames as f64 / loaded.fps);
        let mut last = format!("Last run: {time}, {how}. Saved.");
        let id = &self.games[chosen.index].0.id;
        let log = self.setup.recordings.join(id).join("runs.tsv");
        if let Err(error) = runs::append(&log, &run) {
            last = format!("Last run: {time}, saved, but not counted: {error}");
        }
        chosen.last = Some(last);
        chosen.runs.push(run);
    }

    fn remember(&mut self) {
        // Nothing is lost but a choice on the screen, so a failure isn't worth a message.
        let _ = self.remembered.save(&self.remembered_path);
    }

    /// The list: the games, then Settings and Quit, then the games that can't be played.
    fn entries(&self) -> Vec<Entry> {
        let games = |missing: bool| {
            (self.games.iter().enumerate())
                // The test core is no game to anyone but the tests, which have its files.
                .filter(|(_, (game, status))| {
                    game.id != "testcore" || !matches!(status, Status::Missing(_))
                })
                .filter(move |(_, (_, status))| matches!(status, Status::Missing(_)) == missing)
                .map(|(index, _)| Entry::Game(index))
        };
        games(false)
            .chain([Entry::Settings, Entry::Quit])
            .chain(games(true))
            .collect()
    }

    fn press(&mut self, press: Press, now: Duration) {
        if let Press::TurnLeft | Press::TurnRight = press {
            let kind = self.kind();
            self.turn_by(kind, press == Press::TurnRight);
            return;
        }
        let items = match &self.place {
            Place::Games { .. } => self.entries().len(),
            Place::Settings { .. } => SETTINGS.len(),
            Place::Modes { .. } => self.modes.len() + 1,
            Place::TryMode { .. } | Place::Update { .. } => 2,
            Place::Game { .. } => GAME.len(),
            Place::Spots { .. } => self.spots().len() + 1,
            Place::Paused { .. } => self.pause_items().len(),
            _ => 0,
        };
        if let Place::Games { selected }
        | Place::Settings { selected }
        | Place::Modes { selected }
        | Place::TryMode { selected, .. }
        | Place::Update { selected }
        | Place::Game { selected }
        | Place::Spots { selected }
        | Place::Paused { selected } = &mut self.place
        {
            match press {
                Press::Up => *selected = (*selected + items - 1) % items,
                Press::Down => *selected = (*selected + 1) % items,
                _ => {}
            }
        }
        let confirm = press == Press::Confirm;
        match self.place {
            Place::FirstTurn if confirm => {
                self.remembered.turn_chosen = true;
                self.remember();
                self.open(Place::Games { selected: 0 });
            }
            Place::Games { selected } if confirm => self.choose(selected),
            Place::Settings { selected } => self.change_setting(selected, press, now),
            Place::Modes { selected: 0 } if confirm => {
                // The desktop's own needs no trial.
                self.remembered.mode = None;
                self.remember();
                self.open_settings(Setting::Mode);
            }
            Place::Modes { selected } if confirm => match self.modes.get(selected - 1) {
                Some(&mode) => self.open(Place::TryMode {
                    mode,
                    until: now + TRY_MODE,
                    left: TRY_MODE.as_secs(),
                    selected: 0,
                }),
                // The list changed while something else was open over it.
                None => self.open_modes(None),
            },
            Place::Modes { .. } if press == Press::Back => self.open_settings(Setting::Mode),
            Place::TryMode {
                mode, selected: 1, ..
            } if confirm => {
                self.remembered.mode = Some(mode);
                self.remember();
                self.open_settings(Setting::Mode);
            }
            Place::Update { selected: 0 } if confirm => {
                self.update = true;
                self.quit = true;
            }
            Place::Update { .. } if confirm || press == Press::Back => {
                self.open_settings(Setting::Update);
            }
            Place::TryMode { mode, .. } if confirm || press == Press::Back => {
                self.open_modes(Some(mode));
            }
            Place::Game { selected } if confirm => match GAME[selected] {
                GameItem::Play => self.begin(What::Run),
                GameItem::Practice if !self.spots().is_empty() => {
                    self.open(Place::Spots { selected: 0 });
                }
                GameItem::Practice => {}
                GameItem::Games => self.leave_game(),
            },
            Place::Game { .. } if press == Press::Back => self.leave_game(),
            Place::Spots { selected } if confirm && selected < self.spots().len() => {
                self.begin(What::Try(selected));
            }
            Place::Spots { .. } if confirm || press == Press::Back => {
                self.open(Place::Game { selected: 1 });
            }
            Place::Paused { selected } if confirm => {
                self.pause_item(self.pause_items()[selected].0, now);
            }
            Place::Paused { .. } if press == Press::Back => self.go_on(now),
            Place::Trouble { .. } if confirm || press == Press::Back => {
                self.open(match self.chosen {
                    _ if self.playing().is_some() => Place::Paused { selected: 0 },
                    Some(_) => Place::Game { selected: 0 },
                    None if self.remembered.turn_chosen => Place::Games { selected: 0 },
                    None => Place::FirstTurn,
                });
            }
            _ => {}
        }
    }

    fn spots(&self) -> &[Spot] {
        self.chosen.as_ref().map_or(&[], |chosen| &chosen.spots)
    }

    fn pause_items(&self) -> &'static [(PauseItem, &'static str)] {
        match self.playing() {
            Some(What::Try(_)) => &PAUSE_PRACTICE,
            _ => &PAUSE,
        }
    }

    fn begin(&mut self, what: What) {
        self.open(Place::Starting { what, shown: false });
    }

    fn turn_by(&mut self, kind: Kind, right: bool) {
        let turn = self.remembered.turn_mut(kind);
        *turn = if right { turn.right() } else { turn.left() };
        self.remember();
    }

    fn choose(&mut self, selected: usize) {
        match self.entries().get(selected) {
            Some(&Entry::Game(index)) if self.games[index].1 == Status::Ready => {
                if !self.save_run() {
                    return;
                }
                let log = (self.setup.recordings.join(&self.games[index].0.id)).join("runs.tsv");
                let (runs, last) = match runs::read(&log) {
                    Ok(runs) => (runs, None),
                    Err(error) => (Vec::new(), Some(format!("Cannot read the runs: {error}"))),
                };
                let practice = self.setup.practice.join(&self.games[index].0.id);
                let fps = runs.last().and_then(|run| {
                    let recording = log.with_file_name(&run.name);
                    Some(gth_record::Recording::open(&recording).ok()?.meta.fps)
                });
                self.chosen = Some(Chosen {
                    index,
                    fps,
                    spots: practice::spots(&practice),
                    tries: 0,
                    loaded: None,
                    runs,
                    last,
                });
                self.open(Place::Game { selected: 0 });
            }
            Some(Entry::Settings) => self.open(Place::Settings { selected: 0 }),
            Some(Entry::Quit) => self.quit = true,
            _ => {}
        }
    }

    /// Finishes the running recording, if any, before its game is unloaded. False if that
    /// failed: the screen says so.
    fn save_run(&mut self) -> bool {
        let ended = self.end_run();
        if let Err(error) = &ended {
            self.trouble(format!("The recording could not be saved. {error}"));
        }
        ended.is_ok()
    }

    /// Back to the list, at the game left. Unloads it: one core at a time.
    fn leave_game(&mut self) {
        if !self.save_run() {
            return;
        }
        let index = self.chosen.take().map(|chosen| chosen.index);
        let selected = (self.entries().iter())
            .position(|entry| matches!(entry, Entry::Game(i) if Some(*i) == index));
        self.open(Place::Games {
            selected: selected.unwrap_or(0),
        });
    }

    fn pause_item(&mut self, item: PauseItem, now: Duration) {
        if item == PauseItem::Continue {
            self.go_on(now);
            return;
        }
        let what = self.playing().unwrap_or(What::Run);
        if !self.save_run() {
            return;
        }
        match item {
            PauseItem::Again => self.begin(what),
            PauseItem::Games => self.leave_game(),
            PauseItem::Quit => self.quit = true,
            PauseItem::End | PauseItem::Continue => self.open(match what {
                What::Run => Place::Game { selected: 0 },
                What::Try(selected) => Place::Spots { selected },
            }),
        }
    }

    /// The Settings page, at `setting`.
    fn open_settings(&mut self, setting: Setting) {
        let selected = SETTINGS.iter().position(|other| *other == setting);
        self.open(Place::Settings {
            selected: selected.unwrap_or(0),
        });
    }

    fn change_setting(&mut self, selected: usize, press: Press, now: Duration) {
        let forward = match press {
            Press::Confirm | Press::Right => true,
            Press::Left => false,
            Press::Back => {
                self.open(Place::Games { selected: 0 });
                return;
            }
            _ => return,
        };
        match SETTINGS[selected] {
            Setting::Turn(kind) => self.turn_by(kind, forward),
            Setting::Size => {
                self.remembered.size = match self.remembered.size {
                    Size::Whole => Size::Fill,
                    Size::Fill => Size::Whole,
                };
                self.remember();
            }
            Setting::Mode if press == Press::Confirm && !self.modes.is_empty() => {
                self.open_modes(self.mode());
            }
            Setting::Mode => {}
            Setting::Buttons if press == Press::Confirm => {
                // The controller that chose this, or with a keyboard the first one.
                let confirm = RetroButton::B.bit() | RetroButton::Start.bit();
                let pad = (self.layouts.holding(&self.pads, confirm)).or(self.pads.first());
                if let Some(setup) = pad.map(|pad| ButtonSetup::new(pad, now)) {
                    self.ask_for_buttons(setup);
                }
            }
            Setting::Buttons => {}
            Setting::Update if press == Press::Confirm && self.updatable => {
                self.open(Place::Update { selected: 0 });
            }
            Setting::Update => {}
            Setting::Back if press == Press::Confirm => self.open(Place::Games { selected: 0 }),
            Setting::Back => {}
        }
    }

    /// What to show over the game, or instead of it; `None` in play.
    pub fn view(&self) -> Option<View> {
        let mut menu = match &self.place {
            Place::Playing { .. } => return None,
            Place::Starting { .. } => return Some(View::Notice("Getting ready".into())),
            Place::Countdown { .. } => return Some(View::Notice("Ready".into())),
            Place::FirstTurn => Menu {
                title: "Which way is up?".into(),
                lines: vec![
                    "Press R until this text is upright. You can turn the screen again in any \
                     menu, with L and R."
                        .into(),
                ],
                items: vec![Item::new("This is upright")],
                hint: "Shot or Start: choose · L and R: turn the screen".into(),
                ..Menu::default()
            },
            Place::Games { selected } => self.games_menu(*selected),
            Place::Settings { selected } => Menu {
                title: "Settings".into(),
                lines: [self.report.clone(), self.upload_lines(&[""])].concat(),
                items: (SETTINGS.iter()).map(|s| self.setting(*s)).collect(),
                selected: *selected,
                hint: "Left and right: change · Bomb: back".into(),
                ..Menu::default()
            },
            Place::Modes { selected } => Menu {
                title: "Screen refresh".into(),
                lines: [
                    "Faster shows what you press sooner. A choice that shows no picture goes \
                     back by itself."
                        .into(),
                ]
                .into_iter()
                .chain((self.refused).map(|mode| format!("The screen refused {}.", hertz(mode))))
                .collect(),
                items: std::iter::once(Item::new("As Windows has it"))
                    .chain(self.modes.iter().map(|mode| Item::new(hertz(*mode))))
                    .collect(),
                selected: *selected,
                hint: CHOOSE.into(),
                ..Menu::default()
            },
            Place::TryMode {
                mode,
                left,
                selected,
                ..
            } => Menu {
                title: "Is the picture good?".into(),
                lines: vec![format!("It goes back by itself in {left} seconds.")],
                items: vec![
                    Item::new("Go back"),
                    Item::new(format!("Keep {}", hertz(*mode))),
                ],
                selected: *selected,
                hint: CHOOSE.into(),
                ..Menu::default()
            },
            Place::Update { selected } => Menu {
                title: "Update".into(),
                lines: vec![
                    "The player closes, fetches the newest version and starts again. Settings and \
                     recordings stay."
                        .into(),
                ],
                items: vec![Item::new("Update now"), Item::new("Back")],
                selected: *selected,
                hint: CHOOSE.into(),
                ..Menu::default()
            },
            Place::Buttons { setup, .. } => setup.menu(),
            Place::Game { selected } => self.game_menu(*selected),
            Place::Spots { selected } => Menu {
                title: "Practice".into(),
                lines: vec!["In play, Select starts the spot again. Every try is saved.".into()],
                items: (self.spots().iter())
                    .map(|spot| Item::new(&spot.name))
                    .chain([Item::new("Back")])
                    .collect(),
                selected: *selected,
                hint: CHOOSE.into(),
                ..Menu::default()
            },
            Place::Paused { selected } => Menu {
                title: "Paused".into(),
                lines: vec![
                    match self.playing() {
                        Some(What::Try(_)) => "Select alone also tries again, without this menu.",
                        _ => "The run is saved when you end it, start a new one or leave.",
                    }
                    .into(),
                ],
                items: (self.pause_items().iter())
                    .map(|(_, label)| Item::new(*label))
                    .collect(),
                selected: *selected,
                hint: "Shot: choose · Bomb: go on · L and R: turn the screen".into(),
                over_game: true,
            },
            Place::Trouble { message } => Menu {
                title: "Something went wrong".into(),
                lines: vec![message.clone()],
                items: vec![Item::new("OK")],
                hint: CHOOSE.into(),
                ..Menu::default()
            },
        };
        if !self.focus {
            menu.hint = "Another program is in front, so the buttons do nothing here.".into();
        }
        Some(View::Menu(menu))
    }

    /// What became of the recordings under `prefixes` on the Mac.
    fn upload_lines(&self, prefixes: &[&str]) -> Vec<String> {
        match &self.uploads {
            None => Vec::new(),
            Some(Ok(uploads)) => uploads.lines(prefixes),
            Some(Err(error)) => vec![format!("Recordings stay here: {error}")],
        }
    }

    fn games_menu(&self, selected: usize) -> Menu {
        let items = self.entries().into_iter().map(|entry| match entry {
            Entry::Settings => Item::new("Settings"),
            Entry::Quit => Item::new("Quit"),
            Entry::Game(index) => {
                let (game, status) = &self.games[index];
                let item = Item::new(&game.title);
                match status {
                    Status::Ready => item,
                    Status::Checking => item.disabled("looking for it"),
                    Status::Missing(why) => item.disabled(why),
                }
            }
        });
        Menu {
            title: "Games".into(),
            items: items.collect(),
            selected,
            hint: CHOOSE.into(),
            ..Menu::default()
        }
    }

    fn game_menu(&self, selected: usize) -> Menu {
        let Some(chosen) = &self.chosen else {
            return Menu::default();
        };
        let game = &self.games[chosen.index].0;
        let standing = standing(&chosen.runs, self.unix);
        let mut lines = vec![match standing.warm_up {
            Some(n) => format!("Next run: warm-up {n} of {WARM_UP_RUNS}"),
            None => "Next run: counts".into(),
        }];
        if let Some(fps) = (chosen.loaded.as_ref()).map_or(chosen.fps, |loaded| Some(loaded.fps)) {
            let time = |frames: u64| clock(frames as f64 / fps);
            lines.push(format!(
                "Time that counts: {} this session, {} in all",
                time(standing.session_frames),
                time(standing.total_frames)
            ));
        }
        if let Some(job) = self.jobs.0.first() {
            lines.push(format!(
                "The computer is busy with {job}: play may stutter."
            ));
        }
        lines.extend(chosen.last.clone());
        let id = &game.id;
        lines.extend(self.upload_lines(&[&format!("{id}/"), &format!("practice/{id}/")]));
        if let Some(loaded) = &chosen.loaded {
            if !loaded.session.sees_game_over() {
                lines.push("This game's end isn't known: end the run from the pause menu.".into());
            }
            if !loaded.pinned {
                lines.push("The emulator core isn't the pinned build.".into());
            }
        }
        lines.push("In play, hold Select and Start for the pause menu.".into());
        Menu {
            title: game.title.clone(),
            lines,
            items: (GAME.iter())
                .map(|item| match item {
                    GameItem::Play => Item::new("Play").value("recorded"),
                    GameItem::Practice if chosen.spots.is_empty() => {
                        Item::new("Practice").disabled("no spots yet")
                    }
                    GameItem::Practice => {
                        Item::new("Practice").value(format!("{} spots", chosen.spots.len()))
                    }
                    GameItem::Games => Item::new("Games"),
                })
                .collect(),
            selected,
            hint: CHOOSE.into(),
            ..Menu::default()
        }
    }
}

/// However the program ends, the recording is finished.
impl Drop for App {
    fn drop(&mut self) {
        let _ = self.close();
    }
}

impl Loaded {
    fn open(game: &Game, setup: &Setup) -> Result<Loaded, String> {
        let loaded = game::load(&game.id, &setup.game_paths(&game.config.core))?;
        let core_lock = game::pinned_core(&setup.lock, &loaded.game, &loaded.core_path)?;
        let reset_state = game::reset_state(&loaded.game, &game.id, &setup.data_dir)?;
        let av = loaded.core.av_info();
        if !av.fps.is_finite() || av.fps <= 0.0 {
            return Err(format!("the core reports {} frames a second", av.fps));
        }
        let settings = RecordSettings {
            dir: setup.recordings.join(&game.id),
            recorder: RecorderKind::Human,
            player: setup.player.clone(),
            license: setup.license.clone(),
            checks_every: NonZeroU32::new(CHECKS_EVERY).expect("not zero"),
            core_lock,
            rewind_frames: 0,
        };
        let pinned = settings.core_lock.is_some();
        let screen = Screen::new(&loaded.game);
        let buttons = GameButtons::of(&loaded.game);
        let content = Some(loaded.content);
        let mut session = Session::new(loaded.core, loaded.game, &game.id, content, settings);
        session.core_mut().set_audio_capture(true);
        Ok(Loaded {
            session,
            screen,
            picture: None,
            fps: av.fps,
            sample_rate: av.sample_rate,
            reset_state,
            buttons,
            pinned,
            run: None,
        })
    }

    /// Makes a picture of where the game stands, since loading a savestate leaves none: runs a
    /// frame and loads the state again, as the recording did when it started. So the frame is in
    /// no recording.
    fn preview(&mut self) -> Result<(), String> {
        let core = self.session.core_mut();
        let state = core.serialize().map_err(|error| error.to_string())?;
        core.run_frames(1, 0);
        self.convert();
        let core = self.session.core_mut();
        core.take_audio(&mut Vec::new());
        core.unserialize(&state).map_err(|error| error.to_string())
    }

    /// Takes the core's picture. One that can't be shown leaves the last one up.
    fn convert(&mut self) {
        let shown = (self.session.core()).with_frame(|frame| self.screen.convert(frame));
        if let Ok(size) = shown {
            self.picture = Some(size);
        }
    }
}

/// An item of the Settings page.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum Setting {
    Turn(Kind),
    Size,
    Mode,
    Buttons,
    Update,
    Back,
}

const SETTINGS: [Setting; 7] = [
    Setting::Turn(Kind::Vertical),
    Setting::Turn(Kind::Horizontal),
    Setting::Size,
    Setting::Mode,
    Setting::Buttons,
    Setting::Update,
    Setting::Back,
];

impl App {
    fn setting(&self, setting: Setting) -> Item {
        let remembered = &self.remembered;
        let turned = |kind| match remembered.turn(kind).degrees() {
            0 => "not turned".to_owned(),
            degrees => format!("turned {degrees}°"),
        };
        match setting {
            Setting::Turn(kind @ Kind::Vertical) => Item::new("Upright games").value(turned(kind)),
            Setting::Turn(kind @ Kind::Horizontal) => Item::new("Wide games").value(turned(kind)),
            Setting::Size => Item::new("Picture").value(match remembered.size {
                Size::Whole => "even pixels",
                Size::Fill => "as large as fits",
            }),
            Setting::Mode if self.modes.is_empty() => {
                Item::new("Screen refresh").disabled("no choice here")
            }
            Setting::Mode => Item::new("Screen refresh").value(match self.mode() {
                None => "as Windows has it".to_owned(),
                Some(mode) => hertz(mode),
            }),
            Setting::Buttons if self.pads.is_empty() => {
                Item::new("Buttons").disabled("no controller")
            }
            Setting::Buttons => Item::new("Buttons").value("set up"),
            Setting::Update => {
                let item = Item::new("Update");
                if self.updatable {
                    item.value(concat!("this is ", env!("CARGO_PKG_VERSION")))
                } else {
                    item.disabled("not installed by the installer")
                }
            }
            Setting::Back => Item::new("Back"),
        }
    }
}

fn hertz(mode: Mode) -> String {
    format!("{} Hz", f64::from(mode.millihertz) / 1e3)
}

/// Minutes and seconds.
fn clock(seconds: f64) -> String {
    let seconds = seconds.round() as u64;
    format!("{}:{:02}", seconds / 60, seconds % 60)
}
