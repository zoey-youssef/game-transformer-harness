//! `games/<game-id>/game.toml`: everything the harness needs to run one game (docs/games.md).

use std::collections::BTreeMap;
use std::path::Path;

use serde::{Deserialize, Serialize};

use crate::{Condition, RamValue, Result, invalid};

/// One game's config. [`GameConfig::parse`] and [`GameConfig::load`] validate it fully.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct GameConfig {
    /// The name the players list the game by ([`GameConfig::title_or`]); no recording keeps it
    /// ([`GameConfig::recorded_toml`]).
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub title: Option<String>,
    /// The core's name in `cores.lock`.
    pub core: String,
    /// Neutral frames the core runs after each savestate load, before loading it again, so the
    /// first frame after the load doesn't depend on what the process ran before it: 1 for
    /// FBNeo drivers that draw with state computed after the previous frame (docs/games.md).
    pub settle_frames: u32,
    /// How far to turn the core's frame clockwise: 90 or 270 for vertical (tate) games.
    pub orientation: Orientation,
    /// The part of the core's frame to keep, before rotation; `None` keeps all of it.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub crop: Option<Crop>,
    /// The content file the core loads, with its `parents` (a clone set's parent sets).
    pub content: FileSpec,
    /// BIOS files the core needs in the system directory; `file` may be a path relative to
    /// it (`fbneo/pgm.zip`).
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub bios: Vec<FileSpec>,
    /// Game buttons (RetroPad names) and the action-space slot each one is pressed by.
    pub buttons: BTreeMap<RetroButton, Slot>,
    /// How an episode starts after the core is back at its load state.
    pub reset: Reset,
    /// Named RAM variables (`score`, `lives`, `bombs`, `stage`, `credits`, ...).
    #[serde(default, skip_serializing_if = "BTreeMap::is_empty")]
    pub ram: BTreeMap<String, RamValue>,
    pub episode: Episode,
    /// Per-term reward weights (docs/games.md, "Reward"); `None` for a game whose rewards
    /// aren't set yet, which the env then refuses `reward="config"` for.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub reward: Option<RewardWeights>,
    /// Core option values (`SET_VARIABLES` keys); the rest keep the core's defaults.
    #[serde(default, skip_serializing_if = "BTreeMap::is_empty")]
    pub core_options: BTreeMap<String, String>,
    /// The board whose hardware sprite list gth-sprites decodes into training labels, or
    /// `None` when the game has no sprite stream (docs/recording-format.md, "Sprite labels").
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub sprite_hw: Option<SpriteHw>,
    /// An Atari game's minimal action set: the ALE action numbers (0-17, ascending) that do
    /// something in it, from ALE's `getMinimalActionSet`. A protocol's `atari_minimal` action
    /// set needs it; empty for every other game.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub atari_minimal_actions: Vec<u8>,
}

/// A sprite hardware decoder (`sprite_hw`): where the core holds the drawn sprite list (named
/// areas or memory) and how to read it.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum SpriteHw {
    /// Psikyo's 68EC020 boards (Gunbird, Strikers 1945) on our FBNeo fork.
    Psikyo,
    /// The test core's marker list (`gth_testcore_sprites = "on"`, or `"after"` to read it
    /// after the frame).
    Testcore,
    /// Toaplan 1 (FBNeo `d_toaplan1.cpp`). Decoder not written: binding fails.
    Toaplan1,
    /// Toaplan 2's GP9001 VDP (FBNeo `toa_gp9001.cpp`). Decoder not written: binding fails.
    Gp9001,
    /// Cave's 68000 boards (FBNeo `cave_sprite.cpp`). Decoder not written: binding fails.
    Cave68k,
    /// IGS PolyGame Master (FBNeo `pgm_draw.cpp`). Decoder not written: binding fails.
    Pgm,
    /// The NES PPU's OAM (fceumm). Decoder not written: binding fails.
    Nes,
    /// The PC Engine VDC's sprite attribute table (beetle-pce-fast). Decoder not written:
    /// binding fails.
    Pce,
    /// The Genesis VDP's sprite attribute table (genesis_plus_gx). Decoder not written:
    /// binding fails.
    Genesis,
}

impl SpriteHw {
    /// Every board, in declaration order.
    pub const ALL: [SpriteHw; 9] = [
        SpriteHw::Psikyo,
        SpriteHw::Testcore,
        SpriteHw::Toaplan1,
        SpriteHw::Gp9001,
        SpriteHw::Cave68k,
        SpriteHw::Pgm,
        SpriteHw::Nes,
        SpriteHw::Pce,
        SpriteHw::Genesis,
    ];

    /// The name in `game.toml` and in a shard's `meta.json` (`sprite_hw`).
    pub fn name(self) -> &'static str {
        match self {
            SpriteHw::Psikyo => "psikyo",
            SpriteHw::Testcore => "testcore",
            SpriteHw::Toaplan1 => "toaplan1",
            SpriteHw::Gp9001 => "gp9001",
            SpriteHw::Cave68k => "cave68k",
            SpriteHw::Pgm => "pgm",
            SpriteHw::Nes => "nes",
            SpriteHw::Pce => "pce",
            SpriteHw::Genesis => "genesis",
        }
    }
}

/// Clockwise rotation of the core's frame.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(try_from = "u32", into = "u32")]
pub enum Orientation {
    Deg0,
    Deg90,
    Deg270,
}

impl Orientation {
    pub fn degrees(self) -> u32 {
        match self {
            Orientation::Deg0 => 0,
            Orientation::Deg90 => 90,
            Orientation::Deg270 => 270,
        }
    }
}

impl TryFrom<u32> for Orientation {
    type Error = String;

    fn try_from(degrees: u32) -> Result<Self, String> {
        match degrees {
            0 => Ok(Orientation::Deg0),
            90 => Ok(Orientation::Deg90),
            270 => Ok(Orientation::Deg270),
            _ => Err(format!("orientation must be 0, 90 or 270, not {degrees}")),
        }
    }
}

impl From<Orientation> for u32 {
    fn from(orientation: Orientation) -> u32 {
        orientation.degrees()
    }
}

/// `[x, y, width, height]` in the core's pixels.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(try_from = "[usize; 4]", into = "[usize; 4]")]
pub struct Crop {
    pub x: usize,
    pub y: usize,
    pub width: usize,
    pub height: usize,
}

impl TryFrom<[usize; 4]> for Crop {
    type Error = String;

