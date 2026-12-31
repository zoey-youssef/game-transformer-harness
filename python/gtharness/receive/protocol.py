"""The upload protocol's names, caps and checks, and its wire types (docs/upload.md): the
code both sides are held to, with the app's ``upload/Protocol.kt`` and the shared test
vectors."""

from __future__ import annotations

import hashlib
import ipaddress
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from gtharness import _native

PROTOCOL_VERSION = 1
"""In ``pairing.json`` and the mDNS TXT record (``v=1``). Bump on an incompatible change."""

SERVICE_TYPE = "_gthrec._tcp"
"""The mDNS service the receiver advertises and the app's ``NsdManager`` looks for."""

DEFAULT_PORT = 47873

PACKAGE = "io.github.zoeyyoussef.gth"
"""The app's package, for ``adb shell run-as`` when pairing."""

FILE_NAMES = _native.RECORDING_FILES
"""A recording directory's files (`gth_record::RECORDING_FILES`), all required. The phone uploads
them in this order: ``meta.toml`` last, as the recorder writes it last."""

MAX_FILE_BYTES = {
    _native.GAME_TOML: 256 * 1024,
    _native.META_TOML: 64 * 1024,
    # A start state is the core's savestate, zstd: FBNeo's are the largest, a few MB.
    _native.START_STATE: 64 * 1024 * 1024,
    # 5 minutes at 60 fps is 18,000 frames; a recording is refused above MAX_FRAMES anyway.
    _native.INPUTS_BIN: 16 * 1024 * 1024,
    _native.CHECKS_BIN: 64 * 1024 * 1024,
}
"""The largest body a PUT of each file may have, checked against ``Content-Length`` before a
byte is written. Compressed sizes; decompression has its own caps in ``Recording::open``."""

MAX_FRAMES = 1_000_000
"""A recording whose ``meta.frames`` is above this is stored but never replayed (a phone
recording is split every 5 minutes, about 18,000 frames)."""

RECORDING_SUFFIX = _native.RECORDING_SUFFIX
"""What a recording directory's name ends with (`gth_record::RECORDING_SUFFIX`)."""

MAX_DIR_NAME_BYTES = _native.MAX_DIR_NAME_BYTES
"""The longest recording directory name accepted (`gth_record::MAX_DIR_NAME_BYTES`)."""

MAX_COMMIT_BYTES = 16 * 1024
"""The largest commit body read (a manifest is under 1 KiB): checked against
``Content-Length`` before the body is read or parsed."""

_KEY = re.compile(r"[0-9a-f]{64}")


class Refused(Exception):
    """A request the receiver refuses: for good with a 4xx ``status`` (a retry would be refused
    again), for now with a 5xx. ``code`` is the machine-readable reason in the response body."""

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
    ``[[rewind]] clip``), so it is checked, never trusted, by the rule of
    `gth_record::is_recording_dir_name` (one plain path component; its doc comment states
    the rule). The same rule applies to the names a recording's ``meta.toml`` gives for its
    parent and its clips. A non-ASCII name fails it, and is refused before reaching Rust:
    JSON can carry a lone surrogate, which isn't a Rust string."""
    if not name.isascii() or not _native.is_recording_dir_name(name):
        raise Refused(422, "bad-dir-name", f"not a recording directory name: {name!r}")
    return name


_LAN = tuple(
    ipaddress.ip_network(net)
    for net in (
        *("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"),  # private (RFC 1918)
        *("127.0.0.0/8", "169.254.0.0/16"),  # loopback, link-local
        *("::1/128", "fe80::/10", "fc00::/7"),  # the same, and unique-local (ULA)
    )
)

TAILNET = ipaddress.ip_network("100.64.0.0/10")
"""Where a tailnet's devices have their IPv4 addresses: shared address space (RFC 6598), which
internet providers also use for their own NAT."""


def _peer(address: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    """The IP address of a peer as its socket gives it: without an IPv6 zone, and as IPv4 if it
    is an IPv4-mapped one. None if it is none."""
    try:
        ip = ipaddress.ip_address(address.split("%", 1)[0])
    except ValueError:
        return None
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return ip.ipv4_mapped
    return ip


def is_lan_peer(address: str) -> bool:
    """Whether ``address`` is on the LAN: private (RFC 1918), link-local or unique-local (IPv6
    ULA) addresses and loopback only. The receiver refuses any peer that is neither this nor
    :func:`is_tailnet_peer` before the token is even looked at, so one that ends up reachable
    from the internet answers nothing useful there."""
    ip = _peer(address)
    return ip is not None and any(ip in network for network in _LAN)


def is_tailnet_peer(address: str) -> bool:
    """Whether ``address`` is in :data:`TAILNET`. The receiver accepts these too, unless it runs
    with ``--lan-only`` (docs/upload.md, "From a tailnet")."""
    ip = _peer(address)
    return ip is not None and ip in TAILNET


class Status(StrEnum):
    """Where a recording is (docs/upload.md, "Statuses"). From ``stored`` on it is safe here.
    The phone deletes its copy only on ``verified``."""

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

    def to_json(self) -> dict[str, Any]:
        """The wire form: ``status`` plus the fields that apply, nothing set to null."""
        body: dict[str, Any] = {"status": self.status.value}
        if self.status is Status.UPLOADING:
            body["missing_files"] = list(self.missing_files)
        for name in ("frame", "detail", "reason"):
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
    """The name of the machine it was paired on. The TV player also looks for ``<name>.local``; the
    app shows none, since the receiver may have moved."""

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
