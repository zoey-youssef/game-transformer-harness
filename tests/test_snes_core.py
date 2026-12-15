"""The Super Nintendo core, our Snes9x fork (docs/cores.md, docs/dump.md "Super Nintendo"), on
programs made here (snes_images.py) and ppu's free test ROM: a dump says what each line was drawn
with, and savestates and recordings repeat a run exactly.

They run the core in GTH_CORES_DIR, a directory of fresh builds, where one that is missing fails,
as CI does; else the pinned one in data/cores/, and skip without it. ppu's ROM needs its checkout
in GTH_PPU_DIR and cc65."""

import hashlib
import os
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

import snes_images
from gtharness import _native, bench, dump
from gtharness._isolated import run as run_isolated
from gtharness.errors import ConfigError
from real_cores import find_core, missing

CORE = "snes9x"


@pytest.fixture
def library() -> Path:
    return find_core(CORE)


def write_image(directory: Path, name: str, image: bytes) -> Path:
    path = directory / f"{name}.sfc"
    path.write_bytes(image)
    return path


def dump_of(
    library: Path, image: Path, frame: int, out: Path, options: dict[str, str] | None = None
) -> dump.Dump:
    (out.parent / "system").mkdir(exist_ok=True)
    return dump.dump_rom(image, CORE, frame, out, out.parent, core_options=options or {},
                         core_path=library)  # fmt: skip


def words(data: bytes, fields: int) -> np.ndarray:
    return np.frombuffer(data, dtype="<u2").reshape(-1, fields)


# ---- What a line was drawn with ----------------------------------------------------------------

INIDISP, TM = 0, 37
BG1_MAP = 0x1000


def test_every_line_is_drawn_from_its_row_and_writes(library: Path, tmp_path: Path):
    """`split_image`'s changes are logged where they happen, and each line of the screenshot has
    the colours that its register row and the memories, with its writes applied, give it."""
    image = write_image(tmp_path, "split", snes_images.split_image())
    written = dump_of(library, image, 30, tmp_path / "dump")
    files, info = written.files, written.info
    assert (written.warnings, info["console"], info["perLine"]) == ([], "SNES", "yes")
    assert (info["rows"], info["rowBytes"], info["height"]) == ("224", "90", "224")
    rows = words(files["registers.bin"], 45)
    drawn = words(files["line-writes.bin"], 4)
    writes = {name: words(files[f"{name}-writes.bin"], 4) for name in ("cgram", "vram", "oam")}

    # Row i is scanline i + 1. A line is drawn with what is written before its dot 128.
    row = np.arange(224)
    expected = np.select([row < 100, row < 120, row < 130], [0x0F, 0x08, 0x80], 0x0F)
    assert np.array_equal(rows[:, INIDISP], expected)
    assert (rows[:, TM] == 0x11).all()
    blue = writes["cgram"]
    assert blue[:, [0, 2, 3]].tolist() == [[60, 1, snes_images.BLUE]]
    assert 10 < blue[0, 1] < 128
    assert np.array_equal(drawn[:, 0], row >= 59)
    assert set(writes["vram"][:, 0]) <= {120, 121}
    assert writes["vram"][:, 2:].tolist() == [
        [line, value] for line in range(8) for value in (0x0000, 0xFF00)
    ]
    assert writes["oam"][:, 2:].tolist() == [[0, 149 << 8 | 200]]
    assert np.array_equal(drawn[row >= 130][:, [1, 3]], [[16, 1]] * 94)
    assert (drawn[row < 120][:, [1, 2, 3]] == 0).all()

    library_core = _native.Core(library, image, library.parent, {}, 0, 224, 256, None, 0, "area",
                                False, False)  # fmt: skip
    try:
        library_core.run_inputs([(0, 30)])
        picture = library_core.native_frame()
    finally:
        library_core.close()
    vram, cgram, oam = (np.frombuffer(files[f"{n}.bin"], dtype="<u2").copy()
                        for n in ("vram", "cgram", "oam"))  # fmt: skip
    applied = [0, 0, 0]
    for line in range(224):
        for i, (memory, name) in enumerate([(cgram, "cgram"), (vram, "vram"), (oam, "oam")]):
            count = int(drawn[line, (0, 1, 3)[i]])
            for _, _, index, value in writes[name][applied[i] : count]:
                memory[index] = value
            applied[i] = count
        # One solid tile fills the background, and sprite 0 is the same tile in palette 8.
        pixel = (int(vram[0]) & 1) | (int(vram[0]) >> 8 & 1) << 1
        assert (vram[:8] == vram[0]).all() and not vram[BG1_MAP : BG1_MAP + 0x400].any()
        x, y = int(oam[0]) & 0xFF, int(oam[0]) >> 8
        bgr = np.full(256, cgram[pixel])
        if y <= line < y + 8:
            bgr[x : x + 8] = cgram[128 + pixel]
        brightness = 0 if rows[line, INIDISP] & 0x80 else int(rows[line, INIDISP]) & 15
        for channel in range(3):
            level = (bgr >> 5 * channel & 31) * brightness / 15
            error = np.abs(picture[line, :, channel] - level * 255 / 31)
            assert error.max() < 12, (line, channel)  # the core rounds to 5 or 6 bits