    fn try_from([x, y, width, height]: [usize; 4]) -> Result<Self, String> {
        if width == 0 || height == 0 {
            return Err(format!("crop {width}x{height} is empty"));
        }
        Ok(Crop {
            x,
            y,
            width,
            height,
        })
    }
}

impl From<Crop> for [usize; 4] {
    fn from(crop: Crop) -> Self {
        [crop.x, crop.y, crop.width, crop.height]
    }
}

/// A file the harness looks for: identified by size and hashes, or, for an archive whose own
/// hash depends on how it was packed (an arcade set's zip), by name with its members listed,
/// or, for a disc image (a cue sheet), by the tracks it names.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(try_from = "RawFileSpec", into = "RawFileSpec")]
pub struct FileSpec {
    /// The name the core expects: a plain file name, or for a BIOS a relative path whose
    /// components are plain names.
    pub file: String,
    /// `None` for an archive, which has `members` instead.
    pub hashes: Option<Hashes>,
    /// Files inside an archive, checked by the ROM audit.
    pub members: Vec<Member>,
    /// For the content only: files the core needs next to it, such as the parent set of an
    /// arcade clone (`ddp3.zip` for `ddpdojblk.zip`).
    pub parents: Vec<FileSpec>,
    /// For the content only: the content is a clone inside its first parent's archive (a
    /// merged set), so no file of its own exists. The harness finds that parent and passes
    /// the core `<parent's directory>/<file>`, which a core that loads from the path (FBNeo)
    /// resolves through the parent archive.
    pub in_parent: bool,
    /// For the content only: a disc. `file` is its cue sheet, which has no hashes of its own
    /// (dumping tools write different headers); the tracks it names, in order, are the files
    /// beside it, identified by size and SHA-1 (docs/games.md, "Discs").
    pub tracks: Vec<Track>,
}

impl FileSpec {
    /// Whether this is a disc: a cue sheet with `tracks`.
    pub fn is_disc(&self) -> bool {
        !self.tracks.is_empty()
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Hashes {
    pub size: u64,
    /// 40 lowercase hex digits.
    pub sha1: String,
    /// 8 lowercase hex digits.
    pub crc32: String,
    /// 32 lowercase hex digits, optional: the hash a core identifies the file by, checked by
    /// the ROM audit only (ALE's game table, for an Atari ROM).
    pub md5: Option<String>,
}

/// A file inside an archive.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Member {
    pub name: String,
    pub size: u64,
    pub sha1: String,
    pub crc32: String,
}

/// One track of a disc: a file the cue sheet names, beside it.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Track {
    /// The name the dump gives it; the cue sheet's `FILE` line may name it otherwise.
    pub file: String,
    pub size: u64,
    /// 40 lowercase hex digits.
    pub sha1: String,
    /// 8 lowercase hex digits.
    pub crc32: String,
}

impl Track {
    /// The track as a plain [`FileSpec`], for the lookups and the audit.
    pub fn spec(&self) -> FileSpec {
        FileSpec {
            file: self.file.clone(),
            hashes: Some(Hashes {
                size: self.size,
                sha1: self.sha1.clone(),
                crc32: self.crc32.clone(),
                md5: None,
            }),
            members: Vec::new(),
            parents: Vec::new(),
            in_parent: false,
            tracks: Vec::new(),
        }
    }
}

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct RawFileSpec {
    file: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    size: Option<u64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    sha1: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    crc32: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    md5: Option<String>,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    members: Vec<Member>,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    parents: Vec<FileSpec>,
    #[serde(default, skip_serializing_if = "is_false")]
    in_parent: bool,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    tracks: Vec<Track>,
}

fn is_false(value: &bool) -> bool {
    !value
}

fn check_hex(what: &str, value: &str, digits: usize) -> Result<(), String> {
    if value.len() == digits
        && value
            .bytes()
            .all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f'))
    {
        Ok(())
    } else {
        Err(format!(
            "{what} {value:?} isn't {digits} lowercase hex digits"
        ))
    }
}

/// A plain file name: no directories, so a config can't point outside its directory, and
/// no `:`, so on Windows it can't be drive-relative (`C:x`) or name a stream.
pub(crate) fn check_file_name(what: &str, name: &str) -> Result<(), String> {
    if name.is_empty() || name.contains(['/', '\\', ':']) || name == "." || name == ".." {
        Err(format!("{what} {name:?} must be a plain file name"))
    } else {
        Ok(())
    }
}

/// A relative path of plain names joined by `/` (no `..`, no root, no drive), so it stays
/// inside the directory it is joined to.
pub(crate) fn check_relative_path(what: &str, path: &str) -> Result<(), String> {
    (path.split('/'))
        .try_for_each(|name| check_file_name(what, name))
        .map_err(|_| format!("{what} {path:?} must be a plain file name or relative path"))
}

impl TryFrom<RawFileSpec> for FileSpec {
    type Error = String;

    fn try_from(raw: RawFileSpec) -> Result<Self, String> {
        check_relative_path("file", &raw.file)?;
        let plain = raw.members.is_empty() && raw.tracks.is_empty();
        let hashes = match (raw.size, raw.sha1, raw.crc32, plain) {
            (Some(size), Some(sha1), Some(crc32), true) => {
                check_hex("sha1", &sha1, 40)?;
                check_hex("crc32", &crc32, 8)?;
                if let Some(md5) = &raw.md5 {
                    check_hex("md5", md5, 32)?;
                }
                Some(Hashes {
                    size,
                    sha1,
                    crc32,
                    md5: raw.md5,
                })
            }
            (None, None, None, false)
                if raw.md5.is_none() && (raw.members.is_empty() || raw.tracks.is_empty()) =>
            {
                None
            }
            _ => {
                return Err(format!(
                    "{}: give `size`, `sha1` and `crc32` (and optionally `md5`), or (for an \
                     archive) `members`, or (for a disc's cue sheet) `tracks`",
                    raw.file
                ));
            }
        };
        for member in &raw.members {
            check_hex("sha1", &member.sha1, 40)?;
            check_hex("crc32", &member.crc32, 8)?;
        }
        for (i, track) in raw.tracks.iter().enumerate() {
            check_file_name("track file", &track.file)?;
            check_hex("sha1", &track.sha1, 40)?;
            check_hex("crc32", &track.crc32, 8)?;
            if raw.tracks[..i].iter().any(|other| other.file == track.file) {
                return Err(format!(
                    "{}: track {} is listed twice",
                    raw.file, track.file
                ));
            }
        }
        Ok(FileSpec {
            file: raw.file,
            hashes,
            members: raw.members,
            parents: raw.parents,
            in_parent: raw.in_parent,
            tracks: raw.tracks,
        })
    }
}

