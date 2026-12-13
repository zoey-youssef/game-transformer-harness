"""Compiles and runs `gth_line_log_test.c`: the line log's C header at its limits. The core forks
include the same file (docs/libretro.md, "The line log"), and the test core doesn't run it."""

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def test_the_line_log_header_keeps_its_bounds(tmp_path: Path):
    compiler = shutil.which("cc") or shutil.which("gcc")
    if compiler is None and sys.platform == "win32":
        pytest.skip("no C compiler on PATH")
    assert compiler, "no C compiler, which cargo needs to link too"
    program = tmp_path / "gth_line_log_test.exe"
    subprocess.run(
        [compiler, "-std=c99", "-O2", "-Wall", "-Wextra", "-Werror",
         "-I", ROOT / "crates" / "gth-libretro-sys" / "include",
         "-o", program, Path(__file__).with_name("gth_line_log_test.c")],
        check=True,
    )  # fmt: skip
    ran = subprocess.run([program], capture_output=True, text=True)
    assert ran.returncode == 0, ran.stdout
