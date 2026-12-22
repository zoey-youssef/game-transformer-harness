//! Input shared between Android's UI thread and the game thread (docs/android.md,
//! "Threading"). The UI thread updates the controllers' state ([`Pads`], behind a mutex) and
//! publishes the resulting mask to an atomic; the game thread reads that atomic once at the
//! start of each frame, so no frame waits on input. It takes the mutex only to release
//! everything when it stops play ([`Input::release_all`]).

use std::path::Path;
use std::sync::atomic::{AtomicU16, Ordering};
use std::sync::{Mutex, PoisonError};

use crate::bindings::{self, KeyAction, Pads};

/// See the module docs.
#[derive(Debug, Default)]
pub struct Input {
    pads: Mutex<Pads>,
    mask: AtomicU16,
}

impl Input {
    /// The mask for the frame about to run.
    pub fn mask(&self) -> u16 {
        self.mask.load(Ordering::Relaxed)
    }

    /// `Native.controllerAdded`: loads (or writes) the model's bindings file in `dir`. On
    /// an error the controller stays unknown and its events go to Android.
    pub fn add(&self, dir: &Path, device: i32, name: &str) -> Result<(), String> {
        let bindings = bindings::load(dir, name)?;
        self.update(|pads| pads.add(device, bindings));
        Ok(())
    }

    /// `Native.controllerRemoved`.
    pub fn remove(&self, device: i32) {
        self.update(|pads| pads.remove(device));
    }

    /// `Native.key`. [`KeyAction::Unbound`] for an unknown controller or key.
    pub fn key(&self, device: i32, code: i32, down: bool) -> KeyAction {
        self.update(|pads| {
            pads.pad(device)
                .map_or(KeyAction::Unbound, |pad| pad.key(code, down))
        })
    }

    /// `Native.axes`. Returns whether the controller is known.
    #[allow(clippy::too_many_arguments)] // Android's six axes, in `Native.axes`'s order
    pub fn axes(
        &self,
        device: i32,
        x: f32,
        y: f32,
        z: f32,
        rz: f32,
        hat_x: f32,
        hat_y: f32,
    ) -> bool {
        self.update(|pads| {
            pads.pad(device)
                .map(|pad| pad.axes(x, y, z, rz, hat_x, hat_y))
                .is_some()
        })
    }

    /// Releases everything every controller holds (a pause: the app may be going to the
    /// background, where key-up events never arrive). The controllers stay known, so
    /// their next events still reach the game and the hotkeys. Called by the game thread as
    /// it stops play, so every frame before that is recorded with what the player held.
    pub fn release_all(&self) {
        self.update(Pads::release_all);
    }

    fn update<R>(&self, change: impl FnOnce(&mut Pads) -> R) -> R {
        let mut pads = self.pads.lock().unwrap_or_else(PoisonError::into_inner);
        let result = change(&mut pads);
        self.mask.store(pads.mask(), Ordering::Relaxed);
        result
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::bindings::Hotkey;
    use crate::keys::AndroidKey;
    use gth_config::RetroButton;

    #[test]
    fn the_published_mask_follows_every_change() {
        let dir = std::env::temp_dir().join(format!("gth-android-input-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        let input = Input::default();
        // Before `add`, the controller's events are Android's.
        assert_eq!(
            input.key(3, AndroidKey::ButtonA.code(), true),
            KeyAction::Unbound
        );
        assert!(!input.axes(3, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0));
        input.add(&dir, 3, "pad").unwrap();
        assert_eq!(
            input.key(3, AndroidKey::ButtonA.code(), true),
            KeyAction::Button
        );
        assert!(input.axes(3, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0));
        assert_eq!(
            input.mask(),
            RetroButton::B.bit() | RetroButton::Right.bit()
        );
        assert_eq!(
            input.key(3, AndroidKey::ButtonThumbL.code(), true),
            KeyAction::Hotkey(Hotkey::Pause)
        );
        input.remove(3);
        assert_eq!(input.mask(), 0);
        std::fs::remove_dir_all(&dir).unwrap();
    }

    /// Every pause releases: a controller forgotten there would send its next keys to
    /// Android (where B is Back) and lose the pause hotkey.
    #[test]
    fn releasing_lets_go_of_what_is_held_and_keeps_the_controllers() {
        let dir =
            std::env::temp_dir().join(format!("gth-android-input-release-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        let input = Input::default();
        input.add(&dir, 3, "pad").unwrap();
        input.key(3, AndroidKey::ButtonA.code(), true);
        input.key(3, AndroidKey::ButtonThumbL.code(), true);
        input.axes(3, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0);
        assert_ne!(input.mask(), 0);

        input.release_all();
        assert_eq!(input.mask(), 0);
        // Still known, and a key held across the release counts as a new press.
        assert_eq!(
            input.key(3, AndroidKey::ButtonA.code(), true),
            KeyAction::Button
        );
        assert_eq!(input.mask(), RetroButton::B.bit());
        assert_eq!(
            input.key(3, AndroidKey::ButtonThumbL.code(), true),
            KeyAction::Hotkey(Hotkey::Pause)
        );
        assert!(input.axes(3, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0));
        std::fs::remove_dir_all(&dir).unwrap();
    }
}
