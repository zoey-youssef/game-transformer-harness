//! The JNI exports: `io.github.zoeyyoussef.gth.Native`'s `external fun`s
//! (`android/app/src/main/kotlin/io/github/zoeyyoussef/gth/Native.kt`), one function each,
//! in the same order. docs/android.md, "JNI contract", is the table of both sides: change
//! all three together.
//!
//! This file is glue: it converts arguments, finds the open [`Runtime`] and calls it. Logic
//! belongs in the module it is about. The `jni` crate builds for every target, so host CI
//! compiles and lints all of this; only the lines marked `target_os = "android"` wait for
//! the android job.
//!
//! Errors: a failed call throws `NativeException` (one Kotlin class, the message is for
//! the user) and returns the type's zero. A panic is caught at the boundary (by
//! `EnvUnowned::with_env`) and thrown the same way, so nothing unwinds into the JVM.
//!
//! Handles: `open` returns a handle and every other call takes it. One game is open at a
//! time (one core per process), so the handle only guards against a call that outlives its
//! game: a stale handle throws rather than touching the next game.

use std::fmt::Display;
use std::sync::{Mutex, MutexGuard, PoisonError};

use jni::errors::ErrorPolicy;
use jni::objects::{JObject, JString};
use jni::strings::JNIString;
use jni::sys::{jboolean, jfloat, jint, jlong};
use jni::{Env, EnvUnowned, jni_str};

use crate::bindings::KeyAction;
use crate::config::{CHECKS_EVERY, OpenConfig, SPLIT_SECONDS};
use crate::library::library_json;
use crate::runtime::Runtime;

/// The open game and its handle.
static OPEN: Mutex<Option<(jlong, Runtime)>> = Mutex::new(None);

/// The last handle given out. Handles are never reused, and never 0.
static LAST_HANDLE: Mutex<jlong> = Mutex::new(0);

fn open_slot() -> MutexGuard<'static, Option<(jlong, Runtime)>> {
    OPEN.lock().unwrap_or_else(PoisonError::into_inner)
}

/// Runs `call` on the open game if `handle` is its handle.
fn with_runtime<R>(handle: jlong, call: impl FnOnce(&Runtime) -> R) -> Result<R, Failure> {
    match &*open_slot() {
        Some((open, runtime)) if *open == handle => Ok(call(runtime)),
        _ => Err(Failure(format!("no open game has handle {handle}"))),
    }
}

/// What a native call failed with: the message of the `NativeException`.
#[derive(Debug)]
struct Failure(String);

impl From<String> for Failure {
    fn from(message: String) -> Failure {
        Failure(message)
    }
}

impl From<jni::errors::Error> for Failure {
    fn from(error: jni::errors::Error) -> Failure {
        Failure(format!("JNI: {error}"))
    }
}

impl Display for Failure {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str(&self.0)
    }
}

/// Throws `NativeException(message)` and returns the type's zero.
struct ThrowNative;

impl ThrowNative {
    fn throw<T: Default>(env: &mut Env<'_>, message: &str) -> jni::errors::Result<T> {
        if !env.exception_check() {
            // `throw_new` reports the exception it just raised as an error: that is the
            // exception we want Kotlin to see, not a failure.
            let _ = env.throw_new(
                jni_str!("io/github/zoeyyoussef/gth/NativeException"),
                JNIString::from(message),
            );
        }
        Ok(T::default())
    }
}

impl<T: Default> ErrorPolicy<T, Failure> for ThrowNative {
    type Captures<'unowned_env_local: 'native_method, 'native_method> = ();

