"""``gth receive pair`` (docs/upload.md): the credentials, the pairing over adb and the
command."""

import hashlib
import json
import os
import ssl
import subprocess
from pathlib import Path

import pytest

from gtharness import receive
from gtharness.cli import main


def test_pairing_makes_credentials_once(tmp_path: Path):
    directory = tmp_path / "credentials"
    first = receive.pair(directory, receive.DEFAULT_PORT, adb=False, host="192.168.1.20")
    again = receive.pair(directory, 1234, adb=False, host="192.168.1.20")
    assert (again.token, again.cert_sha256) == (first.token, first.cert_sha256)
    assert again.port == 1234
    assert len(first.token) == 64 and int(first.token, 16) >= 0
    der = ssl.PEM_cert_to_DER_cert((directory / "cert.pem").read_text(encoding="ascii"))
    assert hashlib.sha256(der).hexdigest() == first.cert_sha256
    if os.name == "posix":
        assert directory.stat().st_mode & 0o777 == 0o700
        for name in ("key.pem", "cert.pem", "token"):
            assert (directory / name).stat().st_mode & 0o777 == 0o600, name


def test_pairing_over_adb_writes_and_reads_back(tmp_path: Path, monkeypatch):
    calls: list[list[str]] = []
    written: dict[str, bytes] = {}

    def fake_run(command: list[str], **kwargs) -> subprocess.CompletedProcess[bytes]:
        calls.append(command)
        if "cat > files/pairing.json" in command[-1]:
            written["pairing"] = kwargs["input"]
            return subprocess.CompletedProcess(command, 0, b"", b"")
        return subprocess.CompletedProcess(
            command, 0, written["pairing"].replace(b"\n", b"\r\n"), b""
        )

    monkeypatch.setattr("gtharness.receive.pairing.subprocess.run", fake_run)
    pairing = receive.pair(tmp_path, receive.DEFAULT_PORT, adb=True, host="10.0.0.2")
    assert json.loads(written["pairing"])["token"] == pairing.token
    assert calls[0][:4] == ["adb", "shell", "run-as", receive.PACKAGE]

    def failing(command: list[str], **kwargs) -> subprocess.CompletedProcess[bytes]:
        raise subprocess.CalledProcessError(1, command)

    monkeypatch.setattr("gtharness.receive.pairing.subprocess.run", failing)
    with pytest.raises(receive.ConfigError, match="adb couldn't write") as error:
        receive.pair(tmp_path, receive.DEFAULT_PORT, adb=True, host="10.0.0.2")
    assert pairing.token not in str(error.value)


def test_the_command_pairs_and_never_prints_the_token(
    tmp_path: Path, monkeypatch, capsys: pytest.CaptureFixture[str]
):
    monkeypatch.setenv("GTH_CONFIG", str(tmp_path / "config.toml"))
    assert main(["receive", "pair", "--host", "192.168.1.20"]) == 0
    token = (tmp_path / "receiver" / "token").read_text(encoding="ascii")
    out = capsys.readouterr()
    assert token not in out.out + out.err
    assert "certificate SHA-256" in out.out
    # With --file it goes there, readable by its owner only, and still isn't printed.
    file = tmp_path / "pairing.json"
    assert main(["receive", "pair", "--host", "192.168.1.20", "--file", str(file)]) == 0
    pairing = json.loads(file.read_text(encoding="utf-8"))
    assert (pairing["token"], pairing["host"]) == (token, "192.168.1.20")
    if os.name == "posix":
        assert file.stat().st_mode & 0o777 == 0o600
    out = capsys.readouterr()
    assert token not in out.out + out.err
    # serve without credentials is a config error.
    monkeypatch.setenv("GTH_CONFIG", str(tmp_path / "other" / "config.toml"))
    code = main(["receive", "serve", "--inbox", str(tmp_path / "i"), "--data-dir", "d"])
    assert code == 2
    assert "isn't paired" in capsys.readouterr().err
