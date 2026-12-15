"""Small Super Nintendo programs for tests/test_snes_core.py, made here: they are this
repository's own (MIT, like the rest of the repo), so the tests need no ROM, download nothing and
commit nothing (docs/roms.md, "Rules"). Also `run`, which that file runs in a fresh process."""

import hashlib
import struct
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from gtharness import _native

ORIGIN = 0x8000
"""Where the image's only 32 KiB bank is mapped, and the CPU starts."""

IMPLIED = {
    "sei": 0x78, "clc": 0x18, "xce": 0xFB, "txs": 0x9A, "txa": 0x8A, "inx": 0xE8, "dex": 0xCA,
    "inc_a": 0x1A, "wai": 0xCB,
}  # fmt: skip
BYTE = {"rep": 0xC2, "sep": 0xE2, "lda": 0xA9, "and_": 0x29, "eor": 0x49, "adc": 0x69}
WORD = {"ldx": 0xA2, "cpx": 0xE0}
ABSOLUTE = {
    "lda_at": 0xAD, "sta": 0x8D, "stz": 0x9C, "ldx_at": 0xAE, "stx": 0x8E, "cpx_at": 0xEC,
    "cmp_at": 0xCD, "eor_at": 0x4D, "adc_at": 0x6D, "lsr": 0x4E, "ror": 0x6E, "inc": 0xEE,
    "lda_x": 0xBD, "sta_x": 0x9D, "stz_x": 0x9E, "jmp": 0x4C,
}  # fmt: skip
BRANCH = {"bne": 0xD0, "bpl": 0x10, "bmi": 0x30, "bcc": 0x90}


class Program:
    """A 65816 assembler of the few instructions these programs use, with 8-bit A and 16-bit X:
    ``p.lda(1)`` loads a value, ``p.lda_at(address)`` a byte of memory, and ``_x`` adds X."""

    def __init__(self) -> None:
        self.code = bytearray()

    def here(self) -> int:
        return ORIGIN + len(self.code)

    def __getattr__(self, name: str):
        if name in IMPLIED:
            return lambda: self.code.append(IMPLIED[name])
        if name in BYTE:
            return lambda value: self.code.extend([BYTE[name], value & 0xFF])
        if name in WORD or name in ABSOLUTE:
            opcode = (WORD | ABSOLUTE)[name]
            return lambda value: self.code.extend(struct.pack("<BH", opcode, value))
        if name in BRANCH:
            return lambda to: self.code.extend(
                struct.pack("<Bb", BRANCH[name], to - self.here() - 2)
            )
        raise AttributeError(name)

    def set(self, register: int, *values: int) -> None:
        """Writes ``values`` to a register, one after the other."""
        for value in values:
            self.lda(value)
            self.sta(register)

    def image(self, title: str = "GTH TEST IMAGE") -> bytes:
        rom = bytearray(0x8000)
        rom[: len(self.code)] = self.code
        rom[0x7FC0:0x7FD5] = title.encode().ljust(21)
        rom[0x7FD5:0x7FDA] = bytes([0x20, 0, 5, 0, 1])  # LoROM, 32 KiB, no SRAM, North America
        struct.pack_into("<H", rom, 0x7FFC, ORIGIN)  # reset
        return bytes(rom)


def start() -> Program:
    """Native mode, the stack, and the PPU blanked with its registers, VRAM and OAM clear."""
    p = Program()
    p.sei(), p.clc(), p.xce(), p.rep(0x10), p.sep(0x20)
    p.ldx(0x1FFF), p.txs()
    p.set(0x2100, 0x80)
    p.stz(0x4200), p.stz(0x420B), p.stz(0x420C)
    for twice in range(2):  # the scroll and Mode 7 registers take two bytes
        p.ldx(0x2101 + twice * 0x0C)
        loop = p.here()
        p.stz_x(0), p.stz_x(0), p.inx(), p.cpx(0x2134)
        p.bne(loop)
    p.ldx(0)
    loop = p.here()
    p.stz_x(0x0000), p.inx(), p.cpx(0x1F00)  # RAM, below the stack
    p.bne(loop)
    p.set(0x2115, 0x80), p.stz(0x2116), p.stz(0x2117), p.ldx(0)
    loop = p.here()
    p.stz(0x2118), p.stz(0x2119), p.inx(), p.cpx(0x8000)
    p.bne(loop)
    p.stz(0x2102), p.stz(0x2103), p.ldx(128)
    loop = p.here()
    p.stz(0x2104), p.set(0x2104, 240), p.stz(0x2104), p.stz(0x2104), p.dex()  # below the screen
    p.bne(loop)
    return p