    fn on_error<'unowned_env_local: 'native_method, 'native_method>(
        env: &mut Env<'unowned_env_local>,
        _captures: &mut (),
        error: Failure,
    ) -> jni::errors::Result<T> {
        Self::throw(env, &error.0)
    }

    fn on_panic<'unowned_env_local: 'native_method, 'native_method>(
        env: &mut Env<'unowned_env_local>,
        _captures: &mut (),
        payload: Box<dyn std::any::Any + Send + 'static>,
    ) -> jni::errors::Result<T> {
        let what = payload
            .downcast_ref::<String>()
            .map(String::as_str)
            .or_else(|| payload.downcast_ref::<&'static str>().copied())
            .unwrap_or("no message");
        let message = format!("internal error (panic): {what}");
        // A payload whose drop panics would unwind into the JVM: leak it instead.
        std::mem::forget(payload);
        Self::throw(env, &message)
    }
}

/// `external fun setContext(context: Context)`: once per process, before any other call
/// (`GthApp.onCreate`). Gives the audio device (cpal, through `ndk_context`) the JVM and
/// the application context. A no-op off Android.
#[unsafe(no_mangle)]
pub extern "system" fn Java_io_github_zoeyyoussef_gth_Native_setContext<'local>(
    mut env: EnvUnowned<'local>,
    _this: JObject<'local>,
    context: JObject<'local>,
) {
    env.with_env(|env| -> Result<(), Failure> {
        #[cfg(target_os = "android")]
        android::init(env, &context)?;
        #[cfg(not(target_os = "android"))]
        let _ = (env, &context);
        Ok(())
    })
    .resolve::<ThrowNative>();
}

/// `external fun checksEvery(): Int`: the fixed desync-check interval, for Settings.
#[unsafe(no_mangle)]
pub extern "system" fn Java_io_github_zoeyyoussef_gth_Native_checksEvery<'local>(
    _env: EnvUnowned<'local>,
    _this: JObject<'local>,
) -> jint {
    CHECKS_EVERY.get() as jint
}

/// `external fun splitSeconds(): Int`: how long a recording runs before it is split.
#[unsafe(no_mangle)]
pub extern "system" fn Java_io_github_zoeyyoussef_gth_Native_splitSeconds<'local>(
    _env: EnvUnowned<'local>,
    _this: JObject<'local>,
) -> jint {
    SPLIT_SECONDS as jint
}

/// `external fun buildInfo(): String`: the harness build as a JSON object
/// (`gth_build_info::build_info`), for the About screen and bug reports.
#[unsafe(no_mangle)]
pub extern "system" fn Java_io_github_zoeyyoussef_gth_Native_buildInfo<'local>(
    mut env: EnvUnowned<'local>,
    _this: JObject<'local>,
) -> JString<'local> {
    env.with_env(|env| -> Result<JString<'local>, Failure> {
        let info = serde_json::to_string(&gth_build_info::build_info()).expect("it serializes");
        Ok(env.new_string(info)?)
    })
    .resolve::<ThrowNative>()
}

/// `external fun library(queryJson: String): String`: the game list with what each game
/// still needs (`library.rs`). Slow (hashes ROMs and cores): call off the UI thread.
#[unsafe(no_mangle)]
pub extern "system" fn Java_io_github_zoeyyoussef_gth_Native_library<'local>(
    mut env: EnvUnowned<'local>,
    _this: JObject<'local>,
    query_json: JString<'local>,
) -> JString<'local> {
    env.with_env(|env| -> Result<JString<'local>, Failure> {
        let query = query_json.try_to_string(env)?;
        Ok(env.new_string(library_json(&query)?)?)
    })
    .resolve::<ThrowNative>()
}

/// `external fun open(configJson: String): Long`: loads the game and starts the game
/// thread, paused (`Runtime::open`). Slow: call off the UI thread. Throws when a game is
/// already open: close it first.
#[unsafe(no_mangle)]
pub extern "system" fn Java_io_github_zoeyyoussef_gth_Native_open<'local>(
    mut env: EnvUnowned<'local>,
    _this: JObject<'local>,
    config_json: JString<'local>,
) -> jlong {
    env.with_env(|env| -> Result<jlong, Failure> {
        let config = OpenConfig::parse(&config_json.try_to_string(env)?)?;
        // Held across the load, so two opens can't both load a core.
        let mut slot = open_slot();
        if slot.is_some() {
            return Err(Failure("a game is already open: close it first".to_owned()));
        }
        let runtime = Runtime::open(config)?;
        let mut last = LAST_HANDLE.lock().unwrap_or_else(PoisonError::into_inner);
        *last += 1;
        *slot = Some((*last, runtime));
        Ok(*last)
    })
    .resolve::<ThrowNative>()
}

