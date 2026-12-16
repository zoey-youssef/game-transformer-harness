//! The process-global host state and the callbacks a core calls.
//!
//! libretro callbacks carry no user pointer, so they can only reach the host through a global.
//! [`Claim`] makes sure at most one [`Core`](crate::Core) uses it at a time. The callbacks
//! lock [`HOST`] for each call and never panic: they are `extern "C"`, so a panic would abort
//! the process.

use std::ffi::{CStr, CString, c_char, c_int, c_uint, c_void};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Mutex, MutexGuard, PoisonError};

use gth_frame::PixelFormat;
use gth_libretro_sys::*;

unsafe extern "C" {
    /// `src/log.c`: prints a core's warnings and errors on stderr and drops the rest. It takes
    /// no lock, so a core may call it at any time, from any thread.
    fn gth_core_log(level: retro_log_level, format: *const c_char, ...);
}

/// What the callbacks read and write. Cleared when a core is unloaded.
pub(crate) struct Host {
    /// Answer to `GET_SYSTEM_DIRECTORY` (BIOS files).
    pub system_dir: Option<CString>,
    /// Answer to `GET_SAVE_DIRECTORY`: the loaded core's temporary save directory.
    pub save_dir: Option<CString>,
    pub format: PixelFormat,
    /// The last frame the core drew, rows packed (`width * bytes_per_pixel` apart). A dupe
    /// (`NULL` frame) keeps it.
    pub frame: Vec<u8>,
    pub width: usize,
    pub height: usize,
    /// The frame drawn before `frame`, while the caller keeps it
    /// (`Core::set_keep_previous_frame`) for max-pooling.
    pub previous: Option<PreviousFrame>,
    /// Set before each `retro_run` while `previous` is kept: the run's first video call (or
    /// its end, without one) moves `frame` to `previous` ([`Host::advance_frame`]).
    pub frame_pending: bool,
    /// Port 0 joypad buttons, bit n = button id n.
    pub buttons: u16,
    /// Audio frames the core produced since loading.
    pub audio_frames: u64,
    /// The samples since the last `Core::take_audio`, interleaved stereo, when the caller
    /// plays them (`Core::set_audio_capture`); `None` (headless) counts and drops them.
    pub audio: Option<Vec<i16>>,
    /// The answer to `GET_AUDIO_VIDEO_ENABLE` (`Core::set_av_enable`); `None` declines it.
    pub av_enable: Option<AvEnable>,
    /// Whether the core asked `GET_AUDIO_VIDEO_ENABLE` during a run: it may act on the answer.
    pub av_enable_asked: bool,
    /// Whether a `retro_run` is in progress.
    pub running: bool,
    /// Core options from `SET_VARIABLES` with their current values.
    pub options: Vec<CoreOption>,
    /// Values the caller chose (`Core::load`), applied when the core declares its options.
    pub option_overrides: Vec<CoreOption>,
    /// Memory descriptors from `SET_MEMORY_MAPS`.
    pub regions: Vec<MemoryRegion>,
    /// The core's named-area lookup (`GTH_ENVIRONMENT_SET_AREA_INTERFACE`), if it gave one.
    pub get_area: gth_get_area_t,
    /// The core's settings and counters (`GTH_ENVIRONMENT_SET_CONTROL_INTERFACE`), if it gave
    /// any.
    pub controls: Option<(gth_get_control_t, gth_set_control_t)>,
}

/// A frame and its geometry, as [`Host`] keeps the current one.
pub(crate) struct PreviousFrame {
    pub data: Vec<u8>,
    pub width: usize,
    pub height: usize,
    pub format: PixelFormat,
}

/// What a core is told the frontend will use of the frames it runs
/// ([`Core::set_av_enable`](crate::Core::set_av_enable)).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct AvEnable {
    /// The frames will be shown; otherwise the core may skip drawing them.
    pub video: bool,
    /// The sound will be played; otherwise the core may skip making it.
    pub audio: bool,
}

