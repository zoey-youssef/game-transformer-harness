//! Which button does what, per controller model (docs/tv.md, "Button setup"): the layouts kept
//! in `controllers.toml`, and the setup that asks for one press after another.

use std::collections::BTreeMap;
use std::path::PathBuf;
use std::time::Duration;

use gth_config::RetroButton;
use gth_play::input::{LEFT, RIGHT, StickMap, clean_opposites};

use crate::pad::{Input, Layout, PadState, layout};
use crate::view::Menu;

/// A connected controller as it is now.
#[derive(Debug, Clone, PartialEq)]
pub struct Pad {
    /// Tells it from the others, of its own model too, for as long as it's connected.
    pub id: usize,
    /// Its name and USB ids, or `XInput`, which doesn't tell.
    pub model: String,
    pub state: PadState,
    /// The layout it has before any setup; no buttons if it isn't known which are which.
    pub usual: Layout,
}

/// The layouts set up, kept in a file.
#[derive(Debug)]
pub struct Layouts {
    path: PathBuf,
    models: BTreeMap<String, Layout>,
}

impl Layouts {
    /// A missing or broken file gives none: a controller is quickly set up again.
    pub fn load(path: PathBuf) -> Layouts {
        let text = std::fs::read_to_string(&path).unwrap_or_default();
        let mut models: BTreeMap<String, Layout> = toml::from_str(&text).unwrap_or_default();
        models.retain(|_, l| StickMap::new(l.deadzone, l.diagonal_degrees).is_ok());
        Layouts { path, models }
    }

    fn of<'a>(&'a self, pad: &'a Pad) -> &'a Layout {
        self.models.get(&pad.model).unwrap_or(&pad.usual)
    }

    /// The RetroPad buttons held on all of `pads` together.
    pub fn mask(&self, pads: &[Pad]) -> u16 {
        let held = |mask, pad: &Pad| mask | pad.state.mask(self.of(pad));
        clean_opposites(pads.iter().fold(0, held))
    }

    /// The controller that holds one of `buttons`.
    pub fn holding<'a>(&self, pads: &'a [Pad], buttons: u16) -> Option<&'a Pad> {
        (pads.iter()).find(|pad| pad.state.mask(self.of(pad)) & buttons != 0)
    }

    /// Whether it's known what any of its buttons means.
    pub fn knows(&self, pad: &Pad) -> bool {
        !self.of(pad).buttons.is_empty()
    }

    /// The controllers without a layout on which a button went down since `before`. One that is
    /// held all the time, such as a switch, or was as its controller came, is no press.
    pub fn unknown<'a>(&self, before: &[Pad], pads: &'a [Pad]) -> impl Iterator<Item = &'a Pad> {
        pads.iter().filter(|pad| {
            let was = before.iter().find(|old| old.id == pad.id);
            let new = was.is_some_and(|old| pressed(&old.state, &pad.state).is_some());
            new && !self.knows(pad)
        })
    }

    /// Keeps `layout` for the model, in the file too.
    pub fn set(&mut self, model: String, layout: Layout) -> Result<(), String> {
        self.models.insert(model, layout);
        let text = toml::to_string(&self.models).map_err(|error| error.to_string())?;
        crate::setup::replace(&self.path, &text)
    }
}

/// The input held in `now` that wasn't in `before`.
fn pressed(before: &PadState, now: &PadState) -> Option<Input> {
    (now.held.iter().copied()).find(|input| !before.held.contains(input))
}

/// How long the setup waits for a press.
pub const SETUP_WAITS: Duration = Duration::from_secs(30);

/// What setup asks for, in order.
const ASKED: [(RetroButton, &str, &str); 8] = [
    (RetroButton::B, "Shot", "It also chooses in menus."),
    (RetroButton::A, "Bomb", "It also goes back in menus."),
    (
        RetroButton::Y,
        "Third button",
        "For the games that have one.",
    ),
    (
        RetroButton::X,
        "Fourth button",
        "For the games that have one.",
    ),
    (RetroButton::L, "Turn the screen left", "In menus."),
    (RetroButton::R, "Turn the screen right", "In menus."),
    (
        RetroButton::Select,
        "Select",
        "Held with Start, it opens the pause menu.",
    ),
    (
        RetroButton::Start,
        "Start",
        "Held with Select, it opens the pause menu.",
    ),
];

/// What a step of the setup came to.
#[derive(Debug, Clone, PartialEq)]
pub enum Progress {
    Asking,
    /// All asked for; keep this layout.
    Done(Layout),
    /// Left at the first question or alone for [`SETUP_WAITS`], or the controller is gone.
    Cancelled,
}

