# Cores

The harness runs libretro cores built from pinned commits: upstream's, or for a core the
harness needs changes in, a commit on a branch of our fork of it (Forks, below).
`cores.lock` (repo root, schema in docs/games.md) pins the Linux build environment and each core's repository, commit, the
`library_version` the build reports and the SHA-256 of each platform's build. The cores
workflow builds them; `gth cores fetch` puts this platform's builds in a data directory and
checks them.

## Pins

Each pin is the newest commit on the upstream default branch's first-parent history that was
at least two weeks old when pinned: recent fixes, but past the window in which upstream
usually reverts or fixes up a change. First-parent, because a merge of upstream emulator
history brings in commits whose tree isn't the libretro port (FBNeo's `301a167` has no
`src/burner/libretro`).

| Core | Games | Repository | Commit | Date | Subject |
|---|---|---|---|---|---|
| `mednafen_pce_fast` | Gunhed | zoey-youssef/beetle-pce-fast-libretro (`gth`) | `58047cfc79f65699b36f7a9042ecf982301c01a0` | 2026-12-13 | libretro: log what each line of a frame was drawn with |
| `fceumm` | Zanac | libretro/libretro-fceumm | `e0f3086a8104f8fbbe49a2615b10401504a9533f` | 2026-11-02 | libretro: send path checks through the frontend VFS (#660) |
| `genesis_plus_gx` | Lightening Force | zoey-youssef/Genesis-Plus-GX (`gth`) | `9607ddf1d3802e26d036a5591607016d33cadf19` | 2026-12-15 | state: save the 68000's bus refresh counter, and keep the CD unit bit on a load |
| `ale` | Atari 2600 games ALE supports | zoey-youssef/Arcade-Learning-Environment (`ale-core`) | `ef6d7ffe2159cd2e3a7d28891961ec17a12730d4` | 2026-11-27 | Build and test the libretro core in CI on Linux, macOS and Windows |
| `fbneo` | Battle Garegga, Batsugun (and its Special Version), Ketsui, DoDonPachi III / Dai-Ou-Jou Black Label, Gunbird, Strikers 1945 | zoey-youssef/FBNeo (`gth`) | `ec9561726e924186be4c9fed5c8209f5ddb598bb` | 2026-12-21 | wait loops: Strikers 1945's main loop and its sound program's idle loop |
| `snes9x` | Super Nintendo games (Donkey Kong Country, F-Zero, Super Aleste) | zoey-youssef/snes9x (`gth`) | `f0e2f0dff67e31df71b06492959bf2d935796b01` | 2026-12-15 | tile: mirror Mode 7's whole line, not each run of columns |

FBNeo's pin is the head of branch `gth` of our fork: libretro/FBNeo's
`a836e52198aa5ce1f54be7b050e44872a1223797` (2026-11-10, "(libretro) update files", picked by
the rule above) and thirty commits. Twenty add state its savestates left out (Forks, below,
and docs/performance.md, "FBNeo and savestates"): for Battle Garegga `burn_ym2151`
(`ddb1e8c`), `toaplan` (`904777f`) and `msm6295` (`9fbf243`), for the Psikyo games `psikyo`
(`b061823`), `burn_ym2610` (`ad94ca3`), `burn_ymf278b` (`e85680d`) and `fm.c` (`f824e12`,
`e803e5d`), and for the IGS PGM games `pgm` (`9f55031`). The other eleven fix the same kind of
gap in code none of our FBNeo games runs (found by reading, and for `burn_md2612` on FBNeo's
Mega Drive driver): the sound chips' wrappers `burn_md2612` (`9064755`), `burn_ym2203`
(`69a003b`), `burn_ym2608` (`30be273`), `burn_ym2612` (`48cdea5`), `burn_ym3812` (`ac75c5f`),
`burn_ym3526` (`4d9384c`) and `burn_y8950` (`8e4de79`), the YM2608's FM core (`fm.c`,
`b3545fa`), the Y8950's ADPCM unit (`fmopl`, `21ab620`) and two PGM protection devices, the
4-in-1 bootleg's ROM bank (`pgm`, `c5866a1`) and Puzzli 2's simulation (`pgm`, `d09bde2`).
Two expose the named state areas the sprite labels are read from (`8ece753`,
`9ee23cb`), one writes the Psikyo owner plane the sprite masks are read from (`59f8620`), and the
last eight make it cheaper to run without changing what it emulates (`d334072`, `6a4a721`,
`3429822`, `432bf59`, `2de71e8`, `4556781`, `9f89893`, `ec95617`: Forks, below).

