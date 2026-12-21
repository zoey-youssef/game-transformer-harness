//! `_native.Replayer`: a `gth_record::Replayer` with an observation pipeline, so a recording's
//! frames are re-rendered at any size, crop and rotation (docs/recording-format.md), and a
//! recording directory's names.

use std::collections::BTreeMap;
use std::path::PathBuf;

use numpy::{PyArray2, PyArray3};
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use pyo3::types::{PyBytes, PyTuple};

use crate::config::GameConfig;
use crate::core::{audio_array, native_frame, pipeline, render};
use crate::errors;

/// The replayer (`None` once closed, which unloads its core) and its observation pipeline.
#[pyclass(module = "gtharness._native")]
pub struct Replayer {
    replayer: Option<gth_record::Replayer>,
    pipeline: gth_frame::Pipeline,
}

impl Replayer {
    fn replayer(&self) -> errors::Result<&gth_record::Replayer> {
        self.replayer
            .as_ref()
            .ok_or_else(|| PyValueError::new_err("the replayer is closed").into())
    }

    fn replayer_mut(&mut self) -> errors::Result<&mut gth_record::Replayer> {
        self.replayer
            .as_mut()
            .ok_or_else(|| PyValueError::new_err("the replayer is closed").into())
    }
}

#[pymethods]
impl Replayer {
    /// Opens the recording in `recording_dir` and loads its core (one per process) with the
    /// recording's core options and `content_path`, from its start state. The observation
    /// arguments are `_native.Core`'s. `core_options` are set over the recording's, and if one
    /// differs from it, checks stop comparing frame hashes (`compares_frames`; gth-record's
    /// `Replayer::load_with_options`). Raises `ConfigError` if the core build or the content
    /// differ from the recording's.
    #[new]
    #[pyo3(signature = (
        recording_dir, core_path, content_path, system_dir, obs_height, obs_width, crop, rotate,
        interpolation, core_options = None,
    ))]
    #[allow(clippy::too_many_arguments)]
    fn new(
        py: Python<'_>,
        recording_dir: PathBuf,
        core_path: PathBuf,
        content_path: Option<PathBuf>,
        system_dir: PathBuf,
        obs_height: usize,
        obs_width: usize,
        crop: Option<(usize, usize, usize, usize)>,
        rotate: u32,
        interpolation: &str,
        core_options: Option<BTreeMap<String, String>>,
    ) -> errors::Result<Self> {
        let pipeline = pipeline(
            obs_height,
            obs_width,
            crop,
            rotate,
            interpolation,
            gth_frame::Color::Rgb,
        )?;
        let replayer = py.detach(|| {
            let recording = gth_record::Recording::open(&recording_dir)?;
            gth_record::Replayer::load_with_options(
                recording,
                &core_path,
                content_path.as_deref(),
                &system_dir,
                &core_options.unwrap_or_default(),
            )
        })?;
        Ok(Replayer {
            replayer: Some(replayer),
            pipeline,
        })
    }

    /// Replays the next agent step and returns its first frame's joypad mask, its frame count
    /// and its last frame as an observation, or `None` at the end. Raises `DesyncError` at the
    /// first check that differs.
    #[allow(clippy::type_complexity)]
    fn step<'py>(
        mut slf: PyRefMut<'py, Self>,
    ) -> errors::Result<Option<(u16, u32, Bound<'py, PyArray3<u8>>)>> {
        let py = slf.py();
        let this = &mut *slf;
        let replayer = this.replayer_mut()?;
        let Some((buttons, frames)) = py.detach(|| replayer.step())? else {
            return Ok(None);
        };
        let core = this.replayer.as_ref().expect("checked above").core();
        let observation = render(py, core, &mut this.pipeline)?;
        Ok(Some((buttons, frames, observation)))
    }

    /// Replays the rest without rendering, verifying every check; returns the frames replayed
    /// in all.
    fn run_to_end(&mut self, py: Python<'_>) -> errors::Result<u64> {
        let replayer = self.replayer_mut()?;
        Ok(py.detach(|| replayer.run_to_end())?)
    }

    /// Replays until `config`'s `episode.terminate` first holds after a frame, `cap` frames
    /// have been replayed in all, or the recording ends; returns the frames replayed, `config`'s
    /// RAM variables there and whether the condition held. `config` may be another config of
    /// the recording's game (today's game.toml). With `cap` at most `frame`, it replays nothing
    /// and returns the RAM now. Raises `DesyncError` at a check that differs, `HarnessError` if
    /// a variable isn't in the core's memory or doesn't decode.
    fn run_until_terminated(
        &mut self,
        py: Python<'_>,
        config: PyRef<'_, GameConfig>,
        cap: u64,
    ) -> errors::Result<(u64, BTreeMap<String, i64>, bool)> {
        let replayer = self.replayer_mut()?;
        let game = &config.config;
        let stopped = py.detach(|| replayer.run_until_terminated(game, cap))?;
        Ok((stopped.frame, stopped.ram, stopped.terminated))
    }

    /// Replays frame by frame, verifying checks, until `frame` frames have run in all or the
    /// recording ends, without rendering; returns the frames replayed in all. Stops inside an
    /// agent step if `frame` is there. Raises `DesyncError` at a check that differs.
    fn run_to(&mut self, py: Python<'_>, frame: u64) -> errors::Result<u64> {
        let replayer = self.replayer_mut()?;
        Ok(py.detach(|| replayer.run_to(frame))?)
    }

    /// A copy of the core's memory `id` now (`RETRO_MEMORY_*` or a core's private id), or
    /// `None` if it has none, as `Core.memory`.
    fn memory<'py>(
        &mut self,
        py: Python<'py>,
        id: u32,
    ) -> errors::Result<Option<Bound<'py, PyBytes>>> {
        Ok(self
            .replayer_mut()?
            .memory(id)
            .map(|memory| PyBytes::new(py, memory)))
    }

    /// A copy of `len` bytes at `address` in the core's memory map (docs/libretro.md, "Host"),
    /// or `None` if no region holds them all, as `Core.read_mapped`.
    fn read_mapped<'py>(
        &mut self,
        py: Python<'py>,
        address: usize,
        len: usize,
    ) -> errors::Result<Option<Bound<'py, PyBytes>>> {
        Ok(self
            .replayer_mut()?
            .read_mapped(address, len)
            .map(|memory| PyBytes::new(py, memory)))
    }

    /// Core option `key`'s current value (the recording's choice or the core's default), as
    /// `Core.option`.
    fn option(&self, key: &str) -> errors::Result<Option<String>> {
        Ok(self.replayer()?.core().option(key))
    }

    /// The last frame replayed as `uint8[height, width, 3]` RGB8 at the core's own size, as
    /// `Core.native_frame`: black at the base size before the first frame.
    fn native_frame<'py>(&self, py: Python<'py>) -> errors::Result<Bound<'py, PyArray3<u8>>> {
        native_frame(py, self.replayer()?.core())
    }

    /// Whether the sound of the frames replayed is kept for `take_audio`, as
    /// `Core.audio_capture`: off after loading, and turning it off discards what was kept.
    /// Samples pile up without a limit until taken, about 192 kB per emulated second at 48 kHz.
    #[getter]
    fn get_audio_capture(&self) -> errors::Result<bool> {
        Ok(self.replayer()?.core().captures_audio())
    }

    #[setter]
    fn set_audio_capture(&mut self, capture: bool) -> errors::Result<()> {
        self.replayer_mut()?.set_audio_capture(capture);
        Ok(())
    }

    /// The sound of the frames replayed since the last call, and forgets it, as
    /// `Core.take_audio`: `int16[samples, 2]`, left then right, at `audio_sample_rate` Hz.
    fn take_audio<'py>(&mut self, py: Python<'py>) -> errors::Result<Bound<'py, PyArray2<i16>>> {
        let replayer = self.replayer_mut()?;
        let samples = py.detach(|| {
            let mut samples = Vec::new();
            replayer.take_audio(&mut samples);
            samples
        });
        Ok(audio_array(py, samples))
    }

    /// The samples a second of `take_audio`, as the core reports it.
    #[getter]
    fn audio_sample_rate(&self) -> errors::Result<f64> {
        Ok(self.replayer()?.core().av_info().sample_rate)
    }

    /// Whether checks compare frame hashes: not when `core_options` changed one of the
    /// recording's.
    #[getter]
    fn compares_frames(&self) -> errors::Result<bool> {
        Ok(self.replayer()?.compares_frames())
    }

    /// Frames replayed so far.
    #[getter]
    fn frame(&self) -> errors::Result<u64> {
        Ok(self.replayer()?.frame())
    }

    /// Frames in the recording.
    #[getter]
    fn frames(&self) -> errors::Result<u64> {
        Ok(self.replayer()?.recording().meta.frames)
    }

    /// Agent steps in the recording.
    #[getter]
    fn steps(&self) -> errors::Result<u64> {
        Ok(self.replayer()?.recording().meta.steps)
    }

    /// The recording's `meta.toml`.
    #[getter]
    fn meta_toml(&self) -> errors::Result<String> {
        Ok(self.replayer()?.recording().meta.to_toml())
    }

    /// The game config the recording was made with.
    #[getter]
    fn game(&self) -> errors::Result<GameConfig> {
        Ok(GameConfig::new(self.replayer()?.recording().game.clone()))
    }

    /// Unloads the core, so another can be loaded in this process. Idempotent.
    fn close(&mut self) {
        self.replayer = None;
    }

    #[getter]
    fn closed(&self) -> bool {
        self.replayer.is_none()
    }
}

