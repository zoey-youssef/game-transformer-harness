"""``gth receive`` (docs/upload.md): the receiver on gth-testcore recordings, called
directly."""

import errno
import hashlib
import io
import json
import os
import shutil
import struct
import threading
import time
from collections.abc import Callable
from pathlib import Path

import pytest

from gtharness import cores, receive
from gtharness.receive import Refused, Status, StatusReport
from gtharness.receive import inbox as inbox_module
from gtharness.receive.inbox import KEEP_FREE_BYTES, LATER_SECONDS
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
    sha256,
    upload,
)


def test_the_receiver_checks_client_fields_before_anything_else(setup: Setup):
    receiver = setup.receiver()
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
        receiver.verify("../x")
    assert not setup.inbox.exists(), "a refused request writes nothing"


def stored_as_sent(setup: Setup, receiver: receive.Receiver, recording: Path, name: str) -> str:
    """Uploads ``recording`` as ``name``, sees it safe on disk byte for byte before any check,
    and returns its key."""
    key, report = upload(receiver, recording, name)
    assert report == StatusReport(Status.STORED), name
    kept = setup.inbox / "received" / name
    assert {f: (kept / f).read_bytes() for f in receive.FILE_NAMES} == {
        f: (recording / f).read_bytes() for f in receive.FILE_NAMES
    }
    return key


def test_whatever_is_complete_is_stored_and_its_check_says_why_not(
    setup: Setup, tmp_path: Path, zstd_raw_frame: Callable[[bytes], bytes]
):
    """Storing looks at nothing but the hashes. What can't be replayed stays, with a reason,
    and none of it is ever started on a core."""
    source = setup.recordings[0].path
    receiver = setup.receiver()

    def variant(name: str, change: Callable[[str], str]) -> Path:
        recording = copy_recording(source, tmp_path / name / source.name)
        rewrite_meta(recording, change)
        return recording

    def game_id(value: str) -> Callable[[str], str]:
        return lambda text: text.replace('game_id = "testcore"', f'game_id = "{value}"')

    branch = '\n[branch]\nparent = "../x.gthrec"\nframe = 0\ncause = "manual"\n'
    rewind = '\n[[rewind]]\nframe = 0\ncause = "manual"\nclip = "a/b.gthrec"\n'
    # A zstd bomb: inputs.bin expands far past what meta.toml's frame count allows.
    bomb = copy_recording(source, tmp_path / "bomb" / source.name)
    (bomb / "inputs.bin").write_bytes(zstd_raw_frame(bytes(8 << 20)))
    garbage = copy_recording(source, tmp_path / "garbage" / source.name)
    (garbage / "meta.toml").write_bytes(b"\xff\x00 not TOML")
    other_core = game_toml_variant(
        source, tmp_path / "core", 'core = "gth_testcore"', 'core = "../x"'
    )
    other_bios = game_toml_variant(
        source, tmp_path / "bios", "gth_testcore_bios.bin", "elsewhere.bin"
    )
    differs = "its game.toml differs from ours"
    nested = "x = " + "[" * 5000 + "]" * 5000 + "\n"
    nested_game = game_toml_variant(
        source, tmp_path / "nested-game", 'core = "gth_testcore"', nested + 'core = "gth_testcore"'
    )
    cases = [
        ("dotdot", variant("dotdot", game_id("..")), "'..' isn't a game's id"),
        ("unknown", variant("unknown", game_id("a-new-game")), "no game 'a-new-game' here"),
        ("branch", variant("branch", lambda text: text + branch), "not a recording directory name"),
        ("rewind", variant("rewind", lambda text: text + rewind), "not a recording directory name"),
        (
            "frames",
            variant("frames", lambda text: text.replace("\nframes = ", "\nframes = 1000000")),
            "frames is over 1000000",
        ),
        ("bomb", bomb, "inputs.bin"),
        ("garbage", garbage, "meta.toml doesn't parse"),
        ("nested", variant("nested", lambda text: nested + text), "meta.toml doesn't parse"),
        ("nested-game", nested_game, "recurse"),
        ("core", other_core, differs),
        ("bios", other_bios, differs),
    ]
    for name, recording, reason in cases:
        key = stored_as_sent(setup, receiver, recording, f"{name}.gthrec")
        report = receiver.verify(key)
        assert report.status is Status.UNVERIFIABLE, name
        assert report.reason and reason in report.reason, (name, report.reason)
        assert (setup.inbox / "received" / f"{name}.gthrec" / "meta.toml").is_file()
    assert not (setup.inbox / "verified").exists()


