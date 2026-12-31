# The TV player (`gth-tv`)

`crates/gth-tv` plays, practises and records the games full screen on a TV with only a
controller. The TV may stand upright, so the whole picture turns, menus included. It is for
Windows; the Mac build of the same program is for checking it. Sessions, recordings and the
games' picture are `gth-play`'s library (docs/human-play.md), so its recordings are the same.

The library half decides everything and gets the time and the buttons as arguments, so the
tests drive it without a window, a controller or a clock. The program opens the window, reads
the devices and calls it.

## Its own workspace

The crate is its own cargo workspace with its own `Cargo.lock`, and the root workspace excludes
it: its GPU and text libraries would otherwise build in every `cargo test --workspace`, and
one shared lock could move versions or features of the other crates. So:

- Run cargo in `crates/gth-tv` (its output goes to `target/tv/`, by its `.cargo/config.toml`):

  ```sh
  cd crates/gth-tv
  cargo fmt --check && cargo clippy --all-targets --locked -- -D warnings && cargo test --locked
  ```

- The harness crates it uses write the recordings, so they must build from the same versions in
  both locks: `scripts/check-tv-lock.py` checks it, in CI too. When it fails after a bump in the
  root lock, run `cargo update -p <crate> --precise <version>` in `crates/gth-tv`.
- CI is `.github/workflows/tv.yml` (Windows), on pushes that change the player, a crate it
  uses, the games or the toolchain. Its macOS jobs run on the Mac before such a push, from the
  pre-push hook (docs/development.md, "Mac checks").

## The program

`src/bin/gth-tv` has two threads. The window's only passes on what happens to the window, so
nothing Windows does with it holds up a frame. The other plays: for each game frame it waits
until the pacer's time, reads the controllers, ticks the app, draws, presents and queues the
sound.

- **Presenting** (`screen.rs`): the newest picture at each refresh, never waiting and without
  tearing (DirectX 12, mailbox, two frames waiting at most). With the usual queue, a game a
  little faster than the screen would fill it and lag a whole refresh more.
- **Timing** (`system.rs`): the swap chain's statistics say which present the screen showed at
  which refresh and when. They feed `RefreshClock` and the measured lag, "Button to screen" on
  the Settings page and in the log: from reading the controller to the refresh that shows the
  frame. It leaves out the controller's own delay, the TV's and the game's. The Mac has no such
  numbers, so the game's clock paces it there.
- **Controllers** (`pads.rs`): XInput is read at the moment of the frame. gilrs, whose reading on
  Windows is up to 8 ms old, is for the controllers XInput doesn't have, and for the Mac. All
  controllers play together. One that goes away pauses the game.
- **The screen stays on** while the program runs: to Windows, a controller's buttons aren't use.
- **Keyboard**, for when a controller won't do: arrows, Z shot, X bomb, Q and W turn, Enter
  Start, Backspace Select.

```
gth-tv [--setup PATH] [--window WIDTHxHEIGHT] [--drive PATH]
```

Without `--setup` it reads `gth-tv.toml` beside the program. `gth-tv.log`, beside the setup file,
has what went wrong, the controllers, and the timing after each stretch of play. `gth-tv.lock`
keeps a second player from starting. What's wrong with the setup is shown on the screen too.

### Display mode

The program starts in the desktop's display mode. "Screen refresh" in Settings offers the other
rates the screen has at the same size: at 120 Hz a picture waits half as long as at 60. A new one
is on trial for 15 s and goes back by itself unless it's confirmed, since a TV without a picture
can't be put right with a controller. One that was kept is used from the start, if the screen still
has it. Windows goes back to the desktop's when the program ends, however it ends.

Windows is asked for the modes of the screen the window is on, and only those it would take now are
offered. If it refuses one after all, the player goes on in the mode it was in: a trial ends, and a
kept one isn't used until the next start. `system::Display` makes these calls itself, since winit
panics at a refusal and goes back on the main screen only, whichever screen was changed.

