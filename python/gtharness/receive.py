"""``gth receive``: the Mac's receiver for recordings the phone uploads over the LAN
(docs/upload.md is the protocol's specification; this module and the app's
``upload/Protocol.kt`` implement it, with shared test vectors).

The protocol is code both sides are held to: the names, sizes and patterns
(:data:`FILE_NAMES`, :data:`MAX_FILE_BYTES`, :func:`check_key`, :func:`check_dir_name`), the
wire types (:class:`Manifest`, :class:`StatusReport`, :class:`Pairing`) and who may connect
(:func:`is_lan_peer`). :class:`Receiver` keeps the inbox and checks everything that enters
it; :class:`ReceiverServer` puts it behind HTTPS; :func:`pair` makes the credentials.

Python only orchestrates here: a recording is opened and replayed in Rust
(``_native.Replayer``), one spawned process per recording (one core per process).
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import hmac
import ipaddress
import json
import multiprocessing
import os
import queue
import re
import secrets
import socket
import ssl
import subprocess
import sys
import threading
import time
import tomllib
import traceback
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from gtharness import _native, cores
from gtharness._args import add_rom_dir
from gtharness.env import GAMES_DIR, find_content
from gtharness.errors import ConfigError, DesyncError, HarnessError
from gtharness.record import check_recording

PROTOCOL_VERSION = 1
"""In ``pairing.json`` and the mDNS TXT record (``v=1``). Bump on an incompatible change."""

SERVICE_TYPE = "_gthrec._tcp"
"""The mDNS service the receiver advertises and the app's ``NsdManager`` looks for."""

DEFAULT_PORT = 47873

PACKAGE = "io.github.zoeyyoussef.gth"
"""The app's package, for ``adb shell run-as`` when pairing."""

FILE_NAMES = ("game.toml", "start.state", "inputs.bin", "checks.bin", "meta.toml")
"""A recording directory's files (docs/recording-format.md), all required. The phone uploads
them in this order: ``meta.toml`` last, as the recorder writes it last."""

MAX_FILE_BYTES = {
    "game.toml": 256 * 1024,
    "meta.toml": 64 * 1024,
    # A start state is the core's savestate, zstd: FBNeo's are the largest, a few MB.
    "start.state": 64 * 1024 * 1024,
    # 5 minutes at 60 fps is 18,000 frames; a recording is refused above MAX_FRAMES anyway.
    "inputs.bin": 16 * 1024 * 1024,
    "checks.bin": 64 * 1024 * 1024,
}
"""The largest body a PUT of each file may have, checked against ``Content-Length`` before a
byte is written. Compressed sizes; decompression has its own caps in ``Recording::open``."""

MAX_FRAMES = 1_000_000
"""A ``meta.frames`` above this is refused at commit, before any replay (a phone recording
is split every 5 minutes, about 18,000 frames)."""

MAX_DIR_NAME_BYTES = 128

MAX_COMMIT_BYTES = 16 * 1024
"""The largest commit body read (a manifest is under 1 KiB): checked against
``Content-Length`` before the body is read or parsed."""

_KEY = re.compile(r"[0-9a-f]{64}")
_DIR_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\.gthrec")


class Refused(Exception):
    """A request the receiver refuses for good: a retry would be refused again. ``code`` is
    the machine-readable reason in the response body, ``status`` the HTTP status."""

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code

    def body(self) -> dict[str, str]:
        """The JSON body of the error response."""
        return {"error": str(self), "code": self.code}


def recording_key(files: Mapping[str, str]) -> str:
    """A recording's key: the SHA-256 of its manifest's lines, ``"<name> <sha256>\\n"`` for
    each of the five files in :data:`FILE_NAMES` order, lowercase hex. It covers every
    file's bytes (``meta.toml`` alone doesn't: it holds no hash of ``inputs.bin`` or
    ``checks.bin``), so a key names exactly one complete recording, and uploading it twice is
    the same requests twice. ``files`` maps each name to its SHA-256 in lowercase hex."""
    lines = "".join(f"{name} {files[name]}\n" for name in FILE_NAMES)
    return hashlib.sha256(lines.encode("ascii")).hexdigest()