Genesis Plus GX's and PCE Fast's pins are the heads of branch `gth` of our forks: upstream's
`b9c2316441978d4015ba30e9a95d9b0e6f8ee981` (2026-11-09, "libretro: define ALIGN_LONG for
32-bit ARM unix builds (#415)") and `2de1ce1c3f237b161c126c54ba407990bb86d1e9` (2026-10-30,
"Fetch translations & Recreate libretro_core_options_intl.h"), the upstream pins before the
forks, each with two commits: one that exposes the core's video state as memory ids and one
that logs what each line of a frame was drawn with. Genesis Plus GX's has a third, which makes a
run from a loaded savestate exact (Forks, below).

Snes9x's pin is the head of branch `gth` of our fork: snes9xgit/snes9x's
`1bcc369e89f08243e0a462882fb1f3e42e51de3a` (2026-09-24, "GSU: Use FX_CYC Everwhere to Improve
Searchability (#1103)", picked by the rule above) and eight commits. Four fix savestates and
pictures that weren't reproducible, one exposes the core's video state, one logs what each
line was drawn with, one fixes a crash when loading a small ROM and one mirrors Mode 7 as the
console does (Forks, below). The libretro
port is in the emulator's own repository (`libretro/`).

ALE's pin is the head of branch `ale-core` of our fork: ALE's release `v0.12.1`
(`8a8fafb1`, 2026-08-16) rather than the rule above, since ale-py (the Python package the
published ALE baselines ran) ships releases and v0.12.1 is the newest one, and three commits
(Forks, below): the ROM files and ROM-fetching scripts and workflows removed, the libretro
core (`libretro/`, README there) and its CI workflow.

FBNeo's upstream commit also fixes its driver tables, so the arcade sets' `game.toml` member
lists (docs/roms.md, "Content tables") are taken from FBNeo at
`a836e52198aa5ce1f54be7b050e44872a1223797` until FBNeo is bumped.

## Fetching

```
gth cores fetch data                 # the lock's GitHub release
gth cores fetch data --from DIR|URL  # a directory or URL with the release assets
gth cores fetch data --target aarch64-linux-android   # the phone's builds, for the APK
```

For each core, `fetch` copies `<name>_libretro.<target>.<ext>` from the source into
`<data_dir>/cores/<name>_libretro.<ext>` (where `RetroEnv.from_game` looks, docs/roms.md),
checks its SHA-256 against the lock, then loads it without a game (`retro_init`,
`retro_get_system_info`, `retro_deinit`) and checks the `library_version` it reports. A build
with the wrong hash is never put in place, and a file that already has the pinned hash isn't
fetched again. Exit status: 0 when every core passes, 1 when one fails a check, 2 on a usage
or config error, including a lock without this platform's hashes (before its release, below).
`--lock PATH` (before `fetch`) uses another lock; the default is the checkout's, so outside a
checkout or editable install pass one. It never fetches ROMs or BIOS files.

`--target TRIPLE` fetches another platform's builds, from the releases that hold them (one
per core for `aarch64-linux-android`: "The android releases", below), into
`<data_dir>/cores/<target>/` as `<name>_libretro.<ext>`. Only their hashes are checked, since
this machine can't load them. Only the cores the lock pins for that target are fetched; the
others are skipped with a line saying so (a core not yet released for the phone), and it is a
config error when the lock pins none. That directory is what a core-bundled APK is built from
(`-Pgth.coresDir=data/cores/aarch64-linux-android`, docs/android.md, "Cores and licences"),
which then bundles exactly the pinned cores. With `--for-games GAMES_DIR` a core isn't skipped if a
game there (`<id>/game.toml`) runs on it: that is a config error, which names the core and its games,
and nothing is fetched. `scripts/publish-app.sh` uses it, so no app is published without a game's core.

Builds are for `aarch64-apple-darwin` (macOS arm64), `x86_64-pc-windows-msvc` (Windows x64:
the cores are MinGW builds, but a DLL's C ABI is the same, and the key is the harness's own
target) and `x86_64-unknown-linux-gnu`. `gth cores` takes this platform's triple from
`_native.build_info()`. The cores workflow also builds `aarch64-linux-android` (arm64-v8a,
asset `<name>_libretro.aarch64-linux-android.so`; "Android builds" below), with a release
per core ("The android releases").

Loading a game checks nothing about the core: a core built some other way loads and runs if
its file is in `cores/` or passed as `core_path`, but its savestates and recordings won't
match a pinned build's. A recording keeps the core's lock entry (`[core.lock]`,
docs/recording-format.md) only when the core file has the pinned hash
(`gth_config::CoresLock::pinned`): `RetroEnv` checks it against the checkout's lock, and
`gth-play` against its `--lock` (docs/human-play.md).

## Builds

`scripts/build-core.sh <name> <repo> <commit> <osx|unix|win|android> <out_dir>` builds one
core with its own Makefile (ALE: CMake, below), upstream's route on every platform (on Windows in an MSYS2 MINGW64 shell
with MinGW-w64 gcc; the MSVC Makefile targets hard-code VS2017 and still need MSYS make).
Each core's Makefile and its fixes are a `case` in the script:

- The source is a shallow clone of exactly the commit with `core.abbrev` 7: cores put `git
  rev-parse --short HEAD` into `library_version`, so it must not depend on the clone.
- `mednafen_pce_fast`: its Makefile passes `GIT_VERSION` to C++ only, but `library_version`
  is set in C, so upstream builds report no commit; the script passes it to C too. On macOS
  its bundled zlib 1.2.11 defines `fdopen` away and clashes with the SDK's `<stdio.h>`, so the
  script defines `fdopen` as itself.
- `fbneo`: its Makefile dates the build with GNU `date -d` (missing on macOS) in local time,
  so the script passes the commit's date in UTC (`GIT_DATE`) and every platform reports the
  same version.
- `ale`: CMake rather than a Makefile, configuring ALE's C++ library without its Python
  bindings and building the `ale_libretro` target. ALE's CMake takes zlib from vcpkg when
  `VCPKG_ROOT` or `VCPKG_INSTALLATION_ROOT` is set, as on CI runners: static on Linux and
  macOS, but a DLL in vcpkg's `x64-windows` triplet. So on Windows the script hides vcpkg and
  uses MSYS2's cmake and static zlib (`-G "MSYS Makefiles" -DZLIB_USE_STATIC_LIBS=ON`; the
  workflow installs `mingw-w64-x86_64-cmake` and `mingw-w64-x86_64-zlib`). The core's CMake puts
  `git rev-parse --short=7 HEAD` into `library_version` (`0.12.1 ef6d7ff`); ALE's own version
  macro has no commit for an out-of-tree build.

Local builds work on a Mac with the Xcode command-line tools, for example to try a bump:

```
scripts/build-core.sh fceumm https://github.com/libretro/libretro-fceumm <commit> osx out
scripts/build-core.sh fbneo https://github.com/zoey-youssef/FBNeo <commit> osx out
scripts/build-core.sh fbneo /abs/path/to/FBNeo <commit> osx out   # a local clone, unpushed
scripts/build-core.sh ale /abs/path/to/Arcade-Learning-Environment <commit> osx out   # needs cmake
gth cores check out          # loads every core in out/ and checks its version
```

A local build won't have the release's hash (the toolchain differs), so machines that run
the harness use `fetch`.

Two checks in the script keep a build usable away from the machine that made it: macOS builds
target macOS 11.0 (`MACOSX_DEPLOYMENT_TARGET`, the first arm64 release) rather than the build
machine's SDK, and a Windows build fails if its DLL imports anything but Windows system DLLs
(MinGW's runtime is on `PATH` on CI runners and in MSYS2, so a load there wouldn't catch it).
To pass it, Windows builds link with `-static` (in `LDFLAGS`), which links MinGW's runtime
into the DLL: the Makefiles' `-static-libgcc -static-libstdc++` alone still leave FBNeo
importing `libwinpthread-1.dll`.

## Forks

A change to a core that the harness needs, such as state a savestate leaves out, is a commit
on a branch of our fork of the core on GitHub (under `zoey-youssef`, keeping upstream's
repository name, e.g. `zoey-youssef/FBNeo`), and `cores.lock` pins the fork's repository and
that commit. The changes stay in the fork; we don't send them
upstream. Anything else (a build flag, a Makefile quirk) is a `case` in the build script.

- The branch starts at the upstream commit the rule in Pins picks, with one commit per change
  whose message says what was wrong and why it matters to the harness. A core's first branch is `gth` (FBNeo's is; ALE's is `ale-core`). The
  fork's default branch stays upstream's.
- Never rewrite a pinned fork commit or its history (no amend, rebase or force-push of its
  branch), and never delete its branch: releases, recordings and savestates were made from
  it, and rebuilding a release (below) fetches it again. Change a core with new commits on top
  and pin the new head as a bump (Bumping a pin).
- Bumping a forked core to a newer upstream commit takes a new branch from that commit
  (`gth-<upstream short hash>`, as the first branch keeps the plain name), with the changes upstream still lacks cherry-picked onto it,
  so the old branch and the commits pinned before stay as they are.
- Cores that report `git rev-parse --short HEAD` report the fork commit's hash, and FBNeo
  dates its version with that commit's author date: the build at `ec95617` reports
  `v1.0.0.03 261222 GITec95617` (the date is UTC's).
- Some of FBNeo's source files have CRLF line endings (`src/burn/drv/psikyo/d_psikyo.cpp`
  among them). Edit them with an editor or tool that keeps them (`git apply`, `sed`, Python
  with `newline=''`): Python's text mode rewrites every line, and the commit's diff becomes
  the whole file.
- FBNeo's fork also exposes the named state areas the harness reads labels from
  (docs/libretro.md, "Named areas"): `8ece753` adds the private environment command
  `GTH_ENVIRONMENT_SET_AREA_INTERFACE`, and `9ee23cb` gives the Psikyo driver's sprite-list
  buffers unique area names (`Psikyo sprite lists`, `... index`, `... ends`). The
  libretro port's savestates hold the areas' bytes in scan order, without their names, so
  renaming them changes no savestate: a state saved by the build at `d09bde2` loads in one
  at `9ee23cb` and continues frame-, RAM- and state-identical (checked on Gunbird and
  Strikers 1945).
