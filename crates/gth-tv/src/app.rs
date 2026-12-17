//! The player itself (docs/tv.md, "The app"): which menu is open, the game being played and
//! its recordings. [`App::tick`] takes the time and the buttons held and moves everything one
//! step; the program calls it and shows what [`App::view`] and [`App::picture`] say.

use std::num::NonZeroU32;
use std::path::PathBuf;
use std::sync::mpsc::{Receiver, channel};
use std::time::Duration;

use gth_play::display::Screen;
use gth_play::game;
use gth_play::session::{Event, RecordSettings, Session};
use gth_record::RecorderKind;

use crate::controls::{GameButtons, MenuControls, Play, PlayControls, Press};
use crate::games::{self, Game};
use crate::picture::{Size, Turn};
use crate::runs::{self, Run, WARM_UP_RUNS, standing};
use crate::setup::{Kind, Remembered, Setup};
use crate::view::{Item, Menu, View};

/// Frames between a recording's checks, as in every recording of the training set so far.
const CHECKS_EVERY: u32 = 60;

/// How long a run records past its game over.
const AFTER_GAME_OVER_SECONDS: f64 = 3.0;

/// Between a menu and play: time to get a thumb in place.
pub const COUNTDOWN: Duration = Duration::from_secs(1);

const CHOOSE: &str = "Shot: choose · Bomb: back · L and R: turn the screen";

/// What one [`App::tick`] did.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub struct Tick {
    /// A game frame ran: there is a new picture, and samples for [`App::take_audio`].
    pub ran: bool,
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
    /// A game's page, before and after its runs.
    Game {
        selected: usize,
    },
    /// Something that takes a moment and stops everything. It starts on the tick after
    /// `shown`, once the screen says so.
    StartingRun {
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
    /// Something went wrong; any button goes on to the game's page.
    Trouble {
        message: String,
    },
}

/// A game chosen from the list, and what is loaded of it.
struct Chosen {
    index: usize,
    /// `None` until its first run.
    loaded: Option<Loaded>,
    runs: Vec<Run>,
    /// Frames a second, from the last run's recording: the core says so only once it's loaded.
    fps: Option<f64>,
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
    started: u64,
    played: bool,
}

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
    /// Buttons held at the last tick.
    held: u16,
    /// Unix seconds at the last tick.
    unix: u64,
    /// Lines about the program's timing, for the Settings page.
    report: Vec<String>,
    quit: bool,
}

impl App {
    /// `remembered` is the path of `remembered.toml`. Starts looking for the games' files on a
    /// thread of its own, since hashing them takes seconds.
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
        let remembered_path = remembered;
        let remembered = Remembered::load(&remembered_path);
        Ok(App {
            place: if remembered.turn_chosen {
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
            held: 0,
            unix: 0,
            report: Vec::new(),
            quit: false,
        })
    }

    /// How the whole picture is turned now.
    pub fn turn(&self) -> Turn {
        self.remembered.turn(self.kind())
    }

