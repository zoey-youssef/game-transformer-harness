//! Hand-written FFI for the subset of `libretro.h` the harness uses (docs/libretro.md).
//!
//! Transcribed from libretro-common `include/libretro.h` at commit
//! `ae22debd425c33fe355ac2e51d9a140d7e8b3fa6` (2026-11-21), API version 1. Names match the
//! header so that a grep finds both. Add items from the same header as they are needed, and
//! update the commit above if you read a newer one.
//!
//! C `unsigned` is `c_uint`, C `bool` is Rust `bool`, and C enums whose range reaches `INT_MAX`
//! are `c_int`. `RETRO_CALLCONV` is cdecl on 32-bit x86 and the only convention elsewhere, which
//! is what `extern "C"` means.

#![allow(non_camel_case_types)]

use std::ffi::{c_char, c_int, c_uint, c_void};

pub const RETRO_API_VERSION: c_uint = 1;

// Devices and joypad buttons (`retro_input_state_t`'s `device` and `id`).
pub const RETRO_DEVICE_NONE: c_uint = 0;
pub const RETRO_DEVICE_JOYPAD: c_uint = 1;

pub const RETRO_DEVICE_ID_JOYPAD_B: c_uint = 0;
pub const RETRO_DEVICE_ID_JOYPAD_Y: c_uint = 1;
pub const RETRO_DEVICE_ID_JOYPAD_SELECT: c_uint = 2;
pub const RETRO_DEVICE_ID_JOYPAD_START: c_uint = 3;
pub const RETRO_DEVICE_ID_JOYPAD_UP: c_uint = 4;
pub const RETRO_DEVICE_ID_JOYPAD_DOWN: c_uint = 5;
pub const RETRO_DEVICE_ID_JOYPAD_LEFT: c_uint = 6;
pub const RETRO_DEVICE_ID_JOYPAD_RIGHT: c_uint = 7;
pub const RETRO_DEVICE_ID_JOYPAD_A: c_uint = 8;
pub const RETRO_DEVICE_ID_JOYPAD_X: c_uint = 9;
pub const RETRO_DEVICE_ID_JOYPAD_L: c_uint = 10;
pub const RETRO_DEVICE_ID_JOYPAD_R: c_uint = 11;
pub const RETRO_DEVICE_ID_JOYPAD_L2: c_uint = 12;
pub const RETRO_DEVICE_ID_JOYPAD_R2: c_uint = 13;
pub const RETRO_DEVICE_ID_JOYPAD_L3: c_uint = 14;
pub const RETRO_DEVICE_ID_JOYPAD_R3: c_uint = 15;
/// Asks for all 16 buttons at once as a bitmask (bit n = button id n). Hosts must also
/// answer per-button queries, which most cores use.
pub const RETRO_DEVICE_ID_JOYPAD_MASK: c_uint = 256;

pub const RETRO_REGION_NTSC: c_uint = 0;
pub const RETRO_REGION_PAL: c_uint = 1;

// Memory ids for `retro_get_memory_data` / `retro_get_memory_size`.
pub const RETRO_MEMORY_MASK: c_uint = 0xff;
pub const RETRO_MEMORY_SAVE_RAM: c_uint = 0;
pub const RETRO_MEMORY_RTC: c_uint = 1;
pub const RETRO_MEMORY_SYSTEM_RAM: c_uint = 2;
pub const RETRO_MEMORY_VIDEO_RAM: c_uint = 3;