def wait_vblank(p: Program) -> None:
    """Until the next vertical blank starts."""
    loop = p.here()
    p.lda_at(0x4212)
    p.bmi(loop)
    loop = p.here()
    p.lda_at(0x4212)
    p.bpl(loop)


RED, BLUE, GREEN, WHITE = 0x001F, 0x7C00, 0x03E0, 0x7FFF


def colour(p: Program, index: int, value: int) -> None:
    p.set(0x2121, index), p.set(0x2122, value & 0xFF, value >> 8)


def tile(p: Program, planes: int) -> None:
    """Writes the 8 rows of tile 0, which fills the background and is the sprite's, each pixel
    with colour ``planes``."""
    p.stz(0x2116), p.stz(0x2117)
    for _ in range(8):
        p.set(0x2118, 0xFF * (planes & 1)), p.set(0x2119, 0xFF * (planes >> 1))


def sprite(p: Program, x: int) -> None:
    p.stz(0x2102), p.stz(0x2103)
    p.set(0x2104, x, 149, 0, 0x30)


def wait_for(p: Program, line: int, dot: int) -> None:
    """Until the timer interrupt of ``dot`` on scanline ``line``. With interrupts off, WAI only
    waits for one."""
    p.set(0x4207, dot & 0xFF), p.set(0x4208, dot >> 8)
    p.set(0x4209, line), p.stz(0x420A)
    p.set(0x4200, 0x30), p.wai(), p.lda_at(0x4211)


def split_image() -> bytes:
    """The background is red; blue by a write to CGRAM early on line 60; half as bright by one to
    INIDISP late on line 100; blank from the end of line 120 to that of line 130, when its tile
    is redrawn in green and the white sprite moved from x = 100 to 200."""
    p = start()
    p.set(0x2105, 1), p.set(0x2107, 0x10), p.set(0x212C, 0x11)  # mode 1, BG1's map at $1000
    colour(p, 2, GREEN), colour(p, 129, WHITE), colour(p, 130, WHITE)
    frame = p.here()
    wait_vblank(p)
    p.set(0x2100, 0x80), tile(p, 1), colour(p, 1, RED), sprite(p, 100), p.set(0x2100, 0x0F)
    wait_for(p, 60, 10), colour(p, 1, BLUE)
    wait_for(p, 100, 200), p.set(0x2100, 0x08)
    wait_for(p, 120, 200), p.set(0x2100, 0x80), tile(p, 2), sprite(p, 200)
    wait_for(p, 130, 200), p.set(0x2100, 0x0F), p.stz(0x4200)
    p.jmp(frame)
    return p.image()


def writes_image(
    before: dict[int, int], writes: list[tuple[int, int, int, int]], title: str = "GTH TEST IMAGE"
) -> bytes:
    """The backdrop, red and blue by turns, behind two sprites on each of lines 41-48 and 81-88,
    at x = 100: 0 and 2 are white, and in front of 1 and 3, green. Each vertical blank sets the
    registers ``before``, then each of ``writes``, (scanline, dot, register, value), waits for its
    place. The core knows a game by its ``title``."""
    p = start()
    colour(p, 129, WHITE), colour(p, 145, GREEN)
    p.stz(0x2116), p.stz(0x2117)
    for _ in range(8):
        p.set(0x2118, 0xFF), p.stz(0x2119)
    p.stz(0x2102), p.stz(0x2103)
    for y, attributes in [(40, 0x30), (40, 0x32), (80, 0x30), (80, 0x32)]:
        p.set(0x2104, 100, y, 0, attributes)
    p.set(0x212C, 0x10)
    frame = p.here()
    for backdrop in (RED, BLUE):
        wait_vblank(p)
        p.set(0x2100, 0x80), colour(p, 0, backdrop)
        for register, value in before.items():
            p.set(register, value)
        p.set(0x2100, 0x0F)
        for line, dot, register, value in writes:
            wait_for(p, line, dot), p.set(register, value)
        p.stz(0x4200)
    p.jmp(frame)
    return p.image(title)


