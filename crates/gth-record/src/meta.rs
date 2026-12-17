//! `meta.toml`: what a recording is of and how it was made, kept with it forever.

use std::collections::BTreeMap;
use std::path::Path;

use serde::{Deserialize, Serialize};

use crate::format::MAX_FRAMES;
use crate::{Result, format_error};

/// The recording format version this build writes. Bump it when any file's layout or meaning
/// changes; [`Recording::open`](crate::Recording::open) reads it and the versions from
/// [`OLDEST_FORMAT_VERSION`] on, through migrations, and refuses others. The stored
/// `game.toml` is read with today's gth-config, so a change to the game.toml schema that an
/// old file no longer parses under is a format change too (docs/recording-format.md,
/// "Versioning"). Version 2 added game.toml's required `settle_frames`.
pub const FORMAT_VERSION: u32 = 2;

/// The oldest recording format version this build reads.
pub const OLDEST_FORMAT_VERSION: u32 = 1;

/// The parsed `meta.toml` (docs/recording-format.md, "meta.toml").
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Meta {
    pub format_version: u32,
    /// The game's directory name under `games/`.
    pub game_id: String,
    /// SHA-1 of the recording's `game.toml` (the config it was made with, in canonical form).
    pub game_config_sha1: String,
    pub recorder: RecorderKind,
    /// Who played: a person's handle, or a policy and its checkpoint.
    pub player: String,
    /// The license the recording is shared under, e.g. `CC-BY-NC-4.0`.
    pub license: String,
    /// Seconds since the Unix epoch when recording started.
    pub created_unix: u64,
    /// The core's frame rate (`retro_get_system_av_info`).
    pub fps: f64,
    /// Emulated frames in `inputs.bin`.
    pub frames: u64,
    /// Agent steps: the frames with the step-end flag.
    pub steps: u64,
    /// Frames between two checks in `checks.bin` (a last check follows the last frame).
    pub checks_every: u32,
    pub core: CoreMeta,
    /// The content file the core loaded; `None` when it loaded none, or a path that doesn't
    /// exist (a clone `in_parent`).
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub content: Option<ContentMeta>,
    pub start: StartMeta,
    /// The harness build: `_native.build_info()` (version, git commit, target, rustc).
    pub harness: BTreeMap<String, String>,
    /// A side recording branched off another (a death clip from gth-play's rewind): where
    /// it starts in its parent and why. `None` for a recording made from its own start.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub branch: Option<BranchMeta>,
    /// The rewinds spliced into this recording, in the order they happened: each truncated
    /// the recording to its `frame` and play went on from there. Only rewinds still on the
    /// recording's timeline are kept (a later rewind to an earlier frame drops them).
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub rewind: Vec<RewindMeta>,
    /// The credits the recording played on, when not all of it was the first: the credit at
    /// its start and the frames before each continue. `None`: credit 1 throughout.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub credit: Option<CreditMeta>,
    /// A try at a practice spot, started from a savestate of someone's choosing rather than
    /// the game's reset: which spot. `None` for every other recording.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub practice: Option<PracticeMeta>,
}

/// `[practice]`: the spot a practice try started from (docs/recording-format.md,
/// "Practice").
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct PracticeMeta {
    /// The spot as the player's list names it; not empty.
    pub spot: String,
    /// SHA-1 of the spot's savestate as the list holds it: the list may be renamed and
    /// renumbered. `[start]` has the state the recording starts from, as the core saved it
    /// after loading this one.
    pub state_sha1: String,
}

/// `[credit]`: which credit (1 for the first, 2 after one continue, ...) each frame was
/// played on (docs/recording-format.md, "Credits").
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct CreditMeta {
    /// The credit at the first frame: more than 1 for a recording started from a savestate
    /// taken after a continue.
    pub start: u32,
    /// The frames recorded before each continue, ascending: frame `n` (counted from 0) is
    /// the first of the continue's script, and the first on the next credit.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub continues: Vec<u64>,
}

impl CreditMeta {
    /// The credit of frame `frame` (counted from 0): equally, the credit an observation shows
    /// after `frame + 1` frames.
    pub fn of_frame(&self, frame: u64) -> u32 {
        let continues = self.continues.partition_point(|&n| n <= frame);
        self.start.saturating_add(continues as u32)
    }
}

/// Why gth-play rewound.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum RewindCause {
    /// The game's `lives` RAM variable dropped: a death, rewound automatically.
    Lives,
    /// The player pressed the rewind hotkey.
    Manual,
}

impl RewindCause {
    /// The name in `meta.toml`.
    pub fn name(self) -> &'static str {
        match self {
            RewindCause::Lives => "lives",
            RewindCause::Manual => "manual",
        }
    }
}