def game_toml_variant(source: Path, out: Path, old: str, new: str) -> Path:
    """``source`` with another ``game.toml``, which its ``meta.toml`` agrees with."""
    recording = copy_recording(source, out / source.name)
    game = recording / "game.toml"
    before = hashlib.sha1(game.read_bytes()).hexdigest()
    text = game.read_text(encoding="utf-8")
    assert old in text
    game.write_text(text.replace(old, new), encoding="utf-8")
    after = hashlib.sha1(game.read_bytes()).hexdigest()
    rewrite_meta(recording, lambda text: text.replace(before, after))
    return recording


def test_only_an_upload_that_isnt_whole_is_refused(setup: Setup):
    source, other = (recorded.path for recorded in setup.recordings)
    receiver = setup.receiver()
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


def test_a_full_disk_is_for_later(setup: Setup, monkeypatch: pytest.MonkeyPatch):
    recording = setup.recordings[0].path
    receiver = setup.receiver()
    usage = shutil.disk_usage(setup.data)
    full = type(usage)(usage.total, usage.total, KEEP_FREE_BYTES)
    with monkeypatch.context() as patched:
        patched.setattr(shutil, "disk_usage", lambda path: full)
        assert refused(lambda: put(receiver, recording)) == (507, "no-space"), "5xx: tried again"
    assert not setup.inbox.exists()
    assert upload(receiver, recording)[1].status is Status.STORED


def test_practice_tries_are_filed_apart(setup: Setup, tmp_path: Path):
    """A try is replayed like a run, but never lands in ``verified/``, which is exported for
    training. A run of the same name is stored beside it, under another."""
    run = setup.recordings[0].path
    tried = copy_recording(run, tmp_path / "practice" / run.name)
    with open(tried / "meta.toml", "a", encoding="utf-8") as meta:
        meta.write(f'\n[practice]\nspot = "Boss"\nstate_sha1 = "{"0" * 40}"\n')
    receiver = setup.receiver()
    key = stored_as_sent(setup, receiver, tried, tried.name)
    assert receiver.verify(key) == StatusReport(Status.VERIFIED)
    assert (setup.inbox / "practice" / "testcore" / tried.name / "meta.toml").is_file()
    assert not (setup.inbox / "verified").exists()
    assert setup.receiver().status(key) == StatusReport(Status.VERIFIED), "after a restart"
    run_key, _ = upload(receiver, run)
    assert receiver.verify(run_key) == StatusReport(Status.VERIFIED)
    filed = [path.name for path in (setup.inbox / "verified" / "testcore").iterdir()]
    assert filed == [f"{run_key}.gthrec"]


def test_what_couldnt_be_checked_is_tried_again_when_something_changes(setup: Setup):
    recording = setup.recordings[0].path
    core = next((setup.data / "cores").iterdir())
    held = core.read_bytes()
    core.write_bytes(b"another build")
    receiver = setup.receiver()
    assert receiver.requeue() == []
    key, _ = upload(receiver, recording)
    report = receiver.verify(key)
    assert report.status is Status.UNVERIFIABLE
    assert report.reason and "isn't the build cores.lock pins" in report.reason
    assert (setup.inbox / "received" / recording.name).is_dir(), "left in received/"
    assert receiver.recheck() == [], "nothing changed"
    core.write_bytes(held)
    assert receiver.recheck() == [key]
    assert receiver.recheck() == [], "once per change"
    # A restart tries it too.
    assert setup.receiver().requeue() == [key]
    assert receiver.verify(key).status is Status.VERIFIED
    core.write_bytes(held + b"\n")
    assert receiver.recheck() == [], "settled"


