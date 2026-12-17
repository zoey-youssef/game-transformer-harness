//! The whole player but its window, played on the test core with buttons and a clock of the
//! test's own (docs/tv.md, "Tests").

mod home;

use std::time::Duration;

use gth_config::RetroButton;
use gth_play::game::verify;
use gth_record::Recording;
use gth_test_support::serial;
use gth_tv::app::App;
use gth_tv::picture::Turn;
use gth_tv::runs;
use gth_tv::setup::{Kind, Remembered};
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
                    .any(|i| i.label == "Testcore" && i.enabled)
        });
        player
    }

    fn first_start(&self) -> Player {
        Player {
            app: App::new(self.setup.clone(), self.remembered()).unwrap(),
            now: Duration::ZERO,
            frames: 0,
        }
    }
}

struct Player {
    app: App,
    now: Duration,
    /// Game frames run.
    frames: u64,
}

impl Player {
    const UNIX: u64 = 1_800_000_000;

    /// One tick at 60 a second.
    fn tick(&mut self, held: u16) {
        self.now += Duration::from_micros(16_667);
        let unix = Player::UNIX + self.now.as_secs();
        self.frames += u64::from(self.app.tick(self.now, unix, held).ran);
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
        self.choose("Testcore");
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
    assert_eq!(labels, ["Testcore", "Settings", "Quit", "Gunbird"]);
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
    assert_eq!(menu.title, "Testcore");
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
    assert_eq!(menu.items[menu.selected].label, "Testcore");
    drop(player);
    // The time that counts is known before the game is loaded.
    let mut player = home.start();
    player.choose("Testcore");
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
    assert_eq!(player.menu().title, "Testcore");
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
    player.choose("Testcore");
    player.choose("Play");
    player.until("the countdown", 0, |p| p.app.frame_rate().is_some());
    player.app.pause();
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
    player.choose("Testcore");
    player.choose("Play");
    player.until(
        "the error",
        0,
        |p| matches!(p.app.view(), Some(View::Menu(menu)) if menu.title == "Something went wrong"),
    );
    assert_eq!(player.frames, 0);
    player.press(BACK);
    assert_eq!(player.menu().title, "Testcore");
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
