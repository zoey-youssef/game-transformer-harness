//! The whole player but its window, played on the test core with buttons and a clock of the
//! test's own (docs/tv.md, "Tests").

mod home;

use std::sync::Arc;
use std::sync::atomic::{AtomicU32, Ordering};
use std::sync::mpsc::{Receiver, channel};
use std::time::Duration;

use gth_config::RetroButton;
use gth_play::game::verify;
use gth_record::{RECORDING_FILES, Recording};
use gth_test_support::{load_testcore, serial, testcore_game};
use gth_tv::app::{App, TRY_MODE};
use gth_tv::buttons::{Pad, SETUP_WAITS};
use gth_tv::mac::{Ask, Request};
use gth_tv::pad::{Input, PadState, layout, xinput};
use gth_tv::picture::Turn;
use gth_tv::runs;
use gth_tv::setup::{Kind, Mode, Remembered};
use gth_tv::uploads::Uploads;
use gth_tv::view::{Menu, View};
use home::Home;

const SHOT: u16 = 1 << RetroButton::B as u16;
/// The test core scores while A, its game's shot, is held.
const SCORE: u16 = 1 << RetroButton::A as u16;
const BACK: u16 = SCORE;
const TURN_RIGHT: u16 = 1 << RetroButton::R as u16;
const DOWN: u16 = 1 << RetroButton::Down as u16;
const CHORD: u16 = 1 << RetroButton::Select as u16 | 1 << RetroButton::Start as u16;

trait Start {
    fn start(&self) -> Player;
    fn first_start(&self) -> Player;
}

impl Start for Home {
    /// Starts the player past the first question, and waits for its files to be found.
    fn start(&self) -> Player {
        let remembered = Remembered {
            turn_chosen: true,
            ..Remembered::load(&self.remembered())
        };
        remembered.save(&self.remembered()).unwrap();
        let mut player = self.first_start();
        player.until("the files are found", 0, |p| {
            let menu = p.menu();
            menu.items.iter().any(|i| i.value == "no ROM")
                && menu
                    .items
                    .iter()
                    .any(|i| i.label == "Test Core" && i.enabled)
        });
        player
    }

    fn first_start(&self) -> Player {
        Player {
            app: App::new(self.setup.clone(), self.remembered()).unwrap(),
            now: Duration::ZERO,
            frames: 0,
            picture: false,
            pads: Vec::new(),
        }
    }
}

struct Player {
    app: App,
    now: Duration,
    /// Game frames run.
    frames: u64,
    /// The last tick said there is a new picture.
    picture: bool,
    pads: Vec<Pad>,
}

impl Player {
    const UNIX: u64 = 1_800_000_000;

    /// One tick at 60 a second.
    fn tick(&mut self, held: u16) {
        self.now += Duration::from_micros(16_667);
        let unix = Player::UNIX + self.now.as_secs();
        let tick = self.app.tick(self.now, unix, &self.pads, held);
        self.frames += u64::from(tick.ran);
        self.picture = tick.picture;
    }

    fn press(&mut self, button: u16) {
        self.tick(button);
        self.tick(0);
    }

    #[track_caller]
    fn until(&mut self, what: &str, held: u16, done: impl Fn(&Player) -> bool) {
        for _ in 0..5000 {
            if done(self) {
                return;
            }
            self.tick(held);
            if self.app.frame_rate().is_none() {
                // Files are looked for on another thread, in real time.
                std::thread::sleep(Duration::from_millis(1));
            }
        }
        panic!("never: {what}; the screen says {:?}", self.app.view());
    }

    #[track_caller]
    fn menu(&self) -> Menu {
        match self.app.view() {
            Some(View::Menu(menu)) => menu,
            other => panic!("no menu but {other:?}"),
        }
    }

    /// Moves to the item labelled `label` and chooses it.
    #[track_caller]
    fn choose(&mut self, label: &str) {
        let items = self.menu().items;
        let wanted = items.iter().position(|item| item.label == label);
        let wanted = wanted.unwrap_or_else(|| panic!("no {label:?} in {items:?}"));
        while self.menu().selected != wanted {
            self.press(DOWN);
        }
        self.press(SHOT);
    }

