"""``gth dump`` (docs/dump.md): one frame's video memory, registers and screenshot in ppu's dump
formats, from a recording (replayed to the frame), a ROM run from power-on with no input, or a
per-frame scan of a recording for picking frames.

Pure Python over `_native.Replayer` and `_native.Core` (a dump's ``source``, either):
`memory(id)` reads our Genesis Plus GX and PCE Fast forks' private memory ids
(docs/libretro.md, "Private memory ids"), `native_frame()` the core's frame at its own size and
`option(key)` a core option's value. The system is told by which ids the core answers.
"""

from __future__ import annotations

import argparse
import csv
import os
import struct
import sys
import tomllib
import zlib
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import numpy.typing as npt

from gtharness import _native, cores
from gtharness._args import add_core_path, add_data_dir, add_rom_dir
from gtharness.env import core_library, find_content
from gtharness.errors import ConfigError, HarnessError

# Memory ids (docs/libretro.md, "Private memory ids").
VIDEO_RAM = 3
GENESIS_REG = 0x4754_0010
GENESIS_CRAM = 0x4754_0011
GENESIS_VSRAM = 0x4754_0012
SCD_REGS = 0x4754_001A
PCE_SAT = 0x4754_0020
PCE_PALETTE = 0x4754_0021
PCE_REGISTERS = 0x4754_0022

GENESIS = "Genesis"
SEGA_CD = "Sega CD"
PCE = "PC Engine"

PCE_FIRST_LINE = 14
"""The VDC line (pce_fast's ``frame_counter``) of the core's output row 0 when its initial
scanline option is 0: Mesen's first output line too."""
PCE_INITIAL_SCANLINE_KEYS = ("pce_fast_initial_scanline", "gth_testcore_initial_scanline")
"""Where the first output row's offset from `PCE_FIRST_LINE` comes from: PCE Fast's option,
or the test core's stand-in."""
PCE_ROW_FIELDS = 16
"""Fields (u16) per ``registers.bin`` row, as ppu's Mesen dumps."""
FRAMING_OPTIONS: dict[str, dict[str, str]] = {
    "mednafen_pce_fast": {"pce_fast_initial_scanline": "0", "pce_fast_last_scanline": "241"},
    "gth_testcore": {"gth_testcore_initial_scanline": "0"},
}
"""Core options every dump sets, by core (docs/dump.md, "PC Engine framing"): Mesen's 242 rows
from VDC line 14, so rows line up with ppu's Mesen dumps. A replay sets them over the
recording's own; they change only the output frame, so its checks still compare the RAM."""
DUMP_FILES = (
    "vram.bin",
    "cram.bin",
    "vsram.bin",
    "palette.bin",
    "sat.bin",
    "registers.bin",
    "screenshot.png",
    "info.txt",
)
"""Every file a dump may write: a dump into a reused directory removes the ones it doesn't."""

SCAN_COLUMNS = (
    "frame",
    "width",
    "height",
    "sprites",
    "h40",
    "hscroll_mode",
    "window",
    "hint",
    "wordram_mode",
    "gron",
)
"""``--scan``'s CSV header; a cell that doesn't apply to the system is empty."""