def test_a_frame_in_forced_blank_has_its_end_values(library: Path, tmp_path: Path):
    image = write_image(tmp_path, "split", snes_images.split_image())
    written = dump_of(library, image, 1, tmp_path / "dump")
    assert (written.warnings, written.info["perLine"]) == ([], "no")
    assert (words(written.files["registers.bin"], 45)[:, INIDISP] == 0x80).all()
    assert "line-writes.bin" not in written.files


def test_the_overscan_option_cant_crop_the_lines(library: Path, tmp_path: Path):
    image = write_image(tmp_path, "split", snes_images.split_image())
    with pytest.raises(ConfigError, match="snes9x_overscan = auto"):
        dump_of(library, image, 3, tmp_path / "dump", {"snes9x_overscan": "enabled"})


OAMADD, BG1SC, SETINI = 2, 5, 44


def dumped(library: Path, tmp_path: Path, image: bytes) -> tuple[dump.Dump, np.ndarray, np.ndarray]:
    """Frame 30's dump, register rows and picture."""
    path = write_image(tmp_path, "writes", image)
    written = dump_of(library, path, 30, tmp_path / "dump")
    assert written.info["perLine"] == "yes"
    core = _native.Core(library, path, library.parent, {"snes9x_overscan": "auto"}, 0, 224, 256,
                        None, 0, "area", False, False)  # fmt: skip
    try:
        core.run_inputs([(0, 30)])
        picture = core.native_frame().copy()
    finally:
        core.close()
    return written, words(written.files["registers.bin"], 45), picture


@pytest.mark.parametrize("flush", [False, True])
@pytest.mark.parametrize(
    ("register", "field", "value", "new"),
    [
        (0x2102, OAMADD, 0x20, 0x20),
        (0x2103, OAMADD, 0x80, 0x8000),
        (0x2133, SETINI, 0x40, 0x40),
        (0x2133, SETINI, 0x04, 0x04),
        (0x2107, BG1SC, 0x10, 0x10),
    ],
    ids=["OAMADDL", "OAMADDH", "SETINI-EXTBG", "SETINI-overscan", "BG1SC"],
)
def test_where_a_mid_frame_write_shows_in_the_rows(
    library: Path, tmp_path: Path, register, field, value, new, flush
):
    """A write late on scanline 100 is in the rows from 100 on. But the core doesn't draw the
    lines it has queued before OAMADD or these bits of SETINI change, so they are in every row
    back to the last write that did draw them: here INIDISP's on scanline 70, or none."""
    writes = [(100, 200, register, value)]
    if flush:
        writes.insert(0, (70, 200, 0x2100, 0x08))
    image = snes_images.writes_image({register: 0}, writes)
    _, rows, _ = dumped(library, tmp_path, image)
    changes = 100 if field == BG1SC else 70 if flush else 0
    assert np.array_equal(rows[:, field], np.where(np.arange(len(rows)) < changes, 0, new))


