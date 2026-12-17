//! Buttons from a file instead of a controller, for unattended runs of the real program
//! (docs/tv.md, "Tests"): each line is a number of steps and the buttons held for them
//! (`30 b down`), by their RetroPad names. A step is a game frame in play and a menu's frame
//! in menus.

use gth_config::RetroButton;
use serde::Deserialize as _;
use serde::de::{IntoDeserializer as _, value::StrDeserializer};

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Drive {
    /// Steps and their buttons, the next last.
    left: Vec<(u32, u16)>,
}

impl Drive {
    pub fn parse(text: &str) -> Result<Drive, String> {
        let mut left = Vec::new();
        for (number, line) in (1..).zip(text.lines()) {
            let line = line.split('#').next().unwrap_or("");
            let mut words = line.split_whitespace();
            let Some(steps) = words.next() else { continue };
            let steps = (steps.parse()).map_err(|_| format!("line {number}: no number first"))?;
            let mut mask = 0;
            for name in words {
                let name: StrDeserializer<'_, serde::de::value::Error> = name.into_deserializer();
                let button = RetroButton::deserialize(name);
                mask |= (button.map_err(|error| format!("line {number}: {error}"))?).bit();
            }
            left.push((steps, mask));
        }
        left.reverse();
        Ok(Drive { left })
    }

    /// The buttons of the next step, or `None` at the end.
    pub fn next_step(&mut self) -> Option<u16> {
        while self.left.last().is_some_and(|(steps, _)| *steps == 0) {
            self.left.pop();
        }
        let (steps, mask) = self.left.last_mut()?;
        *steps -= 1;
        Some(*mask)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn steps_come_one_at_a_time() {
        let mut drive = Drive::parse("# start\n2\n\n1 b down # shot\n0 a\n1 select start").unwrap();
        let b = RetroButton::B.bit() | RetroButton::Down.bit();
        let chord = RetroButton::Select.bit() | RetroButton::Start.bit();
        let steps: Vec<u16> = std::iter::from_fn(|| drive.next_step()).collect();
        assert_eq!(steps, [0, 0, b, chord]);
        assert!(Drive::parse("b").unwrap_err().contains("line 1"));
        assert!(Drive::parse("1\n1 fire").unwrap_err().contains("fire"));
    }
}
