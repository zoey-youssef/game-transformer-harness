"""``gth receive`` (docs/upload.md): the server, over loopback TLS with a generated
certificate."""

import hashlib
import ipaddress
import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from gtharness import receive
from gtharness.cores import LOCK
from gtharness.env import GAMES_DIR
from gtharness.receive import Manifest
from receive_support import _ABC_SHA256, Client, Setup, key_of, manifest_of, upload


def test_a_full_upload_over_https_verifies(server, setup: Setup):
    client, _ = server
    recording = setup.recordings[0].path
    key = key_of(recording)
    assert client.request("GET", f"/recordings/{key}") == (
        200,
        {"status": "uploading", "missing_files": list(receive.FILE_NAMES)},
    )
    for name in receive.FILE_NAMES:
        data = (recording / name).read_bytes()
        headers = {"X-Sha256": hashlib.sha256(data).hexdigest()}
        path = f"/recordings/{key}/files/{name}"
        assert client.request("PUT", path, data, headers) == (200, {"stored": True})
        assert client.request("PUT", path, data, headers) == (200, {"stored": True})
    body = json.dumps({"dir_name": recording.name, "files": manifest_of(recording).files})
    status, report = client.request("POST", f"/recordings/{key}/commit", body.encode())
    assert status == 200 and report["status"] in ("stored", "verifying", "verified")
    for _ in range(600):
        status, report = client.request("GET", f"/recordings/{key}")
        if report["status"] == "verified":
            break
        threading.Event().wait(0.1)
    assert report == {"status": "verified"}
    # After the commit (and the verify): the same content again is stored, other content
    # a conflict.
    for name in receive.FILE_NAMES:
        data = (recording / name).read_bytes()
        headers = {"X-Sha256": hashlib.sha256(data).hexdigest()}
        path = f"/recordings/{key}/files/{name}"
        assert client.request("PUT", path, data, headers) == (200, {"stored": True})
    other = b"other"
    headers = {"X-Sha256": hashlib.sha256(other).hexdigest()}
    status, body = client.request("PUT", f"/recordings/{key}/files/meta.toml", other, headers)
    assert (status, body["code"]) == (409, "conflict")


def test_nothing_ends_the_worker(
    setup: Setup, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd
):
    monkeypatch.setattr("gtharness.receive.server.RECHECK_SECONDS", 0.01)
    receiver = setup.receiver()
    looked = threading.Event()
    failed = threading.Event()
    verify = receiver.verify

    def broken_recheck() -> list[str]:
        looked.set()
        raise receive.ConfigError("a broken user config")

    def verify_failing_once(key: str) -> receive.StatusReport:
        if not failed.is_set():
            failed.set()
            raise OSError("a broken disk")
        return verify(key)

    monkeypatch.setattr(receiver, "recheck", broken_recheck)
    monkeypatch.setattr(receiver, "verify", verify_failing_once)
    made = receive.credentials(tmp_path / "config", create=True)
    running = receive.ReceiverServer(receiver, made, "127.0.0.1", 0)
    running.start_worker()
    try:
        assert looked.wait(30)
        upload(receiver, setup.recordings[0].path)
        assert failed.wait(30)
        key, _ = upload(receiver, setup.recordings[1].path)
        deadline = time.monotonic() + 60
        while receiver.status(key).status is not receive.Status.VERIFIED:
            assert time.monotonic() < deadline
            time.sleep(0.05)
    finally:
        running.stop_worker()
        running.server_close()
    assert "a broken user config" in capfd.readouterr().err


def test_the_server_refuses_before_reading(server, setup: Setup, monkeypatch):
    client, _ = server
    key = _ABC_SHA256
    assert client.request("GET", f"/recordings/{key}", token="0" * 64) == (
        401,
        {"error": "a missing or wrong token", "code": "unauthorized"},
    )
    assert client.request("GET", "/recordings/..%2fx")[1]["code"] == "bad-key"
    assert client.request("GET", "/nothing")[1]["code"] == "not-found"
    assert (
        client.request("PUT", f"/recordings/{key}/files/evil", b"x", {"X-Sha256": "0" * 64})[1][
            "code"
        ]
        == "bad-file-name"
    )
    status, body = client.request(
        "PUT", f"/recordings/{key}/files/meta.toml", b"x", {"X-Sha256": "0" * 64}
    )
    assert (status, body["code"]) == (400, "bad-hash")

    def never(body: bytes) -> Manifest:
        raise AssertionError("an oversized commit is never parsed")

    monkeypatch.setattr(Manifest, "parse", never)
    big = b" " * (receive.MAX_COMMIT_BYTES + 1)
    status, body = client.request("POST", f"/recordings/{key}/commit", big)
    assert (status, body["code"]) == (413, "too-large")

    # Content-Length over a file's cap, and a chunked body: refused before a byte is read.
    for headers, expected in [
        ({"Content-Length": str(64 * 1024 + 1)}, (413, "too-large")),
        ({"Transfer-Encoding": "chunked"}, (411, "length-required")),
    ]:
        connection = client.connection()
        try:
            connection.putrequest("PUT", f"/v1/recordings/{key}/files/meta.toml")
            connection.putheader("Authorization", f"Bearer {client.token}")
            connection.putheader("X-Sha256", "0" * 64)
            for name, value in headers.items():
                connection.putheader(name, value)
            connection.endheaders()
            response = connection.getresponse()
            assert (response.status, json.loads(response.read())["code"]) == expected
            assert response.getheader("Connection") == "close", "the body is never read"
        finally:
            connection.close()
    assert not (setup.inbox / ".staging" / key).exists()


