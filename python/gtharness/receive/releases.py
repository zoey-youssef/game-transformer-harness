"""The releases folder (docs/upload.md, "App releases"): the app builds ``gth receive publish``
put there. The receiver only reads it."""

from __future__ import annotations

import json
import re
import sys
import threading
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from gtharness import _native
from gtharness._hashing import file_hexdigest
from gtharness.errors import ConfigError, HarnessError

RELEASE_VERSION = 1
"""``release.json``'s format."""

_GAME = re.compile(r"assets/games/([a-z0-9][a-z0-9-]*)/game\.toml")
_HEX64 = re.compile(r"[0-9a-f]{64}")
_VERSION_NAME = re.compile(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)")


def version_code(name: str) -> int:
    """The versionCode of a MAJOR.MINOR.PATCH version, by ``android/app/build.gradle.kts``'s
    rule (``versionCodeOf``)."""
    found = _VERSION_NAME.fullmatch(name)
    major, minor, patch = (int(part) for part in found.groups()) if found else (0, 0, 0)
    code = major * 1_000_000 + minor * 1_000 + patch
    if major >= 2000 or minor >= 1000 or patch >= 1000 or code < 1:
        raise ConfigError(
            f"version {name!r}: expected MAJOR.MINOR.PATCH above 0.0.0, MAJOR < 2000, MINOR and"
            " PATCH < 1000"
        )
    return code


@dataclass(frozen=True)
class Release:
    """One published build, ``<releases dir>/<version_code>/``."""

    directory: Path
    version_name: str
    version_code: int
    size: int
    sha256: str
    commit: str
    signer_sha256: str

    @property
    def apk(self) -> Path:
        return self.directory / f"gth-{self.version_name}.apk"

    def to_json(self) -> str:
        return json.dumps(
            {
                "version": RELEASE_VERSION,
                "version_name": self.version_name,
                "version_code": self.version_code,
                "size": self.size,
                "sha256": self.sha256,
                "commit": self.commit,
                "signer_sha256": self.signer_sha256,
            },
            indent=1,
        )

    @classmethod
    def load(cls, directory: Path) -> Release:
        """``directory``'s ``release.json``, checked for form only (:meth:`check` reads the
        files). Raises ConfigError."""
        path = directory / "release.json"
        try:
            fields: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
            if fields.pop("version") != RELEASE_VERSION:
                raise ValueError("another format version")
            release = cls(directory=directory, **fields)
            if not (
                release.version_code == version_code(release.version_name)
                and directory.name == str(release.version_code)
                and isinstance(release.size, int)
                and _HEX64.fullmatch(release.sha256)
            ):
                raise ValueError("a bad field")
        except (OSError, ValueError, TypeError, KeyError, AttributeError, ConfigError) as error:
            raise ConfigError(f"{path} isn't a release: {error}") from None
        return release

    def check(self) -> None:
        """Raises unless the APK is the published one."""
        if self.apk.stat().st_size != self.size or file_hexdigest(self.apk, "sha256") != (
            self.sha256
        ):
            raise ConfigError(f"{self.apk} isn't the published build")

    def games(self, *, skip_unreadable: bool) -> dict[str, _native.GameConfig]:
        """The games the app has, by id, read from the APK. One this version can't read (the
        app may be newer) raises, or is left out with ``skip_unreadable``."""
        games = {}
        try:
            with zipfile.ZipFile(self.apk) as archive:
                for name in archive.namelist():
                    if found := _GAME.fullmatch(name):
                        try:
                            games[found[1]] = _native.GameConfig.parse(
                                archive.read(name).decode("utf-8"),
                                f"the app's {found[1]}/game.toml",
                            )
                        except (HarnessError, UnicodeDecodeError):
                            if not skip_unreadable:
                                raise
        except (zipfile.BadZipFile, UnicodeDecodeError) as error:
            raise ConfigError(f"{self.apk} isn't an APK: {error}") from None
        return games


def listed(directory: Path) -> list[Release]:
    """Every release in ``directory`` whose ``release.json`` loads, newest first, unchecked.
    A name that isn't a versionCode (a publish in progress) is no release."""
    found = []
    for path in directory.iterdir():
        if path.name.isascii() and path.name.isdigit():
            try:
                found.append(Release.load(path))
            except ConfigError as error:
                print(f"gth receive: {error}", file=sys.stderr)
    return sorted(found, key=lambda release: release.version_code, reverse=True)


class Releases:
    """The releases the receiver may use. The folder is read again on every call, so a build
    published while the receiver runs counts at once; a release that passed
    :meth:`Release.check` isn't hashed again until its files change. Called from several
    threads."""

    def __init__(self, directory: Path) -> None:
        if not directory.is_dir():
            raise ConfigError(f"the releases folder {directory} doesn't exist")
        self.directory = directory
        self._mutex = threading.Lock()
        self._good: dict[int, object] = {}
        self._reported: dict[int, str] = {}

    def usable(self) -> list[Release]:
        """The releases that pass :meth:`Release.check`, newest first. Another is left
        out, its reason printed once: it may still be being copied here."""
        with self._mutex:
            found = []
            try:
                releases = listed(self.directory)
            except OSError as error:  # The folder is gone (a share not mounted): none now.
                print(f"gth receive: {self.directory}: {error}", file=sys.stderr)
                return []
            for release in releases:
                try:
                    stat = release.apk.stat()
                    stamp = (release, stat.st_size, stat.st_mtime_ns, stat.st_ino)
                    if self._good.get(release.version_code) != stamp:
                        release.check()
                        self._good[release.version_code] = stamp
                        self._reported.pop(release.version_code, None)
                    found.append(release)
                except (ConfigError, OSError) as error:
                    if self._reported.get(release.version_code) != str(error):
                        self._reported[release.version_code] = str(error)
                        print(
                            f"gth receive: release {release.version_name} not used: {error}",
                            file=sys.stderr,
                        )
            return found
