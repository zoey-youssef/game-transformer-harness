//! gth-play's headless half (docs/human-play.md): masks from controllers, bindings files,
//! the play session and its recordings, the display transform, latency probes and the
//! headless smoke, and the verify and rerecord behind `gth-verify`. The `gth-play` binary
//! adds the window and controllers; only it and this crate's `desktop` and `sound` features
//! (the keyboard and gilrs bindings; the audio device) depend on windowing, audio or input
//! libraries, so without them the library builds for any target (docs/human-play.md, "Feature
//! gate"). gth-core stays headless.

pub mod args;
pub mod audio;
pub mod bindings;
pub mod display;
pub mod game;
pub mod input;
pub mod latency;
pub mod session;
pub mod smoke;
#[cfg(feature = "sound")]
pub mod sound;
