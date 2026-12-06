//! The shared recording-name vectors (`android/app/src/test/resources/upload/
//! protocol-vectors.json`) hold Rust's values: the app's `Protocol.kt` and the receiver are
//! tested against the same file, so a change here that misses them fails a test.

use std::path::Path;

use gth_record::{MAX_DIR_NAME_BYTES, RECORDING_FILES, RECORDING_SUFFIX, is_recording_dir_name};
use serde_json::Value;

const VECTORS: &str = "../../android/app/src/test/resources/upload/protocol-vectors.json";

fn vectors() -> Value {
    let path = Path::new(env!("CARGO_MANIFEST_DIR")).join(VECTORS);
    let text = std::fs::read_to_string(&path).unwrap_or_else(|e| panic!("{path:?}: {e}"));
    serde_json::from_str(&text).unwrap()
}

fn strings(value: &Value) -> Vec<&str> {
    value
        .as_array()
        .unwrap()
        .iter()
        .map(|v| v.as_str().unwrap())
        .collect()
}

#[test]
fn the_file_list_is_rusts() {
    assert_eq!(strings(&vectors()["file_names"]), RECORDING_FILES);
}

#[test]
fn the_directory_name_rule_is_rusts() {
    let vectors = vectors();
    let rule = &vectors["dir_name"];
    assert_eq!(rule["suffix"], RECORDING_SUFFIX);
    assert_eq!(rule["max_bytes"], MAX_DIR_NAME_BYTES);
    let valid = strings(&rule["valid"]);
    for name in &valid {
        assert!(is_recording_dir_name(name), "{name:?} should be valid");
    }
    for name in strings(&rule["invalid"]) {
        assert!(!is_recording_dir_name(name), "{name:?} should be invalid");
    }
    // The limit is exercised at its edge: the longest valid name is exactly the limit.
    assert_eq!(
        valid.iter().map(|n| n.len()).max(),
        Some(MAX_DIR_NAME_BYTES)
    );
}