/// `external fun close(handle: Long)`: finishes the recording, saves the resume state,
/// stops the game thread and unloads the core. Blocks until done. Events not yet read are
/// dropped: read `events` first if they matter (the app calls `pause`, `events`, `close`).
#[unsafe(no_mangle)]
pub extern "system" fn Java_io_github_zoeyyoussef_gth_Native_close<'local>(
    mut env: EnvUnowned<'local>,
    _this: JObject<'local>,
    handle: jlong,
) {
    env.with_env(|_env| -> Result<(), Failure> {
        let mut slot = open_slot();
        match slot.take() {
            Some((open, mut runtime)) if open == handle => {
                runtime.close();
                Ok(())
            }
            other => {
                *slot = other;
                Err(Failure(format!("no open game has handle {handle}")))
            }
        }
    })
    .resolve::<ThrowNative>();
}

/// `external fun setSurface(handle: Long, surface: Surface, width: Int, height: Int)`: from
/// `SurfaceHolder.Callback.surfaceChanged`, with its `width` and `height` (the view's
/// size in pixels, which the window itself stops reporting once a buffer size is set).
/// Frames are shown on it from the next one. Call it again whenever the size changes.
#[unsafe(no_mangle)]
pub extern "system" fn Java_io_github_zoeyyoussef_gth_Native_setSurface<'local>(
    mut env: EnvUnowned<'local>,
    _this: JObject<'local>,
    handle: jlong,
    surface: JObject<'local>,
    width: jint,
    height: jint,
) {
    env.with_env(|env| -> Result<(), Failure> {
        let view = view_size(width, height)?;
        #[cfg(target_os = "android")]
        {
            let target = android::window_target(env, &surface, view)?;
            with_runtime(handle, |runtime| runtime.set_surface(target))
        }
        #[cfg(not(target_os = "android"))]
        {
            let _ = (env, &surface, view);
            with_runtime(handle, |_| ())
        }
    })
    .resolve::<ThrowNative>();
}

/// `external fun clearSurface(handle: Long)`: from `surfaceDestroyed`. Blocks until the
/// game thread has let go of the window.
#[unsafe(no_mangle)]
pub extern "system" fn Java_io_github_zoeyyoussef_gth_Native_clearSurface<'local>(
    mut env: EnvUnowned<'local>,
    _this: JObject<'local>,
    handle: jlong,
) {
    env.with_env(|_env| with_runtime(handle, Runtime::clear_surface))
        .resolve::<ThrowNative>();
}

/// `external fun controllerAdded(handle: Long, deviceId: Int, name: String)`: a controller
/// the app found (`InputDevice`, source gamepad or joystick), at open and on hotplug.
/// Loads its bindings file, writing the template first if the model is new; throws when
/// the file is invalid (the message names it), and the controller then does nothing.
#[unsafe(no_mangle)]
pub extern "system" fn Java_io_github_zoeyyoussef_gth_Native_controllerAdded<'local>(
    mut env: EnvUnowned<'local>,
    _this: JObject<'local>,
    handle: jlong,
    device_id: jint,
    name: JString<'local>,
) {
    env.with_env(|env| -> Result<(), Failure> {
        let name = name.try_to_string(env)?;
        with_runtime(handle, |runtime| {
            runtime
                .input()
                .add(runtime.bindings_dir(), device_id, &name)
        })??;
        Ok(())
    })
    .resolve::<ThrowNative>();
}