@pytest.mark.parametrize("flush", [False, True])
def test_a_mid_frame_sprite_order_shows_where_its_rows_say(
    library: Path, tmp_path: Path, flush: bool
):
    """Turning priority rotation on at scanline 100 changes which sprite is in front on the lines
    above it too, as far up as the rows have it."""
    writes = [(100, 200, 0x2103, 0x80)]
    if flush:
        writes.insert(0, (70, 200, 0x2100, 0x0E))
    image = snes_images.writes_image({0x2102: 2, 0x2103: 0}, writes)  # sprite 1 first
    written, rows, picture = dumped(library, tmp_path, image)
    assert written.warnings == []
    for row in (44, 84):  # sprites 0 and 1, then 2 and 3, with 1 first either way
        red, green, _ = picture[row, 103] > 128
        assert green
        rotated = rows[row, OAMADD] == 0x8002
        assert rotated == (row > 70 or not flush)
        if row == 44:
            assert red == (not rotated)  # white is sprite 0, green sprite 1


@pytest.mark.parametrize(
    ("title", "dot"), [("GTH TEST IMAGE", 128), ("DERBY STALLION 98", 32), ("SUPER SWIV", 8)]
)
def test_the_dot_a_line_is_drawn_at(library: Path, tmp_path: Path, title: str, dot: int):
    """The core draws a few games' lines earlier in the line, by their titles."""
    late = []
    for at in (330, 10, 70, 200):  # the writes land about 20 dots later
        line = 59 if at == 330 else 60
        image = snes_images.writes_image(
            {0x2121: 0}, [(20, 200, 0x2122, 0xE0), (line, at, 0x2122, 0x03)], title
        )
        written, _, _ = dumped(library, tmp_path, image)
        ((where, wrote, _, _),) = words(written.files["cgram-writes.bin"], 4)
        first = int(np.argmax(words(written.files["line-writes.bin"], 4)[:, 0]))
        late.append((int(wrote), first - (int(where) - 1)))
    assert late == [(wrote, int(wrote >= dot)) for wrote, _ in late]
    assert 8 <= late[0][0] < 32 <= late[1][0] < late[2][0] < 128 <= late[3][0]


def test_a_239_line_dump_has_a_row_per_line(library: Path, tmp_path: Path):
    image = snes_images.writes_image({0x2133: 4}, [(230, 200, 0x2100, 0x08)])
    written, rows, picture = dumped(library, tmp_path, image)
    assert (written.info["height"], written.info["rows"], len(rows)) == ("239", "239", 239)
    assert written.warnings == []
    bright = np.arange(239) < 230
    assert np.array_equal(rows[:, INIDISP], np.where(bright, 0x0F, 0x08))
    assert np.array_equal(picture[:, 0].max(axis=1) > 200, bright)


@pytest.mark.parametrize(("setini", "lines"), [(1, 224), (5, 239)])
def test_an_interlaced_dump_has_a_row_per_line_of_its_field(
    library: Path, tmp_path: Path, setini: int, lines: int
):
    """Line i of the frame is the screenshot's row 2i + `field`; the rows between are the frame
    before, whose backdrop is the other colour."""
    image = snes_images.writes_image({0x2105: 5, 0x2133: setini}, [(100, 200, 0x2100, 0x08)])
    fields = []
    for extra in (0, 1):
        path = write_image(tmp_path, "interlaced", image)
        written = dump_of(library, path, 30 + extra, tmp_path / f"dump{extra}")
        rows = words(written.files["registers.bin"], 45)
        info = written.info
        assert (info["height"], info["width"], info["rows"]) == (str(2 * lines), "512", str(lines))
        assert len(written.warnings) == 1 and "interlaced" in written.warnings[0]
        bright = np.arange(lines) < 100
        assert np.array_equal(rows[:, INIDISP], np.where(bright, 0x0F, 0x08))
        core = _native.Core(library, path, library.parent, {"snes9x_overscan": "auto"}, 0, 224,
                            256, None, 0, "area", False, False)  # fmt: skip
        try:
            core.run_inputs([(0, 30 + extra)])
            picture = core.native_frame().copy()
        finally:
            core.close()
        field = int(info["field"])
        backdrop = int(np.frombuffer(written.files["cgram.bin"], dtype="<u2")[0])
        channel = {snes_images.RED: 0, snes_images.BLUE: 2}[backdrop]
        this, other = picture[field::2, 0], picture[1 - field :: 2, 0]
        assert np.array_equal(this[:, channel] > 200, bright)
        assert (this[:, channel] > 100).all() and not this[:, 2 - channel].any()
        assert (other[:, 2 - channel] > 100).all() and not other[:, channel].any()
        fields.append(field)
    assert sorted(fields) == [0, 1]