/// `[branch]`: a side recording's place in the recording it branched from.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct BranchMeta {
    /// The parent recording's directory name (`<id>.gthrec`), beside this one.
    pub parent: String,
    /// The parent's frames before this recording's start state: its start state is the
    /// parent's state after `frame` frames, on the parent's timeline when the branch was made
    /// (a later rewind of the parent to an earlier frame replaces that timeline).
    pub frame: u64,
    pub cause: RewindCause,
}

/// One `[[rewind]]`: the recording was truncated to `frame` frames and went on from there.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct RewindMeta {
    /// The frames kept: the frames after it were replaced.
    pub frame: u64,
    pub cause: RewindCause,
    /// The side recording holding the replaced frames (`<id>.gthrec`, beside this one), whose
    /// `[branch]` points back here.
    pub clip: String,
}

/// Who or what produced the inputs.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum RecorderKind {
    /// A person playing (`gth-play`).
    Human,
    /// A learned policy.
    Policy,
    /// Scripted or random inputs (tests, harness rollouts).
    Scripted,
    /// Converted from another format (a MAME `.inp`).
    Converted,
}

impl RecorderKind {
    pub const ALL: [RecorderKind; 4] = [
        RecorderKind::Human,
        RecorderKind::Policy,
        RecorderKind::Scripted,
        RecorderKind::Converted,
    ];

    /// The name in `meta.toml`.
    pub fn name(self) -> &'static str {
        match self {
            RecorderKind::Human => "human",
            RecorderKind::Policy => "policy",
            RecorderKind::Scripted => "scripted",
            RecorderKind::Converted => "converted",
        }
    }

    /// The kind named `name` in `meta.toml`, or `None`.
    pub fn from_name(name: &str) -> Option<RecorderKind> {
        RecorderKind::ALL
            .into_iter()
            .find(|kind| kind.name() == name)
    }
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct CoreMeta {
    /// The core's name in game.toml and `cores.lock`.
    pub name: String,
    /// What `retro_get_system_info` reported.
    pub library_name: String,
    pub library_version: String,
    /// The core's `cores.lock` entry (a `gth_config::CoreLock`), when the caller has one. Kept
    /// as a plain table, so a later change to the lock's schema doesn't make old recordings
    /// unreadable: nothing reads it back to replay.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub lock: Option<toml::Table>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ContentMeta {
    /// The file name the core was given (for a disc, its cue sheet).
    pub file: String,
    /// The SHA-1 of the file that identifies the content; `None` for a disc, which its
    /// `tracks` identify.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub sha1: Option<String>,
    /// A disc's tracks, the files its cue sheet names, in order; empty for other content.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub tracks: Vec<TrackMeta>,
    /// A disc's layout: the SHA-1 of its cue sheet's tracks, modes, indexes and gaps
    /// (`gth_config::cue_layout`); `None` for other content.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub layout_sha1: Option<String>,
}

/// One track of a disc the core loaded.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct TrackMeta {
    /// The name the cue sheet gives it.
    pub file: String,
    pub sha1: String,
}

/// The savestate the recording starts from, `start.state` (zstd).
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct StartMeta {
    /// SHA-1 of the uncompressed state.
    pub sha1: String,
    /// Uncompressed size in bytes.
    pub size: u64,
}

#[derive(Deserialize)]
struct VersionOnly {
    format_version: u32,
}

impl Meta {
    /// Parses `meta.toml`, checking the format version first, so a recording from another
    /// version is refused by its version rather than by a field this build doesn't know. Also
    /// refuses more than 2^24 `frames`.
    pub fn parse(text: &str, path: &Path) -> Result<Meta> {
        let error = |e: toml::de::Error| format_error(path, e.to_string());
        // `VersionOnly` ignores the other fields.
        let VersionOnly { format_version } = toml::from_str(text).map_err(error)?;
        if !(OLDEST_FORMAT_VERSION..=FORMAT_VERSION).contains(&format_version) {
            return Err(format_error(
                path,
                format!(
                    "format version {format_version}; this build reads versions \
                     {OLDEST_FORMAT_VERSION} to {FORMAT_VERSION}"
                ),
            ));
        }
        let meta: Meta = toml::from_str(text).map_err(error)?;
        if meta.frames > MAX_FRAMES {
            return Err(format_error(
                path,
                format!("{} frames; the most is {MAX_FRAMES}", meta.frames),
            ));
        }
        if let Some(content) = &meta.content {
            let disc = !content.tracks.is_empty();
            if content.sha1.is_some() == disc || content.layout_sha1.is_some() != disc {
                return Err(format_error(
                    path,
                    "content needs either sha1 or (for a disc) tracks and layout_sha1".to_string(),
                ));
            }
        }
        if meta.practice.as_ref().is_some_and(|p| p.spot.is_empty()) {
            return Err(format_error(path, "practice.spot is empty".to_string()));
        }
        if let Some(credit) = &meta.credit {
            if credit.start == 0 {
                return Err(format_error(
                    path,
                    "credit.start is 0: credits count from 1".to_string(),
                ));
            }
            let ascending = credit.continues.windows(2).all(|pair| pair[0] < pair[1]);
            if !ascending || credit.continues.last().is_some_and(|&n| n >= meta.frames) {
                return Err(format_error(
                    path,
                    format!(
                        "credit.continues {:?} must ascend and stay below the {} frames",
                        credit.continues, meta.frames
                    ),
                ));
            }
        }
        Ok(meta)
    }

