"""Checking a stored recording (docs/upload.md, "Checking"): whether it replays with no
desync, with the game settings and the core it was made with, both ours.

The recording is client data, and so is its ``game.toml``, which names files and a core. It
only ever selects among what this machine trusts: its game id, core version and settings are
compared with ours, and the replay loads the content, BIOS and core from here. What the replay
reads of the uploaded files themselves (the settle frames, core options, content parents, in
gth-record's ``Recording``) is then equal to ours, except the RAM variables, which only read the
core's memory, bounds-checked."""

from __future__ import annotations

import contextlib
import os
import re
import sys
import tomllib
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from gtharness import _native, cores
from gtharness._isolated import ChildError, IsolatedTimeout, ProcessDied, describe_error
from gtharness._isolated import run as run_isolated
from gtharness.env import find_content
from gtharness.errors import ConfigError, HarnessError
from gtharness.receive.protocol import MAX_FRAMES, Refused, Status, check_dir_name
from gtharness.receive.published import Builds, Published, Unreachable
from gtharness.receive.replay import _replay_child, replay_timeout
from gtharness.record import check_recording

_GAME_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")


class Unchecked(Exception):
    """Why a recording can't be checked now. It stays stored, and is tried again when that may
    have changed."""


@dataclass(frozen=True)
class Recorded:
    """What a recording's ``meta.toml`` says of itself, checked for form."""

    game_id: str
    practice: bool
    """A try at one spot (``[practice]``), not a whole run."""
    frames: int
    library_version: str
    """What the core it was made with calls itself."""
    core_commit: str | None
    """The source it was built from, if it was a pinned build."""
    has_content: bool

    @classmethod
    def read(cls, recording: Path) -> Recorded:
        """Raises :class:`Unchecked`."""
        try:
            meta = tomllib.loads((recording / _native.META_TOML).read_text(encoding="utf-8"))
        except (OSError, ValueError, RecursionError) as error:
            raise Unchecked(f"meta.toml doesn't parse: {error}") from None
        frames = meta.get("frames")
        if not isinstance(frames, int) or isinstance(frames, bool) or frames < 0:
            raise Unchecked("meta.toml has no frame count")
        if frames > MAX_FRAMES:
            raise Unchecked(f"{frames} frames is over {MAX_FRAMES}")
        game_id = meta.get("game_id")
        if not isinstance(game_id, str) or not _GAME_ID.fullmatch(game_id):
            raise Unchecked(f"{game_id!r} isn't a game's id")
        core = meta.get("core")
        version = core.get("library_version") if isinstance(core, dict) else None
        if not isinstance(version, str):
            raise Unchecked("meta.toml doesn't say which core made it")
        lock = core.get("lock")
        commit = lock.get("commit") if isinstance(lock, dict) else None
        for name in _names(meta):
            try:
                check_dir_name(name if isinstance(name, str) else "")
            except Refused as error:
                raise Unchecked(f"its [branch] parent or a [[rewind]] clip: {error}") from None
        return cls(
            game_id,
            practice="practice" in meta,
            frames=frames,
            library_version=version,
            core_commit=commit if isinstance(commit, str) else None,
            has_content="content" in meta,
        )


def _names(meta: dict[str, Any]) -> Iterator[object]:
    """The recordings ``meta`` names: they become paths beside it when a run is put together."""
    branch = meta.get("branch")
    if branch is not None:
        yield branch.get("parent") if isinstance(branch, dict) else None
    rewinds = meta.get("rewind", [])
    for rewind in rewinds if isinstance(rewinds, list) else [None]:
        yield rewind.get("clip") if isinstance(rewind, dict) else None


@dataclass(frozen=True)
class Checked:
    """One check's result, as the key's record and receipt keep it."""

    outcome: dict[str, Any]
    """``status`` (verified, desynced or unverifiable) and its ``frame`` and ``detail``, or
    ``reason``."""
    recorded: Recorded | None
    """None if the recording doesn't say."""
    game_config_identical: bool | None
    """Whether its ``game.toml`` is byte for byte the canonical form of the one it was checked
    with (what a recorder writes); None if none fits."""
    later: bool
    """Whether only the network was missing."""


