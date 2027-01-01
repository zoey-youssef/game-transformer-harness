# Testing

Every change comes with tests. Most run on the CPU against `gth-testcore`, everywhere,
including CI; tests that need a user's ROM skip where there is none; GPU tests run on
TheaterPC only.

## Where tests go

| What | Where | Run by |
|---|---|---|
| A crate's logic | Unit tests in the crate (`#[cfg(test)]` modules, or `src/tests.rs`) | `cargo test` |
| A crate against a loaded core | `crates/<crate>/tests/testcore.rs`, loading `gth-testcore` through `gth_test_support::testcore_path()` | `cargo test` |
| The Android app's native half on the test core (the game thread, without JNI or a phone), and that `Native.kt` and `jni.rs` declare the same functions | `crates/gth-android/tests/testcore.rs`, `contract.rs` (docs/android.md, "Tests") | `cargo test` |
| The Android app's Kotlin that needs no phone (event and game-list parsing, the upload protocol's client side) | `android/app/src/test/` (JVM unit tests) | Gradle, in CI's `android-app` job |
| The upload client against the real receiver, end to end (docs/upload.md, "Testing the join") | `UploadJoinTest.kt` (skips unless run by the script), `tests/upload_join.py` (the receiver; not collected by pytest) | `scripts/upload-join.sh`, in CI's `upload-join` job |
| The receiver's container image: what is in it, and pairing, an upload, its replay and a restart in it (docs/upload.md, "In a Linux container") | `tests/image_files.py` (its own tests: `test_image_files.py`), `tests/container_join.py` (not collected by pytest) | the receiver-image workflow. Without Docker, `container_join.py --gth .venv/bin/gth DIR` does the same with an installed `gth`, but for the tailnet's peers, which need Linux and sudo |
| `_native` bindings (`gth-py`, which has no Rust tests) | `tests/test_native_*.py` | pytest |
| The Python package: env, recording, shards, training windows, dataset importers, CLI, captures, game configs, benchmark, vector env, evaluation protocols, policies, evaluation runner, metrics, the upload receiver | `tests/test_env.py`, `test_record.py`, `test_shards.py`, `test_windows.py`, `test_import_dqn_replay.py`, `test_import_rl_unplugged.py`, `test_cli.py`, `test_capture.py`, `test_games.py`, `test_bench.py`, `test_vecenv.py` (factories in `vecenv_support.py`, which spawned processes import), `test_protocol.py`, `test_policies.py`, `test_evaluate.py`, `test_metrics.py`, `tests/receive/` (`test_protocol.py`, `test_inbox.py`, `test_pairing.py`, `test_server.py`, `test_published.py`, `test_releases.py`, `test_offers.py`) | pytest |
| A game on its real core and the user's ROM (skips without them) | `tests/test_<game-id>.py`, e.g. `test_gunhed.py` | pytest |
| Strikers 1945's stages: the stage's script, the boss reading, the scroll and the bombs, on every frame of a whole game, in five fights with each of 8 bosses from its stage's start, through ships lost, a continue and a GAME OVER there, and in the attract demo (skips the same way; games/s1945/README.md) | `tests/test_s1945_stages.py` | pytest |
| The PC Engine games with RAM variables, and arcade and Mega Drive games mapped the same way (skips the same way): whole random games, the score's settled digits and the ships read off the picture (arcade and Mega Drive games), the background's movement against `scroll` and `boss` (the games that have both), a whole game to the ending, ships lost around the end of every stage and the game continued from there, continues in a row, the attract demo from power-on and after a game, a new game after GAME OVER and the timed modes (the games whose table entry has `new_game` and `timed`), and the search scripts, one table for all (docs/games.md, "RAM variables of a PC Engine game") | `tests/test_pce_ram.py`, `tests/pce_ram.toml` | pytest |
| A real core on content the test writes itself, no ROM (skips without `data/cores/`, as on CI; `test_sms_load.py` also skips if the core isn't the pinned build) | `tests/test_sms_load.py` (`.sms` on `genesis_plus_gx`), `tests/test_ale_core.py` | pytest |
| The Super Nintendo core on programs the tests make and ppu's free test ROM: its dumps, savestates and replays (below, "Core tests") | `tests/test_snes_core.py`, its programs in `tests/snes_images.py` | pytest; CI's `snes9x` job and the cores workflow run it on fresh builds |
| The Genesis core's savestates, on a program the test makes (below, "Core tests") | `tests/test_genesis_core.py` | pytest; the cores workflow |
| Every game's rewind rules, shown picture, answering buttons and replaying recordings on its real core and the user's ROM, against recorded numbers (local only) | the ROM sweep, `crates/gth-android/examples/rom_sweep/` (below, "ROM sweep") | `cargo run --release --example rom_sweep` |
| A real core checked against ppu's dump tools (skips without ppu's checkout in `GTH_PPU_DIR`, the ROM or the pinned core), and dumps of the user's recordings against pinned digests (skips without them in `GTH_RECORDINGS_DIR`) | `tests/test_dump.py` (docs/dump.md, "Checks") | pytest |

