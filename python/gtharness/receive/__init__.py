"""``gth receive``: the Mac's receiver for recordings the phone uploads over the LAN
(docs/upload.md is the protocol's specification; this package and the app's
``upload/Protocol.kt`` implement it, with shared test vectors).

The protocol is code both sides are held to: the names, sizes and patterns
(:data:`FILE_NAMES`, :data:`MAX_FILE_BYTES`, :func:`check_key`, :func:`check_dir_name`), the
wire types (:class:`Manifest`, :class:`StatusReport`, :class:`Pairing`) and who may connect
(:func:`is_lan_peer`, :func:`is_tailnet_peer`). :class:`Receiver` keeps the inbox: it stores
every complete upload, and files it once :class:`Checker` has replayed it;
:class:`ReceiverServer` puts it behind HTTPS; :func:`pair` makes the credentials.

Python only orchestrates here: a recording is opened and replayed in Rust
(``_native.Replayer``), one spawned process per recording (one core per process).

One module per concern, each name re-exported here:

- ``protocol``: the names, caps and checks, and the wire types;
- ``inbox``: :class:`Receiver`, the inbox;
- ``checking``: :class:`Checker`, what a stored recording is checked with;
- ``published``: :class:`Published`, the pins and settings of main's history, and
  :class:`Builds`, the core builds fetched for a check;
- ``replay``: the check's replay in its own process, and its timeout;
- ``pairing``: the credentials, :func:`pair` and the LAN address;
- ``server``: :class:`ReceiverServer`, the mDNS advert and :func:`serve`;
- ``releases``: :class:`Releases`, the app builds in the releases folder;
- ``offers``: :class:`Offers`, what the phone may download: the newest app, the games' files;
- ``publishing``: :func:`publish`, which checks a build and puts it there;
- ``cli``: ``gth receive pair``, ``serve`` and ``publish``;
- ``_durable``: writes and renames that survive a power cut.
"""

from gtharness.errors import ConfigError
from gtharness.receive.checking import Checker
from gtharness.receive.cli import add_parser, credentials_dir, main
from gtharness.receive.inbox import Receiver
from gtharness.receive.offers import Address, GameFiles, Offers
from gtharness.receive.pairing import Credentials, credentials, lan_address, pair
from gtharness.receive.protocol import (
    DEFAULT_PORT,
    FILE_NAMES,
    MAX_COMMIT_BYTES,
    MAX_DIR_NAME_BYTES,
    MAX_FILE_BYTES,
    MAX_FRAMES,
    PACKAGE,
    PROTOCOL_VERSION,
    SERVICE_TYPE,
    Manifest,
    Pairing,
    Refused,
    Status,
    StatusReport,
    check_dir_name,
    check_file_name,
    check_key,
    is_lan_peer,
    is_tailnet_peer,
    recording_key,
)
from gtharness.receive.published import Builds, Published
from gtharness.receive.publishing import publish
from gtharness.receive.releases import Release, Releases, version_code
from gtharness.receive.replay import replay_timeout
from gtharness.receive.server import LINGER_BYTES, LINGER_SECONDS, ReceiverServer, Stop, serve

__all__ = [
    "DEFAULT_PORT",
    "FILE_NAMES",
    "LINGER_BYTES",
    "LINGER_SECONDS",
    "MAX_COMMIT_BYTES",
    "MAX_DIR_NAME_BYTES",
    "MAX_FILE_BYTES",
    "MAX_FRAMES",
    "PACKAGE",
    "PROTOCOL_VERSION",
    "SERVICE_TYPE",
    "Address",
    "Builds",
    "Checker",
    "ConfigError",
    "Credentials",
    "GameFiles",
    "Manifest",
    "Offers",
    "Pairing",
    "Published",
    "Receiver",
    "ReceiverServer",
    "Refused",
    "Release",
    "Releases",
    "Status",
    "StatusReport",
    "Stop",
    "add_parser",
    "check_dir_name",
    "check_file_name",
    "check_key",
    "credentials",
    "credentials_dir",
    "is_lan_peer",
    "is_tailnet_peer",
    "lan_address",
    "main",
    "pair",
    "publish",
    "recording_key",
    "replay_timeout",
    "serve",
    "version_code",
]