def check_key(key: str) -> str:
    """``key`` if it is 64 lowercase hex digits, else :class:`Refused`. Checked before the
    key names anything on disk (``.staging/<key>/``)."""
    if not _KEY.fullmatch(key):
        raise Refused(400, "bad-key", "the key isn't 64 lowercase hex digits")
    return key


def check_file_name(name: str) -> str:
    """``name`` if it is one of a recording's five files, else :class:`Refused`."""
    if name not in FILE_NAMES:
        raise Refused(400, "bad-file-name", f"not a recording file: {name!r}")
    return name


def check_dir_name(name: str) -> str:
    """``name`` if it may name a recording directory, else :class:`Refused`. The client's
    name is kept (rewind clips name their parent by directory name: ``[branch] parent``,
    ``[[rewind]] clip``), so it is checked, never trusted: one path component of plain
    characters ending in ``.gthrec``, no ``..``, at most 128 bytes. The same rule applies to
    the names a recording's ``meta.toml`` gives for its parent and its clips."""
    ok = (
        _DIR_NAME.fullmatch(name) is not None
        and ".." not in name
        and len(name.encode()) <= MAX_DIR_NAME_BYTES
    )
    if not ok:
        raise Refused(422, "bad-dir-name", f"not a recording directory name: {name!r}")
    return name


