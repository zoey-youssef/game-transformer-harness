"""``image_files.py``, which looks for what must not be in the receiver's image: each kind of file
is found when it is there, and what the image does hold isn't mistaken for one."""

import gzip
import hashlib
import io
import re
import tarfile
import tomllib
from pathlib import Path

import pytest

import image_files
from gtharness.env import GAMES_DIR
from image_files import findings, game_hashes, image_findings
from testcore_files import TESTCORE_BIOS, TESTCORE_CONTENT

PACKAGE = "opt/gth/lib/python3.12/site-packages/gtharness"
METADATA = f"{Path(PACKAGE).parent.as_posix()}/game_transformer_harness-0.1.0.dist-info"
KEY = b"-----BEGIN PRIVATE KEY-----\n" + b"A" * 64 + b"\n-----END PRIVATE KEY-----\n"


def image(name: str, data: bytes) -> io.BytesIO:
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w") as archive:
        member = tarfile.TarInfo(name)
        member.size = len(data)
        archive.addfile(member, io.BytesIO(data))
    stream.seek(0)
    return stream


@pytest.mark.parametrize(
    ("name", "data", "says"),
    [
        ("roms/Game.PCE", b"x", "a game file"),
        ("usr/share/gth/games/testcore/content", TESTCORE_CONTENT, "by its SHA-1"),
        ("srv/bios", TESTCORE_BIOS, "by its SHA-1"),
        ("data/cores/fbneo_libretro.so", b"x", "a core"),
        ("tmp/libgth_testcore.so", b"x", "a core"),
        ("tmp/a.gthrec/meta.toml", b"x", "a recording"),
        ("credentials/token", b"x", "a secret"),
        ("etc/ssl/own.pem", KEY, "a private key"),
        (f"{PACKAGE}/config.py", b'HOST = "192.168.7.20"', "a private address"),
        ("usr/share/gth/games/a/game.toml", b"# from 100.101.2.3", "a private address"),
        (f"{METADATA}/METADATA", b"at 192.168.7.20", "a private address"),
    ],
)
def test_what_must_not_be_there_is_found(name: str, data: bytes, says: str):
    found, count = findings(image(name, data), game_hashes(GAMES_DIR))
    assert count == 1
    assert len(found) == 1 and says in found[0]


@pytest.mark.parametrize(
    ("name", "data"),
    [
        (f"{PACKAGE}/receive/protocol.py", b'"10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"'),
        (f"{PACKAGE}/_native.abi3.so", b"\x7fELF 1.10.0.12"),
        ("opt/gth/lib/python3.12/site-packages/other/ssh.py", b'b"-----BEGIN PRIVATE KEY-----"'),
        ("usr/lib/python3.12/token.py", b"# 10.0.0.1"),
    ],
)
def test_what_belongs_there_is_not(name: str, data: bytes):
    assert findings(image(name, data), game_hashes(GAMES_DIR)) == ([], 1)


def saved(*parts: tuple[str, bytes]) -> io.BytesIO:
    """What `docker save` writes, as far as it is read here."""
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w") as archive:
        for name, data in parts:
            member = tarfile.TarInfo(name)
            member.size = len(data)
            archive.addfile(member, io.BytesIO(data))
    stream.seek(0)
    return stream


def test_every_layer_and_the_settings_are_looked_through():
    hashes = game_hashes(GAMES_DIR)
    good = image("usr/bin/tool", b"x").getvalue()
    # In a layer of its own, whether or not a later one deletes it.
    bad = image("tmp/copied", TESTCORE_CONTENT).getvalue()
    settings = ("blobs/sha256/a", b'{"config": {"Env": ["PATH=/usr/bin"]}}')
    layers = ("blobs/sha256/b", good), ("blobs/sha256/c", gzip.compress(good))
    assert image_findings(saved(settings, *layers), hashes) == ([], 2)
    for data in (bad, gzip.compress(bad)):
        found, count = image_findings(saved(settings, *layers, ("d", data)), hashes)
        assert count == 3 and len(found) == 1 and "by its SHA-1" in found[0]
    told = ("blobs/sha256/e", b'{"config": {"Env": ["HOST=192.168.7.20"]}}')
    assert len(image_findings(saved(told, *layers), hashes)[0]) == 1
    # Zstandard, which this doesn't open.
    unknown = ("blobs/sha256/f", b"\x28\xb5\x2f\xfd" + bytes(300))
    assert image_findings(saved(settings, *layers, unknown), hashes)[0] == [
        "blobs/sha256/f: neither a layer nor JSON"
    ]


def test_ubuntus_own_files_pass_only_as_they_are(monkeypatch):
    name, content = "var/lib/shells.state", b"/bin/sh\n"
    monkeypatch.setitem(image_files.UBUNTUS, name, hashlib.sha256(content).hexdigest())
    assert findings(image(name, content), frozenset()) == ([], 1)
    for other in ((name, content + b"x"), ("data/shells.state", content)):
        assert len(findings(image(*other), frozenset())[0]) == 1


def test_the_hashes_are_every_game_file_s():
    hashes = game_hashes(GAMES_DIR)
    assert hashlib.sha1(TESTCORE_CONTENT).hexdigest() in hashes
    # A parent's member, two tables down.
    assert hashlib.sha1(TESTCORE_BIOS).hexdigest() in hashes
    assert len(hashes) > 100


def test_the_repo_s_own_files_pass():
    root = Path(__file__).resolve().parent.parent
    for path in [*(root / "python").rglob("*.py"), *(root / "games").rglob("game.toml")]:
        name = f"usr/share/gth/{path.relative_to(root)}"
        assert findings(image(name, path.read_bytes()), game_hashes(GAMES_DIR)) == ([], 1)


def test_the_dockerfile_follows_the_pins():
    """Its base is the image cores.lock's Linux builds were made on, and its uv is CI's."""
    root = Path(__file__).resolve().parent.parent
    dockerfile = (root / "docker" / "receiver" / "Dockerfile").read_text(encoding="utf-8")
    [base] = re.findall(r"^FROM (\S+)@sha256:[0-9a-f]{64} AS base$", dockerfile, re.M)
    build = tomllib.loads((root / "cores.lock").read_text(encoding="utf-8"))["build"]
    assert build.split("/")[0] == base.replace(":", "-")
    workflow = (root / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    [uv] = re.findall(r"/uv:([\d.]+)@sha256:[0-9a-f]{64} ", dockerfile)
    assert set(re.findall(r'version: "([\d.]+)"  # the uv', workflow)) == {uv}