Shared pytest fixtures are in `tests/conftest.py`: `testcore_path` (the built test core), `rom`
and `core` (below), `testcore_data` (the files `games/testcore/game.toml` names, written to a
temporary directory; both wrap plain functions in `tests/testcore_files.py`, which scripts
outside pytest can import), `zstd_raw_frame` (bytes as a zstd frame, for rewriting a recording's
files), `rlu_file` (a synthetic RL Unplugged Atari file: TFRecord, `tf.train.Example`
episodes and gray PNGs, written in plain Python), `sprite_coverage` (the sprite boards' coverage
check, docs/recording-format.md, "Sprite labels"), and the checks the FBNeo ROM tests share: `replay_and_cold_load` (a recording replays
in a fresh process and a savestate loads alike whatever the process ran before, in the fresh
process `tests/fresh_load.py` runs too) and `play_replays` (the benchmark's determinism check
on a game). pytest imports test files with `--import-mode=importlib`, so tests can't import
each other: shared test code goes in a `conftest.py` fixture, or, for plain helpers that
tests call, a module in `tests/` itself, which is on pytest's `pythonpath`
(`testcore_files.py`; `ram_support.py`, which writes a game's work RAM through a savestate;
`record_support.py`, the settings tests record with;
`receive_support.py`, the helpers of the receiver's tests in
`tests/receive/`, whose fixtures `setup` and `server` are in `tests/receive/conftest.py`).
The test core is deterministic, so tests assert exact frames, RAM values and hashes rather than
ranges (docs/libretro.md, "Test core").

- **One core per process** (architecture.md): pytest runs in one process, so every test that
  loads a core, through `RetroEnv`, `_native.Core` or `_native.Replayer`, closes it, even when
  the test fails (a fixture or `try`/`finally`). A leaked core makes every later load fail
  with "another core is loaded". Rust test binaries are separate processes, but the tests in
  one binary run on parallel threads of one process, so each core-loading test first takes
  `gth_test_support::serial()` (`let _serial = serial();`, below) and drops its `Core` before
  releasing it. `gtharness.shards.export_shards` loads its cores
  in spawned processes, so it holds none in pytest's; its test hook
  `GTHARNESS_TEST_EXIT_IN_EXPORT` (a recording name) makes that recording's worker die, as a
  crashing core would.
- Rust tests load a copy of the test core that nothing overwrites, so test binaries can run
  in parallel processes; pytest loads cargo's own build, so don't rebuild the test core while
  pytest runs (docs/libretro.md, "Loading the test core in tests").
- `maturin develop` builds debug, so pytest timings are debug numbers. Measure speed after
  `maturin develop --release`, and don't assert timings in tests.

## Shared Rust test helpers

Rust tests share their scaffolding through `crates/gth-test-support` (a dev-dependency only),
rather than each test file keeping a copy:

| Helper | What it gives |
|---|---|
| `testcore_path()` | The built test core's library (docs/libretro.md, "Loading the test core in tests") |
| `serial()` | The process-wide lock core-loading tests hold while their core lives (one core per process) |
| `load_testcore(&game, content)` | The test core loaded as `game`, with `content` (or `None`) and the temporary directory as system directory |
| `testcore_game()`, `testcore_game_with(&[("lives", 8)])` | `games/testcore/game.toml`, optionally with one-byte `le` variables of system RAM added (name, offset) |
| `games_dir()` | The repo's `games/`, found from `CARGO_MANIFEST_DIR` at run time, never with `env!` (a stale path when worktrees share a `CARGO_TARGET_DIR`) |
| `TempDir::new("<crate>-<what>")` | A fresh directory `gth-<name>-<pid>-<n>` under the temporary directory, removed on drop; it derefs to its `Path` |