@dataclass
class Dump:
    """One frame's files (name to bytes) and ``info.txt``'s keys, in order."""

    files: dict[str, bytes]
    info: dict[str, str]
    warnings: list[str] = field(default_factory=list)

    def write(self, out: Path) -> None:
        """Writes the files and info.txt to ``out``, removing an earlier dump's other files;
        `ConfigError` when it can't."""
        lines = [f"{key}={value}" for key, value in self.info.items()]
        lines += [f"warning={warning}" for warning in self.warnings]
        try:
            out.mkdir(parents=True, exist_ok=True)
            for name in DUMP_FILES:
                if name not in self.files:
                    (out / name).unlink(missing_ok=True)
            for name, data in self.files.items():
                (out / name).write_bytes(data)
            (out / "info.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
        except OSError as error:
            raise ConfigError(f"cannot write {out}: {error}") from error


def system_of(source: Any) -> str:
    """`GENESIS`, `SEGA_CD` or `PCE`, by which memory ids the core answers; `ConfigError`
    when it answers neither's (not one of our forks)."""
    if source.memory(GENESIS_REG) is not None:
        return SEGA_CD if source.memory(SCD_REGS) is not None else GENESIS
    if source.memory(PCE_REGISTERS) is not None:
        return PCE
    raise ConfigError(
        "the core exposes neither the Genesis nor the PCE video memory ids: gth dump needs our"
        " genesis_plus_gx or mednafen_pce_fast fork (docs/libretro.md, 'Private memory ids')"
    )


def _area(source: Any, id: int, size: int) -> bytes:
    data = source.memory(id)
    if data is None or len(data) != size:
        got = "none" if data is None else f"{len(data)} bytes"
        raise ConfigError(f"memory id {id:#x}: expected {size} bytes, got {got}")
    return data


def _words(data: bytes) -> npt.NDArray[np.uint16]:
    """Host-order (little-endian on every harness platform) u16 words."""
    return np.frombuffer(data, dtype="<u2")


def png(rgb: npt.NDArray[np.uint8]) -> bytes:
    """An 8-bit RGB PNG of ``rgb`` (height x width x 3): filter 0 on every row and zlib at
    level 9, as ppu's gpgx-frame writes it, so the same pixels give the same bytes."""
    height, width, _ = rgb.shape
    raw = np.zeros((height, width * 3 + 1), dtype=np.uint8)
    raw[:, 1:] = rgb.reshape(height, width * 3)

    def chunk(kind: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(kind + data) & 0xFFFF_FFFF
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", crc)

    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(raw.tobytes(), 9))
        + chunk(b"IEND", b"")
    )


# ---- Genesis ----------------------------------------------------------------------------------


def cram_to_bus(packed: npt.NDArray[np.uint16]) -> npt.NDArray[np.uint16]:
    """Genesis Plus GX's packed CRAM (``BBBGGGRRR``) as the VDP's bus words
    (``0000BBB0GGG0RRR0``)."""
    p = packed.astype(np.uint16)
    return ((p & 0x1C0) << 3) | ((p & 0x38) << 2) | ((p & 7) << 1)


def genesis_files(source: Any) -> dict[str, bytes]:
    """ppu genesis.md's files: VRAM in VDP address order, CRAM as bus words and VSRAM as
    stored (unmasked: genesis-savestate.rkt's output), both big-endian, and registers 0-23."""
    vram = _words(_area(source, VIDEO_RAM, 0x10000))
    cram = cram_to_bus(_words(_area(source, GENESIS_CRAM, 128)))
    vsram = _words(_area(source, GENESIS_VSRAM, 80))
    reg = _area(source, GENESIS_REG, 32)
    return {
        "vram.bin": vram.astype(">u2").tobytes(),
        "cram.bin": cram.astype(">u2").tobytes(),
        "vsram.bin": vsram.astype(">u2").tobytes(),
        "registers.bin": bytes(reg[:24]),
    }


def genesis_sprites(vram_be: bytes, reg: bytes) -> int:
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


def genesis_window(reg: bytes) -> bool:
    """Whether registers 17 and 18 put a window on screen: a non-zero position, or the
    window to the right of or below position 0 (the whole screen)."""
    return any(reg[r] & 0x1F or reg[r] & 0x80 for r in (17, 18))


# ---- PC Engine ---------------------------------------------------------------------------------


def pce_first_line(source: Any) -> int:
    """The VDC line of the core's output row 0: `PCE_FIRST_LINE` plus the initial scanline
    option's value."""
    for key in PCE_INITIAL_SCANLINE_KEYS:
        value = source.option(key)
        if value is not None:
            try:
                return PCE_FIRST_LINE + int(value)
            except ValueError as error:
                raise ConfigError(f"core option {key} = {value!r} isn't a line number") from error
    raise ConfigError(f"the core has none of the options {', '.join(PCE_INITIAL_SCANLINE_KEYS)}")


def pce_rows(registers: bytes, first_line: int, height: int) -> npt.NDArray[np.uint16]:
    """``registers.bin``'s rows (ppu README, "PC Engine"), one per output line from VDC line
    ``first_line``, all from the frame-end registers (``perLine=no``): ``SCROLL_X/Y`` and
    ``LINE`` are derived for an unsplit frame, and ``MWR_LATCHED`` is ``MWR``."""
    vdc = _words(registers[:40])
    cr = int(vdc[0x05])
    cr &= ~0x0700
    if (cr >> 4) & 3 == 3:
        cr = (cr & ~0x30) | 0x20
    bxr, byr, mwr, vsr, vdr = (int(vdc[r]) for r in (0x07, 0x08, 0x09, 0x0C, 0x0D))
    vce_cr = registers[0x2A] & 0x87
    start = ((vsr >> 8) & 0xFF) + (vsr & 0x1F)
    end = start + (vdr & 0x1FF) + 1
    flags = (cr >> 7) & 1 | ((cr >> 6) & 1) << 1 | (0 if cr & 0xC0 else 4)
    rows = np.zeros((height, PCE_ROW_FIELDS), dtype=np.uint16)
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


