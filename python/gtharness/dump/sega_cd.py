"""Sega CD (Mega-CD) frames, from our Genesis Plus GX fork: the Genesis's memory, so far
(docs/dump.md, "Sega CD")."""

from __future__ import annotations

from gtharness import _native
from gtharness.dump import genesis
from gtharness.dump.system import Memory, Source, System, area, words


def read(source: Source, height: int) -> Memory:
    memory = genesis.read(source, height)
    memory.warnings.append("Mega-CD word RAM and ASIC state aren't dumped yet (CD2)")
    return memory


def scan(source: Source) -> dict[str, str]:
    gate_array = words(area(source, _native.MEMORY_SCD_REGS, 512))
    return genesis.scan(source) | {
        "wordram_mode": str((int(gate_array[1]) >> 2) & 1),
        "gron": str((int(gate_array[0x2C]) >> 15) & 1),
    }


SYSTEM = System(
    name="Sega CD",
    ids=(*genesis.SYSTEM.ids, _native.MEMORY_SCD_REGS),
    files=genesis.SYSTEM.files,
    scan_columns=(*genesis.SYSTEM.scan_columns, "wordram_mode", "gron"),
    framing_options={},
    picture_options=genesis.SYSTEM.picture_options,
    read=read,
    scan=scan,
)
