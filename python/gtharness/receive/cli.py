"""``gth receive``'s command line: ``pair`` and ``serve``."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from gtharness import _native, cores
from gtharness._args import add_games_dir, add_rom_dir
from gtharness.errors import ConfigError
from gtharness.receive._durable import _write_durably
from gtharness.receive.checking import Checker
from gtharness.receive.inbox import Receiver
from gtharness.receive.pairing import pair
from gtharness.receive.protocol import DEFAULT_PORT, PACKAGE
from gtharness.receive.published import Published
from gtharness.receive.server import Stop, serve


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
    pairing.add_argument(
        "--file",
        type=Path,
        help="write the pairing to this file, for the TV player; it holds the token, so move it"
        " there over a safe channel and delete it here",
    )
    _add_credentials_dir(pairing)
    serving = actions.add_parser("serve", help="run the receiver")
    serving.add_argument("--inbox", type=Path, required=True, help="where recordings land")
    serving.add_argument(
        "--data-dir", type=Path, required=True, help="data directory with the pinned cores"
    )
    add_rom_dir(serving)
    serving.add_argument("--port", type=int, default=DEFAULT_PORT)
    serving.add_argument("--bind", help="address to bind (default: the LAN interface's)")
    _add_credentials_dir(serving)
    add_games_dir(serving)
    serving.add_argument(
        "--lock", type=Path, default=cores.LOCK, help="default: the checkout's cores.lock"
    )


def _add_credentials_dir(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--credentials-dir",
        type=Path,
        help="the receiver's certificate, key and token (default: receiver/ in the user config"
        " file's directory)",
    )


def credentials_dir(given: Path | None) -> Path:
    """``--credentials-dir``, or ``receiver/`` in the user config file's directory
    (``_native.user_config_path()``)."""
    if given is not None:
        return given
    path = _native.user_config_path()
    if path is None:
        raise ConfigError(
            "no config directory: pass --credentials-dir, or set GTH_CONFIG or HOME (APPDATA"
            " on Windows)"
        )
    return path.parent / "receiver"


def main(args: argparse.Namespace) -> int:
    """Runs ``gth receive``."""
    try:
        if args.action == "pair":
            directory = credentials_dir(args.credentials_dir)
            pairing = pair(directory, args.port, args.adb, args.host)
            written = [f"written into {PACKAGE}"] if args.adb else []
            if args.file is not None:
                _write_durably(args.file, pairing.to_json().encode(), 0o600)
                written.append(f"written to {args.file}")
            where = " and ".join(written) or "not sent (no --adb or --file)"
            print(
                f"gth receive: paired as {pairing.host}:{pairing.port}, certificate SHA-256"
                f" {pairing.cert_sha256}; pairing.json {where}"
            )
            return 0
        stop = Stop.install()
        lock = _native.CoresLock.load(args.lock)
        checker = Checker(args.data_dir, args.rom_dir, args.games_dir, lock, Published())
        receiver = Receiver(args.inbox, checker)
        return serve(receiver, credentials_dir(args.credentials_dir), args.bind, args.port, stop)
    except (ConfigError, OSError) as error:
        print(f"gth receive {args.action}: {error}", file=sys.stderr)
        return 2
