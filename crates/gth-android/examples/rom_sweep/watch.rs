//! The variables the sweep watches for deaths: a copy of `Session::new`'s selection (which
//! `Session` keeps private), pinned to it by `crates/gth-android/tests/rom_sweep_watch.rs`,
//! which includes this file and compares the deaths each counts on the test core.

use gth_config::{GameConfig, RamVar};
use gth_core::Core;
use gth_play::session::Watch;

/// The RAM variables a `Session` watches for `game`.
#[derive(Debug, Clone, Copy)]
pub struct Watcher {
    lives: Option<RamVar>,
    playing: Option<RamVar>,
    game_over: Option<RamVar>,
}

impl Watcher {
    /// `auto_rewind`: the session's rewind mode is `Auto`, so `lives` and the `playing` and
    /// `game_over` the game names are all readable. Otherwise nothing is watched.
    pub fn new(game: &GameConfig, auto_rewind: bool) -> Watcher {
        let var = |name: &str| game.ram.get(name).copied().filter(|_| auto_rewind);
        Watcher {
            lives: var("lives"),
            playing: var("playing"),
            game_over: var("game_over"),
        }
    }

    /// Whether deaths count only in play (the game has a watched `playing`).
    pub fn watches_playing(&self) -> bool {
        self.playing.is_some()
    }

    pub fn watches_lives(&self) -> bool {
        self.lives.is_some()
    }

    /// The watched values now, as `Session` reads them after a frame.
    pub fn read(&self, core: &mut Core) -> Watch {
        let mut one = |name, var: Option<RamVar>| core.read_ram(name, &var?).ok();
        Watch {
            lives: one("lives", self.lives),
            playing: one("playing", self.playing),
            game_over: one("game_over", self.game_over),
        }
    }
}
