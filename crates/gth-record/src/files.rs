//! A recording directory's name and files (docs/recording-format.md, "Layout"): the one
//! source of these names. Python reads them through `gtharness._native`; the Android app keeps
//! its own copies in `upload/Protocol.kt`, tied to these by the shared vectors in
//! `android/app/src/test/resources/upload/protocol-vectors.json` (`tests/vectors.rs`).

/// What a recording directory's name ends with: `<id>.gthrec`.
pub const RECORDING_SUFFIX: &str = ".gthrec";

/// The longest recording directory name [`is_recording_dir_name`] accepts, in bytes.
pub const MAX_DIR_NAME_BYTES: usize = 128;

/// The game config the recording was made with, as the recorder saw it.
pub const GAME_TOML: &str = "game.toml";
/// The zstd savestate the replay starts from.
pub const START_STATE: &str = "start.state";
/// The zstd joypad log, one record per emulated frame.
pub const INPUTS_BIN: &str = "inputs.bin";
/// The zstd log of periodic hashes and RAM values.
pub const CHECKS_BIN: &str = "checks.bin";
/// What the recording is and how to replay it; written last, so a recording without it is
/// incomplete.
pub const META_TOML: &str = "meta.toml";

/// A recording directory's files, all required, in the order the recorder starts them:
/// [`META_TOML`] last. The upload protocol sends them in this order (docs/upload.md).
pub const RECORDING_FILES: [&str; 5] = [GAME_TOML, START_STATE, INPUTS_BIN, CHECKS_BIN, META_TOML];

/// Whether `name` may name a recording directory where it comes from outside (an upload, or
/// the parent and clips a `meta.toml` names): one path component of ASCII letters, digits,
/// `.`, `_` and `-` that starts with a letter or digit and ends in [`RECORDING_SUFFIX`], with
/// no `..`, at most [`MAX_DIR_NAME_BYTES`] bytes. The names the recorders choose pass it.
pub fn is_recording_dir_name(name: &str) -> bool {
    let Some(stem) = name.strip_suffix(RECORDING_SUFFIX) else {
        return false;
    };
    name.len() <= MAX_DIR_NAME_BYTES
        && !name.contains("..")
        && stem
            .bytes()
            .next()
            .is_some_and(|b| b.is_ascii_alphanumeric())
        && stem
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'.' | b'_' | b'-'))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn recorder_names_are_recording_dir_names() {
        assert!(is_recording_dir_name(
            "gunhed-20261204T101500Z-4242-0000.gthrec"
        ));
        assert!(is_recording_dir_name(
            "gunhed-20261204T101500Z-4242-0000-rewind-001.gthrec"
        ));
        let longest = format!("{}{RECORDING_SUFFIX}", "a".repeat(121));
        assert_eq!(longest.len(), MAX_DIR_NAME_BYTES);
        assert!(is_recording_dir_name(&longest));
        assert!(!is_recording_dir_name(&format!("a{longest}")));
    }

    #[test]
    fn other_names_are_not() {
        for name in [
            "",
            ".gthrec",
            "-a.gthrec",
            "_a.gthrec",
            ".a.gthrec",
            "a..b.gthrec",
            "../a.gthrec",
            "a/b.gthrec",
            "a\\b.gthrec",
            "a b.gthrec",
            "é.gthrec",
            "a.GTHREC",
            "a.gthrec/",
            "a.gthrec.tmp",
            "a",
        ] {
            assert!(!is_recording_dir_name(name), "{name:?}");
        }
    }

    #[test]
    fn meta_toml_is_written_last() {
        assert_eq!(RECORDING_FILES.last(), Some(&META_TOML));
    }
}