TEST_ROM_DIFFERENCES = [
    "snes: row 111 TM: got 1, expected 17",
    "snes: row 111 COLDATA: got 31, expected 0",
]
"""What ppu's check.py finds in this core's dump of its ROM. The ROM's V-IRQ handler writes TM and
the fixed colour on line 112, before dot 128. Mesen draws a line as the dots pass, so its dump
gives those writes to the next line; Snes9x draws the whole of line 112 at dot 128, with them
(docs/dump.md, "Super Nintendo")."""


def test_ppus_test_rom_passes_its_checks(library: Path, tmp_path: Path):
    ppu = os.environ.get("GTH_PPU_DIR")
    if not ppu:
        missing("no ppu checkout (set GTH_PPU_DIR, docs/dump.md)")
    if not shutil.which("ca65") or not shutil.which("ld65"):
        missing("no ca65/ld65 (cc65) to assemble snes-test.s")
    test = Path(ppu) / "tools" / "dump" / "test"
    image = tmp_path / "snes-test.sfc"
    subprocess.run(["ca65", "-o", tmp_path / "snes.o", test / "snes-test.s"], check=True)
    subprocess.run(["ld65", "-C", test / "snes-test.cfg", "-o", image, tmp_path / "snes.o"],
                   check=True)  # fmt: skip
    for frame in (10, 11, 60):
        out = tmp_path / f"dump{frame}"
        assert dump_of(library, image, frame, out).info["perLine"] == "yes"
        check = subprocess.run([sys.executable, "-I", test / "check.py", "snes", out],
                               capture_output=True, text=True)  # fmt: skip
        assert check.stderr.splitlines() == TEST_ROM_DIFFERENCES, frame


# ---- Mode 7 -----------------------------------------------------------------------------------


@pytest.mark.parametrize("mosaic", [1, 4, 5], ids=["no-mosaic", "mosaic-4", "mosaic-5"])
@pytest.mark.parametrize("window", [None, "hides", "blackens"])
@pytest.mark.parametrize("flip", [False, True], ids=["plain", "flipped"])
def test_mode_7_mirrors_the_whole_line(
    library: Path, tmp_path: Path, flip: bool, window: str | None, mosaic: int
):
    """M7SEL's horizontal flip shows column 255 - x at x, and a mosaic block its first column's
    pixel, wherever a window splits the line. Upstream mirrors each run of columns within itself,
    and a line rounded up to whole blocks, so it fails where a flipped line has a window, or a
    mosaic whose size doesn't divide 256 (docs/cores.md, "Forks")."""
    image = write_image(tmp_path, "mode7", snes_images.mode7_image(flip, window, mosaic))
    core = _native.Core(library, image, library.parent, {}, 0, 224, 256, None, 0, "area",
                        False, False)  # fmt: skip
    try:
        core.run_inputs([(0, 40)])  # it draws by frame 20
        picture = core.native_frame() >> 3
    finally:
        core.close()
    x = np.arange(256)
    colour = x - x % mosaic
    if flip:
        colour = 255 - colour
    if window:
        left, right = snes_images.MODE7_WINDOW
        colour[left : right + 1] = 0
    expected = np.stack([colour & 31, colour >> 5, np.zeros(256, int)], axis=1)
    wrong = np.flatnonzero((picture != expected).any(axis=(0, 2)))
    assert wrong.size == 0, f"columns {wrong.tolist()}"


