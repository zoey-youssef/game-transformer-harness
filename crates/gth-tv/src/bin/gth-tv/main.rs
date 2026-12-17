//! The TV player's program (docs/tv.md): the full-screen window, and the thread that plays
//! behind it. What it decides is in the library.

// No console window beside the player; `gth-tv.log` has what it would say.
#![cfg_attr(windows, windows_subsystem = "windows")]

mod pads;
mod play;
mod screen;
mod system;

use std::fs::{File, OpenOptions, TryLockError};
use std::io::Write as _;
use std::path::{Path, PathBuf};
use std::process::ExitCode;
use std::sync::mpsc::{Sender, channel};
use std::sync::{Arc, Mutex, OnceLock};
use std::thread::JoinHandle;

use gth_config::RetroButton;
use gth_play::input::clean_opposites;
use gth_tv::app::App;
use gth_tv::cores;
use gth_tv::drive::Drive;
use gth_tv::setup::{Mode, Setup};
use winit::application::ApplicationHandler;
use winit::dpi::PhysicalSize;
use winit::event::{ElementState, WindowEvent};
use winit::event_loop::{ActiveEventLoop, EventLoop, EventLoopProxy};
use winit::keyboard::{KeyCode, PhysicalKey};
use winit::window::{Fullscreen, Window, WindowId};

use crate::play::Message;
use crate::screen::Screen;
use crate::system::Display;

const USAGE: &str = "\
gth-tv [--setup PATH] [--window WIDTHxHEIGHT] [--drive PATH]

  --setup   the player's settings (default: gth-tv.toml beside the program)
  --window  a window of this size instead of the full screen
  --drive   buttons from a file instead of a controller; ends with the file

gth-tv --cores LOCK TARGET
  lists the core builds cores.lock pins for a target: file, download and SHA-256, for the
  installer
";

static LOG: OnceLock<Mutex<File>> = OnceLock::new();

/// Adds a line to `gth-tv.log`, and to the console if there is one.
pub fn log(line: &str) {
    eprintln!("gth-tv: {line}");
    if let Some(file) = LOG.get() {
        let time = (std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH))
            .map_or(0, |since| since.as_secs());
        let time = gth_play::session::utc_stamp(time);
        let mut file = file.lock().unwrap_or_else(|broken| broken.into_inner());
        // Nowhere to say that the log can't be written.
        let _ = writeln!(file, "{time} {line}");
    }
}

#[derive(Default)]
struct Args {
    setup: Option<PathBuf>,
    window: Option<(u32, u32)>,
    drive: Option<PathBuf>,
}

impl Args {
    fn parse(mut args: impl Iterator<Item = String>) -> Result<Args, String> {
        let mut parsed = Args::default();
        while let Some(name) = args.next() {
            let mut value = || {
                args.next()
                    .ok_or(format!("{name} needs a value\n\n{USAGE}"))
            };
            match name.as_str() {
                "--setup" => parsed.setup = Some(value()?.into()),
                "--drive" => parsed.drive = Some(value()?.into()),
                "--window" => {
                    let value = value()?;
                    let size = (value.split_once('x'))
                        .and_then(|(w, h)| Some((w.parse().ok()?, h.parse().ok()?)));
                    parsed.window = Some(size.ok_or(format!("no size: {value}\n\n{USAGE}"))?);
                }
                _ => return Err(format!("unknown argument {name}\n\n{USAGE}")),
            }
        }
        Ok(parsed)
    }
}

fn main() -> ExitCode {
    match run() {
        Ok(()) => ExitCode::SUCCESS,
        Err(error) => {
            log(&error);
            ExitCode::FAILURE
        }
    }
}

