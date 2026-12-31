"""``gth receive`` (docs/upload.md): the protocol's checks and wire types. The vectors here
are the ones the app's ``ProtocolTest.kt`` uses (docs/upload.md, "Test vectors"), so the
phone and the Mac can't disagree on a key or a name without one of the two tests
failing."""

import hashlib
import json
from pathlib import Path

import pytest

from gtharness import receive
from gtharness.receive import Manifest, Refused, Status, StatusReport
from receive_support import _ABC_SHA256

DIR_NAME = "gunhed-20261204T101500Z-4242-0000.gthrec"
"""A valid name, for the manifest tests: the name rule's cases are the shared vectors."""


_EMPTY_SHA256 = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"


def test_the_key_is_the_sha256_of_the_manifest_lines():
    assert hashlib.sha256(b"abc").hexdigest() == _ABC_SHA256
    files = dict.fromkeys(receive.FILE_NAMES, _EMPTY_SHA256)
    key = "5ac6fd4c0fefbf2e55f03e007355e4f25ba09bcfeaa5956d46d817c01d7552ed"
    assert receive.recording_key(files) == key
    lines = "".join(f"{name} {_EMPTY_SHA256}\n" for name in receive.FILE_NAMES)
    assert hashlib.sha256(lines.encode()).hexdigest() == key
    # The app's committed test recording (android/app/src/test/resources/upload/).
    testcore = dict(
        zip(
            receive.FILE_NAMES,
            [
                "0fc0cd6d0ef5cee645409559b03ed207ba9d8c6ba205d4eb0c44ee4fd70b2248",
                "826d5882d2a19bc2dfc4b4f9c82aaebd21f91e1e85d72f95eb76eba583947002",
                "8a3865ec880f5880a06c9b097167a70ca61afc559931db5b66591b6f8e11a91c",
                "25581aaf9c8d342090d74d2f9e8982f07d10df2166c145150e3a9f773d3edebd",
                "e9a8a0185a9ca6a5bbfba1ae3c1b021d1aff5f7da272e86d12613ba81947ffec",
            ],
            strict=True,
        )
    )
    assert receive.recording_key(testcore) == (
        "900989b535d7b6759dfcdfe3edf614c5461f54050bcd4b0bb5104ae697e77476"
    )
    # Every file's hash counts, inputs.bin's too (meta.toml holds none of it).
    assert receive.recording_key(files | {"inputs.bin": _ABC_SHA256}) != key
    assert receive.check_key(_ABC_SHA256) == _ABC_SHA256
    for bad in [_ABC_SHA256.upper(), _ABC_SHA256[:-1], _ABC_SHA256 + "0", "../x", "", "g" * 64]:
        with pytest.raises(Refused) as refused:
            receive.check_key(bad)
        assert (refused.value.status, refused.value.code) == (400, "bad-key")


# The vectors Rust (crates/gth-record/tests/vectors.rs) and the app (ProtocolVectorsTest.kt) are
# tested against too (docs/upload.md, "Test vectors").
PROTOCOL_VECTORS = (
    Path(__file__).parents[2] / "android/app/src/test/resources/upload/protocol-vectors.json"
)


def test_the_receiver_agrees_with_the_shared_vectors():
    vectors = json.loads(PROTOCOL_VECTORS.read_text(encoding="utf-8"))
    assert list(receive.FILE_NAMES) == vectors["file_names"]
    assert vectors["protocol"] == {
        "version": receive.PROTOCOL_VERSION,
        "service_type": receive.SERVICE_TYPE,
    }
    rule = vectors["dir_name"]
    assert rule["max_bytes"] == receive.MAX_DIR_NAME_BYTES
    for name in rule["valid"]:
        assert receive.check_dir_name(name) == name
    for name in rule["invalid"]:
        with pytest.raises(Refused) as refused:
            receive.check_dir_name(name)
        assert refused.value.code == "bad-dir-name", name
        assert refused.value.body() == {"error": str(refused.value), "code": "bad-dir-name"}


def test_a_name_json_can_carry_but_rust_cannot_is_refused():
    # A lone surrogate survives json.loads but isn't a Rust string; it is refused (422),
    # not a crash (500). Not in the shared vectors: serde_json refuses it.
    name = json.loads('"\\udc80.gthrec"')
    with pytest.raises(Refused) as refused:
        receive.check_dir_name(name)
    assert (refused.value.status, refused.value.code) == (422, "bad-dir-name")


def test_only_the_five_recording_files_have_names_and_caps():
    assert receive.FILE_NAMES[-1] == "meta.toml", "uploaded last, as it is written last"
    assert set(receive.MAX_FILE_BYTES) == set(receive.FILE_NAMES)
    for name in receive.FILE_NAMES:
        assert receive.check_file_name(name) == name
    for bad in ["meta.toml.tmp", "../meta.toml", "META.TOML", "state", ""]:
        with pytest.raises(Refused):
            receive.check_file_name(bad)