Unit tests use them too (`gth-config`'s use `TempDir`), since a dev-dependency cycle is fine
for cargo. A test that loads the core with its own options, or checks how loading fails,
calls `Core::load` with `testcore_path()` itself (as `gth-core`'s and `gth-sprites`' tests
do). Add a helper here once a second test file needs it.

## Parallel test processes

`cargo test` runs one test binary at a time, but tests often run in several processes at
once: across worktrees, or under `cargo nextest`. `gth_test_support::testcore_path()` makes
that safe (docs/libretro.md, "Loading the test core in tests"). To check a change to how
tests build or load the core, run many copies of a core-loading test binary at once:

```sh
uv run python scripts/stress-testcore.py -p gth-core --test testcore --copies 20 --rounds 3
```

It builds the binary, runs `--copies` copies together for each round, and exits 0 only when
none failed or outlived `--timeout` (seconds per round, default 300). Before the helper
locked its build and loaded a copy, about one copy in 30 failed with "CoreLoad … dlopen
failed". CI's host jobs run it on gth-android's `testcore` (20 copies, 2 rounds, about 10 s a
round on the Mac), so a change that breaks this fails CI.

## CPU tests in CI

CI (`.github/workflows/ci.yml`, docs/development.md) runs `cargo fmt --check`, clippy with
`-D warnings`, `cargo test`, `ruff check`, `ruff format --check` and pytest on Linux and Windows
for every pushed branch, and on macOS (arm64) on the Mac before each push (docs/development.md,
"Mac checks"). These jobs have no ROMs, no real cores and no GPU: a test
that needs one of those skips there (ROMs) or doesn't run there (GPU), and whatever it covers
that the test core can reproduce gets a test-core test too, so CI still checks it.

CI's `android` job runs no Android code: it cross-builds for `aarch64-linux-android`, lints
`gth-android`, `gth-play`, `gth-core` and `gth-record` for the target, checks the libraries'
and binaries' ELF headers, and uploads `gth-verify` and `libgth_testcore.so` as the
`gth-android-tools` artifact, for running on a phone over `adb` (docs/development.md).

CI's `upload-join` job (Linux) joins the two sides of the upload protocol: the app's Kotlin
client on the JVM against the real `gth receive` server on loopback, on a test-core
recording it makes itself (docs/upload.md, "Testing the join"). `tv.yml`'s job of the same name
does it with the TV player's client, on macOS: the Mac runs it before a push (docs/development.md,
"Mac checks").

## Core tests

`tests/test_snes_core.py` runs the real `snes9x` core with no user's ROM, on 65816 programs that
`tests/snes_images.py` assembles in Python, so CI can check that the core's dumps say what was drawn
and that its savestates and recordings repeat a run exactly (docs/cores.md, "Forks"). It takes the
core from `GTH_CORES_DIR`, a directory of fresh builds, or else the pinned one in `data/cores/`:

```sh
scripts/build-core.sh snes9x <repo> <commit> osx build/cores   # cores.lock's
GTH_CORES_DIR=build/cores GTH_PPU_DIR=/path/to/ppu uv run pytest tests/test_snes_core.py
```

- Without either core it skips. With `GTH_CORES_DIR` set a missing core, ppu checkout
  (`GTH_PPU_DIR`) or cc65 fails the test instead, so CI can't pass having checked nothing.
- `test_the_core_stays_inside_its_buffers` runs on macOS only: it loads the core under Apple's guard
  allocator (`libgmalloc`), where an access outside an allocation crashes every time.
- CI's `snes9x` job (Linux) builds the core at `cores.lock`'s pin, so a fork's branch is pushed
  before the harness's, and runs all of it, with ppu's test ROM from a pinned ppu commit. The
  cores workflow's `check` job runs the rest (`-k "not ppu"`) on each platform's release build.
- `tests/test_genesis_core.py` does the same for `genesis_plus_gx`'s savestates, with a 68000
  program it makes. It finds the core as above, and runs in that `check` job only.
- `RUN_DIGEST` is the hash of 2500 frames, the same on every platform. Only a change to
  `busy_image` or to what the core draws moves it. It takes about a minute in all.

## ROM tests

A test that needs a user's ROM is a pytest test taking the `rom` fixture (`cargo test` can't
skip with a reason, so ROM tests stay out of Rust). `rom(game_id)` returns the path of the
game's content, found by SHA-1 (docs/roms.md, "Finding files") in the ROM directory, which is
`GTH_ROM_DIR` or else `rom_dir` in the user config file. It skips the test with a reason when:

