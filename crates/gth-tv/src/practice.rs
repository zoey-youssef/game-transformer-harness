//! The lists of hard spots to practise (docs/tv.md, "Practice"): in `<practice>/<game id>/`,
//! `list.txt` has a name per line, and the savestate of line 1 is `01.state`.

use std::path::{Path, PathBuf};

/// A spot to practise.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Spot {
    pub name: String,
    pub state: PathBuf,
}

/// The spots in `dir`, in the list's order; none without a list. A line without its savestate
/// is left out, as is an empty one; the lines after it keep their numbers.
pub fn spots(dir: &Path) -> Vec<Spot> {
    let text = std::fs::read(dir.join("list.txt")).unwrap_or_default();
    let text = String::from_utf8_lossy(&text);
    (1..)
        .zip(text.trim_start_matches('\u{feff}').lines())
        .map(|(number, name)| Spot {
            name: name.trim().to_owned(),
            state: dir.join(format!("{number:02}.state")),
        })
        .filter(|spot| !spot.name.is_empty() && spot.state.is_file())
        .collect()
}

#[cfg(test)]
mod tests {
    use gth_test_support::TempDir;

    use super::*;

    #[test]
    fn a_line_names_the_state_of_its_number() {
        let dir = TempDir::new("tv-practice");
        assert_eq!(spots(&dir), []);
        std::fs::write(
            dir.join("list.txt"),
            "\u{feff}First\r\n\nNo state\n Last \n",
        )
        .unwrap();
        for number in ["01", "02", "04"] {
            std::fs::write(dir.join(format!("{number}.state")), "").unwrap();
        }
        let found = spots(&dir);
        let names: Vec<&str> = found.iter().map(|spot| spot.name.as_str()).collect();
        assert_eq!(names, ["First", "Last"]);
        assert!(found[1].state.ends_with("04.state"));
    }
}
