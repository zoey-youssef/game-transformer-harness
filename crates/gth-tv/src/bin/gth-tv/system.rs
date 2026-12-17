//! What the program asks the system for: the time, the thread's priority, that the screen
//! stays on, its display modes, and when a picture reached it.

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
    use std::fmt;
    use std::sync::OnceLock;

    use gth_tv::setup::Mode;
    use windows::Win32::Graphics::Dxgi::{DXGI_FRAME_STATISTICS, IDXGISwapChain3};
    use windows::Win32::Graphics::Gdi::{
        CDS_FULLSCREEN, CDS_TEST, CDS_TYPE, ChangeDisplaySettingsExW, DEVMODEW,
        DISP_CHANGE_SUCCESSFUL, ENUM_CURRENT_SETTINGS, ENUM_DISPLAY_SETTINGS_FLAGS,
        ENUM_DISPLAY_SETTINGS_MODE, EnumDisplaySettingsExW, GetMonitorInfoW, HMONITOR,
        MONITORINFOEXW,
    };
    use windows::Win32::System::Performance::{QueryPerformanceCounter, QueryPerformanceFrequency};
    use windows::Win32::System::Power::{
        ES_CONTINUOUS, ES_DISPLAY_REQUIRED, ES_SYSTEM_REQUIRED, SetThreadExecutionState,
    };
    use windows::Win32::System::Threading::{
        GetCurrentThread, SetThreadPriority, THREAD_PRIORITY_HIGHEST,
    };
    use windows::core::PCWSTR;
    use winit::platform::windows::MonitorHandleExtWindows;
    use winit::window::Window;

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

    /// A screen, by the name Windows gives its output, such as `\\.\DISPLAY1`.
    #[derive(Clone, PartialEq, Eq)]
    pub struct Display([u16; 32]);

    impl fmt::Display for Display {
        fn fmt(&self, f: &mut fmt::Formatter) -> fmt::Result {
            let end = self.0.iter().position(|unit| *unit == 0).unwrap_or(32);
            f.write_str(&String::from_utf16_lossy(&self.0[..end]))
        }
    }

    impl Display {
        /// The one the window is on.
        pub fn of(window: &Window) -> Option<Display> {
            let monitor = HMONITOR(window.current_monitor()?.hmonitor() as *mut _);
            let mut info = MONITORINFOEXW::default();
            info.monitorInfo.cbSize = size_of::<MONITORINFOEXW>() as u32;
            // SAFETY: `info` is valid for the write of the size it says; a monitor that has
            // gone fails the call.
            let read = unsafe { GetMonitorInfoW(monitor, (&raw mut info).cast()) };
            read.as_bool().then_some(Display(info.szDevice))
        }

        fn name(&self) -> PCWSTR {
            PCWSTR(self.0.as_ptr())
        }

        fn settings(&self, number: ENUM_DISPLAY_SETTINGS_MODE) -> Option<DEVMODEW> {
            let mut settings = DEVMODEW {
                dmSize: size_of::<DEVMODEW>() as u16,
                ..Default::default()
            };
            let flags = ENUM_DISPLAY_SETTINGS_FLAGS(0); // only what the screen can show
            // SAFETY: the name ends with a zero, and `settings` is valid for the write.
            let read = unsafe { EnumDisplaySettingsExW(self.name(), number, &mut settings, flags) };
            read.as_bool().then_some(settings)
        }

        /// The modes that differ from the present one in the refresh rate alone.
        fn rates(&self) -> Vec<(Mode, DEVMODEW)> {
            const INTERLACED: u32 = 2;
            let Some(now) = self.settings(ENUM_CURRENT_SETTINGS) else {
                return Vec::new();
            };
            let size = |s: &DEVMODEW| (s.dmPelsWidth, s.dmPelsHeight, s.dmBitsPerPel);
            (0..)
                .map_while(|number| self.settings(ENUM_DISPLAY_SETTINGS_MODE(number)))
                // SAFETY: for a screen the union holds the flags.
                .filter(|s| unsafe { s.Anonymous2.dmDisplayFlags } & INTERLACED == 0)
                // 0 and 1 stand for the hardware's own rate.
                .filter(|s| size(s) == size(&now) && s.dmDisplayFrequency > 1)
                .map(|s| {
                    let mode = Mode {
                        width: s.dmPelsWidth,
                        height: s.dmPelsHeight,
                        millihertz: s.dmDisplayFrequency * 1000,
                    };
                    (mode, s)
                })
                .collect()
        }

        fn change(&self, settings: Option<&DEVMODEW>, flags: CDS_TYPE) -> Result<(), String> {
            let settings = settings.map(|settings| &raw const *settings);
            // SAFETY: the name ends with a zero, and `settings` is a whole DEVMODEW or none.
            let result =
                unsafe { ChangeDisplaySettingsExW(self.name(), settings, None, flags, None) };
            match result {
                DISP_CHANGE_SUCCESSFUL => Ok(()),
                other => Err(format!("{self} refused the display mode ({})", other.0)),
            }
        }

        /// The refresh rates it has at its present size and takes, the fastest first.
        pub fn modes(&self) -> Vec<Mode> {
            let mut modes: Vec<Mode> = (self.rates().iter())
                .filter(|(_, settings)| self.change(Some(settings), CDS_TEST).is_ok())
                .map(|(mode, _)| *mode)
                .collect();
            modes.sort_by_key(|mode| std::cmp::Reverse(mode.millihertz));
            modes.dedup();
            modes
        }

        /// Changes to `mode`, or back to the desktop's for `None`. A refusal leaves the mode as
        /// it was. Windows itself goes back when the program ends, however it ends.
        ///
        /// Not through winit, which panics at a refusal, and whose way back is the main screen's
        /// whichever screen was changed (0.30.13).
        pub fn set_mode(&self, mode: Option<Mode>) -> Result<(), String> {
            let Some(mode) = mode else {
                return self.change(None, CDS_TYPE(0));
            };
            let rates = self.rates();
            let (_, settings) = (rates.iter().find(|(other, _)| *other == mode))
                .ok_or_else(|| format!("{self} no longer has this display mode"))?;
            self.change(Some(settings), CDS_TEST)?;
            self.change(Some(settings), CDS_FULLSCREEN)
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

    #[cfg(test)]
    mod tests {
        use super::*;

        fn display(name: &str) -> Display {
            let mut units = [0; 32];
            for (unit, from) in units.iter_mut().zip(name.encode_utf16()) {
                *unit = from;
            }
            Display(units)
        }

        /// A refusal is an answer, not a panic. Changes nothing on this machine's screen.
        #[test]
        fn a_mode_the_screen_does_not_have_is_refused() {
            let none = display(r"\\.\NONE");
            assert_eq!(none.to_string(), r"\\.\NONE");
            assert_eq!(none.modes(), []);
            let mode = Mode {
                width: 1,
                height: 1,
                millihertz: 1_000_000,
            };
            assert!(none.set_mode(Some(mode)).is_err());
            let main = display(r"\\.\DISPLAY1");
            println!("{main}: {:?}", main.modes());
            assert!(main.set_mode(Some(mode)).is_err());
            if let Some(mut settings) = main.settings(ENUM_CURRENT_SETTINGS) {
                settings.dmPelsWidth = 12_345;
                assert!(main.change(Some(&settings), CDS_TEST).is_err());
            }
        }
    }
}

#[cfg(not(windows))]
mod other {
    use std::convert::Infallible;
    use std::fmt;
    use std::sync::OnceLock;
    use std::time::Instant;

    use gth_tv::setup::Mode;
    use winit::window::Window;

    use super::Shown;

    /// There is none whose mode can be changed: the Mac build is for looking at the picture.
    #[derive(Clone, PartialEq, Eq)]
    pub struct Display(Infallible);

    impl fmt::Display for Display {
        fn fmt(&self, _: &mut fmt::Formatter) -> fmt::Result {
            match self.0 {}
        }
    }

    impl Display {
        pub fn of(_: &Window) -> Option<Display> {
            None
        }

        pub fn modes(&self) -> Vec<Mode> {
            match self.0 {}
        }

        pub fn set_mode(&self, _: Option<Mode>) -> Result<(), String> {
            match self.0 {}
        }
    }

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
