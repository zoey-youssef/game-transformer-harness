"""``gth receive`` (docs/upload.md): the server, over loopback TLS with a generated
certificate."""

import hashlib
import json
import threading
from pathlib import Path

import pytest

from gtharness import receive
from gtharness.receive import Manifest
from receive_support import _ABC_SHA256, Setup, key_of, manifest_of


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
    assert report == {"status": "verified", "game_config_matches": True}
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


def test_the_server_refuses_a_peer_off_the_lan(server, monkeypatch):
    client, _ = server
    seen = []

    def off_lan(address: str) -> bool:
        seen.append(address)
        return False

    monkeypatch.setattr("gtharness.receive.server.is_lan_peer", off_lan)
    assert client.request("GET", f"/recordings/{_ABC_SHA256}", token="0" * 64) == (
        403,
        {"error": "only peers on the LAN may connect", "code": "forbidden-peer"},
    ), "before the token"
    assert seen == ["127.0.0.1"]


def test_the_server_binds_no_wildcard_address(setup: Setup, tmp_path: Path):
    made = receive.credentials(tmp_path / "config", create=True)
    with pytest.raises(receive.ConfigError, match="isn't an IP address"):
        receive.ReceiverServer(setup.receiver(), made, "localhost", 0)
    for address in ("0.0.0.0", "::"):
        with pytest.raises(receive.ConfigError, match="refusing to bind"):
            receive.ReceiverServer(setup.receiver(), made, address, 0)
