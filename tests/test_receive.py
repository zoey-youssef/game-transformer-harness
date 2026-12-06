"""``gth receive`` (docs/upload.md): the protocol's checks and wire types, the receiver on
gth-testcore recordings, and the server over loopback TLS with a generated certificate. The
vectors here are the ones the app's ``ProtocolTest.kt`` uses (docs/upload.md, "Test
vectors"), so the phone and the Mac can't disagree on a key or a name without one of the two
tests failing."""

import hashlib
import http.client
import io
import json
import os
import shutil
import ssl
import struct
import subprocess
import threading
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pytest

from gtharness import _native, cores, receive
from gtharness.cli import main
from gtharness.env import GAMES_DIR, RetroEnv
from gtharness.receive import Manifest, Refused, Status, StatusReport
from gtharness.record import Record
from gtharness.rewards import score_delta

_ABC_SHA256 = "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"

GOOD_DIR_NAMES = [
    "gunhed-20261204T101500Z-4242-0000.gthrec",
    "gunhed-20261204T101500Z-4242-0000-rewind-001.gthrec",
]
BAD_DIR_NAMES = [
    "../x.gthrec",
    "a/b.gthrec",
    "/abs.gthrec",
    ".hidden.gthrec",
    "a..b.gthrec",
    "name.gthrec.tmp",
    "name",
    "",
    "a" * 122 + ".gthrec",  # 129 bytes
    "a\n.gthrec",
    "gunhed.gthrec\n",
]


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


def test_directory_names_are_one_plain_component():
    for name in GOOD_DIR_NAMES:
        assert receive.check_dir_name(name) == name
    for name in BAD_DIR_NAMES:
        with pytest.raises(Refused) as refused:
            receive.check_dir_name(name)
        assert refused.value.code == "bad-dir-name", name
        assert refused.value.body() == {"error": str(refused.value), "code": "bad-dir-name"}


# The vectors Rust (crates/gth-record/tests/vectors.rs) and the app (ProtocolVectorsTest.kt) are
# tested against too (docs/upload.md, "Test vectors").
PROTOCOL_VECTORS = (
    Path(__file__).parents[1] / "android/app/src/test/resources/upload/protocol-vectors.json"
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
        with pytest.raises(Refused):
            receive.check_dir_name(name)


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
        "100.64.0.1",  # carrier-grade NAT: not the home LAN
        "2001:4860:4860::8888",
        "::ffff:8.8.8.8",
        "not-an-address",
        "",
    ]:
        assert not receive.is_lan_peer(address), address


def test_a_manifest_is_checked_field_by_field():
    files = {name: "0" * 64 for name in receive.FILE_NAMES}
    manifest = Manifest.parse(json.dumps({"dir_name": GOOD_DIR_NAMES[0], "files": files}).encode())
    assert manifest == Manifest(GOOD_DIR_NAMES[0], files)

    def refused(body: object) -> str:
        with pytest.raises(Refused) as error:
            Manifest.parse(body if isinstance(body, bytes) else json.dumps(body).encode())
        return error.value.code

    assert refused(b"not json") == "bad-manifest"
    assert refused([]) == "bad-manifest"
    assert refused({"dir_name": GOOD_DIR_NAMES[0]}) == "bad-manifest"
    assert refused({"dir_name": GOOD_DIR_NAMES[0], "files": files, "core": "x"}) == "bad-manifest"
    assert refused({"dir_name": "../x.gthrec", "files": files}) == "bad-dir-name"
    assert refused({"dir_name": 3, "files": files}) == "bad-manifest"
    four = {name: files[name] for name in receive.FILE_NAMES[:4]}
    assert refused({"dir_name": GOOD_DIR_NAMES[0], "files": four}) == "bad-manifest"
    extra = files | {"../../evil": "0" * 64}
    assert refused({"dir_name": GOOD_DIR_NAMES[0], "files": extra}) == "bad-manifest"
    upper = files | {"meta.toml": "A" * 64}
    assert refused({"dir_name": GOOD_DIR_NAMES[0], "files": upper}) == "bad-manifest"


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
    assert StatusReport(Status.VERIFIED, game_config_matches=True).to_json() == {
        "status": "verified",
        "game_config_matches": True,
    }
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


