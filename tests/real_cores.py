"""Where the tests that run a real core without a user's ROM find it (docs/testing.md, "Core
tests")."""

import os
from pathlib import Path
from typing import NoReturn

import pytest

from gtharness import _native, cores
from gtharness.env import core_library

DATA_DIR = Path(__file__).resolve().parent.parent / "data"


def missing(what: str) -> NoReturn:
    """Skips, but fails where CI asked for these tests: a skip there would pass unnoticed."""
    if os.environ.get("GTH_CORES_DIR"):
        pytest.fail(what)
    pytest.skip(what)


def find_core(name: str) -> Path:
    """The core in GTH_CORES_DIR, a directory of fresh builds, where one that is missing fails, as
    CI does; else the pinned one in data/cores/, skipping the test without it."""
    fresh = os.environ.get("GTH_CORES_DIR")
    if fresh:
        path = Path(fresh).resolve() / _native.library_file(name, cores.TARGET)
        if not path.is_file():
            missing(f"no {path.name} in GTH_CORES_DIR")
        return path
    path = core_library(DATA_DIR, name)
    if not path.is_file():
        missing(f"no {path.name} in {path.parent} (gth cores fetch, docs/cores.md)")
    if not _native.CoresLock.load(cores.LOCK).pins(name, cores.TARGET, path):
        missing(f"{path} isn't the build cores.lock pins (gth cores fetch)")
    return path
