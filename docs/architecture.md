# Architecture

The harness runs libretro emulator cores headless behind a Python
[gymnasium](https://gymnasium.farama.org/) environment. Everything that happens once per
emulated frame is Rust; Python runs once per agent step (the env's `step`, which makes two
native calls, and the reward function) and only orchestrates.

## Crates

| Crate | Holds | Doesn't hold |
|---|---|---|
| `gth-core` | The libretro host: load a core dynamic library, answer its callbacks, run frames (including frame skip), savestates, RAM and memory-map reads, RAM search (`ramsearch.rs`). | Python, windowing, audio output |
| `gth-frame` | Per-frame pixel ops: pixel format to RGB8, crop, tate rotation, max of two frames, BT.601 gray, resize to the model size, all into caller-provided buffers. | Anything core-specific |
| `gth-record` | The recording format (docs/recording-format.md): `Recorder` writes the start state, per-frame joypad masks and desync checks; `Recording` and `Replayer` read and re-run them; `export` renders a recording into a training shard (`shard.rs`; RGB or gray, max-pooled when asked, as `RetroEnv` observes), with its sprite lists from `gth-sprites` when asked; `write_dataset` writes a shard from an offline dataset's decoded arrays (imported datasets). | Frame storage in recordings (frames are re-rendered by replaying) |
| `gth-datasets` | Readers of offline datasets' own formats (docs/recording-format.md, "Imported datasets"): TFRecord files, gzipped or not, with their CRC-32C checks (`tfrecord`); `tf.train.Example` records, parsed without protobuf code generation (`example`); RL Unplugged's Atari episodes, a slice of a file's steps with its PNG frames decoded (`rlu`, the `png` crate). | Writing shards (that's `gth_record::write_dataset`); the importers' choices (Python's `importers/`) |
| `gth-sprites` | Sprite-list labels (docs/recording-format.md, "Sprite labels"): `SpriteStream` binds a board's decoder (`sprite_hw`, one module per board, docs/sprite-boards/) to what the core gives (named state areas, docs/libretro.md, "Named areas", or the core's memory) and reads each frame's list at the board's read timing (before or after the frame), one `Sprite` record each. | Observations: labels are training targets only |
| `gth-config` | Config types (serde + TOML): `game.toml`, `cores.lock`, the action space, RAM variables, RAM search scripts and their views and relations; finding and auditing the user's ROM and BIOS files by hash. | Emulation and frame data |
| `gth-build-info` | `build_info()`, the harness build recorded in datasets' metadata (version, git commit and dirty flag, target, profile, rustc), captured by its build script: one function behind `_native.build_info()` and `gth-play`'s recordings (docs/native.md, "Build info"). | Anything else: its build script reruns whenever a crate changes |
| `gth-py` | The PyO3 extension module `gtharness._native`: glue that converts types and errors. | Logic: it goes in the crate it belongs to |
| `gth-libretro-sys` | The FFI subset of `libretro.h` we use, hand-written (docs/libretro.md). | Logic, safe wrappers (those are `gth-core`'s) |
| `gth-play` | The human-play recorder (docs/human-play.md): a library with the headless half (session and hotkeys, bindings, stick mapping, display scaling, audio rate control, latency probe, headless smoke, verify and rerecord), the `gth-play` binary that adds the window (winit + softbuffer), audio (cpal) and gamepads (gilrs), and the headless `gth-verify` binary. The only crate with windowing, audio or controller dependencies, all behind its default `desktop` feature: without it the library and `gth-verify` build for any target (docs/human-play.md, "Feature gate"). | Anything `gth-py` or Python uses; emulation (that's `gth-core`'s) |
| `gth-tv` | The TV player (docs/tv.md): play, practice and recording with only a controller, the whole picture turned for an upright screen. Not a member of the root workspace: it has its own workspace and lock, so its GPU and text libraries stay out of every other build. | Sessions, recording, emulation (that's `gth-play`, `gth-record` and `gth-core`) |
| `gth-android` | The Android play app's native half (docs/android.md), a `cdylib` the Kotlin app in `android/` loads: `gth-play`'s session on a game thread (recording splits, pause and resume, the resume state), controllers from Android key codes and axes, the display into a window target, the audio queue, and the JNI exports matching `Native.kt`. Its Android-only code (`ndk`, `ndk-context`, `cpal`) is behind `target_os = "android"`; the rest builds and is tested on every target. | Emulation, recording or rewind logic (that's `gth-core`, `gth-record` and `gth-play`); UI (Kotlin) |
| `gth-testcore` | A tiny deterministic libretro core (a `cdylib`) that tests and CI load instead of real cores and ROMs. | Dependencies on the host crates (it may use `gth-libretro-sys`) |
| `gth-test-support` | Helpers shared by Rust tests (a dev-dependency): building and locating the test core, the serial lock, the `testcore` game, temporary directories (docs/testing.md). | Anything non-test code uses |

The Python package `gtharness` (in `python/gtharness/`) orchestrates:

| Module | Holds |
|---|---|
| `env.py` | `RetroEnv`, the gymnasium environment, and `RetroEnv.from_game` (below) |
| `rewards.py` | Reward functions on RAM variables (`score_delta`; `dataset_reward`, an imported shard's own reward column; `no_reward`, 0 for environments that score some other way), and `REQUIRED_RAM`, the variables each built-in one reads, checked when an env is made |
| `record.py` | `Record` (where and how `RetroEnv` records) and `Replayer` (docs/recording-format.md) |
| `shards.py` | Training shards (docs/recording-format.md): `export_shards` (one process per recording) and `gth export-shards`; `Shard` and `batches`, the PyTorch-free reader, whose batches hold no RAM, no sprite lists and no sprite masks |
| `ramsearch.py` | RAM search on an environment's core, `assert_ram` for game tests, and `gth ram-search` (docs/games.md, "RAM search"); a developer tool, never policy input |
| `capture.py` | `gth capture`: scripted captures, a game recorded from its reset with an input script (docs/recording-format.md, "Scripted captures") |
| `vecenv.py` | `ProcessVecEnv`, gymnasium's vector API over N environments in N spawned processes (`Isolated`), their actions, observations, rewards, episode flags and `episode_frame`, `credit` and RAM infos in one block of shared memory ("Vector env", below); `peak_rss` |
| `bench.py` | `gth bench`: speed, savestate and determinism benchmarks of real cores (docs/performance.md) |
| `costsplit.py` | `gth bench --split`: what one step costs, part by part, and whether a core keeps the same state when it skips drawing or sound (docs/performance.md, "Cost split") |
| `protocol.py` | Evaluation protocols: `load`, `EvalProtocol` and its canonical text and SHA-1 (docs/evaluation.md) |
| `evaluate.py` | `gth evaluate`: a policy played under a protocol, one process per game and seed pair, and `check_results`, the results schema (docs/evaluation.md, "Running an evaluation") |
| `reference.py` | `gth reference-scores`: human reference scores, read by replay from human recordings of one credit (docs/evaluation.md, "Human reference") |
| `importers/` | Offline datasets into shards (docs/recording-format.md, "Imported datasets"): `dqn_replay.py`, DQN-Replay checkpoint slices, and `gth import-dqn-replay`; `rl_unplugged.py`, RL Unplugged file slices (read by `gth-datasets`), and `gth import-rlu` |
| `policies/` | The `Policy` protocol and `ObsRequirements` (`__init__.py`), and the random policy (`random.py`) |
| `metrics.py` | Aggregates over evaluation runs (numpy only): normalised scores, IQM, median, mean, optimality gap, probability of improvement, stratified-bootstrap intervals, and `run_scores`, runs from a results directory (docs/metrics.md) |
| `receive/` | `gth receive`: the Mac's receiver for the Android app's uploads (docs/upload.md), one module per concern, every name re-exported from `gtharness.receive`: `protocol.py`, the protocol's names, caps, checks and wire types; `inbox.py`, `Receiver`, which stores every complete upload; `checking.py`, `Checker`, what a stored one is checked with, apart from the requests, and `gth receive check`; `published.py`, the pins and settings of main's history and the core builds fetched for a check; `replay.py`, the check's replay in its own process; `pairing.py`, the credentials and `gth receive pair`; `server.py`, the HTTPS server, its checking worker and `gth receive serve`; `offers.py`, what the phone may download, the newest app and the games' files; `releases.py`, the folder of app builds; `publishing.py`, `gth receive publish`, which checks a build and puts it there; `cli.py`, the command line; `_durable.py`, writes that survive a power cut |
| `cli.py` | The `gth` command (`gth audit`, docs/roms.md; `gth ram-search`; `gth export-shards`; `gth cores`; `gth bench`; `gth capture`; `gth evaluate`; `gth reference-scores`; `gth import-dqn-replay`; `gth import-rlu`; `gth receive`) |
| `_args.py` | The command-line options several commands share (`data_dir`, `--rom-dir`, `--core-path`, `--games-dir`), one function each, so their help and defaults read the same everywhere |
| `_hashing.py` | `file_hexdigest`, a file's digest read in blocks (content SHA-1s, checkpoint and upload SHA-256s) |
| `_isolated.py` | `run` and `Isolated`: a call in a spawned process of its own ("One core per process", below), its exception re-raised in the parent (`ChildError` with the original's type, message and traceback when it can't be, or for `SystemExit`); `ProcessDied`, `IsolatedTimeout`; `describe_error`; each child leads its own process group, killed on close |
| `errors.py` | The exceptions, re-exported from `_native` (docs/native.md, "Errors") |
| `_native.pyi` | Type stubs of the extension module (docs/native.md) |

Policy adapters beyond the random one come with the tasks that need them (NitroGen bridge
P9, training P10).

## Data flow

```mermaid
flowchart TD
    py["Python (gtharness: env, CLI)"] --> native["gtharness._native (gth-py: glue)"]
    native --> core["gth-core (host)"]
    native -.-> config
    core --- helpers["gth-frame, gth-record"]
    core --- config["gth-config (game.toml, action space, ROM lookup and audit)"]
    core --> lib["libretro core (.so / .dylib / .dll, loaded at runtime)"]
```

A recording (`gth-record`) borrows the env's core for each step while recording; a replay
owns its own core.

One agent step is two calls into `_native`: one holds the input for `frameskip` frames inside
`gth-core`, converts and resizes only the last frame with `gth-frame`, and returns it to Python
as an array; the other (`_native.Core.read_ram`) decodes the game's RAM variables for the
reward and evaluates the episode end on them, returning both.

## Frame lifecycle

The frame half of one `RetroEnv.step(action)` (`python/gtharness/env.py`) is one call into
`_native.Core.step` (`crates/gth-py/src/core.rs`), which releases the GIL and:

1. `gth_core::Core::run_sticky(frames, buttons, sticky_prob, rng)` calls `retro_run`
   `frames` times (`frameskip`, or fewer on the step that reaches the episode cap). On each
   frame, with probability `sticky_prob` the previous frame's buttons are held again instead
   of `buttons` (sticky actions, ALE's semantics; the frame before an episode's first holds
   nothing), drawing from the `gth_core::Rng` the `_native.Core` owns. At 0 it draws nothing
   and every frame holds `buttons`, as `Core::run_frames` does. This is where the frame skip
   happens: the intermediate frames never leave Rust. `frameskip` is an argument of every
   call, so `RetroEnv.frameskip` can change between steps. While recording, the recorder
   runs the frames and records each one's effective mask.
2. During each `retro_run`, the core's video callback copies its frame into the host's frame
   buffer (packed rows, in the core's pixel format), reusing the allocation. A duplicate frame
   (`NULL` data, `GET_CAN_DUPE`) keeps the previous one. Audio is counted and dropped (a
   player keeps it instead, `Core::set_audio_capture`). With max-pooling on
   (`Core::set_keep_previous_frame`), the host also keeps the frame of the run before: the
   first video call of each `retro_run` swaps the two buffers before writing, and a dupe or a
   run without a video call copies the frame (the screen shows it twice). Loads, resets and
   savestate loads black out both.
3. After the last frame, `Core::with_frame` (or `Core::with_frames`, with the previous frame)
   lends that buffer, under the host lock, to `gth_frame::Pipeline::render` (or
   `render_max`), which crops, converts to RGB8 and rotates in one pass, takes the
   per-channel maximum with the previous frame when pooling, converts to gray (integer
   BT.601 weights summing to 1, so r = g = b keeps its value) when the pipeline's `Color` is
   `Gray`, then resizes (`fast_image_resize`: area, bilinear, or bicubic as Pillow's
   `BICUBIC`) into a newly allocated observation buffer. `RetroEnv`'s required `maxpool`
   (settable) and `grayscale` choose these; at frameskip 1 the pooled frame is the
   previous step's last.
   The pipeline keeps its scratch buffers and resizer, so the resize allocates nothing. The
   area resize is the largest host-side cost of a step (about 0.35 ms per observation in a
   release build, measured during S4); profiling it is an open follow-up.
4. `gth-py` moves the buffer into a numpy array without copying (native.md, "Arrays").

Before the step, `RetroEnv` turns the action (docs/actions.md) into a RetroPad mask with one
lookup in the game's joypad table; after it, one `_native.Core.read_ram` call decodes the
game's RAM variables in Rust and evaluates the episode condition on them, and the reward
function (Python) gets the variables before and after the step. So a step is two native
calls plus the reward call.

`RetroEnv.reset(seed=...)` seeds the RNG when given a seed (without one it runs on from the
last episode), loads the game's reset savestate, or restores the state right after loading
and plays the game's reset script, after the first time from a state cached near its end as
docs/games.md ("Reset") describes (`options["state"]` replaces both; with `later_episodes =
"chain"`, an unseeded reset after the first soft-resets the core where the last episode
ended instead of restoring, then plays the script: docs/evaluation.md), runs the no-op start
(1..`noop_max` frames with no button held, drawn from the RNG; none at `noop_max = 0`), then
runs `frameskip` frames with no button held and returns the last one, through the same
`step` path. A core draws only during `retro_run` and a savestate holds no frame, so without
those frames the first observation would be black. The emulation is deterministic and all
the env's randomness comes from its seeded RNG, so a seed and the same actions replay an
episode exactly, and `info["episode_frame"]` counts these frames. The episode cap
(`max_episode_frames`) counts from the end of the script or state load, no-ops and the first
observation's frames included: the step that reaches it is shortened to end on it and
returns `truncated=True`. The host also
clears its frame after load, reset and unserialize, so an observation never shows a frame
from before them.

## Observations and RAM

The observation is the frame and nothing else. Game RAM is never part of it, so a policy
learns from pixels as a player does and transfers across games whose RAM differs. The game's
RAM variables (docs/games.md) feed only:

- the reward function, `reward(previous_ram, current_ram)` (`gtharness.rewards`): a required
  argument, so the choice of reward is always explicit (`score_delta` is the built-in);
- the episode end, the game's `episode.terminate` condition;
- `info["ram"]`, for logging and analysis. It must not be fed to a policy, and nothing in the
  harness does.

RAM search (`gtharness.ramsearch`, docs/games.md) is how a game's RAM variables are found
and checked; it is a developer tool and reads memory only for that.

`RetroEnv.from_game(game_id, data_dir, ...)` builds the environment from
`games/<game_id>/game.toml`: it finds the content by SHA-1 in the ROM directory and the rest
in `data_dir` (docs/roms.md, "Data directory").

## One core per process

A process loads at most one libretro core, and a second load is an error:

- libretro callbacks carry no user pointer, so the host has to keep the running core in a
  process-global.
- Cores keep their own global state, so two instances of a core in one process would share it.
- Parallel environments are separate processes. Python commands that load cores for a batch
  of work (bench, export-shards, evaluate, receive's verifies) run each piece through
  `gtharness._isolated` (`run`, or `Isolated` to wait on several): a fresh spawned process
  whose exception is re-raised in the parent, or `ProcessDied` if it crashed. Each child leads
  a process group of its own, so closing a call also kills the processes it started; Ctrl-C
  reaches only the parent, which kills its calls (`kill_all`, or closing them), and each child
  kills its own group when its parent dies (SIGHUP, SIGTERM, SIGKILL). A call must not read
  the terminal: outside the foreground group it would stop on SIGTTIN.

### Vector env

`gtharness.vecenv.ProcessVecEnv` runs N environments for one learner (decision P5,
docs/performance.md), each in a spawned process of its own (`Isolated`, so they die with the
parent), behind gymnasium's `VectorEnv` API: batched observations, `reset_mask`, the three
autoreset modes (a required argument), `call`/`get_attr`/`set_attr`.

```mermaid
sequenceDiagram
    participant L as Learner (parent)
    participant M as Shared memory
    participant W as Process i (RetroEnv)
    L->>M: actions[i]
    L->>W: b"s" (pipe)
    W->>M: read actions[i]
    W->>W: env.step
    W->>M: obs[i], reward, flags, episode_frame, credit, ram[i]
    W->>L: b"" or pickled extra infos (pipe)
    L->>M: read the batch (copied unless copy=False)
```

The parent creates one block (`multiprocessing.shared_memory`) laid out from the first
environment's spaces and the union of the environments' RAM variables, and unlinks it on
close; the processes attach to it by name. A step costs a one-byte command and an empty
reply per process: an info key beyond `episode_frame`, `credit` and `ram` (a wrapper's, a
final observation's) is pickled into the reply and merged with gymnasium's `_add_info`.
Anything that stops the parent mid-exchange (a process that raises or dies, a timeout, a
`KeyboardInterrupt`) closes the vector env, so a reply can't be left in a pipe to be read as
the next step's, and the exception is raised in the parent (`ProcessDied` for a crash).
While waiting, the processes (for a command) and the parent (for replies) busy-wait up to
`spin_wait` seconds, a required argument, before they sleep: on Apple silicon a process
that sleeps for a millisecond or more runs its next step about half as fast, but
busy-waiting processes that outnumber the performance cores take the CPUs the stepping
ones need, so it pays only for a vector env small enough to fit on them
(docs/performance.md, "Vector env"). Every environment needs the same `Box` observation
space and `Discrete` action space (flat actions); they may be different games, and a RAM
variable only some have is masked out (`infos["ram"]["_name"]`). RAM stays an info, for
rewards and logging, never a policy input.

Why not gymnasium's `AsyncVectorEnv`: with `shared_memory=True` it shares the observations,
but still pickles every step's rewards, flags and infos; its processes are plain
`multiprocessing` ones, which neither lead a process group (a core's helper processes
outlive a kill) nor die with the parent; and it blocks in `recv`, so every step pays the
efficiency-core wake-up above, with no way to busy-wait.

How `gth-core` keeps that safe (`crates/gth-core/src/host.rs`, `core.rs`):

- `Core::load` takes a claim (an atomic flag) before touching the global, and fails with
  `CoreLoad` if another `Core` holds it. Dropping the `Core` unloads the game, deinits,
  removes its temporary save directory and closes the library, then clears the global and
  releases the claim, so a later load starts fresh.
- The global host state (last frame, held buttons, core options, memory map, audio count and
  captured samples) sits in a `Mutex`. Each callback locks it for its own duration and never
  panics (a panic in an `extern "C"` function aborts). `Core` never holds the lock while it calls into the core,
  so callbacks can't deadlock against it.
- Every method that calls into the core takes `&mut self`, so the borrow checker enforces
  libretro's one-call-at-a-time rule. A `Core` may move between threads between calls.
- Slices of core memory (`memory`, `read_mapped`) borrow the `Core`, so no frame can run, and
  change them, while one is alive.

## Repository layout

```
crates/            Rust workspace members (gth-*); gth-tv is a workspace of its own (docs/tv.md)
python/gtharness/  Python package; maturin builds _native into it
android/           the Android app's Gradle project (Kotlin; docs/android.md)
games/             one directory per game with its game.toml (docs/games.md)
tests/             Python tests (pytest); Rust tests live in their crates
docker/receiver/   the receiver's container image and its health check (docs/upload.md)
scripts/           build-core.sh, the cores workflow's build recipe; check-glibc.sh, the Linux
                   cores' glibc floor check (docs/cores.md); ale_parity.py, the ALE
                   core against ale-py (docs/cores.md); fetch-dqn-replay.sh, a DQN-Replay
                   checkpoint within a download budget (docs/recording-format.md)
cores.lock         the pinned core builds (docs/cores.md)
docs/              focused docs, indexed from CLAUDE.md
data/              user-supplied ROMs and BIOS, git-ignored (docs/roms.md)
```

## Native code

Hot paths (callbacks, pixel conversion, resize, the frame-skip loop, recording, replay
checks, shard export and frame decoding, ROM hashing, RAM search) are Rust. The only C or C++ involved is third-party: the
cores we load and libraries bundled by crates (for example libzstd).
