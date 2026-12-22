# Development

## Tools

- Rust: install [rustup](https://rustup.rs/). `rust-toolchain.toml` pins the compiler, and
  rustup installs it on first use.
- Python: install [uv](https://docs.astral.sh/uv/). It installs Python 3.12 (`.python-version`)
  and the dev tools (maturin, pytest, ruff) pinned in `uv.lock`.

There are no prebuilt wheels: every machine builds the extension module itself.

## Commands

```sh
uv sync                        # create .venv with Python 3.12 and the dev tools
uv sync --extra jat            # also torch and transformers, for the JAT policy
uv run maturin develop --uv    # build gtharness._native (debug) and install it into .venv
uv run pytest                  # Python tests
uv run ruff check              # lint
uv run ruff format             # format (CI runs `ruff format --check`)

cargo fmt --all                # format Rust (CI runs `cargo fmt --all --check`)
export PYO3_BUILD_EXTENSION_MODULE=1   # PowerShell: $env:PYO3_BUILD_EXTENSION_MODULE = "1"
uv run cargo clippy --workspace --all-targets -- -D warnings
uv run cargo test --workspace
cargo check -p gth-play --no-default-features   # without its desktop feature (docs/human-play.md); no PyO3, so no uv run
```

- Run clippy and tests through `uv run`, so PyO3's build script uses the venv's Python 3.12.
  A plain `cargo` takes whatever `python3` is on `PATH`, which may be older than 3.12 (the
  Mac's is 3.9) or missing, and the build fails.
- `PYO3_BUILD_EXTENSION_MODULE=1` builds `gth-py` as an extension module, as `maturin` does,
  so cargo never links libpython (which Linux runners don't have).

- uv doesn't build the package (`package = false` in `pyproject.toml`); `maturin develop` does.
  Rerun it after changing Rust code. It builds debug, so pytest timings are debug numbers:
  add `--release` when measuring speed.
- `uv sync` removes packages it didn't install, including the one `maturin develop` installed,
  so rerun `maturin develop` after it. `uv run` doesn't remove anything.
- CI passes `--locked`, so after adding or changing a Rust dependency, update `Cargo.lock`
  (any plain `cargo build`, `cargo metadata` or `cargo fetch`) and commit it with the change.
- New dependencies and version bumps take a release at least two weeks old, so a broken or
  malicious release has time to be noticed and yanked. `zstd`, which writes every recording,
  is pinned with `=` in the root `Cargo.toml`'s `[workspace.dependencies]` (where versions shared by two or more crates live) so a routine `cargo update` can't move
  it; its `zstd-safe` and `zstd-sys` stay pinned by `Cargo.lock` (`--locked`).
- `crates/gth-tv` is a workspace of its own with its own lock, CI workflow (`tv.yml`) and build
  directory (docs/tv.md, "Its own workspace"). After bumping a version in the root lock, run
  `python scripts/check-tv-lock.py`.
- `gth-py` has no Rust tests (`test = false`): it is glue, and pytest tests it through Python.
- CI (`.github/workflows/ci.yml`) runs the commands above on Linux and Windows on every pushed
  branch (a PR shows its branch's push run), and on macOS (arm64) only in a run started by hand:
  the Mac runs them itself before a push (below, "Mac checks"). CI has no ROMs, and a real core in one
  job only: `snes9x` builds that core at its pin and runs `tests/test_snes_core.py`
  (docs/testing.md, "Core tests"). `astral-sh/setup-uv` publishes no major-version tag, so the
  workflow pins an exact release and bumping it is manual. It also pins uv itself to the version
  that wrote `uv.lock`; bump both together.
- On Linux, `gth-play` (docs/human-play.md) needs the ALSA and udev headers to build:
  `sudo apt-get install libasound2-dev libudev-dev` (CI installs them). macOS and Windows
  need nothing extra.
- CI's `android` job builds and lints `gth-android` for `aarch64-linux-android` with the
  pinned NDK (`.github/actions/android-ndk`), and `android-app` builds the Kotlin app in
  `android/` with its committed Gradle wrapper (docs/android.md, "Building", which also has
  the command that checks the Android-only Rust on a Mac without an NDK, and the local
  build). Neither uploads an APK. Gradle and its plugin and library versions, and cargo-ndk
  (pinned in `android/app/build.gradle.kts`), follow the two-week rule too. Worker shells
  can't reach Gradle's or Maven's repositories, so a Gradle change is first compiled by CI.
- The `android` job also lints `gth-play` (without its desktop feature), `gth-core` and
  `gth-record` for the target, through plain `CC`, `AR` and linker variables pointing at the
  NDK's clang (no cargo-ndk), and builds the headless tools for a phone: `gth-verify`
  (docs/human-play.md, "Verifying elsewhere: gth-verify") and the test core
  `libgth_testcore.so`, uploaded as the artifact `gth-android-tools` (those two files, never
  an APK or a real core). An artifact loses file modes, so make `gth-verify` executable
  before pushing it to a phone:
  `gh run download <run id> -n gth-android-tools -D <dir> && chmod +x <dir>/gth-verify`,
  then `adb push`.
- The cores workflow (`.github/workflows/cores.yml`) builds the real cores in `cores.lock`
  when the lock or the build script changes, and publishes them from main only
  (docs/cores.md). Its harness setup (`.github/actions/harness`) repeats CI's setup-uv and uv
  versions, with third-party actions pinned by commit: bump them in both.
- The receiver-image workflow (`.github/workflows/receiver-image.yml`) builds and checks the
  receiver's container image, and publishes it from main (docs/upload.md, "In a Linux container").
  Its base image is pinned by digest in `docker/receiver/Dockerfile`: bump it by hand for
  Ubuntu's security updates.
- The release workflow (`.github/workflows/release.yml`) turns an `android-v<version>` tag
  pushed by the repo's owner into a public GitHub release: the core-bundled APK signed with
  the phone's key, every bundled core's source at its pin and this repo's, and the licence
  texts, refusing to publish if any check fails (docs/android.md, "Releases"). Branch pushes
  that touch what it reads (itself, the actions it uses, the Gradle build, the licence
  notices, `cores.lock`) run it as a dry run that uploads nothing. A core added to `cores.lock` for the phone needs a
  row in its licence table.

## Mac checks

GitHub's macOS runners often have none free, so a run can sit queued for hours. The macOS jobs
therefore run on the Mac, before a push, and on GitHub only in a run started by hand
(`gh workflow run ci.yml --ref <branch>`, or `tv.yml`):

| What | Where |
| --- | --- |
| `ci.yml`'s `check` on Linux and Windows, `snes9x`, `android`, `android-app`, `upload-join` (Linux) | GitHub, every push |
| `ci.yml`'s `check` on macOS | the Mac, before every push (part `ci`) |
| `tv.yml`'s `check` on Windows, `package`, `release` | GitHub, on pushes `paths:` matches and on `gth-tv-v*` tags |
| `tv.yml`'s `check` on macOS and `upload-join` | the Mac, before the same pushes (part `tv`) |
| `cores.yml`, `release.yml` (macOS jobs included) | GitHub, unchanged |

`scripts/check-mac.sh [<commit>]` runs both parts on a commit (default `HEAD`) with the
workflows' own commands. A command it runs that its workflow no longer has, word for word, fails
the check; a step added to those macOS jobs, or a changed `if:` or `env:`, isn't noticed: copy
it into the script by hand. It checks the commit in a detached worktree of its own with its own
build directory (`<git common dir>/gth-mac-checks/`, kept between runs, so builds are
incremental: about 4 GB), never in your checkout, so uncommitted changes don't count. A tree that
passed is recorded there and not checked again. Checks run one at a time (another waits for the
lock, unless all it has to check has passed). It refuses to build unless 3 GB stay free after the
build: 7 GB free without a build directory (a build from nothing writes about 3.9 GB), 4 GB with
one. It starts the build directory afresh once it reaches 10 GB.

The parts run as on a runner: without your `GTH_*` variables (so no `GTH_ROM_DIR` or
`GTH_CORES_DIR`), cargo target and flag variables and Python environment, and without your user
config (its `rom_dir`), so the ROM tests skip as on CI. They need rustup, and uv at the version
the workflows pin, on `PATH` or given as `GTH_UV=<path to uv>`; part `tv` runs the TV player's
GPU tests on the Mac's GPU. `scripts/check-mac.sh --part ci` (or `tv`) runs one part in the
current checkout instead (with its ignored files, such as `data/`).

The pre-push hook `.githooks/pre-push` runs it, on macOS only, for each commit a push sends that
no remote-tracking branch has yet, oldest first, against the commit's parent: part `tv` only
where `tv.yml`'s `paths:` would run it. For a pushed tag it checks the commit the tag names:
part `ci`, and part `tv` if the tag matches `tv.yml`'s `tags:` (`gth-tv-v*`; GitHub ignores
`paths:` for tags). A failure refuses the push; deleting a branch checks nothing. A commit
without the script whose `ci.yml` still runs macOS on every push predates it and is left to
GitHub; any other commit without it is refused. Enable the hook once per clone (worktrees
share it):

```sh
git config core.hooksPath .githooks
```

`git push --no-verify` skips it. A long check keeps the push's connection to GitHub idle; if a
push fails after its checks passed, push again (the checks then pass from their records), or
keep the connection alive with `ServerAliveInterval 60` for `github.com` in `~/.ssh/config`. A
`gth-tv-v*` tag's release no longer waits for the macOS upload join: push the tag from the Mac,
so the hook has checked it. `scripts/test-check-mac.sh` tests the script's driver and the hook in
scratch repositories, with a stub for the checks (`GTH_CHECK_MAC_STUB`); CI runs it on Linux.
To free the disk, remove the checkout with
`git worktree remove --force <git common dir>/gth-mac-checks/worktree`.

## Build directory

Rust builds are large, and `maturin develop` uses the same directory as cargo
(`CARGO_TARGET_DIR`, default `target/`). Give each checkout or worktree its own: cargo decides
what to rebuild for path crates by file times, so a worktree sharing a target directory with
another can get a stale build of a crate the other last built. If disk forces sharing, touch a
source file of the changed crate before trusting a rebuild. Run `cargo clean` when a task is
done if disk is short.

## Commits and stacks

Every commit passes the CI checks on its own (docs/testing.md, "Per-commit checks"). In a
stack of commits:

- A crate commit that adds a `gth_core` or `gth_record` error variant before the `gth-py`
  commit that maps it maps it to `HarnessError` (docs/native.md, "Errors"), since the mapping
  has no wildcard arm and the crate's commit must build; the `gth-py` commit then gives it its
  own exception if it needs one.
- Fixups to a list every commit touches, such as the rustfmt-wrapped `pub use` list in
  `crates/gth-config/src/lib.rs`, conflict at every later commit during
  `git rebase --autosquash`. Fold such a fixup into the last commit that touches the list, or
  resolve the conflict once and keep the result.

## Clippy

CI runs clippy with `-D warnings` on the pinned toolchain (`rust-toolchain.toml`), whose
lints may be newer than you expect. Rust 1.100's clippy flags `slice.chunks_exact(N)` with a
constant `N` (use `as_chunks`) and `x % n == 0` (use `x.is_multiple_of(n)`).
