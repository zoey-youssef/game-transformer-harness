//! The picture (docs/android.md, "Display"): the core's frame, cropped and rotated as on
//! the desktop (`gth_play::display::Screen`), scaled by a whole number in Rust and handed
//! to a [`Target`]: the `Surface`'s `ANativeWindow` on the phone ([`window`]), a fake in
//! host tests.
//!
//! Who scales what: the buffer posted to the window is the shown picture times the largest
//! whole number that fits the view's width ([`buffer_scale`]), so pixels stay sharp. The
//! app sizes the `SurfaceView` (full width at the game's aspect ratio, or exactly the
//! buffer's size in integer mode, from [`Event::Video`]) and Android's compositor stretches
//! the buffer to the view, which is less than one whole step of scaling.

use gth_config::GameConfig;
use gth_core::{AvInfo, Core};
use gth_frame::Rotation;
use gth_play::display::{Screen, rotation};

use crate::events::Event;

/// Where frames go. Called only from the game thread.
pub trait Target: Send {
    /// The view's size in physical pixels (the window's own size, before any buffer
    /// geometry is set).
    fn view_size(&self) -> (usize, usize);

    /// Shows `pixels`, a `width` x `height` image of `0x00RRGGBB` rows with no padding. An
    /// error is a lost frame, not a lost game: the caller warns once and goes on.
    fn present(&mut self, pixels: &[u32], width: usize, height: usize) -> Result<(), String>;
}

/// The whole-number scale of the buffer for a picture `shown_width` wide in a view
/// `view_width` wide: the largest that fits, at least 1.
pub fn buffer_scale(shown_width: usize, view_width: usize) -> usize {
    (view_width / shown_width.max(1)).max(1)
}

/// The width-to-height ratio to show a `shown` picture at: the core's display aspect ratio
/// (`av.aspect_ratio`) carried through the game's crop and rotation. Pixels of a 4:3 game
/// are rarely square, so this isn't `shown.0 / shown.1`.
///
/// Most cores give the aspect of their whole `frame` as drawn, but a core that draws a
/// vertical game on its side may give the upright picture's (FBNeo: 0.75 for Gunbird's
/// 320x224 frame). So for a rotated game only, an aspect on the other side of 1 from the
/// frame's own shape (below 1 for a landscape frame, above 1 for a portrait one) is taken
/// as the turned picture's, and the frame's is its inverse. An unrotated game's aspect is
/// always the frame's: ALE gives 4:3 for its portrait 160x210 frame, whose pixels are wide
/// (docs/android.md, "Display").
pub fn shown_aspect(
    av: &AvInfo,
    frame: (usize, usize),
    shown: (usize, usize),
    rotated: bool,
) -> f32 {
    let turned = rotated
        && ((frame.0 > frame.1 && av.aspect_ratio < 1.0)
            || (frame.0 < frame.1 && av.aspect_ratio > 1.0));
    let frame_aspect = if turned {
        1.0 / av.aspect_ratio
    } else {
        av.aspect_ratio
    };
    // How wide one core pixel is shown, relative to its height.
    let pixel = frame_aspect * frame.1 as f32 / frame.0 as f32;
    let (w, h) = (shown.0 as f32, shown.1 as f32);
    if rotated {
        w / (h * pixel)
    } else {
        w * pixel / h
    }
}

/// The game thread's display half.
pub struct Display {
    screen: Screen,
    rotated: bool,
    target: Option<Box<dyn Target>>,
    /// The scaled picture, kept between frames so showing allocates nothing.
    pixels: Vec<u32>,
    /// The last shown size announced with [`Event::Video`].
    announced: Option<(usize, usize)>,
    /// Whether the current target's failure has been reported.
    warned: bool,
}

impl Display {
    pub fn new(game: &GameConfig) -> Display {
        Display {
            screen: Screen::new(game),
            rotated: rotation(game.orientation) != Rotation::None,
            target: None,
            pixels: Vec::new(),
            announced: None,
            warned: false,
        }
    }

    /// `Native.setSurface` (`Some`) and `Native.clearSurface` (`None`). Dropping the old
    /// target releases its window, which must happen before `surfaceDestroyed` returns:
    /// `Runtime::clear_surface` waits for it.
    pub fn set_target(&mut self, target: Option<Box<dyn Target>>) {
        self.target = target;
        self.warned = false;
    }

