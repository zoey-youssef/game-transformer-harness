//! Sound (docs/android.md, "Audio"): the core's samples resampled with the desktop's rate
//! control (`gth_play::audio`, docs/human-play.md, "Audio") into a queue the device pulls
//! from. [`Queue`] and [`Mixer`] are pure and host-tested; [`AudioOut`] adds the device
//! (cpal on AAudio) on Android and is silent elsewhere.

use std::collections::VecDeque;
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{Arc, Mutex, PoisonError};

use gth_play::audio::{Resampler, rate_step};

/// How much audio the queue aims to hold, as on the desktop: enough to ride out a late
/// frame, little enough that sound stays in step with the picture.
pub const TARGET_SECONDS: f64 = 0.05;

/// Interleaved stereo `f32` at the device's rate, shared by the game thread (pushes) and
/// the device's callback thread (pulls).
#[derive(Debug, Default)]
pub struct Queue {
    samples: Mutex<VecDeque<f32>>,
    /// Output frames the device wanted and the queue didn't have.
    underruns: AtomicU64,
}

impl Queue {
    /// Fills the device's buffer `out` (`channels` samples a frame): mono gets the mean of
    /// left and right, channels past the second get silence. Missing frames are silence
    /// and counted. Runs on the audio thread: it only locks, copies and returns.
    pub fn fill(&self, out: &mut [f32], channels: usize) {
        let mut samples = self.samples.lock().unwrap_or_else(PoisonError::into_inner);
        let mut missing = 0;
        for frame in out.chunks_mut(channels.max(1)) {
            let (l, r) = match (samples.pop_front(), samples.pop_front()) {
                (Some(l), Some(r)) => (l, r),
                _ => {
                    missing += 1;
                    (0.0, 0.0)
                }
            };
            for (c, out) in frame.iter_mut().enumerate() {
                *out = match (channels, c) {
                    (1, _) => (l + r) / 2.0,
                    (_, 0) => l,
                    (_, 1) => r,
                    _ => 0.0,
                };
            }
        }
        if missing > 0 {
            self.underruns.fetch_add(missing, Ordering::Relaxed);
        }
    }

    pub fn underruns(&self) -> u64 {
        self.underruns.load(Ordering::Relaxed)
    }

    /// Queued output frames.
    pub fn frames(&self) -> usize {
        self.samples
            .lock()
            .unwrap_or_else(PoisonError::into_inner)
            .len()
            / 2
    }

    /// Drops everything queued (on pause, so resuming doesn't play stale sound).
    pub fn clear(&self) {
        self.samples
            .lock()
            .unwrap_or_else(PoisonError::into_inner)
            .clear();
    }
}

/// The game thread's half: resamples each frame's samples into the [`Queue`], nudging the
/// ratio to keep about [`TARGET_SECONDS`] queued. No game frame is ever dropped or doubled
/// for audio.
#[derive(Debug)]
pub struct Mixer {
    queue: Arc<Queue>,
    resampler: Resampler,
    core_rate: f64,
    device_rate: f64,
}

impl Mixer {
    pub fn new(core_rate: f64, device_rate: f64) -> Result<Mixer, String> {
        for (what, rate) in [("core", core_rate), ("device", device_rate)] {
            if !rate.is_finite() || rate <= 0.0 {
                return Err(format!("the {what}'s sample rate is {rate}"));
            }
        }
        Ok(Mixer {
            queue: Arc::default(),
            resampler: Resampler::default(),
            core_rate,
            device_rate,
        })
    }

    /// The queue, for the device's callback.
    pub fn queue(&self) -> Arc<Queue> {
        self.queue.clone()
    }

    /// Queues one frame's samples (interleaved stereo at the core's rate).
    pub fn push(&mut self, input: &[i16]) {
        let target = (self.device_rate * TARGET_SECONDS) as usize;
        let mut samples = self
            .queue
            .samples
            .lock()
            .unwrap_or_else(PoisonError::into_inner);
        // Far behind the device (after a stall): drop the excess rather than lag.
        if samples.len() / 2 > 4 * target {
            let excess = samples.len() - 2 * target;
            samples.drain(..excess);
        }
        let step = rate_step(self.core_rate, self.device_rate, samples.len() / 2, target);
        self.resampler.process(input, step, &mut samples);
    }
}

/// The output device. `None` from [`open`](AudioOut::open) means the game plays silently
/// (no device, or not on Android), which is never an error.
pub struct AudioOut {
    mixer: Mixer,
    #[cfg(target_os = "android")]
    stream: cpal::Stream,
    playing: bool,
    /// Set by the device's error callback when the stream is gone for good (AAudio
    /// disconnects it when the route changes, e.g. headphones unplugged).
    lost: Arc<AtomicBool>,
}

impl AudioOut {
    /// Opens the default output device for a core producing `core_rate` samples a second.
    /// `Err` says why there is no sound, for a warning event.
    #[cfg(target_os = "android")]
    pub fn open(core_rate: f64) -> Result<AudioOut, String> {
        device::open(core_rate)
    }

    /// Off Android there is no device (host tests run the game thread silently).
    #[cfg(not(target_os = "android"))]
    pub fn open(_core_rate: f64) -> Result<AudioOut, String> {
        Err("no audio device off Android".to_owned())
    }

    /// Queues one frame's samples and starts the device on the first ones.
    pub fn push(&mut self, input: &[i16]) {
        self.mixer.push(input);
        if !self.playing {
            self.set_playing(true);
        }
    }

