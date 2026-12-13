"""Genesis (Mega Drive) frames, from our Genesis Plus GX fork (docs/dump.md, "Genesis")."""

from __future__ import annotations

import struct

import numpy as np
import numpy.typing as npt

from gtharness import _native
from gtharness.dump import line_log
from gtharness.dump.system import Memory, Source, System, area, words


def cram_to_bus(packed: npt.NDArray[np.uint16]) -> npt.NDArray[np.uint16]:
    """Genesis Plus GX's packed CRAM (``BBBGGGRRR``) as the VDP's bus words
    (``0000BBB0GGG0RRR0``)."""
    p = packed.astype(np.uint16)
    return ((p & 0x1C0) << 3) | ((p & 0x38) << 2) | ((p & 7) << 1)


def files(source: Source) -> dict[str, bytes]:
    """VRAM in VDP address order, CRAM as bus words and VSRAM as stored (unmasked), all
    big-endian, and registers 0-23."""
    vram = words(area(source, _native.MEMORY_VIDEO_RAM, 0x10000))
    cram = cram_to_bus(words(area(source, _native.MEMORY_GENESIS_CRAM, 128)))
    vsram = words(area(source, _native.MEMORY_GENESIS_VSRAM, 80))
    reg = area(source, _native.MEMORY_GENESIS_REG, 32)
    return {
        "vram.bin": vram.astype(">u2").tobytes(),
        "cram.bin": cram.astype(">u2").tobytes(),
        "vsram.bin": vsram.astype(">u2").tobytes(),
        "registers.bin": bytes(reg[:24]),
    }


def sprites(vram_be: bytes, reg: bytes) -> int:
    """Sprites in the VDP's link list (from entry 0, at most 80 in H40, 64 in H32) whose box
    overlaps the active display. Coordinates are 128 off screen, as the VDP keeps them: Y has
    9 bits, except in interlace mode 2 (register 12 bits 1-2 both set) where it has 10 and
    counts half lines (the core's ``parse_satb_m5_im2``; ``parse_satb_m5`` otherwise), so
    heights and the screen double."""
    h40 = bool(reg[12] & 0x81)
    base = ((reg[5] & (0x7E if h40 else 0x7F)) << 9) & 0xFFFF
    width = 320 if h40 else 256
    height = 240 if reg[1] & 0x08 else 224
    limit = 80 if h40 else 64
    im2 = reg[12] & 0x06 == 0x06
    y_mask, scale = (0x3FF, 2) if im2 else (0x1FF, 1)
    count, index = 0, 0
    for _ in range(limit):
        at = (base + 8 * index) & 0xFFFF
        y, size_link, _, x = struct.unpack_from(">4H", vram_be, at)
        y &= y_mask
        x &= 0x1FF
        w = 8 * (((size_link >> 10) & 3) + 1)
        h = 8 * (((size_link >> 8) & 3) + 1) * scale
        if y + h > 128 * scale and y < (128 + height) * scale and x + w > 128 and x < 128 + width:
            count += 1
        index = size_link & 0x7F
        if index == 0 or index >= limit:
            break
    return count


def window(reg: bytes) -> bool:
    """Whether registers 17 and 18 put a window on screen: a non-zero position, or the
    window to the right of or below position 0 (the whole screen)."""
    return any(reg[r] & 0x1F or reg[r] & 0x80 for r in (17, 18))


LINE_FIELDS = 32
"""Fields (u16) per ``line-registers.bin`` row."""


def lines_of(log: line_log.LineLog) -> int:
    """How many lines the frame displayed: up to the last one drawn (there must be one)."""
    return int(np.flatnonzero(log.is_drawn)[-1]) + 1


def read(source: Source, height: int) -> Memory:
    """The memory at the frame's end, or with a line log at the start of line 0 (the registers
    are then the first drawn line's), and what changed after it."""
    memory = files(source)
    log = line_log.read_log(source)
    if log is None or not log.is_drawn.any():  # the latter in a Master System mode
        return Memory(memory)
    end = {
        line_log.PALETTE: ("CRAM", words(area(source, _native.MEMORY_GENESIS_CRAM, 128))),
        line_log.VRAM: ("VRAM", words(area(source, _native.MEMORY_VIDEO_RAM, 0x10000))),
        line_log.SCROLL: ("VSRAM", words(area(source, _native.MEMORY_GENESIS_VSRAM, 80))),
    }
    rows = slice(0, lines_of(log))
    cram, vram, vsram = (log.memories[memory] for memory in end)
    memory = {
        "vram.bin": vram.start.astype(">u2").tobytes(),
        "cram.bin": cram_to_bus(cram.start).astype(">u2").tobytes(),
        "vsram.bin": vsram.start.astype(">u2").tobytes(),
        "registers.bin": log.registers[log.is_drawn.argmax(), :24].astype(np.uint8).tobytes(),
        "line-registers.bin": log.registers[rows].astype("<u2").tobytes(),
        "palette-writes.bin": line_log.writes_file(cram, cram_to_bus),
        "vram-writes.bin": line_log.writes_file(vram),
        "vsram-writes.bin": line_log.writes_file(vsram),
        "line-writes.bin": log.drawn[rows].tobytes(),
    }
    info = {"rows": str(rows.stop), "rowBytes": str(2 * LINE_FIELDS)}
    info |= line_log.count_keys(
        log, {line_log.PALETTE: "palette", line_log.VRAM: "vram", line_log.SCROLL: "vsram"}
    )
    return Memory(memory, info, log.warnings(end, rows), per_line=True)


def scan(source: Source) -> dict[str, str]:
    reg = area(source, _native.MEMORY_GENESIS_REG, 32)
    return {
        "sprites": str(sprites(files(source)["vram.bin"], reg)),
        "h40": str(int(bool(reg[12] & 0x81))),
        "hscroll_mode": str(reg[11] & 3),
        "window": str(int(window(reg))),
        "hint": str((reg[0] >> 4) & 1),
    }


SYSTEM = System(
    name="Genesis",
    ids=(_native.MEMORY_GENESIS_REG,),
    files=(
        "vram.bin",
        "cram.bin",
        "vsram.bin",
        "registers.bin",
        "line-registers.bin",
        "palette-writes.bin",
        "vram-writes.bin",
        "vsram-writes.bin",
        "line-writes.bin",
    ),
    scan_columns=("sprites", "h40", "hscroll_mode", "window", "hint"),
    framing_options={},
    picture_options=(
        "genesis_plus_gx_no_sprite_limit",
        "genesis_plus_gx_enhanced_vscroll",
        "genesis_plus_gx_enhanced_vscroll_limit",
        "genesis_plus_gx_render",
        "genesis_plus_gx_overscan",
        "genesis_plus_gx_left_border",
        "genesis_plus_gx_blargg_ntsc_filter",
        "genesis_plus_gx_lcd_filter",
        "genesis_plus_gx_gun_cursor",
    ),
    read=read,
    scan=scan,
)