class Checker:
    """What recordings are checked with: the checkout's ``games_dir`` and ``lock``, what the repo
    has ``published`` if neither fits (None: only the checkout counts), and the cores, BIOS
    and ROMs of this machine. :meth:`check` and :meth:`surroundings` are the worker's alone."""

    def __init__(
        self,
        data_dir: Path,
        rom_dir: Path | None,
        games_dir: Path,
        lock: _native.CoresLock,
        published: Published | None,
    ) -> None:
        self.data_dir = data_dir
        self.rom_dir = rom_dir
        self.games_dir = games_dir
        self.lock = lock
        self.published = published
        self.builds = Builds(data_dir / "builds")
        self._passed_over: set[tuple[Path, str]] = set()

    def check(self, recording: Path) -> Checked:
        """Replays ``recording`` in a process of its own (one core per process). Never raises
        for what is wrong with the recording, and changes nothing."""
        recorded = identical = None
        later = False
        try:
            if not recording.is_dir():
                raise Unchecked(f"{recording.name} is missing")
            recorded = Recorded.read(recording)
            # Opened before it is replayed: hashes, counts, decompression caps.
            check_recording(recording)
            config, identical = self._config(recording, recorded)
            outcome = self._replay(recording, recorded, config)
        except (Unchecked, Unreachable, HarnessError, OSError) as error:
            later = isinstance(error, Unreachable)
            outcome = {
                "status": Status.UNVERIFIABLE.value,
                "reason": self._without_paths(str(error), recording),
            }
        return Checked(outcome, recorded, identical, later)

    def _without_paths(self, reason: str, recording: Path) -> str:
        """``reason`` as the phone gets it, which has no use for where things are here."""
        roms = self.rom_dir
        if roms is None:
            with contextlib.suppress(HarnessError):  # A broken user config.
                roms = _native.rom_dir()
        reason = reason.replace(f"{recording}/", "").replace(str(recording), "the recording")
        for root, name in (
            (roms, "<ROM folder>"),
            (self.games_dir, "<games>"),
            (self.data_dir, "<data dir>"),
        ):
            if root is not None and root.is_absolute():
                reason = reason.replace(str(root), name)
        return reason

    def _config(self, recording: Path, recorded: Recorded) -> tuple[_native.GameConfig, bool]:
        """Our settings of its game that it matches (:func:`game_config_matches`), and whether
        its ``game.toml`` is identical to their canonical form. Loaded afresh each time, so
        an updated checkout counts at once."""
        uploaded = (recording / _native.GAME_TOML).read_bytes()
        known = False
        for config in self._configs(recorded.game_id):
            known = True
            text = config.recorded_toml()
            if game_config_matches(uploaded, text):
                return config, uploaded == text.encode()
        if not known:
            raise Unchecked(f"no game {recorded.game_id!r} here or published")
        raise Unchecked(
            "its game.toml differs from ours in what the replay depends on (anything but"
            f" {', '.join(sorted(GAME_CONFIG_IGNORED))})"
        )

    def _configs(self, game_id: str) -> Iterator[_native.GameConfig]:
        """The checkout's settings, then the published ones. A checkout can be newer than this
        process (between an update and its restart), with a field it can't read: that error
        is raised only once no published version has fitted either."""
        path = self.games_dir / game_id / "game.toml"
        unread = None
        if path.is_file():
            try:
                ours = _native.GameConfig.load(path)
            except HarnessError as error:
                unread = error
                self._warn_passed_over(path, str(error))
            else:
                yield ours
        if self.published is not None:
            yield from self.published.configs(game_id)
        if unread is not None:
            raise unread

    def _warn_passed_over(self, path: Path, error: str) -> None:
        """Once for each error: every recording of the game comes by here."""
        if self.published is not None and (path, error) not in self._passed_over:
            self._passed_over.add((path, error))
            print(f"gth receive: {path} passed over: {error}", file=sys.stderr)

    def _core(self, name: str, recorded: Recorded) -> tuple[Path, bool]:
        """The pinned build of core ``name`` that the recording was made with: the checkout's,
        else one that was published, fetched if it isn't here. And whether it is from the
        recording's own source commit, as far as the recording says."""
        lock = self._pinning(name, recorded)
        if lock is None:
            raise Unchecked(
                f"recorded with {name} {recorded.library_version!r}, which no cores.lock here or"
                f" published pins for {cores.TARGET}"
            )
        own = recorded.core_commit in (None, lock.core(name)["commit"])
        path = self.data_dir / "cores" / _native.library_file(name, cores.TARGET)
        if lock.pins(name, cores.TARGET, path):
            return path, own
        if self.published is None:
            raise Unchecked(f"{path} isn't the build cores.lock pins: run gth cores fetch")
        return self.builds.get(lock, name), own

    def _pinning(self, name: str, recorded: Recorded) -> _native.CoresLock | None:
        """The first lock pinning a build here of the version ``recorded`` gives, from the
        same source commit if any does: two builds have shared a version."""
        same_version = None
        for lock in self._locks():
            if name not in lock.names or cores.TARGET not in lock.artifacts(name):
                continue
            pinned = lock.core(name)
            if pinned["library_version"] == recorded.library_version:
                if recorded.core_commit in (None, pinned["commit"]):
                    return lock
                same_version = same_version or lock
        return same_version

    def _locks(self) -> Iterator[_native.CoresLock]:
        yield self.lock
        if self.published is not None:
            yield from self.published.locks()

    def _replay(
        self, recording: Path, recorded: Recorded, config: _native.GameConfig
    ) -> dict[str, Any]:
        system = self.data_dir / "system"
        if missing := config.missing_bios(system):
            raise Unchecked(f"BIOS files missing from {system}: {missing}")
        content = None
        if recorded.has_content:
            content = str(find_content(config, recorded.game_id, self.rom_dir))
        # Last: a build is only downloaded for a replay that has everything else.
        core_path, own = self._core(config.core, recorded)
        task = {
            "recording_dir": str(recording),
            "core_path": str(core_path),
            "content_path": content,
            "system_dir": str(system),
        }
        timeout = replay_timeout(recorded.frames)
        # Daemonic, so stopping the receiver doesn't wait for a replay in progress.
        try:
            result: dict[str, Any] = run_isolated(_replay_child, task, daemon=True, timeout=timeout)
        except IsolatedTimeout:
            raise Unchecked(f"the replay took over {timeout:.0f} s: stopped") from None
        except ProcessDied as died:
            raise Unchecked(f"the replay's process died (exit code {died.exitcode})") from None
        except ChildError as error:  # A SystemExit: _replay_child returns every Exception.
            raise Unchecked(f"the replay failed: {describe_error(error)}") from None
        if "error" in result:
            raise Unchecked(f"the replay failed: {result['error']}")
        if result["status"] == Status.DESYNCED and not own:
            raise Unchecked(
                f"it desynced at frame {result['frame']}, but on {config.core} from another source"
                f" commit: none here or published pins {recorded.core_commit}"
            )
        return result

    def surroundings(self) -> object:
        """Changes when something a check depends on does: the checkout's games, the cores,
        the BIOS files, the ROMs, or what is published."""
        roms = self.rom_dir if self.rom_dir is not None else _native.rom_dir()
        roots = [self.games_dir, self.data_dir / "cores", self.data_dir / "system"]
        trees = [tree(root) for root in ([*roots, roms] if roms is not None else roots)]
        return trees, self.published.newest() if self.published is not None else None