def pce_files(source: Any, height: int) -> tuple[dict[str, bytes], int]:
    """ppu's PC Engine files (little-endian words, as the cores keep them) and the first
    output row's VDC line."""
    registers = _area(source, PCE_REGISTERS, 48)
    first_line = pce_first_line(source)
    files = {
        "vram.bin": _area(source, VIDEO_RAM, 0x10000),
        "palette.bin": _area(source, PCE_PALETTE, 1024),
        "sat.bin": _area(source, PCE_SAT, 512),
        "registers.bin": pce_rows(registers, first_line, height).astype("<u2").tobytes(),
    }
    return files, first_line


def pce_sprites(sat: bytes, registers: bytes) -> int:
    """SAT sprites whose box overlaps the display: 64 off the top and 32 off the left in the
    VDC's coordinates, as high as the display (VDR + 1 lines) and as wide as HDR's."""
    vdc = _words(registers[:40])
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


# ---- Dumps --------------------------------------------------------------------------------------


def dump_frame(source: Any, frame: int, core: dict[str, str]) -> Dump:
    """The current frame's dump from ``source``; ``core`` is info.txt's core keys."""
    system = system_of(source)
    rgb = source.native_frame()
    height, width, _ = rgb.shape
    info = {"console": system, **core, "frame": str(frame), "width": str(width)}
    info["height"] = str(height)
    if system == PCE:
        files, first_line = pce_files(source, height)
        info |= {
            "firstLine": str(first_line),
            "rows": str(height),
            "rowBytes": str(2 * PCE_ROW_FIELDS),
        }
    else:
        files = genesis_files(source)
    info["perLine"] = "no"
    files["screenshot.png"] = png(rgb)
    dump = Dump(files, info)
    if system == SEGA_CD:
        dump.warnings.append("Mega-CD word RAM and ASIC state aren't dumped yet (CD2)")
    return dump


def scan_row(source: Any, frame: int) -> dict[str, str]:
    """One ``--scan`` row: the frame's counters, empty where they don't apply."""
    system = system_of(source)
    height, width, _ = source.native_frame().shape
    row = dict.fromkeys(SCAN_COLUMNS, "")
    row |= {"frame": str(frame), "width": str(width), "height": str(height)}
    if system == PCE:
        registers = _area(source, PCE_REGISTERS, 48)
        cr = int(_words(registers[:40])[0x05])
        row["sprites"] = str(pce_sprites(_area(source, PCE_SAT, 512), registers))
        row["hint"] = str((cr >> 2) & 1)
        return row
    reg = _area(source, GENESIS_REG, 32)
    vram = genesis_files(source)["vram.bin"]
    row |= {
        "sprites": str(genesis_sprites(vram, reg)),
        "h40": str(int(bool(reg[12] & 0x81))),
        "hscroll_mode": str(reg[11] & 3),
        "window": str(int(genesis_window(reg))),
        "hint": str((reg[0] >> 4) & 1),
    }
    scd = source.memory(SCD_REGS)
    if scd is not None:
        words = _words(scd)
        row["wordram_mode"] = str((int(words[1]) >> 2) & 1)
        row["gron"] = str((int(words[0x2C]) >> 15) & 1)
    return row


