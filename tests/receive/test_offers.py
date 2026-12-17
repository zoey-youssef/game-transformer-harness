"""What the receiver offers the phone (docs/upload.md, "Updates and games"): the newest app and
the games' files, over loopback TLS."""

import hashlib
import json
import os
import threading
import time
import zipfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest

from gtharness import receive
from gtharness.cli import main
from gtharness.receive import Address, GameFiles, Offers
from receive_support import (
    Client,
    Setup,
    key_of,
    make_apk,
    publish_testcore,
    sha256,
)


@contextmanager
def serving(setup: Setup, tmp_path: Path, offers: Offers) -> Iterator[Client]:
    made = receive.credentials(tmp_path / "config", create=True)
    running = receive.ReceiverServer(setup.receiver(), made, "127.0.0.1", 0, offers)
    offers.start()
    thread = threading.Thread(target=running.serve_forever, daemon=True)
    thread.start()
    try:
        yield Client(running.server_address[1], made.token, made.cert_sha256)
    finally:
        running.shutdown()
        running.server_close()
        thread.join()


def get(client: Client, path: str, **headers: str) -> tuple[int, dict[str, str], bytes]:
    connection = client.connection()
    try:
        sent = {"Authorization": f"Bearer {client.token}"} | headers
        connection.request("GET", f"/v1{path}", headers=sent)
        response = connection.getresponse()
        return response.status, dict(response.getheaders()), response.read()
    finally:
        connection.close()


def eventually(client: Client, done: Callable[[dict], bool]) -> dict:
    """``GET /v1/games`` until ``done``: the files are hashed on a thread."""
    deadline = time.monotonic() + 30
    while True:
        _, games = client.request("GET", "/games")
        if done(games):
            return games
        assert time.monotonic() < deadline, games
        time.sleep(0.05)


@pytest.fixture
def apks(setup: Setup, tmp_path: Path, monkeypatch):
    """Publishes a version, with an APK of its own, into ``tmp_path/releases``."""
    game = (setup.games / "testcore" / "game.toml").read_text(encoding="utf-8")

    def publish(version: str) -> Path:
        apk = make_apk(tmp_path / f"{version}.apk", f"# {version}\n{game}")
        publish_testcore(monkeypatch, tmp_path / "releases", apk, version)
        return apk

    return publish


def test_the_newest_app_is_offered_and_downloads(setup: Setup, tmp_path: Path, apks):
    old = apks("0.2.0")
    offers = Offers(receive.Releases(tmp_path / "releases"), None, (Address("10.0.0.9", 1234),))
    with serving(setup, tmp_path, offers) as client:
        status, answer = client.request("GET", "/app")
        assert (status, answer) == (
            200,
            {
                "release": {
                    "version_name": "0.2.0",
                    "version_code": 2000,
                    "size": old.stat().st_size,
                    "sha256": sha256(old),
                },
                "also_at": [{"host": "10.0.0.9", "port": 1234}],
            },
        )
        new = apks("0.2.1")
        assert client.request("GET", "/app")[1]["release"]["sha256"] == sha256(new)
        # The old one's download can still be finished.
        for apk in (old, new):
            status, headers, data = get(client, f"/app/{sha256(apk)}")
            assert (status, data) == (200, apk.read_bytes())
            assert headers["Content-Type"] == "application/octet-stream"
        assert client.request("GET", f"/app/{'0' * 64}")[1]["code"] == "not-offered"
        assert client.request("GET", "/app/../keys")[1]["code"] == "not-found"
        assert client.request("GET", "/app", token="0" * 64)[0] == 401
        assert client.request("GET", f"/app/{sha256(new)}", token="0" * 64)[0] == 401


def test_a_download_goes_on_where_it_stopped(setup: Setup, tmp_path: Path, apks):
    apk = apks("0.2.0")
    whole = apk.read_bytes()
    size = len(whole)
    path = f"/app/{sha256(apk)}"
    offers = Offers(receive.Releases(tmp_path / "releases"))
    with serving(setup, tmp_path, offers) as client:
        for start in (0, 1, size - 1):
            status, headers, data = get(client, path, Range=f"bytes={start}-")
            assert (status, data) == (206, whole[start:])
            assert headers["Content-Range"] == f"bytes {start}-{size - 1}/{size}"
        for start in (size, size + 5):
            status, _, data = get(client, path, Range=f"bytes={start}-")
            assert (status, json.loads(data)["code"]) == (416, "bad-range")
        # Ranges the phone never asks for are answered whole, as HTTP allows.
        for other in ("bytes=0-3", "bytes=-5", "bytes=1-2,4-5", "lines=3-", "bytes=x-"):
            assert get(client, path, Range=other)[::2] == (200, whole), other


