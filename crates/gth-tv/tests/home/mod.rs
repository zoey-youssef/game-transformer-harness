//! A player's files on the test core, for the tests that run the player.

use std::path::PathBuf;

use gth_play::game::GamePaths;
use gth_test_support::{TempDir, games_dir, testcore_path};
use gth_tv::setup::Setup;

const CONTENT: &[u8] = b"gth-testcore content: seeds the test core's PRNG\n";
const BIOS: &[u8] = b"gth-testcore stand-in BIOS: the test core reads none\n";

/// A player's files in a temporary directory: the test core's game, complete, and Gunbird
/// without its ROM.
pub struct Home {
    pub dir: TempDir,
    pub setup: Setup,
}

// Each test file uses its own part of this.
#[allow(dead_code)]
impl Home {
    pub fn new() -> Home {
        let dir = TempDir::new("tv-app");
        let write = |path: &str, bytes: &[u8]| {
            let path = dir.join(path);
            std::fs::create_dir_all(path.parent().unwrap()).unwrap();
            std::fs::write(path, bytes).unwrap();
        };
        for id in ["testcore", "gunbird"] {
            let config = std::fs::read(games_dir().join(id).join("game.toml")).unwrap();
            write(&format!("games/{id}/game.toml"), &config);
        }
        write("roms/testcore.gthc", CONTENT);
        // Archives are looked for by name only.
        write("roms/gth_testcore_parent.zip", BIOS);
        write("data/system/gth_testcore_bios.bin", BIOS);
        write("data/system/gth/gth_testcore_bios.zip", BIOS);
        let setup = Setup {
            games_dir: dir.join("games"),
            data_dir: dir.join("data"),
            cores_dir: dir.join("cores"),
            rom_dir: dir.join("roms"),
            lock: games_dir().join("../cores.lock"),
            recordings: dir.join("recordings"),
            practice: dir.join("practice"),
            jobs: Some(dir.join("jobs")),
            player: "Tester".into(),
            license: "CC0-1.0".into(),
        };
        std::fs::create_dir_all(&setup.cores_dir).unwrap();
        std::fs::copy(testcore_path(), setup.core("gth_testcore")).unwrap();
        Home { dir, setup }
    }

    /// Where a replay finds the test core's game.
    pub fn paths(&self) -> GamePaths {
        self.setup.game_paths("gth_testcore")
    }

    pub fn remembered(&self) -> PathBuf {
        self.dir.join("remembered.toml")
    }

    /// The recordings there are, by name.
    pub fn recordings(&self) -> Vec<PathBuf> {
        self.recordings_in("testcore")
    }

    pub fn recordings_in(&self, dir: &str) -> Vec<PathBuf> {
        let Ok(entries) = std::fs::read_dir(self.setup.recordings.join(dir)) else {
            return Vec::new();
        };
        let mut found: Vec<PathBuf> = (entries.map(|e| e.unwrap().path()))
            .filter(|path| path.extension().is_some_and(|e| e == "gthrec"))
            .collect();
        found.sort();
        found
    }
}
