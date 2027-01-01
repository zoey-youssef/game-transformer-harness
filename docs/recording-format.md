# Recording format

A recording is a replay (decision U4): the savestate it starts from plus the RetroPad mask of
every emulated frame, with periodic hashes to detect a replay that drifts. Frames aren't
stored; they are re-rendered by replaying, at whatever observation size, crop and rotation
the consumer wants. That makes recordings tiny and exact, and ties each one to the core
build that made it (the pinned cores in `cores.lock`): a different build may emulate
differently, and the replay then desyncs. `gth-record` (`crates/gth-record`) writes, reads
and replays them.

## Layout

A recording is a directory `<id>.gthrec/`. Code takes these names from one place,
`crates/gth-record/src/files.rs` (`RECORDING_SUFFIX`, `RECORDING_FILES`, `META_TOML`, ...),
which Python reads through `gtharness._native` (docs/native.md). The Android app keeps
hand-written copies in `upload/Protocol.kt`, tied to these by shared test vectors
(docs/upload.md, "Test vectors").

| File | Holds |
|---|---|
| `meta.toml` | What and how (below). Written last: a directory without it is an incomplete recording, which readers refuse. |
| `game.toml` | The game config the recording was made with (canonical `GameConfig::recorded_toml`: all of it but the title), so the button map, core options and RAM variables of the time stay with it when `games/` changes. |
| `start.state` | The core's savestate at the first frame, zstd. |
| `inputs.bin` | One record per emulated frame, zstd. |
| `checks.bin` | State hashes and RAM values every `checks_every` frames, zstd. |

Integers are little-endian. Every file is checked when a recording is opened: `game.toml`
and `start.state` against their SHA-1s in `meta.toml`, the frame and step counts of
`inputs.bin`, and the frames of the checks.

### Size limits

A recording can come from anyone, so `Recording::open` bounds what it decompresses and
refuses a file that expands further (`Error::Format`):

| File | Most it may decompress to |
|---|---|
| `start.state` | `[start]`'s `size`, and never more than 64 MiB. |
| `inputs.bin` | Its size for `frames` frames (8 + 3 per frame), and never more than 256 MiB. |
| `checks.bin` | Its size for the checks `frames` and `checks_every` give (12 bytes, plus 24 and 9 per RAM variable per check), and never more than 256 MiB. |

`meta.toml` may claim at most 2^24 (16,777,216) `frames`, about 77 hours at 60 fps.
An `inputs.bin` or `checks.bin` whose size would pass 256 MiB is refused without being
decompressed, and no file's zstd window may exceed 8 MiB. The
256 MiB ceiling can bind first for `checks.bin`: with a small `checks_every` and several RAM
variables, a very long recording passes it and is refused.

The recorder enforces the same limits (shared constants), so it writes nothing `open` refuses
for size. `create` refuses a start state over 64 MiB. A step (`run`, `run_sticky`) that would
take the finished recording past the frame limit or either log's 256 MiB fails with
`Error::Mismatch` before any of its frames run; the recorder is not failed, and `finish`
completes the recording as it was. It doesn't split: a caller that records longer starts
another recording. A caller that drops the recorder on the error instead leaves it
incomplete.

For scale, the largest start states measured on the pinned cores are 1,036,288 bytes
(Genesis Plus GX: Lightening Force, Thunder Force III, Truxton), 298,894 bytes on FBNeo
(Gunbird) and 248,421 bytes on its IGS PGM games (`ket`, `ddp3`, `ddpdojblk`). A core with
states over 64 MiB would need the cap raised.

### meta.toml