fn run() -> Result<(), String> {
    let args: Vec<String> = std::env::args().skip(1).collect();
    if let [flag, lock, target] = &args[..]
        && flag == "--cores"
    {
        print!("{}", cores::downloads(Path::new(lock), target)?);
        return Ok(());
    }
    let args = Args::parse(args.into_iter())?;
    let setup = match args.setup {
        Some(path) => path,
        None => (std::env::current_exe().map_err(|error| error.to_string())?)
            .with_file_name("gth-tv.toml"),
    };
    let beside = |name: &str| setup.with_file_name(name);
    let _one = lock(&beside("gth-tv.lock"))?;
    let _ = LOG.set(Mutex::new(open(&beside("gth-tv.log"))?));
    log(&format!("gth-tv {}", env!("CARGO_PKG_VERSION")));
    let default = std::panic::take_hook();
    std::panic::set_hook(Box::new(move |panic| {
        log(&panic.to_string());
        default(panic);
    }));
    let drive = match &args.drive {
        Some(path) => {
            let text = std::fs::read_to_string(path)
                .map_err(|error| format!("cannot read {}: {error}", path.display()))?;
            Some(Drive::parse(&text)?)
        }
        None => None,
    };

    let event_loop = (EventLoop::with_user_event().build()).map_err(|error| error.to_string())?;
    let mut program = Program {
        setup,
        window_size: args.window,
        drive,
        proxy: event_loop.create_proxy(),
        playing: None,
        display: None,
        changed: false,
        keys: 0,
        result: Ok(false),
    };
    event_loop
        .run_app(&mut program)
        .map_err(|error| error.to_string())?;
    program.finish();
    if program.result? {
        update(&program.setup)?;
    }
    Ok(())
}

/// The installer that came with this program, where one did.
fn updater() -> Option<PathBuf> {
    let script = (std::env::current_exe().ok()?).with_file_name("install.ps1");
    (cfg!(windows) && script.is_file()).then_some(script)
}

/// Starts the installer, which waits for this program to end and starts the new one.
fn update(setup: &Path) -> Result<(), String> {
    let script = updater().ok_or("there's no installer beside the program")?;
    let data = Setup::load(setup)?.data_dir;
    let root = setup.parent().ok_or("the settings are nowhere")?;
    log("updating");
    std::process::Command::new("powershell.exe")
        .args(["-NoProfile", "-ExecutionPolicy", "Bypass", "-File"])
        .arg(script)
        .arg("-Root")
        .arg(root)
        .arg("-Data")
        .arg(data)
        .arg("-Restart")
        // Not the program's own, which the update replaces.
        .current_dir(root)
        .spawn()
        .map_err(|error| format!("cannot start the installer: {error}"))?;
    Ok(())
}

fn open(path: &Path) -> Result<File, String> {
    (OpenOptions::new().create(true).append(true).open(path))
        .map_err(|error| format!("cannot write {}: {error}", path.display()))
}

/// Two players would fight over the controller. The lock ends with the file, so with the process.
fn lock(path: &Path) -> Result<File, String> {
    let failed = |error| format!("cannot lock {}: {error}", path.display());
    // Not `open`: Windows locks no file that is open for appending alone.
    let file = (OpenOptions::new().create(true).write(true).truncate(false))
        .open(path)
        .map_err(failed)?;
    match file.try_lock() {
        Ok(()) => Ok(file),
        Err(TryLockError::WouldBlock) => Err("already running".into()),
        Err(TryLockError::Error(error)) => Err(failed(error)),
    }
}

/// What the thread that plays tells the window's.
#[derive(Debug)]
pub enum Event {
    /// The display mode to change to; `None` for the desktop's.
    Mode(Option<Mode>),
    /// It has ended.
    Ended,
}

/// The window's side.
struct Program {
    setup: PathBuf,
    window_size: Option<(u32, u32)>,
    drive: Option<Drive>,
    proxy: EventLoopProxy<Event>,
    playing: Option<Playing>,
    /// The screen the full-screen window is on, if its mode can be changed.
    display: Option<Display>,
    /// It's in another mode than the desktop's.
    changed: bool,
    /// The buttons held on the keyboard.
    keys: u16,
    /// Whether to update now, or what went wrong.
    result: Result<bool, String>,
}