- no ROM directory is set (`<game>: no ROM directory ...`), as on CI;
- no file in it has the content's expected SHA-1 (`<game>: <file> isn't in <dir>`).

A skip is quiet: without `GTH_ROM_DIR` (or `rom_dir`) a ROM test run reports only passes and
`s`s, having checked nothing. Run ROM tests with `-rs` and read that nothing skipped.

A ROM directory that is set but doesn't exist is a misconfiguration, not a missing ROM: the
fixture raises `ConfigError` rather than skipping, so the mistake is seen. Never add a ROM,
BIOS file or anything derived from one to `tests/` (docs/roms.md, "Rules").

A ROM test that runs the real core also takes the `core` fixture: `core(game_id)` returns
the game's core library in the checkout's git-ignored `data/cores/` (where
`uv run gth cores fetch data` puts it, docs/cores.md), whose parent is then the data
directory for `RetroEnv.from_game`. It skips with a reason when the library is missing or
isn't the build `cores.lock` pins for this platform (including when the lock pins none yet,
between a pin change and its release), so a machine with ROMs but no fetched core
skips rather than fails, and values a test pins (scores, frames) are always checked on the
build they came from. To run one against a local build before its release, put the build in
`data/cores/` and its hash in your copy of the lock for that run only (never commit it).
`core(game_id, data_dir)` looks in another data directory. No game with BIOS files has a ROM
test yet: `RetroEnv.from_game` raises naming any missing from `data/system/`, and the first
such test adds a skip for them.
`tests/test_gunhed.py` is the example (docs/games.md, "Adding a game"):

```sh
GTH_ROM_DIR=~/roms uv run pytest tests/test_gunhed.py -rs   # -rs prints why a test skipped
```

The Atari ROM tests (`tests/test_ale.py`) take their ROMs from ale-py's bundled directory
(docs/roms.md, "Atari ROMs") as `GTH_ROM_DIR`.

## ROM sweep

`crates/gth-android/examples/rom_sweep/` runs every game in `games/` (but `testcore`, which
CI covers) on its real core and the user's ROM, and checks the rules the players rewind by
and the picture the phone shows. Run it, or have a test-runner run it, after changing a RAM
rule (`lost_a_life` and what `Session` watches, docs/human-play.md, "Rewind"), a game's
`[ram]`, `[reset]`, `[episode]`, `[buttons]`, `orientation` or `crop`, the display maths
(`gth_android::display`) or a core pin. CI can't run it: it has no ROMs.

```sh
cargo run --release -p gth-android --example rom_sweep -- --data-dir <main checkout>/data \
    --rom-dir ~/roms --rom-dir <ale-py venv>/lib/python3.*/site-packages/ale_py/roms