impl From<FileSpec> for RawFileSpec {
    fn from(spec: FileSpec) -> Self {
        let (size, sha1, crc32, md5) = match spec.hashes {
            Some(Hashes {
                size,
                sha1,
                crc32,
                md5,
            }) => (Some(size), Some(sha1), Some(crc32), md5),
            None => (None, None, None, None),
        };
        RawFileSpec {
            file: spec.file,
            size,
            sha1,
            crc32,
            md5,
            members: spec.members,
            parents: spec.parents,
            in_parent: spec.in_parent,
            tracks: spec.tracks,
        }
    }
}

/// The libretro RetroPad's buttons, by their `RETRO_DEVICE_ID_JOYPAD_*` names.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum RetroButton {
    B,
    Y,
    Select,
    Start,
    Up,
    Down,
    Left,
    Right,
    A,
    X,
    L,
    R,
    L2,
    R2,
    L3,
    R3,
}

impl RetroButton {
    /// Its bit in the joypad mask (`1 << RETRO_DEVICE_ID_JOYPAD_*`).
    pub fn bit(self) -> u16 {
        1 << self as u16
    }

    /// Whether a game may map it to a slot: not the d-pad (the direction does that) and not
    /// select or start (coin and start are the harness's, pressed only by reset scripts).
    pub fn is_action_button(self) -> bool {
        !matches!(
            self,
            RetroButton::Select
                | RetroButton::Start
                | RetroButton::Up
                | RetroButton::Down
                | RetroButton::Left
                | RetroButton::Right
        )
    }
}

/// A unified action-space button slot, the same across games (docs/actions.md).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Slot {
    Shot,
    Bomb,
    Aux1,
    Aux2,
}

impl Slot {
    pub const ALL: [Slot; 4] = [Slot::Shot, Slot::Bomb, Slot::Aux1, Slot::Aux2];

    pub fn name(self) -> &'static str {
        match self {
            Slot::Shot => "shot",
            Slot::Bomb => "bomb",
            Slot::Aux1 => "aux1",
            Slot::Aux2 => "aux2",
        }
    }
}

/// How an episode starts, after the core is back at the state right after loading.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case", deny_unknown_fields)]
pub enum Reset {
    /// Inputs to play, in order: insert a coin, press start, wait for the stage.
    Script(Vec<ResetStep>),
    /// A savestate file, in `<data_dir>/states/<game-id>/` (made from the user's own ROM, so
    /// never committed).
    State(StateFile),
}

/// A reset savestate: its file name and SHA-1, checked when the game loads, since a
/// savestate only fits the core build that made it.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct StateFile {
    pub file: String,
    /// 40 lowercase hex digits.
    pub sha1: String,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ResetStep {
    /// Buttons held, any RetroPad button (select is coin on arcade cores).
    pub press: Vec<RetroButton>,
    /// Frames to hold them, at least 1.
    pub frames: u32,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Episode {
    /// When the episode ends, on RAM variables, e.g. `lives == 0 && game_over != 0`. With
    /// credits left, this is where the harness plays [`continue_script`](Self::continue_script).
    pub terminate: Condition,
    /// Inputs that spend one more credit from where `terminate` first holds (the continue
    /// screen, or GAME OVER): coin, start, and frames until play resumes. Empty for a game
    /// that has none yet, which the env then runs on one credit only.
    #[serde(default, rename = "continue", skip_serializing_if = "Vec::is_empty")]
    pub continue_script: Vec<ResetStep>,
}

/// The weights of the reward's terms, each required (docs/games.md, "Reward"): the reward of a
/// step is `stage_clear * stages + life_loss * losses + score * points`, each term
/// non-negative and each weight signed, so a penalty is a negative weight. A weight of 0 turns
/// its term off and needs no RAM variable.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct RewardWeights {
    /// Per stage cleared: an increase of the `stage` RAM variable.
    pub stage_clear: f64,
    /// Per life lost: `lives` dropping by exactly one, or `game_over` going from 0 to 1, while
    /// `playing` (when the game has it) was 1 (gth-play's rule, docs/human-play.md).
    pub life_loss: f64,
    /// Per point of `score` gained; a drop (a new game or a continue resetting the score)
    /// counts the new score, not a loss.
    pub score: f64,
    /// Whether a step may end while the game is adding to `score`, which then reads too low for
    /// that step: a drop is told from a new game by the next step (`gtharness.rewards.SteadyScore`).
    #[serde(default, skip_serializing_if = "std::ops::Not::not")]
    pub score_can_dip: bool,
}

impl RewardWeights {
    /// The RAM variables each term with a non-zero weight reads, by term name.
    pub fn needs(&self) -> Vec<(&'static str, &'static [&'static str])> {
        let mut needs = Vec::new();
        if self.stage_clear != 0.0 {
            needs.push(("stage_clear", &["stage"][..]));
        }
        if self.life_loss != 0.0 {
            needs.push(("life_loss", &["lives", "game_over"][..]));
        }
        if self.score != 0.0 {
            needs.push(("score", &["score"][..]));
        }
        needs
    }
}

impl GameConfig {
    /// Parses and validates a `game.toml`; `what` names it in errors.
    pub fn parse(text: &str, what: &str) -> Result<GameConfig> {
        let config: GameConfig =
            toml::from_str(text).map_err(|error| invalid(what, error.to_string()))?;
        config.validate().map_err(|reason| invalid(what, reason))?;
        Ok(config)
    }

    /// Reads, parses and validates a `game.toml`.
    pub fn load(path: &Path) -> Result<GameConfig> {
        Self::parse(&crate::read(path)?, &path.display().to_string())
    }

    /// The config as TOML; [`parse`](Self::parse) reads it back to an equal config.
    pub fn to_toml(&self) -> String {
        toml::to_string(self).expect("every field serializes to TOML")
    }

    /// The config as a recording keeps it: [`to_toml`](Self::to_toml) without the title, which
    /// says nothing about a replay. So a reader from before titles (a receiver not updated yet)
    /// still reads new recordings, and renaming a game changes none.
    pub fn recorded_toml(&self) -> String {
        GameConfig {
            title: None,
            ..self.clone()
        }
        .to_toml()
    }

