//! The games there are, and whether each can be played here.

use std::path::Path;

use gth_config::GameConfig;

use crate::setup::Setup;

/// A game the player lists.
#[derive(Debug, Clone)]
pub struct Game {
    pub id: String,
    pub title: String,
    pub config: GameConfig,
}

/// Titles that can't be made from the id.
const TITLES: [(&str, &str); 10] = [
    ("batsugunsp", "Batsugun Special Version"),
    ("bgaregga", "Battle Garegga"),
    ("ddp3", "DoDonPachi III"),
    ("ddpdojblk", "DoDonPachi DaiOuJou Black Label"),
    ("gradius-nes", "Gradius"),
    ("ket", "Ketsui"),
    ("musha", "M.U.S.H.A."),
    ("s1945", "Strikers 1945"),
    ("thunder-force-3", "Thunder Force III"),
    ("truxton-md", "Truxton"),
];

/// The name to show for a game's id.
pub fn title(id: &str) -> String {
    if let Some((_, title)) = TITLES.iter().find(|(known, _)| *known == id) {
        return (*title).to_owned();
    }
    let words = id.split('-').map(|word| {
        let mut letters = word.chars();
        (letters.next()).map_or(String::new(), |first| {
            first.to_uppercase().chain(letters).collect()
        })
    });
    words.collect::<Vec<String>>().join(" ")
}

/// The games in `games_dir`, by title.
pub fn list(games_dir: &Path) -> Result<Vec<Game>, String> {
    let cannot = |error| format!("cannot list {}: {error}", games_dir.display());
    let mut games = Vec::new();
    for entry in std::fs::read_dir(games_dir).map_err(cannot)? {
        let path = entry.map_err(cannot)?.path().join("game.toml");
        let Some(id) = (path.parent().and_then(Path::file_name)).and_then(|name| name.to_str())
        else {
            continue;
        };
        if path.exists() {
            games.push(Game {
                id: id.to_owned(),
                title: title(id),
                config: GameConfig::load(&path).map_err(|error| error.to_string())?,
            });
        }
    }
    games.sort_by(|a, b| a.title.cmp(&b.title));
    Ok(games)
}

/// Why `game` can't be played here, in a few words, if it can't. Hashes files in the ROM
/// directory, so it may take seconds.
pub fn missing(game: &GameConfig, setup: &Setup) -> Option<String> {
    let names = |files: Vec<&gth_config::FileSpec>| {
        (files.iter().map(|spec| spec.file.as_str()))
            .collect::<Vec<_>>()
            .join(", ")
    };
    let content = match game.find_content(&setup.rom_dir) {
        Ok(Some(content)) => content,
        Ok(None) => return Some("no ROM".into()),
        Err(error) => return Some(error.to_string()),
    };
    match game.missing_parents(&content) {
        Ok(parents) if parents.is_empty() => {}
        Ok(parents) => return Some(format!("needs {}", names(parents))),
        Err(error) => return Some(error.to_string()),
    }
    match game.missing_bios(&setup.data_dir.join("system")) {
        Ok(bios) if bios.is_empty() => {}
        Ok(bios) => return Some(format!("needs {}", names(bios))),
        Err(error) => return Some(error.to_string()),
    }
    (!setup.core(&game.core).exists()).then(|| "no emulator core".into())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn titles() {
        assert_eq!(title("gunbird"), "Gunbird");
        assert_eq!(title("donkey-kong-country"), "Donkey Kong Country");
        assert_eq!(title("s1945"), "Strikers 1945");
        let games = list(&gth_test_support::games_dir()).unwrap();
        assert!(games.iter().any(|game| game.id == "gunbird"));
        for (id, _) in TITLES {
            assert!(games.iter().any(|game| game.id == id), "{id} is no game");
        }
    }
}