def check_all(checker: Checker, folder: Path, report: Callable[[str], None]) -> bool:
    """``gth receive check``: replays every recording under ``folder`` and reports each outcome and
    their counts. Whether all were verified; ConfigError if there is none, since that says
    nothing. Like a check, it changes nothing in ``folder``: no record says what came out."""
    suffix = _native.RECORDING_SUFFIX
    found = sorted(path for path in folder.rglob(f"*{suffix}") if path.is_dir())
    if not found:
        raise ConfigError(f"no recordings ({suffix}) under {folder}")
    counts = Counter[str]()
    for recording in found:
        outcome = checker.check(recording).outcome
        status = outcome["status"]
        counts[status] += 1
        at = f" at frame {outcome['frame']}" if outcome.get("frame") is not None else ""
        why = outcome.get("reason") or outcome.get("detail")
        report(f"{recording.relative_to(folder)}: {status}{at}{f': {why}' if why else ''}")
    said = ", ".join(f"{count} {status}" for status, count in sorted(counts.items()))
    report(f"{len(found)} recordings: {said}")
    return counts[Status.VERIFIED.value] == len(found)


def tree(root: Path) -> list[tuple[str, int, int]]:
    """Every file under ``root`` with its size and time: equal as long as nothing changed."""
    found = []
    for parent, _, names in os.walk(root):
        for name in names:
            path = os.path.join(parent, name)
            try:
                stat = os.stat(path)
            except OSError:
                continue
            found.append((path, stat.st_size, stat.st_mtime_ns))
    return sorted(found)


