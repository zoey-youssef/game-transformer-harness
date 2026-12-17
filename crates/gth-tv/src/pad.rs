//! One controller's state in its own numbering, and the layout that turns it into RetroPad
//! buttons (docs/tv.md, "Controllers").
//!
//! Buttons are kept by the number the system gives them, not by name: in some of its modes a
//! controller reports buttons the system has no name for, and button setup has to take those
//! too.

use std::fmt;
use std::str::FromStr;

use gth_config::RetroButton;
use gth_play::bindings::{ControllerBindings, Stick};
use gth_play::input::clean_opposites;
use serde::{Deserialize, Serialize};

/// Something on a controller that is held or not: `b12` in files is button 12, `a3+` and
/// `a3-` the two ends of axis 3 (a trigger or stick used as a button).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(into = "String", try_from = "String")]
pub enum Input {
    Button(u32),
    Axis { axis: u32, positive: bool },
}

impl fmt::Display for Input {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Input::Button(code) => write!(f, "b{code}"),
            Input::Axis { axis, positive } => {
                write!(f, "a{axis}{}", if *positive { '+' } else { '-' })
            }
        }
    }
}

impl From<Input> for String {
    fn from(input: Input) -> String {
        input.to_string()
    }
}

impl FromStr for Input {
    type Err = String;

    fn from_str(text: &str) -> Result<Input, String> {
        let wrong = || format!("{text:?} is no controller input (b12, a3+ or a3-)");
        // `parse` would take a sign of its own ("b+1").
        let number = |digits: &str| {
            let plain = !digits.is_empty() && digits.bytes().all(|b| b.is_ascii_digit());
            (plain.then(|| digits.parse().ok()).flatten()).ok_or_else(wrong)
        };
        if let Some(code) = text.strip_prefix('b') {
            return Ok(Input::Button(number(code)?));
        }
        let axis = text.strip_prefix('a').ok_or_else(wrong)?;
        let (axis, positive) = match (axis.strip_suffix('+'), axis.strip_suffix('-')) {
            (Some(axis), _) => (axis, true),
            (_, Some(axis)) => (axis, false),
            _ => return Err(wrong()),
        };
        Ok(Input::Axis {
            axis: number(axis)?,
            positive,
        })
    }
}

impl TryFrom<String> for Input {
    type Error = String;

    fn try_from(text: String) -> Result<Input, String> {
        text.parse()
    }
}

/// Which RetroPad button each input of a controller presses, and how its sticks drive the
/// d-pad: `gth-play`'s bindings, over this module's inputs.
pub type Layout = ControllerBindings<Input>;

/// What one controller holds at one moment.
#[derive(Debug, Clone, Default, PartialEq)]
pub struct PadState {
    /// The inputs held, in any order, but for the d-pad's.
    pub held: Vec<Input>,
    /// The d-pad, as RetroPad buttons: the system always knows it, so no layout has it.
    pub directions: u16,
    /// The sticks, x to the right and y up, each from -1 to 1.
    pub left: (f32, f32),
    pub right: (f32, f32),
}

impl PadState {
    /// The RetroPad buttons this state holds under `layout`.
    pub fn mask(&self, layout: &Layout) -> u16 {
        let mut mask = self.directions | layout.mask(|input| self.held.contains(&input));
        let map = layout.stick_map();
        for stick in &layout.sticks {
            let (x, y) = match stick {
                Stick::Left => self.left,
                Stick::Right => self.right,
            };
            mask |= map.dpad(x, y);
        }
        clean_opposites(mask)
    }
}

/// A layout with the sticks' usual settings and these buttons.
pub fn layout(buttons: impl IntoIterator<Item = (RetroButton, Input)>) -> Layout {
    let mut layout = Layout {
        deadzone: 0.5,
        diagonal_degrees: 45.0,
        sticks: vec![Stick::Left],
        buttons: Default::default(),
    };
    for (button, input) in buttons {
        layout.buttons.entry(button).or_default().push(input);
    }
    layout
}

/// XInput, the interface Windows gives Xbox-style controllers, which is what most others
/// imitate. Plain numbers in and out, so it's tested without Windows.
pub mod xinput {
    use super::{Input, Layout, PadState, RetroButton, layout};

    /// The bits of `XINPUT_GAMEPAD::wButtons`, with the RetroPad button each stands for.
    const BUTTONS: [(u32, RetroButton); 8] = [
        (4, RetroButton::Start),
        (5, RetroButton::Select),
        (8, RetroButton::L),
        (9, RetroButton::R),
        (12, RetroButton::B), // A, the lower one, where the RetroPad has B
        (13, RetroButton::A),
        (14, RetroButton::Y),
        (15, RetroButton::X),
    ];
    const DIRECTIONS: [(u32, RetroButton); 4] = [
        (0, RetroButton::Up),
        (1, RetroButton::Down),
        (2, RetroButton::Left),
        (3, RetroButton::Right),
    ];
    const LEFT_TRIGGER: u32 = 0;
    const RIGHT_TRIGGER: u32 = 1;