// Not in libretro.h: the private memory ids of our core forks, `0x4754xxxx` ("GT"), unique
// across the cores. Sizes and contents: docs/libretro.md, "Private memory ids". This is their
// only definition on the harness's side: the test core uses these, and Python reads them as
// `_native.MEMORY_*` (gth-py's core.rs).
/// Every fork that keeps one: the line log, what the last frame changed partway down. It is laid
/// out by `include/gth_line_log.h`, which each fork has a copy of.
pub const GTH_MEMORY_LINE_LOG: c_uint = 0x4754_0001;
/// The line log's first word, and the version of its layout this harness reads.
pub const GTH_LINE_LOG_MAGIC: u32 = 0x4C4C_5447;
pub const GTH_LINE_LOG_VERSION: u32 = 1;
/// Genesis Plus GX: the VDP registers, one byte each.
pub const GTH_MEMORY_GENESIS_REG: c_uint = 0x4754_0010;
/// Genesis Plus GX: CRAM, packed to 9 bits a colour.
pub const GTH_MEMORY_GENESIS_CRAM: c_uint = 0x4754_0011;
/// Genesis Plus GX: VSRAM.
pub const GTH_MEMORY_GENESIS_VSRAM: c_uint = 0x4754_0012;
/// Genesis Plus GX, Mega-CD only: word RAM in 2M mode.
pub const GTH_MEMORY_SCD_WORD_RAM_2M: c_uint = 0x4754_0018;
/// Genesis Plus GX, Mega-CD only: word RAM in 1M mode, bank 0 then bank 1.
pub const GTH_MEMORY_SCD_WORD_RAM_1M: c_uint = 0x4754_0019;
/// Genesis Plus GX, Mega-CD only: the gate array's registers.
pub const GTH_MEMORY_SCD_REGS: c_uint = 0x4754_001A;
/// Genesis Plus GX, Mega-CD only: the graphics ASIC's state.
pub const GTH_MEMORY_SCD_GFX_STATE: c_uint = 0x4754_001B;
/// PCE Fast: the VDC's sprite attribute table.
pub const GTH_MEMORY_PCE_SAT: c_uint = 0x4754_0020;
/// PCE Fast: the VCE's colour table.
pub const GTH_MEMORY_PCE_PALETTE: c_uint = 0x4754_0021;
/// PCE Fast: the VDC's and VCE's registers, packed.
pub const GTH_MEMORY_PCE_REGISTERS: c_uint = 0x4754_0022;
/// Snes9x: CGRAM, the 256 colours.
pub const GTH_MEMORY_SNES_CGRAM: c_uint = 0x4754_0030;
/// Snes9x: OAM, the low table and then the high one.
pub const GTH_MEMORY_SNES_OAM: c_uint = 0x4754_0031;
/// Snes9x: the PPU's registers, as a row of its line log.
pub const GTH_MEMORY_SNES_REGISTERS: c_uint = 0x4754_0032;

// Environment commands: `retro_environment_t`'s `cmd`, with the type `data` points to.
pub const RETRO_ENVIRONMENT_EXPERIMENTAL: c_uint = 0x10000;
/// `bool *` (out): whether `retro_video_refresh_t` accepts `NULL` to repeat the last frame.
pub const RETRO_ENVIRONMENT_GET_CAN_DUPE: c_uint = 3;
/// `const char **` (out): the BIOS directory, or `NULL`.
pub const RETRO_ENVIRONMENT_GET_SYSTEM_DIRECTORY: c_uint = 9;
/// `const retro_pixel_format *` (in). The host returns `false` to refuse a format.
pub const RETRO_ENVIRONMENT_SET_PIXEL_FORMAT: c_uint = 10;
/// `const retro_input_descriptor *` (in): array ended by an entry with `description == NULL`.
pub const RETRO_ENVIRONMENT_SET_INPUT_DESCRIPTORS: c_uint = 11;
/// `retro_variable *` (in: key, out: value or `NULL`): read a core option.
pub const RETRO_ENVIRONMENT_GET_VARIABLE: c_uint = 15;
/// `const retro_variable *` (in): option definitions `"Label; default|other|..."`, ended by
/// `{ NULL, NULL }`. The host copies them.
pub const RETRO_ENVIRONMENT_SET_VARIABLES: c_uint = 16;
/// `bool *` (out): whether any option changed since the last `GET_VARIABLE`.
pub const RETRO_ENVIRONMENT_GET_VARIABLE_UPDATE: c_uint = 17;
/// `const bool *` (in): the core runs without content.
pub const RETRO_ENVIRONMENT_SET_SUPPORT_NO_GAME: c_uint = 18;
/// `retro_log_callback *` (out).
pub const RETRO_ENVIRONMENT_GET_LOG_INTERFACE: c_uint = 27;
/// `const char **` (out): the save directory, or `NULL`.
pub const RETRO_ENVIRONMENT_GET_SAVE_DIRECTORY: c_uint = 31;
/// `const retro_memory_map *` (in). The host copies the descriptors (not the memory).
pub const RETRO_ENVIRONMENT_SET_MEMORY_MAPS: c_uint = 36 | RETRO_ENVIRONMENT_EXPERIMENTAL;
/// `int *` (out): what the frontend will use of the frames being run, the
/// `RETRO_AV_ENABLE_*` flags.
pub const RETRO_ENVIRONMENT_GET_AUDIO_VIDEO_ENABLE: c_uint = 47 | RETRO_ENVIRONMENT_EXPERIMENTAL;
/// `unsigned *` (out). A host that answers 0 gets the legacy `SET_VARIABLES` from cores
/// instead of the core options v1/v2 structs, which this crate doesn't define.
pub const RETRO_ENVIRONMENT_GET_CORE_OPTIONS_VERSION: c_uint = 52;
/// `const retro_variable *` (in): the core sets one of its own options.
pub const RETRO_ENVIRONMENT_SET_VARIABLE: c_uint = 70;
/// The base of commands private to a frontend and its cores (libretro.h reserves the range).
pub const RETRO_ENVIRONMENT_PRIVATE: c_uint = 0x20000;

