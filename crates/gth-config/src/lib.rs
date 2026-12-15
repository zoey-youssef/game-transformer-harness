//! Game and core config types (serde, TOML): `game.toml` (docs/games.md), `cores.lock`
//! (docs/cores.md), RAM variables, RAM search scripts, the episode condition and the action
//! space (docs/actions.md). Parsing validates everything it can without a core, so a config
//! that loads is one the harness can use. `roms` finds the user's ROM directory and files in
//! it (`disc` a disc's cue sheet and tracks), and `audit` checks them by hash (docs/roms.md).

mod actions;
mod audit;
mod condition;
mod disc;
mod game;
mod lock;
mod ram;
mod ramsearch;
mod roms;

pub use actions::{Action, ActionSpace, Direction, Gamepad};
pub use audit::{Entry, FileAudit, Found, GameAudit, MemberAudit, Role, Status};
pub use condition::Condition;
pub use disc::{cue_files, cue_layout, cue_layout_sha1, disc_tracks, is_cue};
pub use game::{
    Crop, Episode, FileSpec, GameConfig, Hashes, Member, Orientation, Reset, ResetStep,
    RetroButton, RewardWeights, Slot, SpriteHw, StateFile, Track,
};
pub use lock::{ANDROID_TARGET, CoreLock, CoresLock, asset_name, library_file};
pub use ram::{Encoding, Location, MemoryId, RamSum, RamValue, RamVar, Term};
pub use ramsearch::{Relation, SearchScript, SearchStep, Space, View};
pub use roms::{
    check_file, find_file, rom_dir, sha1_file, sha1_hex, sha256_file, user_config_path,
};

/// Everything that can go wrong reading a config. Not `#[non_exhaustive]`: `gth-py` maps every
/// variant to a Python exception.
#[derive(Debug, thiserror::Error)]
pub enum Error {
    /// A file couldn't be read.
    #[error("cannot read {path}: {source}")]
    Io {
        path: String,
        source: std::io::Error,
    },
    /// A config doesn't parse or breaks a rule; `what` names the file or value.
    #[error("invalid {what}: {reason}")]
    Invalid { what: String, reason: String },
}

pub type Result<T, E = Error> = std::result::Result<T, E>;

fn invalid(what: impl Into<String>, reason: impl Into<String>) -> Error {
    Error::Invalid {
        what: what.into(),
        reason: reason.into(),
    }
}

/// Reads `path` as text, for the `load` functions.
fn read(path: &std::path::Path) -> Result<String> {
    std::fs::read_to_string(path).map_err(|source| Error::Io {
        path: path.display().to_string(),
        source,
    })
}
