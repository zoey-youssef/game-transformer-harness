"""``gth receive``'s command line: ``pair``, ``serve``, ``check`` and ``publish``."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from gtharness import _native, cores
from gtharness._args import add_games_dir, add_rom_dir
from gtharness.errors import ConfigError
from gtharness.receive._durable import _write_durably
from gtharness.receive.checking import Checker, check_all
from gtharness.receive.inbox import Receiver
from gtharness.receive.offers import Address, GameFiles, Offers
from gtharness.receive.pairing import pair
from gtharness.receive.protocol import DEFAULT_PORT, PACKAGE
from gtharness.receive.published import Published
from gtharness.receive.publishing import build_tools, publish
from gtharness.receive.releases import Releases
from gtharness.receive.server import Stop, serve


def add_parser(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Adds ``gth receive`` to the ``gth`` command line."""
    parser = commands.add_parser(
        "receive",
        help="receive recordings from the phone over the LAN and verify them",
        description="The Mac's receiver for the Android app's uploads (docs/upload.md). "
        "Exit status: 0 on success, 1 when check finds a recording that isn't verified, 2 on a "
        "usage or config error.",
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
    _add_checked_with(serving)
    serving.add_argument("--port", type=int, default=DEFAULT_PORT)
    serving.add_argument("--bind", help="address to bind (default: the LAN interface's)")
    _add_credentials_dir(serving)
    serving.add_argument(
        "--releases-dir",
        type=Path,
        help="the app's builds (gth receive publish): offers the phone the newest",
    )
    serving.add_argument(
        "--offer-games",
        action="store_true",
        help="let the paired phone download the ROM and BIOS files of the games whose files"
        " pass the audit; needs --rom-dir",
    )
    serving.add_argument(
        "--also-at",
        action="append",
        default=[],
        metavar="HOST[:PORT]",
        help="another address the phone should try for this receiver, such as the one it is"
        " about to move to (repeatable)",
    )
    serving.add_argument(
        "--lan-only",
        action="store_true",
        help="refuse a tailnet's devices (100.64.0.0/10), which are accepted like the LAN's"
        " otherwise",
    )
    checking = actions.add_parser(
        "check",
        help="replay every recording in a folder, and say which are verified",
        description="Checks recordings as the receiver does, without a receiver: before moving it"
        " to another machine, say (docs/upload.md). Changes nothing in the folder.",
    )
    checking.add_argument("recordings", type=Path, help="looked through with its subfolders")
    _add_checked_with(checking)
    publishing = actions.add_parser(
        "publish",
        help="check an app build and put it in the releases folder",
        description="Run where the app is built: it needs the Android build tools. Changes"
        ' nothing unless every check passes (docs/upload.md, "App releases").',
    )
    publishing.add_argument("apk", type=Path)
    publishing.add_argument("--releases-dir", type=Path, required=True)
    publishing.add_argument(
        "--commit", required=True, help="the full hash of the commit the APK was built from"
    )
    publishing.add_argument(
        "--build-tools", type=Path, help="default: the newest in ANDROID_HOME/build-tools"
    )


def _add_checked_with(parser: argparse.ArgumentParser) -> None:
    """The options that say what recordings are checked with (:func:`_checker`)."""
    parser.add_argument(
        "--data-dir", type=Path, required=True, help="system/ with the BIOS files; keeps the cores"
    )
    add_rom_dir(parser)
    add_games_dir(parser)
    parser.add_argument(
        "--lock", type=Path, default=cores.LOCK, help="default: the checkout's cores.lock"
    )


def _checker(args: argparse.Namespace) -> Checker:
    """What :func:`_add_checked_with`'s options name, and what the repo has published."""
    lock = _native.CoresLock.load(args.lock)
    return Checker(args.data_dir, args.rom_dir, args.games_dir, lock, Published())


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
        if args.action == "publish":
            tools = build_tools(args.build_tools)
            release = publish(args.apk, args.releases_dir, args.commit, tools)
            print(
                f"gth receive: published {release.version_name} ({release.version_code}), SHA-256"
                f" {release.sha256}, signer {release.signer_sha256}: {release.directory}"
            )
            return 0
        if args.action == "check":
            return 0 if check_all(_checker(args), args.recordings, print) else 1
        if args.offer_games and args.rom_dir is None:
            raise ConfigError("--offer-games needs --rom-dir: name the folder to offer from")
        also_at = tuple(Address.parse(text) for text in args.also_at)
        stop = Stop.install()
        receiver = Receiver(args.inbox, _checker(args))
        releases = None if args.releases_dir is None else Releases(args.releases_dir)
        games = None
        if args.offer_games:
            system = args.data_dir / "system"
            games = GameFiles(releases, args.games_dir, args.rom_dir, system)
        offers = Offers(releases, games, also_at)
        directory = credentials_dir(args.credentials_dir)
        return serve(receiver, directory, args.bind, args.port, stop, offers, args.lan_only)
    except (ConfigError, OSError) as error:
        print(f"gth receive {args.action}: {error}", file=sys.stderr)
        return 2