    /// Shows the core's current frame, if there is a target. Returns what the app must
    /// hear: [`Event::Video`] when the shown size changed (also without a target, so the
    /// app can lay the view out before the surface exists), a warning on the first failed
    /// present of a target.
    pub fn show(&mut self, core: &Core) -> Vec<Event> {
        let mut events = Vec::new();
        let av = core.av_info();
        let converted = core.with_frame(|frame| {
            if frame.width == 0 || frame.height == 0 {
                return Ok(None); // nothing drawn yet (right after a load)
            }
            let size = (frame.width, frame.height);
            self.screen.convert(frame).map(|shown| Some((size, shown)))
        });
        let (frame, shown) = match converted {
            Ok(Some(sizes)) => sizes,
            Ok(None) => return events,
            Err(message) => {
                events.push(Event::Warning { message });
                return events;
            }
        };
        if self.announced != Some(shown) {
            self.announced = Some(shown);
            events.push(Event::Video {
                width: shown.0 as u32,
                height: shown.1 as u32,
                aspect: shown_aspect(&av, frame, shown, self.rotated),
            });
        }
        let Some(target) = &mut self.target else {
            return events;
        };
        let scale = buffer_scale(shown.0, target.view_size().0);
        let (width, height) = (shown.0 * scale, shown.1 * scale);
        self.pixels.resize(width * height, 0);
        self.screen.draw(&mut self.pixels, width, height);
        if let Err(error) = target.present(&self.pixels, width, height)
            && !self.warned
        {
            self.warned = true;
            events.push(Event::Warning {
                message: format!("cannot show the frame: {error}"),
            });
        }
        events
    }
}

/// The phone's target: the `ANativeWindow` behind the Play screen's `SurfaceView`.
#[cfg(target_os = "android")]
pub mod window {
    use ndk::hardware_buffer_format::HardwareBufferFormat;
    use ndk::native_window::NativeWindow;

    use super::Target;

    /// Holds a reference on the window until dropped.
    pub struct WindowTarget {
        window: NativeWindow,
        /// The view's size, as `surfaceChanged` reported it. Never read from the window:
        /// once `set_buffers_geometry` has run (for this or an earlier target on the same
        /// surface), `width()`/`height()` report the buffer's size, not the view's.
        view: (usize, usize),
        /// The geometry last set, to set it only when it changes.
        geometry: (usize, usize),
    }

    impl WindowTarget {
        pub fn new(window: NativeWindow, view: (usize, usize)) -> WindowTarget {
            WindowTarget {
                window,
                view,
                geometry: (0, 0),
            }
        }
    }

    impl Target for WindowTarget {
        fn view_size(&self) -> (usize, usize) {
            self.view
        }

