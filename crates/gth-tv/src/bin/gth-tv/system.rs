//! What the program asks the system for: the time, the thread's priority, that the screen
//! stays on, and when a picture reached the screen.

/// When the screen showed what.
#[derive(Debug, Clone, Copy)]
pub struct Shown {
    /// A refresh: its number and time.
    pub refresh: (u64, f64),
    /// The present on the screen, and how many refreshes before `refresh` it got there.
    pub present: u64,
    pub refreshes_ago: u32,
}

#[cfg(windows)]
pub use self::windows::*;

#[cfg(not(windows))]
pub use self::other::*;

#[cfg(windows)]
mod windows {
    use std::sync::OnceLock;

    use windows::Win32::Graphics::Dxgi::{DXGI_FRAME_STATISTICS, IDXGISwapChain3};
    use windows::Win32::System::Performance::{QueryPerformanceCounter, QueryPerformanceFrequency};
    use windows::Win32::System::Power::{
        ES_CONTINUOUS, ES_DISPLAY_REQUIRED, ES_SYSTEM_REQUIRED, SetThreadExecutionState,
    };
    use windows::Win32::System::Threading::{
        GetCurrentThread, SetThreadPriority, THREAD_PRIORITY_HIGHEST,
    };

    use super::Shown;

    fn seconds(count: i64) -> f64 {
        static FREQUENCY: OnceLock<f64> = OnceLock::new();
        let frequency = FREQUENCY.get_or_init(|| {
            let mut frequency = 0;
            // SAFETY: `frequency` is valid for the write.
            let read = unsafe { QueryPerformanceFrequency(&mut frequency) };
            read.expect("every Windows since XP has it");
            frequency as f64
        });
        count as f64 / frequency
    }

    /// Seconds on the performance counter, the clock the swap chain's times are on.
    pub fn now() -> f64 {
        let mut count = 0;
        // SAFETY: `count` is valid for the write.
        let read = unsafe { QueryPerformanceCounter(&mut count) };
        read.expect("every Windows since XP has it");
        seconds(count)
    }

    /// For the thread that plays: other programs' work waits for it, and the screen and the
    /// machine stay on while it lives, since a controller's buttons don't count as use.
    pub fn prepare_thread() {
        // SAFETY: the pseudo handle is the calling thread's, always valid.
        let raised = unsafe { SetThreadPriority(GetCurrentThread(), THREAD_PRIORITY_HIGHEST) };
        if let Err(error) = raised {
            crate::log(&format!("the thread's priority stays normal: {error}"));
        }
        // SAFETY: plain flags; the request ends with the thread.
        let before = unsafe {
            SetThreadExecutionState(ES_CONTINUOUS | ES_DISPLAY_REQUIRED | ES_SYSTEM_REQUIRED)
        };
        if before.0 == 0 {
            crate::log("the screen may turn off during play");
        }
    }

    fn swap_chain(surface: &wgpu::Surface) -> Option<IDXGISwapChain3> {
        // SAFETY: the surface isn't destroyed while the guard lives, and the swap chain is
        // only asked questions.
        unsafe { surface.as_hal::<wgpu::hal::api::Dx12>() }?.swap_chain()
    }

    /// The number of the last present.
    pub fn last_present(surface: &wgpu::Surface) -> Option<u64> {
        // SAFETY: a plain call on a live swap chain.
        let count = unsafe { swap_chain(surface)?.GetLastPresentCount() };
        Some(u64::from(count.ok()?))
    }

    /// What the screen showed last. `None` when the system can't say, as after a change of
    /// display mode.
    pub fn shown(surface: &wgpu::Surface) -> Option<Shown> {
        let mut stats = DXGI_FRAME_STATISTICS::default();
        // SAFETY: `stats` is valid for the write.
        unsafe { swap_chain(surface)?.GetFrameStatistics(&mut stats) }.ok()?;
        if stats.SyncQPCTime == 0 {
            return None; // nothing shown yet
        }
        Some(Shown {
            refresh: (
                u64::from(stats.SyncRefreshCount),
                seconds(stats.SyncQPCTime),
            ),
            present: u64::from(stats.PresentCount),
            refreshes_ago: stats
                .SyncRefreshCount
                .wrapping_sub(stats.PresentRefreshCount),
        })
    }
}

#[cfg(not(windows))]
mod other {
    use std::sync::OnceLock;
    use std::time::Instant;

    use super::Shown;

    /// Seconds since the first call.
    pub fn now() -> f64 {
        static START: OnceLock<Instant> = OnceLock::new();
        START.get_or_init(Instant::now).elapsed().as_secs_f64()
    }

    pub fn prepare_thread() {}

    pub fn last_present(_: &wgpu::Surface) -> Option<u64> {
        None
    }

    /// Frames are paced by the game's clock here.
    pub fn shown(_: &wgpu::Surface) -> Option<Shown> {
        None
    }
}
