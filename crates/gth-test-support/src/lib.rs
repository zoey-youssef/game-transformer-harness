//! Helpers shared by the workspace's tests (a dev-dependency only, never shipped).

use std::env::consts::{DLL_PREFIX, DLL_SUFFIX};
use std::fs::{File, OpenOptions};
use std::hash::{DefaultHasher, Hasher};
use std::path::{Path, PathBuf};
use std::process::Command;
use std::sync::OnceLock;
use std::time::Duration;

/// The test core's dynamic library, built on first use: a copy of `libgth_testcore.so`,
/// `libgth_testcore.dylib` or `gth_testcore.dll` that nothing overwrites.
///
/// `cargo test` doesn't build a cdylib-only package's library, and where cargo puts artifacts
/// depends on `CARGO_TARGET_DIR`, `--target` and the cargo version, so this asks the cargo
/// running the tests to build it (a no-op when it is fresh) and reads the path from cargo's
/// JSON messages.
///
/// Even a no-op build replaces that file (cargo links it into place again), so a test process
/// that loaded it while another test process was building could find it missing or half
/// written. So the build runs under an exclusive lock shared by every test process on the
/// machine, and the library is copied, still under the lock, to a directory named after its
/// contents, which is what tests load (docs/libretro.md, "Loading the test core in tests").
/// It builds once per process.
///
/// # Panics
///
/// If the build fails, cargo doesn't report the library, or it can't be copied (for example
/// because a cargo run outside the lock kept relinking it, [`READ_TRIES`] times in a row).
pub fn testcore_path() -> &'static Path {
    static PATH: OnceLock<PathBuf> = OnceLock::new();
    PATH.get_or_init(|| {
        let _lock = build_lock();
        let library = build_testcore();
        stable_copy(&library, READ_TRIES, Duration::from_millis(100))
            .unwrap_or_else(|e| panic!("copy the test core {}: {e}", library.display()))
    })
}

/// How many times [`testcore_path`] reads the library before giving up when it keeps changing
/// under the read.
const READ_TRIES: u32 = 10;

/// An exclusive lock on a file in the system's temporary directory, held until dropped: one
/// lock for every checkout, since worktrees can share a `CARGO_TARGET_DIR`. The file is per
/// user, since on a shared `/tmp` another user's file can't be opened for writing (and that
/// user's builds go to their own target dirs).
fn build_lock() -> File {
    let user: String = (std::env::var("USER").or_else(|_| std::env::var("USERNAME")))
        .unwrap_or_default()
        .chars()
        .filter(char::is_ascii_alphanumeric)
        .collect();
    let path = std::env::temp_dir().join(format!("gth-testcore-build-{user}.lock"));
    let file = (OpenOptions::new().create(true).truncate(false).write(true))
        .open(&path)
        .unwrap_or_else(|e| panic!("open {}: {e}", path.display()));
    file.lock()
        .unwrap_or_else(|e| panic!("lock {}: {e}", path.display()));
    file
}

fn build_testcore() -> PathBuf {
    let mut cargo = Command::new(std::env::var_os("CARGO").unwrap_or("cargo".into()));
    // The calling test's package dir, read at run time: a path baked in with `env!` goes stale
    // when worktrees share a CARGO_TARGET_DIR and cargo reuses this crate's build from another.
    if let Some(dir) = std::env::var_os("CARGO_MANIFEST_DIR") {
        cargo.current_dir(dir);
    }
    cargo.args([
        "build",
        "--locked",
        "-p",
        "gth-testcore",
        "--message-format=json",
    ]);
    if !cfg!(debug_assertions) {
        cargo.arg("--release");
    }
    let output = cargo.output().expect("run cargo");
    assert!(
        output.status.success(),
        "{}",
        String::from_utf8_lossy(&output.stderr)
    );
    let stdout = String::from_utf8(output.stdout).expect("cargo prints UTF-8");
    library_from_messages(&stdout).expect("cargo reported the test core's library")
}

/// `library` copied to `gth-test-support/<hash of its contents>/` beside it, under the same
/// file name, unless that copy exists. The copy is written under a temporary name and renamed
/// into place, so it is never seen half written, and never changes once there: a test may
/// have it loaded (on Windows a loaded DLL can't be replaced). Old copies stay until
/// `cargo clean`.
///
/// The lock only orders test processes: a cargo run outside it (another worktree's build into
/// a shared target dir) can replace `library` while it is read. So the read is retried, up to
/// `tries` times with a growing `pause` between them, until it gets the whole file unchanged.
fn stable_copy(library: &Path, tries: u32, pause: Duration) -> std::io::Result<PathBuf> {
    let bytes = read_whole(library, tries, pause)?;
    let mut hasher = DefaultHasher::new();
    hasher.write(&bytes);
    let dir = (library.parent().unwrap_or(Path::new(".")))
        .join("gth-test-support")
        .join(format!("{:016x}", hasher.finish()));
    let name = library.file_name().expect("a library file name");
    let copy = dir.join(name);
    if !copy.exists() {
        std::fs::create_dir_all(&dir)?;
        let partial = dir.join(format!("partial-{}", std::process::id()));
        std::fs::write(&partial, &bytes)?;
        std::fs::rename(&partial, &copy)?;
    }
    Ok(copy)
}