impl AvEnable {
    fn flags(self) -> c_int {
        let video = if self.video { RETRO_AV_ENABLE_VIDEO } else { 0 };
        let audio = if self.audio {
            RETRO_AV_ENABLE_AUDIO
        } else {
            RETRO_AV_ENABLE_HARD_DISABLE_AUDIO
        };
        video | audio
    }
}

pub(crate) struct CoreOption {
    pub key: CString,
    pub value: CString,
}

/// A memory map descriptor, as plain data (the pointer as an address, so `Host` is `Send`).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct MemoryRegion {
    /// `RETRO_MEMDESC_*` flags.
    pub flags: u64,
    /// First emulated address of the region.
    pub start: usize,
    /// Length in bytes.
    pub len: usize,
    pub(crate) host_address: usize,
}

impl Host {
    const EMPTY: Host = Host {
        system_dir: None,
        save_dir: None,
        format: PixelFormat::Rgb1555,
        frame: Vec::new(),
        width: 0,
        height: 0,
        previous: None,
        frame_pending: false,
        buttons: 0,
        audio_frames: 0,
        audio: None,
        av_enable: None,
        av_enable_asked: false,
        running: false,
        options: Vec::new(),
        option_overrides: Vec::new(),
        regions: Vec::new(),
        get_area: None,
        controls: None,
    };

    /// A black frame of `width` x `height` in the current format, reusing the buffer; the
    /// previous frame, if kept, too.
    pub fn clear_frame(&mut self, width: usize, height: usize) {
        self.frame.clear();
        self.frame
            .resize(width * height * self.format.bytes_per_pixel(), 0);
        (self.width, self.height) = (width, height);
        self.copy_to_previous();
    }

    /// Makes the previous frame, if kept, a copy of the current one.
    pub fn copy_to_previous(&mut self) {
        if let Some(previous) = &mut self.previous {
            previous.data.clear();
            previous.data.extend_from_slice(&self.frame);
            (previous.width, previous.height) = (self.width, self.height);
            previous.format = self.format;
        }
    }

    /// The current frame becomes the previous one, once per `retro_run` while
    /// `frame_pending`: by swapping buffers before a new frame is written to `frame`
    /// (`drawn`), or by copying for a dupe or a run that drew nothing, which shows the same
    /// frame again.
    pub fn advance_frame(&mut self, drawn: bool) {
        if !std::mem::take(&mut self.frame_pending) {
            return;
        }
        if !drawn {
            self.copy_to_previous();
        } else if let Some(previous) = &mut self.previous {
            std::mem::swap(&mut previous.data, &mut self.frame);
            (previous.width, previous.height) = (self.width, self.height);
            previous.format = self.format;
        }
    }
}

static HOST: Mutex<Host> = Mutex::new(Host::EMPTY);

/// Whether a core holds the host. Separate from `HOST` so a failed claim doesn't touch it.
static CLAIMED: AtomicBool = AtomicBool::new(false);

pub(crate) fn host() -> MutexGuard<'static, Host> {
    // The callbacks never panic while holding the lock, and a panicking caller leaves the
    // state consistent between fields, so a poisoned lock is still usable.
    HOST.lock().unwrap_or_else(PoisonError::into_inner)
}

/// The right to use the host: held by the one loaded [`Core`](crate::Core). Dropping it clears
/// the host, so a core loaded later starts fresh.
pub(crate) struct Claim(());

impl Claim {
    /// `None` if another core holds the host.
    pub fn take() -> Option<Claim> {
        CLAIMED
            .compare_exchange(false, true, Ordering::Acquire, Ordering::Relaxed)
            .ok()?;
        *host() = Host::EMPTY;
        Some(Claim(()))
    }
}

impl Drop for Claim {
    fn drop(&mut self) {
        *host() = Host::EMPTY;
        CLAIMED.store(false, Ordering::Release);
    }
}