/// Asks one controller for each button in turn. The directions always work without a setup,
/// so they are how to skip a button and to go back.
#[derive(Debug)]
pub struct ButtonSetup {
    id: usize,
    model: String,
    /// The answer to each question so far; `None` for a skipped one.
    answers: Vec<Option<Input>>,
    /// What was held at the last step: only new presses count.
    before: PadState,
    /// When that last changed.
    changed: Duration,
    problem: Option<String>,
}

impl ButtonSetup {
    /// For `pad`, whose buttons held now count only once pressed again.
    pub fn new(pad: &Pad, now: Duration) -> ButtonSetup {
        ButtonSetup {
            id: pad.id,
            model: pad.model.clone(),
            answers: Vec::new(),
            before: pad.state.clone(),
            changed: now,
            problem: None,
        }
    }

    /// The controller's [`Pad::id`].
    pub fn id(&self) -> usize {
        self.id
    }

    pub fn model(&self) -> &str {
        &self.model
    }

    /// Goes on after a time without steps: what is held now isn't a press.
    pub fn go_on(&mut self, pads: &[Pad], now: Duration) {
        if let Some(pad) = pads.iter().find(|pad| pad.id == self.id) {
            self.before = pad.state.clone();
        }
        self.changed = now;
    }

    pub fn step(&mut self, pads: &[Pad], now: Duration) -> Progress {
        let Some(pad) = pads.iter().find(|pad| pad.id == self.id) else {
            return Progress::Cancelled;
        };
        let pressed = pressed(&self.before, &pad.state);
        let directions = pad.state.directions & !self.before.directions;
        // Not the sticks, which are never quite still.
        if pad.state.held != self.before.held || pad.state.directions != self.before.directions {
            self.changed = now;
        } else if now.saturating_sub(self.changed) >= SETUP_WAITS {
            return Progress::Cancelled;
        }
        self.before = pad.state.clone();
        if let Some(input) = pressed {
            let used = self
                .answers
                .iter()
                .position(|answer| *answer == Some(input));
            if let Some(index) = used {
                self.problem = Some(format!("That one is {} already.", ASKED[index].1));
                return Progress::Asking;
            }
            self.answers.push(Some(input));
        } else if directions & RIGHT != 0 {
            // Without these two nothing can be chosen or paused.
            if matches!(
                ASKED[self.answers.len()].0,
                RetroButton::B | RetroButton::Select | RetroButton::Start
            ) {
                self.problem = Some("This one is needed.".into());
                return Progress::Asking;
            }
            self.answers.push(None);
        } else if directions & LEFT != 0 {
            if self.answers.pop().is_none() {
                return Progress::Cancelled;
            }
        } else {
            return Progress::Asking;
        }
        self.problem = None;
        if self.answers.len() < ASKED.len() {
            return Progress::Asking;
        }
        let given = ASKED.iter().zip(&self.answers);
        Progress::Done(layout(
            given.filter_map(|((button, ..), answer)| Some((*button, (*answer)?))),
        ))
    }

    pub fn menu(&self) -> Menu {
        let number = self.answers.len().min(ASKED.len() - 1);
        let (_, name, what_for) = ASKED[number];
        let mut lines = vec![
            format!("Press the button for: {name}"),
            what_for.to_owned(),
            format!("{} of {}", number + 1, ASKED.len()),
        ];
        lines.extend(self.problem.clone());
        Menu {
            title: "Buttons".into(),
            lines,
            hint: "Right: skip this one · Left: back".into(),
            ..Menu::default()
        }
    }
}

#[cfg(test)]
mod tests {
    use gth_test_support::TempDir;

    use super::*;
    use crate::pad::xinput;

    const NOW: Duration = Duration::from_secs(100);

    fn pad(held: &[u32], directions: u16) -> Pad {
        Pad {
            id: 4,
            model: "Odd Pad 1234:5678".into(),
            state: PadState {
                held: held.iter().copied().map(Input::Button).collect(),
                directions,
                ..PadState::default()
            },
            usual: layout([]),
        }
    }

    fn press(setup: &mut ButtonSetup, held: &[u32], directions: u16) -> Progress {
        let progress = setup.step(&[pad(held, directions)], NOW);
        if progress == Progress::Asking {
            assert_eq!(setup.step(&[pad(&[], 0)], NOW), Progress::Asking);
        }
        progress
    }

