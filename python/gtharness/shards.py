"""Training shards (docs/recording-format.md, "Training shards"): exporting recordings into
them, in parallel, and reading them back as numpy batches without PyTorch.

A shard holds one episode at the model's observation size and rate: each sample is an
observation and the action the player chose after seeing it, and `segment` marks where
dropped samples leave gaps. The replay and the per-frame work (rendering, compression,
decoding) are Rust (`_native.export_shard`, `_native.decode_frames`,
`_native.decode_sprites`, `_native.decode_sprite_masks`); this module picks the files, runs
one process per recording and assembles batches. Shards hold the game's RAM variables for
rewards and validation, and may hold each frame's hardware sprite list and each sample's
owner plane (which sprite or layer drew each pixel) as training targets, but `batches` leaves
them out: none is ever a policy's input.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tomllib
from collections.abc import Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import numpy as np
import numpy.typing as npt

from gtharness import _isolated, _native
from gtharness._args import add_core_path, add_data_dir, add_rom_dir
from gtharness._isolated import describe_error, run
from gtharness.env import INTERPOLATIONS, ORIENTATIONS, core_library, find_content
from gtharness.errors import ConfigError, HarnessError

SHARD_VERSION = _native.SHARD_VERSION
"""The shard format version the harness writes (`gth_record::SHARD_VERSION`)."""
READ_VERSIONS = (1, 2, 3, 4, 5, 6)
"""The shard versions `Shard` reads: version 5 is version 6 without ``credit`` (every sample
on the first credit, which `Shard.credit` gives), version 4 is version 5 without sprite masks (no
``sprite_mask_codes``), version 3 is version 4 without imported datasets (no ``dataset`` in
its meta), version 2 is version 3 with RGB frames and no max-pool (no
``maxpool``, ``grayscale`` or ``channels``), and version 1 is version 2 without sprite
lists."""

SPRITE_DTYPE = np.dtype(list(_native.SPRITE_RECORD_FIELDS))
"""One sprite record (docs/recording-format.md, "Sprite labels"), packed: the fields and types
of `gth_sprites::RECORD_FIELDS`, `_native.SPRITE_RECORD_SIZE` bytes."""
SPRITE_FLIP_X = _native.SPRITE_FLIP_X
SPRITE_FLIP_Y = _native.SPRITE_FLIP_Y
SPRITE_VISIBLE = _native.SPRITE_VISIBLE
SPRITE_ZOOMED = _native.SPRITE_ZOOMED
"""Bits of a record's ``flags`` (`gth_sprites::FLIP_X`, ...)."""

SampleFilter = Literal["all", "playing"]
LABELS = ("direction", "buttons", "ram", "episode_frame", "segment", "credit", "confidence")
FRAME_LABELS = ("frame_direction", "frame_buttons", "frame_labelled")
_FILTERS = ("all", "playing")
_U32 = 2**32
_EXIT_HOOK = "GTHARNESS_TEST_EXIT_IN_EXPORT"
"""Test hook: a worker exporting the recording named in this variable exits at once, as a
crashing core would (tests/test_shards.py)."""