def test_only_files_of_a_game_that_passes_the_audit_are_offered(
    setup: Setup, tmp_path: Path, capfd: pytest.CaptureFixture[str]
):
    roms, system = setup.data.parent / "roms", setup.data / "system"
    private = roms / "not-a-game.bin"
    private.write_bytes(b"someone else's business")
    offers = Offers(None, GameFiles(None, setup.games, roms, system))
    with serving(setup, tmp_path, offers) as client:
        games = eventually(client, lambda answer: answer["ready"])["games"]
        files = games["testcore"]["files"]
        assert [(file["role"], file["name"]) for file in files] == [
            ("content", "testcore.gthc"),  # game.toml's name: here it is renamed.gthc
            ("parent", "gth_testcore_parent.zip"),
            ("bios", "gth_testcore_bios.bin"),
            ("bios", "gth/gth_testcore_bios.zip"),
        ]
        for file in files:
            status, _, data = get(client, f"/games/files/{file['sha256']}")
            assert status == 200 and len(data) == file["size"]
            assert hashlib.sha256(data).hexdigest() == file["sha256"]
        denied = client.request("GET", f"/games/files/{sha256(private)}")
        assert (denied[0], denied[1]["code"]) == (404, "not-offered")
        assert client.request("GET", "/games", token="0" * 64)[0] == 401
        content = f"/games/files/{files[0]['sha256']}"
        assert client.request("GET", content, token="0" * 64)[0] == 401

        # A file that changed since it was hashed is never sent under the old hash, and a
        # game that stops passing is taken off the list.
        renamed = roms / "sub" / "renamed.gthc"
        kept = renamed.read_bytes()
        renamed.write_bytes(kept[:-1] + b"?")
        os.utime(renamed, ns=(1, 1))
        assert client.request("GET", content)[1]["code"] == "not-offered"
        assert eventually(client, lambda answer: not answer["games"])["ready"]
        renamed.write_bytes(kept)
        eventually(client, lambda answer: "testcore" in answer["games"])
        assert get(client, content)[::2] == (200, kept)
    said = "".join(capfd.readouterr())
    assert "GET /v1/games/files/... HTTP" in said
    for secret in [file["sha256"] for file in files] + ["renamed", "gth_testcore", "testcore"]:
        assert secret not in said, "the log names no file, path or hash"


def test_the_games_are_the_newest_apps(setup: Setup, tmp_path: Path, apks):
    """Not the checkout's, which may not have a new game yet, or have dropped one."""
    roms, system = setup.data.parent / "roms", setup.data / "system"
    apks("0.2.0")
    empty = tmp_path / "no-games"
    empty.mkdir()
    releases = receive.Releases(tmp_path / "releases")
    offers = Offers(releases, GameFiles(releases, empty, roms, system))
    with serving(setup, tmp_path, offers) as client:
        games = eventually(client, lambda answer: answer["ready"])["games"]
        assert list(games) == ["testcore"]
        apk = make_apk(tmp_path / "none.apk", "", game=None)
        with pytest.MonkeyPatch.context() as patch:
            publish_testcore(patch, tmp_path / "releases", apk, "0.3.0")
        eventually(client, lambda answer: not answer["games"])


def test_a_game_this_receiver_cant_read_hides_only_itself(setup: Setup, tmp_path: Path, apks):
    """The app may be newer than the receiver."""
    apks("0.2.0")
    releases = receive.Releases(tmp_path / "releases")
    (release,) = releases.usable()
    with zipfile.ZipFile(release.apk, "a") as archive:
        archive.writestr("assets/games/newer/game.toml", "from_the_future = 1\n")
    path = release.directory / "release.json"
    fields = json.loads(path.read_text(encoding="utf-8"))
    fields |= {"size": release.apk.stat().st_size, "sha256": sha256(release.apk)}
    path.write_text(json.dumps(fields), encoding="utf-8")
    roms, system = setup.data.parent / "roms", setup.data / "system"
    games = GameFiles(releases, setup.games, roms, system)
    games.refresh()
    assert list(games.listing()["games"]) == ["testcore"]


def test_a_receiver_that_offers_nothing_says_so(server, setup: Setup):
    client, _ = server
    assert client.request("GET", "/app") == (200, {"release": None, "also_at": []})
    assert client.request("GET", "/games") == (200, {"ready": True, "games": {}})
    for path in (f"/app/{'0' * 64}", f"/games/files/{'0' * 64}"):
        assert client.request("GET", path)[1]["code"] == "not-offered"
    # What is offered is read-only.
    for method in ("PUT", "POST"):
        assert client.request(method, "/app", b"x")[1]["code"] == "not-found"
    assert client.request("GET", f"/recordings/{key_of(setup.recordings[0].path)}")[0] == 200


def test_addresses_and_the_games_flag_are_checked(tmp_path: Path, capsys, monkeypatch):
    assert Address.parse("server.home") == Address("server.home", receive.DEFAULT_PORT)
    assert Address.parse("10.0.0.2:81") == Address("10.0.0.2", 81)
    for bad in (
        "",
        "a b",
        "host:",
        "host:0",
        "host:70000",
        "https://x",
        "fd00::1",
        "[fd00::1]:81",
        "-x",
    ):
        with pytest.raises(receive.ConfigError):
            Address.parse(bad)
    monkeypatch.setenv("GTH_ROM_DIR", str(tmp_path))
    command = ["receive", "serve", "--inbox", str(tmp_path / "i"), "--data-dir", "d"]
    assert main([*command, "--offer-games"]) == 2
    assert "--offer-games needs --rom-dir" in capsys.readouterr().err
