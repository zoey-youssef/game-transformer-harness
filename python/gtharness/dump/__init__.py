"""``gth dump`` (docs/dump.md): one frame's video memory, registers and screenshot as files, from
a recording (replayed to the frame), a ROM run from power-on with no input, or a per-frame scan of
a recording for picking frames.

Pure Python over `_native.Replayer` and `_native.Core` (a dump's ``source``, either):
`memory(id)` reads our core forks' private memory ids (docs/libretro.md, "Private memory ids"),
`native_frame()` the core's frame at its own size and `option(key)` a core option's value. Each
system is a module that defines a `system.System`, listed in `table.SYSTEMS`; this one has what
they share.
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
from gtharness.dump.system import Source, System
from gtharness.dump.table import DUMP_FILES, FRAMING_OPTIONS, SCAN_COLUMNS, system_of
from gtharness.env import core_library, find_content
from gtharness.errors import ConfigError, HarnessError

FORMAT_VERSION = 2
"""``info.txt``'s ``formatVersion``. Readers outside this repo (ppu) check it: raise it when a
file or key that exists already changes its meaning, layout or size, or goes away, and when a
system's dumps gain a file. New systems and keys don't raise it (docs/dump.md, "Format
version")."""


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


def png(rgb: npt.NDArray[np.uint8]) -> bytes:
    """An 8-bit RGB PNG of ``rgb`` (height x width x 3): filter 0 on every row and zlib at
    level 9, so the same pixels give the same bytes."""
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


# ---- Dumps --------------------------------------------------------------------------------------


def dump_frame(source: Source, frame: int, core: dict[str, str]) -> Dump:
    """The current frame's dump from ``source``; ``core`` is info.txt's core keys."""
    system = system_of(source)
    rgb = source.native_frame()
    height, width, _ = rgb.shape
    memory = system.read(source, height)
    info = {
        "formatVersion": str(FORMAT_VERSION),
        "console": system.name,
        **core,
        "pictureOptions": _options_text(_picture_options(source, system)),
        "frame": str(frame),
        "width": str(width),
        "height": str(height),
        **memory.info,
        "perLine": "yes" if memory.per_line else "no",
    }
    return Dump({**memory.files, "screenshot.png": png(rgb)}, info, memory.warnings)


def _picture_options(source: Source, system: System) -> dict[str, str]:
    """The values the frame was drawn with of the system's options that change its picture."""
    values = {key: source.option(key) for key in system.picture_options}
    return {key: value for key, value in values.items() if value is not None}


def scan_row(source: Source, frame: int) -> dict[str, str]:
    """One ``--scan`` row: the frame's counters, empty where they don't apply."""
    height, width, _ = source.native_frame().shape
    row = dict.fromkeys(SCAN_COLUMNS, "")
    row |= {"frame": str(frame), "width": str(width), "height": str(height)}
    return row | system_of(source).scan(source)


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
    """info.txt's ``coreOptions`` and ``pictureOptions``: ``key=value`` by key, comma-separated."""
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
        help="write a frame's video memory, registers and screenshot",
        description="Writes one frame's VRAM, palette, sprite table, registers, screenshot.png "
        "and info.txt to OUT (formats: docs/dump.md): from RECORDING replayed to --frame, or from "
        "--rom run with no input for --frames. With --scan, writes a CSV of per-frame counters "
        "of RECORDING to OUT instead. Needs one of our core forks that docs/dump.md lists. Exit "
        "status: 0 when written, 2 on a usage, config or replay error.",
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