    pub fn size(&self) -> Size {
        self.remembered.size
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

    /// Stops play and opens the pause menu: the window lost the focus, or a controller went
    /// away. Does nothing in a menu.
    pub fn pause(&mut self) {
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

    /// One step, with the buttons `held` down at `now` (any clock that only goes forward) and
    /// the Unix time. While [`frame_rate`](Self::frame_rate) is something, call it once per
    /// game frame; in menus, about as often as the screen refreshes.
    pub fn tick(&mut self, now: Duration, unix: u64, held: u16) -> Tick {
        self.held = held;
        self.unix = unix;
        while let Ok((index, missing)) = self.checks.try_recv() {
            self.checked(index, missing.map_or(Status::Ready, Status::Missing));
        }
        // Taken out so that `self` is free; every branch puts a place back.
        match std::mem::replace(&mut self.place, Place::FirstTurn) {
            Place::Playing { controls } => self.play(controls, now, held),
            Place::Countdown { until, controls } => {
                self.count_down(until, controls, now, held);
                Tick::default()
            }
            Place::StartingRun { shown: false } => {
                self.place = Place::StartingRun { shown: true };
                Tick::default()
            }
            Place::StartingRun { shown: true } => {
                match self.start_run() {
                    Ok(()) => self.go_on(now),
                    Err(message) => self.trouble(message),
                }
                Tick::default()
            }
            place => {
                self.place = place;
                for press in self.menu.read(held, now) {
                    self.press(press, now);
                }
                Tick::default()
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

    fn play(&mut self, mut controls: PlayControls, now: Duration, held: u16) -> Tick {
        let mask = match controls.read(held, now) {
            // Select alone means nothing in a run.
            Play::Run(mask) | Play::Select(mask) => mask,
            Play::Freeze => {
                self.place = Place::Playing { controls };
                return Tick::default();
            }
            Play::Menu => {
                self.open(Place::Paused { selected: 0 });
                return Tick::default();
            }
        };
        self.place = Place::Playing { controls };
        let Some(loaded) = self.loaded_mut() else {
            self.open(Place::Games { selected: 0 });
            return Tick::default();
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
            return Tick { ran: true };
        }
        for event in events {
            // The only one without rewinds, which a run never has.
            if let Event::RecordingFinished(dir) = event {
                self.finished(dir, "game over");
                self.open(Place::Game { selected: 0 });
            }
        }
        Tick { ran: true }
    }

    /// Loads the chosen game if it isn't, and starts a recorded run from where the agent
    /// starts.
    fn start_run(&mut self) -> Result<(), String> {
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
        let after = (AFTER_GAME_OVER_SECONDS * loaded.fps).round() as u64;
        (loaded.session).record_run(loaded.reset_state.as_deref(), after)?;
        // It starts paused, for players that wait for a key; here the countdown does that.
        loaded.session.toggle_pause();
        loaded.run = Some(RunningRun {
            started: unix,
            played: false,
        });
        // The reset script's sound isn't the player's to hear.
        loaded.session.core_mut().take_audio(&mut Vec::new());
        loaded.convert();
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
            Place::Game { .. } => 2,
            Place::Paused { .. } => PAUSE.len(),
            _ => 0,
        };
        if let Place::Games { selected }
        | Place::Settings { selected }
        | Place::Game { selected }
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
            Place::Settings { selected } => self.change_setting(selected, press),
            Place::Game { selected: 0 } if confirm => {
                self.open(Place::StartingRun { shown: false });
            }
            Place::Game { .. } if confirm || press == Press::Back => self.leave_game(),
            Place::Paused { selected } if confirm => self.pause_item(PAUSE[selected].0, now),
            Place::Paused { .. } if press == Press::Back => self.go_on(now),
            Place::Trouble { .. } if confirm || press == Press::Back => {
                self.open(Place::Game { selected: 0 });
            }
            _ => {}
        }
    }

    fn turn_by(&mut self, kind: Kind, right: bool) {
        let turn = self.remembered.turn_mut(kind);
        *turn = if right { turn.right() } else { turn.left() };
        self.remember();
    }

    fn choose(&mut self, selected: usize) {
        match self.entries().get(selected) {
            Some(&Entry::Game(index)) if self.games[index].1 == Status::Ready => {
                let log = (self.setup.recordings.join(&self.games[index].0.id)).join("runs.tsv");
                let (runs, last) = match runs::read(&log) {
                    Ok(runs) => (runs, None),
                    Err(error) => (Vec::new(), Some(format!("Cannot read the runs: {error}"))),
                };
                let fps = runs.last().and_then(|run| {
                    let recording = log.with_file_name(&run.name);
                    Some(gth_record::Recording::open(&recording).ok()?.meta.fps)
                });
                self.chosen = Some(Chosen {
                    index,
                    fps,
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

    /// Back to the list, at the game left. Unloads it: one core at a time.
    fn leave_game(&mut self) {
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
        if let Err(error) = self.end_run() {
            self.trouble(format!("The run could not be saved. {error}"));
            return;
        }
        match item {
            PauseItem::Again => self.open(Place::StartingRun { shown: false }),
            PauseItem::Games => self.leave_game(),
            PauseItem::Quit => self.quit = true,
            PauseItem::End | PauseItem::Continue => self.open(Place::Game { selected: 0 }),
        }
    }

    fn change_setting(&mut self, selected: usize, press: Press) {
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
            Setting::Back if press == Press::Confirm => self.open(Place::Games { selected: 0 }),
            Setting::Back => {}
        }
    }

    /// What to show over the game, or instead of it; `None` in play.
    pub fn view(&self) -> Option<View> {
        let menu = match &self.place {
            Place::Playing { .. } => return None,
            Place::StartingRun { .. } => return Some(View::Notice("Getting ready".into())),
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
                lines: self.report.clone(),
                items: (SETTINGS.iter())
                    .map(|s| s.item(&self.remembered))
                    .collect(),
                selected: *selected,
                hint: "Left and right: change · Bomb: back".into(),
                ..Menu::default()
            },
            Place::Game { selected } => self.game_menu(*selected),
            Place::Paused { selected } => Menu {
                title: "Paused".into(),
                lines: vec!["The run is saved when you end it, start a new one or leave.".into()],
                items: PAUSE.map(|(_, label)| Item::new(label)).into(),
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
        Some(View::Menu(menu))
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
        lines.extend(chosen.last.clone());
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
            items: vec![Item::new("Play").value("recorded"), Item::new("Games")],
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

    /// Takes the core's picture. One that can't be shown leaves the last one up.
    fn convert(&mut self) {
        let shown = (self.session.core()).with_frame(|frame| self.screen.convert(frame));
        if let Ok(size) = shown {
            self.picture = Some(size);
        }
    }
}

/// An item of the Settings page.
#[derive(Debug, Clone, Copy)]
enum Setting {
    Turn(Kind),
    Size,
    Back,
}

const SETTINGS: [Setting; 4] = [
    Setting::Turn(Kind::Vertical),
    Setting::Turn(Kind::Horizontal),
    Setting::Size,
    Setting::Back,
];

impl Setting {
    fn item(self, remembered: &Remembered) -> Item {
        let turned = |kind| match remembered.turn(kind).degrees() {
            0 => "not turned".to_owned(),
            degrees => format!("turned {degrees}°"),
        };
        match self {
            Setting::Turn(kind @ Kind::Vertical) => Item::new("Upright games").value(turned(kind)),
            Setting::Turn(kind @ Kind::Horizontal) => Item::new("Wide games").value(turned(kind)),
            Setting::Size => Item::new("Picture").value(match remembered.size {
                Size::Whole => "even pixels",
                Size::Fill => "as large as fits",
            }),
            Setting::Back => Item::new("Back"),
        }
    }
}

/// Minutes and seconds.
fn clock(seconds: f64) -> String {
    let seconds = seconds.round() as u64;
    format!("{}:{:02}", seconds / 60, seconds % 60)
}
