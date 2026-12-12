"""PC Engine frames, from our PCE Fast fork (docs/dump.md, "PC Engine")."""

from __future__ import annotations

import struct

import numpy as np
import numpy.typing as npt

from gtharness import _native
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


def rows_of(registers: bytes, first_line: int, height: int) -> npt.NDArray[np.uint16]:
    """``registers.bin``'s rows (docs/dump.md, "PC Engine"), one per output line from VDC line
    ``first_line``, all from the frame-end registers (``perLine=no``): ``SCROLL_X/Y`` and
    ``LINE`` are derived for an unsplit frame, and ``MWR_LATCHED`` is ``MWR``."""
    vdc = words(registers[:40])
    cr = int(vdc[0x05])
    cr &= ~0x0700
    if (cr >> 4) & 3 == 3:
        cr = (cr & ~0x30) | 0x20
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


def read(source: Source, height: int) -> Memory:
    """The files (little-endian words, as the core keeps them) and the rows' place: the first
    one's VDC line, how many there are and their size."""
    registers = area(source, _native.MEMORY_PCE_REGISTERS, 48)
    first_line = first_line_of(source)
    files = {
        "vram.bin": area(source, _native.MEMORY_VIDEO_RAM, 0x10000),
        "palette.bin": area(source, _native.MEMORY_PCE_PALETTE, 1024),
        "sat.bin": area(source, _native.MEMORY_PCE_SAT, 512),
        "registers.bin": rows_of(registers, first_line, height).astype("<u2").tobytes(),
    }
    info = {
        "firstLine": str(first_line),
        "rows": str(height),
        "rowBytes": str(2 * ROW_FIELDS),
    }
    return Memory(files, info)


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
    files=("vram.bin", "palette.bin", "sat.bin", "registers.bin"),
    scan_columns=("sprites", "hint"),
    # Mesen's 242 rows from VDC line 14, so rows line up with ppu's Mesen dumps (docs/dump.md,
    # "PC Engine framing").
    framing_options={
        "mednafen_pce_fast": {"pce_fast_initial_scanline": "0", "pce_fast_last_scanline": "241"},
        "gth_testcore": {"gth_testcore_initial_scanline": "0"},
    },
    read=read,
    scan=scan,
)