@dataclass(frozen=True, kw_only=True)
class ShardOptions:
    """How recordings are rendered into shards. Every field but ``interpolation`` is a choice
    with no neutral default, so all are required.

    Args:
        obs_size: ``(height, width)`` of the observations.
        crop: ``(x, y, width, height)`` of the source frame, None for the whole frame, or
            "game" for each recording's ``game.toml`` crop.
        orientation: degrees clockwise (0, 90 or 270), or "game" for each recording's.
        frameskip: frames per sample (the model's rate), or "recorded" for the recording's own
            steps.
        filter: "all" keeps every labelled sample; "playing" keeps from the observation
            before the first input, or from the game's first after it if ``playing`` isn't 1
            yet, through game over.
        chunk_samples: samples per frame chunk: larger compresses better, smaller decodes less
            to reach one sample.
        interpolation: "area", "bilinear" or "bicubic".
        maxpool: whether each observation is the per-channel maximum of its step's last two
            frames, as `RetroEnv`'s ``maxpool``.
        grayscale: whether observations are one gray channel, as `RetroEnv`'s ``grayscale``.
        sprites: whether to write every frame's sprite list (docs/recording-format.md,
            "Sprite labels"); the game must have a ``sprite_hw`` and the core must give it.
        sprite_masks: whether to write each sample's owner plane (docs/recording-format.md,
            "Sprite masks"); needs ``sprites``, and a core whose board gives the plane.

    Raises:
        ConfigError: if a field is out of range, before anything is exported.
    """

    obs_size: tuple[int, int]
    crop: tuple[int, int, int, int] | Literal["game"] | None
    orientation: int | Literal["game"]
    frameskip: int | Literal["recorded"]
    filter: SampleFilter
    chunk_samples: int
    interpolation: str
    maxpool: bool
    grayscale: bool
    sprites: bool
    sprite_masks: bool

    def __post_init__(self) -> None:
        def count(name: str, value: object, low: int = 1) -> None:
            if isinstance(value, bool) or not isinstance(value, int) or not low <= value < _U32:
                raise ConfigError(
                    f"{name} must be an integer from {low} to 2^32 - 1, not {value!r}"
                )

        if not isinstance(self.obs_size, tuple) or len(self.obs_size) != 2:
            raise ConfigError(f"obs_size must be (height, width), not {self.obs_size!r}")
        for name, value in zip(("obs height", "obs width"), self.obs_size, strict=True):
            count(name, value)
        if self.crop is not None and self.crop != "game":
            if not isinstance(self.crop, tuple) or len(self.crop) != 4:
                raise ConfigError(
                    f"crop must be (x, y, width, height), None or 'game', not {self.crop!r}"
                )
            for name, value, low in zip(
                ("crop x", "crop y", "crop width", "crop height"),
                self.crop,
                (0, 0, 1, 1),
                strict=True,
            ):
                count(name, value, low)
        if self.orientation not in ("game", *ORIENTATIONS) or isinstance(self.orientation, bool):
            raise ConfigError(f"orientation must be 0, 90, 270 or 'game', not {self.orientation!r}")
        if self.frameskip != "recorded":
            count("frameskip", self.frameskip)
        if self.filter not in _FILTERS:
            raise ConfigError(f"filter must be one of {_FILTERS}, not {self.filter!r}")
        count("chunk_samples", self.chunk_samples)
        for name in ("maxpool", "grayscale", "sprites", "sprite_masks"):
            if not isinstance(getattr(self, name), bool):
                raise ConfigError(f"{name} must be True or False, not {getattr(self, name)!r}")
        if self.sprite_masks and not self.sprites:
            raise ConfigError("sprite_masks needs sprites: its codes index the sprite lists")
        if self.interpolation not in INTERPOLATIONS:
            raise ConfigError(
                f"interpolation must be one of {INTERPOLATIONS}, not {self.interpolation!r}"
            )


@dataclass(frozen=True)
class ExportResult:
    """One recording's export: the shard's counts (`_native.export_shard`), or the error."""

    recording: Path
    shard: Path
    summary: dict[str, Any] | None
    error: str | None


