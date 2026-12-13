"""The line log our core forks keep (docs/dump.md, "Mid-frame changes"; its C definition is
``crates/gth-libretro-sys/include/gth_line_log.h``): what each line of the last frame was drawn
with, and every write that changed video memory while the picture was drawn."""

from __future__ import annotations

import struct
from collections.abc import Callable, Mapping
from dataclasses import dataclass

import numpy as np
import numpy.typing as npt

from gtharness import _native
from gtharness.dump.system import Source
from gtharness.errors import ConfigError

PALETTE, VRAM, SCROLL, SPRITES = range(4)
"""The memories a log can hold (``GTH_LOG_*``), and the columns of `LineLog.drawn`."""

_HEADER = struct.Struct("<9I12x")
_MEMORY = struct.Struct("<6I")
_LINE = np.dtype([("drawn", "<u2", 4), ("state", "<u2"), ("zero", "<u2", 3)])
_DRAWN, _SPLIT, _UNKNOWN_SPRITES = 1, 2, 4

Words = npt.NDArray[np.uint16]


@dataclass(frozen=True)
class LogMemory:
    """One memory: its words at the start of the first displayed line, then the writes that
    changed it, as rows of (line, dot, index, value)."""

    start: Words
    writes: Words
    dropped: int

    def end(self) -> Words:
        """The words after every write."""
        words = self.start.copy()
        # One at a time, in order: an index can repeat, and the last write wins.
        for index, value in self.writes[:, 2:].tolist():
            words[index] = value
        return words


@dataclass(frozen=True)
class LineLog:
    """The last frame's log. Row ``r`` of each array is line ``first_line + r``."""

    first_line: int
    registers: Words
    """Each line's register row, with the system's own fields."""
    drawn: Words
    """How many of each memory's writes the line was drawn with, by memory."""
    is_drawn: npt.NDArray[np.bool_]
    is_split: npt.NDArray[np.bool_]
    has_unknown_sprites: npt.NDArray[np.bool_]
    """Whether the log doesn't say which sprites the line was drawn with."""
    memories: Mapping[int, LogMemory]

    def warnings(self, end: Mapping[int, tuple[str, Words]], rows: slice) -> list[str]:
        """What the log can't show: ``end`` is each memory's name and words at the frame's end,
        ``rows`` the rows the dump writes."""
        found = []
        for memory, (name, words) in end.items():
            log = self.memories[memory]
            if log.dropped:
                found.append(f"{log.dropped} {name} writes didn't fit the line log")
            elif not np.array_equal(log.end(), words):
                found.append(f"the line log missed a {name} write")
        missing = int(np.count_nonzero(~self.is_drawn[rows]))
        if missing:
            found.append(f"{missing} lines have no register row")
        split = int(np.count_nonzero(self.is_split[rows]))
        if split:
            found.append(f"{split} lines changed registers partway along the line")
        unknown = int(np.count_nonzero(self.has_unknown_sprites[rows]))
        if unknown:
            found.append(f"{unknown} lines drew sprites the line log doesn't explain")
        return found


def read_log(source: Source) -> LineLog | None:
    """``source``'s line log; None when its core keeps none, or the last frame displayed no
    line. `ConfigError` when this harness can't read it."""
    data = source.memory(_native.MEMORY_LINE_LOG)
    if data is None:
        return None
    if len(data) < _HEADER.size:
        raise ConfigError(f"the core's line log is {len(data)} bytes, shorter than its header")
    magic, version, size, started, first_line, rows, row_bytes, registers, lines = (
        _HEADER.unpack_from(data)
    )
    if magic != _native.LINE_LOG_MAGIC or version != _native.LINE_LOG_VERSION:
        raise ConfigError(
            f"the core's line log has version {version} (magic {magic:#x}): this harness reads"
            f" version {_native.LINE_LOG_VERSION}"
        )
    if size != len(data):
        raise ConfigError(f"the core's line log says {size} bytes but has {len(data)}")
    if not started:
        return None
    memories = {}
    for memory in range(4):
        at = _HEADER.size + memory * _MEMORY.size
        length, start, entries, _, count, dropped = _MEMORY.unpack_from(data, at)
        if length:
            memories[memory] = LogMemory(
                np.frombuffer(data, "<u2", length // 2, start),
                np.frombuffer(data, "<u2", count * 4, entries).reshape(count, 4),
                dropped,
            )
    info = np.frombuffer(data, _LINE, rows, lines)
    return LineLog(
        first_line,
        np.frombuffer(data, "<u2", rows * (row_bytes // 2), registers).reshape(rows, -1),
        info["drawn"],
        info["state"] & _DRAWN != 0,
        info["state"] & _SPLIT != 0,
        info["state"] & _UNKNOWN_SPRITES != 0,
        memories,
    )


def count_keys(log: LineLog, names: Mapping[int, str]) -> dict[str, str]:
    """``info.txt``'s counts of each memory's writes, by its key's name."""
    return {f"{name}Writes": str(len(log.memories[m].writes)) for m, name in names.items()}


def writes_file(log: LogMemory, value: Callable[[Words], Words] = lambda words: words) -> bytes:
    """A ``*-writes.bin``: the writes as 8-byte little-endian rows, with ``value`` applied to
    the values (the conversion the memory's own file gets)."""
    rows = log.writes.copy()
    rows[:, 3] = value(rows[:, 3])
    return rows.astype("<u2").tobytes()