# ---- Memory ------------------------------------------------------------------------------------

GUARD_MALLOC = "/usr/lib/libgmalloc.dylib"
"""macOS's guard allocator: a page that can't be read beside every allocation."""

STAY_INSIDE = """
import sys
from pathlib import Path
import snes_images
library, image = map(Path, sys.argv[1:])
whole = snes_images.run(library, image, 0, 40, None, [30])
loaded = snes_images.run(library, image, 30, 40, whole.states[30], [])
assert loaded.hashes == whole.hashes[30:]
"""


@pytest.mark.skipif(sys.platform != "darwin", reason="needs macOS's guard allocator")
@pytest.mark.parametrize("before", [False, True], ids=["after", "before"])
def test_the_core_stays_inside_its_buffers(library: Path, tmp_path: Path, before: bool):
    """Loading, running and a savestate, with a read or write outside an allocation a crash. The
    image is 32 KiB, the smallest there is: upstream looks for a header 32 KiB past its end,
    which crashes on Windows every few loads (docs/cores.md, "Forks")."""
    image = write_image(tmp_path, "busy", snes_images.busy_image())
    environment = os.environ | {
        "DYLD_INSERT_LIBRARIES": GUARD_MALLOC,
        "PYTHONPATH": str(Path(__file__).parent),
    }
    if before:
        environment["MALLOC_PROTECT_BEFORE"] = "1"
    ran = subprocess.run([sys.executable, "-c", STAY_INSIDE, library, image], env=environment,
                         capture_output=True, text=True)  # fmt: skip
    assert "GuardMalloc" in ran.stderr, "the guard allocator ran"
    assert ran.returncode == 0, ran.stderr[-2000:]


# ---- Savestates and recordings -----------------------------------------------------------------

FRAMES = 2500
RUN_DIGEST = "de87347d4292238204246b90dabf329260bdeabd1dca3f622e4a1f7693fdbdbf"
"""The SHA-256 of every frame of `busy_image`'s run, the same on every platform."""


def test_a_savestate_continues_the_run_in_a_fresh_process(library: Path, tmp_path: Path):
    """`busy_image`'s RAM, picture and sound timing depend on every frame before, so a state that
    missed something would show, and so would anything the core keeps from before the load. Half
    the states are saved with the sprite overflow flags set. Upstream's core fails this and the
    next test (docs/cores.md, "Forks")."""
    image = write_image(tmp_path, "busy", snes_images.busy_image())

    def run(*args) -> snes_images.Run:
        return run_isolated(snes_images.run, library, image, *args, daemon=False)

    whole = run(0, FRAMES, None, [])
    assert len(set(whole.hashes)) > 0.9 * FRAMES
    digest = hashlib.sha256("".join(whole.hashes).encode()).hexdigest()
    flagged = [frame for frame in range(50, FRAMES) if whole.flags[frame]][::150]
    clear = [frame for frame in range(50, FRAMES) if not whole.flags[frame]][::1000]
    assert len(flagged) >= 2 and len(clear) >= 2
    saving = run(0, FRAMES, None, flagged + clear)
    assert (saving.hashes, saving.end) == (whole.hashes, whole.end), "saving changes nothing"
    for frame, state in saving.states.items():
        loaded = run(frame, FRAMES, state, [])
        assert loaded.hashes == whole.hashes[frame:], f"from the state before frame {frame}"
        assert loaded.end == whole.end, f"from the state before frame {frame}"
    assert digest == RUN_DIGEST


SET_UP = 20
"""The frame by which every image here has set the machine up and runs its loop."""


