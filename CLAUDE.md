# game-transformer-harness

Headless libretro cores behind a Python gymnasium environment, with all per-frame work in Rust
(PyO3 extension `gtharness._native`, built with maturin). Read the doc for the area you touch:

- [docs/architecture.md](docs/architecture.md): crate map, data flow, one core per process,
  where hot code lives. Read before adding code anywhere.
- [docs/development.md](docs/development.md): uv, maturin and cargo commands, CI, the Mac
  checks in the pre-push hook, build directories, commit stacks and clippy gotchas.
- [docs/testing.md](docs/testing.md): where tests go, CPU tests in CI, the `snes9x` core tests,
  ROM tests that skip, GPU tests on TheaterPC, per-commit checks. Read before writing a test.
- [docs/native.md](docs/native.md): the `_native` binding conventions and type stubs. Read
  before touching `gth-py` or `_native.pyi`.
- [docs/libretro.md](docs/libretro.md): the libretro FFI subset in `gth-libretro-sys`, how to
  extend it, and what the test core does. Read before touching either crate, the host's
  callbacks or tests that load a core.
- [docs/games.md](docs/games.md): how to add a game, and the `game.toml` and `cores.lock`
  schemas (`gth-config`). Read before writing or changing a game config.
- [docs/actions.md](docs/actions.md): the action space, slot convention, and the NitroGen and
  Atari (ALE) mappings.
- [docs/recording-format.md](docs/recording-format.md): recordings (`gth-record`), replay,
  desync checks and the training-shard spec.
- [docs/training.md](docs/training.md): `gtharness.train`, sequence windows over shards with
  rewards and returns-to-go from RAM (numpy). Read before touching `python/gtharness/train/`.
- [docs/human-play.md](docs/human-play.md): `gth-play`, the human-play recorder (window,
  audio, gamepads, bindings, latency). Read before touching `crates/gth-play`.
- [docs/tv.md](docs/tv.md): `gth-tv`, the full-screen, controller-only player for a TV that may
  stand upright, in a workspace and lock of its own. Read before touching `crates/gth-tv`, or
  bumping a dependency the two locks share.
- [docs/android.md](docs/android.md): the Android play app: `crates/gth-android` (the session
  behind JNI) and `android/` (the Kotlin shell), the JNI contract, threading, what is tested
  where, and the device checklist. Read before touching either.
- [docs/upload.md](docs/upload.md): the phone-to-Mac upload protocol and `gth receive`
  (pairing, requests, statuses, refusals). Read before touching `receive/` or the app's
  `upload/` package.
- [docs/roms.md](docs/roms.md): before touching ROMs, BIOS or cores, or tests that use them.
- [docs/cores.md](docs/cores.md): the pinned core builds (`cores.lock`, `gth cores`, the cores
  workflow) and how to bump a pin.
- [docs/evaluation.md](docs/evaluation.md): evaluation protocols (`gtharness.protocol`, the
  presets in `protocols/`), every field and where each preset's values come from; the runner
  (`gth evaluate`, the `Policy` protocol) and its results format; human reference scores
  (`gth reference-scores`). Read before evaluating a policy, writing one, or changing a
  preset.
- [docs/metrics.md](docs/metrics.md): `gtharness.metrics`, aggregates over evaluation runs
  (normalised scores, IQM, optimality gap, probability of improvement, stratified-bootstrap
  intervals) and what counts as a run. Read before aggregating or comparing results.
- [docs/dump.md](docs/dump.md): `gth dump`, one frame's video memory, registers and
  screenshot as files: the formats of Genesis, Sega CD, PC Engine and Super Nintendo dumps
  (defined here, read by ppu) and their version, how to add a system, the PCE framing and the
  checks. Read before touching `python/gtharness/dump/`.
- [docs/performance.md](docs/performance.md): `gth bench` (speed, savestates, determinism on
  real cores), the measured numbers per machine and the P5 batching decision.

Rules that apply everywhere:

- Never download, commit or upload ROMs or BIOS files. Core binaries never enter git: only the
  cores workflow publishes them and `gth cores fetch` downloads them (docs/cores.md).
- Per-frame work is Rust; Python only orchestrates. `gth-py` is glue with no logic.
- Every `unsafe` block has a `// SAFETY:` comment.
- Run what CI runs before committing (docs/development.md).