/// `external fun controllerRemoved(handle: Long, deviceId: Int)`: releases what it held.
#[unsafe(no_mangle)]
pub extern "system" fn Java_io_github_zoeyyoussef_gth_Native_controllerRemoved<'local>(
    mut env: EnvUnowned<'local>,
    _this: JObject<'local>,
    handle: jlong,
    device_id: jint,
) {
    env.with_env(|_env| with_runtime(handle, |runtime| runtime.input().remove(device_id)))
        .resolve::<ThrowNative>();
}

/// `external fun key(handle: Long, deviceId: Int, keyCode: Int, down: Boolean): Boolean`:
/// a `KeyEvent` from `dispatchKeyEvent`. Returns whether it was consumed: `false` means
/// Android handles it (volume, Back, an unknown controller).
#[unsafe(no_mangle)]
pub extern "system" fn Java_io_github_zoeyyoussef_gth_Native_key<'local>(
    mut env: EnvUnowned<'local>,
    _this: JObject<'local>,
    handle: jlong,
    device_id: jint,
    key_code: jint,
    down: jboolean,
) -> jboolean {
    env.with_env(|_env| {
        with_runtime(handle, |runtime| {
            match runtime.input().key(device_id, key_code, down) {
                KeyAction::Unbound => false,
                KeyAction::Button | KeyAction::Consumed => true,
                KeyAction::Hotkey(hotkey) => {
                    runtime.hotkey(hotkey);
                    true
                }
            }
        })
    })
    .resolve::<ThrowNative>()
}

/// `external fun axes(handle: Long, deviceId: Int, x: Float, y: Float, z: Float, rz:
/// Float, hatX: Float, hatY: Float): Boolean`: a joystick `MotionEvent`'s `AXIS_X`,
/// `AXIS_Y`, `AXIS_Z`, `AXIS_RZ`, `AXIS_HAT_X`, `AXIS_HAT_Y`, as Android gives them (y
/// down). Returns whether the controller is known.
#[unsafe(no_mangle)]
pub extern "system" fn Java_io_github_zoeyyoussef_gth_Native_axes<'local>(
    mut env: EnvUnowned<'local>,
    _this: JObject<'local>,
    handle: jlong,
    device_id: jint,
    x: jfloat,
    y: jfloat,
    z: jfloat,
    rz: jfloat,
    hat_x: jfloat,
    hat_y: jfloat,
) -> jboolean {
    env.with_env(|_env| {
        with_runtime(handle, |runtime| {
            runtime.input().axes(device_id, x, y, z, rz, hat_x, hat_y)
        })
    })
    .resolve::<ThrowNative>()
}

/// `external fun pause(handle: Long)`: stops play. Blocks until the recording is finished
/// and the resume state saved, so `onPause` can return safely.
#[unsafe(no_mangle)]
pub extern "system" fn Java_io_github_zoeyyoussef_gth_Native_pause<'local>(
    mut env: EnvUnowned<'local>,
    _this: JObject<'local>,
    handle: jlong,
) {
    env.with_env(|_env| with_runtime(handle, Runtime::pause))
        .resolve::<ThrowNative>();
}

/// `external fun hold(handle: Long)`: the player's pause (a tap). Stops play but keeps the
/// recording open, so the pause menu can rewind. Returns at once.
#[unsafe(no_mangle)]
pub extern "system" fn Java_io_github_zoeyyoussef_gth_Native_hold<'local>(
    mut env: EnvUnowned<'local>,
    _this: JObject<'local>,
    handle: jlong,
) {
    env.with_env(|_env| with_runtime(handle, Runtime::hold))
        .resolve::<ThrowNative>();
}

/// `external fun resume(handle: Long)`: starts play (and a recording), or goes on after a
/// rewind.
#[unsafe(no_mangle)]
pub extern "system" fn Java_io_github_zoeyyoussef_gth_Native_resume<'local>(
    mut env: EnvUnowned<'local>,
    _this: JObject<'local>,
    handle: jlong,
) {
    env.with_env(|_env| with_runtime(handle, Runtime::resume))
        .resolve::<ThrowNative>();
}

