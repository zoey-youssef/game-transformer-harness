"""``gth receive`` (docs/upload.md): the receiver on gth-testcore recordings, called
directly."""

import hashlib
import io
import json
import os
import shutil
import struct
import threading
import tomllib
from collections.abc import Callable
from pathlib import Path

import pytest

from gtharness import receive
from gtharness.receive import Refused, Status, StatusReport
from receive_support import (
    _ABC_SHA256,
    FRAMESKIP,
    A,
    Setup,
    copy_recording,
    key_of,
    manifest_of,
    pinned_lock,
    put,
    refused,
    rewrite_meta,
    upload,
)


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
    assert json.loads(receipts[0])["game_config_identical"] is True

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


def test_an_uploaded_game_toml_that_doesnt_match_is_never_replayed(setup: Setup, tmp_path: Path):
    """A game.toml that differs from the checkout's in a compared field, even one naming a
    core or files outside any directory, is stored and never replayed."""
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
            "its game.toml differs from this checkout's in what the replay depends on "
            "(anything but ram, reward and episode): update the app or the checkout"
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


def test_a_checkout_with_other_ram_rules_still_verifies(setup: Setup):
    """The rules computed from RAM (ram, reward, episode) may differ between the app's
    game.toml and the checkout's: the replay checks the recording's own RAM variables, so it
    verifies, and the record and receipt say the files weren't identical."""
    recording = setup.recordings[0].path
    checkout = setup.games / "testcore" / "game.toml"
    text = checkout.read_text(encoding="utf-8")
    for old, new in [
        (
            "[ram.prng_swapped]",
            '[ram.lives]\naddress = 8\nsize = 1\nencoding = "le"\n\n[ram.prng_swapped]',
        ),
        ('terminate = "score >= 20 && prng != 0"', 'terminate = "lives == 0"'),
        ("score = 0.5", "score = 1.0"),
        (
            "{ press = [], frames = 1 },\n]\n\n[reward]",
            "{ press = [], frames = 9 },\n]\n\n[reward]",
        ),
    ]:
        assert text.count(old) == 1, old
        text = text.replace(old, new)
    checkout.write_text(text, encoding="utf-8")
    receiver = setup.receiver()
    key, report = upload(receiver, recording)
    assert report == StatusReport(Status.STORED, game_config_matches=True)
    assert receiver.verify(recording.name) == StatusReport(
        Status.VERIFIED, game_config_matches=True
    )
    record = json.loads((setup.inbox / "keys" / f"{key}.json").read_text(encoding="utf-8"))
    assert (record["game_config_matches"], record["game_config_identical"]) == (True, False)
    receipt = json.loads((setup.inbox / "receipts.jsonl").read_text(encoding="utf-8"))
    assert (receipt["game_config_matches"], receipt["game_config_identical"]) == (True, False)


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


def test_practice_tries_are_filed_apart(setup: Setup, tmp_path: Path):
    """A try is replayed like a run, but never lands in ``verified/``, which is exported for
    training; a try and a run can't share a name either."""
    run = setup.recordings[0].path
    tried = copy_recording(run, tmp_path / "practice" / run.name)
    with open(tried / "meta.toml", "a", encoding="utf-8") as meta:
        meta.write(f'\n[practice]\nspot = "Boss"\nstate_sha1 = "{"0" * 40}"\n')
    receiver = setup.receiver()
    key = put(receiver, tried)
    assert receiver.commit(key, manifest_of(tried)).status is Status.STORED
    assert receiver.verify(tried.name).status is Status.VERIFIED
    game_id = tomllib.loads((run / "meta.toml").read_text(encoding="utf-8"))["game_id"]
    assert (setup.inbox / "practice" / game_id / tried.name / "meta.toml").is_file()
    assert not (setup.inbox / "verified").exists()
    assert setup.receiver().status(key).status is Status.VERIFIED, "after a restart"
    run_key = put(receiver, run)
    assert refused(lambda: receiver.commit(run_key, manifest_of(run))) == (409, "name-taken")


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
