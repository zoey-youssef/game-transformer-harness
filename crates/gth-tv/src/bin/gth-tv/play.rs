//! The thread that plays: it reads the controllers, steps the [`App`] and presents, each game
//! frame when the [`Pacer`] says. The window's thread only passes on what happens to the
//! window, so nothing Windows does with it holds up a frame.

use std::sync::mpsc::{Receiver, TryRecvError, channel};
use std::time::{Duration, SystemTime, UNIX_EPOCH};

use gth_play::sound::Sound;
use gth_tv::app::{App, Tick};
use gth_tv::drive::Drive;
use gth_tv::lag::{Cushion, Lag};
use gth_tv::pacer::{Pacer, RefreshClock};
use gth_tv::setup::Mode;
use gth_tv::view::{Item, Menu, View};

use winit::event_loop::EventLoopProxy;

use crate::Event;
use crate::pads::Pads;
use crate::screen::Screen;
use crate::system;

/// What the window's thread passes on.
#[derive(Debug, Clone)]
pub enum Message {
    /// The window's size, and the screen's refresh period in seconds.
    Resized((u32, u32), f64),
    /// The buttons held on the keyboard.
    Keys(u16),
    /// Whether the window has the focus.
    Focused(bool),
    /// The window is on another screen, in the desktop's mode, with these to choose from.
    Modes(Vec<Mode>),
    /// The screen didn't change to this mode.
    Refused(Mode),
    Close,
}

/// A menu's frame: menus have no need of the pacer.
const MENU_FRAME: f64 = 1.0 / 60.0;

/// How long to wait before trying the sound device again.
const SOUND_AGAIN: f64 = 2.0;

struct Player {
    screen: Screen,
    messages: Receiver<Message>,
    window: EventLoopProxy<Event>,
    pads: Pads,
    keys: u16,
    /// Buttons from a file instead.
    drive: Option<Drive>,
    clock: RefreshClock,
    lag: Lag,
    period: f64,
    closing: bool,
    focus: bool,
    /// The focus was lost since the last step, even if it's back.
    unfocused: bool,
    /// From the window's side, for the app.
    modes: Option<Vec<Mode>>,
    refused: Option<Mode>,
}

/// Plays until the player quits or the window closes; true if it's to update. `app` is the reason
/// instead when the player's files are wrong: there's no one at a keyboard to read it elsewhere.
pub fn run(
    screen: Screen,
    period: f64,
    (messages, window): (Receiver<Message>, EventLoopProxy<Event>),
    app: Result<App, String>,
    drive: Option<Drive>,
) -> Result<bool, String> {
    system::prepare_thread();
    let mut player = Player {
        screen,
        messages,
        window,
        pads: Pads::new(),
        keys: 0,
        drive,
        clock: RefreshClock::new(period),
        lag: Lag::default(),
        period,
        closing: false,
        focus: true,
        unfocused: false,
        modes: None,
        refused: None,
    };
    match app {
        Ok(app) => player.play(app),
        Err(error) => {
            player.explain(&error);
            Err(error)
        }
    }
}