def is_lan_peer(address: str) -> bool:
    """Whether a peer at ``address`` may talk to the receiver: private (RFC 1918), link-local
    or unique-local (IPv6 ULA) addresses and loopback only. Anything else is refused before
    the token is even looked at, so a receiver that ends up reachable from outside the LAN
    answers nothing useful there."""
    try:
        ip = ipaddress.ip_address(address.split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if ip.is_loopback or ip.is_link_local:
        return True
    if isinstance(ip, ipaddress.IPv4Address):
        return any(
            ip in ipaddress.ip_network(net)
            for net in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
        )
    return ip in ipaddress.ip_network("fc00::/7")


class Status(StrEnum):
    """Where a recording is (docs/upload.md, "Statuses"). The phone deletes its copy only on
    ``verified``; ``desynced`` and ``unverifiable`` copies stay on both sides."""

    UPLOADING = "uploading"
    STORED = "stored"
    VERIFYING = "verifying"
    VERIFIED = "verified"
    DESYNCED = "desynced"
    UNVERIFIABLE = "unverifiable"


@dataclass(frozen=True)
class StatusReport:
    """The body of ``GET /v1/recordings/{key}`` and of a commit's response."""

    status: Status
    missing_files: tuple[str, ...] = ()
    """``uploading`` only: the files the receiver doesn't have yet, in upload order."""
    frame: int | None = None
    """``desynced`` only: the first frame whose check differs."""
    detail: str | None = None
    """``desynced`` only: what differed there."""
    reason: str | None = None
    """``unverifiable`` only: why it couldn't be replayed (no ROM or core on the Mac)."""
    game_config_matches: bool | None = None
    """From commit on: whether the uploaded ``game.toml`` is byte-identical to the repo's
    ``games/<id>/game.toml`` (a mismatch means the APK's game list is stale)."""

    def to_json(self) -> dict[str, Any]:
        """The wire form: ``status`` plus the fields that apply, nothing set to null."""
        body: dict[str, Any] = {"status": self.status.value}
        if self.status is Status.UPLOADING:
            body["missing_files"] = list(self.missing_files)
        for name in ("frame", "detail", "reason", "game_config_matches"):
            value = getattr(self, name)
            if value is not None:
                body[name] = value
        return body


@dataclass(frozen=True)
class Manifest:
    """The body of ``POST /v1/recordings/{key}/commit``: the directory's name and the
    SHA-256 of each of its five files."""

    dir_name: str
    files: dict[str, str] = field(default_factory=dict)

    @classmethod
    def parse(cls, body: bytes) -> Manifest:
        """The manifest in ``body``, every field checked; :class:`Refused` otherwise."""
        try:
            data = json.loads(body)
        except ValueError as error:
            raise Refused(400, "bad-manifest", f"the manifest isn't JSON: {error}") from None
        if not isinstance(data, dict) or set(data) != {"dir_name", "files"}:
            raise Refused(400, "bad-manifest", "a manifest is {dir_name, files}")
        dir_name, files = data["dir_name"], data["files"]
        if not isinstance(dir_name, str) or not isinstance(files, dict):
            raise Refused(400, "bad-manifest", "a manifest is {dir_name: string, files: {}}")
        check_dir_name(dir_name)
        if set(files) != set(FILE_NAMES):
            raise Refused(400, "bad-manifest", "a manifest names exactly the five files")
        for name, digest in files.items():
            if not isinstance(digest, str) or not _KEY.fullmatch(digest):
                raise Refused(400, "bad-manifest", f"{name}: not a lowercase hex SHA-256")
        return cls(dir_name, dict(files))


@dataclass(frozen=True)
class Pairing:
    """``pairing.json``, which ``gth receive pair --adb`` writes into the app's files and
    the app reads (``upload/Pairing.kt``)."""

    host: str
    """The Mac's LAN address when paired: the app's fallback when mDNS finds nothing."""
    port: int
    token: str
    """32 random bytes as 64 hex digits (``secrets.token_hex(32)``): the bearer token."""
    cert_sha256: str
    """SHA-256 of the receiver's certificate in DER, 64 hex digits: what the app pins."""
    name: str
    """The Mac's name, shown in the app's Settings."""

    def to_json(self) -> str:
        return json.dumps(
            {
                "version": PROTOCOL_VERSION,
                "host": self.host,
                "port": self.port,
                "token": self.token,
                "cert_sha256": self.cert_sha256,
                "name": self.name,
            },
            indent=2,
        )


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
        desynced/<dir_name>/
        receipts.jsonl              one line per outcome (a log; ``keys/`` is the truth)

    The rule every method keeps (plan review M3): **no path and no core comes from a client
    field.** ``key`` passes :func:`check_key` before it names ``.staging/<key>`` or
    ``keys/<key>.json``; names pass :func:`check_file_name` and :func:`check_dir_name`;
    ``game_id`` (from the uploaded ``meta.toml``) must be one of ``game_ids``, compared as a
    string. The uploaded ``game.toml`` is client data too, and it names files (content,
    parents, BIOS) and a core: **nothing in it is ever used.** It is only compared, byte
    for byte, with the canonical form (``GameConfig.to_toml()``, what a recorder writes) of
    this checkout's ``games/<game_id>/game.toml``; a replay takes the content, parent and
    BIOS names from the checkout's file and the core from ``lock``, and a recording whose
    ``game.toml`` differs is never replayed (``unverifiable``). Every destination is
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

    def _verified(self, game_id: str, dir_name: str) -> Path:
        if game_id not in self.game_ids:
            raise Refused(422, "bad-recording", f"unknown game {game_id!r}")
        return self._under("verified", game_id, check_dir_name(dir_name))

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
                destination = self._verified(record["game_id"], dir_name)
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

    def _game_config_matches(self, game_id: str, uploaded: Path) -> bool:
        """Whether the ``game.toml`` at ``uploaded`` is the canonical form of this checkout's
        ``games/<game_id>/game.toml`` (what a recorder writes as a recording's
        ``game.toml``). Loaded afresh each time, so a checkout updated while the receiver
        runs counts at once."""
        try:
            path = self.games_dir / game_id / "game.toml"
            checkout = _native.GameConfig.load(path).to_toml().encode()
        except HarnessError:
            return False
        return uploaded.read_bytes() == checkout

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
                staged = _sha256_file(target)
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
                if _sha256_file(staging / name) != manifest.files[name]:
                    raise Refused(422, "bad-recording", f"{name}'s SHA-256 isn't the manifest's")
            meta_bytes = (staging / "meta.toml").read_bytes()
            # 4, before opening: what meta.toml says bounds what opening it costs.
            game_id = _check_meta(meta_bytes, self.game_ids)
            # 3. It opens as a recording: hashes, counts, decompression caps.
            try:
                check_recording(staging)
            except HarnessError as error:
                raise Refused(422, "bad-recording", _without_path(error, staging)) from None
            matches = self._game_config_matches(game_id, staging / "game.toml")
            # 5 and 6. The name is free, and every destination lies under the inbox.
            destinations = [
                self._received(manifest.dir_name),
                self._verified(game_id, manifest.dir_name),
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
                "game_config_matches": matches,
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
        with no desync, ``desynced/`` with its first bad frame, or left in ``received/`` as
        ``unverifiable`` with the reason (no ROM, BIOS or pinned core here, or a
        ``game.toml`` that differs from this checkout's). Each outcome is appended to
        ``receipts.jsonl``. The replay runs in a spawned process (one core per process)
        outside the lock."""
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
            uploaded = self._received(dir_name) / "game.toml"
            matches = uploaded.is_file() and self._game_config_matches(record["game_id"], uploaded)
            if matches != record["game_config_matches"]:
                record["game_config_matches"] = matches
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
                name: record[name] for name in ("dir_name", "game_id", "game_config_matches")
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
                "its game.toml differs from this checkout's: update the app or the checkout"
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
            meta = tomllib.loads((recording / "meta.toml").read_text(encoding="utf-8"))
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
        context = multiprocessing.get_context("spawn")
        receiving, sending = context.Pipe(duplex=False)
        process = context.Process(target=_replay_child, args=(task, sending), daemon=True)
        try:
            process.start()
            sending.close()
            # True once the child answered or died; False when the time is up.
            if not receiving.poll(timeout):
                return unverifiable(f"the replay took over {timeout:.0f} s: stopped")
            result: dict[str, Any] = receiving.recv()
        except EOFError:
            process.join(5)
            return unverifiable(f"the replay's process died (exit code {process.exitcode})")
        finally:
            if process.pid is not None:  # Started.
                if process.is_alive():  # Timed out, or exiting once it has sent its outcome.
                    process.kill()
                process.join()
            receiving.close()
            sending.close()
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


def replay_timeout(frames: int) -> float:
    """Seconds a verify may take for a recording of ``frames`` frames before it is stopped
    (a core that hangs on a crafted start state must not hold up every later recording):
    a minute to load, plus ten seconds per minute of game time at 60 frames a second (6x
    realtime; the slowest game measured, ddp3 on FBNeo, replays at about 21x, docs/upload.md)."""
    return 60.0 + frames / 3600 * 10


def _replay_child(task: dict[str, Any], connection: Any) -> None:
    """The verify's own process: sends :func:`_replay_one`'s outcome, or the error."""
    try:
        result = _replay_one(task)
    except Exception as error:  # The core failed to load, or the recording to open.
        result = {"error": f"{type(error).__name__}: {error}"}
    connection.send(result)
    connection.close()


def _replay_one(task: dict[str, Any]) -> dict[str, Any]:
    """In the verify's own process: replays the recording to its end."""
    replayer = _native.Replayer(
        task["recording_dir"],
        task["core_path"],
        task["content_path"],
        task["system_dir"],
        obs_height=1,
        obs_width=1,
        crop=None,
        rotate=0,
        interpolation="area",
    )
    try:
        replayer.run_to_end()
    except DesyncError as error:
        found = _DESYNC.search(str(error))
        frame = int(found.group(1)) if found else replayer.frame
        return {"status": Status.DESYNCED.value, "frame": frame, "detail": str(error)}
    finally:
        replayer.close()
    return {"status": Status.VERIFIED.value}


_DESYNC = re.compile(r"replay desynced (?:at frame|between frames \d+ and) (\d+)")
"""The check's frame in a `DesyncError` (gth-record's ``desync_message``)."""


def _check_meta(meta_bytes: bytes, game_ids: frozenset[str]) -> str:
    """Commit step 4 on the uploaded ``meta.toml``: at most ``MAX_FRAMES`` frames, a game
    this checkout has, and parent and clip names that pass :func:`check_dir_name`. Returns
    the game's id."""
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
    return game_id


def _without_path(error: Exception, directory: Path) -> str:
    """``error``'s message with the staging directory's path left out: the phone has no use
    for the Mac's paths."""
    return str(error).replace(f"{directory}{os.sep}", "").replace(str(directory), "the upload")


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as file:
        while chunk := file.read(1 << 20):
            digest.update(chunk)
    return digest.hexdigest()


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


# Pairing.


def lan_address() -> str:
    """This machine's address on the LAN: the source address of its default route (a UDP
    socket "connected" to a documentation address sends nothing), if it is a LAN address."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        try:
            probe.connect(("192.0.2.1", 9))
            address = str(probe.getsockname()[0])
        except OSError as error:
            raise ConfigError(f"no LAN address (no network?): {error}; pass --bind") from None
    if not is_lan_peer(address) or ipaddress.ip_address(address).is_loopback:
        raise ConfigError(f"{address} isn't a LAN address; pass --bind")
    return address


def _receiver_dir(config_dir: Path) -> Path:
    return config_dir / "receiver"


def _create_secret(path: Path, make: Any) -> bytes:
    """``path``'s bytes, or ``make()``'s written to it with 0600 permissions if it doesn't
    exist yet."""
    if path.exists():
        return path.read_bytes()
    data: bytes = make()
    _write_durably(path, data, 0o600)
    path.chmod(0o600)
    return data


def _make_key() -> bytes:
    key = ec.generate_private_key(ec.SECP256R1())
    return key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )


def _make_certificate(key_pem: bytes) -> bytes:
    key = serialization.load_pem_private_key(key_pem, password=None)
    assert isinstance(key, ec.EllipticCurvePrivateKey)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "gth receive")])
    now = datetime.datetime.now(datetime.UTC)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        # The phone pins the certificate itself, so it never needs renewing.
        .not_valid_after(now + datetime.timedelta(days=100 * 365))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )
    return certificate.public_bytes(serialization.Encoding.PEM)


@dataclass(frozen=True)
class Credentials:
    """The receiver's certificate, its key and the bearer token, in
    ``<config dir>/receiver/``."""

    cert_path: Path
    key_path: Path
    token: str
    cert_sha256: str


def credentials(config_dir: Path, create: bool) -> Credentials:
    """The receiver's credentials; with ``create``, made first where missing (once: they are
    reused after, so the phone stays paired). Raises ConfigError if they are missing."""
    directory = _receiver_dir(config_dir)
    key_path, cert_path, token_path = (
        directory / "key.pem",
        directory / "cert.pem",
        directory / "token",
    )
    if create:
        directory.mkdir(parents=True, exist_ok=True)
        if os.name == "posix":
            directory.chmod(0o700)
        key_pem = _create_secret(key_path, _make_key)
        _create_secret(cert_path, lambda: _make_certificate(key_pem))
        _create_secret(token_path, lambda: secrets.token_hex(32).encode())
    elif not all(path.is_file() for path in (key_path, cert_path, token_path)):
        raise ConfigError(f"the receiver isn't paired: no credentials in {directory}")
    certificate = x509.load_pem_x509_certificate(cert_path.read_bytes())
    der = certificate.public_bytes(serialization.Encoding.DER)
    token = token_path.read_text(encoding="ascii").strip()
    if not _KEY.fullmatch(token):
        raise ConfigError(f"{token_path} isn't 64 hex digits")
    return Credentials(cert_path, key_path, token, hashlib.sha256(der).hexdigest())


def pair(config_dir: Path, port: int, adb: bool, host: str | None = None) -> Pairing:
    """``gth receive pair``: makes (or reuses) the receiver's certificate and token in
    ``<config_dir>/receiver/`` and returns the pairing; with ``adb``, also writes it into
    the app (a debuggable build) and reads it back. ``host`` defaults to
    :func:`lan_address`, the address ``serve`` binds."""
    made = credentials(config_dir, create=True)
    pairing = Pairing(
        host=host or lan_address(),
        port=port,
        token=made.token,
        cert_sha256=made.cert_sha256,
        name=socket.gethostname().removesuffix(".local"),
    )
    if adb:
        text = pairing.to_json()
        run_as = ["adb", "shell", "run-as", PACKAGE]
        try:
            subprocess.run(
                [*run_as, "sh", "-c", "'cat > files/pairing.json'"],
                input=text.encode(),
                capture_output=True,
                check=True,
                timeout=60,
            )
            back = subprocess.run(
                [*run_as, "cat", "files/pairing.json"],
                capture_output=True,
                check=True,
                timeout=60,
            ).stdout
        except (OSError, subprocess.SubprocessError) as error:
            # Not the error itself: CalledProcessError's text would carry its input.
            raise ConfigError(
                f"adb couldn't write the pairing into {PACKAGE} ({type(error).__name__}): is"
                " the phone connected, with USB debugging on and a debug build installed?"
            ) from None
        if back.replace(b"\r\n", b"\n").strip() != text.encode().strip():
            raise ConfigError(f"the pairing read back from {PACKAGE} differs from what was sent")
    return pairing


# Serving.


class _Body:
    """A request body: never more than ``Content-Length`` bytes of the connection."""

    def __init__(self, stream: Any, length: int) -> None:
        self.stream = stream
        self.left = length

    def read(self, size: int) -> bytes:
        data: bytes = self.stream.read(min(size, self.left))
        self.left -= len(data)
        return data


LINGER_SECONDS = 2.0
LINGER_BYTES = 1 << 20


def _linger(connection: socket.socket) -> None:
    """Closes a connection without losing the answer just sent: a close with request bytes
    still unread (a body refused before it was read) makes TCP send a reset, which can
    discard the answer before the client has read it. So the sending side is shut first
    (the client sees the end of the answer), then what the client still sends is read and
    discarded, at most ``LINGER_BYTES`` for at most ``LINGER_SECONDS``, until it closes."""
    try:
        # On a TLS socket this drops TLS (no close_notify) and shuts the TCP side; what is
        # read after it is the raw, still-encrypted stream, discarded unread.
        connection.shutdown(socket.SHUT_WR)
        deadline = time.monotonic() + LINGER_SECONDS
        left = LINGER_BYTES
        while left > 0 and (wait := deadline - time.monotonic()) > 0:
            connection.settimeout(wait)
            data = connection.recv(min(left, 65536))
            if not data:
                break
            left -= len(data)
    except OSError:
        pass  # Reset, timed out or already gone: nothing left to protect.
    finally:
        connection.close()


_GET = re.compile(r"/v1/recordings/([^/]+)")
_PUT = re.compile(r"/v1/recordings/([^/]+)/files/([^/]+)")
_POST = re.compile(r"/v1/recordings/([^/]+)/commit")


class _Handler(BaseHTTPRequestHandler):
    server: ReceiverServer
    protocol_version = "HTTP/1.1"
    timeout = 120  # seconds of silence before a connection is dropped
    server_version = "gth-receive"
    sys_version = ""

    def setup(self) -> None:
        # The TLS handshake runs here, in the request's thread, so a slow client never holds
        # up accept().
        self.request.settimeout(self.timeout)
        self.request = self.server.context.wrap_socket(self.request, server_side=True)
        super().setup()

    def finish(self) -> None:
        try:
            super().finish()
        finally:
            _linger(self.request)

    def do_GET(self) -> None:
        self._handle("GET")

    def do_PUT(self) -> None:
        self._handle("PUT")

    def do_POST(self) -> None:
        self._handle("POST")

    def _handle(self, method: str) -> None:
        body: _Body | None = None
        try:
            if not is_lan_peer(str(self.client_address[0])):
                raise Refused(403, "forbidden-peer", "only peers on the LAN may connect")
            given = self.headers.get("Authorization", "").encode("latin-1", "replace")
            expected = f"Bearer {self.server.token}".encode()
            if not hmac.compare_digest(given, expected):
                raise Refused(401, "unauthorized", "a missing or wrong token")
            if method != "GET":
                body = _Body(self.rfile, self._content_length())
            status, answer = 200, self._route(method, body)
        except Refused as refused:
            status, answer = refused.status, refused.body()
        except ConnectionError:
            self.close_connection = True
            return
        except Exception:
            traceback.print_exc()
            status, answer = 500, {"error": "internal error", "code": "internal"}
        if method != "GET" and status != 403:
            body = self._drain(body)
        if method != "GET" and (status == 403 or body is None or body.left):
            self.close_connection = True
        self._respond(status, answer)

    def _drain(self, body: _Body | None) -> _Body | None:
        """Reads and discards what is left of a body within its request's cap, so a client
        that sends the whole body before reading gets the answer rather than a reset (a
        refusal, or a PUT of content already there). A body with no usable length, or over
        the cap, is never read: the connection closes after the answer instead. Returns the
        body, None if it has no usable length."""
        if body is None:
            try:
                body = _Body(self.rfile, self._content_length())
            except Refused:
                return None
        if body.left > self._cap():
            return body
        try:
            while body.left and body.read(1 << 20):
                pass
        except OSError:
            pass  # body.left stays nonzero: the connection closes.
        return body

    def _cap(self) -> int:
        """The most bytes of this request's body drained before a refusal: the file's cap
        for a PUT of one of the five files, the commit's cap for anything else."""
        if self.command == "PUT" and (found := _PUT.fullmatch(self.path)):
            return MAX_FILE_BYTES.get(found.group(2), MAX_COMMIT_BYTES)
        return MAX_COMMIT_BYTES

    def _content_length(self) -> int:
        """The body's length, before a byte of it is read: 411 without one (chunked
        bodies included)."""
        length = self.headers.get("Content-Length")
        if self.headers.get("Transfer-Encoding") is not None or length is None:
            raise Refused(411, "length-required", "a body needs a Content-Length")
        if not length.isascii() or not length.isdigit():
            raise Refused(411, "length-required", "Content-Length isn't a number")
        return int(length)

    def _route(self, method: str, body: _Body | None) -> dict[str, Any]:
        path = self.path
        if method == "GET" and (found := _GET.fullmatch(path)):
            return self.server.receiver.status(found.group(1)).to_json()
        if method == "PUT" and body is not None and (found := _PUT.fullmatch(path)):
            key, name = found.groups()
            sha256 = self.headers.get("X-Sha256", "")
            self.server.receiver.put_file(key, name, sha256, body.left, body)
            return {"stored": True}
        if method == "POST" and body is not None and (found := _POST.fullmatch(path)):
            check_key(found.group(1))
            if body.left > MAX_COMMIT_BYTES:
                raise Refused(413, "too-large", f"a commit is at most {MAX_COMMIT_BYTES} bytes")
            data = body.read(body.left)
            while body.left and (more := body.read(body.left)):
                data += more
            if body.left:
                raise ConnectionError("the commit's body ended early")
            manifest = Manifest.parse(data)
            return self.server.receiver.commit(found.group(1), manifest).to_json()
        raise Refused(404, "not-found", f"no such request: {method} {path}")

    def _respond(self, status: int, body: dict[str, Any]) -> None:
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        if self.close_connection:
            self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, format: str, *args: Any) -> None:
        # The request line and status only: never a header (the token is one).
        sys.stderr.write(f"gth receive: {self.client_address[0]} {format % args}\n")


class ReceiverServer(ThreadingHTTPServer):
    """The HTTPS server in front of a :class:`Receiver`, and its verify worker: one thread
    that replays one recording at a time (the receiver's lock serialises it with the
    requests). Bound to ``bind``, which may not be an unspecified address (``0.0.0.0``)."""

    daemon_threads = True

    def __init__(self, receiver: Receiver, made: Credentials, bind: str, port: int) -> None:
        try:
            address = ipaddress.ip_address(bind)
        except ValueError:
            raise ConfigError(f"--bind {bind!r} isn't an IP address") from None
        if address.is_unspecified:
            raise ConfigError(f"refusing to bind {bind}: give the LAN interface's address")
        self.address_family = socket.AF_INET6 if address.version == 6 else socket.AF_INET
        self.receiver = receiver
        self.token = made.token
        self.context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.context.minimum_version = ssl.TLSVersion.TLSv1_2
        self.context.load_cert_chain(made.cert_path, made.key_path)
        super().__init__((bind, port), _Handler)
        self._worker = threading.Thread(target=self._verify_all, name="gth-verify", daemon=True)

    def start_worker(self) -> None:
        """Queues what :meth:`Receiver.requeue` finds, then starts the verify worker."""
        for dir_name in self.receiver.requeue():
            self.receiver.pending.put(dir_name)
        self._worker.start()

    def stop_worker(self) -> None:
        """Stops the worker after the verify it is running, if any."""
        if self._worker.is_alive():
            self.receiver.pending.put("")
            self._worker.join()

    def handle_error(self, request: Any, client_address: Any) -> None:
        """One line, not a traceback, for a connection that failed before a request (a TLS
        handshake with a port scanner, or a phone pinning another certificate)."""
        error = sys.exc_info()[1]
        if isinstance(error, (ssl.SSLError, OSError)):
            print(f"gth receive: {client_address[0]}: {error}", file=sys.stderr)
        else:
            super().handle_error(request, client_address)

    def _verify_all(self) -> None:
        while dir_name := self.receiver.pending.get():
            try:
                report = self.receiver.verify(dir_name)
                print(f"gth receive: {dir_name}: {report.status.value}", file=sys.stderr)
            except Exception:
                traceback.print_exc()


def _advertise(port: int) -> subprocess.Popen[bytes] | None:
    """Advertises the receiver over mDNS with macOS's ``dns-sd -R`` (a child process, stopped
    on exit). Other OSes: none; the phone falls back to the paired host."""
    if sys.platform != "darwin":
        print("gth receive: no mDNS advert on this OS: the phone uses the paired host")
        return None
    name = f"gth receive on {socket.gethostname().removesuffix('.local')}"
    command = ["dns-sd", "-R", name, SERVICE_TYPE, "local", str(port), f"v={PROTOCOL_VERSION}"]
    try:
        return subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError as error:
        print(f"gth receive: no mDNS advert ({error}): the phone uses the paired host")
        return None


def serve(receiver: Receiver, config_dir: Path, bind: str | None, port: int) -> int:
    """``gth receive serve``: the HTTPS server and its verify worker, until interrupted."""
    made = credentials(config_dir, create=False)
    bind = bind or lan_address()
    server = ReceiverServer(receiver, made, bind, port)
    loopback = ipaddress.ip_address(server.server_address[0]).is_loopback
    advert = None if loopback else _advertise(server.server_address[1])
    print(
        f"gth receive: https://{bind}:{server.server_address[1]}/v1, inbox {receiver.inbox},"
        f" certificate SHA-256 {made.cert_sha256}"
    )
    try:
        server.start_worker()
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        if advert is not None:
            advert.terminate()
            advert.wait()
    return 0


def add_parser(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Adds ``gth receive`` to the ``gth`` command line."""
    parser = commands.add_parser(
        "receive",
        help="receive recordings from the phone over the LAN and verify them",
        description="The Mac's receiver for the Android app's uploads (docs/upload.md). "
        "Exit status: 0 on success, 2 on a usage or config error.",
    )
    actions = parser.add_subparsers(dest="action", required=True)
    pairing = actions.add_parser(
        "pair", help="make the receiver's certificate and token, and pair the phone"
    )
    pairing.add_argument("--port", type=int, default=DEFAULT_PORT)
    pairing.add_argument(
        "--host", help="the address the phone falls back to (default: the LAN interface's)"
    )
    pairing.add_argument(
        "--adb", action="store_true", help="write the pairing into the app over adb"
    )
    serving = actions.add_parser("serve", help="run the receiver")
    serving.add_argument("--inbox", type=Path, required=True, help="where recordings land")
    serving.add_argument(
        "--data-dir", type=Path, required=True, help="data directory with the pinned cores"
    )
    add_rom_dir(serving)
    serving.add_argument("--port", type=int, default=DEFAULT_PORT)
    serving.add_argument("--bind", help="address to bind (default: the LAN interface's)")


def config_dir() -> Path:
    """The user config file's directory (``_native.user_config_path()``), which holds the
    receiver's credentials in ``receiver/``."""
    path = _native.user_config_path()
    if path is None:
        raise ConfigError("no config directory: set GTH_CONFIG, or HOME (APPDATA on Windows)")
    return path.parent


def main(args: argparse.Namespace) -> int:
    """Runs ``gth receive``."""
    try:
        if args.action == "pair":
            pairing = pair(config_dir(), args.port, args.adb, args.host)
            where = f"written into {PACKAGE}" if args.adb else "not sent (no --adb)"
            print(
                f"gth receive: paired as {pairing.host}:{pairing.port}, certificate SHA-256"
                f" {pairing.cert_sha256}; pairing.json {where}"
            )
            return 0
        lock = _native.CoresLock.load(cores.LOCK)
        receiver = Receiver(args.inbox, args.data_dir, args.rom_dir, GAMES_DIR, lock)
        return serve(receiver, config_dir(), args.bind, args.port)
    except (ConfigError, OSError) as error:
        print(f"gth receive {args.action}: {error}", file=sys.stderr)
        return 2