// Not in libretro.h: the harness's own extension, which our core forks implement
// (docs/libretro.md, "Named areas").
/// `const gth_area_interface *` (in): the core's lookup of named state areas. The host copies
/// the struct; the function stays valid until the core is unloaded.
pub const GTH_ENVIRONMENT_SET_AREA_INTERFACE: c_uint = RETRO_ENVIRONMENT_PRIVATE | 0x4754;
/// The `gth_area_interface::version` this crate describes.
pub const GTH_AREA_INTERFACE_VERSION: c_uint = 1;
/// `const gth_control_interface *` (in): the core's named settings and counters (docs/
/// libretro.md, "Controls"). The host copies the struct; the functions stay valid until the
/// core is unloaded.
pub const GTH_ENVIRONMENT_SET_CONTROL_INTERFACE: c_uint = RETRO_ENVIRONMENT_PRIVATE | 0x4755;
/// The `gth_control_interface::version` this crate describes.
pub const GTH_CONTROL_INTERFACE_VERSION: c_uint = 1;

// `GET_AUDIO_VIDEO_ENABLE`'s flags (libretro.h's bits 0, 1 and 3; bit 2 asks for "fast
// savestates", another state format in some cores, and the host never sets it).
pub const RETRO_AV_ENABLE_VIDEO: c_int = 1 << 0;
pub const RETRO_AV_ENABLE_AUDIO: c_int = 1 << 1;
/// The core needn't emulate sound at all, now or for later frames.
pub const RETRO_AV_ENABLE_HARD_DISABLE_AUDIO: c_int = 1 << 3;

// Memory descriptor flags (`retro_memory_descriptor::flags`).
pub const RETRO_MEMDESC_CONST: u64 = 1 << 0;
pub const RETRO_MEMDESC_BIGENDIAN: u64 = 1 << 1;
pub const RETRO_MEMDESC_SYSTEM_RAM: u64 = 1 << 2;
pub const RETRO_MEMDESC_SAVE_RAM: u64 = 1 << 3;
pub const RETRO_MEMDESC_VIDEO_RAM: u64 = 1 << 4;

pub type retro_pixel_format = c_int;
pub const RETRO_PIXEL_FORMAT_0RGB1555: retro_pixel_format = 0;
/// 32 bits per pixel, native-endian `0x00RRGGBB`.
pub const RETRO_PIXEL_FORMAT_XRGB8888: retro_pixel_format = 1;
pub const RETRO_PIXEL_FORMAT_RGB565: retro_pixel_format = 2;

pub type retro_log_level = c_int;
pub const RETRO_LOG_DEBUG: retro_log_level = 0;
pub const RETRO_LOG_INFO: retro_log_level = 1;
pub const RETRO_LOG_WARN: retro_log_level = 2;
pub const RETRO_LOG_ERROR: retro_log_level = 3;

#[repr(C)]
#[derive(Debug, Clone, Copy)]
pub struct retro_memory_descriptor {
    pub flags: u64,
    /// Start of the block in host memory; `start`/`select`/`disconnect` map emulated addresses.
    pub ptr: *mut c_void,
    pub offset: usize,
    pub start: usize,
    pub select: usize,
    pub disconnect: usize,
    pub len: usize,
    pub addrspace: *const c_char,
}

#[repr(C)]
#[derive(Debug, Clone, Copy)]
pub struct retro_memory_map {
    pub descriptors: *const retro_memory_descriptor,
    pub num_descriptors: c_uint,
}

#[repr(C)]
#[derive(Debug, Clone, Copy)]
pub struct retro_variable {
    pub key: *const c_char,
    pub value: *const c_char,
}

#[repr(C)]
#[derive(Debug, Clone, Copy)]
pub struct retro_input_descriptor {
    pub port: c_uint,
    pub device: c_uint,
    pub index: c_uint,
    pub id: c_uint,
    pub description: *const c_char,
}