/// Maps a libretro pixel format to ours; `None` for formats we don't convert.
fn pixel_format(format: retro_pixel_format) -> Option<PixelFormat> {
    match format {
        RETRO_PIXEL_FORMAT_0RGB1555 => Some(PixelFormat::Rgb1555),
        RETRO_PIXEL_FORMAT_XRGB8888 => Some(PixelFormat::Xrgb8888),
        RETRO_PIXEL_FORMAT_RGB565 => Some(PixelFormat::Rgb565),
        _ => None,
    }
}

/// The values of a `SET_VARIABLES` definition `"Label; default|other|..."`, default first.
fn option_values(definition: &CStr) -> Vec<&[u8]> {
    let bytes = definition.to_bytes();
    let values = bytes
        .windows(2)
        .position(|pair| pair == b"; ")
        .map_or(&[][..], |at| &bytes[at + 2..]);
    values.split(|&b| b == b'|').collect()
}

/// The value an option starts with: the caller's override if the core lists it, otherwise
/// the default. `Core::load` reports an override the core didn't accept.
fn option_value(key: &CStr, definition: &CStr, overrides: &[CoreOption]) -> CString {
    let values = option_values(definition);
    let chosen = overrides
        .iter()
        .find(|o| o.key.as_c_str() == key)
        .map(|o| o.value.to_bytes())
        .filter(|value| values.contains(value));
    let value = chosen.or(values.first().copied()).unwrap_or_default();
    // A sub-slice of a C string has no NUL.
    CString::new(value).unwrap_or_default()
}