- `59f8620` adds the Psikyo owner plane the sprite masks are read from
  (docs/recording-format.md, "Sprite masks"): `PLOTPIXEL` (`psikyo_render.h`), which every
  sprite and tile write goes through, also writes the current owner code to
  `PsikyoOwnerPlane` (320x224 u16, cleared to 0 with the backdrop each frame): `1 + entry` while
  `PsikyoSpriteRender` draws a list entry, `0xFF00 + layer` while `PsikyoRenderLayer` draws a
  tilemap (`psikyo.h`'s `PSIKYO_OWNER_*`). It is the named area `Psikyo owner plane`, offered
  only to scans with neither `ACB_READ` nor `ACB_WRITE`, so no savestate holds it: a state
  saved by the build at `9ee23cb` loads in one at `59f8620` and continues frame-, RAM- and
  state-identical (checked on Gunbird and Strikers 1945, 120 frames after a load in a fresh
  process), and the state's size is unchanged. The write costs about 20 µs per emulated
  Gunbird frame (docs/performance.md, "Sprite masks cost"), which `432bf59` (below) avoids
  unless masks are exported.
- Four more commits make FBNeo cheaper to run, for training (docs/performance.md, "FBNeo
  speed-ups"), without changing what it emulates:
  - `d334072` skips known 68000 wait loops ("Wait loops", below);
  - `6a4a721` drops work per instruction that nothing needs: the Z80's ZX Spectrum timing (kept
    for Spectrum games, whose path is unchanged but was not run), a callback into an empty
    function, and a slow path inside the 68000's instruction fetch;
  - `3429822` clears the screen with `memcpy` and `memset`;
  - `432bf59` keeps the Psikyo owner plane only once asked, by the control `owner plane`
    (docs/libretro.md, "Controls").

  Checked against the build at `59f8620`, all on the build at `432bf59`:

  | What | How much | Result |
  |---|---|---|
  | Recordings of all six FBNeo games, every frame's picture, RAM and savestate | 49 recordings, 618,848 frames | identical |
  | Their sound, also with two of every four frames hidden | one recording of each game, 12,000 frames | the same samples, and the same savestate at the end |
  | Savestates saved by one build and loaded in the other, both ways, then 120 frames each | 7 recordings, 60 or 61 states each; the 122 Gunbird ones saved inside a wait loop | the same as the old build with its own states |
  | Random input from boot on 34 sets, covering more sound chips, with the host's clock fixed | 6,000 frames each | pictures and RAM identical; savestates too, except on the five sets below that don't repeat even then |
  | The owner plane, once asked for | 3 recordings, 108,000 frames | identical |

  Eight of the 34 sets don't repeat from boot on either build, so compare a build with itself
  before reading a difference as a fault:

  | Set | What differs between two runs of one build | Why |
  |---|---|---|
  | `pulstar` | savestate and RAM, on another date the picture too | the Neo Geo's clock chip reads the host's time |
  | `sonicwi2` | savestate, on another date RAM too | the same |
  | `dspirit` | savestate | its key chip's random numbers are seeded with the host's time |
  | `ddpdfk`, `espgal2`, `futaribl`, `mushisam` (CV1000), `xevious` | savestate, in some pairs of runs | not the clock: it happens with the clock fixed too; not looked into |

  With `time()` fixed, the first three are identical in every run on both builds.

  The savestate's size and layout are unchanged. Recordings made on `59f8620` don't replay on a
  build of these commits, since the replayer checks `library_version`: they need the build they
  were made with, from a checkout of this repository whose `cores.lock` pins it (`gth cores
  --lock <that cores.lock> fetch <another data directory>`). That goes for everything that replays
  them, such as `gth export-shards` and the receiver of the phone's uploads (Bumping a pin).
  Savestates of `59f8620` do load.

  `gunlock` repeats from boot, but not from a power-on savestate loaded after the game has run:
  FBNeo keeps the EEPROM's data out of savestates (`EEPROMScan` in `burn/devices/eeprom.cpp`),
  the game fills it while it boots, and the load leaves it filled. RAM then differs from frame
  53 and the picture from about frame 112. So a recording from power-on replays if the process
  had just started the game, not if it was restarted. Recordings started in play replay. A known
  gap: the game has no config until our fork saves the EEPROM.
- Three more commits skip more of Gunbird's loops, with nothing else changed ("Wait loops",
  below). A training step of Gunbird takes about 19% fewer host instructions than on
  `432bf59` (21.9 to 17.7 million on a trained agent's game, 23.0 to 18.8 on a human's), and
  no other game more:
  - `2de71e8` does the 68000's copy of the sprite list to the board, 1,920 passes of a
    two-instruction loop each frame, as one copy;
  - `4556781` skips the sound Z80's idle loop, 71% of its instructions;
  - `9f89893` changes comments and two guards that no game here reaches.

  Checked against the build at `432bf59`, the builds of `2de71e8` and of `4556781` each alone
  (the release recipe, from a fresh clone). `9f89893` was then compared on one agent's game,
  with the control at 1, 2 and 0:

  | What | How much | Result |
  |---|---|---|
  | Every Gunbird recording, each frame's picture, RAM, savestate and sound | 42 recordings (17 of them a trained agent's games), 290,337 frames | identical |
  | The same in training steps, two of every four frames hidden | the 42 recordings, 72,541 steps | identical |
  | The checking mode over the same recordings | 4,218,926 skips on the 68000 and 1,567,066 on the Z80 | no mismatch |
  | Random play of the six games from their resets, two seeds, 20,000 frames each | 240,000 frames, also with the checking mode | identical; only Gunbird skips |
  | Savestates saved by one build and loaded in another, seven of the nine pairs of the three builds (not `2de71e8` into itself, nor `4556781` into `2de71e8`), then 120 frames each | 2 recordings, 101 and 307 states | pictures, RAM and sound as in the unbroken run, and every byte the same on each build |
  | Random input from boot on the 34 sets | 6,000 frames each | identical on the 26 sets that repeat on one build; the other eight are those of the table above, which differ the same way between two runs of the build at `432bf59` |
  | The ROM tests of the FBNeo games (`tests/test_psikyo.py`, `test_pgm.py`, `test_bgaregga.py`) on the build of `4556781`, and `tests/test_batsugun.py` on that of `9f89893` | 47 and 10 tests | pass |

  After any load, the savestate's bytes differ from the unbroken run's for a few frames
  (about 6 per load here), with the pictures, RAM and sound the same: the build at `432bf59`
  does that with its own states too, so compare loaded runs with loaded runs.

  The savestate's size and layout are unchanged, and savestates load both ways. As before,
  recordings replay only on the build they name: the 43 Gunbird recordings so far were made
  on `59f8620` and already need that build (`gth export-shards` refuses one on the new build,
  naming both versions); any made on `432bf59` need that one. The emulation is the same,
  which the comparisons above show by replaying them without that check.