def export_shards(
    recordings: Sequence[str | os.PathLike[str]],
    out_dir: str | os.PathLike[str],
    data_dir: str | os.PathLike[str],
    options: ShardOptions,
    *,
    jobs: int,
    rom_dir: str | os.PathLike[str] | None = None,
    core_path: str | os.PathLike[str] | None = None,
    practice: bool = False,
) -> list[ExportResult]:
    """Exports each recording to ``out_dir/<recording name>.npz``, ``jobs`` recordings at a
    time, each in its own process (one core per process, one process per recording).

    Files are found as `RetroEnv.from_game` finds them: the content by SHA-1 under
    ``rom_dir``, BIOS files in ``data_dir/system`` and the core in ``data_dir/cores`` unless
    ``core_path`` is given. Raises `ConfigError` before exporting anything if a recording's
    files are missing, a shard already exists, ``options.sprites`` is set and a
    recording's game has no ``sprite_hw``, or a recording is a practice try (``[practice]``)
    and ``practice`` isn't set: a shard doesn't say it is one, so nothing later could tell it
    from a whole run. A core that can't give the sprite list (one without
    the named-area interface, docs/libretro.md) fails that recording's export, with the
    reason. A recording that fails to export (a desync,
    or a crash that kills its process) doesn't stop the others: its result carries the error
    and it leaves no shard.
    """
    if jobs < 1:
        raise ValueError(f"jobs must be at least 1, not {jobs}")
    out = Path(out_dir)
    tasks = [
        _task(Path(path), out, Path(data_dir), options, rom_dir, core_path, practice)
        for path in recordings
    ]
    shards = [task["out_path"] for task in tasks]
    if len(set(shards)) != len(shards):
        raise ConfigError("two recordings have the same name, so their shards would collide")
    existing = [str(path) for path in shards if path.exists()]
    if existing:
        raise ConfigError(f"shards already exist: {existing}")
    out.mkdir(parents=True, exist_ok=True)
    if not tasks:
        return []
    # A fresh process per recording (spawn): a libretro core keeps global state and only one
    # may be loaded per process, and a core that crashes takes down only its own recording.
    with ThreadPoolExecutor(max_workers=min(jobs, len(tasks))) as threads:
        try:
            return list(threads.map(_run_isolated, tasks))
        except BaseException:  # Ctrl-C reaches only this process: stop the exports too.
            threads.shutdown(wait=False, cancel_futures=True)
            _isolated.kill_all()
            raise


def _run_isolated(task: dict[str, Any]) -> ExportResult:
    """Exports one recording in a process of its own and turns any failure, including the
    process dying, into the result's error, removing the partial shard it may leave."""
    recording, shard = Path(task["recording_dir"]), Path(task["out_path"])
    try:
        return ExportResult(recording, shard, run(_export_one, task, daemon=False), None)
    except Exception as error:  # Every failure belongs to this recording alone.
        Path(f"{shard}.partial").unlink(missing_ok=True)
        return ExportResult(recording, shard, None, describe_error(error))