### Sound

`gth-play`'s audio device and rate control (docs/human-play.md, "Audio"), with less queued: 30 ms
at first, 10 ms more after each gap, 100 at most (`lag::Cushion`). A device that goes away, as a
TV's does when it's switched off, is opened again within 2 seconds, on another thread, so that no
frame waits for it.

## Installing

On the PC, in the player's own account, in PowerShell:

```powershell
$url = 'https://github.com/zoey-youssef/game-transformer-harness/releases/download/gth-tv-v0.1.0/install.ps1'
& ([scriptblock]::Create((Invoke-RestMethod $url)))
```

`crates/gth-tv/install.ps1` fetches the newest release and the pinned cores, checks every
SHA-256, puts both in place together or not at all, asks for the player's name and the recordings'
licence, and puts an icon on the desktop. Running it again updates; settings, recordings and ROMs
stay. "Update" in the player's Settings does that without a keyboard: the player quits, the script
that came with it installs the newest release (`-Restart`) and starts it. If that fails, the old
version starts and says why. The script's options are described in it; `-ShareWith ACCOUNT` lets
another account of the PC read and write the data.

- **`%LOCALAPPDATA%\gth-tv`** has what runs: `app\` (replaced by each update), `cores\`,
  `gth-tv.toml`, `remembered.toml` and the log. Only the player's account can write there.
- **`D:\gth-tv`** (`-Data`) has `recordings\`, `roms\`, `system\` (BIOS files) and
  `practice\`. ROMs are the player's own: nothing here contains, downloads or copies one.

`scripts/package-tv.py` makes the release's zip: the program, the game configs, `cores.lock`, the
list of core builds (`gth-tv --cores`) and the licences of everything in the program. The cores
themselves come from their own releases (docs/cores.md). CI packs it on every push, installs it,
updates it and starts it. **To release**, bump `version` in `crates/gth-tv/Cargo.toml` and push
the tag `gth-tv-v<version>` on main: the same run then publishes it.

The program isn't signed, so Windows' Smart App Control, where it's on, would block it.

## Controllers

- **Raw inputs.** A controller's buttons are kept by the system's own numbers (`pad::Input`:
  `b12` is button 12, `a3+` an end of axis 3), since in some modes a controller reports buttons
  the system has no name for. A `pad::Layout` says which RetroPad button each one presses; it
  is `gth-play`'s bindings format (docs/human-play.md, "Bindings") over these inputs.
- **In play** (`controls::PlayControls`) the core gets only the d-pad and the buttons in the
  game's `[buttons]`. Select and Start are never passed on: no game uses them in play, and both
  ways to play start after the coin.
- **The pause combination** is Select + Start. The game stops on the frame both are down, and
  the menu opens once they've been held 0.4 s; let go earlier, play goes on and the recording
  has no trace of it. No other button is delayed by it. Select pressed and released alone is
  reported apart (`Play::Select`): nothing in a run, another try in practice.
- **After a menu**, buttons still held count only once released, so confirming an item can't
  fire. Directions count at once.
- **In menus** (`controls::MenuControls`): the shot button (RetroPad B) or Start confirms, the
  bomb button (A) goes back, L and R turn the screen, held directions repeat.

### Button setup

"Buttons" in Settings asks for one press after another: shot, bomb, the third and fourth
buttons, L, R, Select and Start (`buttons::ButtonSetup`). It listens to the controller that
chose it. The d-pad's right skips a button and its left goes back, since the d-pad works without
any setup. It ends where it was opened, a paused run included. Left at the first question, with
the keyboard's X, or alone for 30 s, it changes nothing.

**A controller nobody knows opens the setup by itself** at a press in a menu: one that comes
through neither XInput nor gilrs's list of controllers. gilrs has names for its buttons too, but
guessed from their numbers, and a wrong guess could leave no way to pause. Only a new press counts,
so a device with a switch that stays on doesn't open it, and once left it isn't opened again by the
same device while another controller works. A d-pad that such a controller reports as plain buttons
isn't supported.

A layout is kept per model, its name and USB ids. Windows' XInput doesn't tell models apart, so
all of its controllers share one, `XInput`. Before any setup a controller has the Xbox layout:
A is shot, B is bomb.

## Input lag

Games run at their own speed, with no run-ahead: the picture the player reacts to is the
recording's. What the player controls is the time from reading the controller to the refresh
that shows the result, and `pacer::Pacer` keeps it short.

A game's frame rate and the screen's refresh rate are never quite the same (Gunbird's 59.3 Hz
on a 60 Hz TV). Run by the game's clock alone, a finished picture waits for the next refresh:
anything from nothing to 16.7 ms at 60 Hz, 8 on average, and the wait drifts. So:

- **Each frame is given a refresh**, one after the other, and a refresh is skipped or doubled
  only when the frame would appear more than 0.6 of a refresh from its time on the game's
  clock. The average speed is exactly the game's own, and pictures repeat only as often as the
  two rates require (every 1.4 s for Gunbird at 60 Hz).
- **It starts just before that refresh**: by the second longest work of the last 120 frames,
  plus a margin. The second longest, so that a lone hitch costs nothing after it, while work that
  comes back, such as a recording's check every 60 frames, is allowed for. The margin starts at
  2 ms, grows by 0.5 ms when a frame comes a refresh late and shrinks by 0.1 ms after 600 frames
  on time, to 1 ms at least.
- **At 120 Hz a frame may start more than a refresh early**, since it has two refreshes' time. If
  it's then quicker than that, its picture is held (`Pacer::hold_until`) so that it doesn't
  appear a refresh too soon.
- **The refresh times** come from the system's reports after presents (`RefreshClock`). A
  screen that gives none, or doesn't refresh steadily (variable refresh), is paced by the
  game's clock: on a variable-refresh screen a picture shows as soon as it's presented, so
  that is the shortest there.
- After a stall of more than 4 frames play goes on from there. A shorter one is caught up on by
  running the missed frames at once, all with nearly the same buttons, so the speed stays right.
- **Not handled:** a variable-refresh screen whose nominal rate is within a few percent of the
  game's, such as a 60 Hz mode for Gunbird. Its refreshes follow the presents closely enough to
  pass for a steady clock. In simulation that costs about 1 ms of lag and some unevenness. At 120
  Hz, the mode to prefer, it is told apart.

Against a simulated screen at 59.94 to 144 Hz, with frames that take 2 to 3 ms, the lag stays
under 5.5 ms on every frame after the first 200; by the game's clock alone it averages 9 to 12 ms at
60 Hz (`pacer.rs`'s tests). The real numbers are the program's own measurement.

## The app

`app::App` is the player: `tick` takes the time and the buttons held and moves everything one
step, `view` says which menu to show and `picture` what the game shows. In play one tick runs
one game frame; `frame_rate` says when that is.

```mermaid
stateDiagram-v2
    [*] --> FirstTurn: no turn chosen yet
    [*] --> Games
    FirstTurn --> Games
    Games --> Settings
    Settings --> Games
    Games --> Game: a game whose files are here
    Game --> Games
    Game --> Playing: Play, after a 1 s countdown
    Game --> Spots: Practice
    Spots --> Game
    Spots --> Playing: a spot, after the countdown
    Playing --> Playing: Select, in practice
    Playing --> Game: game over + 3 s
    Playing --> Paused: Select + Start, focus or controller lost
    Paused --> Playing: Continue, after the countdown
    Paused --> Game: End the run
    Paused --> Spots: End practice
    Paused --> Games
