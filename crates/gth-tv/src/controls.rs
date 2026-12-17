//! From the RetroPad buttons held to what they mean (docs/tv.md, "Controllers"): the mask the
//! core sees in play, the pause combination, and presses in menus.
//!
//! Select and Start never reach the core: no game uses them in play (coin and start are
//! pressed only by reset scripts), so holding both can open the pause menu without delaying
//! any other button. [`GameButtons::of`] drops every button the game doesn't use.

use std::time::Duration;

use gth_config::{GameConfig, RetroButton};
use gth_play::input::{DOWN, LEFT, RIGHT, UP};

const SELECT: u16 = 1 << RetroButton::Select as u16;
const START: u16 = 1 << RetroButton::Start as u16;
const CHORD: u16 = SELECT | START;
const DIRECTIONS: u16 = UP | DOWN | LEFT | RIGHT;

/// How long Select and Start are held together before the pause menu opens.
pub const CHORD_HOLD: Duration = Duration::from_millis(400);

/// The buttons a game takes in play: the d-pad and its `[buttons]`.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct GameButtons(u16);

impl GameButtons {
    pub fn of(game: &GameConfig) -> GameButtons {
        // `[buttons]` can't name Select or Start (`RetroButton::is_action_button`); the
        // combination must not depend on that check.
        let buttons = game.buttons.keys().fold(DIRECTIONS, |m, b| m | b.bit());
        GameButtons(buttons & !CHORD)
    }
}

/// What the buttons mean for one frame of play.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Play {
    /// Run a frame with this mask.
    Run(u16),
    /// The combination is down but not yet held long enough: run nothing.
    Freeze,
    /// It has been held long enough: open the pause menu.
    Menu,
    /// Select was pressed and released alone; run a frame with this mask if it means nothing.
    Select(u16),
}

/// Reads play's buttons. Make a new one each time play starts or resumes.
#[derive(Debug)]
pub struct PlayControls {
    allowed: GameButtons,
    /// Buttons held since a menu, which count only once released.
    stale: u16,
    /// When the combination went down, while it is.
    chord_since: Option<Duration>,
    /// Select is down and Start hasn't joined it.
    select_alone: bool,
}

impl PlayControls {
    /// `held` is what is down as play starts: those buttons, which may have just confirmed a
    /// menu item, count only once released. Directions count at once: holding one to move as
    /// soon as play starts can't set anything off.
    pub fn new(allowed: GameButtons, held: u16) -> PlayControls {
        PlayControls {
            allowed,
            stale: held & !DIRECTIONS,
            chord_since: None,
            select_alone: false,
        }
    }

    /// The meaning of `held`, every button down at `now` on all controllers together, without
    /// opposite directions (`clean_opposites`). Call once per frame.
    ///
    /// A controller that goes away looks here as if its buttons were let go, and letting go of
    /// Select means something: pause then, and don't call this.
    pub fn read(&mut self, held: u16, now: Duration) -> Play {
        self.stale &= held;
        let held = held & !self.stale;
        if held & CHORD == CHORD {
            self.select_alone = false;
            let since = *self.chord_since.get_or_insert(now);
            return if now.saturating_sub(since) >= CHORD_HOLD {
                Play::Menu
            } else {
                Play::Freeze
            };
        }
        if self.chord_since.take().is_some() {
            // Let go early: the one still down is the rest of the combination, not a press.
            self.stale |= held & CHORD;
        } else if held & SELECT != 0 {
            self.select_alone = true;
        } else if std::mem::take(&mut self.select_alone) {
            return Play::Select(held & self.allowed.0);
        }
        Play::Run(held & self.allowed.0)
    }
}

/// A press in a menu.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Press {
    Up,
    Down,
    Left,
    Right,
    Confirm,
    Back,
    /// Turn the screen a quarter left or right.
    TurnLeft,
    TurnRight,
}

/// What each button does in a menu: the shot button (RetroPad B, the lower one) or Start
/// confirms, the bomb button (A) goes back, L and R turn the screen.
const PRESSES: [(RetroButton, Press); 9] = [
    (RetroButton::Up, Press::Up),
    (RetroButton::Down, Press::Down),
    (RetroButton::Left, Press::Left),
    (RetroButton::Right, Press::Right),
    (RetroButton::B, Press::Confirm),
    (RetroButton::Start, Press::Confirm),
    (RetroButton::A, Press::Back),
    (RetroButton::L, Press::TurnLeft),
    (RetroButton::R, Press::TurnRight),
];