    /// The name to show for the game `id`: its title, or the id without one.
    pub fn title_or<'a>(&'a self, id: &'a str) -> &'a str {
        self.title.as_deref().unwrap_or(id)
    }

    /// The `[content]` table (with its members and parents) as TOML, for a config made from
    /// this one: the benchmark's (gtharness.bench), which must name the content exactly as
    /// the game does, so that an `in_parent` clone stays one (docs/performance.md).
    pub fn content_toml(&self) -> String {
        #[derive(Serialize)]
        struct Content<'a> {
            content: &'a FileSpec,
        }
        toml::to_string(&Content {
            content: &self.content,
        })
        .expect("every field serializes to TOML")
    }

    /// The rules serde's types can't express on their own.
    fn validate(&self) -> Result<(), String> {
        if let Some(title) = &self.title
            && (title.is_empty() || title.trim() != title || title.contains(char::is_control))
        {
            return Err(format!(
                "title: {title:?} is empty, has spaces around it or a control character"
            ));
        }
        if self.core.is_empty() {
            return Err("core is empty".into());
        }
        if self.buttons.is_empty() {
            return Err("buttons is empty: map at least one button to a slot".into());
        }
        if let Some(button) = self.buttons.keys().find(|b| !b.is_action_button()) {
            return Err(format!(
                "buttons: {button:?} can't be in the action space (the d-pad is the direction; \
                 select and start belong to reset scripts)"
            ));
        }
        if let Some(pair) = self.atari_minimal_actions.windows(2).find(|w| w[0] >= w[1]) {
            return Err(format!(
                "atari_minimal_actions: {} after {} (give each action once, ascending)",
                pair[1], pair[0]
            ));
        }
        if let Some(action) =
            (self.atari_minimal_actions.iter()).find(|&&a| a >= crate::ActionSpace::ATARI_LEN)
        {
            return Err(format!(
                "atari_minimal_actions: {action} isn't an ALE action (0-17)"
            ));
        }
        match &self.reset {
            Reset::Script(steps) if steps.iter().any(|step| step.frames == 0) => {
                return Err("reset script steps need at least 1 frame".into());
            }
            Reset::Script(_) => {}
            Reset::State(state) => {
                check_file_name("reset state", &state.file)?;
                check_hex("reset state sha1", &state.sha1, 40)?;
            }
        }
        check_file_name("content file", &self.content.file)?;
        if self.content.is_disc() {
            let file = &self.content.file;
            if !file.to_ascii_lowercase().ends_with(".cue") {
                return Err(format!(
                    "content {file}: a disc (`tracks`) is loaded from its cue sheet, a .cue file"
                ));
            }
            if !self.content.parents.is_empty() || self.content.in_parent {
                return Err(format!(
                    "content {file}: a disc (`tracks`) has no parents and isn't in_parent"
                ));
            }
        }
        if self.content.in_parent {
            if self.content.parents.is_empty() {
                return Err(format!(
                    "content {}: in_parent needs `parents`, the first being the archive that \
                     holds it",
                    self.content.file
                ));
            }
            if self.content.hashes.is_some() {
                return Err(format!(
                    "content {}: in_parent is for an archive set, which gives `members`",
                    self.content.file
                ));
            }
        }
        for parent in &self.content.parents {
            check_file_name("content parent", &parent.file)?;
            if !parent.parents.is_empty() {
                return Err(format!(
                    "content parent {}: parents don't nest",
                    parent.file
                ));
            }
            if parent.in_parent {
                return Err(format!(
                    "content parent {}: only the content can be in_parent",
                    parent.file
                ));
            }
        }
        if let Some(parent) = self.content.parents.iter().find(|parent| parent.is_disc()) {
            return Err(format!(
                "content parent {}: only the content can be a disc (`tracks`)",
                parent.file
            ));
        }
        if let Some(bios) = self.bios.iter().find(|bios| bios.is_disc()) {
            return Err(format!(
                "bios {}: only the content can be a disc (`tracks`)",
                bios.file
            ));
        }
        if let Some(bios) = self.bios.iter().find(|bios| !bios.parents.is_empty()) {
            return Err(format!("bios {}: only the content has parents", bios.file));
        }
        if let Some(bios) = self.bios.iter().find(|bios| bios.in_parent) {
            return Err(format!(
                "bios {}: only the content can be in_parent",
                bios.file
            ));
        }
        if let Some(name) = self.ram.keys().find(|name| !is_identifier(name)) {
            return Err(format!(
                "RAM variable name {name:?} isn't an identifier ([A-Za-z_][A-Za-z0-9_]*)"
            ));
        }
        for (name, value) in &self.ram {
            if let RamValue::Sum(sum) = value {
                sum.check(&self.ram)
                    .map_err(|reason| format!("ram.{name}: {reason}"))?;
            }
        }
        if let Some(name) = (self.episode.terminate.variables().into_iter())
            .find(|name| !self.ram.contains_key(*name))
        {
            return Err(format!(
                "episode.terminate reads {name:?}, which isn't a RAM variable"
            ));
        }
        if self
            .episode
            .continue_script
            .iter()
            .any(|step| step.frames == 0)
        {
            return Err("episode.continue steps need at least 1 frame".into());
        }
        if let Some(weights) = &self.reward {
            for (term, weight) in [
                ("stage_clear", weights.stage_clear),
                ("life_loss", weights.life_loss),
                ("score", weights.score),
            ] {
                if !weight.is_finite() {
                    return Err(format!("reward.{term} is {weight}, not a finite number"));
                }
            }
            if weights.score_can_dip && !self.ram.contains_key("score") {
                return Err("reward.score_can_dip needs the RAM variable score".into());
            }
            for (term, names) in weights.needs() {
                if !names.iter().any(|name| self.ram.contains_key(*name)) {
                    return Err(format!(
                        "reward.{term} needs the RAM variable {} (or a weight of 0)",
                        names.join(" or ")
                    ));
                }
            }
        }
        Ok(())
    }

    /// The reset script as `(joypad mask, frames)` pairs, or `None` for a savestate reset.
    pub fn reset_inputs(&self) -> Option<Vec<(u16, u32)>> {
        match &self.reset {
            Reset::Script(steps) => Some(
                steps
                    .iter()
                    .map(|step| (step.press.iter().fold(0, |m, b| m | b.bit()), step.frames))
                    .collect(),
            ),
            Reset::State(_) => None,
        }
    }