    /// `XINPUT_GAMEPAD_TRIGGER_THRESHOLD`: a trigger pulled further than this is held.
    const TRIGGER: u8 = 30;

    /// The state `XInputGetState` describes with these fields.
    pub fn state(
        buttons: u16,
        triggers: (u8, u8),
        left: (i16, i16),
        right: (i16, i16),
    ) -> PadState {
        let mut held: Vec<Input> = (4..16)
            .filter(|bit| buttons & (1 << bit) != 0)
            .map(Input::Button)
            .collect();
        for (axis, pulled) in [(LEFT_TRIGGER, triggers.0), (RIGHT_TRIGGER, triggers.1)] {
            if pulled > TRIGGER {
                held.push(Input::Axis {
                    axis,
                    positive: true,
                });
            }
        }
        // -32768 to 32767: the one step past -1 is cut off.
        let unit = |v: i16| (f32::from(v) / 32767.0).max(-1.0);
        let directions = (DIRECTIONS.iter())
            .filter(|(bit, _)| buttons & (1 << bit) != 0)
            .fold(0, |mask, (_, button)| mask | button.bit());
        PadState {
            held,
            directions,
            left: (unit(left.0), unit(left.1)),
            right: (unit(right.0), unit(right.1)),
        }
    }

    /// The layout before any button setup.
    pub fn default_layout() -> Layout {
        let trigger = |axis| Input::Axis {
            axis,
            positive: true,
        };
        let buttons = BUTTONS.map(|(bit, button)| (button, Input::Button(bit)));
        layout(buttons.into_iter().chain([
            (RetroButton::L2, trigger(LEFT_TRIGGER)),
            (RetroButton::R2, trigger(RIGHT_TRIGGER)),
        ]))
    }
}

#[cfg(test)]
mod tests {
    use gth_play::input::{LEFT, RIGHT, UP};

    use super::*;

    #[test]
    fn inputs_read_back_as_written() {
        for (input, text) in [
            (Input::Button(0), "b0"),
            (Input::Button(589_825), "b589825"),
            (
                Input::Axis {
                    axis: 3,
                    positive: true,
                },
                "a3+",
            ),
            (
                Input::Axis {
                    axis: 12,
                    positive: false,
                },
                "a12-",
            ),
        ] {
            assert_eq!(input.to_string(), text);
            assert_eq!(text.parse(), Ok(input));
        }
        for bad in [
            "",
            "b",
            "a",
            "a+",
            "a3",
            "3",
            "b+1",
            "b-1",
            "b1 ",
            "b4294967296",
            "c1",
        ] {
            assert!(bad.parse::<Input>().is_err(), "{bad:?}");
        }
    }

    #[test]
    fn a_layout_file_round_trips() {
        let layout = xinput::default_layout();
        let text = toml::to_string(&layout).unwrap();
        let read: Layout = gth_play::bindings::parse_controller(&text, "test").unwrap();
        assert_eq!(read, layout);
        assert!(text.contains(r#"b = ["b12"]"#), "{text}");
    }

    #[test]
    fn xinput_buttons_and_triggers() {
        let layout = xinput::default_layout();
        let mask =
            |buttons, triggers| xinput::state(buttons, triggers, (0, 0), (0, 0)).mask(&layout);
        assert_eq!(mask(0, (0, 0)), 0);
        assert_eq!(mask(0x1000, (0, 0)), RetroButton::B.bit(), "A");
        assert_eq!(mask(0x2000, (0, 0)), RetroButton::A.bit(), "B");
        assert_eq!(
            mask(0x0030, (0, 0)),
            RetroButton::Start.bit() | RetroButton::Select.bit(),
            "Start and Back"
        );
        assert_eq!(mask(0x0001, (0, 0)), UP);
        assert_eq!(
            mask(0, (30, 31)),
            RetroButton::R2.bit(),
            "past the threshold"
        );
        assert_eq!(
            mask(0x0400, (0, 0)),
            0,
            "a bit XInput doesn't name is only raw"
        );
    }

    #[test]
    fn the_stick_and_the_d_pad_cancel_when_opposite() {
        let layout = xinput::default_layout();
        let stick = |x, buttons| xinput::state(buttons, (0, 0), (x, 0), (0, 0)).mask(&layout);
        assert_eq!(stick(i16::MAX, 0), RIGHT);
        assert_eq!(stick(i16::MIN, 0), LEFT);
        assert_eq!(stick(9000, 0), 0, "inside the deadzone");
        assert_eq!(stick(i16::MIN, 0x0008), 0, "stick left, d-pad right");
    }
}
