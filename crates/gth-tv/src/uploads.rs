//! Recordings on their way to the Mac, which replays each one (docs/tv.md, "Upload";
//! docs/upload.md is the protocol). A thread of its own sends them while the player is in
//! the menus; the recordings directory is the queue.

use std::collections::{BTreeMap, BTreeSet};
use std::path::{Path, PathBuf};
use std::sync::{Arc, Condvar, Mutex, MutexGuard};
use std::time::Duration;

use gth_record::{META_TOML, RECORDING_FILES, is_recording_dir_name};
use serde::{Deserialize, Serialize};

use crate::mac::{Ask, Mac, Pairing, Request, sha256_hex};
use crate::setup::replace;

/// Between two looks at recordings on the way, or at a Mac that's away.
const ASK_AGAIN: Duration = Duration::from_secs(30);

/// The longest between two looks at recordings that are safe there but not checked yet, which
/// may take the Mac as long as it likes: each look doubles the wait up to this.
const ASK_AGAIN_AT_MOST: Duration = Duration::from_secs(600);

/// What the Mac made of a recording.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Outcome {
    /// Whole and safe there, and not replayed yet.
    Stored,
    /// Replayed there without a difference.
    Verified,
    /// The replay differed.
    Desynced,
    /// It can't replay it now: a ROM or a core is missing there, say.
    Unverifiable,
    /// It won't take it.
    Refused,
}

/// One recording's outcome, as kept in `uploads.toml`.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct Known {
    pub outcome: Outcome,
    /// The Mac's words, where it has any.
    #[serde(default, skip_serializing_if = "String::is_empty")]
    pub detail: String,
}

/// Why a recording wasn't sent.
#[derive(Debug, Clone, PartialEq, Eq)]
enum Failure {
    /// The Mac can't be reached or takes none: there's no use in trying the others.
    Mac(String),
    /// Something about this one: the others may do better.
    Recording(String),
}

/// Sends one recording as far as it goes. Every request is safe to repeat, so this can stop
/// anywhere and start over.
fn send(mac: &mut dyn Ask, dir: &Path) -> Result<Known, Failure> {
    let mut files = Vec::new();
    for name in RECORDING_FILES {
        let bytes = std::fs::read(dir.join(name))
            .map_err(|error| Failure::Recording(format!("cannot read {name}: {error}")))?;
        let sha256 = sha256_hex(&bytes);
        files.push((name, bytes, sha256));
    }
    let manifest: String = (files.iter())
        .map(|(name, _, sha256)| format!("{name} {sha256}\n"))
        .collect();
    let key = sha256_hex(manifest.as_bytes());

    let mut answer = match ask(mac, "GET", &key, None)? {
        Ok(answer) => answer,
        Err(refused) => return Ok(refused),
    };
    if answer.status == "uploading" {
        for missing in &answer.missing_files {
            let Some((name, bytes, sha256)) = files.iter().find(|(name, ..)| name == missing)
            else {
                let why = format!("the server asks for {missing:?}");
                return Err(Failure::Recording(why));
            };
            let path = format!("{key}/files/{name}");
            if let Err(refused) = ask(mac, "PUT", &path, Some((bytes, sha256)))? {
                return Ok(refused);
            }
        }
        let names: BTreeMap<&str, &str> = (files.iter())
            .map(|(name, _, sha256)| (*name, sha256.as_str()))
            .collect();
        let dir_name = dir.file_name().unwrap_or_default().to_string_lossy();
        let commit = serde_json::json!({"dir_name": dir_name, "files": names}).to_string();
        let body = Some((commit.as_bytes(), ""));
        answer = match ask(mac, "POST", &format!("{key}/commit"), body)? {
            Ok(answer) => answer,
            Err(refused) => return Ok(refused),
        };
    }
    let known = |outcome, detail: String| Ok(Known { outcome, detail });
    match answer.status.as_str() {
        "verified" => known(Outcome::Verified, String::new()),
        "desynced" => {
            let frame = answer.frame.unwrap_or_default();
            known(
                Outcome::Desynced,
                format!("frame {frame}: {}", answer.detail),
            )
        }
        "unverifiable" => known(Outcome::Unverifiable, answer.reason),
        "uploading" => Err(Failure::Recording(
            "the server is still missing files".into(),
        )),
        // Stored, being replayed, or something newer than this build: it has the recording.
        _ => known(Outcome::Stored, String::new()),
    }
}