def test_only_lan_peers_may_connect():
    for address in [
        "192.168.1.20",
        "10.0.0.5",
        "172.16.0.1",
        "172.31.255.254",
        "127.0.0.1",
        "169.254.10.10",
        "::1",
        "fe80::1%en0",
        "fd12:3456:789a::1",
        "::ffff:192.168.1.20",
    ]:
        assert receive.is_lan_peer(address), address
    for address in [
        "8.8.8.8",
        "172.32.0.1",
        "192.169.0.1",
        "100.64.0.1",  # a tailnet or a provider's NAT: not the LAN
        "2001:4860:4860::8888",
        "::ffff:8.8.8.8",
        "not-an-address",
        "",
    ]:
        assert not receive.is_lan_peer(address), address


def test_a_tailnet_is_its_range_and_not_the_lan():
    for address in ["100.64.0.0", "100.101.102.103", "100.127.255.255", "::ffff:100.64.0.1"]:
        assert receive.is_tailnet_peer(address), address
        assert not receive.is_lan_peer(address), address
    # Its neighbours, other public addresses, IPv6 forms that only hold one, and no address.
    for address in [
        *("100.63.255.255", "100.128.0.0", "8.8.8.8", "0.0.0.0", "::ffff:100.128.0.0"),
        *("::100.64.0.1", "2002:6440:1::1", "64:ff9b::100.64.0.1", "2001:4860:4860::8888", ""),
    ]:
        assert not receive.is_tailnet_peer(address), address
        assert not receive.is_lan_peer(address), address


def test_a_manifest_is_checked_field_by_field():
    files = {name: "0" * 64 for name in receive.FILE_NAMES}
    manifest = Manifest.parse(json.dumps({"dir_name": DIR_NAME, "files": files}).encode())
    assert manifest == Manifest(DIR_NAME, files)

    def refused(body: object) -> str:
        with pytest.raises(Refused) as error:
            Manifest.parse(body if isinstance(body, bytes) else json.dumps(body).encode())
        return error.value.code

    assert refused(b"not json") == "bad-manifest"
    assert refused([]) == "bad-manifest"
    assert refused({"dir_name": DIR_NAME}) == "bad-manifest"
    assert refused({"dir_name": DIR_NAME, "files": files, "core": "x"}) == "bad-manifest"
    assert refused({"dir_name": "../x.gthrec", "files": files}) == "bad-dir-name"
    assert refused({"dir_name": 3, "files": files}) == "bad-manifest"
    four = {name: files[name] for name in receive.FILE_NAMES[:4]}
    assert refused({"dir_name": DIR_NAME, "files": four}) == "bad-manifest"
    extra = files | {"../../evil": "0" * 64}
    assert refused({"dir_name": DIR_NAME, "files": extra}) == "bad-manifest"
    upper = files | {"meta.toml": "A" * 64}
    assert refused({"dir_name": DIR_NAME, "files": upper}) == "bad-manifest"


def test_the_commit_cap_leaves_room_for_the_largest_manifest():
    longest = {
        "dir_name": "a" * (receive.MAX_DIR_NAME_BYTES - 7) + ".gthrec",
        "files": dict.fromkeys(receive.FILE_NAMES, "f" * 64),
    }
    body = json.dumps(longest).encode()
    assert Manifest.parse(body).dir_name == longest["dir_name"]
    assert len(body) * 4 < receive.MAX_COMMIT_BYTES


def test_a_status_carries_only_the_fields_that_apply():
    uploading = StatusReport(Status.UPLOADING, missing_files=("inputs.bin", "meta.toml"))
    assert uploading.to_json() == {
        "status": "uploading",
        "missing_files": ["inputs.bin", "meta.toml"],
    }
    assert StatusReport(Status.UPLOADING).to_json() == {"status": "uploading", "missing_files": []}
    assert StatusReport(Status.VERIFIED).to_json() == {"status": "verified"}
    desynced = StatusReport(Status.DESYNCED, frame=1234, detail="frame hash differs")
    assert desynced.to_json() == {
        "status": "desynced",
        "frame": 1234,
        "detail": "frame hash differs",
    }
    assert {status.value for status in Status} == {
        "uploading",
        "stored",
        "verifying",
        "verified",
        "desynced",
        "unverifiable",
    }


def test_the_pairing_file_has_the_fields_the_app_reads():
    pairing = receive.Pairing("192.168.1.20", receive.DEFAULT_PORT, "a" * 64, "b" * 64, "mac")
    assert json.loads(pairing.to_json()) == {
        "version": 1,
        "host": "192.168.1.20",
        "port": 47873,
        "token": "a" * 64,
        "cert_sha256": "b" * 64,
        "name": "mac",
    }
