//! Bindings files: which keys and controller buttons press which RetroPad buttons
//! (docs/human-play.md, "Bindings").
//!
//! They live in `bindings/` beside the user config file (`gth_config::user_config_path`). A
//! missing file is written from a template on first use, so every value in play is in a file
//! the player can read and change.
//!
//! This module holds what every front end shares: controller files generic over the
//! button type (stick settings and button lists), the hotkey clash checks, and finding,
//! creating and loading the files. The desktop's keyboard (winit `KeyCode`) and gamepad
//! (gilrs `Button`) types and templates are in [`desktop`] (feature `desktop`), re-exported
//! here.

use std::collections::BTreeMap;
use std::fmt::Debug;
use std::path::{Path, PathBuf};

use gth_config::RetroButton;
use serde::de::DeserializeOwned;
use serde::{Deserialize, Serialize};

use crate::input::StickMap;

#[cfg(feature = "desktop")]
pub mod desktop;
#[cfg(feature = "desktop")]
pub use desktop::*;

/// Which stick drives the d-pad.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Stick {
    Left,
    Right,
}

/// One controller model, with buttons of type `B` (gilrs's on the desktop).
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ControllerBindings<B> {
    /// See [`StickMap::new`].
    pub deadzone: f32,
    pub diagonal_degrees: f32,
    /// Sticks that drive the d-pad, besides the d-pad itself.
    pub sticks: Vec<Stick>,
    pub buttons: BTreeMap<RetroButton, Vec<B>>,
}

impl<B: Copy> ControllerBindings<B> {
    pub fn stick_map(&self) -> StickMap {
        StickMap::new(self.deadzone, self.diagonal_degrees).expect("checked when parsed")
    }

    /// The mask bits of the buttons for which `pressed` holds.
    pub fn mask(&self, pressed: impl Fn(B) -> bool) -> u16 {
        mask(&self.buttons, pressed)
    }
}

/// The mask bits of the RetroPad buttons with an input for which `pressed` holds.
pub fn mask<T: Copy>(buttons: &BTreeMap<RetroButton, Vec<T>>, pressed: impl Fn(T) -> bool) -> u16 {
    buttons
        .iter()
        .filter(|(_, inputs)| inputs.iter().any(|&input| pressed(input)))
        .fold(0, |mask, (button, _)| mask | button.bit())
}

/// Parses a controller file whose buttons are `B`s; `what` names it in errors.
pub fn parse_controller<B: DeserializeOwned>(
    text: &str,
    what: &str,
) -> Result<ControllerBindings<B>, String> {
    let bindings: ControllerBindings<B> =
        toml::from_str(text).map_err(|error| format!("invalid {what}: {error}"))?;
    StickMap::new(bindings.deadzone, bindings.diagonal_degrees)
        .map_err(|error| format!("invalid {what}: {error}"))?;
    Ok(bindings)
}

/// Checks that no two `hotkeys` (input, hotkey name) share an input and that none is also
/// bound to a RetroPad button in `buttons`; `what` names the file in errors.
pub fn check_hotkeys<T: PartialEq + Debug>(
    hotkeys: &[(T, &str)],
    buttons: &BTreeMap<RetroButton, Vec<T>>,
    what: &str,
) -> Result<(), String> {
    for (i, (key, name)) in hotkeys.iter().enumerate() {
        if let Some((_, other)) = hotkeys[..i].iter().find(|(k, _)| k == key) {
            return Err(format!(
                "invalid {what}: hotkeys {other} and {name} share {key:?}"
            ));
        }
        if let Some((button, _)) = buttons.iter().find(|(_, keys)| keys.contains(key)) {
            return Err(format!(
                "invalid {what}: {key:?} is both hotkey {name} and button {button:?}"
            ));
        }
    }
    Ok(())
}

/// The bindings directory: `bindings/` beside the user config file.
pub fn bindings_dir() -> Option<PathBuf> {
    Some(gth_config::user_config_path()?.parent()?.join("bindings"))
}

/// The file of a controller model: `gamepad-<name>.toml`, with every character but ASCII
/// letters, digits and `-` replaced by `_`.
pub fn gamepad_file(name: &str) -> String {
    let name: String = name
        .chars()
        .map(|c| {
            if c.is_ascii_alphanumeric() || c == '-' {
                c
            } else {
                '_'
            }
        })
        .collect();
    format!("gamepad-{name}.toml")
}

/// Reads `path`, first writing `template` there if it doesn't exist (and saying so), then
/// parses it with `parse`.
pub fn load_or_create<T>(
    path: &Path,
    template: &str,
    parse: impl Fn(&str, &str) -> Result<T, String>,
) -> Result<T, String> {
    if !path.exists() {
        if let Some(parent) = path.parent() {
            std::fs::create_dir_all(parent)
                .map_err(|error| format!("cannot create {}: {error}", parent.display()))?;
        }
        std::fs::write(path, template)
            .map_err(|error| format!("cannot write {}: {error}", path.display()))?;
        eprintln!(
            "gth-play: wrote default bindings to {}; edit it to change them",
            path.display()
        );
    }
    let text = std::fs::read_to_string(path)
        .map_err(|error| format!("cannot read {}: {error}", path.display()))?;
    parse(&text, &path.display().to_string())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[derive(Debug, Clone, Copy, PartialEq, Deserialize)]
    enum Pad {
        Cross,
        Circle,
    }

    #[test]
    fn controller_files_take_any_button_type() {
        let text = "deadzone = 0.4\ndiagonal_degrees = 30.0\nsticks = [\"right\"]\n\
                    [buttons]\nb = [\"Cross\"]\na = [\"Circle\", \"Cross\"]\n";
        let pad: ControllerBindings<Pad> = parse_controller(text, "pad").unwrap();
        assert_eq!(pad.sticks, [Stick::Right]);
        assert_eq!(pad.stick_map(), StickMap::new(0.4, 30.0).unwrap());
        assert_eq!(
            pad.mask(|b| b == Pad::Cross),
            RetroButton::A.bit() | RetroButton::B.bit()
        );
        let error = parse_controller::<Pad>(&text.replace("Cross\"]\na", "Square\"]\na"), "pad")
            .unwrap_err();
        assert!(error.contains("invalid pad"), "{error}");
    }

    #[test]
    fn hotkey_clashes_are_refused() {
        let buttons = BTreeMap::from([(RetroButton::Start, vec![Pad::Circle])]);
        assert_eq!(
            check_hotkeys(&[(Pad::Cross, "pause")], &buttons, "f"),
            Ok(())
        );
        let error = check_hotkeys(
            &[(Pad::Cross, "pause"), (Pad::Cross, "quit")],
            &buttons,
            "f",
        )
        .unwrap_err();
        assert_eq!(error, "invalid f: hotkeys pause and quit share Cross");
        let error = check_hotkeys(&[(Pad::Circle, "pause")], &buttons, "f").unwrap_err();
        assert_eq!(
            error,
            "invalid f: Circle is both hotkey pause and button Start"
        );
    }

    #[test]
    fn gamepad_files_are_safe_names() {
        assert_eq!(
            gamepad_file("Xbox Wireless Controller"),
            "gamepad-Xbox_Wireless_Controller.toml"
        );
        assert_eq!(gamepad_file("8BitDo/Pro 2"), "gamepad-8BitDo_Pro_2.toml");
    }
}