/// Finds the core's state area named `name` (a NUL-terminated string) and stores its address
/// and length in bytes; `false` when the core has no such area or more than one. The area
/// stays valid until the game is unloaded, and changes only while the core runs.
pub type gth_get_area_t = Option<
    unsafe extern "C" fn(name: *const c_char, data: *mut *const c_void, size: *mut usize) -> bool,
>;

#[repr(C)]
#[derive(Debug, Clone, Copy)]
pub struct gth_area_interface {
    pub version: c_uint,
    pub get_area: gth_get_area_t,
}

/// Reads the control named `name` (a NUL-terminated string); `false` when there is none.
pub type gth_get_control_t =
    Option<unsafe extern "C" fn(name: *const c_char, value: *mut i64) -> bool>;

/// Sets the control named `name`; `false`, changing nothing, when there is none, it can't be
/// set (a counter) or it doesn't take `value`.
pub type gth_set_control_t = Option<unsafe extern "C" fn(name: *const c_char, value: i64) -> bool>;

#[repr(C)]
#[derive(Debug, Clone, Copy)]
pub struct gth_control_interface {
    pub version: c_uint,
    pub get_control: gth_get_control_t,
    pub set_control: gth_set_control_t,
}

/// A printf-style logger. Rust can call it but can't define one (C-variadic definitions are
/// unstable), so a host that wants core logs needs a small C shim.
pub type retro_log_printf_t =
    Option<unsafe extern "C" fn(level: retro_log_level, fmt: *const c_char, ...)>;

#[repr(C)]
#[derive(Debug, Clone, Copy)]
pub struct retro_log_callback {
    pub log: retro_log_printf_t,
}

#[repr(C)]
#[derive(Debug, Clone, Copy)]
pub struct retro_system_info {
    pub library_name: *const c_char,
    pub library_version: *const c_char,
    /// `|`-separated extensions without dots, e.g. `"nes|fds"`.
    pub valid_extensions: *const c_char,
    /// `true`: `retro_load_game` gets a path, not the content in memory.
    pub need_fullpath: bool,
    pub block_extract: bool,
}

#[repr(C)]
#[derive(Debug, Clone, Copy, Default)]
pub struct retro_game_geometry {
    pub base_width: c_uint,
    pub base_height: c_uint,
    pub max_width: c_uint,
    pub max_height: c_uint,
    /// 0.0 means `base_width / base_height`.
    pub aspect_ratio: f32,
}

#[repr(C)]
#[derive(Debug, Clone, Copy, Default)]
pub struct retro_system_timing {
    pub fps: f64,
    pub sample_rate: f64,
}

#[repr(C)]
#[derive(Debug, Clone, Copy, Default)]
pub struct retro_system_av_info {
    pub geometry: retro_game_geometry,
    pub timing: retro_system_timing,
}

#[repr(C)]
#[derive(Debug, Clone, Copy)]
pub struct retro_game_info {
    /// UTF-8 path, or `NULL`.
    pub path: *const c_char,
    /// The content in memory (`NULL` when the core set `need_fullpath`).
    pub data: *const c_void,
    pub size: usize,
    pub meta: *const c_char,
}

// Callbacks the host gives the core. `Option` makes them nullable, as C function pointers are.
pub type retro_environment_t = Option<unsafe extern "C" fn(cmd: c_uint, data: *mut c_void) -> bool>;
/// `data` is `NULL` to repeat the previous frame (only if the host answered `GET_CAN_DUPE`).
pub type retro_video_refresh_t =
    Option<unsafe extern "C" fn(data: *const c_void, width: c_uint, height: c_uint, pitch: usize)>;
pub type retro_audio_sample_t = Option<unsafe extern "C" fn(left: i16, right: i16)>;
/// `data` holds `frames` interleaved stereo samples; returns how many frames the host took.
pub type retro_audio_sample_batch_t =
    Option<unsafe extern "C" fn(data: *const i16, frames: usize) -> usize>;
pub type retro_input_poll_t = Option<unsafe extern "C" fn()>;
pub type retro_input_state_t =
    Option<unsafe extern "C" fn(port: c_uint, device: c_uint, index: c_uint, id: c_uint) -> i16>;