    /// The continue script as `(joypad mask, frames)` pairs; empty when the game has none.
    pub fn continue_inputs(&self) -> Vec<(u16, u32)> {
        (self.episode.continue_script.iter())
            .map(|step| (step.press.iter().fold(0, |m, b| m | b.bit()), step.frames))
            .collect()
    }

    /// Whether the episode ends with these RAM variable values (from every variable in
    /// [`ram`](Self::ram)).
    pub fn terminated(&self, values: &BTreeMap<String, i64>) -> Result<bool> {
        self.episode
            .terminate
            .eval(values)
            .map_err(|reason| invalid("episode.terminate", reason))
    }
}

fn is_identifier(name: &str) -> bool {
    let mut chars = name.chars();
    chars
        .next()
        .is_some_and(|c| c.is_ascii_alphabetic() || c == '_')
        && chars.all(|c| c.is_ascii_alphanumeric() || c == '_')
}

#[cfg(test)]
pub(crate) mod tests {
    use super::*;
    use crate::{Encoding, Location, MemoryId};

    const SHA1: &str = "0123456789abcdef0123456789abcdef01234567";

    /// Every field, both RAM locations, and an archive BIOS.
    pub(crate) fn full() -> String {
        format!(
            r#"
title = "A Game: Part 2"
core = "gth_testcore"
settle_frames = 1
orientation = 90
crop = [0, 8, 320, 232]
sprite_hw = "testcore"
atari_minimal_actions = [0, 1, 3, 4, 11, 12]

[content]
file = "game.gthc"
size = 21
sha1 = "{SHA1}"
crc32 = "89abcdef"
parents = [{{ file = "parent.zip", members = [{{ name = "p0.bin", size = 4, sha1 = "{SHA1}", crc32 = "00000000" }}] }}]

[[bios]]
file = "fbneo/bios.zip"
members = [{{ name = "rom0.bin", size = 4, sha1 = "{SHA1}", crc32 = "00000000" }}]

[buttons]
a = "shot"
b = "bomb"
y = "aux1"
r = "shot"

[reset]
script = [{{ press = ["start"], frames = 2 }}, {{ press = [], frames = 60 }}]

[ram.score]
memory = "system_ram"
offset = 0
size = 4
encoding = "bcd"
scale = 10

[ram.lives]
address = 0x8
size = 2
encoding = "le"
swap16 = true

[episode]
terminate = "lives == 0 && score > 0"
continue = [{{ press = ["select"], frames = 8 }}, {{ press = ["start"], frames = 9 }}]

[reward]
stage_clear = 0.0
life_loss = -1.0
score = 0.01

[core_options]
gth_testcore_step = "4"
"#
        )
    }

