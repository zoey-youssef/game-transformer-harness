"""``gth dump`` (docs/dump.md) on the test core's fake Genesis, Sega CD and PCE video memory
(docs/libretro.md, "Test core"), and, where the user has them, on the real cores: a gunhed
recording, ppu's pce-test.s and a byte-for-byte comparison with ppu's gpgx-dump.sh. The ppu tests
need ppu's checkout in GTH_PPU_DIR and skip without it, as on CI. dump_digests.json pins the
dumps' bytes, so a refactor can't change a format unnoticed."""

import csv
import hashlib
import json
import os
import shutil
import struct
import subprocess
import tomllib
import zlib
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import numpy as np
import pytest

from gtharness import _native, cores, dump
from gtharness.cli import main
from gtharness.dump import genesis, line_log, pce, sega_cd, snes, table
from gtharness.env import GAMES_DIR
from gtharness.errors import ConfigError

FRAMES = 12
"""Frames recorded from the start state: enough for every phase of the fake registers (the
test core's sprites cycle every 8 frames, H32 every 3, the hscroll mode every 4)."""


def dump_config(**options: str) -> _native.GameConfig:
    """games/testcore/game.toml with ``options`` added to its core options."""
    text = (GAMES_DIR / "testcore" / "game.toml").read_text(encoding="utf-8")
    lines = "".join(f'{key} = "{value}"\n' for key, value in options.items())
    text = text.replace("[core_options]\n", "[core_options]\n" + lines, 1)
    return _native.GameConfig.parse(text, "testcore game.toml with dump options")


def content_of(data: Path) -> Path:
    """The content file testcore_data put in the ROM directory."""
    return data.parent / "roms" / "sub" / "renamed.gthc"


def record(testcore_path: Path, data: Path, out: Path, **options: str) -> Path:
    """A test core recording of `FRAMES` frames with no input, with ``options``."""
    config = dump_config(**options)
    core = _native.Core(
        testcore_path,
        content_of(data),
        data / "system",
        config.core_options,
        config.settle_frames,
        1,
        1,
        None,
        0,
        "area",
        False,
        False,
    )
    try:
        core.run_inputs([(0, 3)])
        core.start_recording(out, config, "testcore", None, "scripted", "test", "CC0-1.0", 4)
        core.run_inputs([(0, FRAMES)])
        path = core.finish_recording()
    finally:
        core.close()
    assert path is not None
    return path


@contextmanager
def replayer(
    path: Path, testcore_path: Path, data: Path, options: dict[str, str] | None = None
) -> Iterator[_native.Replayer]:
    replay = _native.Replayer(
        path, testcore_path, content_of(data), data / "system", 1, 1, None, 0, "area", options
    )
    try:
        yield replay
    finally:
        replay.close()


def decode_png(data: bytes) -> np.ndarray:
    """An 8-bit RGB PNG written with filter 0 on every row (as `dump.png` writes it)."""
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    at, idat, header = 8, b"", None
    while at < len(data):
        (length,) = struct.unpack_from(">I", data, at)
        kind, body = data[at + 4 : at + 8], data[at + 8 : at + 8 + length]
        (crc,) = struct.unpack_from(">I", data, at + 8 + length)
        assert crc == zlib.crc32(kind + body) & 0xFFFF_FFFF
        if kind == b"IHDR":
            header = struct.unpack(">IIBBBBB", body)
        elif kind == b"IDAT":
            idat += body
        at += 12 + length
    assert header is not None
    width, height, depth, colour, *_ = header
    assert (depth, colour) == (8, 2)
    raw = np.frombuffer(zlib.decompress(idat), dtype=np.uint8).reshape(height, width * 3 + 1)
    assert not raw[:, 0].any(), "filter 0 on every row"
    return raw[:, 1:].reshape(height, width, 3)


def info_of(out: Path) -> list[tuple[str, str]]:
    lines = (out / "info.txt").read_text(encoding="utf-8").splitlines()
    return [tuple(line.split("=", 1)) for line in lines]  # type: ignore[misc]


def pce_rows(out: Path) -> np.ndarray:
    data = (out / "registers.bin").read_bytes()
    return np.frombuffer(data, dtype="<u2").reshape(-1, pce.ROW_FIELDS)


DIGESTS = json.loads(Path(__file__).with_name("dump_digests.json").read_text(encoding="utf-8"))
"""Each pinned dump's files' SHA-256 (docs/dump.md, "Checks")."""


def digests(out: Path) -> dict[str, str]:
    """The SHA-256 of every file of the dump ``out`` but info.txt, which holds local paths; the
    screenshot's is its size and pixels', since zlib builds may compress them differently."""
    result = {}
    for path in sorted(out.iterdir()):
        data = path.read_bytes()
        if path.name == "info.txt":
            continue
        if path.name == "screenshot.png":
            pixels = decode_png(data)
            data = repr(pixels.shape).encode() + pixels.tobytes()
        result[path.name] = hashlib.sha256(data).hexdigest()
    return result


@pytest.mark.parametrize("video", ["genesis", "segacd", "pce"])
def test_the_test_cores_dumps_have_the_pinned_bytes(
    video: str, testcore_path: Path, testcore_data: Path, tmp_path: Path
):
    path = record(testcore_path, testcore_data, tmp_path / "a.gthrec", gth_testcore_video=video)
    dump.dump_replay(path, 5, tmp_path / "frame", testcore_data, core_path=testcore_path)
    assert digests(tmp_path / "frame") == DIGESTS[f"testcore {video} frame 5"]
    dump.dump_rom(content_of(testcore_data), "gth_testcore", 7, tmp_path / "rom", testcore_data,
                  core_options={"gth_testcore_video": video}, core_path=testcore_path)  # fmt: skip
    assert digests(tmp_path / "rom") == DIGESTS[f"testcore {video} rom"]
    dump.scan(path, tmp_path / "scan.csv", testcore_data, core_path=testcore_path)
    scanned = hashlib.sha256((tmp_path / "scan.csv").read_bytes()).hexdigest()
    assert scanned == DIGESTS[f"testcore {video} scan"]


@pytest.mark.parametrize("video", ["genesis", "pce"])
def test_a_line_log_of_a_still_frame_changes_none_of_the_old_bytes(
    video: str, testcore_path: Path, testcore_data: Path, tmp_path: Path
):
    """A frame that changes nothing while it is drawn has the files a core without a line log
    gives it, byte for byte, and new ones that say nothing changed."""
    path = record(testcore_path, testcore_data, tmp_path / "a.gthrec", gth_testcore_video=video,
                  gth_testcore_line_log="still")  # fmt: skip
    out = tmp_path / "frame"
    written = dump.dump_replay(path, 5, out, testcore_data, core_path=testcore_path)
    assert written.warnings == []
    pinned = DIGESTS[f"testcore {video} frame 5"]
    found = digests(out)
    assert {name: found[name] for name in pinned} == pinned
    added = {name: (out / name).read_bytes() for name in found.keys() - pinned.keys()}
    lines = {"genesis": 224, "pce": 240}[video]
    assert added.pop("line-writes.bin") == bytes(8 * lines)
    if video == "genesis":
        rows = np.frombuffer(added.pop("line-registers.bin"), dtype="<u2").reshape(224, 32)
        assert (rows[:, :24] == list((out / "registers.bin").read_bytes())).all()
        assert (rows[:, 24:] == [1, 2, 3, 4, 0, 0, 0, 0]).all()
    assert added and all(name.endswith("-writes.bin") for name in added)
    assert set(added.values()) == {b""}
    info = dict(info_of(out))
    assert (info["formatVersion"], info["perLine"]) == ("2", "yes")
    counts = [value for key, value in info.items() if key.endswith("Writes")]
    assert counts == ["0"] * {"genesis": 3, "pce": 2}[video]