def test_another_core_version_is_named(setup: Setup):
    recording = setup.recordings[0].path
    core = next((setup.data / "cores").iterdir())
    receiver = setup.receiver(pinned_lock("gth_testcore", sha256(core), "0.2.0"))
    key, _ = upload(receiver, recording)
    assert receiver.verify(key).reason == (
        "recorded with gth_testcore '0.1.0', which no cores.lock here or published pins for "
        + cores.TARGET
    )


def test_an_updated_checkout_game_toml_counts_at_the_next_check(setup: Setup):
    recording = setup.recordings[0].path
    checkout = setup.games / "testcore" / "game.toml"
    current = checkout.read_text(encoding="utf-8")
    checkout.write_text(current.replace("gth_testcore_bios.bin", "other.bin"), encoding="utf-8")
    receiver = setup.receiver()
    receiver.requeue()
    key, _ = upload(receiver, recording)
    assert receiver.verify(key).status is Status.UNVERIFIABLE
    checkout.write_text(current, encoding="utf-8")
    assert receiver.recheck() == [key]
    assert receiver.verify(key) == StatusReport(Status.VERIFIED)


def test_two_recordings_with_one_name_are_both_stored(setup: Setup):
    first, second = (recorded.path for recorded in setup.recordings)
    receiver = setup.receiver()
    keys = [put(receiver, first), put(receiver, second)]
    start = threading.Barrier(2)
    results: list[object] = [None, None]

    def run(i: int, recording: Path) -> None:
        start.wait()
        results[i] = receiver.commit(keys[i], manifest_of(recording, "shared.gthrec")).status

    threads = [threading.Thread(target=run, args=(i, r)) for i, r in enumerate((first, second))]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert results == [Status.STORED] * 2
    folders = {path.name for path in (setup.inbox / "received").iterdir()}
    assert folders in ({"shared.gthrec", f"{key}.gthrec"} for key in keys)
    for key in keys:
        assert receiver.verify(key).status is Status.VERIFIED
    assert {p.name for p in (setup.inbox / "verified" / "testcore").iterdir()} == folders
    # The name stays taken once filed, and a record from before folders had names still counts.
    for key in keys:
        path = setup.inbox / "keys" / f"{key}.json"
        record = json.loads(path.read_text(encoding="utf-8"))
        if record["folder"] == record["dir_name"]:
            del record["folder"]
            path.write_text(json.dumps(record), encoding="utf-8")
        assert setup.receiver().status(key).status is Status.VERIFIED


def full_disk(*args: object, **options: object) -> None:
    raise OSError(errno.ENOSPC, "No space left on device")


def assert_each_is_filed_as_itself(setup: Setup, recordings: dict[str, Path]) -> None:
    """Every key is verified, and the folder its record names holds its own files."""
    for key, recording in recordings.items():
        record = json.loads((setup.inbox / "keys" / f"{key}.json").read_text(encoding="utf-8"))
        kept = setup.inbox / "verified" / "testcore" / record["folder"]
        for name in receive.FILE_NAMES:
            assert (kept / name).read_bytes() == (recording / name).read_bytes()
        assert setup.receiver().status(key) == StatusReport(Status.VERIFIED)


def test_a_name_is_taken_before_its_files_are_moved(setup: Setup, monkeypatch: pytest.MonkeyPatch):
    """A commit whose rename failed still owns its name: the next recording of that name must
    not get its folder, and its check."""
    first, second = (recorded.path for recorded in setup.recordings)
    receiver = setup.receiver()
    with monkeypatch.context() as patched:
        patched.setattr(inbox_module.os, "rename", full_disk)
        with pytest.raises(OSError):
            upload(receiver, first, "shared.gthrec")
    assert receiver.pending.get_nowait() == key_of(first), "queued all the same"
    other, _ = upload(receiver, second, "Shared.gthrec")  # One name on a Mac's disk.
    for key in (key_of(first), other):
        assert receiver.verify(key) == StatusReport(Status.VERIFIED)
    assert_each_is_filed_as_itself(setup, {key_of(first): first, other: second})