/// The fields of the receiver's answers, errors included, that matter here.
#[derive(Debug, Default, Deserialize)]
#[serde(default)]
struct Answer {
    status: String,
    missing_files: Vec<String>,
    frame: Option<u64>,
    detail: String,
    reason: String,
    error: String,
}

/// The answer to a request; `Ok(Err)` if the Mac won't have this recording.
fn ask(
    mac: &mut dyn Ask,
    method: &str,
    path: &str,
    body: Option<(&[u8], &str)>,
) -> Result<Result<Answer, Known>, Failure> {
    let (status, text) = (mac.ask(&Request { method, path, body })).map_err(Failure::Mac)?;
    let answer: Option<Answer> = serde_json::from_slice(&text).ok();
    match (status, answer) {
        (200, Some(answer)) => Ok(Ok(answer)),
        // These say nothing about the recording (docs/upload.md, "Refusals").
        (401, _) => Err(Failure::Mac(
            "the server doesn't know this player: pair it again".into(),
        )),
        (403 | 404, Some(answer)) => Err(Failure::Mac(format!(
            "the server answered: {}",
            answer.error
        ))),
        (400..500, Some(answer)) => Ok(Err(Known {
            outcome: Outcome::Refused,
            detail: answer.error,
        })),
        _ => Err(Failure::Recording(format!(
            "the server answered with an error ({status})"
        ))),
    }
}

/// The Mac as long as no game is being played: no request starts after that.
struct InMenus<'a> {
    mac: &'a mut dyn Ask,
    shared: &'a Shared,
    /// A request wasn't made.
    stopped: bool,
}

impl Ask for InMenus<'_> {
    fn ask(&mut self, request: &Request) -> Result<(u16, Vec<u8>), String> {
        let board = self.shared.board();
        if board.playing || board.stop {
            self.stopped = true;
            return Err("a game is being played".into());
        }
        drop(board);
        self.mac.ask(request)
    }
}

/// The complete recordings under `recordings`, as `<game id>/<name>` and
/// `practice/<game id>/<name>`.
fn recorded(recordings: &Path) -> Vec<String> {
    let mut found = Vec::new();
    let mut look = |prefix: String, deeper: bool| {
        let mut directories = Vec::new();
        for entry in std::fs::read_dir(recordings.join(&prefix))
            .into_iter()
            .flatten()
        {
            let Ok(entry) = entry else { continue };
            let Ok(name) = entry.file_name().into_string() else {
                continue;
            };
            // The recorder writes this file last.
            if is_recording_dir_name(&name) && entry.path().join(META_TOML).is_file() {
                found.push(format!("{prefix}{name}"));
            } else if deeper && entry.path().is_dir() {
                directories.push(format!("{prefix}{name}/"));
            }
        }
        directories
    };
    for game in look(String::new(), true) {
        for deeper in look(game.clone(), game == "practice/") {
            look(deeper, false);
        }
    }
    // Their names start with the game and the time.
    found.sort();
    found
}

/// What there is to tell the player.
#[derive(Debug, Default)]
struct Board {
    /// Not in the menus: the thread starts nothing new.
    playing: bool,
    /// How many times play has ended. Each may have made a recording, so the thread looks again
    /// even if it was busy throughout.
    played: u64,
    stop: bool,
    /// Recordings the Mac has no word on yet.
    waiting: BTreeSet<String>,
    /// Those of them that can't be sent, and why; the others go on.
    stuck: BTreeMap<String, String>,
    known: BTreeMap<String, Known>,
    /// Why none can be sent now.
    blocked: Option<String>,
}

#[derive(Default)]
struct Shared {
    board: Mutex<Board>,
    changed: Condvar,
}

impl Shared {
    fn board(&self) -> MutexGuard<'_, Board> {
        self.board
            .lock()
            .unwrap_or_else(|broken| broken.into_inner())
    }
}

/// The thread that sends recordings, and what it knows.
pub struct Uploads {
    shared: Arc<Shared>,
    /// As told last, so that play never waits for the thread.
    playing: bool,
}