/// Answers the core's environment calls. Commands not handled here return `false`, which
/// cores treat as "not supported".
///
/// # Safety
/// The core passes `data` of the type `libretro.h` documents for `cmd` (gth-libretro-sys
/// names it on each constant), valid for the call.
pub(crate) unsafe extern "C" fn environment(cmd: c_uint, data: *mut c_void) -> bool {
    let mut host = host();
    match cmd {
        RETRO_ENVIRONMENT_GET_CAN_DUPE => {
            // SAFETY: `bool *` (out).
            unsafe { data.cast::<bool>().write(true) };
            true
        }
        RETRO_ENVIRONMENT_GET_SYSTEM_DIRECTORY | RETRO_ENVIRONMENT_GET_SAVE_DIRECTORY => {
            let dir = if cmd == RETRO_ENVIRONMENT_GET_SYSTEM_DIRECTORY {
                &host.system_dir
            } else {
                &host.save_dir
            };
            let dir = dir.as_ref().map_or(std::ptr::null(), |d| d.as_ptr());
            // SAFETY: `const char **` (out). The string lives in `HOST` until the core is
            // unloaded.
            unsafe { data.cast::<*const c_char>().write(dir) };
            true
        }
        RETRO_ENVIRONMENT_SET_PIXEL_FORMAT => {
            // SAFETY: `const retro_pixel_format *` (in).
            let Some(format) = pixel_format(unsafe { data.cast::<retro_pixel_format>().read() })
            else {
                return false;
            };
            host.format = format;
            let (width, height) = (host.width, host.height);
            host.clear_frame(width, height);
            true
        }
        RETRO_ENVIRONMENT_SET_INPUT_DESCRIPTORS | RETRO_ENVIRONMENT_SET_SUPPORT_NO_GAME => true,
        RETRO_ENVIRONMENT_SET_VARIABLES => {
            host.options.clear();
            let mut variable = data.cast::<retro_variable>().cast_const();
            // SAFETY: `const retro_variable *`, an array ended by `{ NULL, NULL }` whose
            // strings are C strings; we copy them.
            unsafe {
                while !(*variable).key.is_null() {
                    let entry = *variable;
                    if !entry.value.is_null() {
                        let key = CStr::from_ptr(entry.key);
                        let value =
                            option_value(key, CStr::from_ptr(entry.value), &host.option_overrides);
                        host.options.push(CoreOption {
                            key: key.to_owned(),
                            value,
                        });
                    }
                    variable = variable.add(1);
                }
            }
            true
        }
        RETRO_ENVIRONMENT_GET_VARIABLE => {
            // SAFETY: `retro_variable *` (in: key, a C string; out: value).
            let variable = unsafe { &mut *data.cast::<retro_variable>() };
            if variable.key.is_null() {
                return false;
            }
            // SAFETY: as above.
            let key = unsafe { CStr::from_ptr(variable.key) };
            let option = host
                .options
                .iter()
                .find(|option| option.key.as_c_str() == key);
            // The value lives in `HOST` until the options are set again or the core unloads.
            variable.value = option.map_or(std::ptr::null(), |option| option.value.as_ptr());
            option.is_some()
        }
        RETRO_ENVIRONMENT_GET_VARIABLE_UPDATE => {
            // SAFETY: `bool *` (out). The host never changes options behind the core's back.
            unsafe { data.cast::<bool>().write(false) };
            true
        }
        RETRO_ENVIRONMENT_SET_VARIABLE => {
            // A NULL `data` asks whether the command is supported.
            // SAFETY: `const retro_variable *` (in) or NULL; its strings are C strings.
            let Some(variable) = (unsafe { data.cast::<retro_variable>().as_ref() }) else {
                return true;
            };
            if variable.key.is_null() || variable.value.is_null() {
                return false;
            }
            // SAFETY: as above.
            let (key, value) =
                unsafe { (CStr::from_ptr(variable.key), CStr::from_ptr(variable.value)) };
            match host
                .options
                .iter_mut()
                .find(|option| option.key.as_c_str() == key)
            {
                Some(option) => {
                    option.value = value.to_owned();
                    true
                }
                None => false,
            }
        }
        RETRO_ENVIRONMENT_GET_AUDIO_VIDEO_ENABLE => {
            // Cores also ask while saving and loading states, where bit 2 of the answer picks
            // the state's format: declined there, always, so the setting can't change a state.
            if !host.running {
                return false;
            }
            host.av_enable_asked = true;
            let Some(enable) = host.av_enable else {
                return false;
            };
            // SAFETY: `int *` (out).
            unsafe { data.cast::<c_int>().write(enable.flags()) };
            true
        }
        RETRO_ENVIRONMENT_GET_CORE_OPTIONS_VERSION => {
            // SAFETY: `unsigned *` (out). 0: the core falls back to `SET_VARIABLES`.
            unsafe { data.cast::<c_uint>().write(0) };
            true
        }
        RETRO_ENVIRONMENT_SET_MEMORY_MAPS => {
            // SAFETY: `const retro_memory_map *` (in) with `num_descriptors` descriptors,
            // which we copy (the memory they point to lives until the game is unloaded).
            let descriptors = unsafe {
                let map = &*data.cast::<retro_memory_map>();
                if map.descriptors.is_null() {
                    &[]
                } else {
                    std::slice::from_raw_parts(map.descriptors, map.num_descriptors as usize)
                }
            };
            host.regions = descriptors
                .iter()
                .filter(|descriptor| !descriptor.ptr.is_null())
                .map(|descriptor| MemoryRegion {
                    flags: descriptor.flags,
                    start: descriptor.start,
                    len: descriptor.len,
                    host_address: descriptor.ptr as usize + descriptor.offset,
                })
                .collect();
            true
        }
        GTH_ENVIRONMENT_SET_AREA_INTERFACE => {
            // SAFETY: `const gth_area_interface *` (in), which we copy.
            let Some(interface) = (unsafe { data.cast::<gth_area_interface>().as_ref() }) else {
                return false;
            };
            // A later version may change the struct: refuse it rather than misread it.
            if interface.version != GTH_AREA_INTERFACE_VERSION {
                return false;
            }
            host.get_area = interface.get_area;
            host.get_area.is_some()
        }
        GTH_ENVIRONMENT_SET_CONTROL_INTERFACE => {
            // SAFETY: `const gth_control_interface *` (in), which we copy.
            let Some(interface) = (unsafe { data.cast::<gth_control_interface>().as_ref() }) else {
                return false;
            };
            if interface.version != GTH_CONTROL_INTERFACE_VERSION {
                return false;
            }
            host.controls = Some((interface.get_control, interface.set_control));
            true
        }
        // Never declined: PCE Fast calls the callback without checking that it got one.
        RETRO_ENVIRONMENT_GET_LOG_INTERFACE => {
            let callback = retro_log_callback {
                log: Some(gth_core_log),
            };
            // SAFETY: `retro_log_callback *` (out).
            unsafe { data.cast::<retro_log_callback>().write(callback) };
            true
        }
        _ => false,
    }
}

