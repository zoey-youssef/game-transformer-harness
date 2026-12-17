""":class:`Receiver`, the inbox behind the three requests: staging, commit and its checks,
the keys' records, and verify-on-arrival (docs/upload.md, "Files on the Mac")."""

from __future__ import annotations

import hashlib
import json
import os
import queue
import secrets
import threading
import time
import tomllib
from pathlib import Path
from typing import Any

from gtharness import _native, cores
from gtharness._hashing import file_hexdigest
from gtharness._isolated import ChildError, IsolatedTimeout, ProcessDied, describe_error
from gtharness._isolated import run as run_isolated
from gtharness.env import find_content
from gtharness.errors import HarnessError
from gtharness.receive._durable import _sync_dirs, _write_durably
from gtharness.receive.protocol import (
    _KEY,
    FILE_NAMES,
    MAX_FILE_BYTES,
    MAX_FRAMES,
    Manifest,
    Refused,
    Status,
    StatusReport,
    check_dir_name,
    check_file_name,
    check_key,
    recording_key,
)
from gtharness.receive.replay import _replay_child, replay_timeout
from gtharness.record import check_recording


class Receiver:
    """The state behind the three requests: an inbox directory and the checks on everything
    that enters it. It knows nothing of HTTP, so tests call it directly as well as through
    the server.

    Layout under ``inbox`` (docs/upload.md, "Files on the Mac")::

        .staging/<key>/<name>       files of an upload in progress
        .staging/.partial/          PUT bodies being received, renamed into place when whole
        keys/<key>.json             written at commit: the key's dir_name, game_id, outcome
        received/<dir_name>/        committed, waiting for or in its verify
        verified/<game_id>/<dir_name>/
        practice/<game_id>/<dir_name>/   verified practice tries ([practice])
        desynced/<dir_name>/
        receipts.jsonl              one line per outcome (a log; ``keys/`` is the truth)

    The rule every method keeps (plan review M3): **no path and no core comes from a client
    field.** ``key`` passes :func:`check_key` before it names ``.staging/<key>`` or
    ``keys/<key>.json``; names pass :func:`check_file_name` and :func:`check_dir_name`;
    ``game_id`` (from the uploaded ``meta.toml``) must be one of ``game_ids``, compared as a
    string. The uploaded ``game.toml`` is client data too, and it names files (content,
    parents, BIOS) and a core: a replay takes the content, BIOS and core from this machine
    (the checkout's ``games/<game_id>/game.toml`` and ``lock``), and a recording whose
    ``game.toml`` doesn't match the checkout's (:func:`game_config_matches`: equal in every
    field but the RAM-derived ``ram``, ``reward`` and ``episode``) is never replayed
    (``unverifiable``). What the replay reads of the uploaded file itself (the recording's
    settle frames, core options, content parents and RAM variables, gth-record's
    ``Recording``) is therefore the checkout's, except the RAM variables, which only read
    the core's memory, bounds-checked. Every destination is
    resolved and checked to lie under ``inbox`` before a write, and an existing destination
    is never overwritten.

    Requests arrive on several threads (the server is threaded, and the phone repeats a
    request whose answer it lost while the first is still running), so every method that
    reads or changes a key's state does it under one lock, and the key's record is only
    ever replaced whole (a temporary file, fsync, rename): no request sees a half-done
    commit or a half-written record.

    What the receiver knows about a key survives a restart (the Mac sleeps, the process is
    killed): the key's record in ``keys/`` is written before the commit's rename, so a
    committed key is never mistaken for a new one.

    Committed recordings are put on :attr:`pending` (their ``dir_name``) for whoever runs
    :meth:`verify`: ``gth receive serve`` drains it with one worker thread, so one replay
    runs at a time.
    """

    def __init__(
        self,
        inbox: Path,
        data_dir: Path,
        rom_dir: Path | None,
        games_dir: Path,
        lock: _native.CoresLock,
    ) -> None:
        self.inbox = Path(os.path.abspath(inbox))
        self.data_dir = Path(data_dir)
        self.rom_dir = rom_dir
        self.games_dir = games_dir
        self.lock = lock
        self.game_ids = frozenset(
            path.parent.name for path in games_dir.glob("*/game.toml")
        )  # listed once: a game_id is only ever compared against this set
        self.pending: queue.Queue[str] = queue.Queue()
        """``dir_name`` of each recording committed and waiting for :meth:`verify`."""
        self._mutex = threading.RLock()
        self._verifying: str | None = None  # the key being replayed now, if any

    # Paths. Each is built from a checked key or name and checked to stay under the inbox.

    def _under(self, *parts: str) -> Path:
        path = self.inbox.joinpath(*parts)
        root = os.path.realpath(self.inbox)
        real = os.path.realpath(path)
        if os.path.commonpath([root, real]) != root or real == root:
            raise Refused(422, "bad-dir-name", f"{'/'.join(parts)!r} leaves the inbox")
        return path

    def _staging(self, key: str) -> Path:
        return self._under(".staging", check_key(key))

    def _record_path(self, key: str) -> Path:
        return self._under("keys", f"{check_key(key)}.json")

    def _received(self, dir_name: str) -> Path:
        return self._under("received", check_dir_name(dir_name))

    def _verified(self, game_id: str, dir_name: str, practice: bool) -> Path:
        """Where a recording goes once verified. Practice tries (``[practice]``) go apart:
        ``verified/<game_id>/`` holds whole runs for training."""
        if game_id not in self.game_ids:
            raise Refused(422, "bad-recording", f"unknown game {game_id!r}")
        kind = "practice" if practice else "verified"
        return self._under(kind, game_id, check_dir_name(dir_name))

    def _desynced(self, dir_name: str) -> Path:
        return self._under("desynced", check_dir_name(dir_name))

    # Records.

    def _read_record(self, key: str) -> dict[str, Any] | None:
        try:
            text = self._record_path(key).read_text(encoding="utf-8")
        except FileNotFoundError:
            return None
        record: dict[str, Any] = json.loads(text)
        return record

    def _write_record(self, key: str, record: dict[str, Any]) -> None:
        """Replaces ``keys/<key>.json`` whole: a temporary file, fsync, rename, and the
        directory synced so the rename itself is durable."""
        path = self._record_path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        _write_durably(path, json.dumps(record, indent=1).encode())

    def _records(self) -> list[tuple[str, dict[str, Any]]]:
        """Every committed key and its record, oldest commit first."""
        keys = self.inbox / "keys"
        found = []
        for path in keys.glob("*.json") if keys.is_dir() else ():
            key = path.stem
            if _KEY.fullmatch(key):
                record = self._read_record(key)
                if record is not None:
                    found.append((key, record))
        found.sort(key=lambda item: (item[1].get("committed_unix", 0), item[0]))
        return found

    def _key_of(self, dir_name: str) -> tuple[str, dict[str, Any]] | None:
        for key, record in self._records():
            if record["dir_name"] == dir_name:
                return key, record
        return None

    def _finish(self, key: str, record: dict[str, Any]) -> None:
        """Completes what a crash may have interrupted: a commit's rename (the record is
        written, the staging directory not yet moved) and a verify's move (the outcome is
        written, the directory still in ``received/``). Under the lock."""
        dir_name = record["dir_name"]
        received = self._received(dir_name)
        staging = self._staging(key)
        if staging.is_dir() and not received.exists():
            received.parent.mkdir(parents=True, exist_ok=True)
            os.rename(staging, received)
            _sync_dirs(staging.parent, received.parent)
        status = (record.get("outcome") or {}).get("status")
        if status in (Status.VERIFIED, Status.DESYNCED) and received.is_dir():
            if status == Status.VERIFIED:
                # A record from before practice was accepted has no such field.
                practice = record.get("practice", False)
                destination = self._verified(record["game_id"], dir_name, practice)
            else:
                destination = self._desynced(dir_name)
            if not destination.exists():
                destination.parent.mkdir(parents=True, exist_ok=True)
                os.rename(received, destination)
                _sync_dirs(received.parent, destination.parent)

    def _report(self, key: str, record: dict[str, Any]) -> StatusReport:
        matches = record.get("game_config_matches")
        if self._verifying == key:
            return StatusReport(Status.VERIFYING, game_config_matches=matches)
        outcome = record.get("outcome")
        if outcome is None:
            return StatusReport(Status.STORED, game_config_matches=matches)
        return StatusReport(
            Status(outcome["status"]),
            frame=outcome.get("frame"),
            detail=outcome.get("detail"),
            reason=outcome.get("reason"),
            game_config_matches=matches,
        )

    def _compare_game_config(self, game_id: str, uploaded: Path) -> tuple[bool, bool]:
        """Whether the ``game.toml`` at ``uploaded`` matches this checkout's
        ``games/<game_id>/game.toml`` (:func:`game_config_matches`), and whether it is
        identical to its canonical form (what a recorder writes as a recording's
        ``game.toml``). Loaded afresh each time, so a checkout updated while the receiver
        runs counts at once."""
        try:
            path = self.games_dir / game_id / "game.toml"
            checkout = _native.GameConfig.load(path).to_toml()
            data = uploaded.read_bytes()
        except (HarnessError, OSError):
            return False, False
        return game_config_matches(data, checkout), data == checkout.encode()

    # The three requests.

    def status(self, key: str) -> StatusReport:
        """``GET /v1/recordings/{key}``. A key the receiver has never seen is ``uploading``
        with all five files missing: the phone needs no separate "create". Everything comes
        from disk, so the answer survives a restart; a commit or a verify that a crash cut
        short is finished first (``verified`` is only answered once the recording is in
        ``verified/`` or ``practice/``, since the phone deletes its copy on it)."""
        check_key(key)
        with self._mutex:
            record = self._read_record(key)
            if record is not None:
                self._finish(key, record)
                return self._report(key, record)
            staging = self._staging(key)
            missing = tuple(name for name in FILE_NAMES if not (staging / name).is_file())
            return StatusReport(Status.UPLOADING, missing_files=missing)

    def put_file(self, key: str, name: str, sha256: str, size: int, body: Any) -> None:
        """``PUT /v1/recordings/{key}/files/{name}``: ``body`` is a readable stream of
        ``size`` bytes (the request's ``Content-Length``) whose SHA-256 must be ``sha256``
        (``X-Sha256``). The same content again, also once the key is committed, is a no-op
        that reads nothing of ``body``; different content for a name already staged or
        committed is 409 ``conflict``. Raises :class:`ConnectionError` if ``body`` ends early."""
        check_key(key)
        check_file_name(name)
        if size > MAX_FILE_BYTES[name]:
            raise Refused(413, "too-large", f"{name}: {size} bytes is over the cap")
        if not isinstance(sha256, str) or not _KEY.fullmatch(sha256):
            raise Refused(400, "bad-hash", "X-Sha256 isn't 64 lowercase hex digits")
        target = self._staging(key) / name

        def settled() -> bool:
            """True if the file is already there (staged or committed) with this content;
            Refused if it is there with other content, or the key is committed."""
            record = self._read_record(key)
            if record is not None:
                if record.get("files", {}).get(name) == sha256:
                    return True
                raise Refused(409, "conflict", "the recording is committed with other content")
            try:
                staged = file_hexdigest(target, "sha256")
            except FileNotFoundError:
                return False
            if staged != sha256:
                raise Refused(409, "conflict", f"{name} was uploaded with other content")
            return True

        with self._mutex:
            if settled():
                return
        # The body streams outside the lock (it is slow), into a file of its own that no
        # commit moves, and only its rename into place happens under the lock.
        partial_dir = self._under(".staging", ".partial")
        partial_dir.mkdir(parents=True, exist_ok=True)
        partial = partial_dir / f"{key}.{name}.{secrets.token_hex(8)}"
        try:
            digest = hashlib.sha256()
            with open(partial, "xb") as out:
                left = size
                while left:
                    chunk = body.read(min(left, 1 << 20))
                    if not chunk:
                        raise ConnectionError(f"{name}: the body ended {left} bytes early")
                    digest.update(chunk)
                    out.write(chunk)
                    left -= len(chunk)
                out.flush()
                os.fsync(out.fileno())
            if digest.hexdigest() != sha256:
                raise Refused(400, "bad-hash", f"{name}: the body's SHA-256 isn't X-Sha256")
            with self._mutex:
                if settled():
                    return
                target.parent.mkdir(parents=True, exist_ok=True)
                os.replace(partial, target)
                _sync_dirs(target.parent)
        finally:
            partial.unlink(missing_ok=True)

    def commit(self, key: str, manifest: Manifest) -> StatusReport:
        """``POST /v1/recordings/{key}/commit``: checks the staged upload and moves it into
        ``received/``, queued for its verify. Committing again with the same ``dir_name``
        returns the current status (also after a restart); with another, 409 ``conflict``.
        A commit with files still missing answers ``uploading`` and what is missing.

        All of it holds the lock, from the record lookup to the rename: the checks take
        seconds (the recording is opened), the phone retries a commit that timed out, and a
        second request must find the first one's record, not race it to the rename."""
        check_key(key)
        with self._mutex:
            record = self._read_record(key)
            if record is not None:
                if record["dir_name"] != manifest.dir_name:
                    raise Refused(
                        409, "conflict", "the recording is committed under another dir_name"
                    )
                self._finish(key, record)
                return self._report(key, record)
            # 1. The key names this manifest, so it covers every file's bytes.
            if recording_key(manifest.files) != key:
                raise Refused(422, "key-mismatch", "the key isn't the manifest's")
            # 2. Every file staged, with the manifest's hash.
            staging = self._staging(key)
            report = self.status(key)
            if report.missing_files:
                return report
            for name in FILE_NAMES:
                if file_hexdigest(staging / name, "sha256") != manifest.files[name]:
                    raise Refused(422, "bad-recording", f"{name}'s SHA-256 isn't the manifest's")
            meta_bytes = (staging / _native.META_TOML).read_bytes()
            # 4, before opening: what meta.toml says bounds what opening it costs.
            game_id, practice = _check_meta(meta_bytes, self.game_ids)
            # 3. It opens as a recording: hashes, counts, decompression caps.
            try:
                check_recording(staging)
            except HarnessError as error:
                raise Refused(422, "bad-recording", _without_path(error, staging)) from None
            matches, identical = self._compare_game_config(game_id, staging / _native.GAME_TOML)
            # 5 and 6. The name is free, and every destination lies under the inbox.
            destinations = [
                self._received(manifest.dir_name),
                self._verified(game_id, manifest.dir_name, practice=False),
                self._verified(game_id, manifest.dir_name, practice=True),
                self._desynced(manifest.dir_name),
            ]
            if any(path.exists() for path in destinations) or self._key_of(manifest.dir_name):
                raise Refused(
                    409, "name-taken", f"another recording is named {manifest.dir_name!r}"
                )
            # Durably, in this order: the record, then the rename (status() and requeue()
            # finish a rename a crash cut short), then the queue.
            record = {
                "dir_name": manifest.dir_name,
                "game_id": game_id,
                "practice": practice,
                "game_config_matches": matches,
                "game_config_identical": identical,
                "files": dict(manifest.files),
                "committed_unix": time.time(),
                "outcome": None,
            }
            self._write_record(key, record)
            self._finish(key, record)
            self.pending.put(manifest.dir_name)
            return self._report(key, record)

    def verify(self, dir_name: str) -> StatusReport:
        """Replays ``received/<dir_name>`` and files it by the outcome: ``verified/<game_id>/``
        (``practice/<game_id>/`` for a practice try) with no desync, ``desynced/`` with its
        first bad frame, or left in ``received/`` as
        ``unverifiable`` with the reason (no ROM, BIOS or pinned core here, or a
        ``game.toml`` that doesn't match this checkout's, :func:`game_config_matches`).
        Each outcome is appended to ``receipts.jsonl``. The replay runs in a spawned process
        (one core per process) outside the lock."""
        check_dir_name(dir_name)
        with self._mutex:
            found = self._key_of(dir_name)
            if found is None:
                raise Refused(404, "not-found", f"no committed recording {dir_name!r}")
            key, record = found
            self._finish(key, record)
            if (record.get("outcome") or {}).get("status") in (Status.VERIFIED, Status.DESYNCED):
                return self._report(key, record)
            # Compared again: the checkout (or the app) may have been updated since.
            uploaded = self._received(dir_name) / _native.GAME_TOML
            matches, identical = self._compare_game_config(record["game_id"], uploaded)
            if (matches, identical) != (
                record["game_config_matches"],
                record.get("game_config_identical"),
            ):
                record["game_config_matches"] = matches
                record["game_config_identical"] = identical
                self._write_record(key, record)
            self._verifying = key
        try:
            outcome = self._replay(record)
        finally:
            with self._mutex:
                self._verifying = None
        with self._mutex:
            record = self._read_record(key) or record
            record["outcome"] = outcome
            self._write_record(key, record)
            self._finish(key, record)
            receipt = {"time_unix": time.time(), "key": key} | {
                name: record.get(name)
                for name in (
                    "dir_name",
                    "game_id",
                    "practice",
                    "game_config_matches",
                    "game_config_identical",
                )
            }
            with open(self.inbox / "receipts.jsonl", "a", encoding="utf-8") as receipts:
                receipts.write(json.dumps(receipt | outcome) + "\n")
            return self._report(key, record)

    def _replay(self, record: dict[str, Any]) -> dict[str, Any]:
        """The outcome of replaying a committed recording: everything it loads comes from
        this machine (the checkout's game config, the lock's core in ``data_dir``)."""

        def unverifiable(reason: str) -> dict[str, Any]:
            return {"status": Status.UNVERIFIABLE.value, "reason": reason}

        game_id, dir_name = record["game_id"], record["dir_name"]
        recording = self._received(dir_name)
        if not recording.is_dir():
            return unverifiable(f"received/{dir_name} is missing")
        if not record["game_config_matches"]:
            return unverifiable(
                "its game.toml differs from this checkout's in what the replay depends on "
                "(anything but ram, reward and episode): update the app or the checkout"
            )
        try:
            config = _native.GameConfig.load(self.games_dir / game_id / "game.toml")
            core = config.core
            if core not in self.lock.names:
                return unverifiable(f"cores.lock pins no core {core!r}")
            core_path = self.data_dir / "cores" / _native.library_file(core, cores.TARGET)
            if not self.lock.pins(core, cores.TARGET, core_path):
                return unverifiable(
                    f"{core_path} isn't the build cores.lock pins: run gth cores fetch"
                )
            system = self.data_dir / "system"
            missing = config.missing_bios(system)
            if missing:
                return unverifiable(f"BIOS files missing from {system}: {missing}")
            meta = tomllib.loads((recording / _native.META_TOML).read_text(encoding="utf-8"))
            content = find_content(config, game_id, self.rom_dir) if "content" in meta else None
        except (HarnessError, OSError) as error:
            return unverifiable(str(error))
        task = {
            "recording_dir": str(recording),
            "core_path": str(core_path),
            "content_path": None if content is None else str(content),
            "system_dir": str(system),
        }
        frames = meta.get("frames")
        timeout = replay_timeout(frames if isinstance(frames, int) else MAX_FRAMES)
        # Daemonic, so stopping the receiver doesn't wait for a verify in progress.
        try:
            result: dict[str, Any] = run_isolated(_replay_child, task, daemon=True, timeout=timeout)
        except IsolatedTimeout:
            return unverifiable(f"the replay took over {timeout:.0f} s: stopped")
        except ProcessDied as died:
            return unverifiable(f"the replay's process died (exit code {died.exitcode})")
        except ChildError as error:  # A SystemExit: _replay_child returns every Exception.
            return unverifiable(f"the replay failed: {describe_error(error)}")
        if "error" in result:
            return unverifiable(f"the replay failed: {result['error']}")
        return result

    def requeue(self) -> list[str]:
        """At startup: the ``dir_name`` of every committed recording that still needs its
        verify, oldest first, for the worker's queue: those with no outcome, and the
        ``unverifiable`` ones (a ROM may have been added, the checkout updated). Commits and
        verifies a crash cut short are finished on the way."""
        names = []
        with self._mutex:
            for key, record in self._records():
                self._finish(key, record)
                status = (record.get("outcome") or {}).get("status")
                if status in (None, Status.UNVERIFIABLE):
                    names.append(record["dir_name"])
        return names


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

