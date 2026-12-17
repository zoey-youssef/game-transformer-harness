""":class:`Receiver`, the inbox behind the three requests: staging, commit, the keys' records,
and filing a stored recording by its check (docs/upload.md, "Files on the Mac")."""

from __future__ import annotations

import hashlib
import itertools
import json
import math
import os
import queue
import secrets
import shutil
import sys
import threading
import time
from pathlib import Path
from typing import Any

from gtharness._hashing import file_hexdigest
from gtharness.receive._durable import _sync_dirs, _write_durably
from gtharness.receive.checking import Checked, Checker
from gtharness.receive.protocol import (
    _KEY,
    FILE_NAMES,
    MAX_FILE_BYTES,
    RECORDING_SUFFIX,
    Manifest,
    Refused,
    Status,
    StatusReport,
    check_dir_name,
    check_file_name,
    check_key,
    recording_key,
)

KEEP_FREE_BYTES = 500_000_000
"""Room on the disk an upload never takes: a full disk would fail the records too."""

LATER_SECONDS = 3600.0
"""After a check that only missed the network, or that failed here, how long until the next."""

_SETTLED = (Status.VERIFIED, Status.DESYNCED)
"""The outcomes another check wouldn't change."""


class Receiver:
    """The state behind the three requests: an inbox directory and the rules for what enters
    it. It knows nothing of HTTP, so tests call it directly as well as through the server.

    **Storing comes first, and looks at nothing but integrity.** Every complete upload whose
    files have the hashes it gives is kept, whatever it is a recording of and whether or not it
    can be replayed. :meth:`verify` then has a :class:`Checker` look at it, apart from any
    request, and files it. Nothing here deletes a stored recording.

    Layout under ``inbox`` (docs/upload.md, "Files on the Mac")::

        .staging/<key>/<name>       files of an upload in progress
        .staging/.partial/          PUT bodies being received, renamed into place when whole
        keys/<key>.json             written at commit: the key's dir_name, folder, outcome
        received/<folder>/          stored: not checked yet, or it couldn't be
        verified/<game_id>/<folder>/
        practice/<game_id>/<folder>/   verified practice tries, which aren't whole runs
        desynced/<folder>/
        receipts.jsonl              one line per check (a log; ``keys/`` is the truth)

    ``folder`` is the recording's own name, or one made of its key when another has that name.

    **``verified`` is only ever said about the bytes that were checked**, since the phone deletes
    its copy on it. The key is a hash of the five files' hashes, so it is computed again from the
    files in the folder: before they are checked, and whenever ``verified`` is answered.

    **No path comes from a client field unchecked.** ``key`` passes :func:`check_key` before it
    names ``.staging/<key>`` or ``keys/<key>.json``; names pass :func:`check_file_name` and
    :func:`check_dir_name`; a ``game_id`` names a directory only once its check found our own
    settings of that game. Every destination is resolved and checked to lie under ``inbox``
    before a write, and an existing one is never overwritten.

    Requests arrive on several threads (the server is threaded, and the phone repeats a
    request whose answer it lost while the first is still running), so every method that
    reads or changes a key's state does it under one lock, and the key's record is only
    ever replaced whole (a temporary file, fsync, rename): no request sees a half-done
    commit or a half-written record.

    What the receiver knows about a key survives a restart (the Mac sleeps, the process is
    killed): the key's record in ``keys/`` is written before the commit's rename, so a
    committed key is never mistaken for a new one.

    The keys to check are put on :attr:`pending` for whoever runs :meth:`verify`: ``gth receive
    serve`` drains it with one worker thread, so one replay runs at a time.
    """

    def __init__(self, inbox: Path, checker: Checker) -> None:
        self.inbox = Path(os.path.abspath(inbox))
        self.checker = checker
        self.pending: queue.Queue[str] = queue.Queue()
        """The key of each recording waiting for :meth:`verify`."""
        self._mutex = threading.RLock()
        self._verifying: str | None = None  # the key being replayed now, if any
        self._unsettled: dict[str, float] = {}
        """The keys that couldn't be checked, and when to try each again by itself (never, if
        only a change can help)."""
        self._surroundings: object = None  # the checker's, as of the last look; None: never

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

    def _received(self, folder: str) -> Path:
        return self._under("received", check_dir_name(folder))

    def _filed(self, record: dict[str, Any]) -> Path:
        """Where a recording goes with the outcome in its record. Verified practice tries go
        apart: ``verified/<game_id>/`` holds whole runs for training."""
        folder = check_dir_name(_folder(record))
        status = (record.get("outcome") or {}).get("status")
        if status == Status.DESYNCED:
            return self._under("desynced", folder)
        if status == Status.VERIFIED:
            kind = "practice" if record.get("practice") else "verified"
            return self._under(kind, record["game_id"], folder)
        return self._received(folder)

    def _free_folder(self, key: str, dir_name: str) -> str:
        """The name to store ``key`` under: its own, unless another recording's record claims
        that (its files may not be there yet) or something is stored under it."""
        # Without case: macOS takes A and a for one file.
        claimed = {_folder(other).casefold() for k, other in self._records() if k != key}

        def free(name: str) -> bool:
            kept = [self._received(name), self._under("desynced", name)]
            for kind in ("verified", "practice"):
                kept += (self.inbox / kind).glob(f"*/{name}")  # A checked name has no wildcard.
            return name.casefold() not in claimed and not any(path.exists() for path in kept)

        names = itertools.chain(
            (dir_name, f"{key}{RECORDING_SUFFIX}"),
            (f"{key}-{n}{RECORDING_SUFFIX}" for n in itertools.count(1)),
        )
        return next(name for name in names if free(name))

    @staticmethod
    def _holds(key: str, directory: Path) -> bool:
        """Whether ``directory`` has exactly the files ``key`` was made of."""
        try:
            files = {name: file_hexdigest(directory / name, "sha256") for name in FILE_NAMES}
        except (FileNotFoundError, NotADirectoryError):
            return False
        return recording_key(files) == key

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

    def _finish(self, key: str, record: dict[str, Any]) -> None:
        """Completes what a crash may have interrupted: a commit's rename (the record is
        written, the staging directory not yet moved) and a check's move (the outcome is
        written, the directory still in ``received/``). Under the lock."""
        received = self._received(_folder(record))
        staging = self._staging(key)
        if staging.is_dir():
            if received.exists():  # Put there by hand since the record was written.
                record["folder"] = self._free_folder(key, record["dir_name"])
                self._write_record(key, record)
                received = self._received(record["folder"])
            received.parent.mkdir(parents=True, exist_ok=True)
            os.rename(staging, received)
            _sync_dirs(staging.parent, received.parent)
        destination = self._filed(record)
        if destination != received and received.is_dir() and not destination.exists():
            destination.parent.mkdir(parents=True, exist_ok=True)
            os.rename(received, destination)
            _sync_dirs(received.parent, destination.parent)

    def _report(self, key: str, record: dict[str, Any]) -> StatusReport:
        if self._verifying == key:
            return StatusReport(Status.VERIFYING)
        outcome = record.get("outcome")
        if outcome is None:
            return StatusReport(Status.STORED)
        if outcome["status"] == Status.VERIFIED and not self._holds(key, self._filed(record)):
            return StatusReport(
                Status.UNVERIFIABLE,
                reason="it was verified, but its files aren't here unchanged any more",
            )
        return StatusReport(
            Status(outcome["status"]),
            frame=outcome.get("frame"),
            detail=outcome.get("detail"),
            reason=outcome.get("reason"),
        )

    # The three requests.

    def status(self, key: str) -> StatusReport:
        """``GET /v1/recordings/{key}``. A key the receiver has never seen is ``uploading``
        with all five files missing: the phone needs no separate "create". Everything comes
        from disk, so the answer survives a restart; a commit or a verify that a crash cut
        short is finished first (``verified`` is only answered once the recording is in
        ``verified/``, since the phone deletes its copy on it)."""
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
        self._check_room(size)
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

    def _check_room(self, size: int) -> None:
        """507 when ``size`` more bytes would leave too little room: the phone keeps its copy
        and tries again later."""
        there = self.inbox
        while not there.exists():
            there = there.parent
        if shutil.disk_usage(there).free < size + KEEP_FREE_BYTES:
            raise Refused(507, "no-space", "the receiver's disk is full")

    def commit(self, key: str, manifest: Manifest) -> StatusReport:
        """``POST /v1/recordings/{key}/commit``: moves the staged upload into ``received/`` and
        queues its check. From then on it is safe here. Only its integrity is looked at: the
        key is the manifest's, and every file is here with the manifest's hash. Committing again
        returns the current status (also after a restart). A commit with files still missing
        answers ``uploading`` and what is missing.

        All of it holds the lock, from the record lookup to the rename: the phone retries a
        commit that timed out, and a second request must find the first one's record, not race
        it to the rename."""
        check_key(key)
        with self._mutex:
            record = self._read_record(key)
            if record is not None:
                self._finish(key, record)
                return self._report(key, record)
            if recording_key(manifest.files) != key:
                raise Refused(422, "key-mismatch", "the key isn't the manifest's")
            staging = self._staging(key)
            report = self.status(key)
            if report.missing_files:
                return report
            for name in FILE_NAMES:
                if file_hexdigest(staging / name, "sha256") != manifest.files[name]:
                    raise Refused(422, "bad-recording", f"{name}'s SHA-256 isn't the manifest's")
            dir_name = manifest.dir_name
            folder = self._free_folder(key, dir_name)
            # Durably, in this order: the record, then the rename (status(), verify() and
            # requeue() finish one that a crash or an error cut short). Queued before the
            # rename, so a failed one isn't forgotten; the worker waits for this lock.
            record = {
                "dir_name": dir_name,
                "folder": folder,
                "files": dict(manifest.files),
                "committed_unix": time.time(),
                "outcome": None,
            }
            self._write_record(key, record)
            self.pending.put(key)
            self._finish(key, record)
            return self._report(key, record)

    # Checking, apart from the requests.

    def verify(self, key: str) -> StatusReport:
        """Has the checker look at a stored recording and files it by the outcome:
        ``verified/<game_id>/`` (or ``practice/<game_id>/``) when it replays with no desync,
        ``desynced/`` when it doesn't, or left in ``received/`` as ``unverifiable`` with the
        reason. Each outcome is appended to ``receipts.jsonl``. The check runs outside the
        lock. What goes wrong here rather than with the recording (a full disk, say) is
        raised, and :meth:`recheck` gives the key again later."""
        check_key(key)
        with self._mutex:
            if self._read_record(key) is None:
                raise Refused(404, "not-found", f"no committed recording {key}")
        try:
            return self._verify(key)
        except Exception:
            with self._mutex:
                self._unsettled[key] = time.monotonic() + LATER_SECONDS
            raise

    def _verify(self, key: str) -> StatusReport:
        if self._surroundings is None:  # Here, as it may ask the network: never in a request.
            self._surroundings = self.checker.surroundings()
        with self._mutex:
            record = self._read_record(key)
            assert record is not None, "records are never deleted"
            self._finish(key, record)
            if (record.get("outcome") or {}).get("status") in _SETTLED:
                self._unsettled.pop(key, None)
                return self._report(key, record)
            self._verifying = key
        try:
            stored = self._received(_folder(record))
            if stored.is_dir() and not self._holds(key, stored):
                reason = f"the files in {stored.name} aren't the ones that were sent"
                outcome = {"status": Status.UNVERIFIABLE.value, "reason": reason}
                checked = Checked(outcome, None, None, later=False)
            else:
                checked = self.checker.check(stored)
        finally:
            with self._mutex:
                self._verifying = None
        with self._mutex:
            record["outcome"] = checked.outcome
            if checked.recorded is not None:
                record["game_id"] = checked.recorded.game_id
                record["practice"] = checked.recorded.practice
            record["game_config_identical"] = checked.game_config_identical
            self._write_record(key, record)
            self._finish(key, record)
            if checked.outcome["status"] in _SETTLED:
                self._unsettled.pop(key, None)
            else:
                again = time.monotonic() + LATER_SECONDS if checked.later else math.inf
                self._unsettled[key] = again
            kept = ("dir_name", "folder", "game_id", "practice", "game_config_identical")
            receipt = {"time_unix": time.time(), "key": key} | {n: record.get(n) for n in kept}
            with open(self.inbox / "receipts.jsonl", "a", encoding="utf-8") as receipts:
                receipts.write(json.dumps(receipt | checked.outcome) + "\n")
            return self._report(key, record)

    def requeue(self) -> list[str]:
        """At startup: the key of every recording that still needs a check, oldest first, for
        the worker's queue: those with no outcome, and those that couldn't be checked. Commits
        and moves a crash cut short are finished on the way."""
        keys = []
        with self._mutex:
            for key, record in self._records():
                unfinished = False
                try:
                    self._finish(key, record)
                except OSError as error:  # One recording's: the others still count.
                    print(f"gth receive: {key[:12]}: {error}", file=sys.stderr)
                    unfinished = True
                if unfinished or (record.get("outcome") or {}).get("status") not in _SETTLED:
                    keys.append(key)
        return keys

    def recheck(self) -> list[str]:
        """Now and then, on the thread that runs :meth:`verify`: the keys of the recordings
        that couldn't be checked, if something a check depends on has changed since the last
        look (a ROM was added, say), else those that only missed the network, or whose check
        failed here, a while ago."""
        with self._mutex:
            unsettled = dict(sorted(self._unsettled.items()))
        if not unsettled:
            return []
        surroundings = self.checker.surroundings()
        if surroundings != self._surroundings:
            self._surroundings = surroundings
            return list(unsettled)
        return [key for key, again in unsettled.items() if again <= time.monotonic()]


def _folder(record: dict[str, Any]) -> str:
    """The name a recording is stored under. Records from before there was a choice have
    none: their own."""
    folder: str = record.get("folder") or record["dir_name"]
    return folder