struct Playing {
    window: Arc<Window>,
    send: Sender<Message>,
    thread: JoinHandle<Result<bool, String>>,
}

impl Program {
    fn start(&mut self, event_loop: &ActiveEventLoop) -> Result<Playing, String> {
        let attributes = Window::default_attributes().with_title("gth-tv");
        let attributes = match self.window_size {
            Some((width, height)) => attributes.with_inner_size(PhysicalSize::new(width, height)),
            None => attributes.with_fullscreen(Some(Fullscreen::Borderless(None))),
        };
        let window = (event_loop.create_window(attributes))
            .map_err(|error| format!("cannot open a window: {error}"))?;
        window.set_cursor_visible(self.window_size.is_some());
        let window = Arc::new(window);
        let instance = screen::instance();
        let surface = (instance.create_surface(window.clone()))
            .map_err(|error| format!("cannot draw on the window: {error}"))?;
        let size = window.inner_size();
        let screen = Screen::new(&instance, surface, (size.width, size.height))?;
        let period = refresh_period(&window);
        if self.window_size.is_none() {
            self.display = Display::of(&window);
        }
        let offered = self.modes();
        let (send, messages) = channel();
        let (path, drive) = (self.setup.clone(), self.drive.take());
        let ended = EndedOnDrop(self.proxy.clone());
        let proxy = self.proxy.clone();
        let play = move || {
            let _ended = ended;
            let app = Setup::load(&path)
                .and_then(|setup| App::new(setup, path.with_file_name("remembered.toml")))
                .map(|mut app| {
                    app.set_modes(offered);
                    if updater().is_some() {
                        app.set_updatable();
                    }
                    app
                });
            play::run(screen, period, (messages, proxy), app, drive)
        };
        let thread = (std::thread::Builder::new().name("play".into()).spawn(play))
            .map_err(|error| error.to_string())?;
        Ok(Playing {
            window,
            send,
            thread,
        })
    }

    fn send(&self, message: Message) {
        if let Some(playing) = &self.playing {
            // It may have ended; `Ended` is on its way then.
            let _ = playing.send.send(message);
        }
    }

    /// The display modes to choose from.
    fn modes(&self) -> Vec<Mode> {
        let Some(display) = &self.display else {
            return Vec::new();
        };
        let modes = display.modes();
        let rates: Vec<u32> = modes.iter().map(|mode| mode.millihertz).collect();
        log(&format!("{display}: {rates:?} mHz"));
        modes
    }

    /// Changes the display mode. The window covers the screen in any: only the rate differs.
    fn set_mode(&mut self, mode: Option<Mode>) {
        let Some(display) = &self.display else { return };
        if mode.is_none() && !self.changed {
            return;
        }
        match display.set_mode(mode) {
            Ok(()) => {
                self.changed = mode.is_some();
                log(&format!("{display}: {mode:?}"));
            }
            Err(error) => {
                log(&format!("{error}: {mode:?}"));
                if let Some(mode) = mode {
                    self.send(Message::Refused(mode));
                }
            }
        }
        self.resized();
    }

    /// Tells the thread that plays about the window's size and the screen's refresh, and which
    /// modes there are if it's another screen.
    fn resized(&mut self) {
        let Some(playing) = &self.playing else { return };
        let display = Display::of(&playing.window);
        if self.window_size.is_none() && display.is_some() && display != self.display {
            self.restore();
            self.display = display;
            self.send(Message::Modes(self.modes()));
        }
        let Some(playing) = &self.playing else { return };
        let size = playing.window.inner_size();
        let period = refresh_period(&playing.window);
        self.send(Message::Resized((size.width, size.height), period));
    }

    /// Puts the screen back into the desktop's mode.
    fn restore(&mut self) {
        if let Some(display) = &self.display
            && std::mem::take(&mut self.changed)
            && let Err(error) = display.set_mode(None)
        {
            log(&error);
        }
    }