impl Uploads {
    /// Sends what is and will be in `recordings`; outcomes are kept in `path`.
    pub fn start(pairing: Pairing, recordings: PathBuf, path: PathBuf) -> Result<Uploads, String> {
        Uploads::with(Mac::new(pairing)?, recordings, path)
    }

    /// [`start`](Self::start) with whoever answers as `mac`.
    pub fn with(
        mut mac: impl Ask + Send + 'static,
        recordings: PathBuf,
        path: PathBuf,
    ) -> Result<Uploads, String> {
        // Without it every recording is asked about again, which does no harm.
        let text = std::fs::read_to_string(&path).unwrap_or_default();
        let shared = Arc::new(Shared::default());
        shared.board().known = toml::from_str(&text).unwrap_or_default();
        let uploads = Uploads {
            shared: shared.clone(),
            playing: false,
        };
        (std::thread::Builder::new().name("uploads".into()))
            .spawn(move || work(&shared, &mut mac, &recordings, &path))
            .map_err(|error| error.to_string())?;
        Ok(uploads)
    }

    /// Whether a game is being played: nothing is sent then, so that nothing disturbs it.
    pub fn set_playing(&mut self, playing: bool) {
        if self.playing != playing {
            self.playing = playing;
            let mut board = self.shared.board();
            board.playing = playing;
            board.played += u64::from(!playing);
            drop(board);
            self.shared.changed.notify_all();
        }
    }

    /// What became of the recordings whose path under the recordings directory starts with
    /// one of `prefixes`.
    pub fn lines(&self, prefixes: &[&str]) -> Vec<String> {
        let board = self.shared.board();
        let ours = |path: &&String| prefixes.iter().any(|prefix| path.starts_with(prefix));
        let stuck: Vec<_> = (board.stuck.iter())
            .filter(|(path, _)| ours(path))
            .collect();
        let waiting = board.waiting.iter().filter(ours).count() - stuck.len();
        let of = |outcome| {
            (board.known.iter())
                .filter(|(path, known)| ours(path) && known.outcome == outcome)
                .map(|(_, known)| known.detail.as_str())
                .collect::<Vec<_>>()
        };
        let counts: Vec<String> = [
            (of(Outcome::Verified).len(), "checked"),
            (of(Outcome::Stored).len(), "safe there"),
            (waiting, "on the way"),
        ]
        .into_iter()
        .filter(|(count, _)| *count > 0)
        .map(|(count, what)| format!("{count} {what}"))
        .collect();
        let mut lines = Vec::new();
        if !counts.is_empty() {
            lines.push(format!("The server: {}", counts.join(", ")));
        }
        for (outcome, what) in [
            (Outcome::Desynced, "played back differently there"),
            (Outcome::Unverifiable, "can't be checked there now"),
            (Outcome::Refused, "not accepted there"),
        ] {
            let details = of(outcome);
            if let Some(last) = details.last() {
                lines.push(format!("{} {what}: {last}", details.len()));
            }
        }
        if let Some((path, why)) = stuck.last() {
            let name = path.rsplit('/').next().unwrap_or_default();
            lines.push(format!("{} can't be sent now: {name}: {why}", stuck.len()));
        }
        if waiting > 0
            && let Some(why) = &board.blocked
        {
            lines.push(format!("They wait here for now: {why}"));
        }
        lines
    }
}

impl Drop for Uploads {
    /// Doesn't wait: a request cut short is repeated at the next start.
    fn drop(&mut self) {
        self.shared.board().stop = true;
        self.shared.changed.notify_all();
    }
}

