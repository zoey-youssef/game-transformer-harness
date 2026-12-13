"""The line logs of the real Genesis and PC Engine cores (docs/dump.md, "Mid-frame changes"): a
write partway down a frame is logged on the line where it happens, and the lines' registers and
writes give the picture's colours. The images are made here, small programs of this repository's
own (MIT, like the rest of the repo), so the tests need no ROM, download nothing and commit
nothing (docs/roms.md, "Rules"). They need the pinned cores in data/cores/ and skip without
them; CI fetches no cores."""

import struct
from pathlib import Path

import numpy as np
import pytest

from gtharness import _native, dump
from gtharness.dump import genesis

FRAME = 10


def rows_of(data: bytes, fields: int) -> np.ndarray:
    return np.frombuffer(data, dtype="<u2").reshape(-1, fields)


def picture_of(library: Path, image: Path) -> np.ndarray:
    """The same frame straight from the core, with its own options."""
    core = _native.Core(library, image, library.parent, {}, 0, 224, 256, None, 0, "area",
                        False, False)  # fmt: skip
    try:
        core.run_inputs([(0, FRAME)])
        return core.native_frame()
    finally:
        core.close()


def edges(column: np.ndarray) -> list[int]:
    """The rows whose colour isn't the row above's."""
    return (np.flatnonzero((column[1:] != column[:-1]).any(axis=1)) + 1).tolist()


# ---- Genesis ----------------------------------------------------------------------------------

RED, GREEN, BLUE = 0x00E, 0x0E0, 0xE00
HSCROLL_TABLE = 0xFC00


def control(code: int, address: int) -> bytes:
    """move.l #command,(a1): the VDP's next data write goes to ``address`` of the memory that
    ``code``'s 32-bit base selects."""
    command = code | (address & 0x3FFF) << 16 | address >> 14
    return struct.pack(">HI", 0x22BC, command)


VRAM, CRAM, VSRAM = 0x40000000, 0xC0000000, 0x40000010


def data(value: int) -> bytes:
    return struct.pack(">HH", 0x30BC, value)  # move.w #value,(a0)


def register(number: int, value: int) -> bytes:
    return struct.pack(">HH", 0x32BC, 0x8000 | number << 8 | value)  # move.w #..,(a1)


def wait_line(line: int) -> bytes:
    """Poll the V counter until ``line``, then wait past the point (a quarter of the way along)
    up to which the core redraws the line for a write."""
    return (
        bytes.fromhex("10280008")  # move.b 8(a0),d0
        + struct.pack(">HH", 0x0C00, line)  # cmpi.b #line,d0
        + bytes.fromhex("66f6")  # bne.s the move
        + bytes.fromhex("720f51c9fffe")  # moveq #15,d1 / dbra d1,self
    )


DISPLAY_ON, DISPLAY_OFF = register(1, 0x44), register(1, 0x04)
VBLANK = bytes.fromhex("3011 08000003 67f8")  # move.w (a1),d0 / btst #3,d0 / beq.s: until it starts
VBLANK_OVER = bytes.fromhex("3011 08000003 66f8")  # until the flag clears, a line before line 0


def genesis_image(frame: bytes, setup: bytes = b"", kind: bytes = b"GM") -> bytes:
    """An image that blanks the screen, runs ``setup`` and then ``frame`` over and over. ``kind``
    is the header's software type: the core runs a "BR" image as a Mega-CD's boot ROM."""
    start = bytes.fromhex("46fc2700 41f900c00000 43f900c00004")  # a0: data port, a1: control
    for number, value in [(0, 0x04), (1, 0x44), (2, 0x30), (3, 0), (4, 0x07), (5, 0x78), (6, 0),
                          (7, 0), (8, 0), (9, 0), (10, 0xFF), (11, 0), (12, 0x81), (13, 0x3F),
                          (14, 0), (15, 2), (16, 1), (17, 0), (18, 0)]:  # fmt: skip
        start += register(number, value)
    code = start + control(CRAM, 2) + data(GREEN) + setup + frame
    code += struct.pack(">Hh", 0x6000, -(len(frame) + 2))  # bra.w the frame
    vectors = struct.pack(">II", 0x00FFFE00, 0x200) + struct.pack(">I", 0x200) * 62
    rom = bytearray(0x20000)
    rom[:0x100] = vectors
    rom[0x100:0x110] = b"SEGA MEGA DRIVE "
    rom[0x180:0x182] = kind
    rom[0x1A0:0x1A8] = struct.pack(">II", 0, len(rom) - 1)
    rom[0x1F0:0x1F3] = b"JUE"
    rom[0x200 : 0x200 + len(code)] = code
    return bytes(rom)