```

`--data-dir` is the main checkout's `data/`, which holds `cores/` (fetched, docs/cores.md)
and `system/`; a worktree has none, so give its absolute path. Give one `--rom-dir` per ROM
directory (the Atari ROMs are ale-py's, docs/roms.md, "Atari ROMs"); `--game <id>`
(repeatable) runs some games only; `--jobs N` (default 4) runs that many games at once. It
prints a table, one row per game, and a summary line: how many games ran, and why it failed
(how many failed, how many skipped and why, stale expectations). The whole sweep of
32 games took 136 s with `--jobs 1`, on the Mac while other work kept it busy.

**Exit status:** 0 only when every selected game ran and passed. 1 when a game failed, was
skipped, or has a stale expectation, or when a `--rom-dir` isn't a directory or the
`--data-dir` has no `cores/` (checked first, since either would skip every game). 2 on a bad
argument or another setup error.

Why an example and not a test: the rules and the display maths are Rust (a Python copy could
drift from them), and `cargo test` can't skip with a reason; the sweep lists its skips
instead. CI's `cargo test` and clippy build it, so it keeps compiling.

**What it does.** Each game runs in a child process of its own (one core per process): from
power-on the reset script, then seeded random input (the d-pad and the game's own buttons,
never Start or Select, each held for 4 to 20 frames) until the episode's `terminate` holds or
36000 frames have run. On every frame from power-on it applies `lost_a_life` to the
variables a `Session` watches, as the players do: it holds a `Session` (never recording)
and reads them through `Session::watch` and `Session::watches_playing` (docs/human-play.md,
"Rewind"), so it can't drift from the players. At frame 600 (or the reset's end,
if later) it shows the frame through the phone's `Display`. A game without RAM variables (a
stub) stops there.

It then goes back to the reset's end to try each input: the d-pad's four directions and the
game's own buttons, each held for 600 frames from the same savestate. An input **answers** if
the picture differs from a run that holds nothing (made twice, so a core that doesn't resume
exactly isn't taken for one that answers). Last, it makes two recordings with the players'
recorder, each with a check every 10 frames: one from power-on through the reset and 900
frames of random input, and one of 900 more that starts there, in play, as a recording does
after a resume or a rewind. Other processes replay them. They live in the temporary directory
until then.

**What fails a game:**

- a difference from its recorded numbers in `crates/gth-android/examples/rom_sweep.toml`: the
  frames deaths were counted at, the game-over frame, the first frame `playing` is 1, the
  shown size (cropped and rotated) and the aspect the phone shows it at, and whether it gets
  automatic rewind, and the inputs that answer. So a config turned back to
  `orientation = 0` fails on the shown size;
- nothing answering at the reset's end: the reset stops short of play, or the buttons are
  wrong. A stub reset (no press in it) is let off. An input missing from a finished game's
  `answers` is only worth a look: a ship may start against a wall, or have no bomb yet;
- a death counted before the reset script ends (power-on RAM, docs/human-play.md);
- `lives` falling in play (with `playing` 1 before the frame, or always for a game without
  `playing`) without a death counted;
- a game with `lives` without automatic rewind (one of its variables can't be read);
- a warning that isn't in the game's `known_warnings`, or a known warning that no longer
  happens (below).

**Skips fail the sweep too:** a game whose ROM is in no `--rom-dir`, whose core isn't in
`<data>/cores/`, or whose core isn't the build `cores.lock` pins (the recorded frames hold
for that build) is listed as `SKIPPED`. A sweep that skipped a game hasn't checked it, so run
only the games you have (`--game`) when some ROMs are missing, and say which in the report.

**Warnings** are rule gaps (`lives` falling outside play, and an episode that ends with no
death counted on its last frame) and recordings that don't replay. A game whose core can't
resume its savestates gets the second kind: pin it, and say in the game's `game.toml` that
its recordings may not replay. The row says where the replay first differed.

Each known warning is pinned by hand in the game's entry, with its exact text and why it
happens:

```toml
[[zanac.known_warnings]]
warning = "lives fell 3 -> 2 at frame 250 with `playing` 0: not counted"
reason = "A bug, not a pass: ..."
```

Truxton's is the only one pinned today, and no gap: its last death is counted at the hit, and
its episode ends later (games/truxton-md/README.md, "Credits"). When a rule fix removes one,
the sweep fails until its pin is removed too.

**Stale expectations:** an entry in `rom_sweep.toml` whose game has no
`games/<id>/game.toml` fails the sweep (`STALE`), whichever games run.

**Recording.** `--record` writes what ran as the new expectations (games that didn't run
keep theirs, stale entries are removed, `known_warnings` stay as they were). Record after a
change that should move them (a new game, a rule change, a core bump), read the diff of
`rom_sweep.toml` and say in the commit why each number moved. To see why a game fails,
`--data-dir <data> --child <id> <rom dir> <seed>` runs it alone and prints its report;
`--trace` adds every change of `lives`, `playing` and `game_over` on stderr.

## GPU tests

The harness itself emulates on the CPU and has no GPU tests yet. Work that needs a GPU
(policy inference, the NitroGen bridge, training) is tested on TheaterPC, the Windows machine
with the GPU, and those tests run there one at a time: the GPU is shared, and two runs at
once make each other's timings and memory use meaningless. The first GPU test registers a
`gpu` pytest marker in `pyproject.toml` (pytest runs with `--strict-markers`) and makes CI
deselect it.

## Per-commit checks

Every commit passes the checks CI runs, on its own, so any commit of a branch can be
bisected or merged. CI checks only a branch's head, so before pushing a branch with several
commits, run the CI commands (docs/development.md, "Commands") on each one, for example with
`git rebase --exec '<script running them>' origin/main`. On the Mac, the pre-push hook already
runs the macOS checks on each commit it sends (docs/development.md, "Mac checks").

Judge a run by its exit code, not by its filtered output: `cargo test | grep "test result"`
exits 0 whatever the tests did. Run a check unpiped (or with `set -o pipefail`) when its
status matters. A panic inside a core's callback (the test core's, or a host callback the test
core calls) can't unwind across the C boundary, so it aborts the whole test binary: no `test
result` line for it and none of its later tests run. When reading `cargo test`'s output, look
for `FAILED` and `panicked` as well as the summary lines. Treat any warning as a failure, but
only clippy (`-D warnings`) and ruff enforce that: nothing makes pytest fail on a warning yet,
so read pytest's output too.

## Known gaps

- `Core::reset`'s fallback to `retro_reset` (docs/libretro.md, "Host") has no test: it needs
  a test core option that makes the core refuse a savestate at load time.