def test_a_name_made_of_anothers_key_is_taken_too(setup: Setup, tmp_path: Path):
    first, second = (recorded.path for recorded in setup.recordings)
    receiver = setup.receiver()
    posing, _ = upload(receiver, second, f"{key_of(first)}.gthrec")
    third = copy_recording(second, tmp_path / "third" / "third.gthrec")
    rewrite_meta(third, lambda text: text + "\n# another\n")
    upload(receiver, third, "same.gthrec")
    key, _ = upload(receiver, first, "same.gthrec")
    for each in (key, posing):
        assert receiver.verify(each) == StatusReport(Status.VERIFIED)
    assert_each_is_filed_as_itself(setup, {key: first, posing: second})


def test_a_folder_put_there_by_hand_is_not_taken_for_the_recording(setup: Setup):
    """Between the record and the rename: the recording goes elsewhere, whole."""
    first, second = (recorded.path for recorded in setup.recordings)
    receiver = setup.receiver()
    key, _ = upload(receiver, first)
    received = setup.inbox / "received" / first.name
    os.rename(received, setup.inbox / ".staging" / key)
    copy_recording(second, received)
    assert setup.receiver().requeue() == [key]
    assert receiver.verify(key) == StatusReport(Status.VERIFIED)
    assert_each_is_filed_as_itself(setup, {key: first})


def test_verified_is_only_said_of_the_files_that_were_sent(setup: Setup):
    """The phone deletes its copy on it. Whatever put others there, before the check or
    after."""
    first, second = (recorded.path for recorded in setup.recordings)
    receiver = setup.receiver()
    key, _ = upload(receiver, first)
    received = setup.inbox / "received" / first.name
    own = received.rename(setup.inbox.parent / "own")
    copy_recording(second, received)  # It would replay without a desync.
    report = receiver.verify(key)
    assert report.status is Status.UNVERIFIABLE
    assert report.reason == f"the files in {first.name} aren't the ones that were sent"
    shutil.rmtree(received)
    own.rename(received)
    assert receiver.verify(key) == StatusReport(Status.VERIFIED)

    filed = setup.inbox / "verified" / "testcore" / first.name
    checks = (filed / "checks.bin").read_bytes()
    (filed / "checks.bin").write_bytes(checks[:-1])
    for asked in (receiver, setup.receiver()):
        report = asked.status(key)
        assert report.status is Status.UNVERIFIABLE
        assert report.reason and "aren't here unchanged" in report.reason
    (filed / "checks.bin").write_bytes(checks)
    assert receiver.status(key) == StatusReport(Status.VERIFIED)
    shutil.rmtree(filed)
    assert receiver.status(key).status is Status.UNVERIFIABLE


def test_a_check_that_fails_here_is_tried_again(setup: Setup, monkeypatch: pytest.MonkeyPatch):
    receiver = setup.receiver()
    key, _ = upload(receiver, setup.recordings[0].path)
    with monkeypatch.context() as patched:
        patched.setattr(inbox_module, "_write_durably", full_disk)
        with pytest.raises(OSError):
            receiver.verify(key)
    assert receiver.status(key) == StatusReport(Status.STORED)
    assert receiver.recheck() == []
    now = time.monotonic()
    monkeypatch.setattr(time, "monotonic", lambda: now + LATER_SECONDS + 1)
    assert receiver.recheck() == [key]
    assert receiver.verify(key) == StatusReport(Status.VERIFIED)
    assert receiver.recheck() == []
    assert refused(lambda: receiver.verify("0" * 64)) == (404, "not-found")
    assert receiver.recheck() == [], "a key nobody sent isn't kept"


