"""Pairing: the receiver's certificate, key and bearer token, ``gth receive pair`` and the
pairing it writes into the app over adb."""

from __future__ import annotations

import datetime
import hashlib
import ipaddress
import os
import secrets
import socket
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from gtharness.errors import ConfigError
from gtharness.receive._durable import _write_durably
from gtharness.receive.protocol import _KEY, PACKAGE, Pairing, is_lan_peer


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
