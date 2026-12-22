//! What the Home screen lists (docs/android.md, "JNI contract", `Native.library`): every
//! game in the bundled `games/` with what it still needs before it can be played, found
//! the way `gth_play::game::load` finds it, so "ready" here means `Native.open` will load.
//!
//! No core is loaded: this only reads configs and hashes files, so it is safe while a game
//! is open (one core per process doesn't apply). It hashes every file in the ROM directory
//! and each core once per call: call it off the UI thread.

use std::collections::BTreeMap;
use std::path::{Path, PathBuf};

use gth_config::CoresLock;
use gth_play::game::{core_library, load_config};
use serde::{Deserialize, Serialize};

use crate::resume::Resume;

/// `Native.library`'s argument: the directories of `OpenConfig`, without a game.
#[derive(Debug, Clone, PartialEq, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct LibraryQuery {
    pub games_dir: PathBuf,
    pub data_dir: PathBuf,
    pub rom_dir: PathBuf,
    pub lock: PathBuf,
    pub states_dir: PathBuf,
}

impl LibraryQuery {
    /// Parses `Native.library`'s argument. Errors name the field, for the app to show.
    pub fn parse(json: &str) -> Result<LibraryQuery, String> {
        serde_json::from_str(json).map_err(|error| format!("invalid library query: {error}"))
    }
}

/// One game, as `GameStatus.kt` parses it.
#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct GameStatus {
    pub id: String,
    /// The name to show: `game.toml`'s `title`, or the id without one.
    pub title: String,
    pub core: String,
    /// The content file's name in `game.toml`, for "push this ROM" (any file with its hash
    /// is found, whatever it is called).
    pub content_file: String,
    pub has_content: bool,
    /// The directory the content was found in: the one its parent sets must be in too.
    pub content_dir: Option<String>,
    /// Parent sets missing beside the content (clones), by the names the core wants.
    pub missing_parents: Vec<String>,
    /// BIOS files missing from `<data_dir>/system/`.
    pub missing_bios: Vec<String>,
    /// The core's library is in `<data_dir>/cores/` (an APK built without cores has none).
    pub has_core: bool,
    /// It is the build `cores.lock` pins for this target: recordings keep `[core.lock]`.
    pub core_pinned: bool,
    /// A resume state exists: "Continue" goes on from it.
    pub has_resume: bool,
    /// `game.toml` didn't load; the other fields are then empty or false.
    pub error: Option<String>,
}

impl GameStatus {
    /// Whether `Native.open` will load it.
    pub fn ready(&self) -> bool {
        self.error.is_none()
            && self.has_content
            && self.has_core
            && self.missing_parents.is_empty()
            && self.missing_bios.is_empty()
    }
}

/// Every game under `query.games_dir`, sorted by id.
pub fn library(query: &LibraryQuery) -> Result<Vec<GameStatus>, String> {
    let lock = CoresLock::load(&query.lock).map_err(|e| e.to_string())?;
    let entries = std::fs::read_dir(&query.games_dir)
        .map_err(|e| format!("{}: {e}", query.games_dir.display()))?;
    let mut ids: Vec<String> = entries
        .filter_map(|entry| entry.ok())
        .filter(|entry| entry.path().join("game.toml").is_file())
        .filter_map(|entry| entry.file_name().into_string().ok())
        .collect();
    ids.sort();
    // Hashing a core is the slow part, and several games share one.
    let mut pinned: BTreeMap<String, bool> = BTreeMap::new();
    Ok(ids
        .into_iter()
        .map(|id| status(&id, query, &lock, &mut pinned))
        .collect())
}

