"""PC Engine frames, from our PCE Fast fork (docs/dump.md, "PC Engine")."""

from __future__ import annotations

import struct

import numpy as np
import numpy.typing as npt

from gtharness import _native
from gtharness.dump import line_log
from gtharness.dump.system import Memory, Source, System, area, words
from gtharness.errors import ConfigError

FIRST_LINE = 14
"""The VDC line (pce_fast's ``frame_counter``) of the core's output row 0 when its initial
scanline option is 0: Mesen's first output line too."""
INITIAL_SCANLINE_KEYS = ("pce_fast_initial_scanline", "gth_testcore_initial_scanline")
"""Where the first output row's offset from `FIRST_LINE` comes from: PCE Fast's option, or the
test core's stand-in."""
ROW_FIELDS = 16
"""Fields (u16) per ``registers.bin`` row."""
BURST, DISPLAYED = 4, 8
"""Bits of a row's ``FLAGS``, and of the line log's."""


def first_line_of(source: Source) -> int:
    """The VDC line of the core's output row 0: `FIRST_LINE` plus the initial scanline
    option's value."""
    for key in INITIAL_SCANLINE_KEYS:
        value = source.option(key)
        if value is not None:
            try:
                return FIRST_LINE + int(value)
            except ValueError as error:
                raise ConfigError(f"core option {key} = {value!r} isn't a line number") from error
    raise ConfigError(f"the core has none of the options {', '.join(INITIAL_SCANLINE_KEYS)}")


def stored_cr(cr: int) -> int:
    """CR as the rows hold it: bits 8-10 clear, and ``EX`` 3 as 2."""
    cr &= ~0x0700
    if (cr >> 4) & 3 == 3:
        cr = (cr & ~0x30) | 0x20
    return cr


def rows_of(registers: bytes, first_line: int, height: int) -> npt.NDArray[np.uint16]:
    """``registers.bin``'s rows (docs/dump.md, "PC Engine"), one per output line from VDC line
    ``first_line``, all from the frame-end registers (``perLine=no``): ``SCROLL_X/Y`` and
    ``LINE`` are derived for an unsplit frame, and ``MWR_LATCHED`` is ``MWR``."""
    vdc = words(registers[:40])
    cr = stored_cr(int(vdc[0x05]))
    bxr, byr, mwr, vsr, vdr = (int(vdc[r]) for r in (0x07, 0x08, 0x09, 0x0C, 0x0D))
    vce_cr = registers[0x2A] & 0x87
    start = ((vsr >> 8) & 0xFF) + (vsr & 0x1F)
    end = start + (vdr & 0x1FF) + 1
    flags = (cr >> 7) & 1 | ((cr >> 6) & 1) << 1 | (0 if cr & 0xC0 else 4)
    rows = np.zeros((height, ROW_FIELDS), dtype=np.uint16)
    rows[:, :10] = [cr, vdc[0x06], bxr, byr, mwr, vdc[0x0A], vdc[0x0B], vsr, vdr, vdc[0x0E]]
    rows[:, 10] = bxr
    rows[:, 14] = mwr
    rows[:, 15] = vce_cr
    for row in range(height):
        line = first_line + row
        if start <= line < end:
            rows[row, 11] = (byr + line - start) & 0x1FF
            rows[row, 12] = flags | 8
            rows[row, 13] = line - start
        else:
            rows[row, 11] = byr
            rows[row, 12] = flags
    return rows


def log_rows(log: line_log.LineLog, first_line: int, height: int) -> npt.NDArray[np.uint16]:
    """`rows_of`, each row from the registers its line was drawn with. Lines outside the display
    show no register, and the core runs them before the display starts, while the game sets up
    the frame: their rows hold the first displayed line's."""
    at = first_line - log.first_line
    logged = log.registers[at : at + height]
    displayed = np.flatnonzero(logged[:, 12] & DISPLAYED)
    rows = np.zeros((height, ROW_FIELDS), dtype=np.uint16)
    for row in range(height):
        shown = bool(logged[row, 12] & DISPLAYED)
        fields = logged[row] if shown or not len(displayed) else logged[displayed[0]]
        cr, bxr, byr, line = stored_cr(int(fields[0])), fields[2], int(fields[3]), 0
        scroll_x, scroll_y = bxr, byr
        if shown:
            line = int(fields[13])
            scroll_y = (byr + line) & 0x1FF
            if not fields[12] & BURST:  # else nothing latched a scroll
                scroll_x, scroll_y = fields[10], int(fields[11]) & 0x1FF
        flags = (cr >> 7) & 1 | ((cr >> 6) & 1) << 1 | int(fields[12]) & BURST
        rows[row, 1:10] = fields[1:10]
        rows[row, 0] = cr
        rows[row, 10:] = (
            scroll_x, scroll_y, flags | (DISPLAYED if shown else 0), line, fields[4],
            fields[14] & 0x87,
        )  # fmt: skip
    return rows