/// How long a direction is held before it repeats, and then how often.
const REPEAT_AFTER: Duration = Duration::from_millis(400);
const REPEAT_EVERY: Duration = Duration::from_millis(120);

/// Reads a menu's buttons as presses. Make a new one each time a menu opens from play.
#[derive(Debug)]
pub struct MenuControls {
    held: u16,
    /// The direction held, and when it next repeats.
    repeat: Option<(Press, u16, Duration)>,
}

impl MenuControls {
    /// `held` is what is down as the menu opens: the pause combination, say, whose Start must
    /// not confirm an item.
    pub fn new(held: u16) -> MenuControls {
        MenuControls { held, repeat: None }
    }

    /// The presses since the last call, with a held direction's repeats.
    pub fn read(&mut self, held: u16, now: Duration) -> Vec<Press> {
        let new = held & !self.held;
        self.held = held;
        let mut presses = Vec::new();
        for (button, press) in PRESSES {
            if new & button.bit() == 0 {
                continue;
            }
            presses.push(press);
            if button.bit() & DIRECTIONS != 0 {
                self.repeat = Some((press, button.bit(), now + REPEAT_AFTER));
            }
        }
        if let Some((press, bit, at)) = self.repeat {
            if held & bit == 0 {
                self.repeat = None;
            } else if now >= at {
                presses.push(press);
                self.repeat = Some((press, bit, now + REPEAT_EVERY));
            }
        }
        presses
    }
}

#[cfg(test)]
mod tests {
    use gth_test_support::games_dir;

    use super::*;

    const SHOT: u16 = 1 << RetroButton::B as u16;
    const BOMB: u16 = 1 << RetroButton::A as u16;
    const L: u16 = 1 << RetroButton::L as u16;

    fn ms(ms: u64) -> Duration {
        Duration::from_millis(ms)
    }

    fn gunbird() -> GameButtons {
        let path =
            std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("../../games/gunbird/game.toml");
        GameButtons::of(&GameConfig::load(&path).unwrap())
    }

    #[test]
    fn only_the_games_buttons_reach_the_core() {
        let mut controls = PlayControls::new(gunbird(), 0);
        assert_eq!(controls.read(SHOT | UP | L, ms(0)), Play::Run(SHOT | UP));
        assert_eq!(controls.read(START | BOMB, ms(16)), Play::Run(BOMB));
        assert_eq!(controls.read(SELECT | SHOT, ms(33)), Play::Run(SHOT));
    }

    /// No game may use the combination's buttons in play, or its picture would freeze on
    /// them.
    #[test]
    fn no_game_uses_select_or_start() {
        let mut seen = 0;
        for entry in std::fs::read_dir(games_dir()).unwrap() {
            let path = entry.unwrap().path().join("game.toml");
            if !path.exists() {
                continue;
            }
            let game = GameConfig::load(&path).unwrap();
            assert!(
                game.buttons.keys().all(|b| b.bit() & CHORD == 0),
                "{}",
                path.display()
            );
            seen += 1;
        }
        assert!(seen > 20, "{seen} games");
    }

    /// Whichever goes down first and however far apart, the mask never holds either button,
    /// the game stops on the frame both are down, and the menu opens once.
    #[test]
    fn the_combination_freezes_at_once_and_opens_the_menu_when_held() {
        for first in [SELECT, START] {
            for gap in [0, 1, 5, 60] {
                let mut controls = PlayControls::new(gunbird(), 0);
                let mut frame = 0;
                let mut read = |held| {
                    frame += 1;
                    controls.read(held, ms(frame * 16))
                };
                for _ in 0..gap {
                    assert_eq!(read(first | SHOT), Play::Run(SHOT));
                }
                for _ in 0..25 {
                    assert_eq!(read(CHORD | SHOT), Play::Freeze);
                }
                assert_eq!(read(CHORD | SHOT), Play::Menu, "25 frames of 16 ms are 400");
            }
        }
    }