def overflow_image() -> bytes:
    """40 sprites on lines 201-208, too many for the PPU, in frames that line 60 splits. Each
    vertical blank adds STAT77's sprite overflow flags to `TOTAL`."""
    p = start()
    p.set(0x212C, 0x10), p.stz(0x2102), p.stz(0x2103), p.ldx(40)
    loop = p.here()
    p.stz(0x2104), p.set(0x2104, 200), p.stz(0x2104), p.stz(0x2104), p.dex()
    p.bne(loop)
    p.set(0x4209, 60), p.stz(0x420A)
    frame = p.here()
    wait_vblank(p)
    p.lda_at(0x213E), p.and_(0xC0), p.clc(), p.adc_at(TOTAL), p.sta(TOTAL)
    p.set(0x2100, 0x0F), colour(p, 1, RED)
    p.set(0x4200, 0x20), p.wai(), p.lda_at(0x4211), p.stz(0x4200), colour(p, 1, BLUE)
    p.jmp(frame)
    return p.image()


def hires_image() -> bytes:
    """High resolution (mode 5), whose tiles are 16 pixels wide: a tile and the one after it. The
    background is all tile $3FF, red, whose other half is tile 0: blue and green by turns, changed
    in each vertical blank."""
    p = start()
    p.set(0x2105, 5), p.set(0x2107, 0x10), p.set(0x212C, 1), p.set(0x212D, 1)
    colour(p, 1, RED), colour(p, 2, GREEN), colour(p, 3, BLUE)
    p.stz(0x2116), p.set(0x2117, 0x10), p.ldx(0x400)
    loop = p.here()
    p.set(0x2118, 0xFF), p.set(0x2119, 0x03), p.dex()
    p.bne(loop)
    p.set(0x2116, 0xF0), p.set(0x2117, 0x3F)  # tile $3FF
    for _ in range(8):
        p.set(0x2118, 0xFF), p.stz(0x2119)
    frame = p.here()
    for planes in (2, 3):
        wait_vblank(p)
        p.set(0x2100, 0x80), tile(p, planes), p.set(0x2100, 0x0F)
    p.jmp(frame)
    return p.image()


MODE7_WINDOW = 40, 102
MODE7_VRAM, MODE7_COLOURS = 0xA000, 0xC000


def mode7_image(flip: bool, window: str | None, mosaic: int) -> bytes:
    """A still Mode 7 picture, unscaled, whose column x has colour x on every line: red x % 32 and
    green x // 32. ``flip`` is M7SEL's horizontal one, ``mosaic`` the size of a block, and
    `MODE7_WINDOW`'s columns are the backdrop's, black, where a ``window`` "hides" the background,
    and black where the colour window "blackens" them."""
    vram = bytearray()  # words: the map's first 29 rows in the low bytes (the picture starts a
    # line down), tiles 0-31 in the high ones
    for word in range(29 * 128):
        tile, pixel = word // 64, word % 64
        vram += bytes([word % 128 % 32, tile * 8 + pixel % 8 if tile < 32 else 0])
    colours = b"".join(struct.pack("<H", x) for x in range(256))
    p = start()
    p.set(0x2105, 7), p.set(0x212C, 1), p.set(0x211A, flip)
    p.set(0x211B, 0, 1), p.set(0x211E, 0, 1)  # the identity
    p.set(0x2106, (mosaic - 1) << 4 | (mosaic > 1))
    p.set(0x2126, MODE7_WINDOW[0]), p.set(0x2127, MODE7_WINDOW[1])
    if window == "hides":
        p.set(0x2123, 0x02), p.set(0x212E, 1)
    elif window == "blackens":
        p.set(0x2125, 0x20), p.set(0x2130, 0x80)
    p.stz(0x2116), p.stz(0x2117), p.ldx(0)
    loop = p.here()
    p.lda_x(MODE7_VRAM), p.sta(0x2118), p.inx()
    p.lda_x(MODE7_VRAM), p.sta(0x2119), p.inx(), p.cpx(len(vram))
    p.bne(loop)
    p.stz(0x2121), p.ldx(0)
    loop = p.here()
    p.lda_x(MODE7_COLOURS), p.sta(0x2122), p.inx(), p.cpx(len(colours))
    p.bne(loop)
    p.set(0x2100, 0x0F)
    p.jmp(p.here())
    image = bytearray(p.image())
    for at, data in [(MODE7_VRAM, vram), (MODE7_COLOURS, colours)]:
        image[at - ORIGIN : at - ORIGIN + len(data)] = data
    return bytes(image)