def _task(
    recording: Path,
    out: Path,
    data_dir: Path,
    options: ShardOptions,
    rom_dir: str | os.PathLike[str] | None,
    core_path: str | os.PathLike[str] | None,
    practice: bool,
) -> dict[str, Any]:
    """The arguments of `_native.export_shard` for ``recording``."""
    try:
        meta = tomllib.loads((recording / _native.META_TOML).read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as error:
        raise ConfigError(f"{recording}: not a complete recording: {error}") from error
    config = _native.GameConfig.load(recording / _native.GAME_TOML)
    what = f"{recording.name} ({meta.get('game_id')})"
    if "practice" in meta and not practice:
        raise ConfigError(
            f"{what}: a practice try ([practice]), not a whole run, and its shard wouldn't say"
            " so: allow practice explicitly"
        )
    if options.sprites and config.sprite_hw is None:
        raise ConfigError(
            f"{what}: no sprite labels: its game.toml (as recorded) has no sprite_hw"
            " (docs/games.md)"
        )
    content = find_content(config, what, rom_dir) if "content" in meta else None
    height, width = options.obs_size
    return {
        "recording_dir": recording,
        "core_path": Path(core_path) if core_path else core_library(data_dir, config.core),
        "content_path": content,
        "system_dir": data_dir / "system",
        "out_path": out / f"{recording.name.removesuffix(_native.RECORDING_SUFFIX)}.npz",
        "obs_height": height,
        "obs_width": width,
        "crop": config.crop if options.crop == "game" else options.crop,
        "rotate": config.orientation if options.orientation == "game" else options.orientation,
        "interpolation": options.interpolation,
        "maxpool": options.maxpool,
        "grayscale": options.grayscale,
        "frameskip": None if options.frameskip == "recorded" else options.frameskip,
        "filter": options.filter,
        "chunk_samples": options.chunk_samples,
        "sprites": options.sprites,
        "sprite_masks": options.sprite_masks,
    }


def _export_one(task: dict[str, Any]) -> dict[str, Any]:
    if os.environ.get(_EXIT_HOOK) == Path(task["recording_dir"]).name:
        Path(f"{task['out_path']}.partial").write_bytes(b"cut short")
        os._exit(3)
    return _native.export_shard(**task)


class Shard:
    """One shard file, opened with `numpy.load`: labels load when first used, frames one
    chunk at a time. Close it (or use it as a context manager) to release the file."""

    def __init__(self, path: str | os.PathLike[str]):
        self.path = Path(path)
        self._npz = np.load(self.path, allow_pickle=False)
        try:
            self.meta: dict[str, Any] = json.loads(self._npz[_native.SHARD_META])
            if self.meta.get("shard_version") not in READ_VERSIONS:
                raise HarnessError(
                    f"{self.path}: shard version {self.meta.get('shard_version')}, but this"
                    f" harness reads {READ_VERSIONS}"
                )
        except BaseException:
            self._npz.close()
            raise
        self._labels: dict[str, np.ndarray] = {}

    def __len__(self) -> int:
        return int(self.meta["samples"])

    def __enter__(self) -> Shard:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def close(self) -> None:
        self._npz.close()

    @property
    def obs_size(self) -> tuple[int, int]:
        height, width = self.meta["obs_size"]
        return int(height), int(width)

    @property
    def channels(self) -> int:
        """Bytes per observation pixel: 3 (RGB) or 1 (gray); 3 before shard version 3."""
        return int(self.meta.get("channels", 3))

    @property
    def obs_shape(self) -> tuple[int, int, int]:
        """``(height, width, channels)`` of one observation."""
        return (*self.obs_size, self.channels)

    @property
    def frame_chunks(self) -> int:
        return int(self.meta["frame_chunks"])

    def chunk_range(self, chunk: int) -> range:
        """The samples frame chunk ``chunk`` holds."""
        if not 0 <= chunk < self.frame_chunks:
            raise IndexError(f"{self.path}: no frame chunk {chunk} of {self.frame_chunks}")
        step = int(self.meta["chunk_samples"])
        return range(chunk * step, min((chunk + 1) * step, len(self)))

    def frames(self, chunk: int) -> npt.NDArray[np.uint8]:
        """Frame chunk ``chunk`` as ``uint8[n, height, width, channels]``, decoded."""
        samples = self.chunk_range(chunk)
        data = self._npz[_native.chunk_name(chunk)]
        return _native.decode_frames(data, len(samples), *self.obs_shape, self.path)

    def label(self, name: str) -> np.ndarray:
        """Per-sample array ``name``: direction, buttons, ram (``int64[n, len(ram_names)]``,
        for rewards and validation, never a policy's input), episode_frame, segment, credit
        (ones in a shard from before version 6) or confidence; or per-frame array
        frame_direction, frame_buttons or frame_labelled (one entry per replayed frame, index
        f - 1 for frame f)."""
        if name in LABELS:
            length, what = len(self), "samples"
        elif name in FRAME_LABELS:
            length, what = int(self.meta["frames"]), "frames"
        else:
            raise KeyError(f"no array {name!r}; there are {LABELS + FRAME_LABELS}")
        if name not in self._labels:
            if name == "credit" and self.meta["shard_version"] < 6:
                self._labels[name] = np.ones(length, dtype=np.uint32)
                return self._labels[name]
            array = self._npz[name]
            if len(array) != length:
                raise HarnessError(f"{self.path}: {name} has {len(array)} {what}, not {length}")
            self._labels[name] = array
        return self._labels[name]

    @property
    def sprite_hw(self) -> str | None:
        """The board whose sprite lists the shard holds, or None when it holds none."""
        return self.meta.get("sprite_hw")

    @property
    def sprite_screen(self) -> tuple[int, int]:
        """``(width, height)`` of the native screen the sprite coordinates are in: before
        the shard's crop, orientation and resize."""
        width, height = self._sprite_meta("sprite_screen")
        return int(width), int(height)

    @property
    def sprite_offsets(self) -> npt.NDArray[np.uint64]:
        """``uint64[frames + 1]``: frame index i's records (frame i + 1, as the per-frame
        arrays) are ``offsets[i]:offsets[i + 1]`` of all the records."""
        self._sprite_meta("sprite_hw")
        if "sprite_offsets" not in self._labels:
            offsets = self._npz["sprite_offsets.npy"]
            frames = int(self.meta["frames"])
            if len(offsets) != frames + 1 or (frames and offsets[0] != 0):
                raise HarnessError(
                    f"{self.path}: sprite_offsets has {len(offsets)} entries, not {frames + 1}"
                )
            self._labels["sprite_offsets"] = offsets
        return self._labels["sprite_offsets"]

    @property
    def sprite_chunks(self) -> int:
        return int(self._sprite_meta("sprite_chunks"))

    def sprite_chunk_range(self, chunk: int) -> range:
        """The frame indices sprite chunk ``chunk`` holds."""
        if not 0 <= chunk < self.sprite_chunks:
            raise IndexError(f"{self.path}: no sprite chunk {chunk} of {self.sprite_chunks}")
        step = int(self.meta["sprite_chunk_frames"])
        return range(chunk * step, min((chunk + 1) * step, int(self.meta["frames"])))

    def sprite_chunk(self, chunk: int) -> npt.NDArray[np.void]:
        """Sprite chunk ``chunk``'s records, decoded, as a `SPRITE_DTYPE` array: the frames
        of `sprite_chunk_range`, from ``sprite_offsets[range.start]`` on."""
        frames = self.sprite_chunk_range(chunk)
        offsets = self.sprite_offsets
        records = int(offsets[frames.stop] - offsets[frames.start])
        data = _native.decode_sprites(
            self._npz[_native.sprite_chunk_name(chunk)], records, self.path
        )
        return np.frombuffer(data, dtype=SPRITE_DTYPE)

    def sprites(self, frame: int) -> npt.NDArray[np.void]:
        """Frame index ``frame``'s sprite list (frame ``frame + 1``), in the board's list
        order, as a `SPRITE_DTYPE` array. Decodes its whole chunk; read `sprite_chunk` to go
        through many frames."""
        chunk_frames = int(self._sprite_meta("sprite_chunk_frames"))
        frames = int(self.meta["frames"])
        if not 0 <= frame < frames:
            raise IndexError(f"{self.path}: no frame index {frame} of {frames}")
        chunk = frame // chunk_frames
        start = self.sprite_chunk_range(chunk).start
        offsets = self.sprite_offsets
        base = int(offsets[start])
        return self.sprite_chunk(chunk)[int(offsets[frame]) - base : int(offsets[frame + 1]) - base]

    @property
    def sprite_mask_codes(self) -> dict[str, Any]:
        """What the owner planes' codes mean: ``backdrop`` (nothing but the background
        colour), ``first_sprite`` (sprite i of the sample's list is ``first_sprite + i``) and
        ``layers``, the board's other layers' codes by name. Raises `HarnessError` when the
        shard holds no masks."""
        codes = self.meta.get("sprite_mask_codes")
        if codes is None:
            raise HarnessError(f"{self.path}: the shard holds no sprite masks")
        return codes

    def sprite_masks(self, chunk: int) -> npt.NDArray[np.uint16]:
        """The owner planes of frame chunk ``chunk``'s samples (`chunk_range`), decoded, as
        ``uint16[n, height, width]`` over `sprite_screen`: per native pixel, the code
        (`sprite_mask_codes`) of what the sample's frame drew last there. With ``maxpool``,
        that is the step's last frame."""
        _ = self.sprite_mask_codes  # raises when the shard holds none
        samples = self.chunk_range(chunk)
        width, height = self.sprite_screen
        data = self._npz[_native.sprite_mask_chunk_name(chunk)]
        planes = _native.decode_sprite_masks(data, len(samples), height, width, self.path)
        return planes.view("<u2")[..., 0]

    def sprite_mask(self, sample: int) -> npt.NDArray[np.uint16]:
        """Sample ``sample``'s owner plane, as `sprite_masks`. Decodes its whole chunk."""
        if not 0 <= sample < len(self):
            raise IndexError(f"{self.path}: no sample {sample} of {len(self)}")
        step = int(self.meta["chunk_samples"])
        return self.sprite_masks(sample // step)[sample % step]

    def sample_sprites(self, sample: int) -> npt.NDArray[np.void]:
        """The sprite list sample ``sample``'s frame drew, whose indices its owner plane's
        sprite codes are: frame index ``episode_frame[sample] - 1``."""
        if not 0 <= sample < len(self):
            raise IndexError(f"{self.path}: no sample {sample} of {len(self)}")
        return self.sprites(int(self.episode_frame[sample]) - 1)

    def _sprite_meta(self, key: str) -> Any:
        if self.meta.get("sprite_hw") is None:
            raise HarnessError(f"{self.path}: the shard holds no sprite lists")
        return self.meta[key]

    @property
    def direction(self) -> npt.NDArray[np.uint8]:
        return self.label("direction")

    @property
    def buttons(self) -> npt.NDArray[np.uint8]:
        return self.label("buttons")

    @property
    def ram(self) -> npt.NDArray[np.int64]:
        return self.label("ram")

    @property
    def episode_frame(self) -> npt.NDArray[np.uint64]:
        return self.label("episode_frame")

    @property
    def segment(self) -> npt.NDArray[np.uint32]:
        """Consecutive samples share a segment; it goes up at each gap dropped samples leave."""
        return self.label("segment")

    @property
    def credit(self) -> npt.NDArray[np.uint32]:
        """The credit each sample was taken on: 1 for the first, one more after each continue
        (docs/recording-format.md, "Credits"), for rewards and analysis, never a policy's
        input."""
        return self.label("credit")

    @property
    def credit_start(self) -> int:
        """The credit the shard's recording started on (its ``[credit] start``, 1 without)."""
        recording = self.meta.get("recording") or {}
        return int((recording.get("credit") or {}).get("start", 1))

    @property
    def continue_ram(self) -> npt.NDArray[np.int64]:
        """``int64[continues, len(ram_names)]``: the RAM variables where each of the
        recording's continues started (row k ends credit ``credit_start + k``), which the
        samples around it don't show; empty in a shard from before version 6. For rewards,
        never a policy's input."""
        if "continue_ram" not in self._labels:
            if self.meta["shard_version"] < 6:
                columns = len(self.meta["ram_names"])
                self._labels["continue_ram"] = np.zeros((0, columns), dtype=np.int64)
            else:
                self._labels["continue_ram"] = self._npz["continue_ram"]
        return self._labels["continue_ram"]

    @property
    def confidence(self) -> npt.NDArray[np.float32]:
        return self.label("confidence")

    @property
    def frame_direction(self) -> npt.NDArray[np.uint8]:
        return self.label("frame_direction")

    @property
    def frame_buttons(self) -> npt.NDArray[np.uint8]:
        return self.label("frame_buttons")

    @property
    def frame_labelled(self) -> npt.NDArray[np.bool_]:
        return self.label("frame_labelled")


def visible_px(
    planes: npt.NDArray[np.uint16], sprites: int, codes: dict[str, Any]
) -> npt.NDArray[np.int64]:
    """``int64[..., sprites]``: how many pixels of each of a list's ``sprites`` sprites
    reach the screen in ``planes`` (owner planes, ``uint16[..., height, width]``, each drawn
    from that list; `Shard.sprite_mask` and `Shard.sample_sprites`). A listed sprite at 0 is
    hidden: transparent, covered, or off screen."""
    first = int(codes["first_sprite"])
    rows = planes.reshape(-1, planes.shape[-2] * planes.shape[-1])
    # int32 (half of int64's memory) whenever every bin index fits.
    wide = len(rows) * (sprites + 1) >= 2**31
    flat = rows.astype(np.int64 if wide else np.int32) - first
    # Codes below first_sprite (backdrop, layers) and past the list fall in each row's extra
    # bin; one bincount over all rows, each offset by its bins.
    flat[(flat < 0) | (flat >= sprites)] = sprites
    flat += np.arange(len(flat), dtype=flat.dtype)[:, None] * (sprites + 1)
    counts = np.bincount(flat.ravel(), minlength=len(flat) * (sprites + 1))
    return counts.reshape(*planes.shape[:-2], sprites + 1)[..., :sprites]


def sprite_visible(
    planes: npt.NDArray[np.uint16], index: int, codes: dict[str, Any]
) -> npt.NDArray[np.bool_]:
    """Where list entry ``index``'s pixels reach the screen in ``planes``, as `visible_px`."""
    return planes == int(codes["first_sprite"]) + index


def layer_mask(
    planes: npt.NDArray[np.uint16], layer: str, codes: dict[str, Any]
) -> npt.NDArray[np.bool_]:
    """Where layer ``layer`` (a name in ``codes["layers"]``, or "backdrop") drew last in
    ``planes``."""
    if layer == "backdrop":
        return planes == int(codes["backdrop"])
    layers = codes["layers"]
    if layer not in layers:
        raise KeyError(f"no layer {layer!r}; there are {sorted(layers)} and 'backdrop'")
    return planes == int(layers[layer])


def batches(
    paths: Sequence[str | os.PathLike[str]],
    batch_size: int,
    *,
    rng: np.random.Generator | None,
    buffer_chunks: int,
) -> Iterator[dict[str, np.ndarray]]:
    """Every sample of the shards at ``paths`` once, as batches of ``batch_size`` (the last
    may be smaller): ``frame`` (``uint8[b, height, width, channels]``), its label ``direction`` and
    ``buttons``, ``episode_frame``, ``segment``, ``confidence``, and ``shard`` and ``sample``,
    which locate each sample (an index into ``paths`` and into that shard). RAM isn't in a
    batch; a reward reads it with `Shard.ram` at those indices.

    With ``rng``, frame chunks are visited in random order and samples are shuffled within
    ``buffer_chunks`` decoded chunks at a time (more mixes better and holds more frames in
    memory); without, samples come in order. Every shard must have the same observation shape.
    """
    if batch_size < 1 or buffer_chunks < 1:
        raise ValueError("batch_size and buffer_chunks must be at least 1")
    shards = [Shard(path) for path in paths]
    try:
        shapes = {shard.obs_shape for shard in shards}
        if len(shapes) > 1:
            raise HarnessError(
                f"the shards have different observation shapes (height, width, channels):"
                f" {sorted(shapes)}"
            )
        order = [(s, c) for s, shard in enumerate(shards) for c in range(shard.frame_chunks)]
        if rng is not None:
            rng.shuffle(order)
        pending: dict[str, np.ndarray] | None = None
        for start in range(0, len(order), buffer_chunks):
            parts = [_chunk(shards, s, c) for s, c in order[start : start + buffer_chunks]]
            if pending is not None:
                parts.insert(0, pending)
            buffer = {key: np.concatenate([part[key] for part in parts]) for key in parts[0]}
            if rng is not None:
                permutation = rng.permutation(len(buffer["frame"]))
                buffer = {key: value[permutation] for key, value in buffer.items()}
            full = len(buffer["frame"]) // batch_size * batch_size
            for at in range(0, full, batch_size):
                yield {key: value[at : at + batch_size] for key, value in buffer.items()}
            pending = {key: value[full:] for key, value in buffer.items()}
        if pending is not None and len(pending["frame"]):
            yield pending
    finally:
        for shard in shards:
            shard.close()


def _chunk(shards: list[Shard], s: int, chunk: int) -> dict[str, np.ndarray]:
    shard = shards[s]
    samples = shard.chunk_range(chunk)
    part = {"frame": shard.frames(chunk)}
    for name in ("direction", "buttons", "episode_frame", "segment", "credit", "confidence"):
        part[name] = shard.label(name)[samples.start : samples.stop]
    part["shard"] = np.full(len(samples), s, dtype=np.int64)
    part["sample"] = np.arange(samples.start, samples.stop, dtype=np.int64)
    return part


def add_parser(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Adds ``gth export-shards`` to the ``gth`` command line."""
    parser = commands.add_parser(
        "export-shards",
        help="render recordings into training shards",
        description="Replays each recording and writes OUT/<recording>.npz (docs/"
        "recording-format.md, 'Training shards'), one process per recording. Exit status: 0 "
        "when every recording exported, 1 when one failed (it leaves no shard), 2 on a usage "
        "or config error.",
    )
    add_data_dir(parser)
    parser.add_argument("recordings", type=Path, nargs="+", help="recording directories")
    parser.add_argument("--out", type=Path, required=True, help="directory for the shards")
    parser.add_argument("--obs-size", type=int, nargs=2, metavar=("HEIGHT", "WIDTH"), required=True)
    parser.add_argument(
        "--crop",
        nargs="+",
        required=True,
        metavar="CROP",
        help="'game' (each recording's game.toml), 'none', or X Y WIDTH HEIGHT",
    )
    parser.add_argument(
        "--orientation", choices=["game", "0", "90", "270"], required=True, help="degrees clockwise"
    )
    parser.add_argument(
        "--frameskip",
        required=True,
        help="frames per sample, or 'recorded' for the recording's steps",
    )
    parser.add_argument("--filter", choices=["all", "playing"], required=True)
    parser.add_argument("--chunk-samples", type=int, required=True, help="samples per frame chunk")
    parser.add_argument(
        "--sprites",
        choices=["yes", "no"],
        required=True,
        help="write every frame's sprite list (needs the game's sprite_hw)",
    )
    parser.add_argument(
        "--sprite-masks",
        choices=["yes", "no"],
        required=True,
        help="write each sample's owner plane: which sprite or layer drew each pixel (needs"
        " --sprites yes)",
    )
    parser.add_argument("--interpolation", choices=INTERPOLATIONS, default="area")
    parser.add_argument(
        "--maxpool",
        choices=["yes", "no"],
        required=True,
        help="observe the per-channel maximum of each step's last two frames",
    )
    parser.add_argument(
        "--grayscale", choices=["yes", "no"], required=True, help="one gray channel (BT.601)"
    )
    parser.add_argument("--jobs", type=int, default=os.cpu_count() or 1, help="default: CPU count")
    parser.add_argument(
        "--practice",
        action="store_true",
        help="also export practice tries ([practice]), refused otherwise: a shard doesn't say"
        " it is one",
    )
    add_rom_dir(parser)
    add_core_path(parser)
    parser.add_argument("--json", action="store_true", help="print the results as JSON")


def _options(args: argparse.Namespace) -> ShardOptions:
    crop: tuple[int, int, int, int] | Literal["game"] | None
    if args.crop == ["game"]:
        crop = "game"
    elif args.crop == ["none"]:
        crop = None
    elif len(args.crop) == 4 and all(part.isdigit() for part in args.crop):
        x, y, width, height = (int(part) for part in args.crop)
        crop = (x, y, width, height)
    else:
        raise ConfigError(f"--crop must be 'game', 'none' or X Y WIDTH HEIGHT, not {args.crop}")
    if args.frameskip != "recorded" and not args.frameskip.isdigit():
        raise ConfigError(f"--frameskip must be a number or 'recorded', not {args.frameskip!r}")
    return ShardOptions(
        obs_size=(args.obs_size[0], args.obs_size[1]),
        crop=crop,
        orientation="game" if args.orientation == "game" else int(args.orientation),
        frameskip="recorded" if args.frameskip == "recorded" else int(args.frameskip),
        filter=args.filter,
        chunk_samples=args.chunk_samples,
        interpolation=args.interpolation,
        maxpool=args.maxpool == "yes",
        grayscale=args.grayscale == "yes",
        sprites=args.sprites == "yes",
        sprite_masks=args.sprite_masks == "yes",
    )


def main(args: argparse.Namespace) -> int:
    """Runs ``gth export-shards``; returns its exit status."""
    try:
        results = export_shards(
            args.recordings,
            args.out,
            args.data_dir,
            _options(args),
            jobs=args.jobs,
            rom_dir=args.rom_dir,
            core_path=args.core_path,
            practice=args.practice,
        )
    except (HarnessError, ValueError, OverflowError) as error:
        print(f"gth export-shards: {error}", file=sys.stderr)
        return 2
    if args.json:
        rows = [
            {"recording": str(r.recording), "shard": str(r.shard), "error": r.error}
            | ({k: str(v) if k == "path" else v for k, v in r.summary.items()} if r.summary else {})
            for r in results
        ]
        print(json.dumps(rows, indent=2))
    else:
        for r in results:
            if r.summary is not None:
                print(
                    f"{r.shard}: {r.summary['samples']} samples, {r.summary['bytes']} bytes"
                    f" ({r.summary['unlabelled']} unlabelled, {r.summary['filtered']} filtered)"
                )
            else:
                print(f"{r.recording}: failed: {r.error}")
    return 0 if all(r.error is None for r in results) else 1
