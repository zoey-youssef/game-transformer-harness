//! What Kotlin passes to `Native.open`: one JSON object (docs/android.md, "JNI contract").
//! Every field is required: where files live is the app's choice (`StorageLayout.kt`), and who
//! recorded, under which license and how far a rewind goes are the player's.

use std::num::NonZeroU32;
use std::path::PathBuf;

use gth_play::game::GamePaths;
use serde::Deserialize;

/// Frames between two desync checks in every phone recording (60, as the
/// reference credits). Fixed, not a setting: Settings shows it read-only
/// (`Native.checksEvery`).
pub const CHECKS_EVERY: NonZeroU32 = NonZeroU32::new(60).unwrap();

/// Seconds after which a running recording is finished and the next one starts at once from
/// the current state, so a killed process loses at most this much.
pub const SPLIT_SECONDS: u32 = 300;

/// The longest rewind, as `gth-play --rewind-seconds` (docs/human-play.md).
pub const MAX_REWIND_SECONDS: f64 = 600.0;

/// `Native.open`'s argument.
#[derive(Debug, Clone, PartialEq, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct OpenConfig {
    pub game_id: String,
    /// Game configs: `<games_dir>/<game_id>/game.toml` (the APK's `games/`, copied out).
    pub games_dir: PathBuf,
    /// Holds `cores/` and `system/`, as a desktop data directory (docs/roms.md).
    pub data_dir: PathBuf,
    /// The user's ROMs, pushed over adb. Found by hash, so names don't matter.
    pub rom_dir: PathBuf,
    /// The `cores.lock` bundled in the APK: a recording keeps `[core.lock]` only when the
    /// loaded core is the build it pins for this target.
    pub lock: PathBuf,
    /// Finished and running recordings (`*.gthrec`), until the Mac confirms them.
    pub recordings_dir: PathBuf,
    /// Resume states: `<states_dir>/<game_id>.resume` (`resume.rs`).
    pub states_dir: PathBuf,
    /// `gamepad-<name>.toml` files (`bindings.rs`).
    pub bindings_dir: PathBuf,
    pub player: String,
    pub license: String,
    /// Asked per game on first play; 0 turns rewinds off.
    pub rewind_seconds: f64,
}

impl OpenConfig {
    /// Parses and checks the JSON. Errors name the field, for the app to show.
    pub fn parse(json: &str) -> Result<OpenConfig, String> {
        let config: OpenConfig =
            serde_json::from_str(json).map_err(|error| format!("invalid open config: {error}"))?;
        for (name, value) in [("player", &config.player), ("license", &config.license)] {
            if value.trim().is_empty() {
                return Err(format!(
                    "invalid open config: {name} is empty (set it in Settings)"
                ));
            }
        }
        let seconds = config.rewind_seconds;
        if !(0.0..=MAX_REWIND_SECONDS).contains(&seconds) {
            return Err(format!(
                "invalid open config: rewind_seconds is {seconds}, not in 0..={MAX_REWIND_SECONDS}"
            ));
        }
        Ok(config)
    }

    /// Where `gth_play::game::load` looks.
    pub fn game_paths(&self) -> GamePaths {
        GamePaths {
            games_dir: self.games_dir.clone(),
            data_dir: self.data_dir.clone(),
            rom_dir: Some(self.rom_dir.clone()),
            core: None,
        }
    }

    /// `rewind_seconds` in frames at `fps`, as `gth-play` rounds it: 0 for no rewinds, at
    /// least one frame otherwise.
    pub fn rewind_frames(&self, fps: f64) -> u64 {
        if self.rewind_seconds == 0.0 {
            0
        } else {
            ((self.rewind_seconds * fps).round() as u64).max(1)
        }
    }
}

#[cfg(test)]
pub(crate) mod tests {
    use super::*;

    /// A config whose every directory is `dir/<name>`.
    pub(crate) fn json(dir: &str) -> String {
        format!(
            r#"{{"game_id": "testcore", "games_dir": "{dir}/games", "data_dir": "{dir}/data",
            "rom_dir": "{dir}/roms", "lock": "{dir}/cores.lock",
            "recordings_dir": "{dir}/recordings", "states_dir": "{dir}/states",
            "bindings_dir": "{dir}/bindings", "rewind_seconds": 3, "player": "p",
            "license": "CC-BY-4.0"}}"#
        )
    }

    #[test]
    fn parses_and_names_what_is_wrong() {
        let config = OpenConfig::parse(&json("/d")).unwrap();
        assert_eq!(config.game_paths().rom_dir, Some(PathBuf::from("/d/roms")));
        assert_eq!(config.rewind_frames(60.0), 180);
        let error = |from: &str, to: &str| OpenConfig::parse(&json("/d").replace(from, to));
        assert!(error("\"p\"", "\" \"").unwrap_err().contains("player"));
        assert!(error("CC-BY-4.0", "").unwrap_err().contains("license"));
        assert!(error("\"rewind_seconds\": 3", "\"rewind_seconds\": 601").is_err());
        assert!(
            error("\"rewind_seconds\": 3,", "")
                .unwrap_err()
                .contains("rewind_seconds")
        );
        // The app's own settings (how the view is scaled) aren't this side's: refused.
        assert!(
            error(
                "\"rewind_seconds\": 3,",
                "\"rewind_seconds\": 3, \"scale\": \"integer\","
            )
            .unwrap_err()
            .contains("scale")
        );
        let off = error("\"rewind_seconds\": 3", "\"rewind_seconds\": 0").unwrap();
        assert_eq!(off.rewind_frames(60.0), 0);
    }
}