fn work(shared: &Shared, mac: &mut dyn Ask, recordings: &Path, path: &Path) {
    // Asked about since the start. What the Mac couldn't check or wouldn't take it may now.
    let mut asked = BTreeSet::new();
    // How often each failed: the ones that did least go first, so that one the Mac chokes on
    // without an answer, which looks like a Mac that's away, isn't always the first.
    let mut failures: BTreeMap<String, u32> = BTreeMap::new();
    let mut pause = ASK_AGAIN;
    loop {
        let played = {
            let idle = |board: &mut Board| board.playing && !board.stop;
            let board = shared.changed.wait_while(shared.board(), idle);
            let board = board.unwrap_or_else(|broken| broken.into_inner());
            if board.stop {
                return;
            }
            board.played
        };
        // Nothing has happened that ends this look at the recordings.
        let quiet = |board: &mut Board| !board.playing && !board.stop && board.played == played;
        // To send, or to ask about again.
        let mut open = recorded(recordings);
        {
            let mut board = shared.board();
            open.retain(|recording| match board.known.get(recording) {
                Some(known) => match known.outcome {
                    Outcome::Stored => true,
                    Outcome::Verified | Outcome::Desynced => false,
                    Outcome::Unverifiable | Outcome::Refused => !asked.contains(recording),
                },
                None => true,
            });
            // New ones first, in case the Mac goes away.
            open.sort_by_key(|recording| {
                let failed = failures.get(recording).copied().unwrap_or(0);
                (board.known.contains_key(recording), failed)
            });
            board.waiting = (open.iter())
                .filter(|recording| !board.known.contains_key(*recording))
                .cloned()
                .collect();
            let Board { stuck, waiting, .. } = &mut *board;
            stuck.retain(|recording, _| waiting.contains(recording));
        }
        let mut blocked = None;
        for recording in &open {
            if !quiet(&mut shared.board()) {
                break;
            }
            let mut mac = InMenus {
                mac: &mut *mac,
                shared,
                stopped: false,
            };
            let sent = send(&mut mac, &recordings.join(recording));
            if mac.stopped {
                break;
            }
            match sent {
                Ok(known) => {
                    asked.insert(recording.clone());
                    failures.remove(recording);
                    let all = {
                        let mut board = shared.board();
                        board.waiting.remove(recording);
                        board.stuck.remove(recording);
                        if board.known.get(recording) == Some(&known) {
                            continue;
                        }
                        board.known.insert(recording.clone(), known);
                        board.known.clone()
                    };
                    // If it can't be kept, the Mac is asked again at the next start.
                    let _ = replace(path, &toml::to_string(&all).unwrap_or_default());
                }
                Err(failure) => {
                    *failures.entry(recording.clone()).or_default() += 1;
                    match failure {
                        Failure::Mac(why) => {
                            blocked = Some(why);
                            break;
                        }
                        Failure::Recording(why) => {
                            let mut board = shared.board();
                            if board.waiting.contains(recording) {
                                board.stuck.insert(recording.clone(), why);
                            }
                        }
                    }
                }
            }
        }
        let mut board = shared.board();
        board.blocked = blocked;
        // Play makes new recordings, so its end is when to look again. Until then there's
        // something to do only if some are on the way.
        let stored = |known: &Known| known.outcome == Outcome::Stored;
        if board.waiting.len() > board.stuck.len() {
            pause = ASK_AGAIN;
        } else if board.waiting.is_empty() && !board.known.values().any(stored) {
            drop(shared.changed.wait_while(board, quiet));
            pause = ASK_AGAIN;
            continue;
        }
        let waited = shared.changed.wait_timeout_while(board, pause, quiet);
        let timed_out = waited.is_ok_and(|(_, waited)| waited.timed_out());
        pause = if timed_out {
            (pause * 2).min(ASK_AGAIN_AT_MOST)
        } else {
            ASK_AGAIN
        };
    }
}

#[cfg(test)]
mod tests {
    use std::time::Instant;

    use gth_test_support::TempDir;

    use super::*;

    /// A receiver in memory, with the answers of docs/upload.md.
    #[derive(Default)]
    struct Fake {
        files: BTreeMap<String, String>,
        committed: bool,
        /// The answer once committed, or a refusal of everything.
        outcome: &'static str,
        refuse: Option<(u16, &'static str)>,
        requests: Arc<Mutex<Vec<String>>>,
    }

