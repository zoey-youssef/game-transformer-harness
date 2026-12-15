//! Discs: a cue sheet and the track files it names (docs/games.md, "Discs"). Nothing here is
//! specific to one system: the Sega CD and the PC Engine CD both load a `.cue` and its tracks.

use std::io::Read;
use std::path::{Path, PathBuf};

use crate::game::check_file_name;
use crate::roms::{io_error, sha1_file};
use crate::{Error, FileSpec, Result, invalid};

/// The most a cue sheet may hold. Real ones are a few KB (one `FILE`, `TRACK` and `INDEX` or
/// two per track, 99 tracks at most); a larger file isn't one.
const MAX_CUE_BYTES: u64 = 64 * 1024;

/// Whether `path` is named like a cue sheet (`.cue`, any case).
pub fn is_cue(path: &Path) -> bool {
    path.extension()
        .is_some_and(|ext| ext.eq_ignore_ascii_case("cue"))
}

/// A cue sheet's text, without a byte order mark: [`Error::Io`] if it can't be read,
/// [`Error::Invalid`] if it is larger than 64 KiB or not UTF-8.
fn read_cue(cue: &Path) -> Result<String> {
    let what = cue.display().to_string();
    let file = std::fs::File::open(cue).map_err(|error| io_error(cue, error))?;
    let mut bytes = Vec::new();
    (file.take(MAX_CUE_BYTES + 1))
        .read_to_end(&mut bytes)
        .map_err(|error| io_error(cue, error))?;
    if bytes.len() as u64 > MAX_CUE_BYTES {
        return Err(invalid(what, "larger than 64 KiB: not a cue sheet"));
    }
    let mut text = String::from_utf8(bytes).map_err(|_| invalid(&what, "not UTF-8 text"))?;
    if text.starts_with('\u{feff}') {
        text.drain(..'\u{feff}'.len_utf8());
    }
    Ok(text)
}

/// A `FILE` line's name and type (what follows `FILE`): `"<name>" <type>` or `<name> <type>`.
fn file_line(rest: &str) -> std::result::Result<(&str, &str), &'static str> {
    let rest = rest.trim_start();
    let (name, kind) = match rest.strip_prefix('"') {
        Some(quoted) => quoted
            .split_once('"')
            .ok_or("the FILE name's quote isn't closed")?,
        None => rest
            .split_once(char::is_whitespace)
            .ok_or("FILE needs a name and a type")?,
    };
    match kind.split_whitespace().next() {
        Some(kind) => Ok((name, kind)),
        None => Err("FILE needs a type after its name"),
    }
}

/// The files a cue sheet names in its `FILE` lines, in order: `FILE "<name>" <type>` or
/// `FILE <name> <type>`. Fails with [`Error::Io`] if it can't be read and [`Error::Invalid`]
/// if it isn't a cue sheet: larger than 64 KiB, not UTF-8, a `FILE` line without a name or a
/// type, a name that isn't a plain file name (a track must be beside its cue sheet, where the
/// harness checks it), or no `FILE` line at all.
pub fn cue_files(cue: &Path) -> Result<Vec<String>> {
    let what = cue.display().to_string();
    let text = read_cue(cue)?;
    let mut files = Vec::new();
    for (number, line) in text.lines().enumerate() {
        let Some((keyword, rest)) = line.trim().split_once(char::is_whitespace) else {
            continue;
        };
        if !keyword.eq_ignore_ascii_case("FILE") {
            continue;
        }
        let bad = |reason: &str| invalid(&what, format!("line {}: {reason}", number + 1));
        let (name, _) = file_line(rest).map_err(bad)?;
        check_file_name("track file", name).map_err(|reason| bad(&reason))?;
        files.push(name.to_owned());
    }
    if files.is_empty() {
        return Err(invalid(what, "no FILE line: not a cue sheet"));
    }
    Ok(files)
}