/// Opens the recording in `recording_dir` and drops it, loading no core: every check of
/// `Recording::open` (format version, file hashes and sizes, inputs and checks against
/// `meta.toml`, the decompression caps). Raises `HarnessError` if it is incomplete,
/// inconsistent or expands past a cap, `ConfigError` if its `game.toml` doesn't parse.
/// `gth receive` checks an upload with it before accepting it.
#[pyfunction]
fn check_recording(py: Python<'_>, recording_dir: PathBuf) -> errors::Result<()> {
    py.detach(|| gth_record::Recording::open(&recording_dir))?;
    Ok(())
}

/// Whether `name` may name a recording directory that comes from outside
/// (`gth_record::is_recording_dir_name`): `gth receive` checks every name it is given with it.
#[pyfunction]
fn is_recording_dir_name(name: &str) -> bool {
    gth_record::is_recording_dir_name(name)
}

pub fn register(module: &Bound<'_, PyModule>) -> PyResult<()> {
    // A recording directory's names (docs/recording-format.md, "Layout"), from gth-record.
    module.add("RECORDING_SUFFIX", gth_record::RECORDING_SUFFIX)?;
    module.add(
        "RECORDING_FILES",
        PyTuple::new(module.py(), gth_record::RECORDING_FILES)?,
    )?;
    module.add("GAME_TOML", gth_record::GAME_TOML)?;
    module.add("START_STATE", gth_record::START_STATE)?;
    module.add("INPUTS_BIN", gth_record::INPUTS_BIN)?;
    module.add("CHECKS_BIN", gth_record::CHECKS_BIN)?;
    module.add("META_TOML", gth_record::META_TOML)?;
    module.add("MAX_DIR_NAME_BYTES", gth_record::MAX_DIR_NAME_BYTES)?;
    module.add_function(wrap_pyfunction!(is_recording_dir_name, module)?)?;
    module.add_class::<Replayer>()?;
    module.add_function(wrap_pyfunction!(check_recording, module)?)?;
    Ok(())
}
