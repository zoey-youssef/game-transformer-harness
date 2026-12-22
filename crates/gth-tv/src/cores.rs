//! The list of core builds the installer downloads (docs/tv.md, "Installing").

use std::path::Path;

use gth_config::CoresLock;

/// Where the cores workflow publishes the builds (docs/cores.md).
const RELEASES: &str = "https://github.com/zoey-youssef/game-transformer-harness/releases/download";

/// A line for each core `lock` pins for `target`: the file's name, its download and its
/// SHA-256, with tabs between.
pub fn downloads(lock: &Path, target: &str) -> Result<String, String> {
    let lock = CoresLock::load(lock).map_err(|error| error.to_string())?;
    let mut lines = String::new();
    for (name, core) in &lock.cores {
        let Some(sha256) = core.artifacts.get(target) else {
            continue;
        };
        let file = gth_config::library_file(name, target);
        let tag = lock.release_tag_for(target, name);
        let asset = gth_config::asset_name(name, target);
        lines += &format!("{file}\t{RELEASES}/{tag}/{asset}\t{sha256}\n");
    }
    if lines.is_empty() {
        return Err(format!("no core is pinned for {target}"));
    }
    Ok(lines)
}

#[cfg(test)]
mod tests {
    use super::*;

    /// On the repository's own lock, whatever it pins today: a core whose pin was just bumped has
    /// no builds until its release (docs/cores.md, "Bumping a pin"), and is then left out.
    #[test]
    fn every_pinned_build_is_listed() {
        let target = "x86_64-pc-windows-msvc";
        let path = gth_test_support::games_dir().join("../cores.lock");
        let lock = CoresLock::load(&path).unwrap();
        let pinned: Vec<(&String, &String)> = (lock.cores.iter())
            .filter_map(|(name, core)| Some((name, core.artifacts.get(target)?)))
            .collect();
        assert!(!pinned.is_empty(), "the lock pins no Windows build at all");
        let list = downloads(&path, target).unwrap();
        let lines: Vec<&str> = list.lines().collect();
        assert_eq!(lines.len(), pinned.len());
        for (line, (name, sha256)) in lines.iter().zip(pinned) {
            let fields: Vec<&str> = line.split('\t').collect();
            assert_eq!(fields.len(), 3);
            assert_eq!(fields[0], format!("{name}_libretro.dll"));
            assert!(fields[1].ends_with(&format!("/{name}_libretro.{target}.dll")));
            assert_eq!(fields[2], sha256);
            assert_eq!(fields[2].len(), 64);
        }
        assert!(downloads(&path, "no-such-target").is_err());
    }
}