/// A cue sheet's layout: what of it decides how a core reads the tracks, one line each, in
/// order: `FILE <type>` (without the name), `TRACK <number> <mode>`, `INDEX <number>
/// <mm:ss:ff>`, `PREGAP <mm:ss:ff>` and `POSTGAP <mm:ss:ff>`, upper case, with single
/// spaces and numbers without leading zeros. Every other line (`REM`, `CATALOG`, `TITLE`,
/// `FLAGS`, ...) and the files' names are left out, since dumping tools differ in them. Fails
/// as [`cue_files`] does.
pub fn cue_layout(cue: &Path) -> Result<String> {
    cue_files(cue)?;
    let what = cue.display().to_string();
    let text = read_cue(cue)?;
    let mut layout = String::new();
    for (number, line) in text.lines().enumerate() {
        let bad = |reason: &str| invalid(&what, format!("line {}: {reason}", number + 1));
        let mut tokens = line.split_whitespace();
        let Some(keyword) = tokens.next().map(str::to_ascii_uppercase) else {
            continue;
        };
        let number = |token: Option<&str>| {
            (token.and_then(|token| token.parse::<u32>().ok()))
                .ok_or_else(|| bad(&format!("{keyword} needs a number")))
        };
        let field = |token: Option<&str>| {
            token
                .map(str::to_ascii_uppercase)
                .ok_or_else(|| bad(&format!("{keyword} is missing a field")))
        };
        let entry = match keyword.as_str() {
            "FILE" => {
                let rest = line.trim_start()[4..].trim_start();
                format!(
                    "FILE {}",
                    file_line(rest).map_err(bad)?.1.to_ascii_uppercase()
                )
            }
            "TRACK" => format!("TRACK {} {}", number(tokens.next())?, field(tokens.next())?),
            "INDEX" => format!("INDEX {} {}", number(tokens.next())?, field(tokens.next())?),
            "PREGAP" | "POSTGAP" => format!("{keyword} {}", field(tokens.next())?),
            _ => continue,
        };
        layout.push_str(&entry);
        layout.push('\n');
    }
    Ok(layout)
}

/// The SHA-1 of a cue sheet's [`cue_layout`], 40 lowercase hex digits.
pub fn cue_layout_sha1(cue: &Path) -> Result<String> {
    Ok(crate::sha1_hex(cue_layout(cue)?.as_bytes()))
}

/// The track files of the disc whose cue sheet is `cue`: each file its `FILE` lines name,
/// beside it, in order ([`cue_files`]). The paths needn't exist.
pub fn disc_tracks(cue: &Path) -> Result<Vec<PathBuf>> {
    let dir = cue.parent().unwrap_or(Path::new(""));
    Ok(cue_files(cue)?
        .into_iter()
        .map(|name| dir.join(name))
        .collect())
}

/// Whether `cue` is the disc `spec` describes: a cue sheet whose `FILE` lines name, in
/// order, one file beside it per track, each with that track's size and SHA-1 (whatever
/// its name). Sizes are checked before anything is hashed. A file that isn't a cue sheet
/// doesn't match; one that can't be read fails.
pub(crate) fn matches_disc(cue: &Path, spec: &FileSpec) -> Result<bool> {
    if !is_cue(cue) || !cue.is_file() {
        return Ok(false);
    }
    let tracks = match disc_tracks(cue) {
        Ok(tracks) => tracks,
        Err(Error::Invalid { .. }) => return Ok(false),
        Err(error) => return Err(error),
    };
    if tracks.len() != spec.tracks.len() {
        return Ok(false);
    }
    for (path, track) in tracks.iter().zip(&spec.tracks) {
        match std::fs::metadata(path) {
            Ok(meta) if meta.is_file() && meta.len() == track.size => {}
            Ok(_) => return Ok(false),
            Err(error) if error.kind() == std::io::ErrorKind::NotFound => return Ok(false),
            Err(error) => return Err(io_error(path, error)),
        }
    }
    for (path, track) in tracks.iter().zip(&spec.tracks) {
        if sha1_file(path)? != track.sha1 {
            return Ok(false);
        }
    }
    Ok(true)
}

#[cfg(test)]
mod tests {
    use gth_test_support::TempDir;

    use super::*;
    use crate::{Track, find_file, sha1_hex};

