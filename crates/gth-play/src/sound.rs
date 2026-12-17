//! The core's audio on the default output device, through cpal (docs/human-play.md, "Audio").
//! Behind the `sound` feature.

use std::collections::VecDeque;
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{Arc, Mutex, MutexGuard, PoisonError};

use cpal::traits::{DeviceTrait, HostTrait, StreamTrait};
use cpal::{ErrorKind, FromSample, SampleFormat, SizedSample, Stream, StreamConfig};

use crate::audio::{Resampler, rate_step};

/// What the device's callbacks and the player share.
#[derive(Default)]
struct Shared {
    queue: Mutex<VecDeque<f32>>,
    /// Output frames the device wanted and the queue didn't have.
    underruns: AtomicU64,
    /// The stream is dead: its device went away or changed.
    failed: AtomicBool,
}

/// The output device's stream and its queue.
pub struct Sound {
    /// Started by the first samples, so it doesn't underrun while the window opens.
    stream: Stream,
    started: bool,
    shared: Arc<Shared>,
    /// Seconds of sound the queue aims to hold.
    target: f64,
    resampler: Resampler,
    core_rate: f64,
    device_rate: f64,
}

impl Sound {
    /// Opens the default output device for a core's sound at `core_rate` samples a second. The
    /// queue aims to hold `target` seconds: enough to ride out a late frame, little enough
    /// that sound stays in step with the picture.
    pub fn open(core_rate: f64, target: f64) -> Result<Sound, String> {
        if !core_rate.is_finite() || core_rate <= 0.0 {
            return Err(format!("the core's sample rate is {core_rate}"));
        }
        let device = cpal::default_host()
            .default_output_device()
            .ok_or("no output device")?;
        let supported = device.default_output_config().map_err(|e| e.to_string())?;
        let config: StreamConfig = supported.config();
        let shared = Arc::new(Shared::default());
        let stream = match supported.sample_format() {
            SampleFormat::F32 => build::<f32>(&device, &config, &shared),
            SampleFormat::I16 => build::<i16>(&device, &config, &shared),
            SampleFormat::U16 => build::<u16>(&device, &config, &shared),
            SampleFormat::I32 => build::<i32>(&device, &config, &shared),
            other => return Err(format!("unsupported sample format {other}")),
        }?;
        Ok(Sound {
            stream,
            started: false,
            shared,
            target,
            resampler: Resampler::default(),
            core_rate,
            device_rate: f64::from(config.sample_rate),
        })
    }

    /// From now on the queue aims to hold `target` seconds.
    pub fn set_target(&mut self, target: f64) {
        self.target = target;
    }

    /// Fills the queue up to its target with silence, so that a low target doesn't run dry
    /// over the first frames of play.
    pub fn prime(&mut self) {
        let samples = 2 * (self.device_rate * self.target) as usize;
        let mut queue = lock(&self.shared.queue);
        if queue.len() < samples {
            queue.resize(samples, 0.0);
        }
    }

    /// Queues one frame's samples (interleaved stereo at the core's rate).
    pub fn push(&mut self, samples: &[i16]) {
        let target = (self.device_rate * self.target) as usize;
        let mut queue = lock(&self.shared.queue);
        let queued = queue.len() / 2;
        // Far behind the device (after a stall): drop the excess rather than lag.
        if queued > 4 * target {
            let keep = 2 * target;
            let excess = queue.len() - keep;
            queue.drain(..excess);
        }
        let step = rate_step(self.core_rate, self.device_rate, queue.len() / 2, target);
        self.resampler.process(samples, step, &mut queue);
        drop(queue);
        if !self.started {
            self.started = true;
            self.set_paused(false);
        }
    }

    /// Stops or restarts the device (pausing the game would otherwise underrun).
    pub fn set_paused(&mut self, paused: bool) {
        if !self.started {
            return;
        }
        let result = if paused {
            self.stream.pause()
        } else {
            self.stream.play()
        };
        if let Err(error) = result {
            eprintln!("audio: {error}");
        }
    }

    pub fn underruns(&self) -> u64 {
        self.shared.underruns.load(Ordering::Relaxed)
    }

    /// Whether the stream has stopped for good, because its device went away or changed.
    /// Opening a new one may work.
    pub fn failed(&self) -> bool {
        self.shared.failed.load(Ordering::Relaxed)
    }
}

fn lock(queue: &Mutex<VecDeque<f32>>) -> MutexGuard<'_, VecDeque<f32>> {
    queue.lock().unwrap_or_else(PoisonError::into_inner)
}

fn build<T: SizedSample + FromSample<f32>>(
    device: &cpal::Device,
    config: &StreamConfig,
    shared: &Arc<Shared>,
) -> Result<Stream, String> {
    let channels = usize::from(config.channels);
    let (shared, errors) = (shared.clone(), shared.clone());
    device
        .build_output_stream(
            *config,
            move |data: &mut [T], _| {
                let mut queue = lock(&shared.queue);
                let mut missing = 0;
                for frame in data.chunks_mut(channels) {
                    let (l, r) = match (queue.pop_front(), queue.pop_front()) {
                        (Some(l), Some(r)) => (l, r),
                        _ => {
                            missing += 1;
                            (0.0, 0.0)
                        }
                    };
                    for (c, out) in frame.iter_mut().enumerate() {
                        let value = match (channels, c) {
                            (1, _) => (l + r) / 2.0,
                            (_, 0) => l,
                            (_, 1) => r,
                            _ => 0.0,
                        };
                        *out = T::from_sample(value);
                    }
                }
                if missing > 0 {
                    shared.underruns.fetch_add(missing, Ordering::Relaxed);
                }
            },
            move |error: cpal::Error| {
                // The stream goes on after these; everything else ends it.
                let passing = [
                    ErrorKind::Xrun,
                    ErrorKind::RealtimeDenied,
                    ErrorKind::DeviceChanged,
                ];
                if !passing.contains(&error.kind()) {
                    errors.failed.store(true, Ordering::Relaxed);
                }
                eprintln!("audio: {error}");
            },
            None,
        )
        .map_err(|e| e.to_string())
}