/// `external fun rewind(handle: Long)`: the pause menu's rewind, as the hotkey.
#[unsafe(no_mangle)]
pub extern "system" fn Java_io_github_zoeyyoussef_gth_Native_rewind<'local>(
    mut env: EnvUnowned<'local>,
    _this: JObject<'local>,
    handle: jlong,
) {
    env.with_env(|_env| with_runtime(handle, Runtime::rewind))
        .resolve::<ThrowNative>();
}

/// `external fun events(handle: Long): String`: what happened since the last call, one
/// JSON object per line (`events.rs`), `""` when nothing did. The app polls it (a few
/// times a second while playing, and after `pause`).
#[unsafe(no_mangle)]
pub extern "system" fn Java_io_github_zoeyyoussef_gth_Native_events<'local>(
    mut env: EnvUnowned<'local>,
    _this: JObject<'local>,
    handle: jlong,
) -> JString<'local> {
    env.with_env(|env| -> Result<JString<'local>, Failure> {
        let lines = with_runtime(handle, |runtime| runtime.events().drain_json_lines())?;
        Ok(env.new_string(lines)?)
    })
    .resolve::<ThrowNative>()
}

/// `setSurface`'s size, refused unless both are positive: a 0-wide view has no scale.
fn view_size(width: jint, height: jint) -> Result<(usize, usize), Failure> {
    match (usize::try_from(width), usize::try_from(height)) {
        (Ok(width), Ok(height)) if width > 0 && height > 0 => Ok((width, height)),
        _ => Err(Failure(format!(
            "setSurface: the view's size is {width}x{height}"
        ))),
    }
}

/// The lines that need Android's own libraries.
#[cfg(target_os = "android")]
mod android {
    use jni::Env;
    use jni::objects::JObject;
    use ndk::native_window::NativeWindow;

    use super::Failure;
    use crate::display::Target;
    use crate::display::window::WindowTarget;

    // TODO(B2b): check on the phone that sound plays (cpal panics without this context).
    /// Gives `ndk_context` the JVM and the application context, once per process: a later
    /// call (an `Application` created again in the same process) changes nothing and
    /// succeeds, because `initialize_android_context` asserts it runs once and the
    /// application context is the process's for its whole life.
    pub(super) fn init(env: &mut Env<'_>, context: &JObject<'_>) -> Result<(), Failure> {
        static DONE: std::sync::Once = std::sync::Once::new();
        if DONE.is_completed() {
            return Ok(());
        }
        let vm = env.get_java_vm()?;
        // The application context lives as long as the process, and so must this
        // reference: `ndk_context` keeps the raw pointer for good.
        let context = env.new_global_ref(context)?;
        DONE.call_once(|| {
            let raw = context.as_raw();
            std::mem::forget(context);
            // SAFETY: `vm` is this process's JavaVM and `raw` a global reference to its
            // application `Context` that is never deleted (forgotten above), which is what
            // `initialize_android_context` requires; `DONE` makes this the only call.
            unsafe { ndk_context::initialize_android_context(vm.get_raw().cast(), raw.cast()) };
        });
        Ok(())
    }

    pub(super) fn window_target(
        env: &mut Env<'_>,
        surface: &JObject<'_>,
        view: (usize, usize),
    ) -> Result<Box<dyn Target>, Failure> {
        if surface.is_null() {
            return Err(Failure("setSurface: the surface is null".to_owned()));
        }
        // SAFETY: `env` is the calling thread's valid JNIEnv and `surface` a live local
        // reference to an `android.view.Surface` (Kotlin's parameter type), which is all
        // `ANativeWindow_fromSurface` needs. The casts only change which `jni-sys` version
        // names the same C types.
        let window =
            unsafe { NativeWindow::from_surface(env.get_raw().cast(), surface.as_raw().cast()) }
                .ok_or_else(|| Failure("setSurface: the surface has no window".to_owned()))?;
        Ok(Box::new(WindowTarget::new(window, view)))
    }
}