def _recording_meta(recording: Path) -> dict[str, Any]:
    try:
        return tomllib.loads((recording / _native.META_TOML).read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as error:
        raise ConfigError(f"{recording}: cannot read meta.toml: {error}") from error


def open_replay(
    recording: str | os.PathLike[str],
    data_dir: str | os.PathLike[str],
    *,
    rom_dir: str | os.PathLike[str] | None = None,
    core_path: str | os.PathLike[str] | None = None,
) -> tuple[_native.Replayer, dict[str, str]]:
    """A replayer of ``recording`` (its content found by SHA-1 under ``rom_dir``, its core in
    ``data_dir/cores/`` or at ``core_path``) with the core's `FRAMING_OPTIONS` set over the
    recording's, and info.txt's core keys from its meta.toml. Close it (one core per
    process)."""
    path = Path(recording)
    meta = _recording_meta(path)
    try:
        config = _native.GameConfig.parse(
            (path / _native.GAME_TOML).read_text(encoding="utf-8"), str(path / _native.GAME_TOML)
        )
    except OSError as error:
        raise ConfigError(f"{path}: cannot read game.toml: {error}") from error
    game_id = meta.get("game_id", path.name)
    content = find_content(config, game_id, rom_dir) if "content" in meta else None
    data = Path(data_dir)
    library = Path(core_path) if core_path else core_library(data, config.core)
    options = FRAMING_OPTIONS.get(config.core, {})
    # Everything that can fail goes before the replayer, which holds the process's core.
    core = meta.get("core", {})
    # A given --core-path is judged on its own: the recording's pin says nothing about it.
    pin = (None if core_path else core.get("lock", {}).get("commit")) or _pin(config.core, library)
    info = {
        "core": str(core.get("name", config.core)),
        "libraryVersion": str(core.get("library_version", "")),
        "pin": str(pin),
        "recording": str(path),
        "coreOptions": _options_text(options),
    }
    replay = _native.Replayer(
        path, library, content, data / "system", 1, 1, None, 0, "area", options
    )
    return replay, info


def _options_text(options: dict[str, str]) -> str:
    """info.txt's ``coreOptions``: ``key=value`` pairs by key, comma-separated."""
    return ",".join(f"{key}={options[key]}" for key in sorted(options))


def _pin(core_name: str, library: Path) -> str:
    """The checkout's cores.lock commit for ``core_name`` if ``library`` is the build it pins
    for this platform, else ``unpinned``."""
    lock = _native.CoresLock.load(cores.LOCK)
    if core_name in lock.names and lock.pins(core_name, cores.TARGET, library):
        return lock.core(core_name)["commit"]
    return "unpinned"


def dump_replay(
    recording: str | os.PathLike[str],
    frame: int,
    out: str | os.PathLike[str],
    data_dir: str | os.PathLike[str],
    *,
    rom_dir: str | os.PathLike[str] | None = None,
    core_path: str | os.PathLike[str] | None = None,
) -> Dump:
    """Replays ``recording`` to ``frame`` (1 = the first frame after its start state) and
    writes the frame's dump to ``out``."""
    replay, info = open_replay(recording, data_dir, rom_dir=rom_dir, core_path=core_path)
    try:
        if frame < 1 or frame > replay.frames:
            raise ConfigError(
                f"{recording}: frame {frame} isn't in the recording's 1 to {replay.frames}"
            )
        replay.run_to(frame)
        dump = dump_frame(replay, frame, info)
    finally:
        replay.close()
    dump.write(Path(out))
    return dump


def dump_rom(
    rom: str | os.PathLike[str],
    core_name: str,
    frames: int,
    out: str | os.PathLike[str],
    data_dir: str | os.PathLike[str],
    *,
    core_options: dict[str, str],
    core_path: str | os.PathLike[str] | None = None,
) -> Dump:
    """Runs ``rom`` from power-on for ``frames`` frames with no input and writes the last
    frame's dump to ``out``: for ppu's free test ROMs. ``core_options`` are set over the
    core's `FRAMING_OPTIONS`."""
    if frames < 1:
        raise ConfigError(f"--frames must be at least 1, not {frames}")
    if not Path(rom).is_file():
        raise ConfigError(f"no such ROM: {rom}")
    data = Path(data_dir)
    library = Path(core_path) if core_path else core_library(data, core_name)
    options = FRAMING_OPTIONS.get(core_name, {}) | core_options
    pin = _pin(core_name, library)
    core = _native.Core(
        library, rom, data / "system", options, 0, 1, 1, None, 0, "area", False, False
    )
    try:
        core.run_inputs([(0, frames)])
        info = {
            "core": core_name,
            "libraryVersion": core.system_info()["library_version"],
            "pin": pin,
            "rom": str(rom),
            "coreOptions": _options_text(options),
        }
        dump = dump_frame(core, frames, info)
    finally:
        core.close()
    dump.write(Path(out))
    return dump


def scan(
    recording: str | os.PathLike[str],
    out: str | os.PathLike[str],
    data_dir: str | os.PathLike[str],
    *,
    rom_dir: str | os.PathLike[str] | None = None,
    core_path: str | os.PathLike[str] | None = None,
) -> int:
    """Replays all of ``recording`` and writes one `SCAN_COLUMNS` row per frame to the CSV
    ``out``; returns the number of rows."""
    replay, _ = open_replay(recording, data_dir, rom_dir=rom_dir, core_path=core_path)
    try:
        rows = _scan_rows(replay)
        with open(out, "w", newline="", encoding="utf-8") as file:
            writer = csv.DictWriter(file, SCAN_COLUMNS)
            writer.writeheader()
            count = 0
            for row in rows:
                writer.writerow(row)
                count += 1
    except OSError as error:
        raise ConfigError(f"cannot write {out}: {error}") from error
    finally:
        replay.close()
    return count


def _scan_rows(replay: _native.Replayer) -> Iterable[dict[str, str]]:
    for frame in range(1, replay.frames + 1):
        replay.run_to(frame)
        yield scan_row(replay, frame)


# ---- Command line -------------------------------------------------------------------------------


def _core_option(text: str) -> tuple[str, str]:
    key, sep, value = text.partition("=")
    if not sep or not key:
        raise argparse.ArgumentTypeError(f"expected KEY=VALUE, not {text!r}")
    return key, value


def add_parser(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Adds ``gth dump`` to the ``gth`` command line."""
    parser = commands.add_parser(
        "dump",
        help="write a frame's video memory and screenshot in ppu's dump formats",
        description="Writes one frame's VRAM, palette, sprite table, registers, screenshot.png "
        "and info.txt to OUT in ppu's dump formats (docs/dump.md): from RECORDING replayed to "
        "--frame, or from --rom run with no input for --frames. With --scan, writes a CSV of "
        "per-frame counters of RECORDING to OUT instead. Needs our genesis_plus_gx or "
        "mednafen_pce_fast fork. Exit status: 0 when written, 2 on a usage, config or replay "
        "error.",
    )
    add_data_dir(parser, "data directory (cores/ and system/)")
    parser.add_argument("recording", type=Path, nargs="?", metavar="RECORDING")
    parser.add_argument("--out", type=Path, required=True, help="output directory or CSV file")
    what = parser.add_mutually_exclusive_group(required=True)
    what.add_argument("--frame", type=int, help="the recording's frame to dump, from 1")
    what.add_argument("--scan", action="store_true", help="write per-frame counters as CSV")
    what.add_argument("--rom", type=Path, help="run this ROM from power-on instead")
    parser.add_argument("--core", help="with --rom: the core's name, e.g. genesis_plus_gx")
    parser.add_argument("--frames", type=int, help="with --rom: frames to run")
    parser.add_argument(
        "--core-option",
        type=_core_option,
        action="append",
        default=[],
        metavar="KEY=VALUE",
        help="with --rom: a core option (repeatable)",
    )
    add_rom_dir(parser)
    add_core_path(parser)


def main(args: argparse.Namespace) -> int:
    """Runs ``gth dump``; returns its exit status."""
    try:
        if args.rom is not None:
            if args.recording is not None or args.core is None or args.frames is None:
                raise ConfigError("--rom takes --core and --frames, and no RECORDING")
            dump = dump_rom(
                args.rom,
                args.core,
                args.frames,
                args.out,
                args.data_dir,
                core_options=dict(args.core_option),
                core_path=args.core_path,
            )
        else:
            if args.recording is None:
                raise ConfigError("--frame and --scan take a RECORDING")
            if args.core is not None or args.frames is not None or args.core_option:
                raise ConfigError("--core, --frames and --core-option are for --rom")
            common = {"rom_dir": args.rom_dir, "core_path": args.core_path}
            if args.scan:
                rows = scan(args.recording, args.out, args.data_dir, **common)
                print(f"Wrote {rows} frames to {args.out}")
                return 0
            dump = dump_replay(args.recording, args.frame, args.out, args.data_dir, **common)
    except HarnessError as error:
        print(f"gth dump: {error}", file=sys.stderr)
        return 2
    for warning in dump.warnings:
        print(f"gth dump: warning: {warning}", file=sys.stderr)
    info = dump.info
    print(f"Wrote {', '.join(dump.files)} and info.txt ({info['width']} x {info['height']})")
    print(f"  to {args.out}")
    return 0