def test_a_genesis_frame_split_on_line_100(
    testcore_path: Path, testcore_data: Path, tmp_path: Path
):
    """The test core's split frame changes registers, CRAM, VSRAM and VRAM after line 100 is
    drawn, and VRAM after line 50 too."""
    options = {"gth_testcore_video": "genesis", "gth_testcore_line_log": "split"}
    out = tmp_path / "split"
    content = content_of(testcore_data)
    written = dump.dump_rom(content, "gth_testcore", 7, out, testcore_data,
                            core_options=options, core_path=testcore_path)  # fmt: skip
    plain = dump.dump_rom(content, "gth_testcore", 7, tmp_path / "plain", testcore_data,
                          core_options=options | {"gth_testcore_line_log": "off"},
                          core_path=testcore_path).files  # fmt: skip
    assert written.warnings == []
    files, info = written.files, written.info
    assert (info["perLine"], info["rows"], info["rowBytes"]) == ("yes", "224", "64")
    assert [info[f"{name}Writes"] for name in ("palette", "vram", "vsram")] == ["1", "2", "1"]

    # The files are the display's start; each memory's writes lead to its end.
    end = {name: np.frombuffer(plain[name], dtype=">u2") for name in
           ("vram.bin", "cram.bin", "vsram.bin")}  # fmt: skip
    start = {name: np.frombuffer(files[name], dtype=">u2").copy() for name in end}
    assert start["vram.bin"][0x10] == 0x1111
    assert start["cram.bin"][5] == genesis.cram_to_bus(np.array([0x0FF])).item()
    assert start["vsram.bin"][1] == 0x3333
    writes = {name: np.frombuffer(files[f"{name}-writes.bin"], dtype="<u2").reshape(-1, 4)
              for name in ("vram", "palette", "vsram")}  # fmt: skip
    assert writes["vram"].tolist() == [
        [50, 8, 0x10, 0x2222],
        [100, 9, 0x10, end["vram.bin"][0x10]],
    ]
    assert writes["palette"].tolist() == [[100, 8, 5, end["cram.bin"][5]]]
    assert writes["vsram"].tolist() == [[100, 8, 1, end["vsram.bin"][1]]]
    for name, memory in (("vram", "vram.bin"), ("palette", "cram.bin"), ("vsram", "vsram.bin")):
        for _, _, index, value in writes[name]:
            start[memory][index] = value
        assert np.array_equal(start[memory], end[memory])

    # Each line: what it was drawn with.
    drawn = np.frombuffer(files["line-writes.bin"], dtype="<u2").reshape(224, 4)
    assert drawn[[0, 50, 51, 100, 101, 223]].tolist() == [
        [0, 0, 0, 0], [0, 0, 0, 0], [0, 1, 0, 0], [0, 1, 0, 0], [1, 2, 1, 0], [1, 2, 1, 0],
    ]  # fmt: skip
    rows = np.frombuffer(files["line-registers.bin"], dtype="<u2").reshape(224, 32)
    assert (rows[:101, [7, 24]] == [0x21, 0x50]).all() and (rows[101:, [7, 24]] == [0, 1]).all()
    assert list(files["registers.bin"]) == rows[0, :24].tolist()
    assert files["registers.bin"] != plain["registers.bin"]


def test_a_pce_frame_split_on_line_100(testcore_path: Path, testcore_data: Path, tmp_path: Path):
    out = tmp_path / "split"
    options = {"gth_testcore_video": "pce", "gth_testcore_line_log": "split"}
    content = content_of(testcore_data)
    written = dump.dump_rom(content, "gth_testcore", 7, out, testcore_data,
                            core_options=options, core_path=testcore_path)  # fmt: skip
    plain = dump.dump_rom(content, "gth_testcore", 7, tmp_path / "plain", testcore_data,
                          core_options=options | {"gth_testcore_line_log": "off"},
                          core_path=testcore_path).files  # fmt: skip
    assert (written.warnings, written.info["perLine"]) == ([], "yes")
    files = written.files
    end = np.frombuffer(plain["registers.bin"], dtype="<u2").reshape(-1, 16)
    rows = pce_rows(out)
    # Displayed line 0 is row 3. From line 101 on the rows are the frame's end's.
    assert np.array_equal(rows[104:], end[104:])
    on = rows[3:104]
    assert (on[:, [2, 3, 10]] == [0x155, 0x0AA, 0x155]).all()
    assert np.array_equal(on[:, 13], np.arange(101))
    assert np.array_equal(on[:, 11], 0x0AA + np.arange(101))
    # The rows above the display don't have the registers their lines happened to run with.
    assert (rows[:3, [2, 3, 10, 11, 13]] == [0x155, 0x0AA, 0x155, 0x0AA, 0]).all()
    assert not (rows[:3, 12] & 8).any()

    palette = np.frombuffer(files["palette.bin"], dtype="<u2")
    final = np.frombuffer(plain["palette.bin"], dtype="<u2")
    assert (palette[5], np.flatnonzero(palette != final).tolist()) == (0x0FF, [5])
    # Writes count VDC lines, as firstLine does: displayed line 100 is line 117.
    writes = np.frombuffer(files["palette-writes.bin"], dtype="<u2").reshape(-1, 4)
    assert writes.tolist() == [[117, 8, 5, final[5]]]
    vram = np.frombuffer(files["vram-writes.bin"], dtype="<u2").reshape(-1, 4)
    assert vram[:, :3].tolist() == [[67, 8, 0x10], [117, 9, 0x10]]
    drawn = np.frombuffer(files["line-writes.bin"], dtype="<u2").reshape(-1, 4)
    assert len(drawn) == int(written.info["rows"])
    assert drawn[[0, 53, 54, 103, 104]].tolist() == [
        [0, 0, 0, 0], [0, 0, 0, 0], [0, 1, 0, 0], [0, 1, 0, 0], [1, 2, 0, 0],
    ]  # fmt: skip