    /// Waits for the thread that plays, which finishes a running recording first.
    fn finish(&mut self) {
        self.send(Message::Close);
        if let Some(playing) = self.playing.take() {
            let ended = playing.thread.join();
            self.result = ended.unwrap_or_else(|_| Err("stopped by a bug (above)".into()));
        }
        self.restore();
    }
}

/// Tells the window's thread however the one that plays ends, a panic included.
struct EndedOnDrop(EventLoopProxy<Event>);

impl Drop for EndedOnDrop {
    fn drop(&mut self) {
        // The loop may be gone already.
        let _ = self.0.send_event(Event::Ended);
    }
}

/// The period the window's screen says it has; 60 a second if it doesn't.
fn refresh_period(window: &Window) -> f64 {
    let rate = (window.current_monitor()).and_then(|monitor| monitor.refresh_rate_millihertz());
    rate.map_or(1.0 / 60.0, |rate| 1000.0 / f64::from(rate.max(1)))
}

impl ApplicationHandler<Event> for Program {
    fn resumed(&mut self, event_loop: &ActiveEventLoop) {
        if self.playing.is_some() {
            return;
        }
        match self.start(event_loop) {
            Ok(playing) => self.playing = Some(playing),
            Err(error) => {
                self.result = Err(error);
                event_loop.exit();
            }
        }
    }

    fn user_event(&mut self, event_loop: &ActiveEventLoop, event: Event) {
        match event {
            Event::Mode(mode) => self.set_mode(mode),
            Event::Ended => event_loop.exit(),
        }
    }

    fn window_event(&mut self, _: &ActiveEventLoop, _: WindowId, event: WindowEvent) {
        match event {
            // The thread that plays ends, then the loop.
            WindowEvent::CloseRequested => self.send(Message::Close),
            WindowEvent::Focused(focus) => {
                self.keys = 0;
                self.send(Message::Keys(0));
                self.send(Message::Focused(focus));
            }
            WindowEvent::Resized(_)
            | WindowEvent::Moved(_)
            | WindowEvent::ScaleFactorChanged { .. } => self.resized(),
            WindowEvent::KeyboardInput { event, .. } => {
                let PhysicalKey::Code(key) = event.physical_key else {
                    return;
                };
                let Some((_, button)) = KEYS.iter().find(|(k, _)| *k == key) else {
                    return;
                };
                match event.state {
                    ElementState::Pressed => self.keys |= button.bit(),
                    ElementState::Released => self.keys &= !button.bit(),
                }
                self.send(Message::Keys(clean_opposites(self.keys)));
            }
            _ => {}
        }
    }
}

/// A keyboard at hand works too, as when a controller doesn't.
const KEYS: [(KeyCode, RetroButton); 10] = [
    (KeyCode::ArrowUp, RetroButton::Up),
    (KeyCode::ArrowDown, RetroButton::Down),
    (KeyCode::ArrowLeft, RetroButton::Left),
    (KeyCode::ArrowRight, RetroButton::Right),
    (KeyCode::KeyZ, RetroButton::B),
    (KeyCode::KeyX, RetroButton::A),
    (KeyCode::KeyQ, RetroButton::L),
    (KeyCode::KeyW, RetroButton::R),
    (KeyCode::Enter, RetroButton::Start),
    (KeyCode::Backspace, RetroButton::Select),
];

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_second_player_does_not_start() {
        let name = format!("gth-tv-lock-{}", std::process::id());
        let path = std::env::temp_dir().join(name);
        let one = lock(&path).unwrap();
        assert_eq!(lock(&path).unwrap_err(), "already running");
        drop(one);
        lock(&path).unwrap();
        std::fs::remove_file(&path).unwrap();
        let error = lock(&path.join("none")).unwrap_err();
        assert!(error.starts_with("cannot lock"), "{error}");
    }
}
