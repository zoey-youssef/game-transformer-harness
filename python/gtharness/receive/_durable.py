"""Writes and renames that survive a power cut: the inbox's records and the receiver's
credentials."""

from __future__ import annotations

import os
import secrets
from pathlib import Path


def _sync_dirs(*directories: Path) -> None:
    """Syncs each directory (POSIX), so the renames into or out of it survive a power cut."""
    if os.name != "posix":
        return
    for path in dict.fromkeys(directories):
        descriptor = os.open(path, os.O_RDONLY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)


def _write_durably(path: Path, data: bytes, mode: int = 0o644) -> None:
    """Writes ``path`` whole or not at all: a temporary file beside it, fsync, rename, then
    the directory synced (POSIX) so the rename survives a power cut."""
    temporary = path.with_name(f".{path.name}.{secrets.token_hex(8)}.tmp")
    try:
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
        with os.fdopen(descriptor, "wb") as file:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
    _sync_dirs(path.parent)
