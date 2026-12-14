"""Super Nintendo frames, from our Snes9x fork (docs/dump.md, "Super Nintendo")."""

from __future__ import annotations

import numpy as np
import numpy.typing as npt

from gtharness import _native
from gtharness.dump import line_log
from gtharness.dump.system import Memory, Source, System, area, words
from gtharness.errors import ConfigError

Rows = npt.NDArray[np.uint16]

CORE_FIELDS = 72
"""Fields (u16) of the core's register rows: docs/libretro.md, "The line log"."""
ROW_FIELDS = 45
"""Fields (u16) per ``registers.bin`` row."""
SCROLL, MATRIX, FIXED, SPRITE_ORDER, FIELD = 52, 60, 68, 69, 70
"""Where the core's rows hold what isn't a register's last byte: those are fields 0 to 51, for
$2100 to $2133."""
INIDISP, OBSEL, OAMADDL, OAMADDH, BGMODE, SETINI = 0x00, 0x01, 0x02, 0x03, 0x05, 0x33
BLANK = 0x80
"""INIDISP's forced blank."""
LINES = 239
"""The most lines a field has: a higher picture holds two."""
OVERSCAN = "snes9x_overscan"
SIZES = (
    ((8, 8), (16, 16)), ((8, 8), (32, 32)), ((8, 8), (64, 64)), ((16, 16), (32, 32)),
    ((16, 16), (64, 64)), ((32, 32), (64, 64)), ((16, 32), (32, 64)), ((16, 32), (32, 32)),
)  # fmt: skip
"""OBSEL's small and large sprites, by its bits 5-7: (width, height)."""


def rows_of(core: Rows) -> Rows:
    """``registers.bin``'s rows (docs/dump.md, "Super Nintendo") from the core's."""
    registers = core[:, :SCROLL]
    oamadd = (
        registers[:, OAMADDL]
        | (registers[:, OAMADDH] & 1) << 8
        | (registers[:, OAMADDH] >> 7) << 15
    )
    matrix = core[:, MATRIX : MATRIX + 8].copy()
    matrix[:, 6:] &= 0x1FFF
    columns = [
        registers[:, INIDISP] & 0x8F,
        registers[:, OBSEL],
        oamadd,
        registers[:, BGMODE : 0x0C + 1],  # BGMODE, MOSAIC, BG1SC-BG4SC, BG12NBA, BG34NBA
        core[:, SCROLL : SCROLL + 8] & 0x3FF,
        registers[:, 0x1A],  # M7SEL
        matrix,
        registers[:, 0x23 : 0x31 + 1],  # W12SEL to CGADSUB
        core[:, FIXED],
        registers[:, SETINI],
    ]
    return np.column_stack(columns).astype(np.uint16)


def lines_of(height: int) -> int:
    """How many lines a picture of ``height`` rows has: an interlaced one shows each twice."""
    return height // 2 if height > LINES else height


def _unexpected_order(core: Rows) -> int:
    """How many displayed lines put another sprite first than OAMADD says: the core follows the
    address as OAM is written, and orders by line when it stops at an odd word."""
    addresses = core[:, OAMADDL] | (core[:, OAMADDH] & 1) << 8
    first = np.where(core[:, OAMADDH] & 0x80, (addresses >> 1) & 0x7F, 0)
    shown = core[:, INIDISP] & BLANK == 0
    return int(np.count_nonzero(shown & (core[:, SPRITE_ORDER] != first)))


def read(source: Source, height: int) -> Memory:
    """The files (little-endian words, as the core keeps them), the rows' size and which field
    of an interlaced picture this frame drew."""
    if source.option(OVERSCAN) not in (None, "auto"):
        raise ConfigError(f"gth dump needs {OVERSCAN} = auto, so that rows are lines")
    registers = words(area(source, _native.MEMORY_SNES_REGISTERS, 2 * CORE_FIELDS))
    vram = area(source, _native.MEMORY_VIDEO_RAM, 0x10000)
    cgram = area(source, _native.MEMORY_SNES_CGRAM, 512)
    oam = area(source, _native.MEMORY_SNES_OAM, 544)
    lines = lines_of(height)
    core = np.tile(registers, (lines, 1))
    files = {"vram.bin": vram, "cgram.bin": cgram, "oam.bin": oam}
    info = {
        "rows": str(lines),
        "rowBytes": str(2 * ROW_FIELDS),
        "field": str(registers[FIELD]),
    }
    warnings = []
    log = line_log.read_log(source)
    if log is not None:
        rows = slice(0, lines)
        core = log.registers[rows]
        memories = {
            line_log.PALETTE: ("cgram", "palette", cgram),
            line_log.VRAM: ("vram", "vram", vram),
            line_log.SPRITES: ("oam", "oam", oam),
        }
        for memory, (name, _, _) in memories.items():
            files[f"{name}.bin"] = log.memories[memory].start.tobytes()
            files[f"{name}-writes.bin"] = line_log.writes_file(log.memories[memory])
        files["line-writes.bin"] = log.drawn[rows].tobytes()
        info |= line_log.count_keys(log, {memory: key for memory, (_, key, _) in memories.items()})
        end = {memory: (name.upper(), words(data)) for memory, (name, _, data) in memories.items()}
        warnings = log.warnings(end, rows)
        other = _unexpected_order(core)
        if other:
            warnings.append(f"{other} lines put another sprite first than OAMADD's")
    if height > LINES:
        warnings.append("the screenshot is interlaced: the other field's rows are an older frame's")
    files["registers.bin"] = rows_of(core).astype("<u2").tobytes()
    return Memory(files, info, warnings, per_line=log is not None)


def sprites(oam: bytes, registers: Rows) -> int:
    """OAM sprites whose box overlaps the screen."""
    small_large = SIZES[int(registers[OBSEL]) >> 5]
    height = LINES if registers[SETINI] & 4 else 224
    count = 0
    for sprite in range(128):
        x, y = oam[sprite * 4], oam[sprite * 4 + 1]
        high = oam[512 + sprite // 4] >> (sprite % 4 * 2)
        w, h = small_large[high >> 1 & 1]
        if registers[SETINI] & 2:
            h //= 2
        x -= (high & 1) << 8
        if x + w > 0 and (y < height or y + h > 256):
            count += 1
    return count


def scan(source: Source) -> dict[str, str]:
    registers = words(area(source, _native.MEMORY_SNES_REGISTERS, 2 * CORE_FIELDS))
    return {
        "sprites": str(sprites(area(source, _native.MEMORY_SNES_OAM, 544), registers)),
        "bg_mode": str(registers[BGMODE] & 7),
    }


SYSTEM = System(
    name="SNES",
    ids=(_native.MEMORY_SNES_REGISTERS,),
    files=(
        "vram.bin",
        "cgram.bin",
        "oam.bin",
        "registers.bin",
        "cgram-writes.bin",
        "vram-writes.bin",
        "oam-writes.bin",
        "line-writes.bin",
    ),
    scan_columns=("sprites", "bg_mode"),
    # The default crops a 239-line picture to its middle 224.
    framing_options={"snes9x": {OVERSCAN: "auto"}},
    picture_options=(
        "snes9x_reduce_sprite_flicker",
        "snes9x_layer_1",
        "snes9x_layer_2",
        "snes9x_layer_3",
        "snes9x_layer_4",
        "snes9x_layer_5",
        "snes9x_gfx_clip",
        "snes9x_gfx_transp",
        "snes9x_gfx_hires",
        "snes9x_hires_blend",
        "snes9x_blargg",
        OVERSCAN,
    ),
    read=read,
    scan=scan,
)