# The receiver on gth-testcore recordings.

FRAMESKIP = 3
A = 1 << 8


@dataclass
class Recorded:
    path: Path
    masks: list[int]
    """The joypad mask of every step, for rewriting ``inputs.bin``."""


def record_testcore(testcore_path: Path, data: Path, out: Path, episodes: int) -> list[Recorded]:
    """``episodes`` short recordings of random play, a check every frame."""
    env = RetroEnv.from_game(
        "testcore",
        data,
        frameskip=FRAMESKIP,
        obs_size=(60, 80),
        action_format="flat",
        reward=score_delta,
        sticky_prob=0.0,
        max_episode_frames=None,
        noop_max=0,
        later_episodes="reload",
        maxpool=False,
        grayscale=False,
        core_path=testcore_path,
        record=Record(
            directory=out, recorder="scripted", player="test", license="CC0-1.0", checks_every=1
        ),
    )
    rng = np.random.default_rng(7)
    masks: list[list[int]] = []
    try:
        table = env.config.joypad_table()
        for _ in range(episodes):
            env.reset()
            masks.append([0])
            for _ in range(60):
                action = int(rng.integers(env.config.n_actions))
                env.step(action)
                masks[-1].append(table[action])
    finally:
        env.close()
    return [Recorded(path, mask) for path, mask in zip(env.recordings, masks, strict=True)]


@dataclass
class Setup:
    inbox: Path
    data: Path
    games: Path
    lock: _native.CoresLock
    recordings: list[Recorded]

    def receiver(self, lock: _native.CoresLock | None = None) -> receive.Receiver:
        """A new receiver on the inbox: a new one is what a restart makes."""
        return receive.Receiver(self.inbox, self.data, None, self.games, lock or self.lock)


def pinned_lock(name: str, sha256: str | None) -> _native.CoresLock:
    artifacts = f'"{cores.TARGET}" = "{sha256}"\n' if sha256 else ""
    text = (
        'build = "test/glibc-0"\n'
        'android_build = "ndk-0/api-0"\n\n'
        f"[cores.{name}]\n"
        'repo = "https://example.invalid/core"\n'
        'commit = "0123456789abcdef0123456789abcdef01234567"\n'
        'library_version = "0"\n\n'
        f"[cores.{name}.artifacts]\n{artifacts}"
    )
    return _native.CoresLock.parse(text, "test lock")


@pytest.fixture
def setup(testcore_path: Path, testcore_data: Path, tmp_path: Path) -> Setup:
    """Two recordings of the test core, a data directory with the core where `gth cores
    fetch` puts it and a lock pinning it, and a games directory with the test core game."""
    core = testcore_data / "cores" / _native.library_file("gth_testcore", cores.TARGET)
    core.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(testcore_path, core)
    lock = pinned_lock("gth_testcore", hashlib.sha256(core.read_bytes()).hexdigest())
    games = tmp_path / "games"
    (games / "testcore").mkdir(parents=True)
    shutil.copyfile(GAMES_DIR / "testcore" / "game.toml", games / "testcore" / "game.toml")
    recordings = record_testcore(testcore_path, testcore_data, tmp_path / "recorded", 2)
    return Setup(tmp_path / "inbox", testcore_data, games, lock, recordings)


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def manifest_of(recording: Path, dir_name: str | None = None) -> Manifest:
    files = {name: sha256(recording / name) for name in receive.FILE_NAMES}
    return Manifest(dir_name or recording.name, files)


def key_of(recording: Path) -> str:
    return receive.recording_key(manifest_of(recording).files)


def put(receiver: receive.Receiver, recording: Path, names=receive.FILE_NAMES) -> str:
    key = key_of(recording)
    for name in names:
        data = (recording / name).read_bytes()
        receiver.put_file(key, name, hashlib.sha256(data).hexdigest(), len(data), io.BytesIO(data))
    return key


def upload(receiver: receive.Receiver, recording: Path, dir_name: str | None = None):
    key = put(receiver, recording)
    return key, receiver.commit(key, manifest_of(recording, dir_name))


def refused(call: Callable[[], object]) -> tuple[int, str]:
    with pytest.raises(Refused) as error:
        call()
    return error.value.status, error.value.code


