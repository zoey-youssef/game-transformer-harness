"""Checks that the receiver's image (docker/receiver) holds nothing that must stay private
or out of a public repo: no ROM or BIOS file, core, recording, key, token or address of
someone's network. CI's `receiver-image` job runs it on every file of the image:

    docker export <container> | python tests/image_files.py GAMES_DIR

GAMES_DIR is the checkout's games/, whose game.toml files give the SHA-1 of every ROM and BIOS
file a game needs. Exit status: 0 if nothing was found, 1 otherwise, each finding on a line."""

from __future__ import annotations

import hashlib
import re
import sys
import tarfile
import tomllib
from pathlib import Path, PurePosixPath
from typing import IO, Any

GAME_FILES = frozenset(
    [
        ".7z",
        ".bin",
        ".chd",
        ".cue",
        ".gen",
        ".gthc",
        ".inp",
        ".iso",
        ".nes",
        ".pce",
        ".sfc",
        ".smc",
        ".smd",
        ".state",
        ".zip",
    ]
)
"""What ROMs, BIOS files, disc images, MAME inputs and savestates end in (.gitignore's list)."""

SECRET_NAMES = frozenset(["pairing.json", "key.pem", "token", ".env", "id_ed25519", "id_rsa"])

UBUNTUS = {
    # The keys GnuTLS tests itself with, which are in its source.
    "usr/lib/x86_64-linux-gnu/libgnutls.so.30.37.1": (
        "ddbae2995750875c07bc218d12a062d73f8250678f54dedda7e9be5068781c98"
    ),
    # A list of shells.
    "var/lib/shells.state": "76d76e1be9b95bf126b60928151bc4c9e11b8a4f66697be0e02aa03d076d348a",
}
"""Files of the pinned Ubuntu image that only look like something private, by their SHA-256: with
any other content they are findings again. Look at them anew when the base image moves."""

CORE = re.compile(r"_libretro\.(so|dll|dylib)$|gth_testcore\.(so|dll|dylib)$")

KEY = re.compile(rb"-----BEGIN [A-Z ]*PRIVATE KEY-----\s+[A-Za-z0-9+/=]{32}")

ADDRESS = re.compile(
    rb"(?<![\d.])(?:10\.\d+|192\.168|172\.(?:1[6-9]|2\d|3[01])|100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7]))"
    rb"\.\d+\.\d+(?![\d.]|/\d)"
)
"""An address on a private network or a tailnet, but not a whole network (10.0.0.0/8)."""

OURS = re.compile(
    r"^usr/share/gth/|/site-packages/(gtharness|game_transformer_harness-[^/]+\.dist-info)/"
)
"""The files made from this repo (README.md is in the package's metadata): the only ones an address
could come from."""


def game_hashes(games: Path) -> frozenset[str]:
    """Every SHA-1 that a game.toml under ``games`` names, wherever in it."""
    found = set()

    def look(value: Any) -> None:
        if isinstance(value, dict):
            if isinstance(value.get("sha1"), str):
                found.add(value["sha1"].lower())
            for inner in value.values():
                look(inner)
        elif isinstance(value, list):
            for inner in value:
                look(inner)

    for path in games.glob("*/game.toml"):
        look(tomllib.loads(path.read_text(encoding="utf-8")))
    return frozenset(found)


def findings(image: IO[bytes], hashes: frozenset[str]) -> tuple[list[str], int]:
    """What is wrong in ``image``, a tar stream of its files, and how many files it has."""
    found = []
    count = 0
    with tarfile.open(fileobj=image, mode="r|") as archive:
        for member in archive:
            name = member.name.removeprefix("./")
            path = PurePosixPath(name)
            if ".gthrec" in name:
                found.append(f"{name}: a recording")
            if not member.isfile():
                continue
            count += 1
            file = archive.extractfile(member)
            assert file is not None
            data = file.read()
            if UBUNTUS.get(name) == hashlib.sha256(data).hexdigest():
                continue
            if path.suffix.lower() in GAME_FILES:
                found.append(f"{name}: a game file, by its name")
            if CORE.search(path.name):
                found.append(f"{name}: a core")
            if path.name in SECRET_NAMES:
                found.append(f"{name}: a secret, by its name")
            if hashlib.sha1(data).hexdigest() in hashes:
                found.append(f"{name}: a game's file, by its SHA-1")
            if KEY.search(data):
                found.append(f"{name}: a private key")
            if OURS.search(name) and (address := ADDRESS.search(data)):
                found.append(f"{name}: a private address, {address.group().decode()}")
    return found, count


def main() -> int:
    hashes = game_hashes(Path(sys.argv[1]))
    found, count = findings(sys.stdin.buffer, hashes)
    for line in found:
        print(line)
    print(f"image-files: {count} files checked against {len(hashes)} hashes, {len(found)} findings")
    # Nothing to check is no pass: a failed export, or the wrong directory.
    return 1 if found or count < 1000 or not hashes else 0


if __name__ == "__main__":
    sys.exit(main())
