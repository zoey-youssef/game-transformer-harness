"""The test core and its game files, as plain functions: the `testcore_path` and
`testcore_data` fixtures (conftest.py) wrap them, and `upload_join.py` uses them outside
pytest, so this module imports no pytest."""

import json
import os
import subprocess
import sys
import zipfile
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
LIBRARY = {"win32": "gth_testcore.dll", "darwin": "libgth_testcore.dylib"}.get(
    sys.platform, "libgth_testcore.so"
)


def build_testcore() -> Path:
    """Builds the test core and returns its library. The same rule as
    gth_test_support::testcore_path: build with cargo and take the path from cargo's JSON
    messages, which works with any CARGO_TARGET_DIR. Cargo runs directly (not nested in
    `cargo run`), so no outer cargo holds the build lock on Windows."""
    cargo = os.environ.get("CARGO", "cargo")
    result = subprocess.run(
        [cargo, "build", "--locked", "-p", "gth-testcore", "--message-format=json"],
        cwd=ROOT,
        capture_output=True,
        encoding="utf-8",
        check=False,
    )
    assert result.returncode == 0, result.stderr
    for line in result.stdout.splitlines():
        message = json.loads(line) if line.startswith("{") else {}
        if message.get("reason") == "compiler-artifact":
            for file in message.get("filenames", []):
                if Path(file).name == LIBRARY:
                    return Path(file)
    raise AssertionError(f"cargo didn't report {LIBRARY}")


def numbered_sound(first: int, last: int) -> np.ndarray:
    """What the test core plays on its frames ``first`` to ``last`` (counted since its load or
    reset, from 1) with ``gth_testcore_sound = "on"`` (docs/libretro.md, "Test core"), as
    ``int16[samples, 2]``."""
    left = np.arange(800 * first, 800 * (last + 1)).astype(np.int16)  # wraps
    return np.stack([left, ~left], axis=1)


# games/testcore/game.toml's files: not ROMs, so tests write them.
TESTCORE_CONTENT = b"gth-testcore content: seeds the test core's PRNG\n"
TESTCORE_BIOS = b"gth-testcore stand-in BIOS: the test core reads none\n"


def write_testcore_files(root: Path) -> tuple[Path, Path]:
    """The files games/testcore/game.toml names, under ``root``: returns a data directory
    with the BIOS files and a ROM directory with the content (renamed, so it is found by
    SHA-1) and parent set."""
    roms = root / "roms" / "sub"
    roms.mkdir(parents=True)
    (roms / "renamed.gthc").write_bytes(TESTCORE_CONTENT)
    with zipfile.ZipFile(roms / "gth_testcore_parent.zip", "w", zipfile.ZIP_DEFLATED) as parent:
        parent.writestr("parent.bin", TESTCORE_BIOS)
    system = root / "data" / "system"
    (system / "gth").mkdir(parents=True)
    (system / "gth_testcore_bios.bin").write_bytes(TESTCORE_BIOS)
    with zipfile.ZipFile(system / "gth" / "gth_testcore_bios.zip", "w") as bios:
        bios.writestr("bios.bin", TESTCORE_BIOS)
    return root / "data", root / "roms"