/// Keeps the frame (packed) or, for a `NULL` dupe, the previous one; moves the frame it
/// replaces to the kept previous frame ([`Host::advance_frame`]).
///
/// # Safety
/// `data` is NULL or holds `height` rows of `width` pixels in the current format, `pitch`
/// bytes apart, valid for the call.
pub(crate) unsafe extern "C" fn video_refresh(
    data: *const c_void,
    width: c_uint,
    height: c_uint,
    pitch: usize,
) {
    let mut host = host();
    let (width, height) = (width as usize, height as usize);
    let row = width * host.format.bytes_per_pixel();
    if data.is_null() || height == 0 || pitch < row {
        // A dupe, or not a frame we can read: keep the last one.
        host.advance_frame(false);
        return;
    }
    host.advance_frame(true);
    // SAFETY: the core's frame spans `pitch * (height - 1) + row` bytes from `data`.
    let src = unsafe { std::slice::from_raw_parts(data.cast::<u8>(), pitch * (height - 1) + row) };
    host.frame.clear();
    for y in 0..height {
        host.frame.extend_from_slice(&src[y * pitch..][..row]);
    }
    (host.width, host.height) = (width, height);
}

pub(crate) extern "C" fn audio_sample(left: i16, right: i16) {
    let mut host = host();
    host.audio_frames += 1;
    if let Some(audio) = &mut host.audio {
        audio.extend_from_slice(&[left, right]);
    }
}

/// # Safety
/// `data` is NULL or holds `frames` interleaved stereo frames (`2 * frames` samples), valid
/// for the call. It is read only while audio is captured.
pub(crate) unsafe extern "C" fn audio_sample_batch(data: *const i16, frames: usize) -> usize {
    let mut host = host();
    host.audio_frames += frames as u64;
    if let Some(audio) = &mut host.audio
        && !data.is_null()
    {
        // SAFETY: the caller guarantees `2 * frames` samples at `data`.
        audio.extend_from_slice(unsafe { std::slice::from_raw_parts(data, 2 * frames) });
    }
    frames
}

/// Input is set before each frame, so there is nothing to poll.
pub(crate) extern "C" fn input_poll() {}

/// Port 0's joypad buttons; every other port and device reads as idle.
pub(crate) extern "C" fn input_state(
    port: c_uint,
    device: c_uint,
    _index: c_uint,
    id: c_uint,
) -> i16 {
    if port != 0 || device != RETRO_DEVICE_JOYPAD {
        return 0;
    }
    let buttons = host().buttons;
    match id {
        // The mask's bit 15 lands in the sign bit, as in other frontends.
        RETRO_DEVICE_ID_JOYPAD_MASK => buttons as i16,
        0..16 => i16::from((buttons >> id) & 1 == 1),
        _ => 0,
    }
}

// The callbacks have the types the core expects.
const _: retro_environment_t = Some(environment);
const _: retro_video_refresh_t = Some(video_refresh);
const _: retro_audio_sample_t = Some(audio_sample);
const _: retro_audio_sample_batch_t = Some(audio_sample_batch);
const _: retro_input_poll_t = Some(input_poll);
const _: retro_input_state_t = Some(input_state);

#[cfg(test)]
mod tests {
    use super::*;

