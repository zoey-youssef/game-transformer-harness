//! The player's two files (docs/tv.md, "Files"): `gth-tv.toml`, which says where things are
//! and who plays, written by the installer or by hand; and `remembered.toml` beside it, the
//! choices made on the screen, written by the program.

use std::env::consts::DLL_SUFFIX;
use std::path::{Path, PathBuf};

use gth_config::{GameConfig, Orientation};
use gth_play::game::GamePaths;
use serde::{Deserialize, Serialize};

use crate::picture::{Size, Turn};

/// `gth-tv.toml`. Every field but `jobs` is required: who recorded, under which licence and where
/// to is never a default. Relative paths are from the file's directory.
#[derive(Debug, Clone, PartialEq, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Setup {
    /// The game configs, `<games_dir>/<id>/game.toml`.
    pub games_dir: PathBuf,
    /// Holds `system/` and `states/` (docs/roms.md, "Data directory").
    pub data_dir: PathBuf,
    /// The core libraries. Apart from the data, which others may be allowed to write to:
    /// these run as the player.
    pub cores_dir: PathBuf,
    pub rom_dir: PathBuf,
    /// The `cores.lock` that pins the cores.
    pub lock: PathBuf,
    /// Runs go to `<recordings>/<game id>/`, practice tries to
    /// `<recordings>/practice/<game id>/`.
    pub recordings: PathBuf,
    /// The lists of spots to practise, `<practice>/<game id>/`.
    pub practice: PathBuf,
    /// A directory with one directory per long job running on this computer, where there is
    /// such a thing: a job in it is worth a warning before play.
    #[serde(default)]
    pub jobs: Option<PathBuf>,
    /// Who plays, and the recordings' SPDX licence.
    pub player: String,
    pub license: String,
}

impl Setup {
    pub fn load(path: &Path) -> Result<Setup, String> {
        let text = std::fs::read_to_string(path)
            .map_err(|error| format!("cannot read {}: {error}", path.display()))?;
        let mut setup: Setup =
            toml::from_str(&text).map_err(|error| format!("{}: {error}", path.display()))?;
        for (name, value) in [("player", &setup.player), ("license", &setup.license)] {
            if value.trim().is_empty() {
                return Err(format!("{}: {name} is empty", path.display()));
            }
        }
        let base = path.parent().unwrap_or(Path::new(""));
        for path in [
            &mut setup.games_dir,
            &mut setup.data_dir,
            &mut setup.cores_dir,
            &mut setup.rom_dir,
            &mut setup.lock,
            &mut setup.recordings,
            &mut setup.practice,
        ] {
            // An absolute path replaces the base.
            *path = base.join(&*path);
        }
        setup.jobs = setup.jobs.map(|path| base.join(path));
        Ok(setup)
    }

    /// The jobs running now, by the names of their directories.
    pub fn running_jobs(&self) -> Vec<String> {
        let entries = (self.jobs.iter()).flat_map(std::fs::read_dir).flatten();
        let mut jobs: Vec<String> = entries
            .flatten()
            .filter(|entry| entry.path().is_dir())
            .map(|entry| entry.file_name().to_string_lossy().into_owned())
            .collect();
        jobs.sort();
        jobs
    }

    /// Where the library of `core` is.
    pub fn core(&self, core: &str) -> PathBuf {
        self.cores_dir.join(format!("{core}_libretro{DLL_SUFFIX}"))
    }

    /// Where the files of a game on `core` are.
    pub fn game_paths(&self, core: &str) -> GamePaths {
        GamePaths {
            games_dir: self.games_dir.clone(),
            data_dir: self.data_dir.clone(),
            rom_dir: Some(self.rom_dir.clone()),
            core: Some(self.core(core)),
        }
    }
}

/// Writes `text` to the file at `path`, whole or not at all.
pub fn replace(path: &Path, text: &str) -> Result<(), String> {
    let partial = path.with_extension("toml.partial");
    std::fs::write(&partial, text)
        .and_then(|()| std::fs::rename(&partial, path))
        .map_err(|error| format!("cannot write {}: {error}", path.display()))
}

/// Whether a game's picture is taller than wide: each kind of game remembers its own turn,
/// since the TV stands for one kind and may lie for the other.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Kind {
    #[default]
    Vertical,
    Horizontal,
}

impl Kind {
    /// Cabinets with an upright screen are the games a config turns.
    pub fn of(game: &GameConfig) -> Kind {
        match game.orientation {
            Orientation::Deg0 => Kind::Horizontal,
            Orientation::Deg90 | Orientation::Deg270 => Kind::Vertical,
        }
    }
}

/// A display mode: what the screen is sent.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub struct Mode {
    pub width: u32,
    pub height: u32,
    pub millihertz: u32,
}