def test_a_refused_body_is_read_so_the_answer_arrives(server, setup: Setup):
    """A refusal after the body's length is known reads the body first, and the connection
    stays open for the next request; so does a PUT of content already there."""
    client, _ = server
    recording = setup.recordings[0].path
    key = key_of(recording)
    data = (recording / "meta.toml").read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    connection = client.connection()
    try:

        def send(method: str, path: str, body: bytes | None, headers: dict[str, str]):
            connection.request(method, f"/v1{path}", body=body, headers=headers)
            response = connection.getresponse()
            answer = (response.status, json.loads(response.read()))
            assert response.getheader("Connection") != "close", answer
            return answer

        put_path = f"/recordings/{key}/files/meta.toml"
        auth = {"Authorization": f"Bearer {client.token}"}
        wrong = {"Authorization": "Bearer " + "0" * 64, "X-Sha256": digest}
        assert send("PUT", put_path, data, wrong)[0] == 401
        assert send("PUT", put_path, data, auth | {"X-Sha256": digest}) == (200, {"stored": True})
        assert send("PUT", put_path, data, auth | {"X-Sha256": digest}) == (200, {"stored": True})
        other = auth | {"X-Sha256": hashlib.sha256(b"x" + data).hexdigest()}
        assert send("PUT", put_path, b"x" + data, other)[1]["code"] == "conflict"
        assert send("POST", f"/recordings/{key}/commit", b"{}", auth)[1]["code"] == ("bad-manifest")
        assert send("GET", f"/recordings/{key}", None, auth)[0] == 200
    finally:
        connection.close()


def test_a_refusal_that_closes_still_arrives(server, monkeypatch):
    """The refusals that close the connection with the body unread (over the cap, no usable
    length, off the LAN), each with body bytes on the wire, many times over: the answer
    arrives every time and is never lost to a reset (a close with unread data)."""
    client, _ = server
    path = f"/v1/recordings/{_ABC_SHA256}/files/meta.toml"
    over = b"x" * (receive.MAX_FILE_BYTES["meta.toml"] + 1)
    cases = [
        ({"Content-Length": str(len(over))}, over, (413, "too-large")),
        ({"Transfer-Encoding": "chunked"}, b"1\r\nx\r\n0\r\n\r\n", (411, "length-required")),
        ({"Content-Length": "1"}, b"x", (403, "forbidden-peer")),
    ]
    for headers, body, expected in cases:
        if expected[0] == 403:
            monkeypatch.setattr("gtharness.receive.server.is_lan_peer", lambda address: False)
        for _ in range(100):
            connection = client.connection()
            try:
                connection.putrequest("PUT", path)
                connection.putheader("Authorization", f"Bearer {client.token}")
                connection.putheader("X-Sha256", "0" * 64)
                for name, value in headers.items():
                    connection.putheader(name, value)
                connection.endheaders(body)
                response = connection.getresponse()
                assert (response.status, json.loads(response.read())["code"]) == expected
                assert response.getheader("Connection") == "close"
            finally:
                connection.close()


def test_the_server_refuses_any_other_peer(server, monkeypatch):
    client, _ = server
    seen = []

    def off_lan(address: str) -> bool:
        seen.append(address)
        return False

    monkeypatch.setattr("gtharness.receive.server.is_lan_peer", off_lan)
    assert client.request("GET", f"/recordings/{_ABC_SHA256}", token="0" * 64) == (
        403,
        {
            "error": "only peers on the LAN or in a tailnet (100.64.0.0/10) may connect",
            "code": "forbidden-peer",
        },
    ), "before the token"
    assert seen == ["127.0.0.1"]