    /// Unit tests share `HOST`, so each holds the claim (other tests wait for it).
    fn claim() -> Claim {
        loop {
            if let Some(claim) = Claim::take() {
                return claim;
            }
            std::thread::yield_now();
        }
    }

    #[test]
    fn av_enable_flags_never_ask_for_fast_savestates() {
        // libretro.h's bits: 0 video, 1 audio, 2 fast savestates, 3 no sound at all.
        for (video, audio, flags) in [
            (true, true, 0b0011),
            (false, true, 0b0010),
            (true, false, 0b1001),
            (false, false, 0b1000),
        ] {
            assert_eq!(AvEnable { video, audio }.flags(), flags);
        }
    }

    fn set_format(format: retro_pixel_format) -> bool {
        let mut format = format;
        // SAFETY: SET_PIXEL_FORMAT takes a `const retro_pixel_format *`.
        unsafe { environment(RETRO_ENVIRONMENT_SET_PIXEL_FORMAT, (&raw mut format).cast()) }
    }

    #[test]
    fn claim_is_exclusive_and_released_on_drop() {
        let first = claim();
        assert!(Claim::take().is_none());
        drop(first);
        drop(claim());
    }

    #[test]
    fn accepts_the_three_pixel_formats() {
        let _claim = claim();
        assert!(set_format(RETRO_PIXEL_FORMAT_RGB565));
        assert_eq!(host().format, PixelFormat::Rgb565);
        assert!(set_format(RETRO_PIXEL_FORMAT_XRGB8888));
        assert!(set_format(RETRO_PIXEL_FORMAT_0RGB1555));
        assert!(!set_format(3), "unknown format refused");
        assert_eq!(host().format, PixelFormat::Rgb1555);
    }

    #[test]
    fn video_packs_rows_and_keeps_the_frame_on_dupes() {
        let _claim = claim();
        assert!(set_format(RETRO_PIXEL_FORMAT_RGB565));
        // 2x2 pixels of 2 bytes, rows 6 bytes apart: 2 bytes of padding per row.
        let src: [u8; 10] = [1, 2, 3, 4, 0xEE, 0xEE, 5, 6, 7, 8];
        // SAFETY: `src` holds 2 rows of 2 RGB565 pixels, 6 bytes apart.
        unsafe { video_refresh(src.as_ptr().cast(), 2, 2, 6) };
        // SAFETY: a NULL frame is a dupe.
        unsafe { video_refresh(std::ptr::null(), 2, 2, 6) };
        let host = host();
        assert_eq!(host.frame, [1, 2, 3, 4, 5, 6, 7, 8]);
        assert_eq!((host.width, host.height), (2, 2));
    }

    #[test]
    fn video_keeps_the_previous_frame_once_per_run() {
        let _claim = claim();
        assert!(set_format(RETRO_PIXEL_FORMAT_RGB565));
        let draw = |pixel: [u8; 2]| {
            // SAFETY: `pixel` holds one RGB565 pixel.
            unsafe { video_refresh(pixel.as_ptr().cast(), 1, 1, 2) };
        };
        let previous = || {
            let host = host();
            let previous = host.previous.as_ref().expect("kept");
            (previous.data.clone(), host.frame.clone())
        };
        draw([1, 1]);
        {
            let mut host = host();
            host.previous = Some(PreviousFrame {
                data: Vec::new(),
                width: 0,
                height: 0,
                format: PixelFormat::Rgb565,
            });
            host.copy_to_previous();
        }
        assert_eq!(previous(), (vec![1, 1], vec![1, 1]));
        // A run that draws twice: only its last frame counts, and the run before is kept.
        host().frame_pending = true;
        draw([2, 2]);
        draw([3, 3]);
        host().advance_frame(false);
        assert_eq!(previous(), (vec![1, 1], vec![3, 3]));
        host().frame_pending = true;
        draw([4, 4]);
        assert_eq!(previous(), (vec![3, 3], vec![4, 4]));
        // A dupe shows the frame again.
        host().frame_pending = true;
        // SAFETY: a NULL frame is a dupe.
        unsafe { video_refresh(std::ptr::null(), 1, 1, 2) };
        assert_eq!(previous(), (vec![4, 4], vec![4, 4]));
        // So does a run without a video call (ended by `advance_frame(false)`).
        host().frame_pending = true;
        draw([5, 5]);
        host().frame_pending = true;
        host().advance_frame(false);
        assert_eq!(previous(), (vec![5, 5], vec![5, 5]));
        // Clearing blacks out both.
        host().clear_frame(2, 1);
        assert_eq!(previous(), (vec![0; 4], vec![0; 4]));
        assert_eq!(host().previous.as_ref().map(|p| p.width), Some(2));
    }