    /// From the list of games into play.
    #[track_caller]
    fn play(&mut self) {
        self.choose("Test Core");
        self.choose("Play");
        self.until("play", 0, |p| p.app.view().is_none());
    }

    fn pause(&mut self) {
        self.until("the pause menu", CHORD, |p| p.app.view().is_some());
        assert_eq!(self.menu().title, "Paused");
    }
}

#[test]
fn the_first_start_asks_which_way_is_up() {
    let _serial = serial();
    let home = Home::new();
    let mut player = home.first_start();
    assert_eq!(player.menu().title, "Which way is up?");
    player.press(TURN_RIGHT);
    assert_eq!(player.app.turn(), Turn::Right);
    player.press(SHOT);
    assert_eq!(player.menu().title, "Games");
    drop(player);
    let player = home.first_start();
    assert_eq!(player.menu().title, "Games");
    assert_eq!(player.app.turn(), Turn::Right);
}

#[test]
fn a_game_without_its_rom_says_so_and_cannot_be_chosen() {
    let _serial = serial();
    let home = Home::new();
    let mut player = home.start();
    let menu = player.menu();
    let labels: Vec<&str> = menu.items.iter().map(|i| i.label.as_str()).collect();
    assert_eq!(labels, ["Test Core", "Settings", "Quit", "Gunbird"]);
    assert!(!menu.items[3].enabled);
    player.choose("Gunbird");
    assert_eq!(player.menu().title, "Games");
    assert!(!player.app.quitting());
    player.choose("Quit");
    assert!(player.app.quitting());
}

#[test]
fn a_run_records_itself_until_its_game_over() {
    let _serial = serial();
    let home = Home::new();
    let mut player = home.start();
    player.play();
    // Upright: the game's config turns it.
    let (width, height, rgb) = player.app.picture().unwrap();
    assert_eq!((width, height, rgb.len()), (232, 320, 232 * 320 * 3));
    let mut sound = Vec::new();
    player.tick(0);
    player.app.take_audio(&mut sound);
    assert!(!sound.is_empty());

    player.until("game over", SCORE, |p| p.app.view().is_some());
    let menu = player.menu();
    assert_eq!(menu.title, "Test Core");
    assert_eq!(menu.lines[0], "Next run: warm-up 2 of 3");
    assert!(
        menu.lines.iter().any(|l| l.ends_with("game over. Saved.")),
        "{:?}",
        menu.lines
    );
    assert!(player.app.picture().is_none());

    let recordings = home.recordings();
    assert_eq!(recordings.len(), 1);
    let meta = Recording::open(&recordings[0]).unwrap().meta;
    assert_eq!(meta.frames, player.frames, "every frame run is recorded");
    let log = runs::read(&home.setup.recordings.join("testcore/runs.tsv")).unwrap();
    assert_eq!(log.len(), 1);
    assert_eq!(log[0].frames, meta.frames);
    assert!(log[0].played);
    assert!(recordings[0].ends_with(&log[0].name));

    // Leaving unloads the core, so the replay can load its own.
    player.choose("Games");
    drop(player);
    assert_eq!(verify(&recordings[0], &home.paths()), Ok(meta.frames));
    // The next start is on the game played last, before any file is looked for.
    let player = home.first_start();
    let menu = player.menu();
    assert_eq!(menu.items[menu.selected].label, "Test Core");
    drop(player);
    // The time that counts is known before the game is loaded.
    let mut player = home.start();
    player.choose("Test Core");
    let line = &player.menu().lines[1];
    assert!(line.starts_with("Time that counts:"), "{line}");
}