    #[test]
    fn a_controller_without_names_is_set_up_and_remembered() {
        let dir = TempDir::new("tv-buttons");
        let path = dir.join("controllers.toml");
        let mut layouts = Layouts::load(path.clone());
        assert_eq!(layouts.mask(&[pad(&[7], 0)]), 0);
        let unknown = |layouts: &Layouts, before: &[Pad], held: &[u32]| {
            layouts.unknown(before, &[pad(held, 0)]).count() == 1
        };
        assert!(unknown(&layouts, &[pad(&[], 0)], &[7]));
        assert!(unknown(&layouts, &[pad(&[5], 0)], &[5, 7]));
        assert!(!unknown(&layouts, &[pad(&[7], 0)], &[7]), "held already");
        assert!(!unknown(&layouts, &[], &[7]), "held as it came");
        assert!(!unknown(&layouts, &[pad(&[7], 0)], &[]), "let go");
        let mut setup = ButtonSetup::new(&pad(&[7], 0), NOW);
        // Still held from opening it: no answer.
        assert_eq!(setup.step(&[pad(&[7], 0)], NOW), Progress::Asking);
        assert!(setup.menu().lines[0].ends_with("Shot"));
        setup.step(&[pad(&[], 0)], NOW);
        press(&mut setup, &[7], 0);
        press(&mut setup, &[7], 0); // used already
        assert!(setup.menu().lines[0].ends_with("Bomb"));
        assert!(setup.menu().lines[3].contains("Shot already"));
        press(&mut setup, &[9], 0);
        press(&mut setup, &[], LEFT); // bomb again
        assert!(setup.menu().lines[0].ends_with("Bomb"));
        press(&mut setup, &[8], 0);
        for _ in 0..4 {
            press(&mut setup, &[], RIGHT);
        }
        assert!(setup.menu().lines[0].ends_with("Select"));
        press(&mut setup, &[], RIGHT); // can't be skipped
        assert!(setup.menu().lines[0].ends_with("Select"));
        press(&mut setup, &[20], 0);
        let Progress::Done(done) = press(&mut setup, &[21], 0) else {
            panic!("not done: {setup:?}");
        };
        layouts.set(setup.model().to_owned(), done).unwrap();

        let layouts = Layouts::load(path.clone());
        let mask = layouts.mask(&[pad(&[7, 21, 9], LEFT)]);
        assert_eq!(mask, RetroButton::B.bit() | RetroButton::Start.bit() | LEFT);
        assert!(!unknown(&layouts, &[pad(&[], 0)], &[9]));
        assert!(layouts.holding(&[pad(&[9], 0)], u16::MAX).is_none());
        std::fs::write(&path, "broken").unwrap();
        assert_eq!(Layouts::load(path).mask(&[pad(&[7], 0)]), 0);
    }

    #[test]
    fn setup_ends_without_its_controller_or_from_the_first_question() {
        let mut setup = ButtonSetup::new(&pad(&[], 0), NOW);
        assert_eq!(setup.step(&[], NOW), Progress::Cancelled);
        assert_eq!(press(&mut setup, &[], LEFT), Progress::Cancelled);
    }

    #[test]
    fn setup_left_alone_ends() {
        let mut setup = ButtonSetup::new(&pad(&[7], 0), NOW);
        let just_before = NOW + SETUP_WAITS - Duration::from_millis(1);
        let held = [pad(&[7], 0)];
        assert_eq!(setup.step(&held, just_before), Progress::Asking);
        // Any change starts the time over.
        assert_eq!(setup.step(&[pad(&[], 0)], just_before), Progress::Asking);
        let idle = [pad(&[], 0)];
        assert_eq!(setup.step(&idle, NOW + SETUP_WAITS), Progress::Asking);
        let end = just_before + SETUP_WAITS;
        assert_eq!(setup.step(&idle, end), Progress::Cancelled);
    }

    /// Two of one model: the one that asked for the setup answers.
    #[test]
    fn setup_listens_to_its_own_controller() {
        let other = |held: &[u32]| Pad {
            id: 5,
            ..pad(held, 0)
        };
        let mut setup = ButtonSetup::new(&other(&[]), NOW);
        setup.step(&[pad(&[7], 0), other(&[])], NOW);
        assert!(setup.menu().lines[0].ends_with("Shot"), "not its own");
        setup.step(&[pad(&[], 0), other(&[8])], NOW);
        assert!(setup.menu().lines[0].ends_with("Bomb"));
    }

    /// A controller set up anew is the one that answers: the others stay as they are.
    #[test]
    fn other_controllers_keep_their_buttons() {
        let dir = TempDir::new("tv-buttons");
        let mut layouts = Layouts::load(dir.join("controllers.toml"));
        let shot = [(RetroButton::B, Input::Button(1))];
        layouts
            .set("Odd Pad 1234:5678".into(), layout(shot))
            .unwrap();
        let xbox = Pad {
            id: 0,
            model: "XInput".into(),
            state: xinput::state(1 << 13, (0, 0), (0, 0), (0, 0)),
            usual: xinput::default_layout(),
        };
        let both = [pad(&[1], 0), xbox];
        let mask = RetroButton::B.bit() | RetroButton::A.bit();
        assert_eq!(layouts.mask(&both), mask);
        let holding = layouts.holding(&both, RetroButton::A.bit()).unwrap();
        assert_eq!(holding.model, "XInput");
    }
}