GAME_CONFIG_COMPARED = frozenset(
    {
        "core",
        "settle_frames",
        "content",
        "bios",
        "core_options",
        "buttons",
        "reset",
        "orientation",
        "crop",
        "sprite_hw",
        "atari_minimal_actions",
    }
)
"""The top-level ``game.toml`` fields (gth-config's ``GameConfig``) that must be equal for an
uploaded recording to be replayed (docs/upload.md, "Statuses"). The first five are what the
replay loads the core with (the core, its settle frames and options, the content and its
parents, the BIOS). The rest aren't read by the receiver's replay, which feeds the recorded
inputs to the core from the start state, but they define the game's action space, start and
observations: a difference there is another game definition, not a tuned rule, so it stays a
mismatch. Every field is in this set or :data:`GAME_CONFIG_IGNORED` (a test parses
``GameConfig`` to check), so a new field needs a decision."""

GAME_CONFIG_IGNORED = frozenset({"title", "ram", "reward", "episode"})
"""The top-level ``game.toml`` fields that may differ: the title, which no recording keeps
(``GameConfig.recorded_toml``), and rules computed from RAM after the fact
(variables, reward weights, the terminate condition and continue script), which change as a
game's rules are tuned. The replay drives the core only with the recorded inputs (a continue
script's frames are in ``inputs.bin``) and decodes the checks' RAM variables with the
recording's own ``ram``, which its ``checks.bin`` was written with, so none of them changes
what the replay does or whether it desyncs."""


def game_config_matches(uploaded: bytes, ours: str) -> bool:
    """Whether an uploaded ``game.toml`` (``uploaded``, client data under the file's size cap)
    matches ``ours`` (a ``game.toml`` of our own, its text): both parse as a ``GameConfig``
    and their canonical forms agree in every field but :data:`GAME_CONFIG_IGNORED`. Parsing
    is all that is done with ``uploaded``; any error is a mismatch."""
    try:
        theirs = _native.GameConfig.parse(uploaded.decode("utf-8"), _native.GAME_TOML)
        own = _native.GameConfig.parse(ours, "our game.toml")
    except (UnicodeDecodeError, HarnessError):
        return False

    def compared(config: _native.GameConfig) -> dict[str, Any]:
        fields = tomllib.loads(config.to_toml())
        return {name: value for name, value in fields.items() if name not in GAME_CONFIG_IGNORED}

    return compared(theirs) == compared(own)
