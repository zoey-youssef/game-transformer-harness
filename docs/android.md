# Android play app

The app records human play on a phone with a controller, in the same `.gthrec` format as
`gth-play` (docs/human-play.md, docs/recording-format.md), and uploads the recordings to the
Mac over the LAN, where each is replayed on the pinned desktop core before it counts
(docs/upload.md). It updates itself from there too (["Updates"](#updates)). It is a thin Kotlin
shell (`android/`) over the Rust session (`crates/gth-android`, which wraps `gth-play`'s headless
half) through JNI.

**State of this document.** The architecture, the contracts, the Rust runtime, the app and
the upload client are in place and tested on the host and in CI. What is still to
be checked on a phone is listed in the ["Device checklist"](#device-checklist) at the end, one line
per check; nothing in the code marks it.

## Architecture

```mermaid
flowchart TB
  subgraph kotlin["Kotlin (android/, UI thread)"]
    home[HomeActivity]
    play[PlayActivity]
    queue[UploadQueue]
    worker["UploadWorker (WorkManager's threads)"]
  end
  subgraph rust["Rust (crates/gth-android)"]
    library["library.rs: configs, hashes, no core (caller's thread)"]
    runtime["runtime.rs: Runtime::open (caller's thread, a worker)"]
    input[input.rs]
    game["Game loop (thread gth-game): gth_play::Session (core, recorder, rewinds)"]
    display[display.rs]
    audio[audio.rs]
    events[events.rs]
  end
  home -- Native.library --> library
  play -- Native.open --> runtime
  play -- "setSurface / clearSurface, pause / resume / rewind: commands (channel)" --> game
  play -- "key / axes / controllerAdded" --> input
  input -- atomic mask --> game
  game --> display --> window[ANativeWindow]
  game --> audio -- queue --> cpal["cpal (audio callback thread)"]
  game --> events
  events -- "Native.events (polled)" --> play
  events -- "RecordingFinished / Rewound (a complete directory on disk)" --> queue
  queue --> worker
  worker -- HTTPS --> mac["gth receive on the Mac (docs/upload.md)"]
```

- **One game, one core, one thread.** A process loads one libretro core
  (docs/architecture.md), so one game is open at a time. The game thread owns the core, the
  session, the window and the audio device; nothing else touches them.
- **Kotlin holds no game state.** It passes events in and shows what comes out. Everything a
  recording depends on (what is recorded, when it splits, what a rewind keeps) is decided in
  Rust and tested on the host.
- **Android-only code is three small islands**, behind `target_os = "android"`:
  `jni.rs`'s `android` module (the context for audio, the window from a `Surface`),
  `display::window` (the `ANativeWindow` target) and `audio`'s `device` module (cpal).
  Everything else builds and runs on every desktop target, which is how CI tests it.

### Decisions built in

| Decision | Choice | Where |
|---|---|---|
| Recording | Always, while playing. A recording starts on resume and finishes when the app goes to the background (`pause`), on close, and every 5 minutes (`SPLIT_SECONDS`), where the next starts at once from the current state. The player's own pause (a tap, L3) and a rewind keep it open (`Held`) | `runtime.rs` |
| Desync checks | Every 60 frames (`CHECKS_EVERY`), fixed, shown read-only in Settings | `config.rs` |
| Cores | Bundled in the APK: built on the Mac, or by the release workflow, which publishes it as a public release with what each core's licence asks for. CI's per-push job builds the APK without cores and uploads no APK | `android/app/build.gradle.kts`, ["Cores and licences"](#cores-and-licences), ["Releases"](#releases) |
| Player, license | Required in Settings before the first game; never defaulted | `Settings.kt`, `HomeActivity.play` |
| Rewind length | Asked per game on its first play, then stored | `HomeActivity.askRewindSeconds` |
| Screen | Portrait. The game is at the top at full width (or a whole-number scale); the bottom is free for the controller | `PlayActivity.layoutSurface`, ["Display"](#display) |
| Hotkeys | Controller buttons no game here uses: L3 pauses, R3 rewinds; a tap on the screen pauses, and a tap while paused resumes (`Tap`). Both pauses hold the recording open, so the menu's Rewind works | `bindings.rs` |
| Automatic rewind | On a lost life (docs/human-play.md, "Rewind"), only in games whose `game.toml` names `lives`: zanac, gunhed, gunbird, s1945, truxton-md, the games of `tests/pce_ram.toml` and the `atari-*` games (atari-pong's `lives` is always 0, so in practice it never does). The others (ket, bgaregga, ddp3, ddpdojblk, donkey-kong-country, f-zero, gradius-nes, lightening-force, robo-aleste, thunder-force-3, winds-of-thunder, testcore) rewind only on R3 or the menu's Rewind, and say so in a `warning` at open | `runtime.rs`, `Runtime::start` |
| Uploads | HTTPS to the paired Mac with a pinned certificate and a token; deleted on the phone only once verified | docs/upload.md |

## JNI contract

`Native.kt` declares and `crates/gth-android/src/jni.rs` exports the same functions, in the
same order. **Change `Native.kt`, `jni.rs` and this table together.**
`crates/gth-android/tests/contract.rs` fails when the two files differ in a function's
name, order, parameter names (`deviceId` is `device_id`) or types, or return type, each
Kotlin type mapped to the JNI type it crosses as (`Int` is `jint`, `String` is `JString`,
`Context` and `Surface` are `JObject`; a type it doesn't know fails the test until it is
added). It also checks the Kotlin declaration each export's doc comment quotes.

Every function throws `NativeException` (its message is for the player) and returns the
type's zero when it fails; a Rust panic is caught at the boundary and thrown the same way.

| `Native.` | Does | Blocks? | Thread |
|---|---|---|---|
| `setContext(context)` | Once per process (`GthApp`): gives the audio device the JVM and the application context | no | UI |
| `checksEvery(): Int` | The fixed desync-check interval | no | any |
| `splitSeconds(): Int` | The fixed split interval | no | any |
| `buildInfo(): String` | The harness build as JSON (`gth_build_info`) | no | any |
| `library(queryJson): String` | The game list with what each game still needs, as JSON (below) | yes: hashes ROMs and cores | worker |
| `open(configJson): Long` | Loads the game and its resume state, starts the game thread **paused**, returns the handle. Throws if a game is open | yes: finds the ROM by hash, loads the core | worker |
| `close(handle)` | Pauses, stops the thread, unloads the core. Unread events are dropped | yes | worker |
| `setSurface(handle, surface, width, height)` | Frames are shown on it from the next one (the current one at once while paused), scaled for a view of `width` x `height` pixels (`surfaceChanged`'s). Called again on every resize | no | UI |
| `clearSurface(handle)` | Releases the window | yes, until released | UI (`surfaceDestroyed`) |
| `controllerAdded(handle, deviceId, name)` | Loads the model's bindings file (writes the template if new). Throws on an invalid file | no | UI |
| `controllerRemoved(handle, deviceId)` | Releases what it held | no | UI |
| `key(handle, deviceId, keyCode, down): Boolean` | A `KeyEvent`. `false`: not consumed, Android handles it | no | UI |
| `axes(handle, deviceId, x, y, z, rz, hatX, hatY): Boolean` | A joystick `MotionEvent`'s six axes, as Android reports them (y down). `false`: unknown controller | no | UI |
| `pause(handle)` | Stops play. Returns once the recording is finished and the resume state saved | yes | UI (`onPause`) |
| `hold(handle)` | The player's pause (a tap): stops play, keeping the recording open so `rewind` works | no | UI |
| `resume(handle)` | Starts play and a recording, or goes on after a rewind or `hold` | no | UI |
| `rewind(handle)` | Rewinds the open recording and pauses. When it can't (no recording open after `pause`, rewind off, nothing to go back to), a `warning` says why | no | UI |
| `events(handle): String` | What happened since the last call, as JSON lines (below) | no | UI |

**Handles.** `open` returns a handle that every later call takes. Handles are never reused,
so a call that outlives its game (a late callback after `close`) throws instead of touching
the next game.

**`open`'s `configJson`** (`OpenConfig` in `config.rs`; built by
`StorageLayout.openConfigJson`). Every field is required; an unknown field is refused.

| Field | Meaning |
|---|---|
| `game_id` | The game's directory under `games_dir` |
| `games_dir`, `data_dir`, `rom_dir`, `lock` | As a desktop `--games-dir`, `--data-dir` (`cores/`, `system/`), `--rom-dir` and `--lock` |
| `recordings_dir` | Where recordings are written and wait for upload |
| `states_dir` | Resume states |
| `bindings_dir` | `gamepad-<name>.toml` files |
| `player`, `license` | Into every recording; empty is refused |
| `rewind_seconds` | 0 to 600; 0 turns rewinds off |

How the picture is scaled (`full_width` or `integer`) is the app's setting alone and is not
passed: the native side always posts the largest whole-number scale that fits the view it
is given (see "Display").

**`library`'s `queryJson`** (`LibraryQuery` in `library.rs`; built by
`StorageLayout.libraryQueryJson`) is `games_dir`, `data_dir`, `rom_dir`, `lock` and
`states_dir`.

**Both JSON arguments are checked across the boundary** through shared fixtures,
`android/app/src/test/resources/native/{open-config,library-query}.json`: `NativeConfigTest`
(JVM) checks `StorageLayout` builds exactly them, and `contract.rs` checks
`OpenConfig::parse` and `LibraryQuery::parse` accept them. A field added, renamed or retyped
on one side fails one of the two; change the builder, the fixture and the struct together.
It returns an array of `GameStatus` (`library.rs`, `GameStatus.kt`): `id`, `title` (the config's, or the id), `core`,
`content_file`, `has_content`, `content_dir`, `missing_parents`, `missing_bios`, `has_core`, `core_pinned`,
`has_resume`, `error`. A game is ready when it has its content, its core and nothing
missing; that is found exactly as `open` finds it, so a ready game opens.

### Events

`Native.events` returns one JSON object per line, oldest first (`events.rs`,
`NativeEvent.kt`). A `type` the app doesn't know is skipped. The Rust and Kotlin tests
assert the same literal lines, so a change on one side fails a test.

| `type` | Fields | The app |
|---|---|---|
| `video` | `width`, `height` (the shown picture, cropped and rotated), `aspect` (width / height to show it at) | lays the `SurfaceView` out |
| `paused` | `paused` | shows or hides the pause menu |
| `recording_started` | `dir` | (the REC mark) |
| `recording_finished` | `dir`: a complete recording | queues it for upload |
| `rewound` | `from`, `to` (frames), `cause` (`lives` or `manual`), `clip`: a complete recording; a `paused` follows | queues the clip; the pause menu's title says why, and the `paused` after it keeps that title (`PauseTitle.next`, tested in `PauseTitleTest`) |
| `resume_discarded` | `reason` | tells the player the game starts from the beginning |
| `stats` | `frames`, `late_frames`, `audio_underruns` since open; sent with every pause and hold | (the device checklist's numbers) |
| `warning` | `message` | shows it; play goes on |
| `fatal` | `message`: the game thread panicked and is gone. Sent once, followed by the recording's `recording_finished` when it could still be finished | shows it and closes |

## Threading

| Thread | Runs | May block on |
|---|---|---|
| UI | Activities, every `Native` call except the three slow ones, the event poll (every 100 ms while Play is shown) | `pause` and `clearSurface` only, each for less than a frame plus a recording's finish |
| `GthApp.gameWorker`, one for the process | `Native.open`, `Native.close`, in the order queued: a close queued by a screen that is going away runs before the next screen's open. Also the last step of an install, so no game opens during it (["Updates"](#updates)) | core load; up to a minute for an install |
| Home's worker | `Native.library` | file hashing |
| `gth-game` (Rust) | The game loop: one frame, then sleep until the next is due. Paused, it sleeps on its command channel and uses no CPU | nothing while running; disk when a recording starts, finishes or rewinds |
| Audio callback (cpal/AAudio) | `Queue::fill`: lock, copy, return | the queue's mutex, held by the game thread for one frame's push |
| WorkManager | `UploadWorker`, `UpdateWorker` | the network |

Rules:

- **Input never blocks a frame.** `key` and `axes` update the controllers' state under a
  mutex and publish the resulting RetroPad mask to an atomic. The game thread reads the
  atomic once at the start of each frame, and takes the mutex only between frames, to
  release everything on `pause` and `hold`.
- **Commands are handled between frames**, in order. `pause`, `clearSurface` and `close`
  wait for theirs, because their callers need the effect before they return (`onPause` may
  be the last code the process runs; `surfaceDestroyed` must not return while the window is
  in use).
- **The game thread never calls into Java.** It has no `JNIEnv`. Everything the app must
  know goes through the event queue.
- **The window belongs to the game thread** from `setSurface` until `clearSurface` returns.
- **A panic on the game thread** (in the display, audio or session code; one inside a
  libretro callback aborts the process, as on the desktop) **is caught there** and reported
  as `fatal`; the thread then
  finishes the recording and saves the resume state if it still can, and exits. After that
  `pause`, `clearSurface` and `close` return at once.
- **`pause` and `hold` release what the controllers hold** (the key-ups may never arrive) and
  keep the controllers: `controllerAdded` is needed once per connection, not after a pause.
  The game thread releases as it handles the command, never the caller before sending it: a
  frame in between would be recorded without the buttons the player held. Once that thread
  has ended nothing releases them, and nothing reads them.

## Runtime

*`crates/gth-android/src/*`. Implemented and host-tested; what is left needs the phone and is
in the ["Device checklist"](#device-checklist).*

The loop (`runtime.rs`, `Game::frame`): read the mask; `Session::run_frame` (emulate and
record); forward the session's events; take the frame's audio into the queue; show the
frame; split if due; sleep until the next frame is due (`Game::pace`).

**States** (`runtime.rs`, `State`):

| State | Frames | Recording | Left by |
|---|---|---|---|
| `Paused` (at open) | none | none open | `resume`: a new recording starts from the current state |
| `Running` | at the core's rate | open | `pause` (the app going to the background, a fold), a failed write: the recording is finished and the resume state saved. `hold` (a tap), the pause hotkey, a rewind (a death, or the hotkey or button): `Held` |
| `Held` | none | **stays open** | `resume`: goes on in the same recording. `rewind`: rewinds it and stays `Held`. `pause`: finishes it |

A rewind keeps the recording open, so a credit stays one recording across its deaths, as
on the desktop (docs/human-play.md, "Rewind"). The clip is complete on disk when `rewound`
is sent. The player's pause holds too, so the pause menu's Rewind works in games without
`lives`, where no death ever reaches `Held`; only leaving the screen finishes the recording,
since the process may then be killed. In `Paused` there is no recording to rewind, and
`rewind` says so in a `warning` rather than doing nothing.

**Splits.** Every `SPLIT_SECONDS` of frames the running recording is finished and the next
started between two frames, so they hold consecutive frames. A killed process loses at most
one split. Each recording has its own rewind ring, so the new one's starts empty: for
`rewind_seconds` after a split, a rewind reaches back only to the split, never into the
finished (maybe uploaded) recording. Decided so: about `rewind_seconds` / 300 of deaths
fall there (3 % at 10 s), and carrying the ring would make two recordings overlap.

**Pacing** is a sleep to the next frame's deadline at the core's own rate
(`av_info().fps`); more than a frame behind, the loop skips ahead and counts a late frame
rather than running frames in a burst. No frame is dropped or doubled for the display or
for audio. Open (device checklist): whether `sleep`'s jitter is visible on the
phone.

**Recording names** (`<game>-<UTC second>-<pid>-<n>`) number the process's recordings,
not the session's, so a game closed and opened again within a second never reuses a name.

**`setContext`** initialises `ndk_context` once; a second call changes nothing.

### Display

`display.rs`. The shown picture is the core's frame with the game's `crop` applied and
rotated for a vertical game, as on the desktop (docs/human-play.md, "Display"). Scaling is
shared:

1. **Rust** scales by the largest whole number that fits the view's width
   (`buffer_scale`) and posts that buffer (`Target::present`), so pixels stay sharp.
2. **Kotlin** sizes the `SurfaceView` from the `video` event (`SurfaceSize`): the full
   width at `aspect` (the default), or in integer mode the picture times the largest whole
   number that fits both ways, which is exactly the buffer Rust posts for that width;
   either is fitted by height instead when the full width would be too tall. Centred,
   always at the top, clear of the camera cutout.
3. **Android's compositor** stretches the buffer to the view: less than one whole step in
   full-width mode, nothing in integer mode.

`aspect` is the core's display aspect ratio carried through crop and rotation
(`shown_aspect`): a 4:3 game's pixels are rarely square. The crop is display-only and never
changes a recording.

Which picture the core's aspect is for isn't fixed: libretro.h calls it the "nominal aspect
ratio of game", and doesn't say whether that is the frame as drawn or the game as seen.
Most cores give the frame's, but FBNeo gives a vertical game's upright aspect while drawing
it on its side (Gunbird: 0.75 for a 320x224 frame; our host doesn't take
`RETRO_ENVIRONMENT_SET_ROTATION`, so the core never turns the frame itself). So for a game
turned by `orientation`, and only then, an aspect on the other side of 1 from the frame's
shape (below 1 for a landscape frame, above 1 for a portrait one) is taken as the turned
picture's, and its inverse as the frame's; without that, a tate game shows 4:3 instead of
3:4. An unrotated game's aspect is always the frame's: ALE draws a portrait 160x210 frame
of wide pixels and gives 4:3 for it, which the shape rule alone would misread as turned. The desktop window
(`gth-play`) doesn't use the aspect: it scales the shown pixels by a whole number, square.

### Audio

`audio.rs`. The core's samples are resampled to the device's rate with the desktop's rate
control (`gth_play::audio`), aiming to keep `TARGET_SECONDS` (50 ms) queued; the device's
callback pulls from the queue and counts what it didn't get (underruns). The device stops
while paused and the queue is cleared. A core with no sound (ALE) opens no device.

The stream is cpal's default on AAudio: AAudio's default performance mode, not
`LowLatency`. Decided: measure the latency on the phone first. cpal asks for `LowLatency`
only with its `realtime` feature, which adds a crate (`audio_thread_priority`); if the
latency is audible, that or an output written on `ndk::audio` is the follow-up.

When AAudio disconnects the stream (the route changed: headphones unplugged), the error
callback marks it lost and the game thread opens the new default device before the next
frame's sound, with one `warning` saying how it went. When that open fails (the route may
still be switching), play goes on silently and the next resume tries once more; there is no
retry loop.
`stats`' `audio_underruns` adds up every device's.

### Bindings

`bindings.rs`, `keys.rs`. One `gamepad-<name>.toml` per controller model in the bindings
directory, the desktop's file (docs/human-play.md, "Bindings") with Android's `KeyEvent`
names (`BUTTON_A`, `DPAD_UP`, ...) and a `[hotkeys]` table (`pause`, `rewind`). It is
written from a commented template the first time a model connects. `deadzone`,
`diagonal_degrees` and `sticks` are required, as on the desktop.

A d-pad works whether the controller reports it as keys (`DPAD_*`) or as hat axes; both
and the sticks are OR-ed into one mask and opposite directions cancel. Android's y axes
point down; Rust flips them (Kotlin passes what Android reports). A hotkey can't share a
button with another hotkey or a RetroPad button, never reaches the core, and fires once per
press. Edit a file with `adb shell run-as io.github.zoeyyoussef.gth` (a debug build).

### Resume

`resume.rs`. On every pause and on close, the core's savestate is saved to
`states/<game>.resume` with `<game>.resume.toml` (the core's `library_version`, the file's
SHA-256, the time). `open` loads it before any recording starts. A state from another core
version, a damaged file or one the core refuses is deleted, the core is reset, and
`resume_discarded` says why. It is derived from the ROM, so it never leaves the phone, and
it is not part of any recording: every recording starts from its own savestate, so a lost
resume state costs the player their place, never data.

## Screens

*`android/`. The navigation and data flow below are implemented; the looks and the device
behaviour are in the ["Device checklist"](#device-checklist).*

| Screen | Shows | Does |
|---|---|---|
| Home (`HomeActivity`) | The app's update and the games on their way, if any (["Updates"](#updates)), "Continue <last game>" (games go by their config's `title`; the screens that only know an id ask `Titles`, which Home fills), the upload count, every game in a collapsible category per platform (`Library.categories`: the platform comes from the config's core, `Library.platform`, one line per core; a core without one is listed under its own name, a config that didn't load under "Other"; categories by name), each game with its screenshot (a grey box until it has one) and its name or what it lacks (ready games first, each group by title); which categories are collapsed is kept in the settings (`CollapseState`). Then one selectable `adb push` line per missing ROM, parent set or BIOS file, with the phone's real paths (`Library`). The test core's game shows only in a debuggable build that bundles it | Starts a game (a tap on its row); first sends the player to Settings if player or license is empty, and asks the game's rewind length if it was never chosen |
| Play (`PlayActivity`) | Full screen (the bars come back for a moment on a swipe from the edge). The game at the top, below the camera cutout; a red "REC" mark while a recording is open; the pause menu (Resume, Rewind, Start over, Quit) over the top of the picture, a title over one row of buttons on a light scrim (about 100 dp tall, so most of the frozen frame stays visible), so it stays in sight with the controller clipped to the phone's lower half (in a tate game too, whose picture may reach the bottom) | A tap outside the menu pauses a running game (`hold`) and resumes a paused one (`resume`, as the menu's Resume), but not while a dialog (Start over's confirmation, an error) is open; the menu takes its own touches, so a tap between its buttons does nothing (`Tap`). Passes the surface, keys, axes and lifecycle to `Native`; reacts to events. A controller that changes its name under the same id is removed and added again (its bindings go by name). `stats` events go to logcat (`adb logcat -s gth`). Takes the game's screenshot for Home once ("File layout", Screenshots). Start over (after the same confirmation as Settings', `StartOver`): `pause` finishes the recording and queues it, `close`, the resume state is deleted on `GthApp.gameWorker`, and a fresh Play screen opens the game at its beginning and records again |
| Settings (`SettingsActivity`) | Player, license, scaling, each played game's rewind length, "Start <game> over" for each game with a resume state, the fixed recording constants, the pairing, the receiver's address | Saves them; an address typed for the receiver is tried before any other, at once (docs/upload.md, "Moving the receiver"); a rewind length change is kept at once and applies from the game's next open; starting over (after a confirmation, `StartOver`) deletes `states/<id>.resume` and its `.resume.toml` on `GthApp.gameWorker`, so never while the game is open |
| About (`AboutActivity`) | The build, the cores in it, each pinned core's licence and source link (cores.lock's repo at its commit), and the notices: the harness's MIT `LICENSE` and the cores' files in `assets/licences/` | |

**Lifecycle.** `onPause` calls `Native.pause` first, which returns only when the recording
and the resume state are on disk, then queues what finished. Coming back never resumes by
itself: the player presses Resume, taps the screen or presses the pause hotkey. The game runs only while the
screen is in front: a load that finishes while the app is in the background stays paused,
and one that finishes after the player quit is closed at once. Quitting queues the close
in `onPause` (`onDestroy` can come after the next game's screen has started), on the one
worker every open also runs on, so the next open always finds the core unloaded. Folding or unfolding the phone pauses the game: with `configChanges` set it arrives in
`onConfigurationChanged` without `onPause`, and any change of the screen's size pauses (a
multi-window resize too); the picture is then laid out for the new size.

**Checked on the phone only** (the [device checklist](#device-checklist)): both
scale modes with a 4:3 and a tate game, the cutout and the swipe-in bars, a fold mid-game,
the controller's mode switch, the first core load (`Storage.linkCores`), the cold-start
time.

### File layout

`StorageLayout.kt` names it (plain Kotlin, so the JVM tests can build it) and `Storage.kt`
makes it:

```
<filesDir>/                            app-internal
  games/<id>/game.toml                 from the APK's assets, copied on install or update
  cores.lock                           likewise
  data/cores/<core>_libretro.so        symlinks to the cores bundled in the APK
  data/system                          symlink to the external system/
  recordings/<name>.gthrec/            until the Mac reports them verified
  states/<id>.resume, <id>.resume.toml
  bindings/gamepad-<name>.toml
  screenshots/<id>.png                 Home's picture of the game, taken on the phone
  update/                              the app's next version ("Updates")
  received.json                        which ROM and BIOS files the app wrote itself ("Games from the receiver")
  pairing.json                         written by `gth receive pair --adb`
/sdcard/Android/data/io.github.zoeyyoussef.gth/files/    adb pushes here, no permission needed
  roms/                                the user's ROMs (found by hash, any names)
  roms/received/<id>/                  what came from the paired receiver for a game
  system/                              BIOS files, by game.toml's names
  incoming/                            downloads that aren't whole yet
```

ROMs and BIOS files get there by the user's hand (`adb push`) or from the user's own receiver
(["Games from the receiver"](#games-from-the-receiver)), never from CI, a release or a worker
(docs/roms.md).

**Screenshots.** Play takes one per game, the first time 20 seconds of play pass without a
pause (past the title screens; a pause restarts the wait): `PixelCopy` of the
`SurfaceView`, so only the game's picture, not the menu or the REC mark, scaled to 480
pixels wide and written through a `.part` file on a worker; any failure there (out of
memory too) is logged and skipped, never fatal. Home decodes each one subsampled to its
box. It is derived from the ROM, so
like the resume states it never leaves the phone: no game image is ever committed, bundled
in the APK or downloaded. To retake one, delete it
(`adb shell run-as io.github.zoeyyoussef.gth rm files/screenshots/<id>.png`, a debug
build) and play 20 seconds.

## Building

- **CI** (`.github/workflows/ci.yml`): job `android` installs the pinned NDK
  (`.github/actions/android-ndk`), runs clippy on `gth-android` for
  `aarch64-linux-android`, builds `libgth_android.so` and checks it is an arm64 ELF that
  exports the JNI functions. Job `android-app` builds the Kotlin app with Gradle
  (`assembleDebug`, lint, JVM unit tests) **without cores and without the native library**
  (`-Pgth.native=skip`), signed with a throwaway key it makes on the runner; it then checks
  that the APK holds no `.so` at all and is signed with that key, and that `bundleCores`
  refuses a core `cores.lock` doesn't pin and packages a pinned one (a throwaway lock
  pinning a dummy file). It uploads nothing: the APK is never an artifact.
- **Releases** (`.github/workflows/release.yml`): a tag `android-v<version>` builds the
  core-bundled APK, signed with the phone's key, and publishes it as a GitHub release
  (["Releases"](#releases)).
- **On the Mac**: the core-bundled APK is built and installed locally, below.
- **Checking the Android-only Rust without an NDK**: `rustup target add
  aarch64-linux-android`, then
  `CC_aarch64_linux_android=true AR_aarch64_linux_android=true cargo clippy --target aarch64-linux-android -p gth-android -- -D warnings`.
  It type-checks and lints, which needs no linker and no compiled C: the variables run `true`
  in place of the compiler the Mac lacks for that target, for the C in `zstd-sys` and
  `gth-core`. Give it its own `CARGO_TARGET_DIR`, since it holds no usable libraries.
- **JVM unit tests** (`./gradlew testDebugUnitTest`) run with `android/app` as the working
  directory: `LicencesTest` reads `../../cores.lock` and `src/main/assets/licences/` from
  there. The ones for plain-Kotlin files (no Android classes) also
  compile and run without the SDK, with Homebrew's `kotlinc` and the junit 4 jar, from that
  same directory; keep logic out of the Activities so it stays that way.

Gradle properties and tasks the app module adds (`android/app/build.gradle.kts`):

| Property | Does |
|---|---|
| `-Pgth.debugKeystore=PATH` | Signs with this key ("Signing"). Required unless `-Pgth.native=skip` |
| `-Pgth.native=skip` | No Rust: compiles the Kotlin only (CI) |
| `-Pgth.testCore=true` | Also builds `gth-testcore` and bundles it as the core `gth_testcore` (the first device check) |
| `-Pgth.coresDir=DIR` | Bundles the cores ("Cores and licences") |
| `-Pgth.versionName=MAJOR.MINOR.PATCH` | The app's version (default `0.1.0`); its versionCode is derived from it ("Releases") |

| Task | Does |
|---|---|
| `syncGthAssets` | The repo's `games/*/game.toml`, `cores.lock` and `LICENSE` into the APK's assets |
| `cargoNdk`, `nativeLibs` | `libgth_android.so` for arm64 with cargo-ndk, at API level 26 like the cores; skipped when no file under `crates/`, `Cargo.toml`, `Cargo.lock` or `rust-toolchain.toml` changed. Fails unless cargo-ndk is the pinned release (`cargoNdkVersion`, 4.1.2) |
| `checkCores`, `bundleCores` | With `-Pgth.coresDir`: refuses the directory unless it holds exactly the builds `cores.lock` pins for `aarch64-linux-android`, then packages them. Without it, the APK has no cores |

### Building on the Mac

The build needs **JDK 21** (not the Mac's default `java`) and `ANDROID_HOME` set to the SDK
(the table below has the installs; `JAVA_HOME` can also be `"$(/usr/libexec/java_home -v 21)"`). The
[device checklist](#device-checklist) is **Not yet run**: no build has been installed and
tried on a phone, so record what differs here after the first build on the Mac.

What it needs, once (sizes are approximate, on disk):

| What | Size | Install |
|---|---|---|
| JDK 21 | 0.3 GB | `brew install openjdk@21`; `export JAVA_HOME="$(brew --prefix openjdk@21)/libexec/openjdk.jdk/Contents/Home"` |
| Android command-line tools | 0.2 GB | `brew install --cask android-commandlinetools`; `export ANDROID_HOME="$(brew --prefix)/share/android-commandlinetools"` |
| Platform, build tools, adb | 0.3 GB | `sdkmanager --licenses`, then `sdkmanager "platform-tools" "platforms;android-36"` (AGP fetches its build tools itself) |
| NDK r27d, the version CI and the cores use | 2 GB | `sdkmanager "ndk;27.3.13750724"`; `export ANDROID_NDK_HOME="$ANDROID_HOME/ndk/27.3.13750724"` |
| Rust's android target | 0.1 GB | `rustup target add aarch64-linux-android` |
| cargo-ndk | small | `cargo install cargo-ndk --version 4.1.2 --locked` |
| Gradle and its caches | 1 GB | the wrapper downloads it on the first `./gradlew` (`~/.gradle`) |

Then, from `android/`, with the phone on USB and USB debugging on:

```sh
./gradlew assembleDebug -Pgth.debugKeystore="$HOME/.config/gth/android-debug.keystore" \
    -Pgth.coresDir=<dir of android core builds>      # or -Pgth.testCore=true, or both
adb install -r app/build/outputs/apk/debug/app-debug.apk
```

Put `gth.debugKeystore=/Users/<you>/.config/gth/android-debug.keystore` in
`~/.gradle/gradle.properties` to leave it off the command line: an absolute path, since
Gradle doesn't expand `~` or `$HOME` there. `adb install -r` updates the app in place and keeps its files (recordings, resume
states, settings); a key mismatch makes it fail instead, and the fix is never an uninstall
while recordings wait for upload. Once the phone has a release, a local build of a lower
version (the default `0.1.0`, say) is a downgrade, which `adb install -r` refuses
(`INSTALL_FAILED_VERSION_DOWNGRADE`): add `-d` (allowed, since the app is a debug build, and
it keeps the files too), or build with `-Pgth.versionName` above the release. Keep Gradle under the Mac's 6 GB cap
(`gradle.properties` sets the daemon's heap) and don't run it beside another heavy build.

### Cores and licences

No core binary is in git or in any CI artifact. `-Pgth.coresDir=DIR` names a directory of
the android core builds, named as the release assets
(`<name>_libretro.aarch64-linux-android.so`, docs/cores.md) or as in a data directory
(`<name>_libretro.so`): `gth cores fetch data --target aarch64-linux-android` lays out the
android builds the lock pins in `data/cores/aarch64-linux-android/` (docs/cores.md,
"Fetching"), so a core not yet pinned for the phone is left out of the APK. Add `--for-games games`
to fail instead when a game needs it, as `scripts/publish-app.sh` does.
`checkCores` refuses it unless it holds exactly one file for each
core `cores.lock` pins for `aarch64-linux-android`, each with the pinned SHA-256, and
nothing else; `bundleCores` then packages them as `lib<name>_libretro.so`. The installer
extracts them, and `Storage.linkCores` links them to where the Rust side looks
(`data/cores/`). The test core (`-Pgth.testCore=true`) is built from this repo and is not in
`cores.lock`; a recording made with it is unpinned (`core_pinned`), as on the desktop.

A bundled APK contains GPL-2.0 cores (mednafen_pce_fast, fceumm, ALE) and non-commercial ones
(FBNeo, Genesis Plus GX, Snes9x). The release workflow publishes one as a public release of this
repo (["Releases"](#releases)), doing what each licence asks of a redistribution, and refusing to
publish when any of it is missing:

| Licence asks | Cores | How a release does it, and what checks it |
|---|---|---|
| The licence text with the binary (GPL-2.0 §1; FBNeo: "include, verbatim, the full text"; Genesis Plus GX: the notice "in the documentation"; Snes9x: "this license information and copyright notice appear with all copies") | all | The APK's `assets/licences/` (About shows them) and the release's `LICENCE-*.txt`. The `sources` job compares each notice byte for byte with the licence file at the pinned commit (ALE's `LICENSE.md` is the same GPL-2.0 in Markdown: checked to be GPL-2.0) |
| The complete corresponding source (GPL-2.0 §3(a)), modifications made public (FBNeo), the complete source of a modified build (Genesis Plus GX), the source of the NTSC filter Snes9x links (LGPL) | all | `<core>-<commit12>-source.tar.gz`: `git archive` of the pinned commit, checked to be that commit and to have no submodules it would miss (Snes9x's six, named in the job, are only for its desktop programs: the core builds without them); with `game-transformer-harness-<version>-source.tar.gz`, this repo at the tag, whose `scripts/build-core.sh` builds each core from its pin unpatched |
| Not sold, rented, or used commercially or for profit | FBNeo, Genesis Plus GX, Snes9x | Free of charge, said in the notes. The app has no ads, purchases or paid features |
| No asking for donations in a project using its code | FBNeo | No funding file or donation link: the `sources` job fails on a `FUNDING.yml` here or in the owner's `.github` repo, or a Patreon, Ko-fi, PayPal, Buy Me a Coffee, GitHub Sponsors, Open Collective or Liberapay link in this repo. The core forks are out of its scope: a funding file they inherit is their upstream's own (ALE's fork has Farama's `FUNDING.yml`), not this project asking, and FBNeo's clause binds the project using its code, this one |
| No ROM images | FBNeo (and every release) | The APK check and a scan of every source archive for files named like a ROM, disc image or savestate (`ALE`'s `tests/resources/random.bin` and FBNeo's `src/dep/mingw/dxsdk.7z` are listed by name, after checking) |

The release notes list each core, its licence, its source archive, the fork and commit it is
built from and its upstream, and quote FBNeo's licence in full. FBNeo's licence also makes
it subject to the MAME licence it links to (MAME's `docs/mamelicense.txt` at `5cef4e1f9101`):
the same terms as Genesis Plus GX's (not sold or used commercially, complete source for a
modified build, its notice with the distribution), met the same way; the release attaches
that text as `LICENCE-mame.txt`, downloaded and checked against its SHA-256. The app's About
doesn't show it yet (a follow-up for the notices' owner).

The notices in `android/app/src/main/assets/licences/` are byte-for-byte copies of each core's
licence file at its pinned commit (GPL-2.0 from fceumm's `Copying` and mednafen_pce_fast's
`COPYING`, used for ALE too; FBNeo's `src/license.txt`, which mixes UTF-8 and Latin-1, so About
shows two of its copyright signs as replacement characters; Genesis Plus GX's `LICENSE.txt`;
Snes9x's `LICENSE`). Copy them with `git show <commit>:<path>`, not through the GitHub API, which
re-encodes. `Licences.byCore` maps each core to one, and release.yml's licence table maps the
same plus each core's licence file and upstream. Adding a core to `cores.lock` fails
`LicencesTest` until it has a notice, and a release until it has a row; bumping a pin fails the
release if its licence file changed, until the notice is recopied.

A recording keeps `[core.lock]` only when the loaded core is the build `cores.lock` pins
for `aarch64-linux-android` (`core_pinned` in the game list).

### Signing

Every build that can go on the phone is signed with one stable key,
`-Pgth.debugKeystore=PATH`, so each install updates the app in place: a build signed with
another key can only be installed after an uninstall, which deletes the recordings still
waiting for upload. The build refuses to start without it (unless `-Pgth.native=skip`),
rather than fall back to the key Android's tools make in `~/.android`, which is made anew,
silently, whenever it is missing (a new Mac, a cleared home directory).

It is a debug key in the standard format (alias `androiddebugkey`, passwords `android`):
the passwords are well known, so the file itself is what matters. It signs the releases too
(["Releases"](#releases)), so treat it as a secret: anyone with it could sign an APK the phone
would accept as an update. It lives on the Mac and, base64-encoded, in the repository secret
`GTH_ANDROID_KEYSTORE_B64`; nowhere else. Make it once and back it up beside the Mac's other
keys:

```sh
mkdir -p ~/.config/gth
keytool -genkeypair -keystore ~/.config/gth/android-debug.keystore \
    -storepass android -keypass android -alias androiddebugkey \
    -keyalg RSA -keysize 2048 -validity 10000 -dname "CN=gth debug"
```

CI's per-push job, and the release workflow's dry runs, sign with a throwaway key of the
same format made on the runner, and need no secret: their APKs are discarded. A release is
signed with this key, from the secret.

### Releases

A public GitHub release of this repo, which a phone can install without a cable. The receiver on
the LAN offers its own builds instead (["Updates"](#updates)).
`.github/workflows/release.yml`:

```mermaid
flowchart LR
  tag["owner pushes tag android-v1.2.3"] --> plan["plan: versionCode 1002003, above every other android-v tag"]
  plan --> apk["apk: libgth_android.so (cargo-ndk), gth cores fetch --target aarch64-linux-android, Gradle assembleDebug signed from GTH_ANDROID_KEYSTORE_B64, APK check"]
  plan --> sources["sources: each core's source at its pin, this repo's, licence and no-ROM and no-donation checks"]
  apk --> publish["publish: release android-v1.2.3, only if every file is there"]
  sources --> publish
```

- **Version.** The tag names it: `android-v<MAJOR.MINOR.PATCH>` builds with
  `-Pgth.versionName=MAJOR.MINOR.PATCH`, and Gradle derives versionCode =
  MAJOR × 1 000 000 + MINOR × 1 000 + PATCH (`versionCodeOf` in
  `android/app/build.gradle.kts`; MINOR and PATCH under 1000, MAJOR under 2000). Nothing is
  edited by hand, and a rebuild of a tag gives the same code. The workflow refuses a tag
  whose code isn't above every other `android-v*` tag's, since the phone refuses a
  downgrade, and checks the APK carries the code and name the tag gives.
- **What the APK packs**, checked before anything is published: `libgth_android.so`, exactly
  the core builds `cores.lock` pins for `aarch64-linux-android` (fetched from their releases
  and checked against the pins, then again by `checkCores`), assets limited to
  `games/*/game.toml`, `cores.lock`, `LICENSE` and `licences/*.txt`, the code and AndroidX's
  resources (its only images are AndroidX's notification icons, listed by name), and no
  file named like a ROM or a savestate. The check is an allow-list: every file in the APK
  must match one of its patterns (no `res/raw`, only metadata in `META-INF/`). No ROM, BIOS, savestate or game image is ever in it:
  screenshots and resume states are made on the phone and stay there. A new kind of file
  fails the check until the workflow lists it.
- **What a release holds**, and nothing else (`publish` checks the list):
  `gth-<version>.apk`; `<core>-<commit12>-source.tar.gz` for each bundled core and
  `game-transformer-harness-<version>-source.tar.gz`; `LICENCE-GPL-2.0.txt`,
  `LICENCE-fbneo.txt`, `LICENCE-genesis_plus_gx.txt`, `LICENCE-mame.txt` (with FBNeo);
  `SHA256SUMS`; and notes listing each
  core's licence, source, commit and upstream, with FBNeo's licence in full (["Cores and
  licences"](#cores-and-licences)).
- **Who can release.** Only tags pushed by the repo's owner; another actor's tag fails in
  `plan`. `apk` and `sources` run with a read-only token and without the checkout's
  credentials; only `publish`, which runs no build, can write. Their outputs pass to it as
  Actions artifacts kept a day.
- **Signing.** The APK must be signed with the key the phone's app has (["Signing"](#signing)),
  checked by comparing the APK's certificate with the key's. The secret is set once, by the
  user, from the Mac:
  `base64 -i ~/.config/gth/android-debug.keystore | gh secret set GTH_ANDROID_KEYSTORE_B64 -R zoey-youssef/game-transformer-harness`.
  Without it a release fails at its first step. A release is a debug build
  (`assembleDebug`): the phone's app is signed with that stable debug key, and `adb install
  -d` can downgrade it. The cost: it is debuggable, so anyone with adb on the unlocked phone
  can `run-as` the app and read its recordings and settings.
- **Cutting one**, from an up-to-date main whose CI is green:
  `git tag android-v<version> origin/main && git push origin android-v<version>` (over
  ssh). The release appears under the repo's Releases when the workflow finishes. A failed
  run can be rerun; a release that exists already gets its files and notes replaced.
- **Dry runs.** A branch push that changes what the release reads (`release.yml`, the
  android-ndk and harness actions, the Gradle build files or wrapper, the licence notices, `cores.lock`)
  runs `apk` and `sources` with the default version, a throwaway key and no secrets, and
  publishes nothing; so does a manual dispatch (`gh workflow run release.yml --ref
  <branch>`). A dry run passes, with a warning, while a bumped core waits for its phone test and
  `cores.lock` pins no android build of it (docs/cores.md, "Bumping a pin"); a tag fails until
  every core in the licence table has one. Other pushes stop after the few-second `plan` job.
- **Installing on the phone.** Open
  `https://github.com/zoey-youssef/game-transformer-harness/releases` in the phone's
  browser, tap `gth-<version>.apk` under the release, and open the download. The first time,
  Android asks to allow installs from the browser ("Install unknown apps"); allow it. It then
  offers **Update**: same key and a higher versionCode, so it installs over the current app
  and keeps its recordings, resume states and settings. Play Protect may warn about an app
  from outside the Play Store; continue. If it says the app isn't compatible or conflicts
  with an installed one, the APK's key differs: don't uninstall while recordings wait for
  upload (["Signing"](#signing)).

## Upload

The protocol, pairing and security are in docs/upload.md; how the client behaves (queue,
retries, discovery, what Home and Settings show) is in its "Client" section. In the app:

- `UploadQueue.enqueue` is called for every `recording_finished` and every `rewound` clip;
  `HomeActivity` calls `UploadQueue.resumeAll` on its worker thread when it comes to the front, at
  most every 10 minutes. The
  recordings directory is the queue's truth; WorkManager only schedules.
- `UploadWorker` runs one recording through the protocol (its class comment lists the
  steps) on an unmetered network with exponential backoff, until it is safe on the Mac
  (`RecordingStatus.safe`: stored, whatever its check says later). **The phone deletes a recording
  only when the Mac reports it `verified`** (`UploadState.markVerified`), which it asks again
  whenever `resumeAll` runs. `desynced`, `unverifiable` and refused recordings stay until then or
  until the user clears them in Settings.
- `UploadWorker.step` (one pass), `UploadState` (the files below), `HttpsUploadClient` and
  `PinnedTrustManager`, `UploadText` (Home's and Settings' strings, which call the receiver "the
  server"; `UploadTextTest` looks through the sources for one that says "Mac") and `Protocol.kt` are
  pure Kotlin, tested on the JVM. `Discovery` (NsdManager) and the WorkManager glue are
  tested on the phone.
- `Protocol.kt` holds the client's constants and checks: hand-written copies of Rust's
  recording names (`gth_record::RECORDING_FILES`, ...), which `ProtocolVectorsTest.kt` checks
  against the shared vectors `src/test/resources/upload/protocol-vectors.json` that Rust and
  the Mac's tests read too (docs/upload.md, "Test vectors"). `UploadFixtureTest` checks a real
  recording made by the test core (`src/test/resources/upload/`, test data, not a ROM)
  against the key the Mac's tests use for the same files.

Beside the recordings (`UploadState`):

```
recordings/
  <name>.gthrec/            queued while it is here and complete
  <name>.gthrec.upload      {"status", "detail", "time"}: what the worker last saw
  uploads.json              {"verified", "last_contact", "last_host", "last_port",
                             "manual_host", "manual_port", "also_at",
                             "blocked", "blocked_time", "blocked_pairing"}
```

A status is a wire status or `refused`; a recording with no status file hasn't reached the
Mac yet. Status files are written whole (aside, then renamed). The verified count goes up
when a verified recording's status file is removed, after its directory is deleted, so a
pass killed half-way is finished at the next start and counted once. A `Worker` isn't
interrupted when WorkManager stops or replaces it, so a pass checks `isStopped` before every
request and records nothing once stopped; "Retry uploads now" leaves running passes alone.

## Updates

The app gets its next version from the paired receiver (docs/upload.md, "Updates and games" and
"App releases") and installs it over itself with Android's `PackageInstaller`. `update/`:

```mermaid
flowchart LR
  check["UpdateWorker: GET /app when Home shows, and when the last recording is safe"] --> part["download to <sha256>.apk.part, going on after a lost connection"]
  part --> apk["SHA-256 right: <sha256>.apk"]
  apk --> gate{"UpdateGate"}
  gate -- "held up" --> home["Home says by what"]
  gate -- "app out of sight for 5 s" --> silent["install without asking"]
  gate -- "Home's button" --> tapped["install; Android may ask"]
  silent --> replaced["ReplacedReceiver, in the new version: deletes the APK, resumes the uploads"]
  tapped --> replaced
```

- **What holds an install up** (`UpdateGate`): a game that is open, played or paused; a recording
  that isn't safe on the Mac yet; too little free space (3 times the APK and 600 MB, since Android
  refuses an install that leaves under 500 MB; the download needs the APK's size on top).
  Recordings the Mac has but didn't verify don't hold it up, and neither do the ones it refused: the
  update keeps every file of the app, and one such recording would otherwise block updates for good.
- **No game during an install.** The commit runs on `GthApp.gameWorker`, where games open and close,
  and holds it until Android answers. A game started meanwhile opens once the install has failed.
- **Who checks what.** The SHA-256 says the download is whole and is the file the receiver named.
  Android checks the signature: without this app's key ("Signing") nothing installs over it, whoever
  offers it. It also refuses a lower version. A failed or interrupted install leaves the installed
  app and its files as they were.
- **Asking.** Android installs an update without asking when the app updates itself, targets a recent
  API level, holds `UPDATE_PACKAGES_WITHOUT_USER_ACTION` and has "Install unknown apps" turned on,
  from Android 12 on. Home's button leads to that setting the first time. Until it is on, nothing
  installs by itself. Android may still ask: it does when an app was updated less than about 30
  seconds ago, and each try seems to start that time again. So the app tries a release by itself
  only once; after that Home has a button, and its tap shows Android's question.
- **The installed app must already have this.** One without it is updated by `adb install -r` or a
  GitHub release, once.
- **Cores and game settings come with the app.** While the phone and the receiver have different
  ones, the receiver checks a recording with the ones it was made with (docs/upload.md, "Checking"),
  so the order of updates doesn't matter.

`update.json` beside the download keeps the offer, the last failure of a release and whether Android
asked (`UpdateState`). `UpdateWorker.fetch`, `UpdateGate`, `UpdateState` and `UpdateText` are pure
Kotlin, tested on the JVM; `Installer` and the two broadcast receivers were run on an emulator
(Android 16).

### Publishing an update

On the Mac, from a clean checkout of main with the Python env and what
["Building on the Mac"](#building-on-the-mac) needs:

```sh
scripts/publish-app.sh 0.2.1 <releases dir> -Pgth.debugKeystore=$HOME/.config/gth/android-debug.keystore
```

It refuses a commit that isn't on origin/main, fetches the cores `cores.lock` pins for the
phone (and stops if a game's core has no build pinned there), builds the signed APK with that version, and has `gth receive publish` check it and put it in the folder.
The receiver offers it from the next request on, and the phone takes it when its app is next
opened.

For a receiver on another machine, `<releases dir>` is a folder on the Mac that holds the releases
so far, since `publish` compares the version and the signer with the newest one there. Then copy the
new `<versionCode>` folder into the receiver's own releases folder, over a network share for
example. It ignores a copy that isn't whole yet, and needs no restart. The signing key stays on the
Mac.

A bad release is replaced by a higher version: the phone refuses a lower one.

### Games from the receiver

When the app is the newest release, the same pass asks the receiver which files its games need
(`GET /games`, offered only if the user's setup says so) and downloads what the phone lacks
(`GameFetcher`). An older app updates first, since the list is the newest one's. A new game is
therefore a new app release plus its files from here, without a cable.

- **How much.** A game that needs up to 100 MB (`AUTO_BYTES`) comes by itself. A larger one (CD
  games) has a "Get" button on Home. 1 GB is always left free. Unmetered networks only.
- **Where.** Content, tracks and parent sets go to `roms/received/<id>/`, one directory a game, since
  two games may name different files alike. If only parent sets are missing, they go beside the
  content, wherever the player keeps it. BIOS files go to their paths under `system/`. The files are
  collected in `incoming/` and renamed into place once all of a game's are whole and checked.
- **The player's files are never deleted or overwritten.** A file is written where there is none, or
  over one that still has the hash of something the app wrote at that path (`received.json`), when
  the receiver has a newer one and no game is open. That is checked again just before the rename, as
  a download takes minutes. Any other file that is in the way stays, and Home names it.

`GameFetcher`, `GamesState` and `GameOffer` are pure Kotlin (`GameFetchTest`).

## Tests

| What | Where | Runs |
|---|---|---|
| Key table, bindings, pads, input, config, events, display maths, audio queue | unit tests in `crates/gth-android/src/*` | `cargo test`, every OS |
| The game thread on the test core: splits that each replay, pause making everything durable, buttons that count until `pause` or `hold` stops play, the resume state (kept, refused when stale or damaged), a rewind holding the recording open, the display target, a panic on the thread reported as `fatal` with the recording kept | `crates/gth-android/tests/testcore.rs` | `cargo test`, every OS |
| Without `lives`: a warning at open, the pause menu's Rewind after the player's pause (`hold`), and a `warning` from Rewind after `pause` or with rewind off | `crates/gth-android/tests/testcore.rs`, `without_lives_the_pause_menu_rewinds_after_the_players_pause`, `with_rewind_off_the_rewind_button_says_so` | `cargo test`, every OS |
| A rewind just after a split reaches back only to the split (the new recording's ring starts empty); the finished split is untouched and both replay | `crates/gth-android/tests/testcore.rs`, `a_rewind_after_a_split_reaches_back_only_to_the_split` | `cargo test`, every OS |
| `Native.kt` and `jni.rs` declare the same functions in the same order, with the same parameter names and types and return types; each export's doc comment quotes its Kotlin declaration | `crates/gth-android/tests/contract.rs` | `cargo test`, every OS |
| The JSON `StorageLayout` builds for `open` and `library` is the shared fixtures, and the Rust side accepts them | `android/app/src/test/.../NativeConfigTest.kt` and `crates/gth-android/tests/contract.rs` | CI job `android-app`; `cargo test`, every OS |
| The Android-only Rust compiles and lints; the library links and exports the JNI functions | CI job `android` | Linux |
| Event and game-list parsing, the upload protocol's client side | `android/app/src/test/` (JVM) | CI job `android-app` |
| An update's and a game's download, what they leave on disk, what is never touched, what Home says | `android/app/src/test/.../update/` (JVM) | CI job `android-app` |
| The upload protocol's server side | `tests/receive/` | pytest, every OS |
| The window, sound, controllers, the lifecycle, an upload | by hand on the phone, the [device checklist](#device-checklist) | the user |

Nothing here needs a ROM or a real core in CI: the test core stands in.

## Device checklist

**Not yet gone through line by line.** The app is used on a phone: games from several cores have
been played with a controller and recorded, and their uploads ended `verified`. Run each line on
the phone with the user present and replace its line with the result (latency, late frames and
underruns per core, every controller button and both d-pad forms, Continue-to-play time).

Display and runtime (`display.rs`, `runtime.rs`, `audio.rs`, `jni.rs`):

- [ ] Colours are right (R and B not swapped), with no skew from the stride and no tearing; record the time of a present (frame-run-to-present).
- [ ] A fold and an unfold, paused and playing, rescale the picture to the new width (`setSurface` arrives again and a new target sets the buffer geometry afresh).
- [ ] Late frames over 20 minutes per core: if `sleep`'s jitter shows as judder, sleep to about 1 ms before the deadline and spin the rest, or pace from Choreographer's vsync when the display's rate is a multiple of the core's (the core keeps its own rate; no frame dropped or doubled).
- [ ] Sound plays (the application context from `Native.setContext` is what stops cpal panicking), and its latency is measured on AAudio's default performance mode; if audible, enable cpal's `realtime` feature (adds `audio_thread_priority` to `Cargo.lock`) or write the output on `ndk::audio` asking for `LowLatency` (`BufferSize::Fixed` alone doesn't change the mode).
- [ ] Underruns over 20 minutes per core; tune `TARGET_SECONDS` (50 ms) down only while it stays above one frame.
- [ ] Unplug headphones mid-game, while paused and while held: the stream reopens on the new route with a warning, sound comes back on resume, and measure how long the game thread stalls on the reopen.
- [ ] ALE games (core sample rate 0) stay silent with no warning.

App (`android/`):

- [ ] First core load: with `gth-testcore` bundled as a core (`-Pgth.testCore=true`), `dlopen` through the `Storage.linkCores` symlink works on the phone's Android version and `Native.library` reports `has_core`; if not, pass `nativeLibraryDir` as the cores directory with the `lib*` names (a `core_file_prefix` field in `OpenConfig` and `LibraryQuery`, a code change).
- [ ] Continue-to-play takes under 10 s from a cold start; if `Storage.prepare` shows in it, move it off the main thread (it does work only after an install or update; otherwise it returns at once).
- [ ] Both scale modes with a 4:3 game and a tate game; in integer mode the view is exactly the posted buffer, or the compositor resamples it.
- [ ] The picture clears the camera cutout, and a swipe brings the system bars back over the game without moving it.
- [ ] A controller's mode switch (same id with a new name, or a remove and an add) leaves it working (`onInputDeviceChanged`).
- [ ] A fold mid-game pauses it and the picture is resized.
- [ ] Every controller button and both d-pad forms (keys and hat axes) reach the game.

Upload (`android/.../upload/`, with the receiver advertising):

- [ ] `Discovery.find` returns the Mac's address.
- [ ] An upload still works with mDNS blocked (discovery finding nothing).
- [x] A full upload ends `verified`.
- [ ] The phone then deletes its copy of the recording.

Updates (`android/.../update/`):

- [ ] The first update from Home's button: the "Install unknown apps" screen, then whether the phone's own protections (Play Protect, Samsung's Auto Blocker) let it through.
- [ ] The next one installs by itself a few seconds after the app leaves the screen, and the recordings, resume states and settings are still there.
- [ ] A game whose files the phone lacks arrives from the receiver and opens; a CD game after a tap on "Get".
