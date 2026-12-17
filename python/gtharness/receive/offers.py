"""What the receiver offers the phone, all read-only (docs/upload.md, "Updates and games"): the
newest app release, and the ROM and BIOS files of the games that app plays."""

from __future__ import annotations

import contextlib
import json
import os
import re
import sys
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, BinaryIO

from gtharness import _native
from gtharness._hashing import file_hexdigest
from gtharness.errors import ConfigError, HarnessError
from gtharness.receive.checking import tree
from gtharness.receive.protocol import DEFAULT_PORT, Refused
from gtharness.receive.releases import Releases


@dataclass(frozen=True)
class Address:
    """Where else this receiver can be reached, now or after it moves."""

    host: str
    port: int

    @classmethod
    def parse(cls, text: str) -> Address:
        """``HOST`` or ``HOST:PORT``, the host a name or an IPv4 address: what the app takes
        (``Address`` in ``UploadState.kt``)."""
        found = re.fullmatch(r"([A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?)(?::([0-9]{1,5}))?", text)
        port = int(found[2] or DEFAULT_PORT) if found else 0
        if found is None or not 0 < port < 65536:
            raise ConfigError(f"{text!r} isn't HOST or HOST:PORT")
        return cls(found[1], port)


@dataclass(frozen=True)
class _Stamp:
    """A file's identity as of its hashing."""

    size: int
    mtime_ns: int

    @classmethod
    def of(cls, stat: os.stat_result) -> _Stamp:
        return cls(stat.st_size, stat.st_mtime_ns)


def _not_offered() -> Refused:
    return Refused(404, "not-offered", "no such file is offered (any more)")