    #[test]
    fn a_short_combination_changes_nothing() {
        let mut controls = PlayControls::new(gunbird(), 0);
        assert_eq!(controls.read(CHORD, ms(0)), Play::Freeze);
        assert_eq!(controls.read(CHORD, ms(399)), Play::Freeze);
        // Start let go first: Select's release isn't a press of Select.
        for at in [410, 426, 442] {
            assert_eq!(controls.read(SELECT | UP, ms(at)), Play::Run(UP));
        }
        assert_eq!(controls.read(UP, ms(458)), Play::Run(UP));
        // And the 400 ms start again.
        assert_eq!(controls.read(CHORD, ms(500)), Play::Freeze);
        assert_eq!(controls.read(CHORD, ms(899)), Play::Freeze);
        assert_eq!(controls.read(CHORD, ms(900)), Play::Menu);
    }

    /// Select goes down first, so for a moment it's alone, and both are let go early.
    #[test]
    fn select_before_start_is_not_select_alone() {
        for last in [0, SELECT, START] {
            let mut controls = PlayControls::new(gunbird(), 0);
            assert_eq!(controls.read(SELECT, ms(0)), Play::Run(0));
            assert_eq!(controls.read(CHORD, ms(16)), Play::Freeze);
            assert_eq!(controls.read(last, ms(33)), Play::Run(0));
            assert_eq!(controls.read(last, ms(50)), Play::Run(0));
            assert_eq!(controls.read(0, ms(66)), Play::Run(0), "{last}");
        }
    }

    #[test]
    fn select_alone_counts_when_released() {
        let mut controls = PlayControls::new(gunbird(), 0);
        assert_eq!(controls.read(SELECT, ms(0)), Play::Run(0));
        assert_eq!(controls.read(SELECT, ms(2000)), Play::Run(0));
        assert_eq!(controls.read(SHOT, ms(2016)), Play::Select(SHOT));
        assert_eq!(controls.read(SHOT, ms(2033)), Play::Run(SHOT), "once");
    }

    #[test]
    fn buttons_held_from_a_menu_wait_for_their_release() {
        let mut controls = PlayControls::new(gunbird(), SHOT | BOMB | UP);
        assert_eq!(controls.read(SHOT | BOMB | UP, ms(0)), Play::Run(UP));
        assert_eq!(controls.read(BOMB, ms(16)), Play::Run(0), "shot let go");
        assert_eq!(controls.read(SHOT | BOMB, ms(33)), Play::Run(SHOT));
        assert_eq!(controls.read(SHOT, ms(50)), Play::Run(SHOT));
        assert_eq!(controls.read(SHOT | BOMB, ms(66)), Play::Run(SHOT | BOMB));
        // Select and Start too: a menu that closes while they're down doesn't open again.
        let mut controls = PlayControls::new(gunbird(), CHORD);
        assert_eq!(controls.read(CHORD, ms(0)), Play::Run(0));
        assert_eq!(controls.read(CHORD, ms(5000)), Play::Run(0));
        assert_eq!(controls.read(0, ms(5016)), Play::Run(0));
        assert_eq!(controls.read(CHORD, ms(5033)), Play::Freeze);
    }

    #[test]
    fn a_menu_counts_new_presses_only() {
        let mut menu = MenuControls::new(CHORD);
        assert_eq!(menu.read(CHORD, ms(0)), []);
        assert_eq!(menu.read(0, ms(16)), []);
        assert_eq!(menu.read(START, ms(33)), [Press::Confirm]);
        assert_eq!(menu.read(START, ms(5000)), [], "no repeat");
        assert_eq!(menu.read(START | BOMB, ms(5016)), [Press::Back]);
        assert_eq!(menu.read(L, ms(5033)), [Press::TurnLeft]);
        assert_eq!(menu.read(SELECT, ms(5050)), [], "Select does nothing");
    }

    #[test]
    fn a_held_direction_repeats() {
        let mut menu = MenuControls::new(0);
        assert_eq!(menu.read(DOWN, ms(0)), [Press::Down]);
        assert_eq!(menu.read(DOWN, ms(399)), []);
        assert_eq!(menu.read(DOWN, ms(400)), [Press::Down]);
        assert_eq!(menu.read(DOWN, ms(519)), []);
        assert_eq!(menu.read(DOWN, ms(520)), [Press::Down]);
        assert_eq!(menu.read(0, ms(530)), []);
        assert_eq!(menu.read(0, ms(2000)), []);
        assert_eq!(menu.read(UP, ms(2016)), [Press::Up]);
        assert_eq!(
            menu.read(DOWN, ms(2033)),
            [Press::Down],
            "a roll of the thumb"
        );
        assert_eq!(menu.read(DOWN, ms(2433)), [Press::Down]);
    }
}
