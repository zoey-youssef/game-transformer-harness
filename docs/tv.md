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
`game.toml` uses Select or Start (`controls.rs`); the warm-up rule and a log cut short
(`runs.rs`).