/// `remembered.toml`.
#[derive(Debug, Clone, PartialEq, Eq, Default, Serialize, Deserialize)]
#[serde(default)]
pub struct Remembered {
    /// The turn has been chosen once: until then the program starts by asking for it.
    pub turn_chosen: bool,
    pub turn_vertical: Turn,
    pub turn_horizontal: Turn,
    /// The kind of game played last, whose turn the list of games has.
    pub last: Kind,
    /// Its id: the list of games starts on it.
    pub last_game: String,
    pub size: Size,
    /// The display mode to play in; `None` for the desktop's.
    pub mode: Option<Mode>,
}

impl Remembered {
    /// What the file at `path` holds. A missing or broken one gives the defaults: its values
    /// are quickly chosen again, and a program that won't start can't be mended with a
    /// controller.
    pub fn load(path: &Path) -> Remembered {
        let text = std::fs::read_to_string(path).unwrap_or_default();
        toml::from_str(&text).unwrap_or_default()
    }

    /// Writes the file whole or not at all.
    pub fn save(&self, path: &Path) -> Result<(), String> {
        let text = toml::to_string(self).expect("plain values");
        replace(path, &text)
    }

    pub fn turn(&self, kind: Kind) -> Turn {
        match kind {
            Kind::Vertical => self.turn_vertical,
            Kind::Horizontal => self.turn_horizontal,
        }
    }

    pub fn turn_mut(&mut self, kind: Kind) -> &mut Turn {
        match kind {
            Kind::Vertical => &mut self.turn_vertical,
            Kind::Horizontal => &mut self.turn_horizontal,
        }
    }
}

#[cfg(test)]
mod tests {
    use gth_test_support::{TempDir, games_dir};

    use super::*;

    #[test]
    fn paths_are_from_the_files_directory() {
        let dir = TempDir::new("tv-setup");
        let path = dir.join("gth-tv.toml");
        let elsewhere = std::env::temp_dir().join("roms");
        let text = format!(
            "games_dir = 'games'\ndata_dir = 'data'\ncores_dir = 'cores'\nrom_dir = '{}'\nlock = 'cores.lock'\n\
             recordings = 'recordings'\npractice = 'practice'\nplayer = 'P'\nlicense = 'CC0-1.0'\n",
            elsewhere.display()
        );
        std::fs::write(&path, &text).unwrap();
        let setup = Setup::load(&path).unwrap();
        assert_eq!(setup.games_dir, dir.join("games"));
        assert_eq!(setup.rom_dir, elsewhere);
        assert_eq!(setup.running_jobs(), [""; 0], "no such directory");
        std::fs::write(&path, format!("{text}jobs = 'jobs'\n")).unwrap();
        let setup = Setup::load(&path).unwrap();
        assert_eq!(setup.running_jobs(), [""; 0], "it isn't there");
        std::fs::create_dir_all(dir.join("jobs/20261217-train")).unwrap();
        std::fs::write(dir.join("jobs/a file"), "").unwrap();
        assert_eq!(setup.running_jobs(), ["20261217-train"]);
        for (change, why) in [
            (
                text.replace("player = 'P'", "player = ' '"),
                "player is empty",
            ),
            (text.replace("license = 'CC0-1.0'\n", ""), "license"),
            (format!("{text}more = 1\n"), "more"),
        ] {
            std::fs::write(&path, change).unwrap();
            let error = Setup::load(&path).unwrap_err();
            assert!(
                error.contains(why) && error.contains("gth-tv.toml"),
                "{error}"
            );
        }
    }

    #[test]
    fn each_kind_of_game_remembers_its_turn() {
        let dir = TempDir::new("tv-setup");
        let path = dir.join("remembered.toml");
        assert_eq!(Remembered::load(&path), Remembered::default());
        let mut remembered = Remembered {
            turn_chosen: true,
            size: Size::Fill,
            ..Default::default()
        };
        *remembered.turn_mut(Kind::Vertical) = Turn::Left;
        remembered.save(&path).unwrap();
        let read = Remembered::load(&path);
        assert_eq!(read, remembered);
        assert_eq!(read.turn(Kind::Vertical), Turn::Left);
        assert_eq!(read.turn(Kind::Horizontal), Turn::None);
        std::fs::write(&path, "turn_vertical = 45").unwrap();
        assert_eq!(Remembered::load(&path), Remembered::default(), "broken");
    }

    #[test]
    fn upright_cabinets_are_vertical() {
        let kind = |id| Kind::of(&gth_play::game::load_config(&games_dir(), id).unwrap());
        assert_eq!(kind("gunbird"), Kind::Vertical);
        assert_eq!(kind("musha"), Kind::Horizontal);
    }
}