def copy_recording(source: Path, out: Path) -> Path:
    shutil.copytree(source, out)
    return out


def rewrite_meta(recording: Path, change: Callable[[str], str]) -> None:
    meta = recording / "meta.toml"
    meta.write_text(change(meta.read_text(encoding="utf-8")), encoding="utf-8")


def test_the_receiver_checks_client_fields_before_anything_else(tmp_path):
    games = tmp_path / "games"
    (games / "testcore").mkdir(parents=True)
    (games / "testcore" / "game.toml").write_text("")
    (games / "not-a-game").mkdir()
    lock = pinned_lock("gth_testcore", None)
    receiver = receive.Receiver(tmp_path / "inbox", tmp_path / "data", None, games, lock)
    assert receiver.game_ids == {"testcore"}
    with pytest.raises(Refused):
        receiver.status("../x")
    with pytest.raises(Refused):
        receiver.put_file("../x", "meta.toml", "0" * 64, 1, None)
    with pytest.raises(Refused):
        receiver.put_file(_ABC_SHA256, "../meta.toml", "0" * 64, 1, None)
    with pytest.raises(Refused) as too_large:
        receiver.put_file(_ABC_SHA256, "meta.toml", "0" * 64, 64 * 1024 + 1, None)
    assert (too_large.value.status, too_large.value.code) == (413, "too-large")
    with pytest.raises(Refused):
        receiver.put_file(_ABC_SHA256, "meta.toml", "0" * 63, 1, None)
    with pytest.raises(Refused):
        receiver.verify("../x.gthrec")
    assert not (tmp_path / "inbox").exists(), "a refused request writes nothing"


def test_an_upload_resumes_commits_and_verifies_across_restarts(setup: Setup):
    recording = setup.recordings[0].path
    receiver = setup.receiver()
    key = key_of(recording)
    assert receiver.status(key) == StatusReport(Status.UPLOADING, receive.FILE_NAMES)
    put(receiver, recording, receive.FILE_NAMES[:2])
    # A restart in the middle: the new receiver knows what is still missing.
    receiver = setup.receiver()
    assert receiver.status(key).missing_files == receive.FILE_NAMES[2:]
    assert receiver.commit(key, manifest_of(recording)).missing_files == receive.FILE_NAMES[2:]
    put(receiver, recording, receive.FILE_NAMES[2:])
    stored = receiver.commit(key, manifest_of(recording))
    assert stored == StatusReport(Status.STORED, game_config_matches=True)
    assert (setup.inbox / "received" / recording.name / "meta.toml").is_file()
    assert not (setup.inbox / ".staging" / key).exists()
    assert receiver.pending.get_nowait() == recording.name

    # A restart between commit and verify: still stored, and queued again.
    receiver = setup.receiver()
    assert receiver.status(key) == stored
    assert receiver.commit(key, manifest_of(recording)) == stored, "not name-taken"
    assert receiver.requeue() == [recording.name]
    verified = receiver.verify(recording.name)
    assert verified == StatusReport(Status.VERIFIED, game_config_matches=True)
    assert (setup.inbox / "verified" / "testcore" / recording.name / "inputs.bin").is_file()
    assert not (setup.inbox / "received" / recording.name).exists()
    receipts = (setup.inbox / "receipts.jsonl").read_text(encoding="utf-8").splitlines()
    assert [json.loads(line)["status"] for line in receipts] == ["verified"]
    assert json.loads(receipts[0])["key"] == key

    receiver = setup.receiver()
    assert receiver.status(key) == verified
    assert receiver.commit(key, manifest_of(recording)) == verified
    assert receiver.requeue() == []
    assert refused(lambda: receiver.commit(key, manifest_of(recording, "other.gthrec"))) == (
        409,
        "conflict",
    )
    # A PUT repeated after the commit (a lost answer) is answered as stored; other content
    # for a committed key is a conflict.
    put(receiver, recording, ["meta.toml"])
    other = b"other"
    assert refused(
        lambda: receiver.put_file(
            key, "meta.toml", hashlib.sha256(other).hexdigest(), len(other), io.BytesIO(other)
        )
    ) == (409, "conflict")


