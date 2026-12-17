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
- CI is `.github/workflows/tv.yml` (Windows and macOS), on pushes that change the player, a
  crate it uses, the games or the toolchain.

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
  reported apart (`Play::Select`).
- **After a menu**, buttons still held count only once released, so confirming an item can't
  fire. Directions count at once.
- **In menus** (`controls::MenuControls`): the shot button (RetroPad B) or Start confirms, the
  bomb button (A) goes back, L and R turn the screen, held directions repeat.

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
combination at several timings and orders, presses held across a menu, and that no
`game.toml` uses Select or Start (`controls.rs`); the pacer against a simulated screen: lag,
average speed, repeated pictures, misses, stalls and variable refresh (`pacer.rs`); the warm-up rule and a log cut short
(`runs.rs`).

`tests/gpu.rs` draws off screen on the real GPU, with wgpu's validation on, and compares every
pixel with the picture worked out on the CPU, for all four turns, several screens and the menu
over the game. Without a GPU it passes without running, except with `GTH_TV_REQUIRE_GPU` set, as
in CI.