def test_a_genesis_frame_is_written_in_the_documented_formats(
    testcore_path: Path, testcore_data: Path, tmp_path: Path
):
    path = record(testcore_path, testcore_data, tmp_path / "a.gthrec", gth_testcore_video="genesis")
    out = tmp_path / "dump"
    frame = 5
    written = dump.dump_replay(path, frame, out, testcore_data, core_path=testcore_path)
    assert written.warnings == []
    files = {name: (out / name).read_bytes() for name in written.files}
    assert {name: len(data) for name, data in files.items() if name != "screenshot.png"} == {
        "vram.bin": 0x10000,
        "cram.bin": 128,
        "vsram.bin": 80,
        "registers.bin": 24,
    }
    vram = np.frombuffer(files["vram.bin"], dtype=">u2")
    n = int(vram[0])  # the test core's VRAM word w is w + its frame number
    assert np.array_equal(vram[: 0xF000 // 2], (np.arange(0xF000 // 2) + n) & 0xFFFF)
    packed = (np.arange(64) * 7 + n) & 0x1FF
    bus = ((packed & 0x1C0) << 3) | ((packed & 0x38) << 2) | ((packed & 7) << 1)
    assert np.array_equal(np.frombuffer(files["cram.bin"], dtype=">u2"), bus)
    vsram = (np.arange(40) * 0x1234 + n) & 0xFFFF  # unmasked, as stored
    assert np.array_equal(np.frombuffer(files["vsram.bin"], dtype=">u2"), vsram)
    assert files["registers.bin"][5] == 0x78
    assert files["registers.bin"][11] == n % 4

    with replayer(path, testcore_path, testcore_data, dump.FRAMING_OPTIONS["gth_testcore"]) as r:
        r.run_to(frame)
        expected = r.native_frame()
    assert np.array_equal(decode_png(files["screenshot.png"]), expected)
    info = info_of(out)
    assert info[3][0] == "libraryVersion" and info[3][1]
    assert info[:3] + info[4:] == [
        ("formatVersion", "2"),
        ("console", "Genesis"),
        ("core", "gth_testcore"),
        ("pin", "unpinned"),
        ("recording", str(path)),
        ("coreOptions", "gth_testcore_initial_scanline=0"),
        ("pictureOptions", ""),
        ("frame", str(frame)),
        ("width", str(expected.shape[1])),
        ("height", str(expected.shape[0])),
        ("perLine", "no"),
    ]


def test_the_genesis_cram_conversion_spreads_each_component():
    packed = np.array([0b111_000_000, 0b000_111_000, 0b000_000_111, 0b101_010_001], dtype=np.uint16)
    assert genesis.cram_to_bus(packed).tolist() == [0x0E00, 0x00E0, 0x000E, 0x0A42]


def _sat(entries: list[tuple[int, int, int, int]], base: int = 0xD000) -> bytes:
    vram = bytearray(0x10000)
    for i, entry in enumerate(entries):
        struct.pack_into(">4H", vram, base + 8 * i, *entry)
    return bytes(vram)


def test_genesis_sprite_y_has_nine_bits_outside_interlace_2():
    # Y = 0x280 (bit 9 set) is 0x080 with 9 bits (on the top line); with 10 it would be off screen.
    vram = _sat([(0x280, 0x0101, 0, 0x80), (0x080, 0x0000, 0, 0x80)])
    reg = bytearray(24)
    reg[5], reg[12] = 0x68, 0x81
    assert genesis.sprites(vram, bytes(reg)) == 2


def test_genesis_sprite_y_has_ten_bits_in_interlace_2():
    # Half lines: Y = 0x300 is below the screen (9 bits would put it on screen); 0x100 is
    # line 0 and 0x1A0 line 80 (with 9 bits and one line per unit, 0x1A0 would be off screen).
    vram = _sat([(0x300, 0x0101, 0, 0x80), (0x100, 0x0102, 0, 0x80), (0x1A0, 0x0000, 0, 0x80)])
    reg = bytearray(24)
    reg[5], reg[12] = 0x68, 0x87
    assert genesis.sprites(vram, bytes(reg)) == 2


@pytest.mark.parametrize(
    ("reg12", "y", "expected"),
    [
        (0x87, 0x0F8, 1),  # IM2: the height doubles (248 + 16 > 256)
        (0x87, 0x0A0, 0),  # IM2: above the doubled top edge
        (0x83, 0x080, 1),  # bit 1 alone is not IM2
        (0x85, 0x080, 1),  # bit 2 alone is not IM2
    ],
)
def test_genesis_sprite_interlace_2_arithmetic(reg12, y, expected):
    vram = _sat([(y, 0x0000, 0, 0x80)])
    reg = bytearray(24)
    reg[5], reg[12] = 0x68, reg12
    assert genesis.sprites(vram, bytes(reg)) == expected


@pytest.mark.parametrize("initial", [0, 3])
def test_pce_rows_follow_the_initial_scanline_option(
    initial: int, testcore_path: Path, testcore_data: Path, tmp_path: Path
):
    options = {"gth_testcore_video": "pce", "gth_testcore_initial_scanline": str(initial)}
    out = tmp_path / "dump"
    written = dump.dump_rom(content_of(testcore_data), "gth_testcore", 3, out, testcore_data,
                            core_options=options, core_path=testcore_path)  # fmt: skip
    info = dict(info_of(out))
    assert info["coreOptions"] == f"gth_testcore_initial_scanline={initial},gth_testcore_video=pce"
    height = int(info["height"])
    assert info["console"] == "PC Engine"
    assert info["firstLine"] == str(14 + initial)
    assert (info["rows"], info["rowBytes"]) == (str(height), "32")
    assert {name: len(data) for name, data in written.files.items()} | {"screenshot.png": 0} == {
        "vram.bin": 0x10000,
        "palette.bin": 1024,
        "sat.bin": 512,
        "registers.bin": 32 * height,
        "screenshot.png": 0,
    }
    vram = np.frombuffer((out / "vram.bin").read_bytes(), dtype="<u2")
    n = int(vram[0])
    palette = np.frombuffer((out / "palette.bin").read_bytes(), dtype="<u2")
    assert np.array_equal(palette, (np.arange(512) * 5 + n) & 0x1FF)

    rows = pce_rows(out)
    assert rows.shape == (height, 16)
    # The test core's display: VSR $0F02 and VDR $EF, 240 lines from VDC line 17.
    displayed = [14 + initial + r for r in range(height)]
    on = np.array([17 <= line < 17 + 240 for line in displayed])
    cr = 0xC8 | (4 if n % 2 else 0)
    assert (rows[:, 0] == cr).all()
    assert (rows[:, 2] == n & 0x3FF).all() and (rows[:, 10] == n & 0x3FF).all()
    assert (rows[:, 3] == 2 * n & 0x1FF).all()
    assert (rows[:, 14] == 0x10).all() and (rows[:, 15] == 0).all()
    assert (rows[on, 12] == 0x0B).all() and (rows[~on, 12] == 0x03).all()
    lines = np.array(displayed)[on] - 17
    assert np.array_equal(rows[on, 13], lines)
    assert np.array_equal(rows[on, 11], (2 * n + lines) & 0x1FF)
    assert (rows[~on, 13] == 0).all() and (rows[~on, 11] == 2 * n & 0x1FF).all()
    assert on.sum() == (240 if initial == 3 else 237)


@pytest.mark.parametrize(
    ("cr", "stored_cr", "flags"),
    [
        (0x1FFF, 0x18EF, 0b0011),  # bits 8-10 cleared, EX 3 as 2; both layers on
        (0x0010, 0x0010, 0b0100),  # EX 1 kept; both layers off: burst mode
        (0x00A0, 0x00A0, 0b0001),  # EX 2 kept; background only
        (0x0040, 0x0040, 0b0010),  # sprites only
    ],
)
def test_pce_rows_follow_the_documented_register_rules(cr: int, stored_cr: int, flags: int):
    """Every field's rule (docs/dump.md, "PC Engine") on registers made to tell it apart: the
    test core's and most games' don't set the bits that the rules change."""
    vdc = [0] * 20
    vdc[0x05:0x0A] = [cr, 0x0164, 0x0123, 0x01FF, 0x00D9]  # CR, RCR, BXR, BYR, MWR (CG mode)
    vdc[0x0A:0x0F] = [0x0202, 0x031F, 0x0F02, 0x0002, 0x0003]  # HSR, HDR, VSR, VDR, VCR
    registers = struct.pack("<20H8B", *vdc, 0x1F, 0xFF, 0xFF, 0, 0xFF, 0xFF, 0, 0)  # VCE CR $FF
    # The display is VDC lines 17 to 19: rows 1 to 3 of five from line 16.
    rows = pce.rows_of(registers, 16, 5)
    registers_stored = [stored_cr, 0x0164, 0x0123, 0x01FF, 0x00D9,
                        0x0202, 0x031F, 0x0F02, 0x0002, 0x0003]  # fmt: skip
    expected = [
        [*registers_stored, 0x0123, scroll_y, flags | displayed, line, 0x00D9, 0x87]
        for scroll_y, displayed, line in [
            (0x1FF, 0, 0),
            (0x1FF, 8, 0),
            (0x000, 8, 1),  # the background row wraps at 512
            (0x001, 8, 2),
            (0x1FF, 0, 0),
        ]
    ]
    assert rows.tolist() == expected


def test_a_replay_dumps_in_the_dump_framing_and_keeps_its_ram_checks(
    testcore_path: Path, testcore_data: Path, tmp_path: Path
):
    """A recording made with the core's default framing (initial scanline 3) dumps with the
    dump's (0), and a whole replay with the dump's options passes its checks (RAM only)."""
    path = record(testcore_path, testcore_data, tmp_path / "a.gthrec", gth_testcore_video="pce")
    with replayer(path, testcore_path, testcore_data) as replay:
        assert replay.option("gth_testcore_initial_scanline") == "3"
        assert replay.compares_frames
    out = tmp_path / "dump"
    dump.dump_replay(path, 5, out, testcore_data, core_path=testcore_path)
    info = dict(info_of(out))
    assert (info["firstLine"], info["coreOptions"]) == ("14", "gth_testcore_initial_scanline=0")

    framing = dump.FRAMING_OPTIONS["gth_testcore"]
    with replayer(path, testcore_path, testcore_data, framing) as replay:
        assert replay.option("gth_testcore_initial_scanline") == "0"
        assert not replay.compares_frames
        assert replay.run_to_end() == FRAMES


def test_a_reused_output_directory_holds_only_the_last_dump(
    testcore_path: Path, testcore_data: Path, tmp_path: Path
):
    out = tmp_path / "dump"
    first = record(testcore_path, testcore_data, tmp_path / "p.gthrec", gth_testcore_video="pce")
    dump.dump_replay(first, 2, out, testcore_data, core_path=testcore_path)
    assert (out / "sat.bin").exists()
    second = record(
        testcore_path, testcore_data, tmp_path / "g.gthrec", gth_testcore_video="genesis"
    )
    written = dump.dump_replay(second, 2, out, testcore_data, core_path=testcore_path)
    assert sorted(p.name for p in out.iterdir()) == sorted([*written.files, "info.txt"])
    assert dict(info_of(out))["console"] == "Genesis"


class FakeSource:
    """A dump's source whose core answers ``memory`` (id to bytes) and ``options``, with a
    black frame. Its memory map is ``mapped``, zeros from address to length."""

    def __init__(
        self,
        memory: dict[int, bytes],
        options: dict[str, str] | None = None,
        mapped: dict[int, int] | None = None,
    ):
        self._memory = memory
        self._options = options or {}
        self._mapped = mapped or {}

    def memory(self, id: int) -> bytes | None:
        return self._memory.get(id)

    def read_mapped(self, address: int, len: int) -> bytes | None:
        inside = any(a <= address and address + len <= a + n for a, n in self._mapped.items())
        return bytes(len) if inside else None

    def option(self, key: str) -> str | None:
        return self._options.get(key)

    def native_frame(self) -> np.ndarray:
        return np.zeros((224, 320, 3), dtype=np.uint8)


GENESIS_MEMORY = {
    _native.MEMORY_VIDEO_RAM: bytes(0x10000),
    _native.MEMORY_GENESIS_REG: bytes(32),
    _native.MEMORY_GENESIS_CRAM: bytes(128),
    _native.MEMORY_GENESIS_VSRAM: bytes(80),
}


def sega_cd_source(registers: dict[int, int], **memory: bytes) -> FakeSource:
    """A blank Mega-CD with gate-array ``registers`` by address ($FF80xx), and its
    ``word_ram_2m``, ``word_ram_1m`` or ``gfx_state``."""
    gate_array = bytearray(512)
    for address, value in registers.items():
        struct.pack_into("<H", gate_array, address, value)
    return FakeSource(
        GENESIS_MEMORY
        | {
            _native.MEMORY_SCD_REGS: bytes(gate_array),
            _native.MEMORY_SCD_WORD_RAM_2M: memory.get("word_ram_2m", bytes(0x40000)),
            _native.MEMORY_SCD_WORD_RAM_1M: memory.get("word_ram_1m", bytes(0x40000)),
            _native.MEMORY_SCD_GFX_STATE: memory.get("gfx_state", bytes(28)),
        }
    )


def test_a_sega_cd_is_told_from_a_genesis_by_its_gate_array():
    cartridge = FakeSource(GENESIS_MEMORY)
    assert dump.system_of(cartridge) is genesis.SYSTEM
    row = dump.scan_row(cartridge, 1)
    assert row["wordram_mode"] == row["gron"] == ""

    disc = sega_cd_source({0x02: 1 << 2, 0x58: 1 << 15})  # 1M mode, GRON
    assert dump.system_of(disc) is sega_cd.SYSTEM
    row = dump.scan_row(disc, 1)
    assert (row["wordram_mode"], row["gron"], row["h40"]) == ("1", "1", "0")
    written = dump.dump_frame(disc, 1, {})
    assert (written.info["console"], written.warnings) == ("Sega CD", [])
    assert set(written.files) == {
        "vram.bin", "cram.bin", "vsram.bin", "registers.bin", "wordram.bin", "asic.bin",
        "screenshot.png",
    }  # fmt: skip


@pytest.mark.parametrize(
    ("mode", "expected"),
    [
        (0x2A00, {0: 0x1111, 1: 0x2222, 0x10000: 0x3333}),
        # Only bit 2 picks the mode: the priority mode (bits 3-4) and RET and DMNA don't.
        (0xFF1B, {0: 0x1111, 1: 0x2222, 0x10000: 0x3333}),
        # Word 2i is bank 0's word i, and 2i + 1 is bank 1's.
        (0x0004, {0: 0x4444, 2: 0x5555, 1: 0x6666, 3: 0x7777}),
    ],
)
def test_sega_cd_word_ram_is_the_current_modes_in_2m_order(mode: int, expected: dict[int, int]):
    block, banks = bytearray(0x40000), bytearray(0x40000)
    for index, value in ((0, 0x1111), (1, 0x2222), (0x10000, 0x3333)):
        struct.pack_into("<H", block, 2 * index, value)
    for bank, index, value in ((0, 0, 0x4444), (0, 1, 0x5555), (1, 0, 0x6666), (1, 1, 0x7777)):
        struct.pack_into("<H", banks, 0x20000 * bank + 2 * index, value)
    source = sega_cd_source({0x02: mode}, word_ram_2m=bytes(block), word_ram_1m=bytes(banks))
    found = np.frombuffer(dump.dump_frame(source, 1, {}).files["wordram.bin"], dtype=">u2")
    assert found.size == 0x20000
    assert {int(word): int(found[word]) for word in np.flatnonzero(found)} == expected


@pytest.mark.parametrize(
    ("offsets", "kept"),
    [
        ((0x15678, 0x38000), (0x15678, 0x38000)),
        ((0x3FFF8, 0x3FFF8), (0x3FFF8, 0x3FFF8)),  # the last trace vector
        ((0x40000, 0x40000), (0, 0)),  # past word RAM, where a set pointer never is
        ((0x9ABC0000, 0x9ABC0000), (0, 0)),  # null pointers, before the ASIC first runs
    ],
)
def test_sega_cd_asic_offsets_of_unset_pointers_are_zero(
    offsets: tuple[int, int], kept: tuple[int, int]
):
    """They are the process's addresses, so the same frame would differ from run to run."""
    state = struct.pack("<3I2BH3I", 1, 2, 3, 4, 5, 6, 7, *offsets)
    written = dump.dump_frame(sega_cd_source({}, gfx_state=state), 1, {})
    assert struct.unpack_from(">9I", written.files["asic.bin"], 0x14) == (*range(1, 8), *kept)


@pytest.mark.parametrize("frame", [4, 5, 8, 9])
def test_a_sega_cd_frame_is_written_in_the_documented_formats(
    frame: int, testcore_path: Path, testcore_data: Path, tmp_path: Path
):
    """The test core's fake Mega-CD (docs/libretro.md, "Test core") is in 1M mode on odd frames
    and 2M on even ones. The Genesis's files are a cartridge's, byte for byte."""
    dumps = {}
    for video in ("segacd", "genesis"):
        dumps[video] = dump.dump_rom(content_of(testcore_data), "gth_testcore", frame,
                                     tmp_path / video, testcore_data,
                                     core_options={"gth_testcore_video": video},
                                     core_path=testcore_path)  # fmt: skip
    files = dict(dumps["segacd"].files)
    assert dumps["segacd"].warnings == []
    word_ram, asic = files.pop("wordram.bin"), files.pop("asic.bin")
    assert files == dumps["genesis"].files
    info = dict(info_of(tmp_path / "segacd"))
    assert (info["formatVersion"], info["console"], info["perLine"]) == ("2", "Sega CD", "no")

    def word(n: int) -> int:
        """Word n in 2M order, as the test core fills the current mode's buffer."""
        if frame % 2:
            bank, i = n % 2, n // 2
            return ((~i & 0xFFFF ^ bank * 0xA5A5) + frame) & 0xFFFF
        return ((n & 0xFFFF ^ (n >> 16) * 0x5A5A) + frame) & 0xFFFF

    assert word_ram == b"".join(word(n).to_bytes(2, "big") for n in range(0x20000))
    mode = 0x2A00 | frame % 3 << 3 | (4 if frame % 2 else 0)
    stamps = [0x8003 if frame % 4 == 0 else 3]
    stamps += [(address // 2 * 0x0101) ^ 0x5A00 for address in range(0x5A, 0x68, 2)]
    assert asic == struct.pack(
        ">10H9I", mode, *stamps, 0,
        0x123400 + frame, 0xA1B2C3, 0x7FFFFE, 0x0C, 0x07, 0x1D2E, 0x24680, 0x15678, 0x38000,
    )  # fmt: skip
    assert len(asic) == 56


def test_a_pc_engine_cd_frame_is_a_hucards_under_its_own_console_name(
    testcore_path: Path, testcore_data: Path, tmp_path: Path
):
    """Every file and every other key of ``info.txt`` are a HuCard's, from ``--rom`` and from a
    recording, with a line log. Only the CD's RAM in the memory map tells them apart."""
    log = {"gth_testcore_line_log": "split"}
    for how in ("rom", "replay"):
        dumps = {}
        for video in ("pce", "pcecd"):
            out = tmp_path / how / video
            options = {"gth_testcore_video": video} | log
            if how == "rom":
                written = dump.dump_rom(content_of(testcore_data), "gth_testcore", 5, out,
                                        testcore_data, core_options=options,
                                        core_path=testcore_path)  # fmt: skip
            else:
                path = record(testcore_path, testcore_data, tmp_path / f"{video}.gthrec", **options)
                written = dump.dump_replay(path, 5, out, testcore_data, core_path=testcore_path)
            assert written.warnings == []
            info = dict(info_of(out))
            assert info["perLine"] == "yes"
            for key in ("recording", "coreOptions"):  # they name the video option or the file
                info.pop(key, None)
            dumps[video] = (info.pop("console"), info, written.files)
        assert (dumps["pce"][0], dumps["pcecd"][0]) == ("PC Engine", "PC Engine CD")
        assert dumps["pce"][1:] == dumps["pcecd"][1:], how


def test_the_scan_header_keeps_its_order():
    """Readers of older scans rely on it: new systems' columns go at the end."""
    assert dump.SCAN_COLUMNS[:10] == (
        "frame", "width", "height", "sprites", "h40", "hscroll_mode", "window", "hint",
        "wordram_mode", "gron",
    )  # fmt: skip


def fake_log(first_line: int, rows: int, fields: int, sizes: dict[int, int]) -> bytearray:
    """A line log (``gth_line_log.h``) of ``rows`` drawn lines, all zeros, with no writes but
    room for one to each memory in ``sizes`` (bytes)."""
    registers = 48 + 4 * 24
    lines = registers + rows * fields * 2
    log = bytearray(lines + rows * 16)
    for row in range(rows):
        struct.pack_into("<H", log, lines + row * 16 + 8, 1)
    for memory, size in sizes.items():
        struct.pack_into("<6I", log, 48 + memory * 24, size, len(log), len(log) + size, 1, 0, 0)
        log += bytes(size + 8)
    struct.pack_into("<9I", log, 0, _native.LINE_LOG_MAGIC, _native.LINE_LOG_VERSION, len(log), 1,
                     first_line, rows, fields * 2, registers, lines)  # fmt: skip
    return log


GENESIS_LOG = fake_log(
    0, 224, 32, {line_log.PALETTE: 128, line_log.VRAM: 0x10000, line_log.SCROLL: 80}
)
LINES = struct.unpack_from("<I", GENESIS_LOG, 32)[0]
"""Where `GENESIS_LOG`'s 16-byte line infos start: four counts, then the state."""


def genesis_dump(*patches: tuple[str, int, int]) -> dump.Dump:
    """A blank Genesis frame's dump, with (struct format, offset, value) written into its log."""
    log = bytearray(GENESIS_LOG)
    for kind, at, value in patches:
        struct.pack_into(kind, log, at, value)
    return dump.dump_frame(
        FakeSource(GENESIS_MEMORY | {_native.MEMORY_LINE_LOG: bytes(log)}), 1, {}
    )


VRAM_LOG = 48 + 24 * line_log.VRAM


@pytest.mark.parametrize(
    ("patches", "warning"),
    [
        ([], None),
        ([("<I", VRAM_LOG + 20, 3)], "3 VRAM writes didn't fit the line log"),
        # A copy that differs from the memory's end, with no write to explain it
        ([("<H", struct.unpack_from("<I", GENESIS_LOG, VRAM_LOG + 4)[0], 7)],
         "the line log missed a VRAM write"),
        ([("<H", LINES + 16 * 9 + 8, 0)], "1 lines have no register row"),
        ([("<H", LINES + 16 * 9 + 8, 3)], "1 lines changed registers partway along the line"),
        ([("<H", LINES + 16 * 9 + 8, 5)], "1 lines drew sprites the line log doesn't explain"),
        # Lines after the last one drawn aren't in the frame
        ([("<H", LINES + 16 * 223 + 8, 0)], None),
    ],
)  # fmt: skip
def test_a_log_that_cant_explain_the_frame_warns(patches, warning):
    written = genesis_dump(*patches)
    assert written.info["perLine"] == "yes"
    assert written.warnings == ([] if warning is None else [warning])


@pytest.mark.parametrize(
    "patches",
    [
        [("<I", 12, 0)],  # not started
        # Started, but every line was drawn in a Master System mode
        [("<H", LINES + 16 * line + 8, 0) for line in range(224)],
    ],
)
def test_a_frame_with_no_logged_line_has_its_end_values(patches):
    log = bytearray(GENESIS_LOG)
    for kind, at, value in patches:
        struct.pack_into(kind, log, at, value)
    registers = bytes(range(32))
    written = dump.dump_frame(
        FakeSource(GENESIS_MEMORY | {_native.MEMORY_LINE_LOG: bytes(log),
                                     _native.MEMORY_GENESIS_REG: registers}), 1, {}
    )  # fmt: skip
    assert (written.info["perLine"], written.warnings) == ("no", [])
    assert written.files["registers.bin"] == registers[:24]
    assert "line-writes.bin" not in written.files


def test_genesis_registers_come_from_the_first_line_that_has_any():
    """The top lines drawn in a Master System mode have no row: not zeros for registers."""
    registers = struct.unpack_from("<I", GENESIS_LOG, 28)[0]
    written = genesis_dump(
        ("<H", LINES + 8, 0), ("<H", LINES + 16 + 8, 0), ("<H", registers + 2 * 64 + 2 * 5, 0x78)
    )
    assert written.files["registers.bin"] == bytes([0, 0, 0, 0, 0, 0x78, *[0] * 18])
    assert written.warnings == ["2 lines have no register row"]


@pytest.mark.parametrize(
    ("patch", "message"),
    [
        (("<I", 4, 2), "has version 2 .*reads version 1"),
        (("<I", 0, 0), "magic 0x0"),
        (("<I", 8, 1), "says 1 bytes but has"),
    ],
)
def test_a_log_this_harness_cant_read_is_an_error(patch, message):
    with pytest.raises(ConfigError, match=message):
        genesis_dump(patch)


def test_picture_options_are_the_systems_that_the_core_has():
    """The core's value, whether or not anything set it: a lifted sprite limit, say."""
    options = {
        "genesis_plus_gx_no_sprite_limit": "enabled",
        "genesis_plus_gx_render": "single field",
        "genesis_plus_gx_ym2413": "auto",
    }
    written = dump.dump_frame(FakeSource(GENESIS_MEMORY, options), 1, {})
    assert written.info["pictureOptions"] == (
        "genesis_plus_gx_no_sprite_limit=enabled,genesis_plus_gx_render=single field"
    )


SNES_LOG = fake_log(
    1, 239, 72, {line_log.PALETTE: 512, line_log.VRAM: 0x10000, line_log.SPRITES: 544}
)
SNES_MEMORY = {
    _native.MEMORY_VIDEO_RAM: bytes(0x10000),
    _native.MEMORY_SNES_CGRAM: bytes(512),
    _native.MEMORY_SNES_OAM: bytes(544),
    _native.MEMORY_SNES_REGISTERS: bytes(2 * snes.CORE_FIELDS),
}
PCE_LOG = fake_log(14, 249, 16, {line_log.PALETTE: 1024, line_log.VRAM: 0x10000})
PCE_MEMORY = {
    _native.MEMORY_VIDEO_RAM: bytes(0x10000),
    _native.MEMORY_PCE_SAT: bytes(512),
    _native.MEMORY_PCE_PALETTE: bytes(1024),
    _native.MEMORY_PCE_REGISTERS: bytes(48),
    _native.MEMORY_LINE_LOG: bytes(PCE_LOG),
}
PCE_WORK_RAM = {0xF8 * 0x2000: 0x2000}
FAKE_SOURCES = {
    "Genesis": FakeSource(GENESIS_MEMORY | {_native.MEMORY_LINE_LOG: bytes(GENESIS_LOG)}),
    "Sega CD": FakeSource(
        GENESIS_MEMORY
        | {
            _native.MEMORY_LINE_LOG: bytes(GENESIS_LOG),
            _native.MEMORY_SCD_REGS: bytes(512),
            _native.MEMORY_SCD_WORD_RAM_2M: bytes(0x40000),
            _native.MEMORY_SCD_GFX_STATE: bytes(28),
        }
    ),
    "PC Engine": FakeSource(PCE_MEMORY, {"pce_fast_initial_scanline": "0"}, PCE_WORK_RAM),
    "PC Engine CD": FakeSource(
        PCE_MEMORY,
        {"pce_fast_initial_scanline": "0"},
        PCE_WORK_RAM | {0x80 * 0x2000: 0x10000},
    ),
    "SNES": FakeSource(SNES_MEMORY | {_native.MEMORY_LINE_LOG: bytes(SNES_LOG)}),
}
"""A blank source for every system in `table.SYSTEMS`, with a line log if its core keeps one."""


@pytest.mark.parametrize("system", table.SYSTEMS, ids=lambda system: system.name)
def test_every_system_is_told_apart_and_writes_what_it_declares(system):
    """A new system fails here until it has a fake source. A file it writes but doesn't declare
    would stay behind when a later dump reuses the directory."""
    assert system.name in FAKE_SOURCES, "add the new system's blank source to FAKE_SOURCES"
    source = FAKE_SOURCES[system.name]
    assert dump.system_of(source) is system
    assert set(dump.dump_frame(source, 1, {}).files) == {*system.files, "screenshot.png"}
    assert set(system.scan(source)) == set(system.scan_columns)


def snes_registers(**values: int) -> np.ndarray:
    """The core's register row with the last byte written to ``r21xx``, or a field ``f<n>``."""
    row = np.zeros(snes.CORE_FIELDS, dtype="<u2")
    for name, value in values.items():
        row[int(name[1:]) if name[0] == "f" else int(name[1:], 16) - 0x2100] = value
    return row


def snes_source(row: np.ndarray, oam: bytes = bytes(544), **options: str) -> FakeSource:
    return FakeSource(
        SNES_MEMORY | {_native.MEMORY_SNES_REGISTERS: row.tobytes(), _native.MEMORY_SNES_OAM: oam},
        options,
    )


def test_snes_rows_follow_the_documented_register_rules():
    """Every field of a row (docs/dump.md, "Super Nintendo"), from values that differ, with bits
    the rules drop."""
    row = np.arange(snes.CORE_FIELDS, dtype="<u2") + 0x40
    row[0x00], row[0x02], row[0x03] = 0xFF, 0x34, 0xFF
    row[52:60] = [0xFC00 | n for n in range(8)]  # the scrolls: 10 bits
    row[60:66] = [0xF100 + n for n in range(6)]  # M7A-M7Y: 16
    row[66:68] = [0xFFFE, 0xE001]  # M7HOFS, M7VOFS: 13
    row[68] = 0x7FFF
    expected = [
        0x8F, 0x41, 0x8134,
        *range(0x45, 0x4D),  # $2105-$210C
        *range(8),
        0x5A,  # $211A
        *range(0xF100, 0xF106), 0x1FFE, 0x0001,
        *range(0x63, 0x72),  # $2123-$2131
        0x7FFF, 0x73,  # $2133
    ]  # fmt: skip
    assert snes.rows_of(row[np.newaxis]).tolist() == [expected]
    assert len(expected) == snes.ROW_FIELDS


def test_a_snes_frame_without_a_log_repeats_its_end_registers():
    written = dump.dump_frame(snes_source(snes_registers(r2100=0x0F, f70=1)), 1, {})
    assert written.info["perLine"] == "no"
    assert (written.info["rows"], written.info["rowBytes"], written.info["field"]) == (
        "224", "90", "1",
    )  # fmt: skip
    assert set(written.files) == {
        "vram.bin", "cgram.bin", "oam.bin", "registers.bin", "screenshot.png",
    }  # fmt: skip
    rows = np.frombuffer(written.files["registers.bin"], dtype="<u2").reshape(224, 45)
    assert (rows[:, 0] == 0x0F).all()


def test_a_snes_picture_of_both_fields_has_a_row_per_line(monkeypatch: pytest.MonkeyPatch):
    source = FAKE_SOURCES["SNES"]
    picture = np.zeros((448, 512, 3), dtype=np.uint8)
    monkeypatch.setattr(source, "native_frame", lambda: picture)
    written = dump.dump_frame(source, 1, {})
    assert (written.info["height"], written.info["rows"]) == ("448", "224")
    assert len(written.files["registers.bin"]) == 224 * 90
    assert written.warnings == [
        "the screenshot is interlaced: the other field's rows are an older frame's"
    ]


def test_snes_lines_with_another_first_sprite_warn():
    """The row has OAMADD, which says the first sprite only until the address moves."""
    log = bytearray(SNES_LOG)
    registers = struct.unpack_from("<I", log, 28)[0]
    for line, first in ((3, 5), (4, 5), (5, 6)):  # sprite 5 is OAMADD's on lines 3 and 4
        row = snes_registers(r2100=0x0F, r2102=10, r2103=0x80, f69=first)
        struct.pack_into(f"<{len(row)}H", log, registers + line * 2 * len(row), *row)
    written = dump.dump_frame(
        FakeSource(SNES_MEMORY | {_native.MEMORY_LINE_LOG: bytes(log)}), 1, {}
    )
    assert written.warnings == ["1 lines put another sprite first than OAMADD's"]


def test_the_snes_overscan_option_must_be_auto():
    with pytest.raises(ConfigError, match="snes9x_overscan = auto"):
        dump.dump_frame(snes_source(snes_registers(), snes9x_overscan="disabled"), 1, {})


@pytest.mark.parametrize(
    ("obsel", "setini", "sprite", "high", "expected"),
    [
        (0x00, 0, (0, 223), 0, 1),
        (0x00, 0, (0, 224), 0, 0),  # below the screen
        (0x00, 4, (0, 224), 0, 1),  # but not with 239 lines
        (0x00, 0, (0, 248), 0, 0),  # 8 high: ends at line 256
        (0x00, 0, (0, 248), 2, 1),  # 16 high: wraps to the top
        (0x00, 2, (0, 248), 2, 0),  # sprite interlace halves it
        (0x00, 0, (248, 0), 1, 0),  # x = -8
        (0x00, 0, (249, 0), 1, 1),
        (0xA0, 0, (192, 0), 3, 0),  # x = -64, 64 wide
        (0xC0, 0, (241, 225), 1, 1),  # 16 x 32
    ],
)
def test_snes_scan_counts_the_sprites_on_screen(obsel, setini, sprite, high, expected):
    oam = bytearray([0, 240, 0, 0] * 128 + [0] * 32)  # 240 is off screen for sizes up to 16
    for other in range(1, 128):  # x = -256: off screen at any size
        oam[512 + other // 4] |= 1 << (other % 4 * 2)
    oam[0:2] = bytes(sprite)
    oam[512] = oam[512] & ~3 | high
    row = snes_registers(r2101=obsel, r2133=setini, r2105=0x97)
    scanned = dump.scan_row(snes_source(row, bytes(oam)), 1)
    assert (scanned["sprites"], scanned["bg_mode"]) == (str(expected), "7")


def test_a_failed_open_leaves_the_core_free(
    testcore_path: Path, testcore_data: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """A config error while opening a replay (here the pin) raises before the replayer takes
    the process's one core."""
    path = record(testcore_path, testcore_data, tmp_path / "a.gthrec", gth_testcore_video="pce")

    def no_lock(core_name: str, library: Path) -> str:
        raise ConfigError("cores.lock unreadable")

    monkeypatch.setattr(dump, "_pin", no_lock)
    with pytest.raises(ConfigError, match="unreadable") as failed:
        dump.open_replay(path, testcore_data, core_path=testcore_path)
    with replayer(path, testcore_path, testcore_data) as replay:  # the slot is free
        assert replay.run_to_end() == FRAMES
    del failed


def test_scan_writes_one_row_of_counters_per_frame(
    testcore_path: Path, testcore_data: Path, tmp_path: Path
):
    recording = record(
        testcore_path, testcore_data, tmp_path / "g.gthrec", gth_testcore_video="genesis"
    )
    first = dump.dump_replay(
        recording, 1, tmp_path / "first", testcore_data, core_path=testcore_path
    )
    n0 = int(np.frombuffer(first.files["vram.bin"][:2], dtype=">u2")[0]) - 1
    csv_path = tmp_path / "scan.csv"
    assert main(["dump", str(testcore_data), str(recording), "--scan", "--out", str(csv_path),
                 "--core-path", str(testcore_path)]) == 0  # fmt: skip
    with open(csv_path, newline="", encoding="utf-8") as file:
        rows = list(csv.DictReader(file))
    assert list(rows[0]) == list(dump.SCAN_COLUMNS)
    assert [row["frame"] for row in rows] == [str(f) for f in range(1, FRAMES + 1)]
    for frame, row in enumerate(rows, 1):
        n = n0 + frame
        assert row == {
            "frame": str(frame),
            "width": "320",
            "height": "240",
            "sprites": str(1 + n % 8),
            "h40": "0" if n % 3 == 0 else "1",
            "hscroll_mode": str(n % 4),
            "window": "0" if n % 2 else "1",
            "hint": "1" if n % 2 else "0",
            "wordram_mode": "",
            "gron": "",
            "bg_mode": "",
        }

    recording = record(
        testcore_path, testcore_data, tmp_path / "p.gthrec", gth_testcore_video="pce"
    )
    first = dump.dump_replay(
        recording, 1, tmp_path / "pfirst", testcore_data, core_path=testcore_path
    )
    n0 = int(np.frombuffer(first.files["vram.bin"][:2], dtype="<u2")[0]) - 1
    assert dump.scan(recording, csv_path, testcore_data, core_path=testcore_path) == FRAMES
    with open(csv_path, newline="", encoding="utf-8") as file:
        rows = list(csv.DictReader(file))
    for frame, row in enumerate(rows, 1):
        n = n0 + frame
        assert row["sprites"] == str(1 + n % 8)
        assert row["hint"] == ("1" if n % 2 else "0")
        assert row["h40"] == row["hscroll_mode"] == row["window"] == row["gron"] == ""


def test_rom_runs_from_power_on_with_the_given_options(
    testcore_path: Path, testcore_data: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    out = tmp_path / "dump"
    args = ["dump", str(testcore_data), "--rom", str(content_of(testcore_data)),
            "--core", "gth_testcore", "--frames", "5", "--core-path", str(testcore_path),
            "--core-option", "gth_testcore_video=pce",
            "--core-option", "gth_testcore_initial_scanline=0", "--out", str(out)]  # fmt: skip
    assert main(args) == 0
    assert "registers.bin" in capsys.readouterr().out
    info = dict(info_of(out))
    assert info["frame"] == "5"
    assert info["rom"] == str(content_of(testcore_data))
    assert info["pin"] == "unpinned"
    assert (info["firstLine"], info["rows"]) == ("14", info["height"])
    assert len((out / "registers.bin").read_bytes()) == 32 * int(info["height"])


def test_errors_exit_2_with_a_message(
    testcore_path: Path, testcore_data: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    plain = record(testcore_path, testcore_data, tmp_path / "plain.gthrec")
    recording = record(
        testcore_path, testcore_data, tmp_path / "g.gthrec", gth_testcore_video="genesis"
    )
    data, out, lib = str(testcore_data), str(tmp_path / "out"), str(testcore_path)
    cases = [
        (["dump", data, str(plain), "--frame", "1", "--out", out, "--core-path", lib],
         "video memory ids of none of Sega CD, Genesis, PC Engine CD, PC Engine, SNES"),
        (["dump", data, str(recording), "--frame", "0", "--out", out, "--core-path", lib],
         f"isn't in the recording's 1 to {FRAMES}"),
        (["dump", data, str(recording), "--frame", str(FRAMES + 1), "--out", out,
          "--core-path", lib], "isn't in the recording's"),
        (["dump", data, "--frame", "1", "--out", out], "take a RECORDING"),
        (["dump", data, str(recording), "--frame", "1", "--frames", "3", "--out", out],
         "are for --rom"),
        (["dump", data, "--rom", str(content_of(testcore_data)), "--frames", "3",
          "--out", out], "--rom takes --core and --frames"),
        (["dump", data, "--rom", str(tmp_path / "nope.bin"), "--core", "gth_testcore",
          "--frames", "3", "--out", out, "--core-path", lib], "no such ROM"),
        (["dump", data, "--rom", str(content_of(testcore_data)), "--core", "gth_testcore",
          "--frames", "0", "--out", out, "--core-path", lib], "at least 1"),
    ]  # fmt: skip
    for args, message in cases:
        assert main(args) == 2, args
        assert message in capsys.readouterr().err, args
    with pytest.raises(SystemExit) as exit:
        main(["dump", data, "--rom", "x", "--core", "c", "--frames", "1", "--core-option",
              "novalue", "--out", out])  # fmt: skip
    assert exit.value.code == 2
    assert not (tmp_path / "out").exists()

    taken = tmp_path / "file"
    taken.write_text("not a directory")
    assert main(["dump", data, str(recording), "--frame", "1", "--out", str(taken),
                 "--core-path", lib]) == 2  # fmt: skip
    assert f"cannot write {taken}" in capsys.readouterr().err


# ---- Real cores -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("game", "recording", "frame"),
    [
        ("truxton-md", "truxton-md-20261206T002625Z-8064-0004.gthrec", 12000),
        ("gunhed", "gunhed-20261206T003216Z-8064-0006.gthrec", 9000),
    ],
)
def test_a_real_recordings_frame_has_the_pinned_bytes(
    game: str, recording: str, frame: int, rom, core, tmp_path: Path
):
    """A frame of play from the user's recordings in GTH_RECORDINGS_DIR (docs/dump.md, "Checks").
    A recording replays only on the build it was made with, so a new core pin skips this until
    the case moves to a newer recording."""
    root = os.environ.get("GTH_RECORDINGS_DIR")
    path = Path(root or "") / game / recording
    if not root or not path.is_dir():
        pytest.skip(f"no {recording} (set GTH_RECORDINGS_DIR, docs/dump.md)")
    content, library = rom(game), core(game)
    made_with = tomllib.loads((path / _native.META_TOML).read_text(encoding="utf-8"))["core"]
    pinned = _native.CoresLock.load(cores.LOCK).core(made_with["name"])["commit"]
    if made_with["lock"]["commit"] != pinned:
        pytest.skip(f"{recording} was made with another {made_with['name']} than cores.lock's")
    out = tmp_path / "dump"
    dump.dump_replay(path, frame, out, library.parent.parent, rom_dir=content.parent,
                     core_path=library)  # fmt: skip
    assert digests(out) == DIGESTS[f"{game} frame {frame}"]


def test_a_gunhed_recording_dumps_mesens_framing_without_a_desync(rom, core, tmp_path: Path):
    """A gunhed recording made with its game.toml (the core's default framing, 240 rows from
    VDC line 17) dumps 242 rows from line 14, the framing of ppu's Mesen dumps, and the whole
    recording replays with the dump's options and passes every RAM check."""
    content, library = rom("gunhed"), core("gunhed")
    data = library.parent.parent
    config = _native.GameConfig.load(GAMES_DIR / "gunhed" / "game.toml")
    assert "pce_fast_initial_scanline" not in config.core_options
    game = _native.Core(library, content, data / "system", config.core_options,
                        config.settle_frames, 1, 1, None, 0, "area", False, False)  # fmt: skip
    try:
        game.run_inputs(config.reset_inputs or [])
        game.start_recording(tmp_path / "rec.gthrec", config, "gunhed", None, "scripted",
                             "test", "CC0-1.0", 5)  # fmt: skip
        game.run_inputs([(0, 30), (1 << 7, 60), (1 << 0, 60)])  # right, then B (shot)
        assert game.native_frame().shape == (240, 256, 3)
        recording = game.finish_recording()
    finally:
        game.close()
    assert recording is not None

    out = tmp_path / "dump"
    dump.dump_replay(recording, 150, out, data, rom_dir=content.parent, core_path=library)
    info = dict(info_of(out))
    assert (info["width"], info["height"], info["firstLine"], info["rows"]) == (
        "256",
        "242",
        "14",
        "242",
    )
    assert info["coreOptions"] == "pce_fast_initial_scanline=0,pce_fast_last_scanline=241"
    assert info["console"] == "PC Engine", "a HuCard, not a CD"
    rows = pce_rows(out)
    assert rows.shape == (242, 16)
    on = (rows[:, 12] & 8) != 0
    assert on.any()
    assert np.array_equal(rows[on, 13], np.arange(on.sum()))
    assert decode_png((out / "screenshot.png").read_bytes()).shape == (242, 256, 3)

    framing = dump.FRAMING_OPTIONS["mednafen_pce_fast"]
    replay = _native.Replayer(recording, library, content, data / "system", 1, 1, None, 0,
                              "area", framing)  # fmt: skip
    try:
        assert not replay.compares_frames
        assert replay.run_to_end() == 150
        assert replay.native_frame().shape == (242, 256, 3)
    finally:
        replay.close()


def ppu_dir() -> Path:
    value = os.environ.get("GTH_PPU_DIR")
    if not value:
        pytest.skip("no ppu checkout (set GTH_PPU_DIR, docs/dump.md)")
    return Path(value)


def test_pce_test_rom_splits_where_ppus_check_expects(core, tmp_path: Path):
    """ppu's tools/dump/test/pce-test.s, against the values its check.py's `pce` mode
    expects of Mesen's dump (docs/dump.md, "Checks")."""
    test = ppu_dir() / "tools" / "dump" / "test"
    if not shutil.which("ca65") or not shutil.which("ld65"):
        pytest.skip("no ca65/ld65 (cc65) to assemble pce-test.s")
    library = core("gunhed")
    rom = tmp_path / "pce-test.pce"
    subprocess.run(["ca65", "-o", tmp_path / "pce.o", test / "pce-test.s"], check=True)
    subprocess.run(["ld65", "-C", test / "pce-test.cfg", "-o", rom, tmp_path / "pce.o"], check=True)
    out = tmp_path / "dump"
    dump.dump_rom(rom, "mednafen_pce_fast", 10, out, library.parent.parent,
                  core_options={}, core_path=library)  # fmt: skip
    info = dict(info_of(out))
    assert (info["width"], info["height"], info["firstLine"]) == ("256", "242", "14")
    vram = (out / "vram.bin").read_bytes()
    palette = (out / "palette.bin").read_bytes()
    sat = (out / "sat.bin").read_bytes()
    c = vram[0xE000]
    assert c >= 3, "the frame counter is running"
    assert vram[0xE000:0xE002] == bytes([c, c])
    # The raster handler writes this frame's counter here, after the display started.
    assert vram[0xE002:0xE004] == bytes([(c - 1) & 0xFF] * 2)
    vram_writes = np.frombuffer((out / "vram-writes.bin").read_bytes(), dtype="<u2").reshape(-1, 4)
    assert vram_writes[:, 2:].tolist() == [[0x7001, c << 8 | c]]
    assert vram[0xE004:0xE006] == bytes([c, c])
    assert palette[200:202] == bytes([c, 0])
    assert any(sat[0:8])
    # The raster handler sets colour 3 a byte at a time on displayed line 100 (VDC line 128),
    # and puts 7 back through another bank, which Mesen's log misses and the core's doesn't.
    writes = np.frombuffer((out / "palette-writes.bin").read_bytes(), dtype="<u2").reshape(-1, 4)
    assert palette[6:8] == bytes([7, 0])
    assert writes[:, [0, 2, 3]].tolist() == [
        [128, 3, c], [128, 3, 0x100 | c], [128, 3, 0x107], [128, 3, 7],
    ]  # fmt: skip
    assert (info["paletteWrites"], info["vramWrites"], info["perLine"]) == ("4", "1", "yes")
    rows = pce_rows(out)
    assert rows.shape == (242, 16)
    fixed = {0: 0x10DF, 1: 164, 4: 0xD9, 5: 0x0202, 6: 0x031F, 7: 0x1A02, 8: 0xDF, 9: 0x03,
             14: 0xD9, 15: 0x84}  # fmt: skip
    for field, value in fixed.items():
        assert (rows[:, field] == value).all(), field
    on = np.nonzero(rows[:, 12] & 8)[0]
    assert (on[0], len(on)) == (14, 224)
    assert (rows[on, 12] == 0x0B).all()
    # The raster handler's BXR = c + 12 and BYR = 0 reach line 100, which draws background row 1
    # as in Mesen. This core restarts the rows at each byte written to BYR, and the second lands
    # after line 100 is drawn: line 101 draws row 1 again, and the rest are a row behind Mesen's.
    line = np.arange(224)
    assert np.array_equal(rows[on, 13], line)
    assert np.array_equal(rows[on, 10], np.where(line >= 100, c + 12, c))
    assert np.array_equal(rows[on, 11], np.where(line >= 100, np.maximum(line - 100, 1), line + c))
    # The picture says so too: the background is 8-pixel checks, so it changes colour where
    # SCROLL_Y enters another row of tiles (column 200, above the sprites).
    column = decode_png((out / "screenshot.png").read_bytes())[on, 200]
    changes = np.flatnonzero((column[1:148] != column[:147]).any(axis=1)) + 1
    assert [y for y in changes.tolist() if y > 100] == [108, 116, 124, 132, 140]


def assert_equals_gpgx_dump(ours: Path, theirs: Path):
    """The dump ``ours`` against ppu's, which is the frame's end: ours with the writes since the
    display started, and the last line's registers."""
    assert (ours / "screenshot.png").read_bytes() == (theirs / "screenshot.png").read_bytes()
    writes = {"vram": "vram-writes", "cram": "palette-writes", "vsram": "vsram-writes"}
    for name, log in writes.items():
        words = np.frombuffer((ours / f"{name}.bin").read_bytes(), dtype=">u2").copy()
        rows = np.frombuffer((ours / f"{log}.bin").read_bytes(), dtype="<u2").reshape(-1, 4)
        for _, _, index, value in rows.tolist():
            words[index] = value
        assert words.tobytes() == (theirs / f"{name}.bin").read_bytes(), (ours.name, name)
    last = (ours / "line-registers.bin").read_bytes()[-64:]
    registers = np.frombuffer(last, dtype="<u2")[:24].astype(np.uint8).tobytes()
    assert registers == (theirs / "registers.bin").read_bytes(), ours.name


def upstream_state(state: bytes) -> bytes:
    """Our Genesis fork's ``state`` in upstream's format, all that ppu's script reads: it differs in
    the version, and in having nothing after the end, where ours has a counter that upstream's core
    doesn't load (docs/cores.md, "Forks")."""
    version = b"GENPLUS-GX 1.7."
    assert state.startswith(version + b"7")
    return version + b"6" + state[len(version) + 1 :]


def test_a_genesis_frame_equals_gpgx_dump_byte_for_byte(rom, core, tmp_path: Path):
    """A lightening-force recording's frames against ppu's gpgx-dump.sh, which dumps the
    frame's end, run from the recording's start state, saved raw from our fork (docs/dump.md,
    "Checks"). The first run builds ppu's upstream core, which takes minutes."""
    script = ppu_dir() / "tools" / "dump" / "gpgx-frame" / "gpgx-dump.sh"
    content, library = rom("lightening-force"), core("lightening-force")
    data = library.parent.parent
    config = _native.GameConfig.load(GAMES_DIR / "lightening-force" / "game.toml")
    start = 1 << 3  # the Start button (docs/actions.md)
    game = _native.Core(library, content, data / "system", config.core_options,
                        config.settle_frames, 1, 1, None, 0, "area", False, False)  # fmt: skip
    try:
        # Past the title into the first stage.
        game.run_inputs([(0, 400), (start, 5), (0, 200), (start, 5), (0, 200), (start, 5),
                         (0, 300), (start, 5), (0, 300), (start, 5), (0, 400)])  # fmt: skip
        state = tmp_path / "start.state"
        state.write_bytes(upstream_state(game.serialize()))
        game.unserialize(state.read_bytes())  # both cores run from the same state
        game.start_recording(tmp_path / "rec.gthrec", config, "lightening-force", None,
                             "scripted", "test", "CC0-1.0", 10)  # fmt: skip
        game.run_inputs([(0, 20)])
        recording = game.finish_recording()
    finally:
        game.close()
    assert recording is not None
    for frame in (1, 20):
        ours, theirs = tmp_path / f"ours{frame}", tmp_path / f"theirs{frame}"
        dump.dump_replay(recording, frame, ours, data, rom_dir=content.parent,
                         core_path=library)  # fmt: skip
        subprocess.run([script, content, state, str(frame), theirs], check=True)
        assert_equals_gpgx_dump(ours, theirs)


@pytest.mark.parametrize(
    ("start", "frames", "modes", "rendering"),
    [
        (120, (1, 9, 24), {"2M"}, True),  # the BIOS's logo: the ASIC draws
        (745, (1, 20, 60), {"1M", "2M"}, False),  # the disc's boot
        (3800, (1, 20), {"2M"}, False),  # stage 1
    ],
)
def test_a_sega_cd_frame_equals_gpgx_dump_byte_for_byte(
    start: int, frames: tuple[int, ...], modes: set[str], rendering: bool, rom, core,
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
):  # fmt: skip
    """robo-aleste's word RAM and ASIC state too, in both word RAM modes, from a raw state
    ``start`` frames after power-on as above."""
    script = ppu_dir() / "tools" / "dump" / "gpgx-frame" / "gpgx-dump.sh"
    content, library = rom("robo-aleste"), core("robo-aleste")
    data = library.parent.parent
    config = _native.GameConfig.load(GAMES_DIR / "robo-aleste" / "game.toml")
    missing = config.missing_bios(data / "system")
    if missing:
        pytest.skip(f"{missing} not in {data / 'system'} (docs/roms.md)")
    monkeypatch.setenv("PPU_DUMP_BIOS", str(data / "system" / "bios_CD_U.bin"))
    masks = [mask for mask, count in config.reset_inputs for _ in range(count)]
    game = _native.Core(library, content, data / "system", config.core_options,
                        config.settle_frames, 1, 1, None, 0, "area", False, False)  # fmt: skip
    try:
        game.run_inputs([(mask, 1) for mask in masks[:start]])
        state = tmp_path / "start.state"
        state.write_bytes(upstream_state(game.serialize()))
        game.unserialize(state.read_bytes())  # both cores run from the same state
        game.start_recording(tmp_path / "rec.gthrec", config, "robo-aleste", None,
                             "scripted", "test", "CC0-1.0", 10)  # fmt: skip
        game.run_inputs([(0, max(frames))])  # gpgx-dump.sh gives no input
        recording = game.finish_recording()
    finally:
        game.close()
    assert recording is not None
    seen, gron = set(), False
    for frame in frames:
        ours, theirs = tmp_path / f"ours{frame}", tmp_path / f"theirs{frame}"
        dump.dump_replay(recording, frame, ours, data, rom_dir=content.parent,
                         core_path=library)  # fmt: skip
        subprocess.run([script, content, state, str(frame), theirs], check=True)
        assert_equals_gpgx_dump(ours, theirs)
        for name in ("wordram.bin", "asic.bin"):
            assert (ours / name).read_bytes() == (theirs / name).read_bytes(), (frame, name)
        mode, stamps = struct.unpack_from(">2H", (ours / "asic.bin").read_bytes())
        seen.add("1M" if mode & 4 else "2M")
        gron |= bool(stamps & 0x8000)
    assert (seen, gron) == (modes, rendering)