def test_a_put_is_idempotent_and_checked(setup: Setup):
    recording = setup.recordings[0].path
    receiver = setup.receiver()
    key = key_of(recording)
    data = (recording / "game.toml").read_bytes()
    digest = hashlib.sha256(data).hexdigest()

    def put_body(body: bytes, size: int | None = None, sha: str = digest):
        receiver.put_file(
            key, "game.toml", sha, len(body) if size is None else size, io.BytesIO(body)
        )

    assert refused(lambda: put_body(data + b"x")) == (400, "bad-hash")
    with pytest.raises(ConnectionError):
        put_body(data[:-1], size=len(data))
    staging = setup.inbox / ".staging"
    assert not (staging / key).exists(), "nothing kept"
    assert list((staging / ".partial").iterdir()) == []
    put_body(data)

    class Unread:
        def read(self, size: int) -> bytes:
            raise AssertionError("the same content again reads nothing")

    receiver.put_file(key, "game.toml", digest, len(data), Unread())
    other = data + b"# other\n"
    assert refused(lambda: put_body(other, sha=hashlib.sha256(other).hexdigest())) == (
        409,
        "conflict",
    )
    assert (staging / key / "game.toml").read_bytes() == data


def test_a_desynced_recording_lands_in_desynced(
    setup: Setup, zstd_raw_frame: Callable[[bytes], bytes], tmp_path: Path
):
    recorded = setup.recordings[0]
    recording = copy_recording(recorded.path, tmp_path / "x" / recorded.path.name)
    inputs = bytearray(b"GTHINPUT")
    for mask in recorded.masks:
        for i in range(FRAMESKIP):
            inputs += struct.pack("<HB", mask, int(i == FRAMESKIP - 1))
    tampered = 31
    at = 8 + 3 * (tampered - 1)
    inputs[at : at + 2] = struct.pack("<H", struct.unpack_from("<H", inputs, at)[0] ^ A)
    (recording / "inputs.bin").write_bytes(zstd_raw_frame(bytes(inputs)))
    receiver = setup.receiver()
    key, report = upload(receiver, recording)
    assert report.status is Status.STORED
    desynced = receiver.verify(recording.name)
    assert desynced.status is Status.DESYNCED
    assert desynced.frame == tampered
    assert desynced.detail and "RAM variable score" in desynced.detail
    assert (setup.inbox / "desynced" / recording.name / "meta.toml").is_file()
    assert setup.receiver().status(key) == desynced
    assert setup.receiver().requeue() == []


def test_a_recording_without_what_it_needs_is_unverifiable(setup: Setup, tmp_path: Path):
    recording = setup.recordings[0].path
    no_core = pinned_lock("fbneo", "0" * 64)
    receiver = setup.receiver(no_core)
    key, _ = upload(receiver, recording)
    report = receiver.verify(recording.name)
    assert report.status is Status.UNVERIFIABLE
    assert report.reason == "cores.lock pins no core 'gth_testcore'"
    assert (setup.inbox / "received" / recording.name).is_dir(), "left in received/"
    # Tried again at the next start, which may have what was missing.
    receiver = setup.receiver()
    assert receiver.status(key) == report
    assert receiver.requeue() == [recording.name]
    assert receiver.verify(recording.name).status is Status.VERIFIED

    # The core in data_dir isn't the pinned build.
    other = pinned_lock("gth_testcore", "0" * 64)
    second = setup.recordings[1].path
    receiver = setup.receiver(other)
    upload(receiver, second)
    reason = receiver.verify(second.name).reason
    assert reason and "isn't the build cores.lock pins" in reason