// Entry points the core exports, as function-pointer types for the host to load them by name
// (each `retro_*_fn` is the type of the symbol `retro_*`). Cheats and `retro_load_game_special`
// are left out.
pub type retro_set_environment_fn = unsafe extern "C" fn(retro_environment_t);
pub type retro_set_video_refresh_fn = unsafe extern "C" fn(retro_video_refresh_t);
pub type retro_set_audio_sample_fn = unsafe extern "C" fn(retro_audio_sample_t);
pub type retro_set_audio_sample_batch_fn = unsafe extern "C" fn(retro_audio_sample_batch_t);
pub type retro_set_input_poll_fn = unsafe extern "C" fn(retro_input_poll_t);
pub type retro_set_input_state_fn = unsafe extern "C" fn(retro_input_state_t);
pub type retro_init_fn = unsafe extern "C" fn();
pub type retro_deinit_fn = unsafe extern "C" fn();
pub type retro_api_version_fn = unsafe extern "C" fn() -> c_uint;
pub type retro_get_system_info_fn = unsafe extern "C" fn(*mut retro_system_info);
pub type retro_get_system_av_info_fn = unsafe extern "C" fn(*mut retro_system_av_info);
pub type retro_set_controller_port_device_fn = unsafe extern "C" fn(port: c_uint, device: c_uint);
pub type retro_reset_fn = unsafe extern "C" fn();
pub type retro_run_fn = unsafe extern "C" fn();
pub type retro_serialize_size_fn = unsafe extern "C" fn() -> usize;
pub type retro_serialize_fn = unsafe extern "C" fn(data: *mut c_void, len: usize) -> bool;
pub type retro_unserialize_fn = unsafe extern "C" fn(data: *const c_void, len: usize) -> bool;
/// `game` is `NULL` when loading without content (`SET_SUPPORT_NO_GAME`).
pub type retro_load_game_fn = unsafe extern "C" fn(game: *const retro_game_info) -> bool;
pub type retro_unload_game_fn = unsafe extern "C" fn();
pub type retro_get_region_fn = unsafe extern "C" fn() -> c_uint;
/// Valid until `retro_unload_game`; `NULL` if the core has no such memory.
pub type retro_get_memory_data_fn = unsafe extern "C" fn(id: c_uint) -> *mut c_void;
pub type retro_get_memory_size_fn = unsafe extern "C" fn(id: c_uint) -> usize;

#[cfg(test)]
mod tests {
    use super::*;
    use std::mem::{offset_of, size_of};

    #[test]
    fn line_log_constants_match_the_header() {
        let header = include_str!("../include/gth_line_log.h");
        let define = |name: &str| {
            let mut words = (header.lines())
                .map(|line| line.split_whitespace())
                .find(|words| words.clone().take(2).eq(["#define", name]))
                .unwrap_or_else(|| panic!("no {name} in gth_line_log.h"));
            let value = words.nth(2).expect("a value").trim_end_matches('u');
            match value.strip_prefix("0x") {
                Some(hex) => u32::from_str_radix(hex, 16).unwrap(),
                None => value.parse().unwrap(),
            }
        };
        assert_eq!(define("GTH_MEMORY_LINE_LOG"), GTH_MEMORY_LINE_LOG);
        assert_eq!(define("GTH_LINE_LOG_MAGIC"), GTH_LINE_LOG_MAGIC);
        assert_eq!(define("GTH_LINE_LOG_VERSION"), GTH_LINE_LOG_VERSION);
    }

    // Layouts a host and a C core must agree on, for the 64-bit targets we build (CI and the
    // Mac). 32-bit x86 aligns doubles in structs to 4, so `timing` would move there.
    #[cfg(target_pointer_width = "64")]
    #[test]
    fn struct_layouts_match_c() {
        assert_eq!(size_of::<retro_memory_descriptor>(), 64);
        assert_eq!(offset_of!(retro_memory_map, num_descriptors), 8);
        assert_eq!(size_of::<retro_input_descriptor>(), 24);
        assert_eq!(offset_of!(retro_system_info, need_fullpath), 24);
        assert_eq!(offset_of!(retro_system_info, block_extract), 25);
        assert_eq!(offset_of!(retro_system_av_info, timing), 24);
        assert_eq!(size_of::<retro_system_av_info>(), 40);
        assert_eq!(size_of::<retro_game_info>(), 32);
        assert_eq!(size_of::<retro_log_printf_t>(), 8);
        assert_eq!(offset_of!(gth_area_interface, get_area), 8);
        assert_eq!(size_of::<gth_area_interface>(), 16);
        assert_eq!(offset_of!(gth_control_interface, get_control), 8);
        assert_eq!(offset_of!(gth_control_interface, set_control), 16);
        assert_eq!(size_of::<gth_control_interface>(), 24);
    }
}
