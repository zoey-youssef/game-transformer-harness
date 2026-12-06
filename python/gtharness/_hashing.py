"""Hashing a file without reading it whole into memory."""

from __future__ import annotations

import hashlib
import os


def file_hexdigest(path: str | os.PathLike[str], algorithm: str) -> str:
    """The lowercase hex digest of the file at ``path`` under ``algorithm`` (a `hashlib`
    name, e.g. ``"sha1"`` or ``"sha256"``), read in blocks."""
    with open(path, "rb") as file:
        return hashlib.file_digest(file, algorithm).hexdigest()