    fn disc(tracks: &[(&str, &[u8])]) -> FileSpec {
        let tracks = (tracks.iter())
            .map(|(file, bytes)| Track {
                file: (*file).into(),
                size: bytes.len() as u64,
                sha1: sha1_hex(bytes),
                crc32: format!("{:08x}", crc32fast::hash(bytes)),
            })
            .collect();
        FileSpec {
            file: "game.cue".into(),
            hashes: None,
            members: Vec::new(),
            parents: Vec::new(),
            in_parent: false,
            tracks,
        }
    }

    #[test]
    fn reads_file_lines_quoted_or_not() {
        let dir = TempDir::new("disc-cue");
        let cue = dir.0.join("game.cue");
        std::fs::write(
            &cue,
            "\u{feff}REM a header\r\nCATALOG 0000000000000\r\nFILE \"Game (Track 1).bin\" BINARY\r\n  \
             TRACK 01 MODE1/2352\r\n    INDEX 01 00:00:00\r\nfile track2.bin binary\r\n  \
             TRACK 02 AUDIO\r\n",
        )
        .unwrap();
        assert_eq!(
            cue_files(&cue).unwrap(),
            ["Game (Track 1).bin", "track2.bin"]
        );
        assert_eq!(
            disc_tracks(&cue).unwrap(),
            [dir.0.join("Game (Track 1).bin"), dir.0.join("track2.bin")]
        );
    }

    #[test]
    fn the_layout_is_the_sheets_tracks_modes_indexes_and_gaps() {
        let dir = TempDir::new("disc-layout");
        let cue = dir.0.join("game.cue");
        let redump = "FILE \"Game (Track 1).bin\" BINARY\n  TRACK 01 MODE1/2352\n    \
                      INDEX 01 00:00:00\nFILE \"Game (Track 2).bin\" BINARY\n  TRACK 02 AUDIO\n    \
                      INDEX 00 00:00:00\n    INDEX 01 00:02:00\n";
        std::fs::write(&cue, redump).unwrap();
        let layout = cue_layout(&cue).unwrap();
        assert_eq!(
            layout,
            "FILE BINARY\nTRACK 1 MODE1/2352\nINDEX 1 00:00:00\nFILE BINARY\nTRACK 2 AUDIO\n\
             INDEX 0 00:00:00\nINDEX 1 00:02:00\n"
        );
        let sha1 = cue_layout_sha1(&cue).unwrap();
        assert_eq!(sha1, crate::sha1_hex(layout.as_bytes()));
        // Names, comments, catalog, flags, case, spacing and line ends don't count.
        let other_tool = "\u{feff}REM GENRE Shooter\r\nCATALOG 0000000000000\r\nfile a.bin binary\r\n\
                          track 1 mode1/2352\r\n index 1 00:00:00\r\nFILE \"b.bin\"   BINARY\r\n\
                          TRACK 2 AUDIO\r\nFLAGS DCP\r\nINDEX 00 00:00:00\r\nINDEX\t01 00:02:00\r\n";
        std::fs::write(&cue, other_tool).unwrap();
        assert_eq!(cue_layout_sha1(&cue).unwrap(), sha1);
        // Another index, a pregap in place of index 0, another mode or file type do.
        let changes = [
            ("INDEX 01 00:02:00", "INDEX 01 00:02:01"),
            (
                "    INDEX 00 00:00:00\n    INDEX 01 00:02:00",
                "    PREGAP 00:02:00\n    INDEX 01 00:00:00",
            ),
            ("MODE1/2352", "MODE2/2352"),
            (
                "\"Game (Track 2).bin\" BINARY",
                "\"Game (Track 2).bin\" MOTOROLA",
            ),
        ];
        for (from, to) in changes {
            std::fs::write(&cue, redump.replacen(from, to, 1)).unwrap();
            assert_ne!(cue_layout_sha1(&cue).unwrap(), sha1, "{to}");
        }
        for (text, expected) in [
            ("FILE t.bin BINARY\nTRACK x AUDIO\n", "TRACK needs a number"),
            ("FILE t.bin BINARY\nTRACK 1\n", "TRACK is missing a field"),
            ("FILE t.bin BINARY\nPREGAP\n", "PREGAP is missing a field"),
            ("TRACK 1 AUDIO\n", "no FILE line"),
        ] {
            std::fs::write(&cue, text).unwrap();
            let error = cue_layout(&cue).unwrap_err().to_string();
            assert!(error.contains(expected), "{text:?}: {error}");
        }
    }