fn status(
    id: &str,
    query: &LibraryQuery,
    lock: &CoresLock,
    pinned: &mut BTreeMap<String, bool>,
) -> GameStatus {
    let mut status = GameStatus {
        id: id.to_owned(),
        title: id.to_owned(),
        core: String::new(),
        content_file: String::new(),
        has_content: false,
        content_dir: None,
        missing_parents: Vec::new(),
        missing_bios: Vec::new(),
        has_core: false,
        core_pinned: false,
        has_resume: Resume::new(&query.states_dir, id).exists(),
        error: None,
    };
    let game = match load_config(&query.games_dir, id) {
        Ok(game) => game,
        Err(error) => {
            status.error = Some(error);
            return status;
        }
    };
    status.title = game.title_or(id).to_owned();
    status.core.clone_from(&game.core);
    status.content_file.clone_from(&game.content.file);
    let names = |specs: Vec<&gth_config::FileSpec>| specs.iter().map(|s| s.file.clone()).collect();
    let checked = (|| -> gth_config::Result<()> {
        if let Some(content) = game.find_content(&query.rom_dir)? {
            status.has_content = true;
            status.content_dir = content.parent().map(|dir| dir.display().to_string());
            status.missing_parents = names(game.missing_parents(&content)?);
        }
        status.missing_bios = names(game.missing_bios(&query.data_dir.join("system"))?);
        Ok(())
    })();
    if let Err(error) = checked {
        status.error = Some(format!("{id}: {error}"));
    }
    let core_path = core_library(&query.data_dir, &game.core);
    status.has_core = core_path.is_file();
    status.core_pinned = status.has_core
        && *pinned
            .entry(game.core.clone())
            .or_insert_with(|| is_pinned(lock, &game.core, &core_path));
    status
}

fn is_pinned(lock: &CoresLock, core: &str, path: &Path) -> bool {
    let target = gth_build_info::build_info()["target"];
    lock.pinned(core, target, path).is_some()
}

/// [`library`] as `Native.library` returns it: a JSON array.
pub fn library_json(query_json: &str) -> Result<String, String> {
    let query = LibraryQuery::parse(query_json)?;
    Ok(serde_json::to_string(&library(&query)?).expect("the statuses serialize"))
}

#[cfg(test)]
mod tests {
    use gth_test_support::TempDir;

    use super::*;

    /// A game whose content is the three bytes `abc`, with a parent set.
    const GAME: &str = r#"
core = "c"
settle_frames = 0
orientation = 0
buttons = { a = "shot" }
reset = { state = { file = "s.state", sha1 = "a9993e364706816aba3e25717850c26c9cd0d89d" } }
episode = { terminate = "1" }

[content]
file = "c.bin"
size = 3
sha1 = "a9993e364706816aba3e25717850c26c9cd0d89d"
crc32 = "352441c2"

[[content.parents]]
file = "parent.zip"
members = [{ name = "p", size = 3, crc32 = "352441c2", sha1 = "a9993e364706816aba3e25717850c26c9cd0d89d" }]
"#;

    #[test]
    fn a_games_directory_is_where_its_content_is() {
        let dir = TempDir::new("library-content-dir");
        let at = |path: &str| dir.0.join(path);
        std::fs::create_dir_all(at("games/g")).unwrap();
        std::fs::create_dir_all(at("roms/sub")).unwrap();
        std::fs::write(at("games/g/game.toml"), GAME).unwrap();
        std::fs::copy(
            concat!(env!("CARGO_MANIFEST_DIR"), "/../../cores.lock"),
            at("cores.lock"),
        )
        .unwrap();
        let query = LibraryQuery {
            games_dir: at("games"),
            data_dir: at("data"),
            rom_dir: at("roms"),
            lock: at("cores.lock"),
            states_dir: at("states"),
        };
        let game = || library(&query).unwrap().remove(0);
        assert_eq!(game().error, None);
        assert_eq!(game().title, "g", "the id, without a title");
        let titled = format!("title = \"The Game\"\n{GAME}");
        std::fs::write(at("games/g/game.toml"), titled).unwrap();
        assert_eq!(game().title, "The Game");
        assert_eq!((game().has_content, game().content_dir), (false, None));
        std::fs::write(at("roms/sub/renamed.bin"), b"abc").unwrap();
        let found = game();
        assert_eq!(
            found.content_dir,
            Some(at("roms").join("sub").display().to_string())
        );
        assert_eq!(found.missing_parents, ["parent.zip"]);
        std::fs::write(at("roms/sub/parent.zip"), b"").unwrap();
        assert!(game().missing_parents.is_empty(), "found beside it");
    }
}