| Field | Meaning |
|---|---|
| `format_version` | `gth_record::FORMAT_VERSION` (2). Readers read it and older versions back to `OLDEST_FORMAT_VERSION` (1) through migrations (below, "Versioning") and refuse others, checked before the other fields. |
| `game_id` | The game's directory under `games/`. |
| `game_config_sha1` | SHA-1 of `game.toml`. |
| `recorder` | `human` (gth-play), `policy`, `scripted` (tests, random or scripted rollouts) or `converted` (from a MAME `.inp`). |
| `player` | A person's handle, the policy and checkpoint that played, or the script, its version and its seed ("Scripted captures"). |
| `license` | The license the recording is shared under. The user's own play is shareable non-commercially (D8), e.g. `CC-BY-NC-4.0`. |
| `created_unix` | Seconds since the Unix epoch when recording started. |
| `fps` | The core's frame rate (`retro_get_system_av_info`). |
| `frames`, `steps` | Emulated frames and agent steps in `inputs.bin`; at most 2^24 frames ("Size limits"). |
| `checks_every` | Frames between two checks. |
| `[core]` | `name` (game.toml's `core`), `library_name` and `library_version` (`retro_get_system_info`; a replay refuses a core that reports others), and `lock`, the core's entry from the lock the recorder passes to `start_recording` (any lock a direct caller chooses; `RetroEnv` passes the checkout's lock and `gth-play` its `--lock` only when the core file is the build it pins, by SHA-256, docs/cores.md), absent without one (kept as a plain table that replays don't read, so it survives changes to the lock's schema). |
| `[content]` | `file` and `sha1` of what identifies the content the core loaded: the content file, or for a clone `in_parent` (docs/games.md), whose path doesn't exist, the parent archive holding it. For a disc (docs/games.md, "Discs"), `file` is the cue sheet's name and there is no `sha1`: `[[content.tracks]]` holds each file the sheet names, in order, with its `file` (the sheet's name for it) and `sha1`, and `layout_sha1` is the SHA-1 of the sheet's layout: its `FILE` types and `TRACK`, `INDEX`, `PREGAP` and `POSTGAP` lines, normalised, without names or comments (docs/games.md, "Discs"); the sheet's bytes aren't hashed. A replay refuses content with another SHA-1 (for a disc: a sheet with another layout, or a track with another SHA-1, whatever its name), no content when the recording has some, and content when it has none. Absent when the core loaded none. Not checked: an `in_parent` clone's own files (the archive's SHA-1 covers them, with every other set in it), the other `parents`, and BIOS files, whose hashes are in the stored `game.toml` for the ROM audit (P2). |
| `[start]` | `sha1` and `size` of the uncompressed start state. |
| `[harness]` | The harness build, `_native.build_info()`: version, git commit and dirty flag, target, profile, rustc. |
| `[branch]` | Only in a side recording branched off another (gth-play's rewind clips, docs/human-play.md): `parent`, the parent recording's directory name (beside this one); `frame`, the parent's frames before this recording's start (its start state is the parent's state after them, on the parent's timeline when the branch was made); `cause`, `lives` (the game's `lives` variable dropped: a death) or `manual` (the rewind hotkey). |
| `[[rewind]]` | One per rewind spliced into this recording that is still on its timeline, in order: `frame`, the frames kept (the frames after them were replaced by what was played after the rewind); `cause`, as in `[branch]`; `clip`, the side recording holding the replaced frames, whose `[branch]` points back here. A later rewind to an earlier frame drops the entries past it: their clips stay, labelled with a `frame` on a timeline the parent no longer holds. Absent when nothing was rewound. |
| `[credit]` | Only in a recording that wasn't all played on the first credit (below, "Credits"): `start`, the credit at its first frame (1 for the first, 2 after one continue); `continues`, the frames recorded before each continue, ascending and below `frames`. |
| `[practice]` | Only in a try at a practice spot (below, "Practice"): `spot`, the spot's name in the player's list, never empty; `state_sha1`, the SHA-1 of the spot's savestate as the list holds it. |

The recorder, player, license and check interval are required wherever a recording is made
(`RecordingInfo`, `gtharness.record.Record`), so none of them is ever a silent default.

### inputs.bin

The magic `GTHINPUT`, then 3 bytes per frame: the port 0 RetroPad mask as a `u16` (bit n =
`RETRO_DEVICE_ID_JOYPAD_*` n, the input the core saw, d-pad and reset-script buttons
included), and a flags byte whose bit 0 marks the last frame of an agent step (the frame its
observation shows); the other bits must be 0. The last frame always ends a step.

The mask, not the action, is the canonical input: it is what the core consumed, so replay is
exact whatever action space produced it. Under sticky actions it is the effective mask, the
previous frame's when the frame stuck, so a sticky episode replays without the env's RNG. The
flags keep the agent's steps: frameskip is the distance between step ends, so frame-rate and
model-rate data both come from one recording. Unified-slot labels for training are derived from
the mask with the recording's own `game.toml` (below).

### checks.bin

The magic `GTHCHECK`, a `u32` count of RAM variables (those of `game.toml`, sums included, in
name order), then one record per check: the frame (`u64`, frames run since the start state, so the first
frame is 1), a frame hash and a RAM hash (`u64` each: the first 8 bytes of a SHA-1, of the
frame's size, pixel format and pixels, and of the core's system RAM), and per RAM variable a
byte (1 if it decoded) and its value (`i64`, 0 when it didn't). Checks follow every
`checks_every`-th frame and the last frame.

The replayer compares each check when it reaches its frame and stops at the first difference
with `DesyncError` (`gth_record::Error::Desync`) naming the frames since the previous check,
`replay desynced between frames 721 and 780`, since the first frame that differs is one of
them. With `checks_every = 1` that is the frame itself, `replay desynced at frame 777`, at a
cost of 24 bytes plus 9 per RAM variable per frame before compression. A frame's own state
can differ only in what the hashes don't cover (CPU registers, video RAM not yet shown), so the
first difference a check sees can lag its cause. The decoded variables name what differs
first (`RAM variable score is Some(12), recorded Some(13)`), then the RAM hash, then the frame
hash. The values also let tools validate RAM variables against a replay without running it.
Game RAM in a recording is for validation and rewards, never a policy's input.

## Versioning

`format_version` covers the layout and meaning of every file, and `Recording::open` refuses
versions outside `OLDEST_FORMAT_VERSION..=FORMAT_VERSION`. The stored `game.toml` is parsed with today's `gth-config`, which refuses
unknown fields, so a change to the game.toml schema that old files no longer parse under
(a renamed or removed field, a new required one) is a format change too: bump
`FORMAT_VERSION` and read old recordings through a migration. Adding an optional game.toml
field isn't one. `meta.toml`'s `[core.lock]` is stored as a plain table for the same reason.

| Version | Change | Migration |
|---|---|---|
| 1 | The first format. | |
| 2 | game.toml's required `settle_frames` (docs/games.md, "Settle frames"): the recorder and the replayer settle after loading the start state. | A version 1 `game.toml` (its SHA-1 checked as stored) is read with `settle_frames = 0`, which is how it was recorded. |

`[content]`'s `tracks` and `layout_sha1` (a disc, docs/games.md "Discs") didn't bump the
version either: a recording of a disc is the same files with the same meaning, and every
recording without a disc reads exactly as before. `sha1` became optional for it, and
`meta.toml` must give either `sha1` or both `tracks` and `layout_sha1`. A build from before it
refuses a disc's recording by the unknown `tracks` field (and its `game.toml` by
`content.tracks`) rather than misreading it.
`[branch]` and `[[rewind]]` didn't bump the version: they are optional, a recording without
them reads exactly as before, and they don't change what any other file holds (a rewound
recording is still one run from its start state, with every check in place). A build from
before them refuses a recording that has them by name (`meta.toml` refuses unknown fields)
rather than misreading it. `[credit]` and `[practice]` are optional in the same way. So are
`mask` and `sum` in game.toml's `[ram]`: a build from before them refuses a game.toml that uses
one, so it can't open a recording of such a game.

### Credits

An arcade game that gives up a credit at its game over shows a continue screen; a run that
feeds another credit there (`RetroEnv(credits=...)`, docs/games.md, "Episode") plays on. The
continue's script (the game's `[episode] continue` inputs) is recorded like any other frames,
and `[credit] continues` marks where it began: frame `n` (counted from 0) in `continues` is the
first frame of a continue's script and the first on the next credit. So frame `f` is on credit
`start + #{n in continues : n <= f}` (`Meta::credit_of_frame`), and an observation after `f`
frames shows the credit of frame `f - 1`: the continue's own last frame shows the new credit.
A rewind to frame `n` or earlier drops a continue at `n`; `finish` drops one with no frame
after it, and leaves `[credit]` out when it would say credit 1 throughout. Replays don't read
it: the inputs alone reproduce the run.

### Practice

A recording with `[practice]` starts at a hard spot a person chose to repeat, from a savestate
taken in some earlier run, not at the game's reset: it shows many deaths at one place and
says nothing about getting there. It replays and verifies like any other, so the label is
what keeps it out of sets of whole runs: `gth export-shards` refuses one unless given
`--practice` (a shard doesn't carry the label), `gth receive` files it apart from the runs
(docs/upload.md, "Files on the Mac"), and `gth reference-scores` refuses one. `state_sha1` tells
which spot it was after the list is renamed or renumbered. It usually isn't `[start]`'s `sha1`: that is the
state as the core saved it again after loading the spot and settling.

## Recording and replaying

- `gth_record::Recorder::create(dir, core, game, content, info)` (or `create_identified`, for
  a caller that keeps the content's identity between recordings) snapshots the core's state,
  reloads it (a replay starts by loading it, which clears the frame, so the recording does too;
  a core that repeats its frame until the first check would otherwise hash a different picture;
  the reload settles as the replay's does), and writes everything but `meta.toml`; it refuses a
  core loaded with other settle frames than the game's; `run(core, frames, buttons)` runs one
  agent step frame by frame, recording each; `run_sticky(core, frames, buttons, sticky_prob,
  rng)` does so with sticky actions (`Core::run_sticky`), recording each frame's effective
  mask, the one the core ran with, so the recording replays exactly with no RNG; `finish(core)`
  writes the last check and `meta.toml`. Any error in `run` is terminal: the core may have run
  a frame the recording doesn't hold, so later calls, `finish` included, fail with
  `Error::Failed` and the directory stays incomplete.
- `Recorder::rewind(RewindMeta { frame, cause, clip })` truncates the recording to its first
  `frame` frames (the end of a step) and their checks, rewrites `inputs.bin` and
  `checks.bin` from the copy it keeps in memory (3 bytes a frame), and appends the
  `[[rewind]]` entry. The caller has already put the core in the state after those frames
  (gth-play loads a ring-buffer savestate and replays the log forward), so the recording goes
  on as one run. `set_branch(BranchMeta)` labels a side recording and
  `set_practice(PracticeMeta)` a practice try; `inputs()` is the log so
  far.
- `Recorder::set_start_credit(credit)` sets `[credit] start` and `mark_continue()` marks a
  continue at the current frame (refusing a second at the same frame); `credit()` is the
  credit of the next frame. `_native.Core` has `set_start_credit` and `mark_continue` for the
  recording in progress.
- `RetroEnv(record=Record(...))` records every episode, from the end of its reset's script or
  state load (so the first observation's frames are in it) to the next reset or `close()`, as
  `<directory>/<game_id>-<UTC time>-<pid>-<n>.gthrec` (`n` numbers the process's recordings);
  `env.recordings` lists the finished ones. Starting a recording reloads the state (above), so
  the first frames match the replay rather than an unrecorded run: on a core that repeats its
  frame, the first observation is blank. It runs through `_native.Core.start_recording` and
  `finish_recording`, which record every frame `step` and `run_inputs` run. The no-op start
  (`noop_max`) is a step of its own, and under sticky actions (`sticky_prob`) a step's frames
  hold the masks they ran with, which may be the previous frame's rather than the action's. A
  failed write raises from the `step`, `reset` or `close()` that ran into it and leaves that
  recording incomplete; the next episode records again. Human play (gth-play, P6) will use the
  same `Recorder`.
- `gth_record::Recording::open(dir)` reads and checks a recording; `Replayer::load(recording,
  core_path, content, system_dir)` loads the core with the recording's core options and settle
  frames, checks the core version, the content (above) and that every RAM variable is in the
  core's memory, and loads the start state. `step()` replays one agent step, `run_to_end()` the
  rest, `run_to(frame)` up to a frame (inside a step if need be; `memory(id)` then reads the
  core there, for `gth dump`). `Replayer::load_with_options(..., options)` sets `options`
  over the recording's core options; if one differs from them, checks stop comparing frame
  hashes but still compare the RAM, so it is only for options that change what the core
  outputs (`gth dump`'s PCE framing, docs/dump.md). `run_until_terminated(game, cap)` replays frame by frame until a game config's
  `episode.terminate` first holds, `cap` frames are replayed or the recording ends, and
  returns where it stopped with that config's RAM variables there (the config may be today's
  `games/<id>/game.toml` rather than the recording's own, so its variables are checked against
  the core's memory first); `gth reference-scores` scores human credits with it
  (docs/evaluation.md, "Human reference"). `_native.Replayer` (`gtharness.record.Replayer`)
  adds an observation pipeline: its `step()` returns each step's joypad mask (its first
  frame's), frame count and last frame at any size, crop and rotation, and it has
  `run_until_terminated(config, cap)`, which with `cap` at most the frames replayed returns the
  RAM without replaying.

A recording is meant to replay on every platform, each running its own pinned build of the
core (`cores.lock` pins one per target): one made on the phone is verified on the Mac, and
the reverse. Which pairings have been tested, on which recordings, and what that does and
doesn't cover is in docs/cores.md, "Cross-platform replay".

A 60 fps minute of random actions at frameskip 4 is about 5.5 KB on the test core (1.8 KB of
inputs, 2 KB of checks, the rest `meta.toml` and `game.toml`). A real core's start state
comes on top: zstd shrinks most consoles' states to tens of kilobytes.

## Scripted captures

`gth capture DATA_DIR GAME --script attract|random-play --frames N --frameskip K --out DIR
--license L --checks-every C [--seed S]` (`gtharness.capture.capture`) records a game from its
reset with no player: an input script chooses every step's RetroPad mask up front, and
`_native.Core.run_inputs` plays them through the recorder, about a minute of game time per
call, so the frames run in Rust. The recording is an ordinary one (`recorder = "scripted"`),
`N` frames long counting the reset's first observation (`N` is a multiple of `K`, every step
`K` frames), and replays and exports like any other. Its `player` names the script, its
version and its seed (`attract-v1`, `random-play-v1 seed=7`): replay needs only
`inputs.bin`, so they say where the inputs came from: the same arguments, game.toml and
numpy with the same script version (`gtharness.capture.SCRIPT_VERSIONS`, one per script,
bumped when its inputs change) record the same inputs. Options are checked before the core
loads (`ConfigError`, exit 2; a core that fails to load exits 2 too), and
a capture that fails or is interrupted leaves its recording incomplete.

| Script | Inputs |
|---|---|
| `attract` | Nothing held, ever, from the reset: the game's attract mode and its demo play, or, where the reset starts a game (Gunbird, Strikers 1945), that game played with no input until GAME OVER and the attract mode after it. Takes no seed. |
| `random-play` | A credit cycle every 480 frames from the first step (coin, that is RetroPad select, for 8 frames, 16 frames of nothing, start for 8, 16 of nothing), which starts a game from attract mode (where the reset hasn't started one) and continues one at game over; between them, random actions from the game's action space (docs/actions.md), each held 8 to 48 frames: a uniform direction, the shot slot with probability 0.8 and the bomb slot with 0.05 (when the game maps one). Needs `--seed` (numpy's `default_rng`) and a game that maps `shot`. |

Lengths round up to whole steps. Coin and start map to no slot, so the samples they follow
are unlabelled and a shard drops them (16 frames in 480, a thirtieth of `random-play`'s, at
`--frameskip 1`); every frame's sprite list stays. Export attract captures with `--filter all`: `playing`
drops everything before the first input, which is all of an attract capture.

The Psikyo games' captures for the sprite-label experiments (two each of ten minutes, at the
board's 59.3 fps 36,000 frames) are made and exported on the Mac with:

```sh
GTH_ROM_DIR=~/roms uv run gth capture data gunbird --out runs/captures --script attract \
    --frames 36000 --frameskip 1 --license CC-BY-NC-4.0 --checks-every 60
GTH_ROM_DIR=~/roms uv run gth capture data gunbird --out runs/captures --script random-play \
    --seed 0 --frames 36000 --frameskip 1 --license CC-BY-NC-4.0 --checks-every 60
GTH_ROM_DIR=~/roms uv run gth export-shards data runs/captures/*.gthrec --out runs/shards \
    --obs-size 224 320 --crop none --orientation 0 --frameskip 1 --filter all \
    --chunk-samples 256 --sprites yes --sprite-masks yes --maxpool no --grayscale no
```

(and the same for `s1945`). Native size and every frame keep the sprite boxes in observation
pixels and every frame's picture beside its list. Recordings (their start state) and shards
(their frames) are made from the ROM, so they never enter git (`runs/` is git-ignored,
docs/roms.md).

## Compression

Every file but the TOML ones is zstd at level 9 (`zstd` crate, bundled libzstd).

| | zstd | lz4 | none |
|---|---|---|---|
| Size of a minute of random inputs at frameskip 4 (10.8 KB raw) | 2.4 KB (level 9) | 5.9 KB (level 9 or 1) | 10.8 KB; a megabyte state stays a megabyte |
| Speed | Level 9 compresses a megabyte state in tens of milliseconds, once per episode; decompression is far faster than replay | Several times faster | No cost |
| Dependency | `zstd` crate, builds libzstd from C (a C compiler, present on every CI runner) | `lz4_flex`, pure Rust | None |
| Tooling | `zstd -d` reads the files | `lz4` CLI | Any |

zstd: recordings are written once and kept forever, and the start state dominates their size,
so ratio matters more than the speed lz4 offers, which replay (emulation) never needs. Level 9
is a middle ground: higher levels gain little on these files and slow the start state at each
episode start.

## Training shards

Training reads shards rendered from recordings, not recordings. A shard is a sequence of
samples at the model's rate and size; the same format serves video labelled by an inverse
dynamics model (IDM, separate plan), so both sources train one model. `gth_record::export`
(`crates/gth-record/src/shard.rs`) writes one shard per recording by replaying it.

### Container

One shard is one `.npz` file: a zip archive whose members are stored uncompressed, so
`np.load(path)` opens it with nothing but numpy. Its members (the chunk names come from
`gth_record::chunk_name`, `sprite_chunk_name` and `sprite_mask_chunk_name`, and `meta.json`
is `gth_record::SHARD_META`; Python calls the same through `_native`):

| Member | Holds |
|---|---|
| `frames_00000.zst`, `frames_00001.zst`, ... | The frames, `chunk_samples` samples per member (the last holds the rest): one zstd frame (level 3) of the raw `uint8[n, H, W, C]` pixels (`C` is `channels`: RGB, or one gray byte), row-major. `np.load` returns a member that isn't `.npy` as bytes; `_native.decode_frames` decodes it. |
| `direction.npy`, `buttons.npy`, `ram.npy`, `episode_frame.npy`, `segment.npy`, `credit.npy`, `confidence.npy` | The per-sample arrays (below). |
| `continue_ram.npy` | `int64[continues, V]`: the RAM variables (`ram_names`) at the frame each of the recording's continues starts (its `[credit] continues`, in order; row k ends credit `start + k`), for rewards across a continue (docs/training.md). No rows when the recording has no continues or the shard is imported. |
| `frame_direction.npy`, `frame_buttons.npy`, `frame_labelled.npy` | The per-frame arrays (below). |
| `sprite_offsets.npy`, `sprites_00000.zst`, ... | Only with sprite lists: every replayed frame's hardware sprite list (below, "Sprite labels"). |
| `spritemask_00000.zst`, ... | Only with sprite masks: each sample's owner plane, chunked as the frames (below, "Sprite masks"). |
| `meta.json` | The per-shard fields (below). |

Frames are chunked rather than stored one per member, because consecutive frames of a game
are nearly identical and zstd compresses a run of them far better than each alone; the chunk
size is the trade-off between that ratio and how much a reader decodes to reach one sample.
The labels are tiny and stored as plain `.npy`, so tools read them (to count actions, sum
returns, pick episodes by score) without touching a frame.

| | npz (zip of `.npy` and zstd members) | WebDataset (tar, one member per sample and field) |
|---|---|---|
| Sequential read speed | Same: stored members are plain file reads; zstd decoding dominates either way | Same |
| Random access | The zip's central directory locates any member directly: one chunk or the labels alone | A tar has no index: reaching a member scans the headers before it, or needs a separate index |
| Streaming from disk | Needs a seekable file (the directory is at the end); fine on local disks, where shards live (Mac `runs/`, TheaterPC `D:`) | Built for it: reads front to back, also from pipes and object stores |
| Dependencies | numpy and the stdlib (`zipfile`) to read; `rawzip` (already a `gth-config` dependency, no dependencies of its own) to write | stdlib `tarfile` to read, or the `webdataset` package for its pipeline; a tar writer (`tar` crate) to write |
| Windows | Native (`zipfile`, Explorer) | Native (`tarfile`, `tar.exe`) |
| Fit with chunked frames | Any member layout | Its per-sample grouping (`<key>.<field>`) fights chunks spanning many samples |

npz: shards live on local disks next to the trainer, where random access to a chunk or to the
labels matters more than streaming, and it adds no dependency.

### Per sample (one agent step)

A sample is an observation and the action the player chose after seeing it (below, "Labels
and samples").

| Field | Type | Meaning |
|---|---|---|
| `frame` | `uint8[H, W, C]` | The observation at the model size, RGB or gray (`channels`), as `RetroEnv` with the same `maxpool` and `grayscale` observes it (in the frame chunks). |
| `direction` | `uint8` | The action after it: 0 neutral, 1-8 clockwise from up (docs/actions.md). |
| `buttons` | `uint8` | Bit i = slot i held (`shot`, `bomb`, `aux1`, `aux2`). |
| `ram` | `int64[V]` | The game's RAM variables at the observation (`ram_names` names the columns), for rewards, validation and analysis only, never a policy's input; absent for video. |
| `episode_frame` | `uint64` | Frames replayed since the recording's start state at the observation (1-based, like `checks.bin`'s frames; `RetroEnv`'s `info["episode_frame"]` also counts the reset script's frames, which come before a recording starts). The label is frame `episode_frame + 1`'s action. |
| `segment` | `uint32` | Consecutive samples share a segment; it goes up at every gap (a sample dropped as unlabelled or by the filter), so a sequence model never pairs samples across one. Starts at 0. |
| `credit` | `uint32` | The credit the observation was taken on (the recording's `[credit]`, above, "Credits"): 1 for the first and in imported shards. |
| `confidence` | `float32` | The label's confidence: 1 for `replay`. |

### Per frame

Every replayed frame's action, `frames` long (index f - 1 is frame f), for models that
work at the emulator's rate or need the presses between observations; sample i's label is
`frame_*[episode_frame[i]]`.

| Field | Type | Meaning |
|---|---|---|
| `frame_direction`, `frame_buttons` | `uint8` | The frame's action, as `direction` and `buttons`; neutral when unlabelled. |
| `frame_labelled` | `bool` | False when the frame's mask holds a button no slot maps (start, select), or the frame is a continue script's. |

### Per shard (`meta.json`)

| Field | Meaning |
|---|---|
| `shard_version` | `gth_record::SHARD_VERSION` (6). Version 5 is version 6 without `credit.npy` and `continue_ram.npy` (every sample on credit 1, no continues); version 4 is version 5 without `sprite_mask_codes` (so without sprite masks); version 3 is version 4 without `dataset` (so without imported shards); version 2 is version 3 without `maxpool`, `grayscale` and `channels` (RGB, not pooled); version 1 is version 2 without the `sprite_*` fields and members. `Shard` reads all six. |
| `source_id` | The recording's directory name, or the video's id. |
| `episode_id` | The episode's index in its source: 0 for a recording, which holds one episode. |
| `game_id`, `fps` | From the recording. |
| `frameskip` | Frames per sample, or `null` when the recorded steps it follows vary in length (`episode_frame` then gives the step ends). |
| `obs_size`, `crop`, `orientation`, `interpolation` | The observation pipeline: `[height, width]`, `[x, y, width, height]` or `null`, degrees clockwise, `area`, `bilinear` or `bicubic`. |
| `maxpool` | Whether each observation is the per-channel maximum of its step's last two frames (`RetroEnv`'s `maxpool`; at a step of one frame, the other is the previous step's last). A savestate holds no frame, so at a step of one frame the first sample pools with black where the env pooled with the reset's last frame; every later sample matches. |
| `grayscale`, `channels` | Whether observations are BT.601 gray (`RetroEnv`'s `grayscale`), and the bytes per pixel: 1 when gray, else 3. Readers size frames by `channels`; `batches` and `Windows` refuse shards of different `(height, width, channels)`. |
| `ram_names` | The names of `ram`'s columns (the recording's `game.toml` variables, in name order). |
| `label_source`, `idm_model` | `replay`, `idm` or `dataset` (imported, below, "Imported datasets"), and for `idm` the model's id (`null` otherwise). |
| `filter` | The sample filter (below). |
| `samples`, `frames` | Sample count, and frames replayed (the per-frame arrays' length). |
| `chunk_samples`, `frame_chunks` | Samples per frame chunk, and chunk count. |
| `terminated` | Whether `episode.terminate` holds at the last sample's observation: the shard ends at game over. |
| `sprite_hw` | The board whose sprite lists the shard holds (the recording's `game.toml` `sprite_hw`), or `null` without sprite lists; then the other `sprite_*` fields are `null` too. |
| `sprite_screen` | `[width, height]` of the native screen the sprite coordinates are in (the board's screen, which binding checks is the core's `base_width` and `base_height`, so a rotated core output is refused): before `crop`, `orientation` and the resize. |
| `sprite_chunk_frames`, `sprite_chunks` | Frames per sprite chunk (`gth_record::SPRITE_CHUNK_FRAMES`, 4096; the last holds the rest), and chunk count. |
| `sprite_mask_codes` | With sprite masks, what the owner planes' codes mean: `{"backdrop": 0, "first_sprite": 1, "layers": {name: code}}` (below, "Sprite masks"); `null` without. |
| `recording` | The recording's `meta.toml` as JSON (license, player, core, content, the recording harness build); `null` for `idm` and `dataset` shards. |
| `dataset` | For `dataset` shards, where in the dataset the samples come from: each importer's fields (below, "Imported datasets"); `null` otherwise. |
| `harness` | The exporting harness build (`_native.build_info()`). |

A per-slot confidence (direction and each button) may replace `confidence` if the IDM can
give one; that is a new `shard_version`.

### Sprite labels

Shards can hold each replayed frame's hardware sprite table: what the board's sprite chip
drew, one record per sprite, as a training target (for an auxiliary head that locates the
player, enemies and bullets). Like RAM, it is never a policy's input: `batches` leaves it out.

The lists come from the driver's or the console's own sprite tables, not game RAM: a game's
`sprite_hw` (docs/games.md) names the board, and `gth-sprites` decodes the board's table from
what its core gives. Each board binds its own sources: an arcade board on our FBNeo fork reads
the core's named state areas (docs/libretro.md, "Named areas"), a console board the core's
memory (`Core::memory`, the memory map). Each board has its own doc, with its games, core,
sources, which list a read gives, what the fields mean for it, and its owner plane if any:

| `sprite_hw` | Board | Decoder |
|---|---|---|
| `psikyo` | Psikyo's 68EC020 boards ([sprite-boards/psikyo.md](sprite-boards/psikyo.md)) | written |
| `testcore` | the test core's marker list ([sprite-boards/testcore.md](sprite-boards/testcore.md)) | written |
| `toaplan1` | Toaplan 1 ([sprite-boards/toaplan1.md](sprite-boards/toaplan1.md)) | stub |
| `gp9001` | Toaplan 2's GP9001 ([sprite-boards/gp9001.md](sprite-boards/gp9001.md)) | stub |
| `cave68k` | Cave's 68000 boards ([sprite-boards/cave68k.md](sprite-boards/cave68k.md)) | stub |
| `pgm` | IGS PolyGame Master ([sprite-boards/pgm.md](sprite-boards/pgm.md)) | stub |
| `nes` | NES ([sprite-boards/nes.md](sprite-boards/nes.md)) | stub |
| `pce` | PC Engine ([sprite-boards/pce.md](sprite-boards/pce.md)) | stub |
| `genesis` | Genesis ([sprite-boards/genesis.md](sprite-boards/genesis.md)) | stub |

A stub board's binding fails with "decoder not written". A decoder's change fills in its
board's doc and flips its row here.

Each board has a **read timing** (`gth_sprites::ReadTiming`, in its doc): when, between
frames, its buffer holds a frame's list.

- `BeforeFrame`: the buffer holds the list the *next* frame draws, because the driver draws
  from a list it buffered earlier (Psikyo's driver copies sprite RAM into one buffer at each
  vblank and draws the other). The list read just before frame f runs is what frame f shows.
- `AfterFrame`: the buffer holds the list the frame that just ran drew (a list the driver
  decodes while drawing; a console's sprite table is expected to be one, unless its core runs
  the vblank lines, where games update it, inside `retro_run`). The list read just after
  frame f runs is what frame f showed.

A board doc's expected timing is a hypothesis until its decoder's coverage check (below)
measures it.

The exporter calls `SpriteStream::before_frame` before each frame and `after_frame` after it,
and each reads only at the board's timing, so frame index i holds frame i + 1's own list
either way. A read after frame f is the same read as one before frame f + 1, so a board read
at the wrong timing labels every frame with its neighbour's list: a box is one frame off. It
reads around every frame, so the lists don't depend on `frameskip` or the filter:
`sprite_offsets` lines up with the per-frame arrays, and a later per-frame (or per-sample)
field, such as audio, sits beside it without touching it.

The **coverage check** (`tests/conftest.py`'s `sprite_coverage` fixture) proves a board's
decoder and timing on its ROMs: every pixel a sprite drew in a sample's frame must lie in the
visible boxes of the sample's own list. The sprite pixels come from the board's owner plane
(`from_plane`), or, for a board without one, from the frame drawn with and without sprites
(`from_pair`, such as a core option or layer toggle that hides them). It also scores the lists
one frame either way, which are what the other timing would give (shift +1: an after-frame
read of a before-frame board; -1: the converse), and the board's own timing must cover
best. A decoder's ROM test runs it on a native export (`crop=None`, `orientation=0`,
`obs_size` the board's screen); the boards' docs record the scores.

Members:

| Member | Holds |
|---|---|
| `sprite_offsets.npy` | `uint64[frames + 1]`: frame index i's records (frame i + 1, as the per-frame arrays) are records `offsets[i]` to `offsets[i + 1]` of the whole list, so frame index i's list is empty when they're equal. |
| `sprites_00000.zst`, ... | The records of `sprite_chunk_frames` frames each (chunk c: frame indices `c * sprite_chunk_frames` onwards, records from `offsets[c * sprite_chunk_frames]`), one zstd frame (level 3) each; `_native.decode_sprites` decodes one. |

A record is 18 bytes, little-endian and packed (`gth_sprites::Sprite::encode`), in the
board's list order. The layout's one source is `gth_sprites::RECORD_FIELDS` with
`RECORD_SIZE` and the flag bits (re-exported as `gth_record::SPRITE_RECORD_FIELDS`, ...);
`gtharness.shards.SPRITE_DTYPE` is built from them (`_native.SPRITE_RECORD_FIELDS`):

| Field | Type | Meaning |
|---|---|---|
| `x`, `y` | `int16` | The box's top-left corner in native screen pixels (`sprite_screen`); negative or past the screen when it hangs off an edge. |
| `width`, `height` | `uint16` | The box as drawn, after the board's zoom. |
| `code` | `uint32` | The board's tile code of the first tile. |
| `palette` | `uint16` | The board's palette number. |
| `cols`, `rows` | `uint8` | Tiles across and down. |
| `priority` | `uint8` | The board's priority level. |
| `flags` | `uint8` | Bit 0 flip x, bit 1 flip y, bit 2 visible (the box overlaps the screen; boards keep off-screen sprites in their lists), bit 3 zoomed. Visible says where the box is, not that anything shows: a box of transparent tiles, or one drawn under a higher tilemap, is still visible. |

What `code`, `palette`, `cols`, `rows` and `priority` hold, and how zoom sizes a box, is the
board's (its doc). Coordinates stay native: mapping them through the shard's crop, orientation
and resize to the observation is the consumer's (training, P10), so one shard serves any
target layout.

`--sprites yes` refuses (`ConfigError`, before anything runs) a recording whose `game.toml`
has no `sprite_hw`; a core that can't give the list (a stock core without the named-area
interface, or a game whose board areas it lacks) fails that recording's export with the
reason, leaving no shard.

#### Sprite masks

A box says where a sprite is, not what of it the player sees: a box of mostly transparent
tiles, a sprite under a later one, or one drawn under a higher tilemap shows few pixels or
none. `--sprite-masks yes` (which needs `--sprites yes`) adds each sample's **owner plane**:
per native pixel of `sprite_screen`, the code of what the sample's frame drew last there,
after priority. The board's renderer writes it beside each colour write (for Psikyo, our
FBNeo fork's `PLOTPIXEL`, docs/sprite-boards/psikyo.md), and `gth-sprites` reads it through
the named area the board's decoder names (`SpriteStream::bind_masks`, `read_mask`). Only
boards whose doc names an owner plane have one.

| Code | Pixel |
|---|---|
| `backdrop` (0) | Nothing drawn but the background colour. |
| `first_sprite + i` (1 + i) | Opaque pixel of entry `i` of the sample's sprite list: frame index `episode_frame - 1` (`Shard.sample_sprites`), the list of the frame the observation shows. |
| `layers[name]` | The board's other layers, named in its doc (Psikyo: `tilemap0` 0xFF00 and `tilemap1` 0xFF01). |

A plane holding any other code (one past the list's end) fails the export: the plane and the
list would be out of step. With `maxpool`, the plane is the step's last frame's, which the
observation pools with the frame before it.

`spritemask_00000.zst`, ... hold the planes of frame chunk c's samples (the same samples,
`chunk_samples` per member, the last the rest): one zstd frame (level 3) of
`uint16[n, height, width]`, little-endian, row-major. Planes are mostly long runs of one code,
so they compress well (about 3 KB a Gunbird sample; the costs are in docs/performance.md,
"Sprite masks cost").

`gtharness.shards` reads them: `Shard.sprite_masks(chunk)` and `Shard.sprite_mask(sample)`
decode, `Shard.sprite_mask_codes` gives the codes, and `visible_px(planes, len(list), codes)`
(`int64[..., sprites]`, pixels of each listed sprite that reach the screen), `sprite_visible`
and `layer_mask` turn planes into masks. Like the lists, masks are labels, never a policy's
input. How often a listed sprite shows no pixel is measured per board (docs/sprite-boards/psikyo.md).

### Labels and samples

Observations are taken at the recording's own step ends (`Steps::Recorded`) or every k
frames from the start state (`Steps::Every(k)`, the model's rate whatever the recording's;
`frameskip` in `meta.json`). Each observation is the frame the core showed at that point,
and its sample's label is the action held during the next frame: the first thing the player
did after seeing it. That's the same at every rate, so a label never comes from frames
after the decision: the policy learns `frame -> action` from each sample alone, with no
shifting. The last observation has no next frame and isn't a sample.

A frame's action comes from its mask with the recording's `game.toml`
(`ActionSpace::action_of`, docs/actions.md): the d-pad bits give the direction (opposites
cancel), and a slot is held when any RetroPad button mapped to it is. When `RetroEnv` records
without sticky actions, a step holds one mask for all its frames, so at the recorded rate the
label is the next step's action; with them, the label is what the core ran on the next step's
first frame, which may still be the previous action. At a coarser rate, presses that start and
end between two observations appear only in the per-frame arrays.

A sample whose next frame's mask holds a button that maps to no slot (start, select), or
whose next frame is one of a continue's script (from a `[credit] continues` mark through the
recorded game.toml's `episode.continue` frames: the harness's inputs, not the player's), has
no label and is dropped (`unlabelled`). A sample filter (`gth_record::SampleFilter`) then
chooses which labelled samples a shard keeps (`filtered` counts the rest):

- `all` keeps every one.
- `playing` keeps from the observation before the first non-neutral action (the one the first
  input answers) through game over, and drops the attract mode or idle start before and anything
  after. In a game with a `playing` variable that isn't 1 there yet (a press on the title or a
  select screen), it keeps from the first observation after where it is: until then the RAM
  isn't the game's. Gunbird's `stage` is 255 from its character select to the start of play,
  which a reward would pay as 255 stages. **A shard exported before this rule may hold
  such samples: export it again before training on it.** Its `shard_version` doesn't tell: look
  whether the harness build in its metadata has the commit 'The "playing" filter starts where
  the game does' (2026-12-31). Game over is the
  first observation where `episode.terminate` holds after it hasn't held at least once from the
  start (the observation before the first input included), so a title screen whose RAM looks
  like game over (`lives == 0` until the game sets them) doesn't end the episode at once; the
  game-over observation is kept. A `terminate` the recording continues after (a `[credit]
  continues` mark at or after the observation, or one whose script the observation is in) is a
  continue screen, not game over: the filter keeps going to the terminate no continue follows.

A filter sees each sample's action (`None` when unlabelled), whether it terminates, its
`episode_frame`, its credit, whether a continue follows and whether the game is on (`playing`),
so new ones are a small trait implementation. Every gap a drop leaves bumps `segment`. Dropped
observations are rendered but never written.

Episode returns aren't stored: the reward is a choice made at training time (docs/
architecture.md, "Observations and RAM"), so the trainer computes it from `ram`.

An export writes to `<shard>.partial` and renames it when complete, so a shard that exists
is whole; a desync or any error removes the partial file.

### Exporting and reading

`gth export-shards DATA_DIR RECORDING... --out DIR` (or `gtharness.shards.export_shards`)
writes `DIR/<recording>.npz` for each recording. Every choice that shapes the samples is a
required option: `--obs-size H W`, `--crop game|none|X Y W H`, `--orientation game|0|90|270`
(`game` takes each recording's `game.toml`), `--frameskip N|recorded`, `--filter
all|playing`, `--chunk-samples N`, `--sprites yes|no` and `--sprite-masks yes|no` (above,
"Sprite labels"),
`--maxpool yes|no` and `--grayscale yes|no` (as `RetroEnv`'s); only `--interpolation`
defaults (`area`, as `RetroEnv`). Content, BIOS files and the core are found as `RetroEnv.from_game` finds them.
A shard doesn't carry `[branch]` or `[practice]`. To keep rewind clips (deaths) out of a
training set, or to label them, pick the recordings by their `meta.toml` before exporting. A
practice try is refused (`ConfigError`) unless `--practice` (`export_shards(practice=True)`)
asks for it.
Each recording exports in its own spawned process (one core per process, one process per
recording), `--jobs` (default: the CPU count) at a time. A recording that fails, or whose
process dies, leaves no shard (the parent removes a partial one) and doesn't stop the
others; existing shards are never replaced. Options are checked before anything runs
(`ConfigError`; the command exits 2). Scripts that call
`export_shards` need the usual `if __name__ == "__main__":` guard of spawned processes.

Shards go to `D:\research\gth\shards` on TheaterPC and under the git-ignored `runs/` on
the Mac.

`gtharness.shards.Shard(path)` reads one shard: `meta`, the per-sample arrays (`direction`,
`buttons`, `ram`, `episode_frame`, `segment`, `confidence`), the per-frame arrays
(`frame_direction`, `frame_buttons`, `frame_labelled`) and `frames(chunk)`; with sprite
lists, `sprite_hw`, `sprite_screen`, `sprite_offsets`, `sprite_chunk(chunk)` (a chunk's
records) and `sprites(frame_index)` (one frame's). `batches(paths,
batch_size, rng=..., buffer_chunks=...)` yields every sample once as dicts of numpy arrays:
with a `numpy.random.Generator` it visits frame chunks in random order and shuffles within
`buffer_chunks` decoded chunks; with `rng=None` it keeps the order. Batches hold `frame`,
`direction`, `buttons`, `episode_frame`, `segment`, `confidence` and the `shard` and `sample`
indices, but not `ram`: a reward reads `Shard.ram` at those indices, and the policy never
sees RAM.

### Export throughput

Measured on the Mac (Apple M4, release build, one process) with the test core: one
18,000-step episode at frameskip 4 (72,004 frames), crop and orientation from the game,
`area`, 256 samples per chunk, timed around `export_shards` (process start included):

| Observation | Samples/s | Frames replayed/s | Bytes/sample | Decoding (`Shard.frames`) |
|---|---|---|---|---|
| 128 x 128 | 6,150 | 24,600 | 162 | 337,000 samples/s |
| 84 x 84 | 8,250 | 33,000 | 184 | 332,000 samples/s |

The test core replays at 106,000 frames/s alone, so rendering and compressing cost about
125 µs per 128 x 128 sample. A real core emulates at a few thousand frames/s or less, so an
export runs at about the core's replay speed and scales with `--jobs`. The test core's flat
frames compress far better than a game's: expect real shards to be much larger per sample.

### Imported datasets

Offline datasets published by others become shards too, so the
same `Shard`, `batches` and `Windows` read them. Their frames were rendered by the dataset's
own pipeline, not replayed, so an importer writes the arrays it decoded through
`gth_record::write_dataset` (`_native.write_dataset_shard`), which compresses the frame chunks
and writes the members and `meta.json` exactly as an export does. What differs:

- `label_source` is `dataset`, `recording` is `null`, and `dataset` holds the importer's own
  fields: the dataset, the source files and the samples' place in them.
- The observation fields (`obs_size`, `crop`, `orientation`, `interpolation`, `maxpool`,
  `grayscale`, `frameskip`, `fps`) describe the dataset's pipeline as closely as these fields
  can; each importer says where it differs from `RetroEnv`'s.
- `frames` is 0 and the per-frame arrays are empty: a dataset holds one action per step,
  not the emulator's frames. `filter` is `all`, and `confidence` is 1 (the action the agent
  chose is known exactly).
- `ram_names` are the dataset's per-sample values, not RAM variables: the step's reward and
  its terminal flag (`reward`, `terminal`), read with the `dataset_reward` reward
  (docs/training.md, "Rewards and returns-to-go"), then any the importer adds (RL
  Unplugged's `unclipped_reward`).
- One shard holds one episode, or the part of one that the imported slice covers:
  `terminated` says whether its last sample ends the episode, and `episode_id` is the
  episode's index in the source file.

`write_dataset` checks the arrays against each other and the meta (lengths, direction 0-8,
buttons below 16, segments from 0 and never going down) and refuses with `ConfigError` before
writing; like an export it writes `<shard>.partial` and renames it when complete.

#### DQN-Replay

DQN-Replay (Agarwal et al. 2020, "An Optimistic Perspective on Offline Reinforcement
Learning") is the replay buffers of DQN agents trained by Dopamine on 60 Atari games: five
runs per game of 50M transitions each, saved as numbered checkpoints of about one million
(`gsutil ls` lists them), in
`gs://atari-replay-datasets/dqn/<Game>/<run>/replay_logs` (`<Game>` is Dopamine's name, such
as `Pong` or `MsPacman`). `gtharness.importers.dqn_replay` (`gth import-dqn-replay`) writes a
contiguous slice of one checkpoint as shards. It decodes the files with gzip and numpy in
Python: they are numpy's own format, and reading them is one decompression pass per file
rather than per-frame work; the shards are written in Rust.

A checkpoint is one gzipped `.npy` per buffer element: `$store$_observation_ckpt.N.gz`
(`uint8[capacity, 84, 84]`), `$store$_action_ckpt.N.gz` (`int32`), `$store$_reward_ckpt.N.gz`
(`float32`), `$store$_terminal_ckpt.N.gz` (`uint8`) and `add_count_ckpt.N.gz` (a 0-d `int64`);
the importer reads no others. The buffer is circular: once `add_count` passes `capacity`, its
oldest transition is at `add_count % capacity`, and `--start` counts from that oldest one.
Each transition is an observation, the action the agent took after it, the reward that action
earned and whether the episode ended there, so the reward column is the sample's own reward
(`dataset_reward`). Before each episode Dopamine adds 3 zero transitions (its padding for the
4-frame stacks): the importer drops them, after checking they are zero, and refuses the slice
if one isn't.

| Shard field | From the dataset |
|---|---|
| Frames | The stored observations, one gray channel, as Dopamine's `AtariPreprocessing` made them: ALE's grayscale palette (not `RetroEnv`'s BT.601 luma of the RGB frame), the maximum of each step's last two frames, resized to 84x84 with OpenCV's `INTER_AREA`. So the meta says `grayscale`, `maxpool`, `area`, `obs_size [84, 84]`, no crop, orientation 0. |
| `direction`, `buttons` | The action is an index into the game's minimal action set (gym's `full_action_space=False`), so it maps through `--game`'s `atari_minimal_actions` and `GameConfig.from_atari` (docs/actions.md, "Atari"). |
| `ram`: `reward`, `terminal` | The stored reward, which Dopamine clipped to [-1, 1] before storing it (refused if not a whole number), and the terminal flag. An episode that hit Dopamine's step limit is terminal too. |
| `frameskip`, `fps` | 4 (each action repeats for 4 frames) and 60. Dopamine's environments repeat the previous action with probability 0.25 (sticky actions); `dataset.sticky_action_probability` says so, and the stored action is the one the agent chose. |
| `episode_frame` | 4 frames per transition since the episode's start, padding excluded. When the episode began before the buffer's oldest transition, it counts from there instead, and `dataset.episode_start_known` is false. |
| `episode_id`, `terminated` | The number of terminal transitions before the shard's first in the buffer, and whether its last one is terminal. A shard ends after each terminal transition, and at the slice's end. |
| `source_id`, `dataset` | `dqn-replay-<Game>-<run>-ckpt<N>`; `dataset` has `name`, `url`, `game`, `run`, `checkpoint`, `first` (the shard's first transition, oldest = 0), `add_count`, `capacity`, `episode_start_known`, `sticky_action_probability`, `reward_clip` and `palette` (`ale`). |

Shards are named `<source_id>_<first:07>.npz`. The importer checks everything before writing
and refuses existing shards; it holds the slice's frames in memory (7 KB per transition).
`--verify` reads the written shards back through `Windows` (one-sample windows,
`dataset_reward`) and compares the samples, frames, actions, rewards and episode frames with
the source's, and the terminated shards with the source's terminal transitions; it exits 1
when one differs.

An import is one contiguous slice, so windows run across consecutive steps. That isn't JOWA's
fine-tuning set (Cheng et al. 2025), which is 5,000 transitions sampled uniformly from the last
20% of each run (checkpoints from 40 on; `gsutil ls` gives the last number): a set like that is
many one-transition slices, not one.

The bucket needs a Google account (anonymous reads are refused): install the Google Cloud SDK
and run `gcloud auth login` first. `scripts/fetch-dqn-replay.sh <Game> <run> <checkpoint>
<dest> <budget_bytes>` prints the five files' sizes (the observations are nearly all of it, and
decompress to 7 GB) and copies them to `<dest>/<Game>/<run>/replay_logs` only when the total is
within the budget. It exits 0 when copied, 1 when the total is over the budget (nothing is
copied: get approval for a bigger budget first; C21's was 1 GB), and 2 on a usage error or
when `gsutil du` fails (not signed in, a missing file). To fetch, import and check a
5,000-transition slice of Pong's run 1, checkpoint 50:

```sh
scripts/fetch-dqn-replay.sh Pong 1 50 <downloads> 1000000000
gth import-dqn-replay <downloads>/Pong/1/replay_logs --checkpoint 50 --game atari-pong \
    --start 0 --count 5000 --out <shards> --chunk-samples 256 --verify
```

The import prints the shards, `samples`, `padding`, `terminals` and `reward_sum`, and under
`verify` each check, the windows' reward sum beside the source's and the terminated shards
beside the source's terminal transitions.

#### RL Unplugged

RL Unplugged (Gulcehre et al. 2020, "RL Unplugged: A Suite of Benchmarks for Offline
Reinforcement Learning") republishes DQN-Replay as TFRecord files, readable with a Google
account (the DQN-Replay bucket itself refuses even signed-in reads). Its
`gs://rl_unplugged/atari_episodes_ordered/<Game>/run_<N>-<NNNNN>-of-00050` files (`<Game>`
is Dopamine's name, runs 1-5, about 350-370 MB each) hold whole episodes in the order the
agent played them. File `NNNNN` is DQN-Replay checkpoint `NNNNN`, about one million steps
(checked on Pong run 1: files 0, 1 and 49 hold checkpoints 0, 1 and 49).

Format, as read from Pong run 1 (2026-11-28):

- A file is one gzip stream (TensorFlow's `GZIP` TFRecord option) of TFRecord records: a
  `u64` length, its masked CRC-32C, the data and its masked CRC-32C.
- One record is one `tf.train.Example` holding one episode. Per step, one value each:
  `observations` (bytes: one PNG, 84x84 8-bit gray, a single frame, not a stack),
  `actions` (int64: an index into the game's minimal action set, Pong's 0-5),
  `clipped_rewards` and `unclipped_rewards` (float: the reward clipped to [-1, 1], and the
  game's own), `discounts` (float: 0 on the last step of an episode that ended, else 1). Per
  episode: `checkpoint_idx` and `episode_idx` (int64: its checkpoint and its index in the
  file, from 0), `episode_return` and `clipped_episode_return` (float).
- A step is DQN-Replay's transition: the observation, the action the agent took after it,
  the reward that action earned and whether the episode ended there. There is no final
  observation after the last step.
- Episodes are cut where DQN-Replay's checkpoints are: the first episode of a checkpoint
  after 0 starts mid-game (Pong checkpoints 1 and 49: no reset frame, a partial return).
  The run's very first episode (checkpoint 0, episode 0) still starts with Dopamine's 3 zero
  padding transitions, which the other episodes don't have.
- A file's last episode can go on into the next file: Pong run 1's file 0 holds 706 episodes
  and 997,885 steps, and its last episode (60 steps) ends with discount 1. Every episode's
  `episode_return` is the sum of its `unclipped_rewards` (and `clipped_episode_return` of its
  `clipped_rewards`); Pong's rewards are -1, 0 or 1, so for it the two columns are the same.

`gth_datasets::read_rlu_slice` reads a contiguous slice of a file's steps (counted over its
records in order). It inflates the stream up to the slice's end (gzip can't seek), checks
both CRCs and the features of every record it reads, and decodes only the slice's frames:

| | Rust: hand-written TFRecord and `Example` parser, `png` crate | Python `tensorflow` (or `tensorflow-datasets`) | Python: `tfrecord` package plus Pillow |
|---|---|---|---|
| Dependencies | `png` (image-rs, with `fdeflate`); `flate2` is already one | Hundreds of MB, and tied to Python and NumPy versions | Two packages, and `protobuf` |
| Per-frame work | PNG decoding in Rust, GIL released | In TensorFlow | Pillow, called once per frame from Python |
| Code | About 300 lines: the framing, CRC-32C and the three `Example` messages, tested on synthetic files and checked on a real one | None | A little glue |

Rust: the frames are per-frame work, the formats are small and stable, and it adds one
well-used crate.

`gtharness.importers.rl_unplugged` (`gth import-rlu <file>`) writes the steps `--start` to
`--start + --count` of one file (counted over its records in order, padding included) as
shards, one per episode piece, through `read_rlu_slice` and `write_dataset_shard`. The
shards are DQN-Replay's, with these differences:

| Shard field | From the dataset |
|---|---|
| Frames | The `observations` PNGs: the same Dopamine `AtariPreprocessing` frames as DQN-Replay's (ALE's grayscale palette, not `RetroEnv`'s BT.601 luma of the RGB frame; the maximum of each step's last two frames; 84x84 with OpenCV's `INTER_AREA`; no crop, orientation 0). `obs_size` is the PNGs' size. |
| `direction`, `buttons` | `actions` through `--game`'s `atari_minimal_actions` and `GameConfig.from_atari`, as DQN-Replay's. |
| `ram`: `reward`, `terminal`, `unclipped_reward` | `clipped_rewards` (so `dataset_reward` reads what DQN-Replay's shards hold, and what the agent was trained on), the terminal flag (discount 0), and `unclipped_rewards`, the game's own score change. Both rewards must be whole numbers. |
| `frameskip`, `fps` | 4 and 60, with sticky actions (0.25), as DQN-Replay's. |
| `episode_frame` | 4 frames per step since the episode's start, padding excluded. A checkpoint's first episode after the run's first began in the file before: it counts from the record's start, and `dataset.episode_start_known` is false. |
| `episode_id`, `terminated` | The record's `episode_idx`, and whether the shard's last step has discount 0 (a file's last episode can go on into the next file). |
| `source_id`, `dataset` | `rlu-<Game>-<run>-ckpt<N>`; `dataset` has `name`, `url`, `game`, `run`, `file`, `checkpoint` (the record's `checkpoint_idx`), `record`, `episode_length` (the record's steps, padding included), `first` (the shard's first file step), `first_episode_step` (its step in the record), `episode_start_known`, `sticky_action_probability`, `reward_clip` and `palette` (`ale`). |

The importer drops the run's first episode's 3 padding steps after checking they are zero
(frame, action, rewards), and refuses the slice if one isn't. It also refuses an episode
whose first step looks like padding (an all-zero frame, NOOP, no reward) where the rule
says there is none, when the slice covers that first step (a slice starting later in the
episode isn't checked), and a record whose `checkpoint_idx` isn't the file's number. It
checks everything before writing and refuses existing shards, and `--verify` checks what
DQN-Replay's does plus the `unclipped_reward` column; the summary adds
`unclipped_reward_sum`. A gzip stream that is cut short or corrupt (an interrupted download)
is a `ConfigError` like any other file not in the format.

The checkpoint question: every record carries its `checkpoint_idx`, and file `N` holds only
checkpoint `N`, so the last 20% of a run (JOWA's fine-tuning pool, Cheng et al. 2025) is files
40-49, and a shard's `dataset.checkpoint` says where it came from. Sampling 5,000 single
steps uniformly from those files is still many one-step slices, as with DQN-Replay; each slice
inflates its file up to the slice's end.

`scripts/fetch-rlu-atari.sh <Game> <run> <dest> <budget_bytes> <file>...` prints the files'
sizes and copies them to `<dest>/<Game>/` only when the total is within the budget. It
exits 0 when copied, 1 when the total is over the budget (nothing is copied), and 2 on a
usage error or when `gsutil du` fails (not signed in, a missing file). It needs `gcloud auth
login`. To fetch, import and check a 5,000-step slice of Pong's run 1, file 0 (on 2026-11-28
a 14 s download of 350 MB and a 1.5 s import: 4,997 samples after 3 padding steps, 5 episodes
and the start of a sixth, every check matching, and the frames identical to Pillow's decoding
of the PNGs):

```sh
scripts/fetch-rlu-atari.sh Pong 1 <downloads> 1000000000 0
gth import-rlu <downloads>/Pong/run_1-00000-of-00050 --game atari-pong \
    --start 0 --count 5000 --out <shards> --chunk-samples 256 --verify
```