    #[test]
    fn video_ignores_a_pitch_shorter_than_a_row() {
        let _claim = claim();
        host().clear_frame(1, 1);
        // SAFETY: the call returns before reading `data`.
        unsafe { video_refresh([0u8; 8].as_ptr().cast(), 2, 2, 2) };
        assert_eq!(host().frame, [0, 0]);
    }

    #[test]
    fn audio_is_counted_and_kept_only_while_captured() {
        let _claim = claim();
        let samples: [i16; 4] = [1, -1, 2, -2];
        // SAFETY: `samples` holds 2 stereo frames.
        unsafe { audio_sample_batch(samples.as_ptr(), 2) };
        assert_eq!(host().audio, None);
        host().audio = Some(Vec::new());
        // SAFETY: as above.
        unsafe { audio_sample_batch(samples.as_ptr(), 2) };
        audio_sample(7, 8);
        // SAFETY: a NULL batch is counted, not read.
        unsafe { audio_sample_batch(std::ptr::null(), 1) };
        let host = host();
        assert_eq!(host.audio.as_deref(), Some(&[1, -1, 2, -2, 7, 8][..]));
        assert_eq!(host.audio_frames, 6);
    }

    #[test]
    fn input_reads_port_0_joypad_and_mask() {
        let _claim = claim();
        host().buttons = 0b1000_0000_0001_0001;
        assert_eq!(input_state(0, RETRO_DEVICE_JOYPAD, 0, 0), 1);
        assert_eq!(input_state(0, RETRO_DEVICE_JOYPAD, 0, 1), 0);
        assert_eq!(input_state(0, RETRO_DEVICE_JOYPAD, 0, 15), 1);
        assert_eq!(input_state(0, RETRO_DEVICE_JOYPAD, 0, 16), 0);
        assert_eq!(
            input_state(0, RETRO_DEVICE_JOYPAD, 0, RETRO_DEVICE_ID_JOYPAD_MASK) as u16,
            0b1000_0000_0001_0001
        );
        assert_eq!(input_state(1, RETRO_DEVICE_JOYPAD, 0, 0), 0);
        assert_eq!(input_state(0, RETRO_DEVICE_NONE, 0, 0), 0);
    }

    #[test]
    fn answers_the_system_and_save_directories_separately() {
        let _claim = claim();
        let dir = |cmd| {
            let mut out: *const c_char = std::ptr::null();
            // SAFETY: both commands take a `const char **` (out).
            assert!(unsafe { environment(cmd, (&raw mut out).cast()) });
            // SAFETY: a non-NULL answer is a C string in `HOST`, alive while the claim is held.
            (!out.is_null()).then(|| unsafe { CStr::from_ptr(out) }.to_owned())
        };
        assert_eq!(dir(RETRO_ENVIRONMENT_GET_SAVE_DIRECTORY), None);
        host().system_dir = Some(c"/bios".to_owned());
        host().save_dir = Some(c"/tmp/save".to_owned());
        assert_eq!(
            dir(RETRO_ENVIRONMENT_GET_SYSTEM_DIRECTORY).as_deref(),
            Some(c"/bios")
        );
        assert_eq!(
            dir(RETRO_ENVIRONMENT_GET_SAVE_DIRECTORY).as_deref(),
            Some(c"/tmp/save")
        );
    }