    fn plain<'a>(config: &'a GameConfig, name: &str) -> &'a crate::RamVar {
        config.ram[name].plain().unwrap()
    }

    #[test]
    fn parses_every_field_and_round_trips() {
        let config = GameConfig::parse(&full(), "full").unwrap();
        assert_eq!(config.orientation, Orientation::Deg90);
        assert_eq!(config.settle_frames, 1);
        assert_eq!(config.crop.unwrap().height, 232);
        assert_eq!(config.content.hashes.as_ref().unwrap().size, 21);
        assert_eq!(config.bios[0].hashes, None);
        assert_eq!(config.bios[0].file, "fbneo/bios.zip");
        assert_eq!(config.content.parents[0].file, "parent.zip");
        assert_eq!(config.buttons[&RetroButton::R], Slot::Shot);
        assert_eq!(
            plain(&config, "score").location,
            Location::Memory {
                memory: MemoryId::SystemRam,
                offset: 0
            }
        );
        assert_eq!(plain(&config, "lives").location, Location::Address(8));
        assert_eq!(plain(&config, "lives").encoding, Encoding::Le);
        assert!(plain(&config, "lives").swap16 && !plain(&config, "score").swap16);
        assert_eq!(
            (plain(&config, "score").scale, plain(&config, "lives").scale),
            (10, 1)
        );
        assert_eq!(config.reset_inputs(), Some(vec![(1 << 3, 2), (0, 60)]));
        assert_eq!(config.core_options["gth_testcore_step"], "4");
        assert_eq!(config.sprite_hw, Some(SpriteHw::Testcore));
        assert_eq!(SpriteHw::Psikyo.name(), "psikyo");
        // `ALL` holds every board: the match fails to compile on a new variant, which then
        // needs a place in `ALL` (and its count here).
        let index = |hw: SpriteHw| match hw {
            SpriteHw::Psikyo => 0,
            SpriteHw::Testcore => 1,
            SpriteHw::Toaplan1 => 2,
            SpriteHw::Gp9001 => 3,
            SpriteHw::Cave68k => 4,
            SpriteHw::Pgm => 5,
            SpriteHw::Nes => 6,
            SpriteHw::Pce => 7,
            SpriteHw::Genesis => 8,
        };
        assert_eq!(SpriteHw::ALL.map(index), [0, 1, 2, 3, 4, 5, 6, 7, 8]);
        // `name` is the game.toml spelling of every board.
        for hw in SpriteHw::ALL {
            let toml = format!("sprite_hw = \"{}\"", hw.name());
            let text = full().replacen("sprite_hw = \"testcore\"", &toml, 1);
            assert_eq!(
                GameConfig::parse(&text, "full").unwrap().sprite_hw,
                Some(hw)
            );
        }
        assert_eq!(config.atari_minimal_actions, [0, 1, 3, 4, 11, 12]);
        let again = GameConfig::parse(&config.to_toml(), "round trip").unwrap();
        assert_eq!(again, config);
    }

    #[test]
    fn a_title_names_the_game_but_stays_out_of_recordings() {
        let config = GameConfig::parse(&full(), "full").unwrap();
        assert_eq!(config.title_or("id"), "A Game: Part 2");
        let recorded = GameConfig::parse(&config.recorded_toml(), "recorded").unwrap();
        assert_eq!(recorded.title, None);
        assert_eq!(recorded.title_or("id"), "id");
        let untitled = GameConfig {
            title: None,
            ..config
        };
        assert_eq!(recorded, untitled, "nothing else is left out");
        for bad in ["", " Gunhed", "Gunhed ", "Gun\\nhed"] {
            let text = full().replacen("A Game: Part 2", bad, 1);
            let error = GameConfig::parse(&text, "full").unwrap_err().to_string();
            assert!(error.contains("title"), "{bad:?}: {error}");
        }
    }

    #[test]
    fn parses_the_continue_script_and_reward_weights() {
        let config = GameConfig::parse(&full(), "full").unwrap();
        let (select, start) = (RetroButton::Select.bit(), RetroButton::Start.bit());
        assert_eq!(config.continue_inputs(), [(select, 8), (start, 9)]);
        let weights = config.reward.unwrap();
        assert_eq!((weights.stage_clear, weights.life_loss), (0.0, -1.0));
        let needs: Vec<_> = weights.needs().into_iter().map(|(term, _)| term).collect();
        assert_eq!(needs, ["life_loss", "score"], "a weight of 0 needs nothing");

        // Off, and not written out, unless the game asks for it.
        assert!(!weights.score_can_dip && !config.to_toml().contains("score_can_dip"));
        let text = full().replacen("score = 0.01", "score = 0.01\nscore_can_dip = true", 1);
        let config = GameConfig::parse(&text, "dips").unwrap();
        assert!(config.reward.unwrap().score_can_dip);
        assert!(config.to_toml().contains("score_can_dip = true"));

        // Both are optional: a game without them has no continue and no config reward.
        let start_of_reward = full().find("continue = ").unwrap();
        let end_of_reward = full().find("[core_options]").unwrap();
        let mut text = full();
        text.replace_range(start_of_reward..end_of_reward, "\n");
        let config = GameConfig::parse(&text, "bare").unwrap();
        assert!(config.continue_inputs().is_empty());
        assert_eq!(config.reward, None);
        assert!(
            !config.to_toml().contains("continue"),
            "{}",
            config.to_toml()
        );
    }

    #[test]
    fn parses_the_digits_encoding() {
        let text = full().replace("encoding = \"le\"", "encoding = \"digits\"");
        let config = GameConfig::parse(&text, "digits").unwrap();
        assert_eq!(plain(&config, "lives").encoding, Encoding::Digits);
        assert_eq!(plain(&config, "lives").decode(&[2, 1]), Ok(12));
        let again = GameConfig::parse(&config.to_toml(), "round trip").unwrap();
        assert_eq!(again, config);
    }

    /// `full()` with the `[ram]` entries of `extra` added.
    fn with_ram(extra: &str) -> Result<GameConfig> {
        GameConfig::parse(
            &full().replace("[episode]", &format!("{extra}\n[episode]")),
            "sums",
        )
    }

    #[test]
    fn a_sum_reads_plain_variables_of_its_table() {
        let config = with_ram(
            "[ram.total]\nsum = [{ var = \"lives\" }, { times = 2, when = \"score > 5\" }]",
        )
        .unwrap();
        let RamValue::Sum(total) = &config.ram["total"] else {
            panic!("not a sum");
        };
        assert_eq!(total.variables(), ["lives", "score"]);
        let again = GameConfig::parse(&config.to_toml(), "round trip").unwrap();
        assert_eq!(again, config);

        for (extra, reason) in [
            (
                "[ram.a]\nsum = [{ var = \"live\" }]",
                "ram.a: the sum reads \"live\", which isn't a RAM variable",
            ),
            (
                "[ram.a]\nsum = [{ when = \"scor > 1\" }]",
                "ram.a: the sum reads \"scor\", which isn't",
            ),
            (
                "[ram.a]\nsum = [{ var = \"b\" }]\n[ram.b]\nsum = [{}]",
                "ram.a: the sum reads \"b\", which is a sum too",
            ),
            (
                "[ram.a]\nsum = [{ when = \"b\" }]\n[ram.b]\nsum = [{}]",
                "ram.a: the sum reads \"b\", which is a sum too",
            ),
            (
                "[ram.a]\nsum = [{ var = \"a\" }]",
                "ram.a: the sum reads \"a\", which is a sum too",
            ),
        ] {
            let error = with_ram(extra).unwrap_err().to_string();
            assert!(error.contains(reason), "{extra}: {error}");
        }
    }

    #[test]
    fn rejects_a_sum_that_can_overflow() {
        // lives is 2 bytes: 65535 x 2^47 fits an i64, x 2^48 doesn't, whatever its sign.
        let lives = |times: i64| {
            with_ram(&format!(
                "[ram.a]\nsum = [{{ var = \"lives\", times = {times} }}]"
            ))
        };
        assert!(lives(1 << 47).is_ok());
        for times in [1 << 48, -(1 << 48), i64::MIN] {
            let error = lives(times).unwrap_err().to_string();
            assert!(error.contains("doesn't fit an i64"), "{times}: {error}");
        }
        // Terms add up, and a flag or a mask bounds its variable.
        let flag = |extra: &str, terms: &str| {
            with_ram(&format!(
                "[ram.f]\naddress = 0\nsize = 4\nencoding = \"le\"\n{extra}\n[ram.a]\nsum = [{terms}]"
            ))
        };
        let term = format!("{{ var = \"f\", times = {} }}", 1i64 << 62);
        assert!(flag("equals = 9", &term).is_ok());
        assert!(flag("equals = 9", &format!("{term}, {term}")).is_err());
        assert!(flag("mask = 1", &term).is_ok());
        assert!(flag("mask = 2", &term).is_err());
    }

    #[test]
    fn an_empty_reset_script_starts_at_the_load_state() {
        let text = full().replace(
            "script = [{ press = [\"start\"], frames = 2 }, { press = [], frames = 60 }]",
            "script = []",
        );
        assert_ne!(text, full());
        let config = GameConfig::parse(&text, "empty script").unwrap();
        assert_eq!(config.reset_inputs(), Some(vec![]));
        let again = GameConfig::parse(&config.to_toml(), "round trip").unwrap();
        assert_eq!(again, config);
    }

    #[test]
    fn parses_an_optional_md5() {
        let md5 = "60e0ea3cbe0913d39803477945e9e5ec";
        let text = full().replace(
            "crc32 = \"89abcdef\"\nparents",
            &format!("crc32 = \"89abcdef\"\nmd5 = \"{md5}\"\nparents"),
        );
        let config = GameConfig::parse(&text, "md5").unwrap();
        let hashes = config.content.hashes.as_ref().unwrap();
        assert_eq!(hashes.md5.as_deref(), Some(md5));
        let again = GameConfig::parse(&config.to_toml(), "round trip").unwrap();
        assert_eq!(again, config);
        let plain = GameConfig::parse(&full(), "full").unwrap();
        assert_eq!(plain.content.hashes.unwrap().md5, None);
    }

    #[test]
    fn parses_the_signed_encoding() {
        let text = full().replace("encoding = \"le\"", "encoding = \"sle\"");
        let config = GameConfig::parse(&text, "sle").unwrap();
        assert_eq!(plain(&config, "lives").encoding, Encoding::Sle);
        // lives is swap16: the bytes swap to [0xEB, 0xFF], -21 little-endian.
        assert_eq!(plain(&config, "lives").decode(&[0xFF, 0xEB]), Ok(-21));
        let again = GameConfig::parse(&config.to_toml(), "round trip").unwrap();
        assert_eq!(again, config);
    }

    #[test]
    fn evaluates_the_terminate_condition() {
        let config = GameConfig::parse(&full(), "full").unwrap();
        let values =
            |score, lives| BTreeMap::from([("score".into(), score), ("lives".into(), lives)]);
        assert!(config.terminated(&values(10, 0)).unwrap());
        assert!(!config.terminated(&values(10, 1)).unwrap());
        assert!(config.terminated(&BTreeMap::new()).is_err());
    }

    #[test]
    fn savestate_reset_round_trips() {
        let text = full().replace(
            "script = [{ press = [\"start\"], frames = 2 }, { press = [], frames = 60 }]",
            &format!("state = {{ file = \"stage1.state\", sha1 = \"{SHA1}\" }}"),
        );
        let config = GameConfig::parse(&text, "state").unwrap();
        let state = StateFile {
            file: "stage1.state".into(),
            sha1: SHA1.into(),
        };
        assert_eq!(config.reset, Reset::State(state));
        assert_eq!(config.reset_inputs(), None);
        assert_eq!(
            GameConfig::parse(&config.to_toml(), "again").unwrap(),
            config
        );
    }

    /// [`full`] with the content a clone inside its parent's archive (a merged set).
    pub(crate) fn merged() -> String {
        let text = full().replacen(
            &format!("file = \"game.gthc\"\nsize = 21\nsha1 = \"{SHA1}\"\ncrc32 = \"89abcdef\"\n"),
            &format!(
                "file = \"clone.zip\"\nin_parent = true\n\
                 members = [{{ name = \"c0.bin\", size = 4, sha1 = \"{SHA1}\", crc32 = \"00000000\" }}]\n"
            ),
            1,
        );
        assert_ne!(text, full());
        text
    }

    #[test]
    fn a_disc_is_a_cue_sheet_and_its_tracks() {
        let content = format!(
            "[content]\nfile = \"Game (USA).cue\"\ntracks = [\n\
             {{ file = \"Game (USA) (Track 1).bin\", size = 4, sha1 = \"{SHA1}\", crc32 = \"00000000\" }},\n\
             {{ file = \"Game (USA) (Track 2).bin\", size = 8, sha1 = \"{SHA1}\", crc32 = \"00000001\" }},\n]\n"
        );
        let full = full();
        let start = full.find("[content]").unwrap();
        let end = full.find("[[bios]]").unwrap();
        let text = format!("{}{content}\n{}", &full[..start], &full[end..]);
        let config = GameConfig::parse(&text, "disc").unwrap();
        assert!(config.content.is_disc());
        assert_eq!(config.content.hashes, None);
        assert_eq!(config.content.tracks[1].size, 8);
        assert_eq!(
            config.content.tracks[0].spec().hashes.unwrap().crc32,
            "00000000"
        );
        assert_eq!(
            GameConfig::parse(&config.to_toml(), "again").unwrap(),
            config
        );
        assert!(config.content_toml().contains("tracks"));

        let cases = [
            ("(USA).cue\"", "(USA).iso\"", "is loaded from its cue sheet"),
            (
                "(USA).cue\"",
                "(USA).cue\"\nsize = 1\nsha1 = \"{SHA1}\"\ncrc32 = \"00000000\"",
                "give `size`, `sha1` and `crc32`",
            ),
            (
                "(USA).cue\"",
                "(USA).cue\"\nmembers = [{ name = \"a\", size = 1, sha1 = \"{SHA1}\", crc32 = \"00000000\" }]",
                "give `size`, `sha1` and `crc32`",
            ),
            (
                "(USA).cue\"",
                "(USA).cue\"\nin_parent = true",
                "has no parents and isn't in_parent",
            ),
            ("(Track 2).bin", "(Track 1).bin", "listed twice"),
            ("(Track 2).bin", "../Track 2.bin", "plain file name"),
            (
                "crc32 = \"00000001\"",
                "crc32 = \"0000001\"",
                "lowercase hex",
            ),
            (
                "crc32 = \"00000001\"",
                "crc32 = \"00000001\", md5 = \"0\"",
                "unknown field",
            ),
        ];
        for (from, to, expected) in cases {
            let to = to.replace("{SHA1}", SHA1);
            let error = GameConfig::parse(&text.replacen(from, &to, 1), "bad")
                .unwrap_err()
                .to_string();
            assert!(error.contains(expected), "{to}: {error}");
        }
        // Only the content is a disc.
        let tracks =
            "tracks = [{ file = \"t.bin\", size = 1, sha1 = \"SHA\", crc32 = \"00000000\" }]"
                .replace("SHA", SHA1);
        let bios = format!("[[bios]]\nfile = \"bios.cue\"\n{tracks}\n\n");
        let error = GameConfig::parse(
            &full.replacen("[buttons]", &format!("{bios}[buttons]"), 1),
            "bios",
        )
        .unwrap_err()
        .to_string();
        assert!(
            error.contains("bios bios.cue: only the content can be a disc"),
            "{error}"
        );
        let parent = full.replacen(
            "{ file = \"parent.zip\", members = [",
            &format!(
                "{{ file = \"parent.cue\", {tracks} }}, {{ file = \"parent.zip\", members = ["
            ),
            1,
        );
        let error = GameConfig::parse(&parent, "parent")
            .unwrap_err()
            .to_string();
        assert!(
            error.contains("content parent parent.cue: only the content can be a disc"),
            "{error}"
        );
    }

    #[test]
    fn a_clone_can_be_in_its_parents_archive() {
        let config = GameConfig::parse(&merged(), "merged").unwrap();
        assert!(config.content.in_parent);
        assert_eq!(config.content.file, "clone.zip");
        assert!(!full().contains("in_parent"));
        assert!(
            !GameConfig::parse(&full(), "full")
                .unwrap()
                .content
                .in_parent
        );
        assert_eq!(
            GameConfig::parse(&config.to_toml(), "again").unwrap(),
            config
        );
        // The content table alone reads back as the same spec, in_parent and parents included.
        for config in [config, GameConfig::parse(&full(), "full").unwrap()] {
            #[derive(Deserialize)]
            struct Content {
                content: FileSpec,
            }
            let text = config.content_toml();
            assert!(text.starts_with("[content]\n"), "{text}");
            let again: Content = toml::from_str(&text).unwrap();
            assert_eq!(again.content, config.content);
        }
        let orphan: String = (merged().lines())
            .filter(|line| !line.starts_with("parents ="))
            .map(|line| format!("{line}\n"))
            .collect();
        let error = GameConfig::parse(&orphan, "orphan")
            .unwrap_err()
            .to_string();
        assert!(
            error.contains("clone.zip: in_parent needs `parents`"),
            "{error}"
        );
    }

    #[test]
    fn validation_errors_name_the_problem() {
        let cases = [
            ("orientation = 90", "orientation = 180", "0, 90 or 270"),
            ("settle_frames = 1\n", "", "missing field `settle_frames`"),
            (
                "crop = [0, 8, 320, 232]",
                "crop = [0, 8, 0, 232]",
                "is empty",
            ),
            (
                "crc32 = \"89abcdef\"",
                "crc32 = \"89ABCDEF\"",
                "lowercase hex",
            ),
            ("size = 21\n", "", "give `size`, `sha1` and `crc32`"),
            (
                "crc32 = \"89abcdef\"\nparents",
                "crc32 = \"89abcdef\"\nmd5 = \"60E0EA3CBE0913D39803477945E9E5EC\"\nparents",
                "isn't 32 lowercase hex digits",
            ),
            (
                "\"parent.zip\", members",
                "\"parent.zip\", md5 = \"60e0ea3cbe0913d39803477945e9e5ec\", members",
                "give `size`, `sha1` and `crc32`",
            ),
            (
                "file = \"game.gthc\"",
                "file = \"../game.gthc\"",
                "plain file name",
            ),
            (
                "file = \"game.gthc\"",
                "file = \"roms/game.gthc\"",
                "content file \"roms/game.gthc\" must be a plain file name",
            ),
            ("\"parent.zip\"", "\"C:parent.zip\"", "plain file name"),
            ("fbneo/bios.zip", "fbneo/../bios.zip", "or relative path"),
            ("fbneo/bios.zip", "/fbneo/bios.zip", "or relative path"),
            ("fbneo/bios.zip", "fbneo\\\\bios.zip", "or relative path"),
            (
                "file = \"fbneo/bios.zip\"",
                "file = \"fbneo/bios.zip\"\nparents = [{ file = \"p.zip\", size = 1, sha1 = \"0123456789abcdef0123456789abcdef01234567\", crc32 = \"00000000\" }]",
                "only the content has parents",
            ),
            (
                "crc32 = \"89abcdef\"\nparents",
                "crc32 = \"89abcdef\"\nin_parent = true\nparents",
                "in_parent is for an archive set",
            ),
            (
                "\"parent.zip\", members",
                "\"parent.zip\", in_parent = true, members",
                "content parent parent.zip: only the content can be in_parent",
            ),
            (
                "file = \"fbneo/bios.zip\"",
                "file = \"fbneo/bios.zip\"\nin_parent = true",
                "bios fbneo/bios.zip: only the content can be in_parent",
            ),
            ("a = \"shot\"", "start = \"shot\"", "select and start"),
            ("a = \"shot\"", "up = \"shot\"", "the d-pad"),
            ("a = \"shot\"", "a = \"jump\"", "unknown variant"),
            ("frames = 2", "frames = 0", "at least 1 frame"),
            (
                "encoding = \"bcd\"",
                "encoding = \"bcd\"\naddress = 4",
                "either `memory`",
            ),
            ("size = 2\n", "size = 3\n", "even size"),
            ("size = 4\n", "size = 9\n", "1 to 8 bytes"),
            ("scale = 10", "scale = 0", "at least 1"),
            ("size = 2\n", "size = 8\n", "doesn't fit an i64"),
            ("[ram.lives]", "[ram.\"lives left\"]", "isn't an identifier"),
            (
                "score > 0",
                "credits > 0",
                "\"credits\", which isn't a RAM variable",
            ),
            ("score > 0\"", "score >\"", "unexpected end"),
            (
                "core = \"gth_testcore\"",
                "core = \"gth_testcore\"\ncolour = 1",
                "unknown field",
            ),
            (
                "encoding = \"le\"",
                "encoding = \"le\"\nendian = 1",
                "unknown field",
            ),
            (
                "sprite_hw = \"testcore\"",
                "sprite_hw = \"cps2\"",
                "unknown variant `cps2`",
            ),
            ("[0, 1, 3, 4, 11, 12]", "[0, 1, 3, 3]", "3 after 3"),
            ("[0, 1, 3, 4, 11, 12]", "[0, 4, 3]", "3 after 4"),
            ("[0, 1, 3, 4, 11, 12]", "[0, 18]", "18 isn't an ALE action"),
            ("[0, 1, 3, 4, 11, 12]", "[0, 256]", "atari_minimal_actions"),
            (
                "frames = 9",
                "frames = 0",
                "episode.continue steps need at least 1",
            ),
            ("score = 0.01\n", "", "missing field `score`"),
            (
                "score = 0.01\n",
                "score = 0.01\nbombs = 1.0\n",
                "unknown field `bombs`",
            ),
            (
                "life_loss = -1.0",
                "life_loss = nan",
                "reward.life_loss is NaN",
            ),
            (
                "stage_clear = 0.0",
                "stage_clear = 1.0",
                "reward.stage_clear needs the RAM variable stage",
            ),
        ];
        for (from, to, reason) in cases {
            let text = full().replacen(from, to, 1);
            assert_ne!(text, full(), "{from:?} not found");
            let error = GameConfig::parse(&text, "case").unwrap_err().to_string();
            assert!(error.contains(reason), "{to:?}: {error}");
            assert!(error.starts_with("invalid case: "), "{error}");
        }
    }
}