def genesis_dump(library: Path, image: bytes, tmp_path: Path) -> tuple[dump.Dump, np.ndarray]:
    """The dump of ``image``'s frame, and the same frame's picture."""
    path = tmp_path / "image.md"
    path.write_bytes(image)
    written = dump.dump_rom(path, "genesis_plus_gx", FRAME, tmp_path / "dump",
                            library.parent.parent, core_options={}, core_path=library)  # fmt: skip
    return written, picture_of(library, path)


SPLIT = (
    VBLANK + control(CRAM, 0) + data(RED) + register(7, 0)
    + control(VRAM, HSCROLL_TABLE) + data(0) + control(VSRAM, 0) + data(0) + VBLANK_OVER
    + wait_line(60) + control(CRAM, 0) + data(BLUE)
    + wait_line(100) + register(7, 1)
    + control(VRAM, HSCROLL_TABLE) + data(5) + control(VSRAM, 0) + data(9)
)  # fmt: skip
"""A blank screen whose backdrop is red; blue from a CRAM write on line 60; and green from line
100, which picks another backdrop colour and scrolls plane A both ways."""


@pytest.mark.parametrize(
    ("kind", "console", "warnings"),
    [
        (b"GM", "Genesis", []),
        # The Mega-CD's frame loop is another one, with the same VDP: no BIOS or disc needed.
        (b"BR", "Sega CD", ["Mega-CD word RAM and ASIC state aren't dumped yet (CD2)"]),
    ],
)
def test_genesis_writes_show_on_their_lines(
    kind: bytes, console: str, warnings: list[str], core, tmp_path: Path
):
    written, picture = genesis_dump(core("truxton-md"), genesis_image(SPLIT, kind=kind), tmp_path)
    assert (written.info["console"], written.info["perLine"]) == (console, "yes")
    assert written.warnings == warnings
    files = written.files

    writes = {name: rows_of(files[f"{name}-writes.bin"], 4) for name in
              ("palette", "vram", "vsram")}  # fmt: skip
    assert writes["palette"][:, [0, 2, 3]].tolist() == [[60, 0, BLUE]]
    assert writes["vram"][:, [0, 2, 3]].tolist() == [[100, HSCROLL_TABLE // 2, 5]]
    assert writes["vsram"][:, [0, 2, 3]].tolist() == [[100, 0, 9]]

    # Each line was drawn before its writes, which came partway along it.
    lines = rows_of(files["line-registers.bin"], genesis.LINE_FIELDS)
    drawn = rows_of(files["line-writes.bin"], 4)
    assert len(lines) == len(drawn) == 224
    below = np.arange(224) > 100
    assert np.array_equal(drawn[:, 0], np.arange(224) > 60)
    assert np.array_equal(drawn[:, 1], below) and np.array_equal(drawn[:, 2], below)
    assert np.array_equal(lines[:, 7], below)  # the backdrop's register
    assert np.array_equal(lines[:, 24], below * 5)  # HSCROLL_A
    assert np.array_equal(lines[:, 26], below * 9)  # VSCROLL_A
    assert (lines[:, 12] == 0x81).all()

    # The picture says the same.
    assert picture.shape == (224, 320, 3)
    assert (picture == picture[:, :1]).all(), "each line is one colour"
    assert edges(picture[:, 0]) == [61, 101]
    assert [int(picture[row, 0].argmax()) for row in (0, 61, 101)] == [0, 2, 1]


SPRITE_TABLE = 0xF000


def sprite(y: int, x: int) -> bytes:
    """A green 8x8 sprite, the only one, at screen position (x, y)."""
    tile = control(VRAM, 0x20) + data(0x1111) * 16
    table = control(VRAM, SPRITE_TABLE) + data(128 + y) + data(0) + data(1) + data(128 + x)
    return tile + table


def move_sprite(y: int) -> bytes:
    return control(VRAM, SPRITE_TABLE) + data(128 + y)


def green_rows(picture: np.ndarray, x: int) -> list[int]:
    return np.flatnonzero(picture[:, x, 1] > 128).tolist()


def test_genesis_line_0_has_the_sprites_it_was_drawn_with(core, tmp_path: Path):
    """The VDP reads line 0's sprites a line before it. A game that waits for the vertical blank
    flag to clear writes the table after that: line 0 still shows the old one."""
    frame = VBLANK + move_sprite(-64) + VBLANK_OVER + move_sprite(0)
    image = genesis_image(frame, sprite(-64, 8))
    written, picture = genesis_dump(core("truxton-md"), image, tmp_path)
    assert (written.warnings, written.info["perLine"]) == ([], "yes")
    assert green_rows(picture, 10) == list(range(1, 8))
    table = np.frombuffer(written.files["vram.bin"], dtype=">u2")[SPRITE_TABLE // 2]
    assert table == 128 - 64, "the memory as line 0's sprites were read"
    writes = rows_of(written.files["vram-writes.bin"], 4)
    assert writes[:, [0, 2, 3]].tolist() == [[261, SPRITE_TABLE // 2, 128]]
    drawn = rows_of(written.files["line-writes.bin"], 4)
    assert drawn[:2].tolist() == [[0, 1, 0, 0], [0, 1, 0, 1]]


def test_genesis_other_writes_before_line_0_are_in_the_memory_files(core, tmp_path: Path):
    frame = VBLANK + control(VRAM, HSCROLL_TABLE) + data(0) + control(CRAM, 0) + data(RED)
    frame += VBLANK_OVER + control(VRAM, HSCROLL_TABLE) + data(5) + control(CRAM, 0) + data(BLUE)
    written, picture = genesis_dump(
        core("truxton-md"), genesis_image(frame, sprite(0, 8)), tmp_path
    )
    assert (written.warnings, written.info["perLine"]) == ([], "yes")
    counts = [written.info[f"{name}Writes"] for name in ("palette", "vram", "vsram")]
    assert counts == ["0", "0", "0"]
    assert np.frombuffer(written.files["vram.bin"], dtype=">u2")[HSCROLL_TABLE // 2] == 5
    assert np.frombuffer(written.files["cram.bin"], dtype=">u2")[0] == BLUE
    assert green_rows(picture, 10) == list(range(8))


def test_genesis_flags_the_old_sprites_of_a_display_turned_back_on(core, tmp_path: Path):
    """No sprite list is built while the display is off, so the line that turns it on shows the
    sprites of an earlier one (here line 40's), which no count of writes explains."""
    frame = VBLANK + VBLANK_OVER + wait_line(40) + DISPLAY_OFF + wait_line(100) + DISPLAY_ON
    image = genesis_image(frame, sprite(38, 300))
    written, picture = genesis_dump(core("truxton-md"), image, tmp_path)
    assert green_rows(picture, 302) == [38, 39, 100]
    assert written.info["perLine"] == "yes"
    assert written.warnings == [
        "2 lines changed registers partway along the line",
        "1 lines drew sprites the line log doesn't explain",
    ]


def sprite_row(hidden: int, shown: int) -> bytes:
    """``hidden`` sprites above the screen, then ``shown`` side by side on rows 96 to 103, all
    green and 32 pixels wide, linked in that order."""
    code = control(VRAM, 0x20) + data(0x1111) * 64 + control(VRAM, SPRITE_TABLE)
    for i in range(hidden + shown):
        link = i + 1 if i + 1 < hidden + shown else 0
        y, x = (0, 0) if i < hidden else (128 + 96, 128 + 32 * (i - hidden))
        code += data(y) + data(0x0C00 | link) + data(1) + data(x)
    return code


@pytest.mark.parametrize(
    ("hidden", "shown", "pixels"),
    [
        (0, 8, [256, 256, 128, 256]),  # line 100 draws at most 128 pixels of sprites
        (38, 4, [128, 128, 128, 0]),  # line 101's list is read from the first 32 only
    ],
)
def test_genesis_flags_the_sprites_cut_by_a_blink_in_hblank(
    hidden: int, shown: int, pixels: list[int], core, tmp_path: Path
):
    """The core cuts the sprites of two lines when the display goes off and back on late in a
    line's horizontal blank, and no register of those lines shows it."""
    wait = bytes.fromhex("10280008 0c000064 66f6 7203 51c9fffe")  # line 100, then a short delay
    frame = VBLANK + VBLANK_OVER + wait + DISPLAY_OFF + DISPLAY_ON
    image = genesis_image(frame, sprite_row(hidden, shown))
    written, picture = genesis_dump(core("truxton-md"), image, tmp_path)
    assert (picture[98:102, :, 1] > 128).sum(axis=1).tolist() == pixels
    lines = rows_of(written.files["line-registers.bin"], genesis.LINE_FIELDS)
    assert (lines[98:103, 1] == 0x44).all()
    assert written.info["perLine"] == "yes"
    assert written.warnings == ["2 lines drew sprites the line log doesn't explain"]


def test_a_genesis_frame_in_a_master_system_mode_has_its_end_values(core, tmp_path: Path):
    """As while a game boots, before it picks the Genesis's mode 5."""
    setup = register(7, 0x12) + register(1, 0x00)
    written, _ = genesis_dump(core("truxton-md"), genesis_image(VBLANK, setup), tmp_path)
    assert (written.info["perLine"], "line-registers.bin" in written.files) == ("no", False)
    registers = written.files["registers.bin"]
    assert (registers[0], registers[1], registers[2], registers[7]) == (0x04, 0x00, 0x30, 0x12)


# ---- PC Engine --------------------------------------------------------------------------------

PCE_RED, PCE_GREEN, PCE_BLUE = 7 << 3, 7 << 6, 7
MARK = 0x7000
"""A VRAM word nothing shows."""


def vdc(register: int, value: int) -> bytes:
    return bytes([0x03, register, 0x13, value & 0xFF, 0x23, value >> 8])  # st0, st1, st2


def backdrop(colour: int) -> bytes:
    """Colour 0 of the palette: lda #value / sta $0402 to $0405. The two data writes are
    a colour's low byte, then its high bit, so a change of both is logged as two writes."""
    return b"".join(
        bytes([0xA9, value, 0x8D, port, 0x04])
        for port, value in [(2, 0), (3, 0), (4, colour & 0xFF), (5, colour >> 8)]
    )


def wait_status(bit: int) -> bytes:
    return bytes([0xAD, 0x00, 0x00, 0x29, bit, 0xF0, 0xF9])  # lda $0000 / and #bit / beq the lda


def pce_image() -> bytes:
    """A blank background whose colour is red; blue from the raster counter's line 60; and green
    from line 100, which also scrolls it and writes VRAM."""
    code = bytes.fromhex("78 d4 d8 a9ff 5301 a9f8 5302 a2ff 9a")  # I/O at $0000, RAM at $2000
    for register, value in [(0x07, 0), (0x08, 0), (0x09, 0), (0x0A, 0x0202), (0x0B, 0x031F),
                            (0x0C, 0x0F02), (0x0D, 0xEF), (0x0E, 3), (0x0F, 0)]:  # fmt: skip
        code += vdc(register, value)
    code += bytes([0x9C, 0x00, 0x04])  # stz $0400: the 5 MHz dot clock
    code += vdc(0x05, 0x8C)  # background, vertical blank and raster flags on
    frame = 0xE000 + len(code)
    code += wait_status(0x20) + backdrop(PCE_RED)
    code += vdc(0x07, 0) + vdc(0x00, MARK) + vdc(0x02, 0x1234) + vdc(0x06, 64 + 60)
    code += wait_status(0x04) + backdrop(PCE_BLUE) + vdc(0x06, 64 + 100)
    code += wait_status(0x04) + backdrop(PCE_GREEN)
    code += vdc(0x07, 8) + vdc(0x00, MARK) + vdc(0x02, 0x5678)
    code += bytes([0x4C, frame & 0xFF, frame >> 8])  # jmp frame
    rom = bytearray(0x2000)
    rom[: len(code)] = code
    for vector in range(0x1FF6, 0x2000, 2):
        struct.pack_into("<H", rom, vector, 0xE000)
    return bytes(rom) * 4


def test_pce_writes_show_on_their_lines(core, tmp_path: Path):
    library = core("gunhed")
    image = tmp_path / "split.pce"
    image.write_bytes(pce_image())
    out = tmp_path / "dump"
    written = dump.dump_rom(image, "mednafen_pce_fast", FRAME, out, library.parent.parent,
                            core_options={}, core_path=library)  # fmt: skip
    assert (written.warnings, written.info["perLine"]) == ([], "yes")
    first = int(written.info["firstLine"])
    rows = rows_of(written.files["registers.bin"], 16)
    drawn = rows_of(written.files["line-writes.bin"], 4)
    palette = rows_of(written.files["palette-writes.bin"], 4)
    vram = rows_of(written.files["vram-writes.bin"], 4)
    # Displayed line 0 is VDC line 17. The raster flag rises as its line starts, so the colour
    # and the scroll reach the line itself; the VRAM write comes after the line was drawn.
    top = 17 - first
    blue, green = 17 + 60, 17 + 100
    assert palette[:, [0, 2, 3]].tolist() == [
        [blue, 0, PCE_BLUE], [green, 0, PCE_GREEN & 0xFF], [green, 0, PCE_GREEN],
    ]  # fmt: skip
    assert vram[:, [0, 2, 3]].tolist() == [[green, MARK, 0x5678]]
    row = np.arange(len(rows))
    assert np.array_equal(drawn[:, 0], (row >= top + 60) * 1 + (row >= top + 100) * 2)
    assert np.array_equal(drawn[:, 1], row > top + 100)
    assert np.array_equal(rows[:, 2], (row >= top + 100) * 8)  # BXR
    assert np.array_equal(rows[:, 10], rows[:, 2])  # SCROLL_X
    on = rows[top : top + 224]
    assert (on[:, 12] & 8).all() and np.array_equal(on[:, 13], np.arange(224))

    # The picture, whose row 0 is displayed line 0 with the core's own options, says the same.
    picture = picture_of(library, image)
    assert picture.shape[1] == 256
    assert (picture == picture[:, :1]).all(), "each line is one colour"
    assert edges(picture[:, 0]) == [60, 100]
    assert [int(picture[at, 0].argmax()) for at in (0, 60, 100)] == [0, 2, 1]