```

- **Every run is recorded**, from where an evaluation episode starts (`Session::record_run`),
  without rewinds, to 3 seconds past its game over. It goes to `<recordings>/<game id>/` and
  a line to that directory's `runs.tsv`. The pause menu can end it earlier; a run left before
  its first frame leaves nothing. A game whose end isn't known (`Session::sees_game_over`) says
  so on its page.
- **The turn is remembered** for upright and for wide games apart, since the TV stands for one
  kind and may lie for the other. The very first start asks which way is up.
- **Without the focus** (`App::set_focus`) play stops and no button counts, on a controller or
  otherwise: what is pressed then is meant for the program in front. It only pauses the run, so a
  message that takes the focus for a moment doesn't spoil the recording.
- **The list** starts on the game played last. Games' files are looked for on a thread of their
  own (hashing takes seconds); the ones that can't be played move to the end, with the reason.

### Practice

A game's page lists the hard spots to repeat, from `<practice>/<game id>/`
(`practice::spots`): `list.txt` has a name per line, and line 1's savestate is `01.state`. Copy a
new list in under another name and rename it into place, so that a half-copied one is never
read.

- **Select alone tries again** at once, without a menu or a countdown: the hands are in place.
  It takes under 8 ms with Gunbird on the M4, so no frame is lost to it.
- **Every try is recorded**, to `<recordings>/practice/<game id>/`, and names its spot
  (`[practice]`, docs/recording-format.md, "Practice"). So a try is never taken for a run, even
  when it's moved. Tries don't count as runs: they aren't in `runs.tsv` or the warm-up count.
- The countdown shows the spot: the frame run for that picture is undone before play, and is in no
  recording. A run's countdown does the same.
- A try has no end of its own. After a game over, Select starts the spot again.

### Upload

Paired with the Mac, the player sends each finished recording to `gth receive`, which replays it
there (docs/upload.md has the protocol, and the same client as the phone's app). A game's page and
Settings say how many are checked, safe there but not checked yet, on the way or in trouble, and
why they wait. These texts call the Mac "the server", wherever the receiver runs. Without a pairing
recordings just stay.

- **Nothing is sent during play**, from a run's start to its end, the pause menu included: a thread
  of its own (`uploads.rs`) works in the other menus. Once a run begins it makes no new request;
  only one already under way is finished. When the run ends it looks again, whatever it was doing.
- **A recording that can't be sent doesn't hold up the others**: one whose files can't be read, or
  that the receiver fails on (5xx). The screen says why, and it's tried again after play, or after
  30 s and then ever more rarely. When the Mac itself can't be reached, all wait, and the next
  attempt starts with another recording.
- **The recordings directory is the queue.** Every request can be repeated, so quitting or
  switching off midway loses nothing. `uploads.toml` keeps the Mac's word on each recording. What
  the Mac couldn't check or refused is asked about again at each start of the player.
- **The player's copy stays**, checked or not: the Gunbird runs so far take about 30 kB each.
- **Only the paired Mac** gets anything, the token included (`mac.rs`): TLS 1.3 to the one
  certificate the pairing names, at its address when paired or, if the router has moved it, under
  its name in `.local`.

**To pair**, on the Mac run `gth receive pair --file ~/pairing.json` (not into a checkout: it holds
the token), copy the file over ssh to the data directory on the PC (`D:\gth-tv\pairing.json`),
delete the Mac's copy, and run the installer again: it moves the file to where only the player's
account can read it.

TLS is rustls with *ring*. rustls deprecates *ring* from 0.23.48 because it has no post-quantum key
exchange. The other provider, aws-lc-rs, has it but builds a much larger C library, and recordings
on the home network don't need it. So the version stays at 0.23.47; an advisory against it means
moving to aws-lc-rs.

### Menus

The app makes a `view::View`, plain text and a chosen item; `paint.rs` draws it on the CPU, only
when it changes, as large as the canvas. The font is Atkinson Hyperlegible
(`fonts/OFL.txt`), made to be told apart when hard to see. Text is drawn with `ab_glyph`
0.2.28, not the newest: the versions of its font parser that 0.2.29 to 0.2.32 need were
withdrawn (unsound when used in a way ab_glyph's users can't), and 0.2.33 was days old.

### Files

- `gth-tv.toml` (`setup::Setup`): where games, ROMs, cores, practice lists and recordings are,
  the player's name and the recordings' licence. Every field is required; relative paths are
  from the file. The installer writes it once. Only `jobs` (`-Jobs`) may be left out: a directory
  with one directory per long job running on the computer, such as training. While there's one, a
  game's page warns that play may stutter; nothing is stopped.
- `controllers.toml` beside it (`buttons::Layouts`): the layouts set up, by model.
- `pairing.json` beside it: the pairing with the Mac, whose token is a secret. `uploads.toml`: the
  Mac's word on each recording.
- `remembered.toml` beside it (`setup::Remembered`): what was chosen on the screen. The program
  writes it; a broken one is as good as none.

## Drawing

wgpu draws two layers on black (`gpu.rs`, `layers.wgsl`): the game's picture and, over it, the
menu's, which has transparency. Both are placed on the *canvas*, the screen as the player sees
it, and the shader turns the canvas onto the panel by 0, 90, 180 or 270 degrees
(`picture::Turn`, clockwise). Nothing else knows about the turn.

- **Size** (`picture::Size`): by default the largest whole number of times the game's own size,
  so every pixel is equally large (Gunbird is 9 times on an upright 4K screen, 2016 x 2880). The
  other choice fills the canvas in one direction.
- **Sharp at any size.** A screen pixel between two of the game's mixes them; all others are
  flat. At a whole size there are none between, so the picture is exact.
- **Colours are untouched**: the surface isn't an sRGB one, and the game's bytes go to it as they
  are.

## Warm-up

The first runs of a session are warm-up: imitation training leaves them out. The player shows
where the next run stands (`runs::standing`), by the training set's rule, per game:

- a session starts after a break of an hour or more, from one run's end to the next one's
  start;
- its first 3 runs are warm-up, and the time recorded after them counts;
- a run without any input counts for nothing;
- if the PC's clock was an hour or more ahead and has been put right, that starts a session too.

It reads the game's `runs.tsv` (start, end, frames, played or idle, recording name), which gets
a line per finished run. It's a log for the screen only: no recording is marked or deleted by
it, and it outlives recordings that were moved away.

## Tests

Unit tests beside the code: the raw inputs' text form and the XInput mapping (`pad.rs`); the
combination at several timings and orders, presses held across a menu, and that no `game.toml`
uses Select or Start (`controls.rs`); the pacer against a simulated screen: lag, average speed,
repeated pictures, misses, stalls and variable refresh (`pacer.rs`); the warm-up rule and a log
cut short (`runs.rs`); the button setup and its file (`buttons.rs`); the upload
against a receiver in memory (`uploads.rs`).

`tests/gpu.rs` draws off screen on the real GPU, with wgpu's validation on, and compares every
pixel with the picture worked out on the CPU, for all four turns, several screens and the menu
over the game. Without a GPU it passes without running, except with `GTH_TV_REQUIRE_GPU` set, as
in CI.

`tests/app.rs` plays the whole app on the test core: the first start, a run to its game over and
its recording replayed, the pause menu, runs left or stopped midway, practice tries, a game
without its ROM, recordings that can't be written, the settings, a display mode on trial or refused,
uploads that wait for a run to end, and an unknown controller set up on the screen.

`tests/upload.rs` uploads to the real receiver, which `scripts/upload-join.sh --tv` starts; the
Mac's pre-push hook runs it (docs/development.md, "Mac checks").

`tests/program.rs` runs the real program in a window, with its buttons from a file (`--drive`,
`drive.rs`), and replays the recording it made. It opens a window, so it runs only with
`GTH_TV_RUN_PROGRAM` set, as on Windows in CI.