class GameFiles:
    """The files of every game that passes the audit (docs/roms.md, "Auditing") here: exactly
    what the core loads, so nothing else in the ROM directory is ever listed. The games are the
    newest release's, so the list is what that app plays whatever the checkout has; with no
    release, the checkout's. Hashing them takes a while (discs), so a thread does it: at
    :meth:`start`, and after a :meth:`listing` when something changed. Never prints a file's
    name, path or hash."""

    def __init__(
        self, releases: Releases | None, games_dir: Path, rom_dir: Path, system_dir: Path
    ) -> None:
        self.releases = releases
        self.games_dir = games_dir
        self.rom_dir = rom_dir
        self.system_dir = system_dir
        self._mutex = threading.Lock()
        self._wake = threading.Event()
        self._games: dict[str, Any] | None = None
        self._paths: dict[str, tuple[Path, _Stamp]] = {}
        self._hashes: dict[tuple[Path, _Stamp], str] = {}
        self._seen: object = None

    def start(self) -> None:
        self._wake.set()
        threading.Thread(target=self._run, name="gth-games", daemon=True).start()

    def _run(self) -> None:
        while self._wake.wait():
            self._wake.clear()
            try:
                self.refresh()
            except Exception as error:  # Its text may name a file.
                print(f"gth receive: game files: {type(error).__name__}", file=sys.stderr)

    def listing(self) -> dict[str, Any]:
        """``GET /v1/games``. ``ready`` is false until the first look is done."""
        self._wake.set()
        with self._mutex:
            return {"ready": self._games is not None, "games": self._games or {}}

    def open(self, sha256: str) -> tuple[BinaryIO, int]:
        """The listed file with this hash, open, and its size. Refused if none is listed, or
        it has changed since it was hashed."""
        with self._mutex:
            found = self._paths.get(sha256)
        if found is None:
            raise _not_offered()
        path, stamp = found
        try:
            file = open(path, "rb")  # noqa: SIM115 (the caller closes it)
        except OSError:
            self._wake.set()
            raise _not_offered() from None
        if _Stamp.of(os.fstat(file.fileno())) != stamp:
            file.close()
            self._wake.set()
            raise _not_offered()
        return file, stamp.size

    def refresh(self) -> None:
        """Looks again, if the newest release or a file in the directories changed."""
        usable = self.releases.usable() if self.releases is not None else []
        newest = usable[0] if usable else None
        roots = [self.rom_dir, self.system_dir] + ([] if newest else [self.games_dir])
        seen = [newest, *(tree(root) for root in roots)]
        if seen == self._seen:
            return
        games: dict[str, Any] = {}
        paths: dict[str, tuple[Path, _Stamp]] = {}
        hashes: dict[tuple[Path, _Stamp], str] = {}
        offered = newest.games(skip_unreadable=True) if newest else self._checkout()
        for game_id, config in offered.items():
            try:
                files = self._files(config, hashes)
            except (HarnessError, OSError):
                continue  # A file that went away.
            if files:
                games[game_id] = {"files": [entry for entry, _ in files]}
                paths |= {entry["sha256"]: where for entry, where in files}
        with self._mutex:
            self._games, self._paths = games, paths
        self._hashes = hashes
        self._seen = seen
        print(f"gth receive: offers the files of {len(games)} games", file=sys.stderr)

    def _checkout(self) -> dict[str, _native.GameConfig]:
        games = {}
        for path in sorted(self.games_dir.glob("*/game.toml")):
            with contextlib.suppress(HarnessError, OSError):  # One that doesn't load.
                games[path.parent.name] = _native.GameConfig.load(path)
        return games

    def _files(
        self, config: _native.GameConfig, hashes: dict[tuple[Path, _Stamp], str]
    ) -> list[tuple[dict[str, Any], tuple[Path, _Stamp]]]:
        """One game's files, or none unless every one passes the audit."""
        audit = json.loads(config.audit(self.rom_dir, self.system_dir))
        if audit["status"] != "ok":
            return []
        files = []
        for file in audit["files"]:
            if file["role"] == "content" and config.content_in_parent:
                continue  # Its parent's archive holds it, and is listed as the parent.
            path = Path(file["path"])
            stamp = _Stamp.of(path.stat())
            known = self._hashes.get((path, stamp)) or hashes.get((path, stamp))
            sha256 = known or file_hexdigest(path, "sha256")
            hashes[path, stamp] = sha256
            entry = {
                "role": file["role"],
                # The name the core looks for; a track's is the one its cue sheet gives.
                "name": path.name if file["role"] == "track" else file["file"],
                "size": stamp.size,
                "sha256": sha256,
            }
            files.append((entry, (path, stamp)))
        return files


class Offers:
    """The four GET requests' answers. Without releases there is no app, without games an
    empty list: a receiver that offers nothing answers so."""

    def __init__(
        self,
        releases: Releases | None = None,
        games: GameFiles | None = None,
        also_at: tuple[Address, ...] = (),
    ) -> None:
        self.releases = releases
        self.games = games
        self.also_at = also_at

    def start(self) -> None:
        if self.games is not None:
            self.games.start()

    def app(self) -> dict[str, Any]:
        """``GET /v1/app``: the newest release."""
        usable = self.releases.usable() if self.releases is not None else []
        newest = usable[0] if usable else None
        return {
            "release": newest
            and {
                "version_name": newest.version_name,
                "version_code": newest.version_code,
                "size": newest.size,
                "sha256": newest.sha256,
            },
            "also_at": [{"host": at.host, "port": at.port} for at in self.also_at],
        }

    def app_file(self, sha256: str) -> tuple[BinaryIO, int]:
        """``GET /v1/app/{sha256}``: any usable release's APK, so a download that began before
        a newer one was published can finish."""
        for release in self.releases.usable() if self.releases is not None else ():
            if release.sha256 == sha256:
                return open(release.apk, "rb"), release.size
        raise _not_offered()

    def game_list(self) -> dict[str, Any]:
        """``GET /v1/games``."""
        return self.games.listing() if self.games is not None else {"ready": True, "games": {}}

    def game_file(self, sha256: str) -> tuple[BinaryIO, int]:
        """``GET /v1/games/files/{sha256}``."""
        if self.games is None:
            raise _not_offered()
        return self.games.open(sha256)