impl Player {
    fn play(&mut self, mut app: App) -> Result<bool, String> {
        let mut sound = Speaker::default();
        // The pacer and its frame rate.
        let mut pacer: Option<(Pacer, f64)> = None;
        let mut resting = true;
        let mut mode = None;
        let mut next_menu = system::now();
        while !app.quitting() && !self.closing {
            self.messages();
            if std::mem::take(&mut self.unfocused) {
                app.set_focus(false);
            }
            app.set_focus(self.focus);
            if let Some(modes) = self.modes.take() {
                app.set_modes(modes);
                mode = None;
            }
            if let Some(refused) = self.refused.take() {
                app.refuse_mode(refused);
            }
            let Some(fps) = app.frame_rate() else {
                if !resting {
                    resting = true;
                    sound.rest();
                    app.set_report(self.report(&sound));
                    crate::log(&self.report(&sound).join("; "));
                }
                wait_until(next_menu);
                let now = system::now();
                next_menu = now + MENU_FRAME;
                let tick = self.tick(&mut app, now);
                if mode != app.mode() {
                    mode = app.mode();
                    // The loop outlives this thread.
                    let _ = self.window.send_event(Event::Mode(mode));
                }
                self.screen.show(&app, tick.picture);
                continue;
            };
            if pacer.as_ref().is_none_or(|(_, rate)| *rate != fps) {
                pacer = Some((Pacer::new(1.0 / fps, system::now()), fps));
            }
            let (pacer, _) = pacer.as_mut().expect("just set");
            if std::mem::take(&mut resting) {
                pacer.resume(system::now());
            }

            self.look_at_screen(pacer);
            wait_until(pacer.next_start(self.clock.refresh()));
            let started = system::now();
            let refresh = self.clock.refresh();
            let target = pacer.started(refresh, started);
            let tick = self.tick(&mut app, started);
            let mut held = 0.0;
            if let (Some(refresh), Some(target)) = (refresh, target) {
                let until = Pacer::hold_until(refresh, target);
                held = (until - system::now()).max(0.0);
                wait_until(until);
            }
            if let Some(present) = self.screen.show(&app, tick.picture) {
                let work = system::now() - started - held;
                pacer.presented(present, started, target, work);
            }
            sound.play(&mut app, tick.ran, started);
        }
        crate::log(&self.report(&sound).join("; "));
        app.close()?;
        Ok(app.updating())
    }

    /// Shows `error` until a button is pressed.
    fn explain(&mut self, error: &str) {
        let menu = Menu {
            title: "gth-tv can't start".into(),
            lines: vec![error.to_owned()],
            items: vec![Item::new("Quit")],
            hint: "Any button: quit".into(),
            ..Menu::default()
        };
        // No layouts without the player's files: any button does, once those held as this opens
        // are let go.
        let mut released = false;
        while !self.closing {
            self.messages();
            self.screen.show_menu(View::Menu(menu.clone()));
            let now = system::now();
            let held = match &mut self.drive {
                Some(drive) => drive.next_step().is_none_or(|mask| mask != 0),
                None => {
                    let pads = self.pads.read(now);
                    self.keys != 0 || pads.iter().any(|pad| !pad.state.held.is_empty())
                }
            };
            if held && released && self.focus {
                return;
            }
            released = self.focus && (released || !held);
            wait_until(now + MENU_FRAME);
        }
    }

    fn messages(&mut self) {
        loop {
            match self.messages.try_recv() {
                Ok(Message::Resized(size, period)) => {
                    self.screen.resize(size);
                    if period != self.period {
                        self.period = period;
                        self.clock = RefreshClock::new(period);
                    }
                }
                Ok(Message::Keys(keys)) => self.keys = keys,
                // Buttons from a file are meant for the player wherever the focus is.
                Ok(Message::Focused(focus)) if self.drive.is_none() => {
                    self.focus = focus;
                    self.unfocused |= !focus;
                }
                Ok(Message::Focused(_)) => {}
                Ok(Message::Modes(modes)) => {
                    self.modes = Some(modes);
                    self.refused = None; // another screen's
                }
                Ok(Message::Refused(mode)) => self.refused = Some(mode),
                Ok(Message::Close) | Err(TryRecvError::Disconnected) => {
                    self.closing = true;
                    return;
                }
                Err(TryRecvError::Empty) => return,
            }
        }
    }

    /// Reads the controllers and steps the app.
    fn tick(&mut self, app: &mut App, now: f64) -> Tick {
        let time = Duration::from_secs_f64(now);
        let Some(drive) = &mut self.drive else {
            return app.tick(time, unix_now(), self.pads.read(now), self.keys);
        };
        let held = drive.next_step();
        self.closing |= held.is_none();
        app.tick(time, unix_now(), &[], held.unwrap_or(0))
    }