def test_a_tailnet_peer_needs_the_token_and_lan_only_refuses_it(
    setup: Setup, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Over loopback, with the peer's address as the socket would give it."""
    made = receive.credentials(tmp_path / "config", create=True)
    peer = ""
    accept = receive.ReceiverServer.get_request

    def from_peer(self: receive.ReceiverServer):
        connection, (_, port) = accept(self)
        return connection, (peer, port)

    monkeypatch.setattr(receive.ReceiverServer, "get_request", from_peer)
    path = f"/recordings/{_ABC_SHA256}"
    for options in ({}, {"lan_only": True}):
        running = receive.ReceiverServer(setup.receiver(), made, "127.0.0.1", 0, **options)
        thread = threading.Thread(target=running.serve_forever, daemon=True)
        thread.start()
        client = Client(running.server_address[1], made.token, made.cert_sha256)
        try:
            for peer in ("192.168.1.20", "100.101.102.103", "100.63.255.255", "100.128.0.0"):
                status, answer = client.request("GET", path)
                if peer.startswith("192.") or (not options and peer == "100.101.102.103"):
                    assert (status, answer["status"]) == (200, "uploading"), peer
                    status, answer = client.request("GET", path, token="0" * 64)
                    assert (status, answer["code"]) == (401, "unauthorized"), peer
                else:
                    assert (status, answer["code"]) == (403, "forbidden-peer"), peer
                    assert ("tailnet" in answer["error"]) == (not options), answer["error"]
        finally:
            running.shutdown()
            running.server_close()
            thread.join()


def test_the_server_binds_no_wildcard_address(setup: Setup, tmp_path: Path):
    made = receive.credentials(tmp_path / "config", create=True)
    with pytest.raises(receive.ConfigError, match="isn't an IP address"):
        receive.ReceiverServer(setup.receiver(), made, "localhost", 0)
    for address in ("0.0.0.0", "::"):
        with pytest.raises(receive.ConfigError, match="refusing to bind"):
            receive.ReceiverServer(setup.receiver(), made, address, 0)


@pytest.mark.skipif(os.name != "posix", reason="SIGTERM is POSIX")
@pytest.mark.parametrize("during", ["advertising", "starting"])
def test_a_signal_while_it_starts_ends_it_cleanly(
    during: str, setup: Setup, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    receive.credentials(tmp_path / "credentials", create=True)
    receiver = setup.receiver()
    advert = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])

    def advertise(port: int) -> subprocess.Popen:
        if during == "advertising":
            os.kill(os.getpid(), signal.SIGTERM)
        return advert

    def requeue() -> list[str]:
        if during == "starting":
            os.kill(os.getpid(), signal.SIGTERM)
        return []

    monkeypatch.setattr("gtharness.receive.server._advertise", advertise)
    # Anything but loopback is advertised; the test must not listen on the LAN.
    monkeypatch.setattr(ipaddress.IPv4Address, "is_loopback", property(lambda self: False))
    monkeypatch.setattr(receiver, "requeue", requeue)
    before = [signal.getsignal(number) for number in (signal.SIGTERM, signal.SIGINT)]
    try:
        stop = receive.Stop.install()
        assert receive.serve(receiver, tmp_path / "credentials", "127.0.0.1", 0, stop) == 0
        assert advert.poll() is not None, "its advert is stopped too"
    finally:
        advert.kill()
        for number, handler in zip((signal.SIGTERM, signal.SIGINT), before, strict=True):
            signal.signal(number, handler)


@pytest.mark.skipif(os.name != "posix", reason="SIGTERM is POSIX")
@pytest.mark.parametrize("lan_only", [False, True])
def test_serve_needs_no_home_or_checkout_paths_and_stops_on_sigterm(tmp_path: Path, lan_only: bool):
    """As a container runs it: every path an option, no home directory or config file, and
    SIGTERM ending it as Ctrl-C does."""
    made = receive.credentials(tmp_path / "credentials", create=True)
    shutil.copytree(GAMES_DIR / "testcore", tmp_path / "games" / "testcore")
    shutil.copyfile(LOCK, tmp_path / "lock.toml")
    paths = {
        "--credentials-dir": "credentials",
        "--games-dir": "games",
        "--lock": "lock.toml",
        "--inbox": "inbox",
        "--data-dir": "data",
        "--rom-dir": "roms",
    }
    options = [part for name, path in paths.items() for part in (name, str(tmp_path / path))]
    environment = {
        name: value
        for name, value in os.environ.items()
        if name not in ("HOME", "XDG_CONFIG_HOME", "GTH_CONFIG", "GTH_ROM_DIR")
    }
    command = [sys.executable, "-u", "-m", "gtharness.cli", "receive", "serve", *options]
    running = subprocess.Popen(
        [*command, "--bind", "127.0.0.1", "--port", "0", *(["--lan-only"] if lan_only else [])],
        env=environment,
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert running.stdout is not None
        line = running.stdout.readline()
        assert made.cert_sha256 in line and str(tmp_path / "inbox") in line
        line = running.stdout.readline()
        assert line.startswith("gth receive: accepts connections from the LAN")
        assert ("a tailnet (100.64.0.0/10; --lan-only refuses it)" in line) == (not lan_only)
        running.send_signal(signal.SIGTERM)
        assert running.wait(timeout=30) == 0
    finally:
        running.kill()
        running.communicate()
