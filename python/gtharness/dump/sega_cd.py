"""Sega CD (Mega-CD) frames, from our Genesis Plus GX fork: the Genesis's files, and the CD
side's word RAM and graphics ASIC (docs/dump.md, "Sega CD")."""

from __future__ import annotations

import struct

import numpy as np

from gtharness import _native
from gtharness.dump import genesis
from gtharness.dump.system import Memory, Source, System, area, words

WORD_RAM_SIZE = 0x40000
MEMORY_MODE = 0x02 // 2
"""$FF8002's word in the gate array's registers: bit 2 (MODE) is set in 1M mode."""
STAMP_SIZE = 0x58 // 2
"""$FF8058's: the first of the ASIC's eight registers, bit 15 GRON."""


def one_megabit(gate_array: np.ndarray) -> bool:
    """Whether word RAM is in 1M mode: two 128 KB banks, not one 256 KB block."""
    return bool(gate_array[MEMORY_MODE] & 1 << 2)


def word_ram(source: Source, gate_array: np.ndarray) -> bytes:
    """Word RAM in 2M order, big-endian, whichever mode it is in. The core keeps a buffer for
    each mode and the other one is stale, so only the current mode's is read."""
    if one_megabit(gate_array):
        # 2M word 2i is bank 0's word i, and 2i + 1 is bank 1's.
        banks = words(area(source, _native.MEMORY_SCD_WORD_RAM_1M, WORD_RAM_SIZE))
        data = banks.reshape(2, -1).T
    else:
        data = words(area(source, _native.MEMORY_SCD_WORD_RAM_2M, WORD_RAM_SIZE))
    return data.astype(">u2").tobytes()


def asic(source: Source, gate_array: np.ndarray) -> bytes:
    """``asic.bin``: $FF8002, $FF8058 to $FF8066, a zero word, and the core's render state."""
    registers = [gate_array[MEMORY_MODE], *gate_array[STAMP_SIZE : STAMP_SIZE + 8], 0]
    state = struct.unpack("<3I2BH3I", area(source, _native.MEMORY_SCD_GFX_STATE, 28))
    *fields, trace, stamp_map = state
    # Until the ASIC first runs, or a state is loaded, its pointers are null, and their offsets
    # from word RAM are the process's addresses: 0 keeps the file the same from run to run.
    pointers = [offset if offset < WORD_RAM_SIZE else 0 for offset in (trace, stamp_map)]
    return struct.pack(">10H9I", *map(int, registers), *fields, *pointers)


def read(source: Source, height: int) -> Memory:
    memory = genesis.read(source, height)
    gate_array = words(area(source, _native.MEMORY_SCD_REGS, 512))
    memory.files["wordram.bin"] = word_ram(source, gate_array)
    memory.files["asic.bin"] = asic(source, gate_array)
    return memory


def scan(source: Source) -> dict[str, str]:
    gate_array = words(area(source, _native.MEMORY_SCD_REGS, 512))
    return genesis.scan(source) | {
        "wordram_mode": str(int(one_megabit(gate_array))),
        "gron": str((int(gate_array[STAMP_SIZE]) >> 15) & 1),
    }


SYSTEM = System(
    name="Sega CD",
    ids=(*genesis.SYSTEM.ids, _native.MEMORY_SCD_REGS),
    files=(*genesis.SYSTEM.files, "wordram.bin", "asic.bin"),
    scan_columns=(*genesis.SYSTEM.scan_columns, "wordram_mode", "gron"),
    framing_options={},
    picture_options=genesis.SYSTEM.picture_options,
    read=read,
    scan=scan,
)
