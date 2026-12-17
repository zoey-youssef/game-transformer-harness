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

    #[test]
    fn every_pinned_build_is_listed() {
        let lock = gth_test_support::games_dir().join("../cores.lock");
        let list = downloads(&lock, "x86_64-pc-windows-msvc").unwrap();
        let fbneo = (list.lines()).find(|line| line.starts_with("fbneo_libretro.dll\t"));
        let fields: Vec<&str> = fbneo.unwrap().split('\t').collect();
        assert_eq!(fields.len(), 3);
        assert!(fields[1].ends_with("/fbneo_libretro.x86_64-pc-windows-msvc.dll"));
        assert_eq!(fields[2].len(), 64);
        assert!(downloads(&lock, "no-such-target").is_err());
    }
}
