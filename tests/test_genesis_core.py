"""Mega Drive savestates on the real core, our Genesis Plus GX fork (docs/cores.md, "Forks"), with
a 68000 program made here (this repository's own, MIT like the rest), so it needs no ROM. A run
from a loaded state is the run that saved it, to the cycle. docs/testing.md, "Core tests", says
which build of the core it takes and when it skips.

Upstream's states leave out when the 68000 is next held up for a memory refresh, so after a load
its timing moved by a few cycles, which a game can see."""

import hashlib
import struct
from pathlib import Path

import pytest

from gtharness import _native
from real_cores import find_core

SYSTEM_RAM = 2  # RETRO_MEMORY_SYSTEM_RAM
VERSION = b"GENPLUS-GX 1.7."
FRAMES = 200
SAVE_AT = range(20, 100, 5)


def timing_image() -> bytes:
    """A program that adds the VDP's H/V counter to a running sum, as fast as it can, and writes
    each sum to RAM: one cycle's difference changes everything after it."""
    program = bytes.fromhex(
        "46fc2700"  # move.w #$2700,sr
        "41f900ff0000"  # restart: lea $ff0000,a0
        "43f900c00008"  # lea $c00008,a1
        "d251"  # loop: add.w (a1),d1
        "e359"  # rol.w #1,d1
        "30c1"  # move.w d1,(a0)+
        "b1fc00ff8000"  # cmpa.l #$ff8000,a0
        "66f2"  # bne loop
        "60e4"  # bra restart
    )
    rom = bytearray(0x20000)
    struct.pack_into(">II", rom, 0, 0x00FFFF00, 0x200)  # the stack and the start
    rom[0x100:0x110] = b"SEGA MEGA DRIVE "
    rom[0x1F0:0x1F3] = b"JUE"
    rom[0x200 : 0x200 + len(program)] = program
    return bytes(rom)


@pytest.fixture
def load(tmp_path: Path):
    library = find_core("genesis_plus_gx")
    image = tmp_path / "timing.md"
    image.write_bytes(timing_image())
    open_core: list[_native.Core] = []

    def load() -> _native.Core:
        """A fresh core, which closes the one before: a process runs one at a time."""
        while open_core:
            open_core.pop().close()
        core = _native.Core(library, image, tmp_path, {}, 0, 224, 320, None, 0, "area",
                            False, False)  # fmt: skip
        open_core.append(core)
        return core

    yield load
    while open_core:
        open_core.pop().close()


def ram_after_each(core: _native.Core, frames: int) -> list[str]:
    out = []
    for _ in range(frames):
        core.step(1, 0, 0.0)
        out.append(hashlib.sha256(core.memory(SYSTEM_RAM)).hexdigest())
    return out


@pytest.fixture
def saved(load) -> tuple[list[str], dict[int, bytes]]:
    """RAM after each frame of a run from power-on, and the states saved during it."""
    core = load()
    run, states = [], {}
    for frame in range(FRAMES):
        if frame in SAVE_AT:
            states[frame] = core.serialize()
        run += ram_after_each(core, 1)
    assert len(set(run)) == FRAMES
    return run, states


def test_a_loaded_state_continues_the_run_exactly(load, saved):
    run, states = saved
    core = load()
    for frame, state in states.items():
        core.unserialize(state)
        assert ram_after_each(core, 40) == run[frame : frame + 40], f"before frame {frame}"


def test_a_load_brings_back_every_byte_of_the_state(load):
    """All in one open core: a state holds host pointers, so in another core, whose library may be
    elsewhere in memory, it is saved again with other bytes."""
    core = load()
    for frames in SAVE_AT:
        ram_after_each(core, frames)
        state = core.serialize()
        ram_after_each(core, 7)
        assert core.serialize() != state
        core.unserialize(state)
        again = core.serialize()
        assert [i for i in range(len(state)) if state[i] != again[i]] == []


def test_states_of_the_older_format_still_load(load, saved):
    """1.7.6 is upstream's format, without the refresh counter. Such a state runs on as it did in
    the builds that saved it: the same each time, but not always the run it came from."""
    run, states = saved
    runs = []
    for frames_before in (0, 33):  # what ran before the load doesn't matter
        core = load()
        ram_after_each(core, frames_before)
        runs.append({})
        for frame, state in states.items():
            assert state.startswith(VERSION + b"7")
            core.unserialize(VERSION + b"6" + state[len(VERSION) + 1 :])
            runs[-1][frame] = ram_after_each(core, 10)
    assert runs[0] == runs[1]
    assert any(runs[0][frame] != run[frame : frame + 10] for frame in states)