- `ec95617` adds Strikers 1945's entries to both tables: the 68000's main loop, which
  waits for vblank as Gunbird's does (65% of its instructions), and the sound Z80's idle loop
  (72%). A training step of random play takes 52% fewer host instructions than on `9f89893`
  (42.2 to 20.1 million), and the other games' steps as many as before, to 0.01 million
  (docs/performance.md). The game had no recordings, so the proof is on random play from its reset, the
  release-recipe build of that commit against the build at `432bf59`:

  | What | How much | Result |
  |---|---|---|
  | Random play on pad 1 from the reset, every frame's picture, RAM, savestate and sound | 4 seeds, 20,000 frames each | identical |
  | The checking mode over the same play | about 218,000 skips on the 68000 and 72,500 on the Z80 checked per seed (the reset's own 13,776 and 4,036 come before the mode is set) | no mismatch |
  | Savestates saved by one build and loaded in the other, both ways and each in itself, then 120 frames each | 200 states | identical, the savestates too |
  | Two players from boot, coins and starts on both pads all the time, so every game over continues | 2 seeds, 20,000 frames each: 6 and 7 continues, into the fourth stage | identical, also in the checking mode: about 205,000 and 67,400 skips, no mismatch |
  | The same with the ships kept at three by a write to RAM (the same write on both builds) | 40,000 frames, into the eighth stage | identical, also in the checking mode: 419,390 and 135,632 skips, no mismatch |
  | Gunbird on the same build | 20,000 frames | identical |
  | Planted faults in the 68000 entry (builds of the same source with `-g`): the counter left out, a wrong counter address | 6,000 frames each | the replay differs and the checking mode counts mismatches |
  | A wrong pass length in the entry | 6,000 frames | never skipped, identical |
  | The ROM tests of the FBNeo games (`tests/test_psikyo.py`, `test_pgm.py`, `test_bgaregga.py`, `test_batsugun.py`) | 58 tests | pass |

  The random play on pad 1 never puts a coin in: it loses its last ship within some 2,600
  frames (seen in the 6,000 frames of the savestate run; the 20,000-frame seeds are the same
  kind of play), and the rest is game over, title and attract demo. The two-pad runs are the
  ones that play: stages one to eight of the first loop, continues and two players, from a
  frontend of its own that presses both pads. Not reached by any run: the second loop, the
  ending and the high-score entry. A skip there is checked like any other, each time: the
  68000's by the loop's code, the registers and the counter, the Z80's by the CPU and all
  writable memory.

  Neither sound program has the bytes `ED 5F` (a read of R) anywhere. Its first recordings
  should be replayed on both builds when they exist.
- Genesis Plus GX's fork (`b2b490f`) and PCE Fast's (`2696b35`) expose a frame's video
  state through `retro_get_memory_data`: VRAM as `RETRO_MEMORY_VIDEO_RAM` and private ids
  `0x4754xxxx` for the rest (Genesis: VDP registers, CRAM, VSRAM and the Mega-CD's word RAM,
  gate-array registers and graphics ASIC state; PCE: the SAT, the VCE palette and the
  VDC/VCE registers), each id's layout and byte order in docs/libretro.md ("Private memory
  ids"). They are views of the core's storage, or copies made outside the serialize path, so
  savestates are unchanged: frames, RAM and the state's size and contents match the upstream
  pins' builds, and a state saved by an upstream build loads in the fork's and continues
  frame- and RAM-identical (checked on Gunhed and Lightening Force for 3000 frames of random
  input and 1500 after a load, in fresh processes). Genesis Plus GX's states also hold
  host pointers, so two processes' states of the same frame differ in those words, with the
  upstream build too. Recordings made with the upstream builds no longer replay, since the
  replayer checks `library_version` (docs/recording-format.md): re-record them, as the
  emulation is the same. `libretro/libretro.c` in Genesis Plus GX has CRLF line endings (as
  FBNeo's files, above).
- Genesis Plus GX's `2a88199` and PCE Fast's `58047cf` add the line log `gth dump` reads
  mid-frame changes from (docs/libretro.md, "The line log"): each line's registers and the
  writes to video memory during the display. `gth_line_log.h` in each is an unchanged copy of
  the harness's. The log only watches, so it changes no emulation or savestate: against the
  builds at `b2b490f` and `2696b35`, Gunhed, Lightening Force, Thunder Force III and Truxton
  give the same frames, RAM and VRAM for 3000 frames of random input (and so does a generated
  Mega-CD boot image for 600; no Sega CD game was run), states of the same size,
  and the same 1500 frames after either build loads the other's state in a fresh process. Speed
  is within 2%.
- Recordings made on those two older builds don't replay on these, since the replayer checks
  `library_version`: every Genesis and PC Engine recording from before this pin needs the old
  one. To replay one, check out the harness at a commit whose `cores.lock` pins
  the `[core.lock]` commit in its `meta.toml`, and `gth cores fetch` into another data
  directory. `gth dump` from it is `perLine=no`.
- Genesis Plus GX's `9607ddf` makes a run from a loaded savestate the run that saved it, to the cycle.
  `tests/test_genesis_core.py` checks it with a program made there, and
  `tests/test_robo_aleste.py` on a Sega CD disc while the drive reads. Both fail on the build at
  `2a88199`.
  - Upstream's states leave out when the main 68000 is next held up for a memory refresh
    (`m68k.refresh_cycles`), so after a load the CPU ran a few cycles apart from the run that saved
    the state. **Cartridge games were affected too**, not only Sega CD. Four were run for 300
    frames of random input from each of eight states, and on the build at `2a88199` every one left
    the saved run from at least two of its states. One showed other pictures in 243 of the 300
    frames; the other three differed only in RAM and VRAM. With the fix none do.
  - Loading a state also set the "no CD unit" bit of the version register (`$A10001`) on a
    Mega-CD, which has one. It now stays clear.
  - The counter is four bytes after the old end of a Mega Drive or Mega-CD state, and the version
    in the header goes from 1.7.6 to 1.7.7. The size `retro_serialize_size` gives is the same
    (1,036,288 bytes, mostly unused). Master System states change only in the version.
  - States of 1.7.6 still load, without a counter, so a cartridge game runs on from one exactly as
    in the builds that saved it. So does a Mega-CD game, unless it reads the version register: the
    "no CD unit" bit is now right after loading a state of any version. The older builds load 1.7.7
    states too, as they do their own.
    ppu's `tools/dump/genesis-savestate.rkt` reads versions up to 1.7.6, so it refuses new states
    until it learns 1.7.7; the layout it reads hasn't moved.
  - A run without a load is unchanged: the same frames, RAM and VRAM for 3300 frames of the four
    games above, and for the 4,476 of the Sega CD test.
- Snes9x's fork fixes four things that kept a recording or a savestate from repeating a run.
  `tests/test_snes_core.py` fails with any one of them reverted:
  - `c22e0b9` saves the sprite overflow flags (`$213E` bits 6 and 7), which a program can read
    after a load. The state is one byte longer, its format version goes from 12 to 13, and
    states of older formats still load. Upstream's core refuses one of format 13.
  - `1e8130d` wraps the second half of a high-resolution tile within VRAM. Upstream reads past the
    array, into pointers, so the picture differed in every process.
  - `0f85566` takes those flags from the lines just drawn, not from where the draw before ended.
  - `874edb7` doesn't cache tile `$3FF`'s high-resolution pair, whose second half is tile 0:
    upstream kept showing an old tile 0, until a load emptied the cache.
- Snes9x's `a41e315` fixes loading a ROM smaller than 64 KiB. Upstream looks for a Satellaview
  header at `$FFC0` of any ROM, which for a 32 KiB one is 32 KiB past its end: a crash if nothing is
  mapped there, which on Windows was often.
- Snes9x's `f0e2f0d` mirrors Mode 7's whole line when its horizontal flip is on, as the console does:
  column x shows column 255 - x, or with mosaic, 255 less the first column of x's block. ares,
  bsnes and Mesen2 do the same (the commit's message cites the lines).
  `test_mode_7_mirrors_the_whole_line` fails on the build at `a41e315`. Two kinds of flipped line
  were wrong, and change:
  - **with a window** (the background's, or the colour window), which splits the line into runs of
    columns: upstream mirrored each run within itself;
  - **with a mosaic whose size doesn't divide 256**, even without a window: upstream mirrored the
    line rounded up to whole blocks, so it was up to 14 columns off.

  Nothing else changes: on 1280 generated Mode 7 images, with and without mosaic, 189 pictures
  differ, all of those two kinds, and RAM, video memory and savestates never do. Nor does anything
  in 6000 frames of F-Zero and of Donkey Kong Country with random input.
- Recordings made on the builds at `2a88199` and `a41e315` don't replay on these, since the
  replayer checks `library_version`: they need the pin they were made with, as above.
- Snes9x's `4f15671` exposes a frame's video state (VRAM, and CGRAM, OAM and a register row as
  private ids) and `bd358e5` adds the line log, both as in the two forks above: they only watch.
  Against a build of the upstream commit, three generated images (two from
  `tests/snes_images.py`, and ppu's `snes-test.s`) give the same RAM and VRAM for 1200
  frames, and the same picture in all but one frame, which upstream drew from outside VRAM. A
  state saved by the upstream build loads in the fork's and continues the same for 600 frames.
  Speed is within 2%.
- Random input on the test's busy image replays exactly for 36,000 frames in a fresh process, and
  144 savestates at random frames (12 input sequences of 6000 frames) each continue their run
  exactly. One limit is left: an interlaced picture's other field isn't in the state, so in an
  interlaced mode the picture just after a load can lack it. The emulation isn't affected.
- ALE's fork (`zoey-youssef/Arcade-Learning-Environment`, branch `ale-core`) adds the libretro
  core ALE doesn't have (`libretro/ale_libretro.cpp`; its README describes the core): one
  frame of ALE's `act()` per `retro_run`, the RetroPad's d-pad and B mapped to ALE's 18
  actions (docs/actions.md), no sticky actions, savestates from `cloneSystemState()`, the 128
  bytes of RAM as `RETRO_MEMORY_SYSTEM_RAM` and a synthetic memory-map region at `0x10000`
  with ALE's score, lives, game over and frame counts (layout in the fork's
  `libretro/README.md`). The score is a signed little-endian i32 at offset 0 (Pong, Skiing
  and others go negative), which game configs read with the `sle` RAM encoding (docs/games.md,
  "RAM variables").
  It checks a ROM's MD5 before ALE's `loadROM`, which exits the process for an unknown ROM, so
  a bad ROM fails the load, and refuses another game's or a damaged savestate (its envelope
  holds the cartridge's MD5 and a hash of the header and the state). Its audio is silent (ALE's sound isn't in its
  savestates, so playing it would break state determinism): `gth-play` plays ALE games
  without sound.
  The fork also removes both copies of upstream's bundled ROM, its ROM-fetching scripts and the workflows
  that use them; its own workflow builds the core and runs its unit test, with no ROM, on
  Linux, macOS and Windows. `tests/test_ale_core.py` loads the core (from `data/cores/`, any
  build) and checks that loads of no ROM, a missing file and an unknown one fail cleanly.
- License: ALE is GPL-2.0, and so is its core. The harness (MIT) never links it: like every
  core, it is a separate library loaded at runtime with `dlopen` (`LoadLibrary`), built and
  published as its own binary, and the harness talks to it only through the libretro C API.
- Snes9x's licence allows non-commercial use only, as FBNeo's and Genesis Plus GX's do
  (docs/android.md, "Cores and licences"). Its NTSC filter, which the core links, is LGPL.
- To try a fork commit before pushing it, pass the build script the local clone's absolute
  path as the repository (Builds, above; a relative one would resolve in the build's clone).

## Wait loops

Many games spend most of a CPU's time in a loop that waits (for the next vblank, for a sound
command) or that copies a block. Our FBNeo fork fast-forwards such loops when it knows them,
on the 68000 (`src/cpu/m68000_waitloops.h`) and on the Z80 (`src/cpu/z80_waitloops.h`). Each
has a table with entries per exact program: the driver's name and the CRC-32 of the program as
the CPU reads it. Any other version of a game simply isn't skipped, and a game without entries
runs the plain run loop. Gunbird (World) has three entries on the 68000 and one on the Z80,
Strikers 1945 (World, `s1945`) one on each.

Interrupts are taken only when FBNeo starts a slice of CPU time, and other devices run only
between slices or from I/O handlers. So once a pass of a loop is known to repeat, the rest of
the slice is that pass again, and the skip takes off the cycles of the passes it leaves out.
The last whole pass always runs, so the CPU stops on the same instruction, with the same cycle
count, as without the skip.

| Kind | What the entry says | What is checked before each skip | What the skip does |
|---|---|---|---|
| 68000 wait loop | start, branch, a pass's cycles, the counter if it keeps one, the I/O addresses it reads, its code | the loop's code, and one whole pass that left every register as it was | takes the cycles off and advances the counter |
| 68000 copy loop (`move.l (a1)+,(a0)+` / `dbf`) | start, branch, a pass's cycles, its code | the code; the last arrival was one pass ago, by the loop's own branch, with the registers one move further; the source is read in place and the destination is plain RAM, with no wrap (an overlap comes out as the loop's own, since the copy keeps its order) | copies the longs in the loop's order, moves the address registers and the count on, takes the cycles off |
| Z80 wait loop | an instruction every pass starts with, and the ports a pass may read | between two arrivals there in one run of the CPU: the CPU is as it was (all a savestate holds of it but R and the cycles left), every writable page holds what it held, and no handler was called but reads of those ports | takes the cycles off and advances R |

The Z80's passes may take any path and length, since the pass is measured rather than
described: Gunbird's sound program reads the YM2610's ADPCM status each pass and takes 12
cycles more for each bit it finds set. Two things can't be seen at run time, and an entry
promises them:

- Reading a listed port has no side effect and can't change within one run of the CPU. Read
  the chip's read handler for that, and what changes the value: a status that changes in the
  chip's update is fine when no update can fall inside a run (FBNeo's sound chips update
  between runs or from a port write, and a write ends the repeat). The checking mode can't
  find a port that is listed wrongly: reads of listed ports are what it lets through.
- No pass reads R (`ld a,r`, the bytes `ED 5F`), the one register that differs between
  passes: a loop that branched on it could go another way in a skipped pass. Neither
  Gunbird's sound program nor Strikers 1945's has those bytes anywhere.

To find the loops of another game:

1. Count the program counter's values over some thousand frames of play, in a throwaway build
   (an array indexed by the address, incremented in the CPU's run loop, written out at exit):
   a loop shows as a few neighbouring addresses run equally often with most of the
   instructions.
2. Disassemble them, and read the driver's handlers for each I/O address or port they touch:
   one that runs another CPU or acknowledges something can't be skipped.
   - A 68000 wait loop fits if it is one straight run of instructions ending in a branch back
     to its start, reads only memory or I/O registers whose reads have no side effects, writes
     nothing but one 32-bit counter it adds 1 to, and leaves every register the same after a
     pass.
   - A 68000 copy loop fits if it is exactly the two instructions above (any two address
     registers and any data register).
   - A Z80 loop fits if every pass comes by one instruction, and the passes that find nothing
     to do leave memory as it was (they may write, as calls do, what was there), read no
     port, or only ports as described above, and never read R: search the program for the
     bytes `ED 5F`.
3. For the 68000, measure a pass's cycles in the same build, rather than adding them up from a
   manual: the cycles left at two arrivals at the loop's start (Gunbird's CPU is a 68EC020:
   its `move.l`/`dbf` pass takes 14 cycles, not a 68000's 30).
4. Add the entry, with the program's length and CRC-32. A wrong cycle count or code, or a port
   missing from the list, only means no skips, which the counters `wait loop skips` and
   `z80 wait loop skips` show. A port listed that shouldn't be is skipped wrongly, and only
   the comparison with the pinned build in step 5 can show it.
5. Run whole recordings with the control `wait loops` at 2 (docs/libretro.md, "Controls"). It
   runs every pass and compares the registers, the cycles, all writable memory and the I/O
   reads with what the skip would have left, logs the first differences and counts them in
   `wait loop mismatches` and `z80 wait loop mismatches`. They must stay 0 while the skips
   grow. Then compare the same recordings with the control at 1 on the new build and on the
   pinned one: every frame's picture, RAM, savestate and sound.
6. Add the game to the test below, with its counts.

`tests/test_psikyo.py` does step 5 in short on Gunbird and Strikers 1945 with the user's ROM: 4,000 frames of
scripted play with the control at 1, 0 and 2, the same picture, RAM, sound and savestates each time,
no mismatch, and the exact counts of skips for the loops the build knows, so a bump after
which a loop is no longer recognised fails too. It skips on a build without the skip.

Gunbird's four loops passed over all 42 of its recordings (17 of them a trained agent's
games): 4,218,926 skips on the 68000 and 1,567,066 on the Z80 in 290,337 frames, no mismatch (the table under "Forks" has the rest).
Strikers 1945 had no recordings when its entries were made, so it was proven on random play
(docs/games.md, "Before a game joins training").
The checking mode does find wrong entries and wrong skips. Planted in turn: a 68000 counter
left out, a wrong counter address and an I/O address left out; a copy that leaves a register
one long short or leaves out every other long; a Z80 skip that forgets R, takes a cycle too
many per pass, or doesn't compare memory. Each is reported, and the last five also change the
replay's savestates, pictures or sound. A wrong cycle count for the copy loop, a Z80 port left
out and a table for another program only stop the skips.

## Master System

`genesis_plus_gx` also runs Master System games (`.sms`; `games/power-strike-sms`,
`games/power-strike-ii-sms`), so SMS needs no core of its own. `tests/test_sms_load.py` checks it on
the build `cores.lock` pins (checked on macOS arm64) with a 32 KiB image the test writes itself (a Z80
program of ours, MIT like the rest of the repo, that steps the background colour once a frame, so the
repository holds no ROM and the test downloads none). It needs `data/cores/` from `gth cores fetch
data` and skips without it or when it isn't the pinned build; CI doesn't run it.

- `sms` is in the core's `valid_extensions`. An image with a `TMR SEGA` header loads from the
  path with no BIOS in the system directory (the core only mentions the optional `bios_*.sms`
  files), and `av_info` reports 256x192 (`max` 284x240) at 59.92 Hz.
- `genesis_plus_gx_region_detect = "pal"` in `[core_options]` gives 49.70 Hz (an NTSC image
  under `auto` gave 59.92). The PAL games' `game.toml` sets it, with the frame skip the 50 Hz
  needs (J8-H5); under `auto`, Power Strike II, a European cartridge, ran at 49.7 Hz
  by itself.
- `reset()` and savestates reproduce the frames exactly. A state is 1,036,288
  bytes for this image.
- `RETRO_MEMORY_SYSTEM_RAM` is the console's 8 KB of work RAM for an SMS image, and a savestate holds
  it. The fork's video-state memory ids (above) aren't checked for one.

## ALE parity

`scripts/ale_parity.py` checks the `ale` core against ale-py itself (the package the published
ALE baselines ran): it plays the same random actions (uniform over ALE's 18, each held 1-8
frames) through ale-py with `repeat_action_probability` 0 and frame skip 1 and through
`RetroEnv` with the game's config at frame skip 1, and compares every frame's RGB SHA-1,
reward, lives and game over, and the episode and load frame counters (so the reset and the
first frame fall on the same emulated frame), across game overs and resets. It needs ale-py
importable next to the harness and uses its bundled ROMs (docs/roms.md, "Atari ROMs"):

```sh
# python3.12: the venv's Python, which must be the harness's (ale-py's wheel is per version)
PYTHONPATH=../alepy/lib/python3.12/site-packages uv run python scripts/ale_parity.py data --frames 30000
```

Later episodes start one of two ways, the protocol's `start.later_episodes`
(docs/evaluation.md). By default the script reloads the ROM before ale-py's `reset_game()`,
which is the harness's load state, against `later_episodes = "reload"`: every episode is then
an ALE first episode. With `--reset-game` ale-py runs `reset_game()` alone, as ALE v5's
environments do (`AtariEnv.reset` reloads the ROM only when given a seed), which doesn't
return the machine to its load state, and the harness runs `later_episodes = "chain"`: the
core's `retro_reset`, which is ALE's `reset_game()` (the fork's `libretro/README.md`), from
where the last episode ended. The load frame counter runs on through a chained reset in both.

On the pinned core (`ef6d7ff`) and ale-py 0.12.1, all twelve Atari games match both ways for
30,000 frames each (4 to 17 episodes), so a mismatch is a shim bug. The two ways differ in
some games from the second episode on (Assault, Demon Attack, Seaquest and Yars' Revenge
before chaining existed, when the harness reloaded under `--reset-game`; the other eight
didn't), which is why the protocol states one. The Atari presets chain, as ALE v5 does.

## The cores workflow

`.github/workflows/cores.yml` runs on a push that changes `cores.lock`, the build script, the
workflow or its setup actions, and on manual dispatch:

1. `plan`: `gth cores plan` prints the release tag, each core's android release tag
   (`android_tags`), the cores the lock pins an android build of (`android_pinned`), the
   `build` and `android_build` environments and each core's source. The tag is `cores-` and
   16 hex digits of a SHA-256 over `build` and every core's name, repository and commit, so
   writing the hashes into the lock keeps it; a core's android tag is in "The android
   releases". On main it also says whether none, some or all of the android releases exist
   (`android_released`).
2. `build`: every core on macos-latest (arm64), ubuntu-24.04 and windows-latest, each
   uploaded as the workflow artifact `core-<target>-<name>`. Each Linux build also runs
   `scripts/check-glibc.sh`, which fails when it needs a glibc newer than the floor (below).
   A separate `android` job builds every core with the NDK on ubuntu-latest ("Android
   builds"); nothing needs it, so a failing android build doesn't hold back `check`, `stage`
   or `publish`, which take the desktop targets only. It runs until every core has its
   android release (on main too, unlike `build`), and its artifacts are those releases'
   candidates.
3. `check`: per platform, `gth cores check` loads each build without a game and checks its
   `library_version`. Then `tests/test_snes_core.py` and `tests/test_genesis_core.py` run on the
   fresh `snes9x` and `genesis_plus_gx` builds (docs/testing.md, "Core tests"), so a build that
   replays or draws differently from the other platforms', or whose savestates aren't exact, is
   never released.
4. `stage`: `gth cores release` lays out the builds under their asset names with
   `SHA256SUMS` and the lock with their hashes written in (`cores.lock`), prints
   `SHA256SUMS` into the run log and uploads the lot as the workflow artifact `release`.
5. `publish`, on main only: the one job with write permission. It downloads `release` and
   runs `gh release create` for the tag, with no checkout, harness or third-party action that
   could misuse its token.

On other branches the workflow stops after `stage`, so a branch never publishes anything. A
tag's release is built once: when it already exists, main runs `fetch` on each platform
instead, which checks the hashes committed in `cores.lock` against the release (and
`fetch-android`, hashes only, once any android release exists). On main, `app-cores` fails while
a core that a game needs has no android build pinned ("Bumping a pin"). The android releases have
jobs of their own, run only by a dispatch (next section).

After a release, check its `cores.lock` asset's hashes against `SHA256SUMS` in the `stage`
and `publish` logs of the run that built it (an asset can be replaced after publication; the
log can't), then commit its desktop hashes to main: the `aarch64-apple-darwin`,
`x86_64-pc-windows-msvc` and `x86_64-unknown-linux-gnu` lines of each `artifacts` table,
nothing else. Don't replace the repo's lock with it: it is a copy of main's lock at the
commit that built it, so an `aarch64-linux-android` pin committed since ("The android
releases") would silently go, and the phone would lose that core. Check that the commit's
diff touches only desktop lines. The lock then pins those builds, and `fetch` works. The hashes are trusted on first
use, from that run. The repository's immutable releases setting stops assets from changing
after publication.

## The android releases

Each core's phone build is a GitHub release of its own, `cores-android-<16 hex digits>-<name>`
(`CoresLock::release_tag_for`), holding `<name>_libretro.aarch64-linux-android.so`,
`SHA256SUMS` and `cores.lock` (the lock with that one hash written in). The digits are of a
SHA-256 over `android_build` (the NDK and minimum API level, `ndk-<version>/api-<level>`,
which the `android` job checks against `.github/actions/android-ndk`) and that core's name,
repository and commit, nothing else: bumping one core, or the Linux `build`, leaves every
other core's android release and pin as they are, and a new NDK or API level moves them
all. Separate releases
leave the desktop one as it is: adding a target to a published release would mean deleting
and rebuilding it, and its hashes, which recordings' `[core.lock]` and the ROM tests rely
on, could move. One per core lets each core be published and pinned once it passes on the
phone, without waiting for the others, and keeps one that fails out: releases are immutable,
so nothing can be added to one later. `gth cores release` lays out one release at a time:
every core for the desktop targets, or one core (`--core NAME`) for
`aarch64-linux-android`. A bumped core has a new android release, published as below.

Core builds aren't known to be reproducible (ALE's carries its build paths, for one), so a
release holds the very file that was tested on the phone, never a rebuild:

```mermaid
flowchart LR
  A["cores run (branch or main):<br/>android job uploads<br/>core-aarch64-linux-android-*"] --> B["tested on the phone,<br/>core by core<br/>(Cross-platform replay)"]
  B --> C["dispatch cores.yml on main<br/>android_run = that run's id<br/>android_sha256 = core=hash of each that passed"]
  C --> D["stage-android: checks the run,<br/>lays out each core's files"]
  D --> E["publish-android:<br/>gh release create<br/>cores-android-…-name, per core"]
  E --> F["commit each core's<br/>aarch64-linux-android line<br/>to cores.lock"]
```

1. A cores run's `android` job uploads `core-aarch64-linux-android-<name>` and prints each
   build's SHA-256. Those builds are tested on the phone (Cross-platform replay, below), with
   the run id and every hash recorded. Artifacts expire after the repository's retention
   (90 days), so publish before then or test a new run.
2. Dispatch the cores workflow on main with `android_run` set to that run's id and
   `android_sha256` to `<core>=<SHA-256>` for each core that passed, with the hash the phone
   test recorded, separated by spaces (`gh workflow run cores.yml --ref main -f
   android_run=<id> -f android_sha256="fbneo=<sha256>"`). The run builds nothing for android,
   and:
   - `stage-android` (read-only, plus `actions: read` for the other run's artifacts) checks
     the input (well-formed, no core twice), that the run is a cores run of this repository,
     that its `.github/actions/android-ndk` pins the NDK and API level of main's
     `android_build`, and that its `cores.lock` pins each named core's repository and commit
     as main's does: the same android tag, even when other cores moved since. Then, per
     core, it downloads that core's artifact (failing if the run has none, or it expired),
     lays out its release in `release/<tag>/` with `gth cores release --target
     aarch64-linux-android --core <name>`, prints its `SHA256SUMS` and fails unless the
     build has the hash the dispatch gave;
   - `publish-android`, on main unless every core has its android release, is the only job
     that can write, as `publish` is: it creates each staged core's release, and leaves one
     that already exists as it is.
   Dispatching on a branch runs `stage-android` alone, a dry run. A dispatch on main that
   was still waiting for a running cores run when another run was queued is cancelled
   (`concurrency` keeps one waiting run per branch): dispatch it again.
3. For each published core, check its release's `cores.lock` against `SHA256SUMS` in the
   `stage-android` log and against the tested run's `android` job log for that core
   (`stage-android` already compared it with the hash the phone test recorded), then commit
   to main that core's
   `"aarch64-linux-android" = "<sha256>"` line in its `[cores.<name>.artifacts]` table,
   nothing else. Each release's lock has only its own core's android hash, so pin the cores
   one at a time, as they pass, by hand or by copying that line; `tests/test_cores.py` checks
   that `gth cores release` changes nothing else.

A push to main never publishes an android release, even when one doesn't exist: it would
publish untested builds. A core the lock pins no android build of is skipped by `gth cores
fetch --target aarch64-linux-android` and left out of the APK (`checkCores` wants exactly the
pinned cores), and the app's recordings with it carry no `[core.lock]` (docs/android.md). So
FBNeo can be pinned and bundled alone while the other cores wait for their phone tests.
`fetch-android` checks the pinned android builds on main once any android release exists
and the lock pins at least one, so a release whose pin isn't committed yet doesn't fail it.

## Cross-platform replay

A recording made on one platform must replay with no desync on the others, with each
platform's pinned build of the core (docs/recording-format.md, "Recording and replaying").
The pins don't promise it by themselves: the builds come from different compilers (Apple
clang arm64, MinGW gcc x86_64, the NDK's clang aarch64), so each pairing is tested on real
recordings before it is relied on. Every check below replays each frame and compares its
RAM, RAM hash and frame hash (`checks_every = 1`).

| From → to | Builds | Recordings | Result |
|---|---|---|---|
| macOS arm64 → Windows x86_64 | the pinned desktop builds | P1's scripted captures: fbneo (6 games × 2 seeds, 36,000 frames each), ale (12 games), fceumm (Zanac), mednafen_pce_fast (Gunhed), genesis_plus_gx (Lightening Force, Thunder Force III), 18,000 frames each | pass (S0) |
| Windows x86_64 → macOS arm64 | the same | the 12 fbneo captures re-recorded on Windows | pass (S0) |
| macOS arm64 ↔ Android aarch64 | the android builds of cores run 47466204189 | P1's captures and human recordings, both directions (S1) | pending |

Gradius (NES) and Truxton (Mega Drive) weren't checked on Windows: their ROMs weren't on the
machine. A pass covers those cores and builds, on those games, for the frames recorded: no
desync in what the recordings exercised. It doesn't cover other games on the same core,
code paths the recordings never reached (other mappers, sound chips or modes), builds made
any other way (a new pin, NDK or compiler), or other CPUs of the same triple. A failing
core gets no android release until it is fixed and retested; the others go ahead.

## Linux builds

A Linux core needs at least the glibc of the image that built it, so the `unix` build runs on
a pinned image, never `ubuntu-latest` (26.04's glibc 2.43 made fbneo fail to load on 24.04).
It is ubuntu-24.04 (glibc 2.39, libstdc++ GLIBCXX_3.4.33), so the **glibc floor is 2.39**: the
cores load on any distribution at least that new. ubuntu-22.04 (glibc 2.35) would lower the
floor, but no build has tried it.

- `build` in `cores.lock` names the environment, `<image>/glibc-<floor>` (now
  `ubuntu-24.04/glibc-2.39`), and is part of the release tag, so changing the image publishes a
  fresh release on the next cores run on main. It is required. The workflow fails when its
  `unix` image or `GLIBC_FLOOR` differs from it, so the three move together. So does the
  base image of the receiver's container (`docker/receiver/Dockerfile`), which loads these builds.
- `scripts/check-glibc.sh <glibc floor> <GLIBCXX floor> <core.so>...` runs in the `build` job
  before the upload. It lists each core's undefined symbols with `objdump -T` and fails on a
  `GLIBC_` or `GLIBCXX_` version above its floor, and also on a missing file, a missing or
  failing objdump, or a library with no `GLIBC_` symbols (`scripts/test-check-glibc.sh`
  tests each in CI). It doesn't see other `NEEDED` libraries.
- The `check` job loads the Linux builds on ubuntu-24.04, the floor image, so a load there
  catches what the script doesn't.

## Android builds

`platform` `android` cross-builds each core for `aarch64-linux-android` (arm64-v8a) with the
Android NDK's clang, so that a phone runs the same emulation as the pinned desktop builds.
`.github/actions/android-ndk` is the one place the NDK (r27d, 27.3.13750724, the LTS and the
ubuntu image's default, LLVM 18) and the minimum API level (26) are pinned: it installs that
NDK with the runner's `sdkmanager` if the image lacks it and exports `ANDROID_NDK_HOME` and
`ANDROID_API_LEVEL`, which the script requires. Bumping either changes how the cores are
built, like a toolchain change on the other platforms.

- The Makefile cores build with their desktop Makefile as `platform=unix`, not upstream's
  `jni/Android.mk` routes, so they get the desktop builds' sources, defines and optimization
  flags (FBNeo keeps `FASTMATH=1`, and nothing overrides `-ffp-contract`). `CC`, `CXX` and `AR`
  are the NDK's `aarch64-linux-android26-clang(++)` and `llvm-ar`. Compared with `make -n`
  for `osx`, every core compiles the same files with the same flags apart from the compiler,
  the target and the items here, and links with the unix linker flags (`-shared`, a version
  script, `-Wl,--no-undefined`); PCE Fast also drops its macOS-only `-stdlib=libc++`,
  `-mmacosx-version-min=10.7` and the `fdopen` fix.
- `-fsigned-char` in `CFLAGS` and `CXXFLAGS`: plain `char` is signed on Apple arm64 but
  unsigned on Android, and the macOS builds are the reference.
- The Makefiles link `-lpthread` (FBNeo) and `-lrt` (PCE Fast) for unix, which bionic doesn't
  have (libc holds both): the script satisfies them with empty archives in
  `<out_dir>/android-stubs`. libc++ is linked statically (`-static-libstdc++`), so a core
  needs no `libc++_shared.so` beside it.
- PCE Fast and Genesis Plus GX turn `HAVE_CDROM` on when the build machine's `uname -s` is
  Linux; the script pins it off, the value the osx builds get.
- FBNeo's ARM code (the Cyclone 68000 core, NEON flags) is only for the 32-bit `armv*`
  platforms, so it stays off, as on macOS.
- `ale`: CMake with the NDK's toolchain file (`ANDROID_ABI=arm64-v8a`, `ANDROID_STL=c++_static`)
  instead of vcpkg, and the sysroot's zlib (`libz.so` is an Android system library). The
  toolchain file ignores `CFLAGS` and `CXXFLAGS` in the environment, so the script passes
  them as `CMAKE_C_FLAGS` and `CMAKE_CXX_FLAGS`. It
  prints the emulator's compile command (`compile_commands.json`; the toolchain file's flags
  aren't in `CMakeCache.txt`) into the build log and fails if it lacks `-fsigned-char`.
  The toolchain file also adds `-g`, `-fstack-protector-strong`, `-D_FORTIFY_SOURCE=2`,
  `-ffunction-sections`, `-fdata-sections` and `-funwind-tables`; none changes floating-point
  semantics. Because of `-g` the library carries debug info and the runner's build paths, so
  its hash depends on the checkout path as well as the source.

No runner can load an aarch64 Android library, so `gth cores check` skips these builds, and
the script checks each one itself after the build: it must be an AArch64 ELF whose `NEEDED`
entries (`llvm-readelf -d`) are only `libc.so`, `libm.so`, `libdl.so`, `liblog.so` or
`libz.so`, and the file must contain the lock's `library_version` (`LIBRARY_VERSION`, which
the workflow passes from `gth cores plan`). FBNeo formats its version at run time from its
build number, so only its last two words (`GIT_DATE` and the commit) are checked.

They run on ubuntu-latest, unlike the unix builds: the NDK is pinned and has its own sysroot,
so the image's glibc doesn't reach the cores. The android builds are uploaded as
`core-aarch64-linux-android-<name>`, and those of a run that passed on the phone become the
android releases, core by core ("The android releases"). The NDK and API level are pinned
twice, in the action and as cores.lock's `android_build` (which the `android` job checks
against the action), so bump them together. They are in every android tag, so a bump
needs new android releases: clear every core's `aarch64-linux-android` hash in the same
change, then test and publish each core again. They aren't in the desktop tag.

## Bumping a pin

1. Pick the commit by the rule above (for a forked core, the head of a new fork branch from it:
   Forks, above) and change its `commit` in `cores.lock`. Clear the
   core's `[cores.<name>.artifacts]` hashes (its `aarch64-linux-android` one too), which are
   for the old build. The other cores keep theirs: their tags don't cover this core.
2. Set `library_version` to what the new build reports: build it locally and run `gth cores
   check` (above), or push and read the `check` job's output, which fails and prints the
   reported version until the lock matches.
3. Update the table above, with the reason for the commit.
4. For a forked core, push its branch, then the harness's: the cores workflow fetches the
   commit, and builds the core for every platform, android included.
5. Merge; the workflow on main publishes the new tag's release. Commit its desktop hashes
   (as above) at once, keeping main's `aarch64-linux-android` lines: until then `gth cores
   fetch` is a config error for every core.
6. Test the bumped core's android build on the phone, publish it by dispatch if it passes and
   commit its android line ("The android releases"). The build can be the branch run's, tested
   before the merge, or the run's on main: the dispatch takes any cores run that built the
   pinned commit.

From step 1 until the hashes are committed, the release of the lock's desktop tag doesn't exist
(the tag covers every core's commit), so nothing can be downloaded from it. The TV player's
workflow would fail there, since its `package` job installs the player with its cores: while
`scripts/unpinned-cores.py` names a core without a Windows hash, it builds and packs but skips
the steps that install, with a notice, except on a tag, where it fails. The hash commit changes
`cores.lock`, which is in that workflow's `paths:`, so its run installs again and is the test of
the new release. A release that is missing while every hash is there still fails.

**Between steps 5 and 6 no app can be made**, and the cores workflow's `app-cores` job is red on main
to say so ("every core of the phone's app is pinned"); everything else stays green. Its log names the
core. Only the commit of the android line turns it green: finish step 6, even if nobody asked for an app.
The lock then pins no android build of the core; the old build's hash can't stay, since the pins and the
release are both the new commit's. The release workflow's dry runs accept that with a warning
naming the cores that wait, while a tagged release fails, so none ever ships without a core
(docs/android.md, "Releases"). `scripts/publish-app.sh` refuses too; an APK built by hand with
Gradle leaves the core out. Testing the branch's
build before the merge makes that window as short as two dispatches; publishing still comes
after the merge, as only main publishes.

**Recordings from an app that still has the old core need nothing.** `gth receive` finds the old
pin in `main`'s history and fetches its build from its release (docs/upload.md, "Checking"), so a
bump's order doesn't matter to it. Never delete a core release, and never rewrite `cores.lock`'s
history on `main`: recordings need both.

Unless a check of that bump says otherwise (Forks, above), a bump invalidates every savestate made
with the old build, and it always invalidates every recording: a core's savestate format and its
emulation can change between commits, so reset states (`reset.state` in `game.toml`, checked by
SHA-1) and recorded episodes no longer replay. Make new reset states,
update their SHA-1s in the games' configs and re-record what the bump affects, in the same
change. An FBNeo bump can also change the arcade sets' member lists: compare the new
driver tables with the `games/` content tables (docs/roms.md, "Content tables").

Changing how a core is built (the script, or the runner images) without changing a pin keeps
the tag, so main won't rebuild it. To publish new builds anyway, delete the tag's release
(`gh release delete <tag> --cleanup-tag`), dispatch the workflow on main and commit the new
release's desktop hashes (as above). That also invalidates savestates and recordings when the builds
differ.

## Adding a core

Add a `[cores.<name>]` entry (repository, commit, `library_version`, empty `artifacts`), a
`case` for its build in `scripts/build-core.sh` and a row in the table above, then release
it as for a bump. `<name>` is the libretro name the library is built as
(`<name>_libretro.<ext>`) and what `game.toml`'s `core` names.