/// `path`'s contents, read while it didn't change: its size and modification time are the same
/// before and after the read and the read got that many bytes. Retried on a change or an error
/// (it may be missing while cargo relinks it), `tries` times in all.
fn read_whole(path: &Path, tries: u32, pause: Duration) -> std::io::Result<Vec<u8>> {
    let read = || -> std::io::Result<Option<Vec<u8>>> {
        let before = std::fs::metadata(path)?;
        let bytes = std::fs::read(path)?;
        let after = std::fs::metadata(path)?;
        let unchanged = before.len() == after.len()
            && bytes.len() as u64 == after.len()
            && before.modified()? == after.modified()?;
        Ok(unchanged.then_some(bytes))
    };
    let mut last = String::new();
    for attempt in 0..tries {
        if attempt > 0 {
            std::thread::sleep(pause * attempt);
        }
        match read() {
            Ok(Some(bytes)) => return Ok(bytes),
            Ok(None) => last = "it changed during the read".to_owned(),
            Err(e) => last = e.to_string(),
        }
    }
    Err(std::io::Error::other(format!(
        "no whole, unchanged read in {tries} tries (is a cargo build outside the tests \
         relinking it?); the last: {last}"
    )))
}

/// The test core's library among the `filenames` of cargo's `compiler-artifact` messages.
fn library_from_messages(messages: &str) -> Option<PathBuf> {
    let name = format!("{DLL_PREFIX}gth_testcore{DLL_SUFFIX}");
    messages
        .lines()
        .filter_map(|line| serde_json::from_str::<serde_json::Value>(line).ok())
        .filter(|message| message["reason"] == "compiler-artifact")
        .filter_map(|message| message["filenames"].as_array().cloned())
        .flatten()
        .filter_map(|file| file.as_str().map(PathBuf::from))
        .find(|path| path.file_name().is_some_and(|file| file == name.as_str()))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn copies_the_library_once_per_contents() {
        let dir =
            std::env::temp_dir().join(format!("gth-test-support-copy-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        let library = dir.join("libcore.so");
        std::fs::write(&library, b"first").unwrap();

        let first = stable_copy(&library, 1, Duration::ZERO).unwrap();
        assert_eq!(first.file_name(), library.file_name());
        assert_eq!(std::fs::read(&first).unwrap(), b"first");
        assert_eq!(stable_copy(&library, 1, Duration::ZERO).unwrap(), first);

        // A rebuild replaces the library: the old copy stays as it was.
        std::fs::remove_file(&library).unwrap();
        std::fs::write(&library, b"second").unwrap();
        let second = stable_copy(&library, 1, Duration::ZERO).unwrap();
        assert_ne!(second, first);
        assert_eq!(std::fs::read(&first).unwrap(), b"first");
        assert_eq!(std::fs::read(&second).unwrap(), b"second");
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn gives_up_on_a_library_that_stays_missing() {
        let dir = std::env::temp_dir().join(format!("gth-no-such-dir-{}", std::process::id()));
        let error = stable_copy(&dir.join("libcore.so"), 3, Duration::ZERO).unwrap_err();
        let message = error.to_string();
        assert!(message.contains("in 3 tries"), "{message}");
        assert!(!dir.exists(), "nothing copied");
    }

    #[test]
    fn finds_the_library_in_cargo_messages() {
        let name = format!("{DLL_PREFIX}gth_testcore{DLL_SUFFIX}");
        let dir = if cfg!(windows) {
            r"C:\t\debug"
        } else {
            "/t/debug"
        };
        let library = Path::new(dir).join(&name);
        let artifact = serde_json::json!({
            "reason": "compiler-artifact",
            "filenames": [Path::new(dir).join("gth_testcore.d"), &library],
        });
        let messages = format!(
            "{}\nnot json\n{}\n{}\n",
            serde_json::json!({"reason": "build-script-executed"}),
            artifact,
            serde_json::json!({"reason": "build-finished", "success": true}),
        );
        assert_eq!(library_from_messages(&messages), Some(library));
        assert_eq!(
            library_from_messages("{\"reason\":\"compiler-artifact\"}"),
            None
        );
    }
}