def test_one_recording_that_cant_be_moved_doesnt_stop_the_start(
    setup: Setup, monkeypatch: pytest.MonkeyPatch
):
    receiver = setup.receiver()
    keys = [upload(receiver, recorded.path)[0] for recorded in setup.recordings]
    name = setup.recordings[0].path.name
    os.rename(setup.inbox / "received" / name, setup.inbox / ".staging" / keys[0])
    monkeypatch.setattr(inbox_module.os, "rename", full_disk)
    assert setup.receiver().requeue() == keys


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
    assert stored == StatusReport(Status.STORED)
    assert (setup.inbox / "received" / recording.name / "meta.toml").is_file()
    assert not (setup.inbox / ".staging" / key).exists()
    assert receiver.pending.get_nowait() == key

    # A restart between commit and verify: still stored, and queued again.
    receiver = setup.receiver()
    assert receiver.status(key) == stored
    assert receiver.commit(key, manifest_of(recording)) == stored, "not name-taken"
    assert receiver.requeue() == [key]
    verified = receiver.verify(key)
    assert verified == StatusReport(Status.VERIFIED)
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
    assert receiver.commit(key, manifest_of(recording, "other.gthrec")) == verified, "kept once"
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
    desynced = receiver.verify(key)
    assert desynced.status is Status.DESYNCED
    assert desynced.frame == tampered
    assert desynced.detail and "RAM variable score" in desynced.detail
    assert (setup.inbox / "desynced" / recording.name / "meta.toml").is_file()
    assert setup.receiver().status(key) == desynced
    assert setup.receiver().requeue() == []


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
    assert report == StatusReport(Status.STORED)
    assert receiver.verify(key) == StatusReport(Status.VERIFIED)
    record = json.loads((setup.inbox / "keys" / f"{key}.json").read_text(encoding="utf-8"))
    assert record["game_config_identical"] is False
    receipt = json.loads((setup.inbox / "receipts.jsonl").read_text(encoding="utf-8"))
    assert receipt["game_config_identical"] is False


def test_a_replay_that_runs_over_its_time_is_stopped(setup: Setup, monkeypatch):
    recording = setup.recordings[0].path
    receiver = setup.receiver()
    key, _ = upload(receiver, recording)
    assert receive.replay_timeout(3600) == 70.0, "a minute plus 10 s per minute of game time"
    monkeypatch.setattr("gtharness.receive.checking.replay_timeout", lambda frames: 0.0)
    report = receiver.verify(key)
    assert report.status is Status.UNVERIFIABLE
    assert report.reason == "the replay took over 0 s: stopped"


def test_a_recording_deleted_by_hand_is_unverifiable(setup: Setup):
    recording = setup.recordings[0].path
    receiver = setup.receiver()
    key, _ = upload(receiver, recording)
    shutil.rmtree(setup.inbox / "received" / recording.name)
    report = receiver.verify(key)
    assert report.status is Status.UNVERIFIABLE
    assert report.reason == f"{recording.name} is missing"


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
    # keys[0] is committed already, under its own name: it isn't stored again.
    assert all(isinstance(r, StatusReport) and r.status is Status.STORED for r in results)
    assert sorted(path.name for path in (setup.inbox / "received").iterdir()) == sorted(
        [first.name, name]
    )


def test_a_crash_between_two_steps_is_finished(setup: Setup):
    first = setup.recordings[0].path
    receiver = setup.receiver()
    # A commit cut short after its record: the staging directory is still there.
    key, stored = upload(receiver, first)
    os.rename(setup.inbox / "received" / first.name, setup.inbox / ".staging" / key)
    assert setup.receiver().status(key) == stored
    assert (setup.inbox / "received" / first.name).is_dir()
    os.rename(setup.inbox / "received" / first.name, setup.inbox / ".staging" / key)
    assert setup.receiver().requeue() == [key]
    assert (setup.inbox / "received" / first.name).is_dir()

    # A verify cut short after its record: the directory is still in received/.
    verified = receiver.verify(key)
    moved = setup.inbox / "verified" / "testcore" / first.name
    os.rename(moved, setup.inbox / "received" / first.name)
    assert setup.receiver().status(key) == verified
    assert moved.is_dir(), "moved before verified is answered"
    os.rename(moved, setup.inbox / "received" / first.name)
    assert setup.receiver().requeue() == [], "finished, not queued"
    assert moved.is_dir()
