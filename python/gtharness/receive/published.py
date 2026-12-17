"""What this repo has published, for checking recordings the checkout can't (docs/upload.md,
"Checking"): every version of ``cores.lock`` and of each game's ``game.toml`` on GitHub's
``main``, and the core builds those locks pin.

Only main's own history is asked for, so a branch, a fork or an open pull request adds nothing.
A recording's fields never reach a URL, but for its game id, whose form is checked: it selects
among these, and a build's SHA-256 always comes from a ``cores.lock``."""

from __future__ import annotations

import http.client
import json
import os
import shutil
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterator
from pathlib import Path

from gtharness import _native, cores
from gtharness.errors import HarnessError

REPOSITORY = "zoey-youssef/game-transformer-harness"
HISTORY_SECONDS = 600.0
"""How long a file's history is used before GitHub is asked again. It answers 60 such requests
an hour without an account; the files themselves don't count."""

MAX_TEXT_BYTES = 4 << 20
MAX_COMMITS = 1000

BUILDS_CAP_BYTES = 2_000_000_000
"""The most the kept core builds take: a few dozen (the largest, FBNeo's, is about 100 MB)."""


class Unreachable(Exception):
    """GitHub or the network failed: try again later."""


class NotFound(Unreachable):
    """It answered that there is no such file."""


def _get(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "gth-receive"})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            data: bytes = response.read(MAX_TEXT_BYTES + 1)
    except (OSError, http.client.HTTPException) as error:
        missing = isinstance(error, urllib.error.HTTPError) and error.code == 404
        raise (NotFound if missing else Unreachable)(f"{url}: {error}") from None
    if len(data) > MAX_TEXT_BYTES:
        raise Unreachable(f"{url}: over {MAX_TEXT_BYTES} bytes")
    return data


class Published:
    """Main's history of the files a check needs. Not for several threads at once."""

    def __init__(self, get: Callable[[str], bytes] = _get) -> None:
        self._get = get
        self._histories: dict[str, tuple[float, list[str] | Unreachable]] = {}
        self._texts: dict[tuple[str, str], str] = {}  # A commit's file never changes.
        self._newest: object = None

    def locks(self) -> Iterator[_native.CoresLock]:
        """Every ``cores.lock`` this version reads, newest first."""
        for text in self._versions("cores.lock"):
            try:
                yield _native.CoresLock.parse(text, "a published cores.lock")
            except HarnessError:
                continue  # An older format, from before the app.

    def configs(self, game_id: str) -> Iterator[_native.GameConfig]:
        """Every version of a game's settings this version reads, newest first."""
        for text in self._versions(f"games/{game_id}/game.toml"):
            try:
                yield _native.GameConfig.parse(text, "a published game.toml")
            except HarnessError:
                continue

    def newest(self) -> object:
        """Changes when main's cores or games do. The last known, if GitHub can't be asked."""
        try:
            newest = [self._history(path)[:1] for path in ("cores.lock", "games")]
        except Unreachable:
            return self._newest
        if newest != self._newest:
            # Each game's own history may be from just before: have it asked for again.
            self._histories = {
                path: kept
                for path, kept in self._histories.items()
                if path in ("cores.lock", "games")
            }
            self._newest = newest
        return newest

    def _versions(self, path: str) -> Iterator[str]:
        for commit in self._history(path):
            text = self._texts.get((commit, path))
            if text is None:
                url = f"https://raw.githubusercontent.com/{REPOSITORY}/{commit}/{path}"
                try:
                    text = self._get(url).decode("utf-8")
                except (UnicodeDecodeError, NotFound):  # Not there: the commit deleted it.
                    text = ""
                self._texts[commit, path] = text
            yield text

    def _history(self, path: str) -> list[str]:
        """The commits of main that changed ``path``, newest first: the last known, if GitHub
        can't be asked now. A failure is remembered as long, so a burst of recordings doesn't
        wait for a dead network one by one."""
        kept = self._histories.get(path)
        if kept is None or time.monotonic() - kept[0] > HISTORY_SECONDS:
            found: list[str] | Unreachable
            try:
                found = self._ask(path)
            except Unreachable as error:
                found = error if kept is None else kept[1]
            kept = self._histories[path] = (time.monotonic(), found)
        if isinstance(kept[1], Unreachable):
            raise kept[1]
        return kept[1]

    def _ask(self, path: str) -> list[str]:
        found: list[str] = []
        for page in range(1, MAX_COMMITS // 100 + 1):
            url = (
                f"https://api.github.com/repos/{REPOSITORY}/commits"
                f"?sha=main&path={path}&per_page=100&page={page}"
            )
            try:
                commits = [str(commit["sha"]) for commit in json.loads(self._get(url))]
            except (ValueError, TypeError, KeyError) as error:
                raise Unreachable(f"{url}: not a list of commits ({error})") from None
            found += commits
            if len(commits) < 100:
                break
        return found


class Builds:
    """Core builds fetched from our core releases when a check needs one, kept in
    ``directory/<sha256>/``: one download at a time, at most ``cap`` bytes kept (the ones used
    longest ago go first), and none that would fill the disk."""

    def __init__(
        self, directory: Path, cap: int = BUILDS_CAP_BYTES, source: str | None = None
    ) -> None:
        self.directory = directory
        self.cap = cap
        self.source = source
        """A directory or URL with the release assets; None is the GitHub release."""
        self._mutex = threading.Lock()

    def get(self, lock: _native.CoresLock, name: str) -> Path:
        """This machine's build of core ``name`` that ``lock`` pins, checked against its hash.
        Raises Unreachable, or HarnessError if the release's file isn't the pinned build."""
        file = _native.library_file(name, cores.TARGET)
        with self._mutex:
            kept = self.directory / lock.artifacts(name)[cores.TARGET]
            path = kept / file
            if not lock.pins(name, cores.TARGET, path):
                self.directory.mkdir(parents=True, exist_ok=True)
                if shutil.disk_usage(self.directory).free < 2 * cores.MAX_BUILD_BYTES:
                    raise Unreachable("no room on the disk for another core build")
                kept.mkdir(exist_ok=True)
                try:
                    cores.fetch_build(lock, name, cores.TARGET, path, self.source)
                except (OSError, http.client.HTTPException) as error:
                    raise Unreachable(f"{name}'s build: {error}") from None
                finally:
                    if not path.exists():
                        shutil.rmtree(kept, ignore_errors=True)
                self._trim(kept)
            os.utime(kept)  # Used now.
            return path

    def _trim(self, newest: Path) -> None:
        held = []
        for kept in self.directory.iterdir():
            size = sum(path.stat().st_size for path in kept.iterdir())
            held.append((kept != newest, -kept.stat().st_mtime_ns, size, kept))
        total = 0
        for _, _, size, kept in sorted(held):
            total += size
            if total > self.cap and kept != newest:
                shutil.rmtree(kept, ignore_errors=True)
