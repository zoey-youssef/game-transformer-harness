"""Helpers for tests that record (pytest's `pythonpath` has `tests/`, docs/testing.md)."""

from pathlib import Path

from gtharness.record import Record


def record(directory: Path, checks_every: int = 60) -> Record:
    """What `RetroEnv` needs to record scripted random play into ``directory``."""
    return Record(
        directory=directory,
        recorder="scripted",
        player="random",
        license="CC0-1.0",
        checks_every=checks_every,
    )