def sound_program() -> bytes:
    """The sound CPU's program, for address $0200: a looping sample with noise on voice 0, whose
    volume follows port 0, while port 1 counts as fast as it can."""
    sample = 0x0204
    data = struct.pack("<HH", sample, sample) + bytes([0x03]) + bytes(8)
    for register, value in [
        (0x6C, 0x3F), (0x0C, 0x7F), (0x1C, 0x7F), (0x3D, 1), (0x00, 0x7F), (0x01, 0x7F),
        (0x02, 0), (0x03, 0x10), (0x04, 0), (0x05, 0), (0x07, 0x7F), (0x5D, 2), (0x4C, 1),
    ]:  # fmt: skip
        data += bytes([0x8F, register, 0xF2, 0x8F, value, 0xF3])
    # mov a,$f4 / mov $f2,#0 / mov $f3,a / inc x / mov $f5,x / bra
    return data + bytes.fromhex("e4f4 8f00f2 c4f3 3d d8f5 2ff4")


SOUND_START = 0x020D
SEED, TOTAL, INDEX, OAM, TABLE, SOUND = 0x10, 0x12, 0x18, 0x200, 0x500, 0xF000


def busy_image() -> bytes:
    """A program whose every frame depends on all the ones before it and on the buttons: random
    modes, scrolls, colours, tiles, sprites and colour math by the CPU, DMA and HDMA, and a sound
    CPU whose timing it adds up, with the sprite overflow flags, in RAM."""
    sound = sound_program()
    p = start()
    p.ldx(0)
    loop = p.here()  # sprites 0-127 on overlapping lines, more than the PPU can draw
    p.txa(), p.sta_x(OAM), p.and_(0x7F), p.sta_x(OAM + 1), p.inx(), p.cpx(512)
    p.bne(loop)

    p.ldx(0xBBAA)  # the sound CPU's boot program is ready
    loop = p.here()
    p.cpx_at(0x2140)
    p.bne(loop)

    def answer() -> None:
        p.sta(0x2140)
        loop = p.here()
        p.cmp_at(0x2140)
        p.bne(loop)

    p.ldx(0x0200), p.stx(0x2142), p.set(0x2141, 1), p.lda(0xCC), answer(), p.ldx(0)
    loop = p.here()
    p.lda_x(SOUND), p.sta(0x2141), p.txa(), answer(), p.inx(), p.cpx(len(sound))
    p.bne(loop)
    p.ldx(SOUND_START), p.stx(0x2142), p.stz(0x2141), p.lda(len(sound) + 1), answer()

    p.set(SEED, 0x5A), p.set(0x4200, 1)  # read the joypads
    for at, value in enumerate([0x40, 0, 0x40, 0, 0x40, 0, 0]):  # HDMA to the fixed colour
        p.set(TABLE + at, value)
    for register, value in [(0x4310, 0), (0x4311, 0x32), (0x4312, 0), (0x4313, TABLE >> 8),
                            (0x4314, 0), (0x420C, 2)]:  # fmt: skip
        p.set(register, value)

    frame = p.here()
    wait_vblank(p)
    p.set(0x2100, 0x80)
    p.lda_at(0x213E), p.and_(0xC0), p.clc(), p.adc_at(TOTAL), p.sta(TOTAL)
    p.lda_at(0x2141), p.clc(), p.adc_at(TOTAL + 1), p.sta(TOTAL + 1)
    p.lda_at(0x4218), p.eor_at(SEED), p.eor_at(TOTAL), p.inc_a(), p.sta(SEED)
    p.lda_at(0x4219), p.eor_at(SEED + 1), p.eor_at(TOTAL + 1), p.sta(SEED + 1)
    p.lsr(SEED + 1), p.ror(SEED)
    skip = p.here() + 2 + 8
    p.bcc(skip), p.lda_at(SEED + 1), p.eor(0xB4), p.sta(SEED + 1)
    assert p.here() == skip
    for register, mask in [
        (0x2101, 0xFF), (0x2105, 0xFF), (0x2106, 0xFF), (0x2107, 0x7F), (0x2108, 0x7F),
        (0x210B, 0x77), (0x210D, 0xFF), (0x210E, 0xFF), (0x210F, 0xFF), (0x2110, 0xFF),
        (0x2116, 0xFF), (0x2117, 0x7F), (0x211A, 0xFF), (0x211B, 0xFF), (0x211C, 0xFF),
        (0x211D, 0xFF), (0x211E, 0xFF), (0x211F, 0xFF), (0x2120, 0xFF), (0x2121, 0xFF),
        (0x2123, 0xFF), (0x2125, 0xFF), (0x2126, 0xFF), (0x2127, 0xFF), (0x212D, 0x1F),
        (0x212E, 0x1F), (0x2130, 0xF3), (0x2131, 0xFF), (0x2132, 0xFF),
        (0x2133, 0x4A),  # no interlace: a load doesn't bring back the other field's lines
    ]:  # fmt: skip
        for at in (register & 1, ~register & 1):
            p.lda_at(SEED + at), p.and_(mask), p.sta(register)
    p.set(0x212C, 0x1F)
    for _ in range(8):
        p.lda_at(SEED), p.sta(0x2118), p.sta(0x2122), p.sta(0x2140)
        p.lda_at(SEED + 1), p.sta(0x2119), p.sta(0x2122)
    p.sta(TABLE + 1), p.eor(0x55), p.sta(TABLE + 3), p.lda_at(SEED), p.sta(TABLE + 5)
    p.sta(INDEX), p.ldx_at(INDEX), p.lda_at(SEED + 1), p.sta_x(OAM)
    p.stz(0x2102), p.stz(0x2103)
    for register, value in [(0x4300, 0), (0x4301, 0x04), (0x4302, OAM & 0xFF), (0x4303, OAM >> 8),
                            (0x4304, 0), (0x4305, 0x20), (0x4306, 0x02), (0x420B, 1)]:  # fmt: skip
        p.set(register, value)
    p.set(0x2100, 0x0F)
    p.jmp(frame)
    image = bytearray(p.image())
    image[SOUND - ORIGIN : SOUND - ORIGIN + len(sound)] = sound
    return bytes(image)