#[test]
fn pausing_stops_the_game_and_a_run_can_be_ended_by_hand() {
    let _serial = serial();
    let home = Home::new();
    let mut player = home.start();
    player.play();
    for _ in 0..10 {
        player.tick(0);
    }
    player.pause();
    let frames = player.frames;
    assert!(player.menu().over_game && player.app.picture().is_some());
    assert!(player.app.frame_rate().is_none());
    // Turning the screen here changes nothing in the run.
    player.press(TURN_RIGHT);
    assert_eq!(player.app.turn(), Turn::Right);
    assert_eq!(player.frames, frames);

    // The shot that chose Continue isn't a shot in the game until pressed again.
    player.tick(SHOT);
    player.until("play goes on", SHOT, |p| p.app.view().is_none());
    player.tick(0);
    player.pause();
    player.choose("End the run");
    assert_eq!(player.menu().title, "Test Core");
    assert!(
        (player.menu().lines.iter()).any(|l| l.ends_with("ended by hand. Saved.")),
        "{:?}",
        player.menu().lines
    );
    assert_eq!(home.recordings().len(), 1);
    // Nothing was pressed in it, so it's no warm-up run.
    assert_eq!(player.menu().lines[0], "Next run: warm-up 1 of 3");
    let recording = Recording::open(&home.recordings()[0]).unwrap();
    assert_eq!(recording.meta.frames, player.frames);
}

#[test]
fn a_run_left_before_it_began_leaves_nothing() {
    let _serial = serial();
    let home = Home::new();
    let mut player = home.start();
    player.choose("Test Core");
    player.choose("Play");
    player.until("the countdown", 0, |p| p.app.frame_rate().is_some());
    player.app.set_focus(false);
    player.app.set_focus(true);
    player.choose("Start a new run");
    player.until("play", 0, |p| p.app.view().is_none());
    assert_eq!(home.recordings().len(), 1, "only the new run's");
    for _ in 0..5 {
        player.tick(SCORE);
    }
    // However the program ends, the run is whole.
    let frames = player.frames;
    drop(player);
    let recordings = home.recordings();
    assert_eq!(recordings.len(), 1);
    assert_eq!(verify(&recordings[0], &home.paths()), Ok(frames));
}

#[test]
fn a_run_that_cannot_be_recorded_does_not_start() {
    let _serial = serial();
    let home = Home::new();
    std::fs::write(home.dir.join("recordings"), "in the way").unwrap();
    let mut player = home.start();
    player.choose("Test Core");
    player.choose("Play");
    player.until(
        "the error",
        0,
        |p| matches!(p.app.view(), Some(View::Menu(menu)) if menu.title == "Something went wrong"),
    );
    assert_eq!(player.frames, 0);
    player.press(BACK);
    assert_eq!(player.menu().title, "Test Core");
}

#[test]
fn settings_change_and_stay() {
    let _serial = serial();
    let home = Home::new();
    let mut player = home.start();
    player.choose("Settings");
    player.press(SHOT); // upright games
    player.press(DOWN);
    player.press(1 << RetroButton::Left as u16); // wide games
    player.press(BACK);
    assert_eq!(player.menu().title, "Games");
    let saved = Remembered::load(&home.remembered());
    assert_eq!(saved.turn(Kind::Vertical), Turn::Right);
    assert_eq!(saved.turn(Kind::Horizontal), Turn::Left);
}

/// A controller without a layout.
fn odd_pad(held: &[u32]) -> Pad {
    Pad {
        id: 9,
        model: "Odd Pad 1234:5678".into(),
        state: PadState {
            held: held.iter().copied().map(Input::Button).collect(),
            ..PadState::default()
        },
        usual: layout([]),
    }
}

/// An Xbox-style controller in XInput's slot `slot`, with these of its buttons held.
fn xbox(slot: usize, buttons: u16) -> Pad {
    Pad {
        id: slot,
        model: "XInput".into(),
        state: xinput::state(buttons, (0, 0), (0, 0), (0, 0)),
        usual: xinput::default_layout(),
    }
}
/// `XINPUT_GAMEPAD`'s bits for the d-pad's left and the lower button.
const XBOX_LEFT: u16 = 1 << 2;
const XBOX_SHOT: u16 = 1 << 12;

/// A controller the system has no names for opens the setup by itself, and works after it.
#[test]
fn an_unknown_controller_is_set_up_on_the_screen() {
    let _serial = serial();
    let home = Home::new();
    let mut player = home.start();
    let pad = |held: &[u32]| odd_pad(held);
    let press = |player: &mut Player, button: u32| {
        player.pads = vec![pad(&[button])];
        player.tick(0);
        player.pads = vec![pad(&[])];
        player.tick(0);
    };
    player.pads = vec![pad(&[])];
    player.tick(0);
    press(&mut player, 40);
    assert_eq!(player.menu().title, "Buttons");
    for button in 40..48 {
        press(&mut player, button);
    }
    assert_eq!(player.menu().title, "Games");
    press(&mut player, 40); // shot
    assert_eq!(player.menu().title, "Test Core");
    press(&mut player, 41); // bomb: back
    assert_eq!(player.menu().title, "Games");
    // And after a restart.
    drop(player);
    let mut player = home.start();
    player.pads = vec![pad(&[])];
    player.tick(0);
    press(&mut player, 40);
    assert_eq!(player.menu().title, "Test Core");
}