    pub fn to_toml(&self) -> String {
        toml::to_string(self).expect("every field serializes to TOML")
    }

    /// The credit of frame `frame` (counted from 0), 1 without `[credit]`.
    pub fn credit_of_frame(&self, frame: u64) -> u32 {
        self.credit
            .as_ref()
            .map_or(1, |credit| credit.of_frame(frame))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn recorder_names_are_the_meta_toml_names() {
        #[derive(Serialize)]
        struct One {
            recorder: RecorderKind,
        }
        for kind in RecorderKind::ALL {
            let text = toml::to_string(&One { recorder: kind }).unwrap();
            assert_eq!(text.trim(), format!("recorder = \"{}\"", kind.name()));
            assert_eq!(RecorderKind::from_name(kind.name()), Some(kind));
        }
        assert_eq!(RecorderKind::from_name("Human"), None);
    }

    #[test]
    fn branch_and_rewinds_round_trip_and_are_optional() {
        let mut meta = Meta {
            format_version: FORMAT_VERSION,
            game_id: "gunhed".into(),
            game_config_sha1: "0".repeat(40),
            recorder: RecorderKind::Human,
            player: "test".into(),
            license: "CC0-1.0".into(),
            created_unix: 0,
            fps: 60.0,
            frames: 10,
            steps: 10,
            checks_every: 60,
            core: CoreMeta {
                name: "gth_testcore".into(),
                library_name: "gth-testcore".into(),
                library_version: "0".into(),
                lock: None,
            },
            content: None,
            start: StartMeta {
                sha1: "0".repeat(40),
                size: 1,
            },
            harness: BTreeMap::new(),
            branch: None,
            rewind: Vec::new(),
            credit: None,
            practice: None,
        };
        let plain = meta.to_toml();
        for table in ["branch", "rewind", "practice"] {
            assert!(!plain.contains(table), "{plain}");
        }
        assert_eq!(Meta::parse(&plain, Path::new("m")).unwrap(), meta);

        meta.branch = Some(BranchMeta {
            parent: "gunhed-main.gthrec".into(),
            frame: 120,
            cause: RewindCause::Lives,
        });
        meta.rewind = vec![
            RewindMeta {
                frame: 5,
                cause: RewindCause::Manual,
                clip: "a.gthrec".into(),
            },
            RewindMeta {
                frame: 7,
                cause: RewindCause::Lives,
                clip: "b.gthrec".into(),
            },
        ];
        let text = meta.to_toml();
        assert!(
            text.contains("[branch]") && text.contains("[[rewind]]"),
            "{text}"
        );
        assert!(text.contains("cause = \"lives\""), "{text}");
        assert_eq!(Meta::parse(&text, Path::new("m")).unwrap(), meta);

        assert!(!text.contains("credit"), "{text}");
        assert_eq!(meta.credit_of_frame(9), 1);
        meta.credit = Some(CreditMeta {
            start: 2,
            continues: vec![3, 6],
        });
        let text = meta.to_toml();
        assert!(
            text.contains("[credit]\nstart = 2\ncontinues = [3, 6]"),
            "{text}"
        );
        assert_eq!(Meta::parse(&text, Path::new("m")).unwrap(), meta);
        let credits: Vec<_> = (0..10).map(|frame| meta.credit_of_frame(frame)).collect();
        assert_eq!(credits, [2, 2, 2, 3, 3, 3, 4, 4, 4, 4]);

        for (from, to, reason) in [
            ("start = 2", "start = 0", "credits count from 1"),
            ("[3, 6]", "[6, 3]", "must ascend"),
            ("[3, 6]", "[3, 3]", "must ascend"),
            ("[3, 6]", "[3, 10]", "below the 10 frames"),
            ("continues", "continued", "unknown field"),
        ] {
            let error = Meta::parse(&text.replace(from, to), Path::new("m")).unwrap_err();
            assert!(error.to_string().contains(reason), "{to}: {error}");
        }

        meta.practice = Some(PracticeMeta {
            spot: "Stage 2: 33s in".into(),
            state_sha1: "1".repeat(40),
        });
        let text = meta.to_toml();
        assert!(
            text.contains("[practice]\nspot = \"Stage 2: 33s in\"\n"),
            "{text}"
        );
        assert_eq!(Meta::parse(&text, Path::new("m")).unwrap(), meta);
        let unnamed = text.replace("\"Stage 2: 33s in\"", "\"\"");
        let error = Meta::parse(&unnamed, Path::new("m")).unwrap_err();
        assert!(
            error.to_string().contains("practice.spot is empty"),
            "{error}"
        );
    }
}