RETRO_MEMORY_SYSTEM_RAM = 2


@dataclass(frozen=True)
class Run:
    """What `run` saw."""

    hashes: list[str]
    """Each frame's picture, RAM, VRAM, CGRAM, OAM and registers."""
    flags: list[int]
    """What each frame added to `TOTAL`: the sprite overflow flags of the frame before."""
    states: dict[int, bytes]
    """The savestates taken before the frames asked for."""
    end: bytes
    """The savestate after the last frame."""


def run(
    library: Path, image: Path, first: int, last: int, state: bytes | None, save_at: list[int]
) -> Run:
    """Runs ``image``'s frames ``first`` to ``last`` - 1, from ``state`` (None: power-on), with
    random buttons, the same for a frame whatever ``first`` is."""
    core = _native.Core(library, image, library.parent, {}, 0, 224, 256, None, 0, "area",
                        False, False)  # fmt: skip

    buttons = np.random.default_rng(0).integers(0, 1 << 12, last // 4 + 1)

    def memory(id: int) -> bytes:
        data = core.memory(id)
        assert data
        return data

    try:
        if state is not None:
            core.unserialize(state)
        hashes, flags, states = [], [], {}
        for frame in range(first, last):
            if frame in save_at:
                states[frame] = core.serialize()
            before = memory(RETRO_MEMORY_SYSTEM_RAM)[TOTAL]
            core.run_inputs([(int(buttons[frame // 4]), 1)])
            flags.append(memory(RETRO_MEMORY_SYSTEM_RAM)[TOTAL] - before & 0xC0)
            digest = hashlib.sha256(core.native_frame().tobytes())
            for id in (RETRO_MEMORY_SYSTEM_RAM, _native.MEMORY_VIDEO_RAM,
                       _native.MEMORY_SNES_CGRAM, _native.MEMORY_SNES_OAM,
                       _native.MEMORY_SNES_REGISTERS):  # fmt: skip
                digest.update(memory(id))
            hashes.append(digest.hexdigest())
        return Run(hashes, flags, states, core.serialize())
    finally:
        core.close()
