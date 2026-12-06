# game-transformer-harness

Headless [libretro](https://www.libretro.com/) emulator cores behind a Python
[gymnasium](https://gymnasium.farama.org/) environment, with all per-frame work (emulation
callbacks, pixel conversion, resize, frame skip, recording) in Rust. It is built to run game
policies such as NitroGen and to record human play as exact training data.

Status: the Rust host, frame pipeline, game configs, ROM audit and recordings work behind
`gtharness.env.RetroEnv`, tested against a bundled test core and, where ROMs and the pinned
cores are present, real ones. Human play is recorded on the desktop (`gth-play`) and on an
Android phone: the app (`android/`, docs/android.md) is published as a GitHub release from an
`android-v<version>` tag by the release workflow, and uploads its recordings over the LAN to
`gth receive` on the Mac, which replays each before it counts (docs/upload.md). The Android
checks that need a phone are listed, not yet run, in docs/android.md's "Device checklist". See
[docs/architecture.md](docs/architecture.md) for what goes where.

## Build

Needs [rustup](https://rustup.rs/) and [uv](https://docs.astral.sh/uv/):

```sh
uv sync
uv run maturin develop --uv
uv run pytest
```

More in [docs/development.md](docs/development.md).

## ROMs

No ROMs, BIOS files or cores are included or downloaded: you supply your own dumps
([docs/roms.md](docs/roms.md)).

## License

MIT, see [LICENSE](LICENSE). Emulator cores loaded at runtime have their own licenses.