def test_an_uploaded_game_toml_is_never_used(setup: Setup, tmp_path: Path):
    """A game.toml that differs from the checkout's, even one naming a core or files outside
    any directory, is stored and never replayed."""
    source = setup.recordings[0].path
    receiver = setup.receiver()

    def with_game_toml(name: str, change: Callable[[str], str]) -> Path:
        recording = copy_recording(source, tmp_path / name / source.name)
        game = recording / "game.toml"
        old_sha1 = hashlib.sha1(game.read_bytes()).hexdigest()
        game.write_text(change(game.read_text(encoding="utf-8")), encoding="utf-8")
        new_sha1 = hashlib.sha1(game.read_bytes()).hexdigest()
        rewrite_meta(recording, lambda text: text.replace(old_sha1, new_sha1))
        return recording

    for name, change in [
        ("core", lambda text: text.replace('core = "gth_testcore"', 'core = "../x"', 1)),
        ("bios", lambda text: text.replace("gth_testcore_bios.bin", "elsewhere.bin")),
    ]:
        recording = with_game_toml(name, change)
        assert (recording / "game.toml").read_text(encoding="utf-8") != (
            source / "game.toml"
        ).read_text(encoding="utf-8")
        dir_name = f"{name}.gthrec"
        _, report = upload(receiver, recording, dir_name)
        assert report == StatusReport(Status.STORED, game_config_matches=False)
        unverifiable = receiver.verify(dir_name)
        assert unverifiable.status is Status.UNVERIFIABLE
        assert unverifiable.reason == (
            "its game.toml differs from this checkout's: update the app or the checkout"
        )
        assert unverifiable.game_config_matches is False


def test_an_updated_checkout_game_toml_counts_at_the_next_verify(setup: Setup):
    """A recording made with another game.toml than the checkout's is unverifiable until
    the checkout agrees; updating it and restarting verifies it."""
    recording = setup.recordings[0].path
    checkout = setup.games / "testcore" / "game.toml"
    current = checkout.read_text(encoding="utf-8")
    checkout.write_text(current.replace("gth_testcore_bios.bin", "other.bin"), encoding="utf-8")
    receiver = setup.receiver()
    key, report = upload(receiver, recording)
    assert report == StatusReport(Status.STORED, game_config_matches=False)
    assert receiver.verify(recording.name).status is Status.UNVERIFIABLE
    checkout.write_text(current, encoding="utf-8")
    receiver = setup.receiver()
    assert receiver.requeue() == [recording.name]
    assert receiver.verify(recording.name) == StatusReport(
        Status.VERIFIED, game_config_matches=True
    )
    assert receiver.status(key).game_config_matches is True


def test_a_replay_that_runs_over_its_time_is_stopped(setup: Setup, monkeypatch):
    recording = setup.recordings[0].path
    receiver = setup.receiver()
    upload(receiver, recording)
    assert receive.replay_timeout(3600) == 70.0, "a minute plus 10 s per minute of game time"
    monkeypatch.setattr("gtharness.receive.inbox.replay_timeout", lambda frames: 0.0)
    report = receiver.verify(recording.name)
    assert report.status is Status.UNVERIFIABLE
    assert report.reason == "the replay took over 0 s: stopped"


def test_a_recording_deleted_by_hand_is_unverifiable(setup: Setup):
    recording = setup.recordings[0].path
    receiver = setup.receiver()
    upload(receiver, recording)
    shutil.rmtree(setup.inbox / "received" / recording.name)
    report = receiver.verify(recording.name)
    assert report.status is Status.UNVERIFIABLE
    assert report.reason == f"received/{recording.name} is missing"


def test_recordings_differing_only_in_inputs_get_their_own_keys(
    setup: Setup, tmp_path: Path, zstd_raw_frame: Callable[[bytes], bytes]
):
    """meta.toml holds no hash of inputs.bin: the key covers it through the manifest."""
    source = setup.recordings[0].path
    other = copy_recording(source, tmp_path / "other" / source.name)
    inputs = bytearray(b"GTHINPUT")
    for mask in setup.recordings[0].masks:
        for i in range(FRAMESKIP):
            inputs += struct.pack("<HB", mask ^ A, int(i == FRAMESKIP - 1))
    (other / "inputs.bin").write_bytes(zstd_raw_frame(bytes(inputs)))
    assert (other / "meta.toml").read_bytes() == (source / "meta.toml").read_bytes()
    assert key_of(other) != key_of(source)
    receiver = setup.receiver()
    assert upload(receiver, source)[1].status is Status.STORED
    assert upload(receiver, other, "other.gthrec")[1].status is Status.STORED


