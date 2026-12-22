"""scripts/unpinned-cores.py, which tv.yml's `package` job asks whether the player can be
installed: the cores a lock pins no build of for a target."""

import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "unpinned-cores.py"
WINDOWS = "x86_64-pc-windows-msvc"

LOCK = """
build = "1"

[cores.a]
repo = "https://example.invalid/a"
commit = "0000000000000000000000000000000000000000"
library_version = "1"

[cores.a.artifacts]
{a}

[cores.b]
repo = "https://example.invalid/b"
commit = "1111111111111111111111111111111111111111"
library_version = "1"

[cores.b.artifacts]
x86_64-pc-windows-msvc = "22"
"""


def run(lock: Path, target: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), str(lock), target], capture_output=True, text=True
    )


def test_a_lock_with_every_hash_prints_nothing(tmp_path):
    lock = tmp_path / "cores.lock"
    lock.write_text(LOCK.format(a=f'{WINDOWS} = "11"\naarch64-apple-darwin = "33"'))
    done = run(lock, WINDOWS)
    assert (done.returncode, done.stdout) == (0, "\n")


def test_a_core_whose_pin_was_just_bumped_is_named(tmp_path):
    """After a pin bump the core's artifact table is empty, or holds other targets only."""
    lock = tmp_path / "cores.lock"
    for artifacts in ("", 'aarch64-apple-darwin = "33"'):
        lock.write_text(LOCK.format(a=artifacts))
        done = run(lock, WINDOWS)
        assert (done.returncode, done.stdout) == (0, "a\n")
    done = run(lock, "aarch64-apple-darwin")
    assert (done.returncode, done.stdout) == (0, "b\n")


def test_a_lock_that_cannot_be_read_is_an_error(tmp_path):
    assert run(tmp_path / "none.lock", WINDOWS).returncode == 2
    bad = tmp_path / "cores.lock"
    bad.write_text("not toml [")
    assert run(bad, WINDOWS).returncode == 2