    #[test]
    fn refuses_what_isnt_a_cue_sheet() {
        let dir = TempDir::new("disc-bad-cue");
        let cue = dir.0.join("game.cue");
        let cases = [
            ("TRACK 01 AUDIO\n", "no FILE line"),
            ("FILE \"t.bin BINARY\n", "quote isn't closed"),
            ("FILE t.bin\n", "a name and a type"),
            ("FILE \"t.bin\"\n", "a type after its name"),
            ("FILE \"../t.bin\" BINARY\n", "plain file name"),
            ("FILE \"sub/t.bin\" BINARY\n", "plain file name"),
        ];
        for (text, expected) in cases {
            std::fs::write(&cue, text).unwrap();
            let error = cue_files(&cue).unwrap_err().to_string();
            assert!(error.contains(expected), "{text:?}: {error}");
        }
        std::fs::write(&cue, b"FILE \"t\xff.bin\" BINARY\n").unwrap();
        assert!(cue_files(&cue).unwrap_err().to_string().contains("UTF-8"));
        std::fs::write(&cue, vec![b' '; 64 * 1024 + 1]).unwrap();
        assert!(cue_files(&cue).unwrap_err().to_string().contains("64 KiB"));
        assert!(matches!(
            cue_files(&dir.0.join("none.cue")),
            Err(Error::Io { .. })
        ));
    }

    #[test]
    fn finds_a_disc_by_its_tracks_whatever_the_names() {
        let dir = TempDir::new("disc-find");
        let spec = disc(&[
            ("Game (Track 1).bin", b"data"),
            ("Game (Track 2).bin", b"audio"),
        ]);
        assert_eq!(find_file(&dir.0, &spec).unwrap(), None);
        // A renamed dump: its own cue sheet names its own track files.
        std::fs::create_dir_all(dir.0.join("sega/renamed")).unwrap();
        let renamed = dir.0.join("sega/renamed/disc.CUE");
        std::fs::write(&renamed, "FILE \"a.bin\" BINARY\nFILE \"b.bin\" BINARY\n").unwrap();
        std::fs::write(dir.0.join("sega/renamed/a.bin"), b"data").unwrap();
        std::fs::write(dir.0.join("sega/renamed/b.bin"), b"audio").unwrap();
        assert_eq!(find_file(&dir.0, &spec).unwrap(), Some(renamed.clone()));
        // The expected name first, when it is the disc.
        let named = dir.0.join("game.cue");
        std::fs::write(&named, "FILE \"x.bin\" BINARY\nFILE \"y.bin\" BINARY\n").unwrap();
        std::fs::write(dir.0.join("x.bin"), b"data").unwrap();
        std::fs::write(dir.0.join("y.bin"), b"audix").unwrap();
        assert_eq!(find_file(&dir.0, &spec).unwrap(), Some(renamed.clone()));
        std::fs::write(dir.0.join("y.bin"), b"audio").unwrap();
        assert_eq!(find_file(&dir.0, &spec).unwrap(), Some(named.clone()));
        // Tracks out of order, a missing track, a track too many, a file that isn't a cue.
        let cases = [
            "FILE \"y.bin\" BINARY\nFILE \"x.bin\" BINARY\n",
            "FILE \"x.bin\" BINARY\nFILE \"z.bin\" BINARY\n",
            "FILE \"x.bin\" BINARY\nFILE \"y.bin\" BINARY\nFILE \"y.bin\" BINARY\n",
            "not a cue sheet",
        ];
        for text in cases {
            std::fs::write(&named, text).unwrap();
            assert!(!matches_disc(&named, &spec).unwrap(), "{text:?}");
        }
        assert!(!matches_disc(&dir.0.join("x.bin"), &spec).unwrap());
    }
}