    /// Takes in what the screen showed since the last frame.
    fn look_at_screen(&mut self, pacer: &mut Pacer) {
        let Some(shown) = system::shown(self.screen.surface()) else {
            return;
        };
        let (count, time) = shown.refresh;
        self.clock.sample(count, time);
        let Some(refresh) = self.clock.refresh() else {
            return;
        };
        let at = time - f64::from(shown.refreshes_ago) * refresh.period;
        if let Some(shown) = pacer.shown(shown.present, at, refresh.period) {
            self.lag.add(shown);
        }
    }

    fn report(&self, sound: &Speaker) -> Vec<String> {
        let (width, height) = self.screen.size();
        vec![
            format!(
                "Screen: {width} × {height}, {:.2} Hz ({:?})",
                1.0 / self.clock.refresh().map_or(self.period, |r| r.period),
                self.screen.present_mode(),
            ),
            format!("Button to screen: {}", self.lag),
            format!(
                "Sound: {:.0} ms ahead, {} gaps",
                sound.cushion.seconds() * 1e3,
                sound.cushion.gaps()
            ),
        ]
    }
}

/// The sound device, opened when there's something to play and again when it goes away (a TV
/// that is switched off takes its own along). Opening and closing one may take longer than a
/// frame, so threads of their own do it.
#[derive(Default)]
struct Speaker {
    open: Option<(Sound, f64)>,
    /// One being opened, and for which rate.
    opening: Option<(Receiver<Result<Sound, String>>, f64)>,
    cushion: Cushion,
    /// The device is playing.
    running: bool,
    next_try: f64,
    samples: Vec<i16>,
}

impl Speaker {
    /// Takes the frame's samples from the game and plays them. A step without a frame (`ran`)
    /// stops the device.
    fn play(&mut self, app: &mut App, ran: bool, now: f64) {
        if !ran {
            self.rest();
        }
        let Some(rate) = app.sample_rate() else {
            return;
        };
        if (self.open.as_ref()).is_some_and(|(sound, at)| sound.failed() || *at != rate) {
            let old = self.open.take();
            std::thread::spawn(move || drop(old));
            self.running = false;
        }
        if let Some((opened, at)) = &self.opening {
            match opened.try_recv() {
                Ok(Ok(sound)) => {
                    self.cushion.reopened();
                    self.open = Some((sound, *at));
                    self.opening = None;
                }
                Ok(Err(error)) => {
                    crate::log(&format!("no sound: {error}"));
                    self.opening = None;
                }
                Err(TryRecvError::Empty) => {}
                Err(TryRecvError::Disconnected) => self.opening = None,
            }
        } else if self.open.is_none() && now >= self.next_try {
            self.next_try = now + SOUND_AGAIN;
            let (send, opened) = channel();
            let target = self.cushion.seconds();
            std::thread::spawn(move || {
                // Nobody waits for it once the player has quit.
                let _ = send.send(Sound::open(rate, target));
            });
            self.opening = Some((opened, rate));
        }
        self.samples.clear();
        app.take_audio(&mut self.samples);
        let Some((sound, _)) = &mut self.open else {
            return;
        };
        if !ran {
            return;
        }
        if !std::mem::replace(&mut self.running, true) {
            sound.prime();
            sound.set_paused(false);
        }
        sound.push(&self.samples);
        if let Some(target) = self.cushion.look(sound.underruns(), now) {
            sound.set_target(target);
        }
    }

    fn rest(&mut self) {
        if std::mem::take(&mut self.running)
            && let Some((sound, _)) = &mut self.open
        {
            sound.set_paused(true);
        }
    }
}

/// Sleeps until shortly before `time`, as the system wakes a thread up to a millisecond late,
/// and spins the rest.
fn wait_until(time: f64) {
    const SPIN: f64 = 0.001;
    loop {
        let left = time - system::now();
        if left <= 0.0 {
            return;
        }
        if left > SPIN {
            std::thread::sleep(Duration::from_secs_f64(left - SPIN));
        } else {
            std::hint::spin_loop();
        }
    }
}

fn unix_now() -> u64 {
    (SystemTime::now().duration_since(UNIX_EPOCH)).map_or(0, |since| since.as_secs())
}