def test_the_sprite_overflow_flags_survive_a_load(library: Path, tmp_path: Path):
    """The flags a program reads in the vertical blank are those of the lines just drawn, whether
    the core drew them or a savestate from that moment did."""
    image = write_image(tmp_path, "overflow", snes_images.overflow_image())
    last = SET_UP + 4
    whole = run_isolated(snes_images.run, library, image, 0, last, None, [SET_UP], daemon=False)
    assert whole.flags[SET_UP:] == [0x40] * 4
    state = whole.states[SET_UP]
    loaded = run_isolated(snes_images.run, library, image, SET_UP, last, state, [], daemon=False)
    assert loaded.flags == [0x40] * 4


def version_12(state: bytes) -> tuple[bytes, int]:
    """``state`` as upstream's format 12 has it, and what that leaves out: the sprite overflow
    flags, the last byte of the PPU's block."""
    magic = b"#!s9xsnp:0013\n"
    assert state.startswith(magic)
    at = len(magic)
    while state[at : at + 4] != b"PPU:":  # blocks are a name, a size and that many bytes
        assert state[at + 3 : at + 4] == b":" == state[at + 10 : at + 11]
        at += 11 + int(state[at + 4 : at + 10])
    size = int(state[at + 4 : at + 10])
    last = at + 11 + size - 1
    block = b"PPU:%06d:" % (size - 1) + state[at + 11 : last]
    return b"#!s9xsnp:0012\n" + state[len(magic) : at] + block + state[last + 1 :], state[last]


def test_a_state_of_upstreams_format_loads(library: Path, tmp_path: Path):
    """A state from before the fork's format 13 continues its run, but for the flags it lacks."""
    image = write_image(tmp_path, "overflow", snes_images.overflow_image())
    flagged = run_isolated(snes_images.run, library, image, 0, SET_UP, None, [], daemon=False)
    assert version_12(flagged.end)[1] == 0x40, "the byte left out is the flags"

    image = write_image(tmp_path, "busy", snes_images.busy_image())
    last = 400
    whole = run_isolated(snes_images.run, library, image, 0, last, None, [], daemon=False)
    frame = next(f for f in range(100, last) if not whole.flags[f])
    state = run_isolated(snes_images.run, library, image, 0, frame, None, [], daemon=False).end
    old, flags = version_12(state)
    assert (flags, len(old)) == (0, len(state) - 1)
    loaded = run_isolated(snes_images.run, library, image, frame, last, old, [], daemon=False)
    assert (loaded.hashes, loaded.end) == (whole.hashes[frame:], whole.end)


def test_tile_3ff_is_drawn_with_the_tile_0_of_now(library: Path, tmp_path: Path):
    """In high resolution tile $3FF's other half is tile 0, which changes every frame."""
    image = write_image(tmp_path, "hires", snes_images.hires_image())
    core = _native.Core(library, image, library.parent, {}, 0, 224, 512, None, 0, "area",
                        False, False)  # fmt: skip
    try:
        core.run_inputs([(0, SET_UP)])
        seen = []
        for _ in range(4):
            core.run_inputs([(0, 1)])
            row = core.native_frame()[100]
            assert row.shape == (512, 3)
            assert (row[4:8] == [255, 0, 0]).all(), "tile $3FF"
            seen.append("green" if row[12:16, 1].all() else "blue" if row[12:16, 2].all() else "?")
        assert seen in (["green", "blue"] * 2, ["blue", "green"] * 2)
    finally:
        core.close()


def test_a_recording_replays_in_a_fresh_process(library: Path, tmp_path: Path):
    image = write_image(tmp_path, "busy", snes_images.busy_image())
    (tmp_path / "system").mkdir()
    toml = bench.target_config(CORE, bench.file_content_toml(image), settle_frames=0,
                               orientation=0, crop=None, core_options={})  # fmt: skip
    target = bench.Target("busy", CORE, library, image, tmp_path / "system", toml)
    result = bench.determinism(target, 2000, tmp_path / "recordings", seed=0)
    assert result["desync"] is None, result["desync"]
    assert result["replayed"] == result["frames"] >= 2000