def test_each_client_field_is_checked_at_commit(
    setup: Setup, tmp_path: Path, zstd_raw_frame: Callable[[bytes], bytes]
):
    source = setup.recordings[0].path
    receiver = setup.receiver()

    def variant(name: str, change: Callable[[str], str]) -> Path:
        recording = copy_recording(source, tmp_path / name / source.name)
        rewrite_meta(recording, change)
        return recording

    def commit(recording: Path, dir_name: str | None = None) -> tuple[int, str]:
        key = put(receiver, recording)
        return refused(lambda: receiver.commit(key, manifest_of(recording, dir_name)))

    def game_id(value: str) -> Callable[[str], str]:
        return lambda text: text.replace('game_id = "testcore"', f'game_id = "{value}"')

    assert commit(variant("dotdot", game_id(".."))) == (422, "bad-recording")
    assert commit(variant("unknown", game_id("gunhed"))) == (422, "bad-recording")
    branch = '\n[branch]\nparent = "../x.gthrec"\nframe = 0\ncause = "manual"\n'
    assert commit(variant("branch", lambda text: text + branch)) == (422, "bad-dir-name")
    rewind = '\n[[rewind]]\nframe = 0\ncause = "manual"\nclip = "a/b.gthrec"\n'
    assert commit(variant("rewind", lambda text: text + rewind)) == (422, "bad-dir-name")
    many = variant("frames", lambda text: text.replace("\nframes = ", "\nframes = 1000000"))
    assert commit(many) == (422, "bad-recording")

    # A zstd bomb: inputs.bin expands far past what meta.toml's frame count allows.
    bomb = copy_recording(source, tmp_path / "bomb" / source.name)
    (bomb / "inputs.bin").write_bytes(zstd_raw_frame(bytes(8 << 20)))
    assert commit(bomb) == (422, "bad-recording")

    # A key that isn't the manifest's, and a staged file whose hash isn't the manifest's.
    other = setup.recordings[1].path
    other_key = put(receiver, other)
    assert refused(lambda: receiver.commit(other_key, manifest_of(source))) == (
        422,
        "key-mismatch",
    )
    key = key_of(source)
    put(receiver, source, [name for name in receive.FILE_NAMES if name != "checks.bin"])
    data = (other / "checks.bin").read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    receiver.put_file(key, "checks.bin", digest, len(data), io.BytesIO(data))
    assert refused(lambda: receiver.commit(key, manifest_of(source))) == (422, "bad-recording")

    assert not (setup.inbox / "keys").exists(), "nothing refused was committed"


def test_a_name_is_never_taken_twice(setup: Setup):
    first, second = (recorded.path for recorded in setup.recordings)
    receiver = setup.receiver()
    upload(receiver, first)
    key = put(receiver, second)
    assert refused(lambda: receiver.commit(key, manifest_of(second, first.name))) == (
        409,
        "name-taken",
    )
    # A directory already there, from whatever put it there, is never overwritten.
    (setup.inbox / "desynced" / second.name).mkdir(parents=True)
    assert refused(lambda: receiver.commit(key, manifest_of(second))) == (409, "name-taken")
    assert (setup.inbox / ".staging" / key / "meta.toml").is_file(), "the upload stays staged"


def test_concurrent_commits_agree(setup: Setup):
    first, second = (recorded.path for recorded in setup.recordings)
    receiver = setup.receiver()
    keys = [put(receiver, first), put(receiver, second)]

    def race(calls: list[Callable[[], object]]) -> list[object]:
        results: list[object] = [None] * len(calls)
        start = threading.Barrier(len(calls))

        def run(i: int) -> None:
            start.wait()
            try:
                results[i] = calls[i]()
            except Refused as error:
                results[i] = error.code

        threads = [threading.Thread(target=run, args=(i,)) for i in range(len(calls))]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        return results

    one_key = race([lambda: receiver.commit(keys[0], manifest_of(first))] * 2)
    assert [result.status for result in one_key] == [Status.STORED] * 2  # type: ignore[union-attr]
    name = "shared.gthrec"
    third = setup.receiver()
    other_key = keys[1]
    results = race(
        [
            lambda: third.commit(other_key, manifest_of(second, name)),
            lambda: receiver.commit(keys[0], manifest_of(first, name)),
        ]
    )
    # keys[0] is committed already, under its own name: a conflict, never a second name.
    assert results[1] == "conflict"
    assert isinstance(results[0], StatusReport) and results[0].status is Status.STORED