/// A controller that drops out stops play, and what it held means nothing: not Select let go
/// (another try), nor a press when it's back.
#[test]
fn a_controller_that_drops_out_pauses() {
    let _serial = serial();
    let home = Home::new();
    let mut player = home.start();
    let pad = |buttons: &[RetroButton]| Pad {
        id: 0,
        model: "Pad".into(),
        state: PadState {
            held: buttons.iter().map(|b| Input::Button(*b as u32)).collect(),
            ..PadState::default()
        },
        usual: layout([RetroButton::Select, RetroButton::B].map(|b| (b, Input::Button(b as u32)))),
    };
    player.pads = vec![pad(&[])];
    player.tick(0);
    player.play();
    player.pads = vec![pad(&[RetroButton::Select])];
    player.tick(0);
    player.pads.clear();
    player.tick(0);
    assert_eq!(player.menu().title, "Paused");
    // It comes back with the confirming button down.
    player.pads = vec![pad(&[RetroButton::B])];
    player.tick(0);
    assert_eq!(player.menu().title, "Paused");
    player.pads = vec![pad(&[])];
    player.tick(0);
    player.pads = vec![pad(&[RetroButton::B])];
    player.tick(0);
    player.pads = vec![pad(&[])];
    player.until("play goes on", 0, |p| p.app.view().is_none());
}

/// Tries start from the spot's savestate, each in a recording that names it, apart from the
/// runs; Select alone starts the next one at once.
#[test]
fn practice_tries_again_on_select() {
    let _serial = serial();
    let home = Home::new();
    let dir = home.setup.practice.join("testcore");
    std::fs::create_dir_all(&dir).unwrap();
    std::fs::write(dir.join("list.txt"), "The start\nThe hard part\n").unwrap();
    {
        let mut core = load_testcore(&testcore_game(), Some(&home.dir.join("roms/testcore.gthc")));
        std::fs::write(dir.join("01.state"), core.serialize().unwrap()).unwrap();
        core.run_frames(50, 0);
        std::fs::write(dir.join("02.state"), core.serialize().unwrap()).unwrap();
    }
    let mut player = home.start();
    player.choose("Test Core");
    player.choose("Practice");
    player.choose("Back");
    assert_eq!(player.menu().title, "Test Core");
    player.choose("Practice");
    player.choose("The hard part");
    // The spot can be seen before it starts.
    player.until("the countdown", 0, |p| p.app.frame_rate().is_some());
    assert!(player.picture);
    let (_, _, rgb) = player.app.picture().unwrap();
    assert!(rgb.iter().any(|byte| *byte != 0), "black");
    player.until("play", 0, |p| p.app.view().is_none());
    let select = 1 << RetroButton::Select as u16;
    let mut lengths = Vec::new();
    for _ in 0..2 {
        player.frames = 0;
        for _ in 0..20 {
            player.tick(SHOT);
        }
        player.tick(SHOT | select);
        lengths.push(player.frames);
        player.tick(SHOT); // Select let go: the next try
        assert!(player.app.view().is_none(), "no menu in between");
    }
    player.frames = 0;
    player.tick(SHOT);
    player.pause();
    lengths.push(player.frames);
    player.choose("End practice");
    let menu = player.menu();
    assert_eq!(menu.items[menu.selected].label, "The hard part");
    player.press(BACK);
    assert!(player.menu().lines.contains(&"3 tries saved.".into()));
    assert_eq!(player.menu().lines[0], "Next run: warm-up 1 of 3", "no run");
    drop(player);

    assert_eq!(home.recordings(), Vec::<std::path::PathBuf>::new());
    let tries = home.recordings_in("practice/testcore");
    assert_eq!(tries.len(), 3);
    let mut found = Vec::new();
    for dir in &tries {
        let meta = Recording::open(dir).unwrap().meta;
        assert_eq!(meta.practice.unwrap().spot, "The hard part");
        assert_eq!(verify(dir, &home.paths()), Ok(meta.frames));
        found.push(meta.frames);
    }
    found.sort_unstable();
    lengths.sort_unstable();
    assert_eq!(found, lengths);
}

