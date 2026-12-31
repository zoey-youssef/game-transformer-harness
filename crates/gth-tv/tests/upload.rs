//! The upload against the real receiver (docs/upload.md, "Testing the join"), which
//! `scripts/upload-join.sh --tv` starts; without it there's nothing to test.

use std::path::{Path, PathBuf};
use std::time::{Duration, Instant};

use gth_test_support::TempDir;
use gth_tv::mac::Pairing;
use gth_tv::uploads::Uploads;

fn until(uploads: &Uploads, what: &str, done: impl Fn(&[String]) -> bool) {
    let start = Instant::now();
    loop {
        let lines = uploads.lines(&[""]);
        if done(&lines) {
            return;
        }
        let waited = start.elapsed();
        assert!(waited < Duration::from_secs(120), "never {what}: {lines:?}");
        std::thread::sleep(Duration::from_millis(50));
    }
}

fn copy(from: &Path, to: &Path) {
    std::fs::create_dir_all(to).unwrap();
    for entry in std::fs::read_dir(from).unwrap() {
        let entry = entry.unwrap();
        std::fs::copy(entry.path(), to.join(entry.file_name())).unwrap();
    }
}

#[test]
fn a_run_and_a_try_arrive_and_are_checked() {
    let Some(join) = std::env::var_os("GTH_UPLOAD_JOIN").map(PathBuf::from) else {
        eprintln!("skipped: run scripts/upload-join.sh --tv");
        return;
    };
    let ready = std::fs::read_to_string(join.join("ready.json")).unwrap();
    let ready: serde_json::Value = serde_json::from_str(&ready).unwrap();
    let recording = Path::new(ready["recording"].as_str().unwrap());
    let inbox = Path::new(ready["inbox"].as_str().unwrap());

    let dir = TempDir::new("tv-upload-join");
    let recordings = dir.join("recordings");
    let name = recording.file_name().unwrap().to_str().unwrap();
    copy(recording, &recordings.join("testcore").join(name));
    let tried = recordings.join("practice/testcore/try.gthrec");
    copy(recording, &tried);
    let mut meta = std::fs::read_to_string(tried.join("meta.toml")).unwrap();
    let sha1 = "0".repeat(40);
    meta += &format!("\n[practice]\nspot = \"Boss\"\nstate_sha1 = \"{sha1}\"\n");
    std::fs::write(tried.join("meta.toml"), meta).unwrap();

    let start = |pairing: &Path| {
        let pairing = Pairing::load(pairing).unwrap().expect("a pairing");
        Uploads::start(pairing, recordings.clone(), dir.join("uploads.toml")).unwrap()
    };

    // Another certificate at the Mac's address: nothing is sent, the token least of all.
    let text = std::fs::read_to_string(join.join("pairing.json")).unwrap();
    let mut other: serde_json::Value = serde_json::from_str(&text).unwrap();
    other["cert_sha256"] = "0".repeat(64).into();
    std::fs::write(dir.join("other.json"), other.to_string()).unwrap();
    let uploads = start(&dir.join("other.json"));
    until(&uploads, "refused the certificate", |lines| {
        // Not just a receiver that isn't listening yet.
        lines.iter().any(|line| line.contains("isn't the server"))
    });
    drop(uploads);
    assert!(!inbox.join(".staging").exists());

    let uploads = start(&join.join("pairing.json"));
    until(
        &uploads,
        "checked",
        |lines| matches!(lines, [line] if line.ends_with(": 2 checked")),
    );
    assert!(inbox.join("verified/testcore").join(name).is_dir());
    assert!(inbox.join("practice/testcore/try.gthrec").is_dir());
    println!("the upload join ran");
}