def read(source: Source, height: int) -> Memory:
    """The files (little-endian words, as the core keeps them) and the rows' place: the first
    one's VDC line, how many there are and their size."""
    registers = area(source, _native.MEMORY_PCE_REGISTERS, 48)
    first_line = first_line_of(source)
    vram = area(source, _native.MEMORY_VIDEO_RAM, 0x10000)
    palette = area(source, _native.MEMORY_PCE_PALETTE, 1024)
    files = {
        "vram.bin": vram,
        "palette.bin": palette,
        "sat.bin": area(source, _native.MEMORY_PCE_SAT, 512),
        "registers.bin": rows_of(registers, first_line, height).astype("<u2").tobytes(),
    }
    info = {
        "firstLine": str(first_line),
        "rows": str(height),
        "rowBytes": str(2 * ROW_FIELDS),
    }
    log = line_log.read_log(source)
    if log is None:
        return Memory(files, info)
    end = {line_log.PALETTE: ("palette", words(palette)), line_log.VRAM: ("VRAM", words(vram))}
    at = first_line - log.first_line
    rows = slice(at, at + height)
    files |= {
        "vram.bin": log.memories[line_log.VRAM].start.tobytes(),
        "palette.bin": log.memories[line_log.PALETTE].start.tobytes(),
        "registers.bin": log_rows(log, first_line, height).astype("<u2").tobytes(),
        "palette-writes.bin": line_log.writes_file(log.memories[line_log.PALETTE]),
        "vram-writes.bin": line_log.writes_file(log.memories[line_log.VRAM]),
        "line-writes.bin": log.drawn[rows].tobytes(),
    }
    info |= line_log.count_keys(log, {line_log.PALETTE: "palette", line_log.VRAM: "vram"})
    return Memory(files, info, log.warnings(end, rows), per_line=True)


def sprites(sat: bytes, registers: bytes) -> int:
    """SAT sprites whose box overlaps the display: 64 off the top and 32 off the left in the
    VDC's coordinates, as high as the display (VDR + 1 lines) and as wide as HDR's."""
    vdc = words(registers[:40])
    width = ((int(vdc[0x0B]) & 0x7F) + 1) * 8
    height = (int(vdc[0x0D]) & 0x1FF) + 1
    count = 0
    for y, x, _, attributes in struct.iter_unpack("<4H", sat):
        y &= 0x3FF
        x &= 0x3FF
        w = 32 if attributes & 0x0100 else 16
        h = (16, 32, 64, 64)[(attributes >> 12) & 3]
        if y + h > 64 and y < 64 + height and x + w > 32 and x < 32 + width:
            count += 1
    return count


def scan(source: Source) -> dict[str, str]:
    registers = area(source, _native.MEMORY_PCE_REGISTERS, 48)
    cr = int(words(registers[:40])[0x05])
    return {
        "sprites": str(sprites(area(source, _native.MEMORY_PCE_SAT, 512), registers)),
        "hint": str((cr >> 2) & 1),
    }


SYSTEM = System(
    name="PC Engine",
    ids=(_native.MEMORY_PCE_REGISTERS,),
    files=(
        "vram.bin",
        "palette.bin",
        "sat.bin",
        "registers.bin",
        "palette-writes.bin",
        "vram-writes.bin",
        "line-writes.bin",
    ),
    scan_columns=("sprites", "hint"),
    # Mesen's 242 rows from VDC line 14, so rows line up with ppu's Mesen dumps (docs/dump.md,
    # "PC Engine framing").
    framing_options={
        "mednafen_pce_fast": {"pce_fast_initial_scanline": "0", "pce_fast_last_scanline": "241"},
        "gth_testcore": {"gth_testcore_initial_scanline": "0"},
    },
    picture_options=(
        "pce_fast_nospritelimit",
        "pce_fast_hoverscan",
        "pce_fast_initial_scanline",
        "pce_fast_last_scanline",
        "pce_fast_palette",
    ),
    read=read,
    scan=scan,
)