GAME_CONFIG_IGNORED = frozenset({"ram", "reward", "episode"})
"""The top-level ``game.toml`` fields that may differ: rules computed from RAM after the fact
(variables, reward weights, the terminate condition and continue script), which change as a
game's rules are tuned. The replay drives the core only with the recorded inputs (a continue
script's frames are in ``inputs.bin``) and decodes the checks' RAM variables with the
recording's own ``ram``, which its ``checks.bin`` was written with, so none of them changes
what the replay does or whether it desyncs."""


def game_config_matches(uploaded: bytes, checkout: str) -> bool:
    """Whether an uploaded ``game.toml`` (``uploaded``, client data under the file's size cap)
    matches ``checkout`` (the checkout's ``game.toml`` text): both parse as a ``GameConfig``
    and their canonical forms agree in every field but :data:`GAME_CONFIG_IGNORED`. Parsing
    is all that is done with ``uploaded``; any error is a mismatch."""
    try:
        theirs = _native.GameConfig.parse(uploaded.decode("utf-8"), _native.GAME_TOML)
        ours = _native.GameConfig.parse(checkout, "the checkout's game.toml")
    except (UnicodeDecodeError, HarnessError):
        return False

    def compared(config: _native.GameConfig) -> dict[str, Any]:
        fields = tomllib.loads(config.to_toml())
        return {name: value for name, value in fields.items() if name not in GAME_CONFIG_IGNORED}

    return compared(theirs) == compared(ours)