/// The Mac is asked for nothing from a run's start to its end, and for everything after it.
#[test]
fn uploads_wait_for_the_end_of_a_run() {
    struct Slow(Arc<AtomicU32>, Receiver<()>);
    impl Ask for Slow {
        fn ask(&mut self, _: &Request) -> Result<(u16, Vec<u8>), String> {
            if self.0.fetch_add(1, Ordering::SeqCst) == 0 {
                self.1.recv().unwrap();
            }
            Ok((200, br#"{"status": "verified"}"#.to_vec()))
        }
    }
    let _serial = serial();
    let home = Home::new();
    for name in ["a", "b"] {
        let dir = (home.setup.recordings).join(format!("testcore/{name}.gthrec"));
        std::fs::create_dir_all(&dir).unwrap();
        for file in RECORDING_FILES {
            std::fs::write(dir.join(file), name).unwrap();
        }
    }
    let mut player = home.start();
    let requests = Arc::new(AtomicU32::new(0));
    let (answer, wait) = channel();
    let uploads = Uploads::with(
        Slow(requests.clone(), wait),
        "mac".into(),
        home.setup.recordings.clone(),
        home.dir.join("uploads.toml"),
    );
    player.app.set_uploads(uploads.unwrap());
    let sent = |count| requests.load(Ordering::SeqCst) == count;
    let soon = || std::thread::sleep(Duration::from_millis(50));
    player.until("the first request", 0, |_| sent(1));
    player.pads = vec![xbox(0, 0)];
    player.tick(0);
    player.play();
    answer.send(()).unwrap();
    soon();
    player.tick(SCORE);
    assert!(sent(1), "sent in play");
    // The pause menu is part of it, and so is the button setup opened over it.
    for held in [&[][..], &[3], &[]] {
        player.pads = vec![odd_pad(held)];
        player.tick(0);
        soon();
    }
    assert_eq!(player.menu().title, "Buttons");
    assert!(sent(1), "sent in a pause");
    player.press(BACK);
    player.choose("End the run");
    player.until("all are checked", 0, |player| {
        (player.menu().lines.iter()).any(|line| line == "mac: 3 checked")
    });
    assert!(sent(3));
}

/// Something heavy running beside it is said before play, and no longer once it's over.
#[test]
fn a_running_job_is_a_warning() {
    let _serial = serial();
    let home = Home::new();
    let job = home.dir.join("jobs/train");
    std::fs::create_dir_all(&job).unwrap();
    let mut player = home.start();
    player.choose("Test Core");
    let warned = |player: &Player| {
        let lines = player.menu().lines;
        lines.iter().any(|line| line.contains("busy with train"))
    };
    assert!(warned(&player));
    std::fs::remove_dir(&job).unwrap();
    player.until("the job is over", 0, |player| !warned(player));
}

/// A display mode that shows nothing must undo itself, and one that works is kept.
#[test]
fn a_display_mode_is_kept_only_when_confirmed() {
    let _serial = serial();
    let home = Home::new();
    let mode = |millihertz| Mode {
        width: 3840,
        height: 2160,
        millihertz,
    };
    let offered = vec![mode(120_000), mode(60_000)];
    let mut player = home.start();
    player.choose("Settings");
    player.choose("Screen refresh");
    assert_eq!(player.menu().title, "Settings", "nothing to choose from");
    player.app.set_modes(offered.clone());
    player.choose("Screen refresh");
    player.choose("120 Hz");
    assert_eq!(player.app.mode(), Some(mode(120_000)));
    let until = player.now + TRY_MODE;
    // A controller without a layout can't open its setup now, which would hold up the way back.
    for held in [&[][..], &[3], &[]] {
        player.pads = vec![odd_pad(held)];
        player.tick(0);
    }
    assert_eq!(player.menu().title, "Is the picture good?");
    player.pads.clear();
    // Nobody presses a button, then someone does without looking.
    while player.now < until {
        player.tick(0);
    }
    player.tick(0);
    assert_eq!(player.app.mode(), None);
    player.choose("120 Hz");
    player.press(SHOT);
    assert_eq!(player.app.mode(), None);
    player.choose("120 Hz");
    player.choose("Keep 120 Hz");
    assert_eq!(player.menu().title, "Settings");
    drop(player);

    let mut player = home.start();
    assert_eq!(player.app.mode(), None, "not on another screen");
    player.app.set_modes(offered);
    assert_eq!(player.app.mode(), Some(mode(120_000)));
    player.choose("Settings");
    player.choose("Screen refresh");
    player.choose("As Windows has it");
    assert_eq!(player.app.mode(), None);
}

/// A refusal leaves the player running in the mode there was, on trial and at a start.
#[test]
fn a_display_mode_the_screen_refuses_is_left_alone() {
    let _serial = serial();
    let home = Home::new();
    let mode = |millihertz| Mode {
        width: 3840,
        height: 2160,
        millihertz,
    };
    let (fast, usual) = (mode(120_000), mode(60_000));
    let mut player = home.start();
    player.app.set_modes(vec![fast, usual]);
    player.choose("Settings");
    player.choose("Screen refresh");
    player.choose("60 Hz");
    player.choose("Keep 60 Hz");
    player.choose("Screen refresh");
    player.choose("120 Hz");
    player.app.refuse_mode(fast);
    assert_eq!(player.app.mode(), Some(usual), "the one kept before");
    let menu = player.menu();
    assert_eq!(menu.title, "Screen refresh");
    assert_eq!(menu.lines[1], "The screen refused 120 Hz.");
    assert!(menu.items.iter().all(|item| item.label != "120 Hz"));

    // The one kept is refused too, as at a start with another cable.
    player.app.refuse_mode(usual);
    assert_eq!(player.app.mode(), None);
    player.press(BACK);
    assert_eq!(player.menu().title, "Settings");
    player.press(BACK);
    player.play();
    player.app.refuse_mode(usual);
    player.tick(0);
    assert!(player.app.view().is_none(), "play goes on");
    drop(player);
    let mut player = home.start();
    player.app.set_modes(vec![fast, usual]);
    assert_eq!(player.app.mode(), Some(usual), "tried again at a start");

    // Another screen, in the middle of a trial.
    player.choose("Settings");
    player.choose("Screen refresh");
    player.choose("120 Hz");
    player.app.set_modes(vec![mode(144_000)]);
    assert_eq!(player.app.mode(), None);
    assert_eq!(player.menu().title, "Screen refresh");
    assert_eq!(player.menu().items.len(), 2);
}

#[test]
fn an_update_quits_first_and_a_failed_one_is_told_once() {
    let _serial = serial();
    let home = Home::new();
    let mut player = home.start();
    player.choose("Settings");
    player.choose("Update");
    assert_eq!(player.menu().title, "Settings", "nothing to update with");
    player.app.set_updatable();
    player.choose("Update");
    assert!(!player.app.quitting());
    player.choose("Update now");
    assert!(player.app.quitting() && player.app.updating());
    drop(player);

    let error = home.dir.join("update-error.txt");
    std::fs::write(&error, "no network\r\n").unwrap();
    let mut player = home.first_start();
    assert!(player.menu().lines[0].ends_with("no network"));
    player.press(SHOT);
    assert_eq!(player.menu().title, "Games");
    assert!(!error.exists());
}

/// A controller without a layout picked up in the pause menu is set up there, and the run goes
/// on or ends as it would have.
#[test]
fn setup_over_a_paused_run_goes_back_to_it() {
    let _serial = serial();
    let home = Home::new();
    let mut player = home.start();
    player.pads = vec![xbox(0, 0)];
    player.tick(0);
    player.play();
    for _ in 0..50 {
        player.tick(SCORE);
    }
    // The controller dies, and another is picked up.
    player.pads = vec![odd_pad(&[])];
    player.tick(0);
    assert_eq!(player.menu().title, "Paused");
    for button in [3, 40, 41, 42, 43, 44, 45, 46, 47] {
        assert!(player.app.picture().is_some() == (button == 3));
        player.pads = vec![odd_pad(&[button])];
        player.tick(0);
        // The window's side hid the game with the setup, and has to be told it's back.
        let back = button == 47 && player.app.picture().is_some();
        assert_eq!(player.picture, back);
        player.pads = vec![odd_pad(&[])];
        player.tick(0);
    }
    assert_eq!(player.menu().title, "Paused");
    player.choose("End the run");
    assert_eq!(player.menu().title, "Test Core");
    drop(player);
    let recordings = home.recordings();
    assert_eq!(recordings.len(), 1);
    assert_eq!(verify(&recordings[0], &home.paths()), Ok(50));
    let log = home.setup.recordings.join("testcore/runs.tsv");
    assert_eq!(runs::read(&log).unwrap().len(), 1);
}

#[test]
fn setup_on_the_first_start_goes_back_to_the_first_question() {
    let _serial = serial();
    let home = Home::new();
    let mut player = home.first_start();
    for button in [None, Some(3), None, Some(40), None] {
        player.pads = vec![odd_pad(button.as_slice())];
        player.tick(0);
    }
    assert_eq!(player.menu().title, "Buttons");
    player.press(BACK); // the keyboard can always leave
    assert_eq!(player.menu().title, "Which way is up?");
    // Alone, the controller gets another chance.
    player.pads = vec![odd_pad(&[3])];
    player.tick(0);
    assert_eq!(player.menu().title, "Buttons");
}

/// XInput's controllers are all of one model: the one that asked answers, and can leave.
#[test]
fn the_second_controller_of_a_model_can_be_set_up() {
    let _serial = serial();
    let home = Home::new();
    let mut player = home.start();
    let second = |player: &mut Player, buttons| {
        player.pads = vec![xbox(0, 0), xbox(1, buttons)];
        player.tick(0);
        player.pads = vec![xbox(0, 0), xbox(1, 0)];
        player.tick(0);
    };
    second(&mut player, 0);
    player.choose("Settings");
    while !player.menu().items[player.menu().selected]
        .label
        .contains("Buttons")
    {
        player.press(DOWN);
    }
    second(&mut player, XBOX_SHOT);
    assert!(player.menu().lines[0].ends_with("Shot"));
    second(&mut player, XBOX_SHOT);
    assert!(player.menu().lines[0].ends_with("Bomb"));
    second(&mut player, XBOX_LEFT);
    second(&mut player, XBOX_LEFT);
    assert_eq!(player.menu().title, "Settings");
}

/// A device that isn't a controller, with a switch that stays on, beside one that is.
#[test]
fn a_device_with_a_switch_leaves_the_menus_alone() {
    let _serial = serial();
    let home = Home::new();
    let mut player = home.start();
    let both = |player: &mut Player, switch: &[u32], buttons| {
        player.pads = vec![odd_pad(switch), xbox(0, buttons)];
        player.tick(0);
    };
    both(&mut player, &[5], 0);
    both(&mut player, &[5], 0);
    assert_eq!(player.menu().title, "Games", "on from the start");
    both(&mut player, &[], 0);
    both(&mut player, &[5], 0);
    assert_eq!(player.menu().title, "Buttons");
    player.now += SETUP_WAITS;
    both(&mut player, &[5], 0);
    assert_eq!(player.menu().title, "Games", "nobody answered");
    for _ in 0..3 {
        both(&mut player, &[], 0);
        both(&mut player, &[5], 0);
        assert_eq!(player.menu().title, "Games", "left once");
    }
    // Unplugged and back, it's asked about again: while it isn't set up, and after it was left.
    for _ in 0..2 {
        player.pads = vec![xbox(0, 0)];
        player.tick(0);
        assert_eq!(player.menu().title, "Games");
        both(&mut player, &[], 0);
        both(&mut player, &[5], 0);
        assert_eq!(player.menu().title, "Buttons");
    }
    both(&mut player, &[5], XBOX_SHOT);
    player.now += SETUP_WAITS;
    both(&mut player, &[5], 0);
    both(&mut player, &[5], XBOX_SHOT);
    assert_eq!(player.menu().title, "Test Core");
}

/// Another program in front for a moment, as a message of Windows' may be: what is pressed there
/// does nothing here, and the run goes on whole.
#[test]
fn without_the_focus_nothing_pressed_counts() {
    let _serial = serial();
    let home = Home::new();
    let mut player = home.start();
    player.pads = vec![xbox(0, 0)];
    player.tick(0);
    player.play();
    for _ in 0..50 {
        player.tick(SCORE);
    }
    player.app.set_focus(false);
    assert_eq!(player.menu().title, "Paused");
    let turn = player.app.turn();
    for _ in 0..100 {
        for (buttons, keys) in [(XBOX_SHOT, 0), (0, TURN_RIGHT), (0xfff0, SHOT), (0, 0)] {
            player.pads = vec![xbox(0, buttons)];
            player.tick(keys);
        }
        for held in [&[][..], &[3]] {
            player.pads = vec![xbox(0, 0), odd_pad(held)];
            player.tick(0);
        }
    }
    assert_eq!(player.menu().title, "Paused");
    assert!(player.menu().hint.contains("Another program"));
    assert_eq!(player.app.turn(), turn);
    // Still held as the focus comes back: that press was the other program's.
    player.pads = vec![xbox(0, XBOX_SHOT)];
    player.tick(0);
    player.app.set_focus(true);
    player.tick(0);
    player.tick(0);
    assert_eq!(player.menu().title, "Paused");
    assert!(!player.menu().hint.contains("Another program"));
    player.pads = vec![xbox(0, 0)];
    player.tick(0);
    player.choose("Continue");
    player.until("play goes on", 0, |p| p.app.view().is_none());
    player.tick(SCORE);
    let frames = player.frames;
    player.pause();
    player.choose("End the run");
    drop(player);
    let recordings = home.recordings();
    assert_eq!(recordings.len(), 1);
    assert_eq!(verify(&recordings[0], &home.paths()), Ok(frames));
}

/// Gone and back between two steps, as while a game loads: a button that went down meanwhile
/// wasn't meant for the player.
#[test]
fn a_press_while_the_focus_blinks_counts_for_nothing() {
    let _serial = serial();
    let home = Home::new();
    let mut player = home.start();
    let blink = |player: &mut Player, pads: Vec<Pad>, keys| {
        player.app.set_focus(false);
        player.app.set_focus(true);
        player.pads = pads;
        player.tick(keys);
        player.tick(keys);
    };
    player.pads = vec![xbox(0, 0), odd_pad(&[])];
    player.tick(0);
    blink(&mut player, vec![xbox(0, 0), odd_pad(&[3])], 0);
    assert_eq!(player.menu().title, "Games", "no setup");
    player.pads = vec![xbox(0, 0)];
    player.tick(0);
    player.play();
    blink(&mut player, vec![xbox(0, XBOX_SHOT)], 0);
    assert_eq!(player.menu().title, "Paused");
    // With the setup open, the keyboard's back key doesn't leave it either.
    for held in [&[][..], &[3], &[]] {
        player.pads = vec![odd_pad(held)];
        player.tick(0);
    }
    assert_eq!(player.menu().title, "Buttons");
    blink(&mut player, vec![odd_pad(&[])], BACK);
    assert_eq!(player.menu().title, "Buttons");
}

#[test]
fn a_run_that_starts_without_the_focus_waits() {
    let _serial = serial();
    let home = Home::new();
    let mut player = home.start();
    player.choose("Test Core");
    player.choose("Play");
    player.app.set_focus(false);
    for _ in 0..200 {
        player.tick(0);
    }
    assert_eq!(player.menu().title, "Paused");
    assert_eq!(player.frames, 0);
}

/// The setup too is left as it is.
#[test]
fn setup_waits_for_the_focus() {
    let _serial = serial();
    let home = Home::new();
    let mut player = home.start();
    for held in [&[][..], &[3], &[]] {
        player.pads = vec![odd_pad(held)];
        player.tick(0);
    }
    player.app.set_focus(false);
    player.pads = vec![odd_pad(&[40])];
    player.tick(0);
    player.now += SETUP_WAITS;
    player.tick(0);
    player.app.set_focus(true);
    player.tick(0);
    player.tick(0);
    assert!(
        player.menu().lines[0].ends_with("Shot"),
        "{:?}",
        player.menu()
    );
}