    /// Stops the device while paused (it would only count underruns) and restarts it.
    pub fn set_playing(&mut self, playing: bool) {
        self.playing = playing;
        if !playing {
            self.mixer.queue.clear();
        }
        #[cfg(target_os = "android")]
        device::set_playing(&self.stream, playing);
    }

    pub fn underruns(&self) -> u64 {
        self.mixer.queue.underruns()
    }

    /// Whether the device is gone and plays nothing more: drop this and
    /// [`open`](Self::open) again, which takes the new default route.
    pub fn lost(&self) -> bool {
        self.lost.load(Ordering::Relaxed)
    }
}

/// cpal on Android (AAudio). It needs `ndk_context` initialised with the app's context,
/// which `Native.setContext` does (`jni.rs`).
#[cfg(target_os = "android")]
mod device {
    use cpal::traits::{DeviceTrait, HostTrait, StreamTrait};
    use cpal::{FromSample, SampleFormat, SizedSample, Stream, StreamConfig};

    use super::{AudioOut, Mixer, Queue};
    use std::sync::Arc;
    use std::sync::atomic::{AtomicBool, Ordering};

    pub(super) fn open(core_rate: f64) -> Result<AudioOut, String> {
        let device = cpal::default_host()
            .default_output_device()
            .ok_or("no output device")?;
        let supported = device.default_output_config().map_err(|e| e.to_string())?;
        let config: StreamConfig = supported.config();
        let mixer = Mixer::new(core_rate, f64::from(config.sample_rate))?;
        let queue = mixer.queue();
        let lost = Arc::new(AtomicBool::new(false));
        let stream = match supported.sample_format() {
            SampleFormat::F32 => build::<f32>(&device, &config, queue, lost.clone()),
            SampleFormat::I16 => build::<i16>(&device, &config, queue, lost.clone()),
            other => return Err(format!("unsupported sample format {other}")),
        }?;
        Ok(AudioOut {
            mixer,
            stream,
            playing: false,
            lost,
        })
    }

    pub(super) fn set_playing(stream: &Stream, playing: bool) {
        // A failure here is a silent game, reported by the underrun counter staying 0.
        let _ = if playing {
            stream.play()
        } else {
            stream.pause()
        };
    }

    fn build<T: SizedSample + FromSample<f32>>(
        device: &cpal::Device,
        config: &StreamConfig,
        queue: Arc<Queue>,
        lost: Arc<AtomicBool>,
    ) -> Result<Stream, String> {
        let channels = usize::from(config.channels);
        // Kept by the callback, so it allocates only when the device's buffer grows.
        let mut scratch: Vec<f32> = Vec::new();
        device
            .build_output_stream(
                *config,
                move |data: &mut [T], _| {
                    scratch.resize(data.len(), 0.0);
                    queue.fill(&mut scratch, channels);
                    for (out, &sample) in data.iter_mut().zip(&scratch) {
                        *out = T::from_sample(sample);
                    }
                },
                // Runs on AAudio's error thread: only flag it, the game thread reopens.
                // Underruns (`Xrun`) are counted by the queue; the rest leave the stream
                // playing.
                move |error: cpal::Error| {
                    if matches!(
                        error.kind(),
                        cpal::ErrorKind::DeviceNotAvailable | cpal::ErrorKind::StreamInvalidated
                    ) {
                        lost.store(true, Ordering::Relaxed);
                    }
                },
                None,
            )
            .map_err(|e| e.to_string())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_queue_fills_every_channel_layout_and_counts_what_is_missing() {
        let mut mixer = Mixer::new(48000.0, 48000.0).unwrap();
        let queue = mixer.queue();
        // Left at +0.5 and right at -0.5 throughout.
        mixer.push(&[16384, -16384].repeat(100));
        assert!(queue.frames() >= 90, "{}", queue.frames());
        // The first output frames interpolate from silence: skip them.
        queue.fill(&mut [0.0; 8], 2);
        let mut stereo = [9.0f32; 4];
        queue.fill(&mut stereo, 2);
        for frame in stereo.as_chunks::<2>().0 {
            assert!(
                (frame[0] - 0.5).abs() < 0.01 && (frame[1] + 0.5).abs() < 0.01,
                "{stereo:?}"
            );
        }
        let mut mono = [9.0f32; 2];
        queue.fill(&mut mono, 1);
        assert!(
            mono.iter().all(|m| m.abs() < 0.01),
            "left and right cancel: {mono:?}"
        );
        let mut quad = [9.0f32; 4];
        queue.fill(&mut quad, 4);
        assert!(
            quad[0] > 0.4 && quad[1] < -0.4 && quad[2..] == [0.0, 0.0],
            "{quad:?}"
        );
        assert_eq!(queue.underruns(), 0);
        queue.clear();
        let mut empty = [9.0f32; 6];
        queue.fill(&mut empty, 2);
        assert_eq!(empty, [0.0; 6]);
        assert_eq!(queue.underruns(), 3);
    }

    #[test]
    fn a_stalled_device_does_not_let_the_queue_grow_without_bound() {
        let mut mixer = Mixer::new(48000.0, 48000.0).unwrap();
        let target = (48000.0 * TARGET_SECONDS) as usize;
        let frame = vec![0i16; 2 * 800]; // one 60 fps frame of samples
        for _ in 0..600 {
            mixer.push(&frame);
        }
        assert!(
            mixer.queue().frames() <= 4 * target + 900,
            "{}",
            mixer.queue().frames()
        );
        assert!(Mixer::new(0.0, 48000.0).is_err());
        assert!(Mixer::new(44100.0, f64::NAN).is_err());
    }
}
