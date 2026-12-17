//! The TV player's library (docs/tv.md): everything that decides something, without a
//! window, a device or a clock of its own. The `gth-tv` program opens the window, reads the
//! controllers and calls this with the time and the buttons held, so tests drive it the same
//! way.

pub mod app;
pub mod buttons;
pub mod controls;
pub mod cores;
pub mod drive;
pub mod games;
pub mod gpu;
pub mod lag;
pub mod mac;
pub mod pacer;
pub mod pad;
pub mod paint;
pub mod picture;
pub mod practice;
pub mod runs;
pub mod setup;
pub mod uploads;
pub mod view;