def _check_meta(meta_bytes: bytes, game_ids: frozenset[str]) -> tuple[str, bool]:
    """Commit step 4 on the uploaded ``meta.toml``: at most ``MAX_FRAMES`` frames, a game
    this checkout has, and parent and clip names that pass :func:`check_dir_name`. Returns
    the game's id and whether it is a practice try (``[practice]``)."""
    try:
        meta = tomllib.loads(meta_bytes.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as error:
        raise Refused(422, "bad-recording", f"meta.toml doesn't parse: {error}") from None
    frames = meta.get("frames")
    if not isinstance(frames, int) or isinstance(frames, bool) or frames < 0:
        raise Refused(422, "bad-recording", "meta.toml has no frame count")
    if frames > MAX_FRAMES:
        raise Refused(422, "bad-recording", f"{frames} frames is over {MAX_FRAMES}")
    game_id = meta.get("game_id")
    if not isinstance(game_id, str) or game_id not in game_ids:
        raise Refused(422, "bad-recording", f"no game {game_id!r} in this checkout")
    names = []
    branch = meta.get("branch")
    if branch is not None:
        names.append(branch.get("parent") if isinstance(branch, dict) else None)
    rewinds = meta.get("rewind", [])
    for rewind in rewinds if isinstance(rewinds, list) else [None]:
        names.append(rewind.get("clip") if isinstance(rewind, dict) else None)
    for name in names:
        if not isinstance(name, str):
            raise Refused(422, "bad-dir-name", "a [branch] parent or [[rewind]] clip isn't a name")
        check_dir_name(name)
    return game_id, "practice" in meta


def _without_path(error: Exception, directory: Path) -> str:
    """``error``'s message with the staging directory's path left out: the phone has no use
    for the Mac's paths."""
    return str(error).replace(f"{directory}{os.sep}", "").replace(str(directory), "the upload")