        // TODO(B2b): check on the phone, with validation of what the user sees: colours
        // (R and B not swapped), no skew (stride), no tearing, and the time of a present
        // (E1 reports frame-run-to-present). This body is written from the NDK's docs and
        // has never run: CI only compiles it. Keep the contract in `Target::present`.
        // Also check a resize: fold and unfold while paused and while playing, and see
        // that the picture's scale follows the new width (`setSurface` arrives again with
        // the new size, and a new target sets the buffer geometry afresh).
        fn present(&mut self, pixels: &[u32], width: usize, height: usize) -> Result<(), String> {
            if self.geometry != (width, height) {
                let (w, h) = (
                    i32::try_from(width).map_err(|e| e.to_string())?,
                    i32::try_from(height).map_err(|e| e.to_string())?,
                );
                self.window
                    .set_buffers_geometry(w, h, Some(HardwareBufferFormat::R8G8B8X8_UNORM))
                    .map_err(|e| format!("set_buffers_geometry: {e}"))?;
                self.geometry = (width, height);
            }
            let mut buffer = self.window.lock(None).map_err(|e| format!("lock: {e}"))?;
            let (stride, rows, columns) = (buffer.stride(), buffer.height(), buffer.width());
            let bytes = buffer.bytes().ok_or("the window's buffer isn't 32-bit")?;
            // R8G8B8X8 is the bytes R, G, B, X in memory; `pixels` are 0x00RRGGBB values.
            for (row, line) in pixels.chunks_exact(width).take(rows).enumerate() {
                let out = &mut bytes[row * stride * 4..];
                for (pixel, out) in line.iter().take(columns).zip(out.as_chunks_mut::<4>().0) {
                    let [b, g, r, _] = pixel.to_le_bytes();
                    out[0].write(r);
                    out[1].write(g);
                    out[2].write(b);
                    out[3].write(0xff);
                }
            }
            Ok(()) // dropping `buffer` unlocks and posts it
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_buffer_scale_is_the_largest_whole_number_that_fits_the_width() {
        assert_eq!(buffer_scale(240, 1080), 4);
        assert_eq!(buffer_scale(320, 1080), 3);
        assert_eq!(buffer_scale(1080, 1080), 1);
        // A picture wider than the view is posted unscaled; the compositor shrinks it.
        assert_eq!(buffer_scale(1200, 1080), 1);
        assert_eq!(buffer_scale(0, 1080), 1080);
    }

    #[test]
    fn the_aspect_follows_crop_and_rotation() {
        let av = |aspect_ratio| AvInfo {
            base_width: 320,
            base_height: 240,
            max_width: 320,
            max_height: 240,
            aspect_ratio,
            fps: 60.0,
            sample_rate: 44100.0,
        };
        // Square pixels: the shown size's own ratio, either way up.
        let square = av(4.0 / 3.0);
        assert!((shown_aspect(&square, (320, 240), (320, 240), false) - 4.0 / 3.0).abs() < 1e-6);
        assert!((shown_aspect(&square, (320, 240), (240, 320), true) - 0.75).abs() < 1e-6);
        // Cropping 8 rows keeps the pixels' shape, so the picture gets wider.
        assert!(
            (shown_aspect(&square, (320, 240), (320, 232), false) - 320.0 / 232.0).abs() < 1e-6
        );
        // Wide pixels (a 256x240 frame shown 4:3): a rotated crop keeps them tall.
        let wide = av(4.0 / 3.0);
        let pixel = 4.0 / 3.0 * 240.0 / 256.0;
        let rotated = shown_aspect(&wide, (256, 240), (240, 256), true);
        assert!((rotated - 240.0 / (256.0 * pixel)).abs() < 1e-6);
    }

    #[test]
    fn an_aspect_for_the_turned_picture_is_not_turned_again() {
        let av = |base_width, base_height, aspect_ratio| AvInfo {
            base_width,
            base_height,
            max_width: base_width,
            max_height: base_height,
            aspect_ratio,
            fps: 60.0,
            sample_rate: 44100.0,
        };
        // FBNeo's Gunbird: a 320x224 frame on its side, reported at the upright 3:4.
        let gunbird = av(320, 224, 0.75);
        let full = shown_aspect(&gunbird, (320, 224), (224, 320), true);
        assert!((full - 0.75).abs() < 1e-6, "{full}");
        // A crop of the frame's rows (the upright picture's columns) narrows it.
        let cropped = shown_aspect(&gunbird, (320, 224), (200, 320), true);
        assert!((cropped - 0.75 * 200.0 / 224.0).abs() < 1e-6, "{cropped}");
        // The mirror case: a portrait frame reported at the turned picture's 4:3.
        let portrait = av(224, 320, 4.0 / 3.0);
        let shown = shown_aspect(&portrait, (224, 320), (320, 224), true);
        assert!((shown - 4.0 / 3.0).abs() < 1e-6, "{shown}");
        // An aspect on the frame's own side of 1 is still the frame's.
        let frame_own = av(224, 320, 0.75);
        let shown = shown_aspect(&frame_own, (224, 320), (320, 224), true);
        assert!((shown - 4.0 / 3.0).abs() < 1e-6, "{shown}");
        // ALE: a portrait 160x210 frame of wide pixels at 4:3, unrotated, is the frame's
        // own aspect, never a turned picture's.
        let atari = av(160, 210, 4.0 / 3.0);
        let shown = shown_aspect(&atari, (160, 210), (160, 210), false);
        assert!((shown - 4.0 / 3.0).abs() < 1e-6, "{shown}");
    }
}
