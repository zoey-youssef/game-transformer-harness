"""What a dumpable system is: the `System` each system's module fills in, the `Source` it reads
from and the helpers they share."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Protocol

import numpy as np
import numpy.typing as npt

from gtharness.errors import ConfigError


class Source(Protocol):
    """What a dump reads: `_native.Replayer` and `_native.Core` both are one."""

    def memory(self, id: int) -> bytes | None: ...
    def read_mapped(self, address: int, len: int) -> bytes | None: ...
    def option(self, key: str) -> str | None: ...
    def native_frame(self) -> npt.NDArray[np.uint8]: ...


@dataclass
class Memory:
    """A system's part of one frame's dump: its files (name to bytes), the ``info.txt`` keys it
    adds, in order, and its warnings."""

    files: dict[str, bytes]
    info: dict[str, str] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    per_line: bool = False
    """``info.txt``'s ``perLine``: whether the files come from a line log (`line_log`)."""


@dataclass(frozen=True)
class System:
    """One system's dumps. A new system is a module that defines one, and its line in
    `table.SYSTEMS` (docs/dump.md, "Adding a system")."""

    name: str
    """``info.txt``'s ``console``."""
    ids: tuple[int, ...]
    """The private memory ids (``_native.MEMORY_*``) that tell the system: a core that answers
    all of them runs it."""
    files: tuple[str, ...]
    """Every file `read` may write."""
    scan_columns: tuple[str, ...]
    """The ``--scan`` columns `scan` fills, in order."""
    framing_options: Mapping[str, Mapping[str, str]]
    """Core options a dump sets, by core name: only ones that change the output frame and
    nothing else, since a replay sets them over the recording's own."""
    picture_options: tuple[str, ...]
    """The core options that change the picture a given memory and registers make, such as a
    lifted sprite limit: ``info.txt``'s ``pictureOptions``. Ones the core lacks are left out."""
    read: Callable[[Source, int], Memory]
    """The current frame's memory, given the screenshot's height in rows."""
    scan: Callable[[Source], dict[str, str]]
    """The current frame's `scan_columns`."""
    mapped: int | None = None
    """An address that the core's memory map must hold too, for a system whose core answers the
    same `ids` as another's."""


def area(source: Source, id: int, size: int) -> bytes:
    """Memory ``id``, which must be ``size`` bytes; `ConfigError` when it isn't."""
    data = source.memory(id)
    if data is None or len(data) != size:
        got = "none" if data is None else f"{len(data)} bytes"
        raise ConfigError(f"memory id {id:#x}: expected {size} bytes, got {got}")
    return data


def words(data: bytes) -> npt.NDArray[np.uint16]:
    """Host-order (little-endian on every harness platform) u16 words."""
    return np.frombuffer(data, dtype="<u2")