def test_two_keys_racing_for_one_name(setup: Setup):
    first, second = (recorded.path for recorded in setup.recordings)
    receiver = setup.receiver()
    keys = [put(receiver, first), put(receiver, second)]
    results: list[object] = [None, None]
    start = threading.Barrier(2)

    def run(i: int, recording: Path) -> None:
        start.wait()
        try:
            results[i] = receiver.commit(keys[i], manifest_of(recording, "shared.gthrec")).status
        except Refused as error:
            results[i] = error.code

    threads = [threading.Thread(target=run, args=(i, r)) for i, r in enumerate((first, second))]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(map(str, results)) == ["name-taken", "stored"]


def test_a_crash_between_two_steps_is_finished(setup: Setup):
    first = setup.recordings[0].path
    receiver = setup.receiver()
    # A commit cut short after its record: the staging directory is still there.
    key, stored = upload(receiver, first)
    os.rename(setup.inbox / "received" / first.name, setup.inbox / ".staging" / key)
    assert setup.receiver().status(key) == stored
    assert (setup.inbox / "received" / first.name).is_dir()
    os.rename(setup.inbox / "received" / first.name, setup.inbox / ".staging" / key)
    assert setup.receiver().requeue() == [first.name]
    assert (setup.inbox / "received" / first.name).is_dir()

    # A verify cut short after its record: the directory is still in received/.
    verified = receiver.verify(first.name)
    moved = setup.inbox / "verified" / "testcore" / first.name
    os.rename(moved, setup.inbox / "received" / first.name)
    assert setup.receiver().status(key) == verified
    assert moved.is_dir(), "moved before verified is answered"
    os.rename(moved, setup.inbox / "received" / first.name)
    assert setup.receiver().requeue() == [], "finished, not queued"
    assert moved.is_dir()


# Pairing.


def test_pairing_makes_credentials_once(tmp_path: Path):
    first = receive.pair(tmp_path, receive.DEFAULT_PORT, adb=False, host="192.168.1.20")
    again = receive.pair(tmp_path, 1234, adb=False, host="192.168.1.20")
    assert (again.token, again.cert_sha256) == (first.token, first.cert_sha256)
    assert again.port == 1234
    assert len(first.token) == 64 and int(first.token, 16) >= 0
    directory = tmp_path / "receiver"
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
    # serve without credentials is a config error.
    monkeypatch.setenv("GTH_CONFIG", str(tmp_path / "other" / "config.toml"))
    code = main(["receive", "serve", "--inbox", str(tmp_path / "i"), "--data-dir", "d"])
    assert code == 2
    assert "isn't paired" in capsys.readouterr().err


# The server, over loopback TLS with the generated certificate.


@dataclass
class Client:
    port: int
    token: str
    cert_sha256: str

    def connection(self) -> http.client.HTTPSConnection:
        """A connection that trusts only the pinned certificate, as the phone does."""
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
        connection = http.client.HTTPSConnection(
            "127.0.0.1", self.port, context=context, timeout=60
        )
        connection.connect()
        assert connection.sock is not None
        der = connection.sock.getpeercert(binary_form=True)  # type: ignore[union-attr]
        assert der is not None and hashlib.sha256(der).hexdigest() == self.cert_sha256
        return connection

    def request(
        self,
        method: str,
        path: str,
        body: bytes | None = None,
        headers: dict[str, str] | None = None,
        token: str | None = None,
    ) -> tuple[int, dict]:
        connection = self.connection()
        try:
            sent = {"Authorization": f"Bearer {token or self.token}"} | (headers or {})
            connection.request(method, f"/v1{path}", body=body, headers=sent)
            response = connection.getresponse()
            return response.status, json.loads(response.read())
        finally:
            connection.close()


@pytest.fixture
def server(setup: Setup, tmp_path: Path) -> Iterator[tuple[Client, receive.Receiver]]:
    made = receive.credentials(tmp_path / "config", create=True)
    receiver = setup.receiver()
    running = receive.ReceiverServer(receiver, made, "127.0.0.1", 0)
    running.start_worker()
    thread = threading.Thread(target=running.serve_forever, daemon=True)
    thread.start()
    try:
        yield Client(running.server_address[1], made.token, made.cert_sha256), receiver
    finally:
        running.shutdown()
        running.stop_worker()
        running.server_close()
        thread.join()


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