    impl Ask for Fake {
        fn ask(&mut self, request: &Request) -> Result<(u16, Vec<u8>), String> {
            let Request { method, path, body } = request;
            let short = path.split_once('/').map_or("", |(_, rest)| rest);
            (self.requests.lock().unwrap()).push(format!("{method} {short}"));
            if let Some((status, text)) = self.refuse {
                return if status == 0 {
                    Err(text.into())
                } else {
                    Ok((status, text.into()))
                };
            }
            if let Some(name) = short.strip_prefix("files/") {
                let (bytes, sha256) = body.unwrap();
                assert_eq!(sha256_hex(bytes), sha256);
                self.files.insert(name.into(), sha256.into());
                return Ok((200, br#"{"stored": true}"#.to_vec()));
            }
            if *method == "POST" {
                let commit: serde_json::Value = serde_json::from_slice(body.unwrap().0).unwrap();
                assert_eq!(commit["dir_name"], "a.gthrec");
                assert_eq!(commit["files"], serde_json::json!(self.files));
                self.committed = true;
            }
            let missing: Vec<_> = (RECORDING_FILES.iter())
                .filter(|name| !self.files.contains_key(**name))
                .collect();
            let answer = if self.committed {
                self.outcome.to_owned()
            } else {
                serde_json::json!({"status": "uploading", "missing_files": missing}).to_string()
            };
            Ok((200, answer.into_bytes()))
        }
    }

    fn recording(dir: &Path, path: &str) -> PathBuf {
        let dir = dir.join(path);
        std::fs::create_dir_all(&dir).unwrap();
        for name in RECORDING_FILES {
            std::fs::write(dir.join(name), format!("{path} {name}")).unwrap();
        }
        dir
    }

    /// The key is the protocol's (docs/upload.md, "Test vectors").
    #[test]
    fn a_recording_is_sent_under_its_key_and_resumed() {
        struct Key(String);
        impl Ask for Key {
            fn ask(&mut self, request: &Request) -> Result<(u16, Vec<u8>), String> {
                self.0 = request.path.into();
                Err("away".into())
            }
        }
        let dir = TempDir::new("tv-uploads");
        let path = recording(&dir, "empty.gthrec");
        for name in RECORDING_FILES {
            std::fs::write(path.join(name), "").unwrap();
        }
        let mut key = Key(String::new());
        assert_eq!(send(&mut key, &path), Err(Failure::Mac("away".into())));
        assert_eq!(
            key.0,
            "5ac6fd4c0fefbf2e55f03e007355e4f25ba09bcfeaa5956d46d817c01d7552ed"
        );

        let path = recording(&dir, "a.gthrec");
        let mut mac = Fake {
            outcome: r#"{"status": "stored", "game_config_matches": true}"#,
            ..Fake::default()
        };
        // One file is there already: it isn't sent again.
        let there = std::fs::read(path.join("game.toml")).unwrap();
        (mac.files).insert("game.toml".into(), sha256_hex(&there));
        assert_eq!(send(&mut mac, &path).unwrap().outcome, Outcome::Stored);
        let requests = mac.requests.lock().unwrap().join(", ");
        assert_eq!(
            requests,
            "GET , PUT files/start.state, PUT files/inputs.bin, PUT files/checks.bin, \
             PUT files/meta.toml, POST commit"
        );
    }

    #[test]
    fn each_answer_is_understood() {
        let dir = TempDir::new("tv-uploads");
        let path = recording(&dir, "a.gthrec");
        let known = |outcome, detail: &str| {
            Ok(Known {
                outcome,
                detail: detail.into(),
            })
        };
        for (outcome, expected) in [
            (r#"{"status": "verified"}"#, known(Outcome::Verified, "")),
            (r#"{"status": "stored"}"#, known(Outcome::Stored, "")),
            (r#"{"status": "verifying"}"#, known(Outcome::Stored, "")),
            (r#"{"status": "something new"}"#, known(Outcome::Stored, "")),
            (
                r#"{"status": "desynced", "frame": 12, "detail": "frame hash differs"}"#,
                known(Outcome::Desynced, "frame 12: frame hash differs"),
            ),
            (
                r#"{"status": "unverifiable", "reason": "no ROM"}"#,
                known(Outcome::Unverifiable, "no ROM"),
            ),
        ] {
            let mut mac = Fake {
                outcome,
                ..Fake::default()
            };
            assert_eq!(send(&mut mac, &path), expected, "{outcome}");
        }
        let error = r#"{"error": "why", "code": "x"}"#;
        // Whether it says that nothing can be sent, that this one can't, or a refusal.
        for (status, all, this) in [
            (0, true, false),
            (401, true, false),
            (403, true, false),
            (404, true, false),
            (409, false, false),
            (422, false, false),
            (500, false, true),
        ] {
            let mut mac = Fake {
                refuse: Some((status, error)),
                ..Fake::default()
            };
            let sent = send(&mut mac, &path);
            assert_eq!(matches!(sent, Err(Failure::Mac(_))), all, "{status}");
            assert_eq!(matches!(sent, Err(Failure::Recording(_))), this, "{status}");
            if !all && !this {
                assert_eq!(sent, known(Outcome::Refused, "why"), "{status}");
            }
        }
    }

    #[test]
    fn finds_runs_and_tries_that_are_complete() {
        let dir = TempDir::new("tv-uploads");
        for path in [
            "gunbird/b.gthrec",
            "gunbird/a.gthrec",
            "practice/gunbird/c.gthrec",
        ] {
            recording(&dir, path);
        }
        std::fs::write(dir.join("gunbird/runs.tsv"), "").unwrap();
        let running = recording(&dir, "gunbird/running.gthrec");
        std::fs::remove_file(running.join(META_TOML)).unwrap();
        assert_eq!(
            recorded(&dir),
            [
                "gunbird/a.gthrec",
                "gunbird/b.gthrec",
                "practice/gunbird/c.gthrec"
            ]
        );
        assert_eq!(recorded(&dir.join("none")), [""; 0]);
    }

    fn until(what: &str, done: impl Fn() -> bool) {
        let start = Instant::now();
        while !done() {
            assert!(start.elapsed() < Duration::from_secs(20), "never: {what}");
            std::thread::sleep(Duration::from_millis(5));
        }
    }

    #[test]
    fn sends_in_the_menus_only_and_remembers() {
        let dir = TempDir::new("tv-uploads");
        let path = dir.join("uploads.toml");
        let recordings = dir.join("recordings");
        let requests = Arc::new(Mutex::new(Vec::new()));
        let start = |outcome| {
            let mac = Fake {
                outcome,
                requests: requests.clone(),
                ..Fake::default()
            };
            Uploads::with(mac, recordings.clone(), path.clone()).unwrap()
        };
        // `lines` shows an answer before the file holds it, and a dropped `Uploads` still writes
        // its file: the next start, or removing the file, has to wait for that.
        let kept = |outcome: &str| {
            until(&format!("{outcome} in the file"), || {
                std::fs::read_to_string(&path).is_ok_and(|text| text.contains(outcome))
            });
        };
        let mut uploads = start(r#"{"status": "verified"}"#);
        uploads.set_playing(true);
        // Let a look that began before that end.
        std::thread::sleep(Duration::from_millis(50));
        recording(&recordings, "gunbird/a.gthrec");
        std::thread::sleep(Duration::from_millis(50));
        assert!(requests.lock().unwrap().is_empty(), "sent during play");
        uploads.set_playing(false);
        until("checked", || {
            uploads.lines(&["gunbird/"]) == ["The server: 1 checked"]
        });
        assert_eq!(uploads.lines(&["s1945/"]), [""; 0]);
        kept("\"verified\"");
        drop(uploads);

        // Another start knows it, and asks nothing.
        requests.lock().unwrap().clear();
        let uploads = start("");
        assert_eq!(uploads.lines(&[""]), ["The server: 1 checked"]);
        std::thread::sleep(Duration::from_millis(50));
        assert!(requests.lock().unwrap().is_empty());
        drop(uploads);

        // Safe there is safe, and asked about again at the next start at the latest.
        std::fs::remove_file(&path).unwrap();
        let uploads = start(r#"{"status": "stored"}"#);
        until("stored", || {
            uploads.lines(&[""]) == ["The server: 1 safe there"]
        });
        kept("\"stored\"");
        drop(uploads);
        let uploads = start(r#"{"status": "verified"}"#);
        until("checked", || {
            uploads.lines(&[""]) == ["The server: 1 checked"]
        });
        kept("\"verified\"");
        drop(uploads);

        // What couldn't be checked is asked about again at the next start.
        std::fs::remove_file(&path).unwrap();
        let uploads = start(r#"{"status": "unverifiable", "reason": "no ROM"}"#);
        until("no ROM", || {
            uploads.lines(&[""]) == ["1 can't be checked there now: no ROM"]
        });
        kept("\"unverifiable\"");
        drop(uploads);
        let uploads = start(r#"{"status": "verified"}"#);
        until("checked", || {
            uploads.lines(&[""]) == ["The server: 1 checked"]
        });
    }

    /// A Mac that verifies what it's asked about, after `before` has had its say with the number
    /// of the request and the recording's key.
    struct Scripted<F>(u32, F);

    impl<F: FnMut(u32, &str) -> Result<u16, String>> Ask for Scripted<F> {
        fn ask(&mut self, request: &Request) -> Result<(u16, Vec<u8>), String> {
            self.0 += 1;
            let status = (self.1)(self.0, request.path)?;
            Ok((status, br#"{"status": "verified"}"#.to_vec()))
        }
    }

    fn scripted(
        dir: &Path,
        before: impl FnMut(u32, &str) -> Result<u16, String> + Send + 'static,
    ) -> Uploads {
        let (recordings, path) = (dir.join("recordings"), dir.join("uploads.toml"));
        Uploads::with(Scripted(0, before), recordings, path).unwrap()
    }

    fn key(dir: &Path) -> String {
        let mut key = String::new();
        let mut mac = Scripted(0, |_, path: &str| {
            key = path.into();
            Ok(200)
        });
        send(&mut mac, dir).unwrap();
        key
    }

    /// One that can't be read and one the Mac fails on, in front of good ones.
    #[test]
    fn a_recording_that_cannot_be_sent_holds_up_no_other() {
        let dir = TempDir::new("tv-uploads");
        let recordings = dir.join("recordings");
        let broken = recording(&recordings, "gunbird/a.gthrec");
        let state = broken.join("start.state");
        let bytes = std::fs::read(&state).unwrap();
        std::fs::remove_file(&state).unwrap();
        let hated = key(&recording(&recordings, "gunbird/b.gthrec"));
        recording(&recordings, "gunbird/c.gthrec");
        recording(&recordings, "s1945/d.gthrec");
        let well = Arc::new(Mutex::new(false));
        let mut uploads = scripted(&dir, {
            let well = well.clone();
            move |_, key| {
                Ok(if key == hated && !*well.lock().unwrap() {
                    500
                } else {
                    200
                })
            }
        });
        until("the good ones", || {
            uploads.lines(&[""])
                == [
                    "The server: 2 checked",
                    "2 can't be sent now: b.gthrec: the server answered with an error (500)",
                ]
        });
        let lines = uploads.lines(&["gunbird/a"]);
        assert!(
            lines[0].starts_with("1 can't be sent now: a.gthrec: cannot read start.state"),
            "{lines:?}"
        );
        assert_eq!(uploads.lines(&["s1945/"]), ["The server: 1 checked"]);
        // Tried again later, at the latest after play.
        std::fs::write(&state, bytes).unwrap();
        *well.lock().unwrap() = true;
        uploads.set_playing(true);
        uploads.set_playing(false);
        until("all", || uploads.lines(&[""]) == ["The server: 4 checked"]);
    }

    /// A Mac that gives no answer to one recording looks as if it were away.
    #[test]
    fn another_recording_is_tried_first_after_no_answer() {
        let dir = TempDir::new("tv-uploads");
        let recordings = dir.join("recordings");
        let hated = key(&recording(&recordings, "gunbird/a.gthrec"));
        recording(&recordings, "gunbird/b.gthrec");
        let mut uploads = scripted(&dir, move |_, key| match key == hated {
            true => Err("no answer".into()),
            false => Ok(200),
        });
        until("the first attempt", || uploads.lines(&[""]).len() == 2);
        uploads.set_playing(true);
        uploads.set_playing(false);
        until("the other", || {
            uploads.lines(&[""])
                == [
                    "The server: 1 checked, 1 on the way",
                    "They wait here for now: no answer",
                ]
        });
    }

    /// Nothing new to send: the thread waits for play to end.
    #[test]
    fn a_recording_made_after_the_first_was_checked_is_sent() {
        let dir = TempDir::new("tv-uploads");
        let recordings = dir.join("recordings");
        recording(&recordings, "gunbird/a.gthrec");
        let mut uploads = scripted(&dir, |_, _| Ok(200));
        for (name, checked) in [
            ("b", "The server: 2 checked"),
            ("c", "The server: 3 checked"),
        ] {
            until("checked", || uploads.lines(&[""]).len() == 1);
            std::thread::sleep(Duration::from_millis(20)); // it's waiting by now
            uploads.set_playing(true);
            std::thread::sleep(Duration::from_millis(20));
            recording(&recordings, &format!("gunbird/{name}.gthrec"));
            uploads.set_playing(false);
            until(checked, || uploads.lines(&[""]) == [checked]);
        }
    }

    /// The Mac takes its time over the first request, and play begins meanwhile.
    fn slow(
        dir: &Path,
    ) -> (
        Uploads,
        Arc<Mutex<Vec<String>>>,
        std::sync::mpsc::Sender<()>,
    ) {
        let requests = Arc::new(Mutex::new(Vec::new()));
        let (answer, wait) = std::sync::mpsc::channel();
        let uploads = scripted(dir, {
            let requests = requests.clone();
            move |count, key| {
                requests.lock().unwrap().push(key.into());
                if count == 1 {
                    wait.recv().unwrap();
                }
                Ok(200)
            }
        });
        until("the first request", || requests.lock().unwrap().len() == 1);
        (uploads, requests, answer)
    }

    #[test]
    fn play_over_before_the_answer_is_not_missed() {
        let dir = TempDir::new("tv-uploads");
        let recordings = dir.join("recordings");
        let first = key(&recording(&recordings, "gunbird/a.gthrec"));
        let last = key(&recording(&recordings, "gunbird/c.gthrec"));
        let (mut uploads, requests, answer) = slow(&dir);
        uploads.set_playing(true);
        let new = key(&recording(&recordings, "gunbird/b.gthrec"));
        uploads.set_playing(false);
        answer.send(()).unwrap();
        until("all", || uploads.lines(&[""]) == ["The server: 3 checked"]);
        // It looks again at once, not after the ones it knew of.
        assert_eq!(*requests.lock().unwrap(), [first, new, last]);
    }

    #[test]
    fn play_stops_what_waits() {
        let dir = TempDir::new("tv-uploads");
        let recordings = dir.join("recordings");
        for name in ["a", "b", "c"] {
            recording(&recordings, &format!("gunbird/{name}.gthrec"));
        }
        let (mut uploads, requests, answer) = slow(&dir);
        uploads.set_playing(true);
        answer.send(()).unwrap();
        until("the first's answer", || {
            uploads.lines(&[""]) == ["The server: 1 checked, 2 on the way"]
        });
        std::thread::sleep(Duration::from_millis(50));
        assert_eq!(requests.lock().unwrap().len(), 1, "sent during play");
        uploads.set_playing(false);
        until("all", || uploads.lines(&[""]) == ["The server: 3 checked"]);
    }

    /// Between the requests for one recording too.
    #[test]
    fn play_stops_a_recording_midway() {
        let dir = TempDir::new("tv-uploads");
        let path = recording(&dir, "a.gthrec");
        let mut mac = Fake {
            outcome: r#"{"status": "verified"}"#,
            ..Fake::default()
        };
        let shared = Shared::default();
        shared.board().playing = true;
        let mut in_menus = InMenus {
            mac: &mut mac,
            shared: &shared,
            stopped: false,
        };
        assert!(send(&mut in_menus, &path).is_err() && in_menus.stopped);
        assert!(mac.requests.lock().unwrap().is_empty());
    }

    #[test]
    fn says_why_recordings_wait() {
        let dir = TempDir::new("tv-uploads");
        recording(&dir, "gunbird/a.gthrec");
        let mac = Fake {
            refuse: Some((0, "the server isn't on the network")),
            ..Fake::default()
        };
        let uploads = Uploads::with(mac, dir.to_path_buf(), dir.join("uploads.toml")).unwrap();
        until("blocked", || {
            uploads.lines(&["gunbird/"])
                == [
                    "The server: 1 on the way",
                    "They wait here for now: the server isn't on the network",
                ]
        });
    }
}