    #[test]
    fn options_take_their_defaults_and_can_be_set_by_the_core() {
        let _claim = claim();
        let definitions = [
            retro_variable {
                key: c"a".as_ptr(),
                value: c"Label A; x|y".as_ptr(),
            },
            retro_variable {
                key: c"b".as_ptr(),
                value: c"no values".as_ptr(),
            },
            retro_variable {
                key: std::ptr::null(),
                value: std::ptr::null(),
            },
        ];
        let get = |key: &CStr| {
            let mut variable = retro_variable {
                key: key.as_ptr(),
                value: std::ptr::null(),
            };
            // SAFETY: GET_VARIABLE takes a `retro_variable *`; the value is read before the
            // next environment call.
            let found =
                unsafe { environment(RETRO_ENVIRONMENT_GET_VARIABLE, (&raw mut variable).cast()) };
            // SAFETY: a non-NULL value is a C string owned by the host.
            found.then(|| unsafe { CStr::from_ptr(variable.value) }.to_owned())
        };
        // SAFETY: SET_VARIABLES takes a `{ NULL, NULL }`-terminated array.
        assert!(unsafe {
            environment(
                RETRO_ENVIRONMENT_SET_VARIABLES,
                definitions.as_ptr().cast_mut().cast(),
            )
        });
        assert_eq!(get(c"a").as_deref(), Some(c"x"));
        assert_eq!(get(c"b").as_deref(), Some(c""));
        assert_eq!(get(c"c"), None);
        let mut set = retro_variable {
            key: c"a".as_ptr(),
            value: c"y".as_ptr(),
        };
        // SAFETY: SET_VARIABLE takes a `const retro_variable *`.
        assert!(unsafe { environment(RETRO_ENVIRONMENT_SET_VARIABLE, (&raw mut set).cast()) });
        assert_eq!(get(c"a").as_deref(), Some(c"y"));
    }

    #[test]
    fn option_overrides_apply_only_to_listed_values() {
        let _claim = claim();
        host().option_overrides = vec![
            CoreOption {
                key: c"a".to_owned(),
                value: c"z".to_owned(),
            },
            CoreOption {
                key: c"b".to_owned(),
                value: c"q".to_owned(),
            },
        ];
        let definitions = [
            retro_variable {
                key: c"a".as_ptr(),
                value: c"Label A; x|y|z".as_ptr(),
            },
            retro_variable {
                key: c"b".as_ptr(),
                value: c"Label B; p|r".as_ptr(),
            },
            retro_variable {
                key: std::ptr::null(),
                value: std::ptr::null(),
            },
        ];
        // SAFETY: SET_VARIABLES takes a `{ NULL, NULL }`-terminated array.
        assert!(unsafe {
            environment(
                RETRO_ENVIRONMENT_SET_VARIABLES,
                definitions.as_ptr().cast_mut().cast(),
            )
        });
        let values: Vec<_> = host().options.iter().map(|o| o.value.clone()).collect();
        assert_eq!(
            values,
            [c"z".to_owned(), c"p".to_owned()],
            "q isn't listed for b"
        );
    }

    #[test]
    fn gives_a_log_callback_and_declines_unknown_commands() {
        let _claim = claim();
        let mut log = retro_log_callback { log: None };
        // SAFETY: GET_LOG_INTERFACE takes a `retro_log_callback *`.
        assert!(unsafe { environment(RETRO_ENVIRONMENT_GET_LOG_INTERFACE, (&raw mut log).cast()) });
        // What it prints is tested from Python, which can capture stderr (tests/test_env.py).
        assert!(log.log.is_some());
        // SAFETY: an unknown command is declined without reading `data`.
        assert!(!unsafe { environment(0xFFFF, std::ptr::null_mut()) });
    }
}
