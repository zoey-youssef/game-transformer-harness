"""Checking a recording the checkout can't (docs/upload.md, "Checking"): with the cores and
settings main's history has, from a GitHub that answers from memory."""

import hashlib
import json
import re
import shutil
import struct
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from email.message import Message
from pathlib import Path

import pytest

from gtharness import _native, cores, receive
from gtharness.receive import Status
from gtharness.receive.checking import Recorded
from gtharness.receive.published import HISTORY_SECONDS, NotFound, Unreachable, _get
from receive_support import (
    FRAMESKIP,
    A,
    Setup,
    copy_recording,
    pinned_lock,
    refused,
    rewrite_meta,
    sha256,
    upload,
)

GAME = "games/testcore/game.toml"
DELETED = "(this commit deleted the file)"


class FakeGitHub:
    """Main's history of some paths, newest first, and every URL asked for."""

    def __init__(self, **files: list[str]) -> None:
        self.files = {
            "cores.lock": files.get("locks", []),
            GAME: files.get("configs", []),
            "games": files.get("configs", []),
        }
        self.asked: list[str] = []
        self.down = False

    def __call__(self, url: str) -> bytes:
        self.asked.append(url)
        if self.down:
            raise Unreachable("no network")
        found = re.fullmatch(
            r"https://api\.github\.com/repos/zoey-youssef/game-transformer-harness/commits"
            r"\?sha=main&path=([a-z0-9./-]+)&per_page=100&page=([0-9])",
            url,
        )
        if found:
            texts = self.files.get(found[1], [])
            return json.dumps([{"sha": _commit(text)} for text in texts]).encode()
        found = re.fullmatch(
            r"https://raw\.githubusercontent\.com/zoey-youssef/game-transformer-harness/"
            r"([0-9a-f]{40})/([a-z0-9./-]+)",
            url,
        )
        assert found, url
        text = next(t for t in self.files[found[2]] if _commit(t) == found[1])
        if text == DELETED:
            raise NotFound(f"{url}: HTTP Error 404: Not Found")
        return text.encode()


def _commit(text: str) -> str:
    return hashlib.sha1(text.encode()).hexdigest()


def lock_text(library_version: str, digest: str, commit: str = "0" * 40) -> str:
    lock = pinned_lock("gth_testcore", digest, library_version)
    return lock.to_toml().replace("0123456789abcdef0123456789abcdef01234567", commit)


@pytest.fixture
def moved(setup: Setup, tmp_path: Path) -> tuple[Setup, str, Path]:
    """``setup`` after its checkout moved to a newer core, which the recordings weren't made
    with; the old one's hash; and the folder its release is in."""
    core = setup.data / "cores" / _native.library_file("gth_testcore", cores.TARGET)
    assets = tmp_path / "assets"
    assets.mkdir()
    shutil.copyfile(core, assets / _native.asset_name("gth_testcore", cores.TARGET))
    digest = sha256(core)
    core.write_bytes(b"a newer build")
    setup.lock = pinned_lock("gth_testcore", sha256(core), "0.2.0")
    return setup, digest, assets


def test_an_older_core_is_fetched_kept_and_used(moved: tuple[Setup, str, Path]):
    setup, digest, assets = moved
    github = FakeGitHub(
        locks=["not a lock", lock_text("0.2.0", "1" * 64), lock_text("0.1.0", digest)]
    )
    receiver = setup.receiver(published=receive.Published(github))
    receiver.checker.builds.source = str(assets)
    first, second = (upload(receiver, recorded.path)[0] for recorded in setup.recordings)
    assert receiver.verify(first).status is Status.VERIFIED
    build = setup.data / "builds" / digest / _native.library_file("gth_testcore", cores.TARGET)
    assert sha256(build) == digest
    shutil.rmtree(assets)
    assert receiver.verify(second).status is Status.VERIFIED, "kept, not fetched again"
    asked = len(github.asked)
    assert len(set(github.asked)) == asked, "nothing is asked for twice"


def test_a_game_only_main_has_is_checked(setup: Setup):
    """The app may be ahead of the receiver's checkout: a new game, or settings changed
    since."""
    current = (setup.games / "testcore" / "game.toml").read_text(encoding="utf-8")
    older = current.replace("gth_testcore_bios.bin", "other.bin")
    shutil.rmtree(setup.games / "testcore")
    github = FakeGitHub(configs=["not a game", older, current])
    receiver = setup.receiver(published=receive.Published(github))
    key, _ = upload(receiver, setup.recordings[0].path)
    assert receiver.verify(key).status is Status.VERIFIED


def test_a_game_main_has_removed_is_checked(setup: Setup):
    """GitHub lists the commit that deleted a file among the file's own."""
    current = (setup.games / "testcore" / "game.toml").read_text(encoding="utf-8")
    shutil.rmtree(setup.games / "testcore")
    github = FakeGitHub(configs=[DELETED, current])
    receiver = setup.receiver(published=receive.Published(github))
    key, _ = upload(receiver, setup.recordings[0].path)
    assert receiver.verify(key).status is Status.VERIFIED


def test_only_a_404_means_there_is_no_such_file(monkeypatch: pytest.MonkeyPatch):
    def answer(code: int) -> None:
        def urlopen(request, timeout):
            raise urllib.error.HTTPError(request.full_url, code, "no", Message(), None)

        monkeypatch.setattr(urllib.request, "urlopen", urlopen)

    answer(404)
    with pytest.raises(NotFound):
        _get("https://example.invalid/x")
    answer(403)  # What GitHub answers over its limit.
    with pytest.raises(Unreachable) as over:
        _get("https://example.invalid/x")
    assert not isinstance(over.value, NotFound)


def test_what_was_known_of_main_still_counts_without_a_network(
    moved: tuple[Setup, str, Path], monkeypatch: pytest.MonkeyPatch
):
    setup, digest, assets = moved
    github = FakeGitHub(locks=[lock_text("0.1.0", digest)])
    receiver = setup.receiver(published=receive.Published(github))
    receiver.checker.builds.source = str(assets)
    first, second = (upload(receiver, recorded.path)[0] for recorded in setup.recordings)
    assert receiver.verify(first).status is Status.VERIFIED
    github.down = True
    now = time.monotonic()
    monkeypatch.setattr(time, "monotonic", lambda: now + HISTORY_SECONDS + 1)
    assert receiver.verify(second).status is Status.VERIFIED


def test_a_desync_on_another_commits_build_isnt_settled(
    setup: Setup, tmp_path: Path, zstd_raw_frame: Callable[[bytes], bytes]
):
    """The core may be what differs: the right one's pin can still be published."""
    recorded = setup.recordings[0]
    recording = copy_recording(recorded.path, tmp_path / "x" / recorded.path.name)
    inputs = bytearray(b"GTHINPUT")
    for mask in recorded.masks:
        for i in range(FRAMESKIP):
            inputs += struct.pack("<HB", mask ^ A, int(i == FRAMESKIP - 1))
    (recording / "inputs.bin").write_bytes(zstd_raw_frame(bytes(inputs)))
    lock = f'\n[core.lock]\nrepo = "https://example.invalid/core"\ncommit = "{"9" * 40}"\n'
    rewrite_meta(recording, lambda text: text + lock)
    receiver = setup.receiver()
    key, _ = upload(receiver, recording)
    report = receiver.verify(key)
    assert report.status is Status.UNVERIFIABLE
    assert report.reason and "another source commit" in report.reason
    assert setup.receiver().requeue() == [key]


def test_a_reason_tells_the_phone_no_paths(setup: Setup):
    receiver = setup.receiver()
    key, _ = upload(receiver, setup.recordings[0].path)
    (setup.data / "system" / "gth_testcore_bios.bin").unlink()
    reason = receiver.verify(key).reason
    assert reason and "BIOS files missing from <data dir>" in reason
    assert str(setup.data.parent) not in reason


def test_a_recording_only_selects_among_published_builds(moved: tuple[Setup, str, Path]):
    """With none that fits nothing is downloaded, and a missing ROM is seen before a build is
    fetched for it."""
    setup, digest, assets = moved
    github = FakeGitHub(locks=[lock_text("0.3.0", digest)])
    receiver = setup.receiver(published=receive.Published(github))
    receiver.checker.builds.source = str(assets)
    key, _ = upload(receiver, setup.recordings[0].path)
    report = receiver.verify(key)
    assert report.reason and "no cores.lock here or published pins" in report.reason

    github = FakeGitHub(locks=[lock_text("0.1.0", digest)])
    receiver = setup.receiver(published=receive.Published(github))
    receiver.checker.builds.source = str(assets)
    receiver.checker.rom_dir = setup.inbox  # No ROM here.
    assert receiver.verify(key).status is Status.UNVERIFIABLE
    assert not (setup.data / "builds").exists()


def test_a_checkout_newer_than_this_process_doesnt_hide_published_settings(
    setup: Setup, capsys: pytest.CaptureFixture[str]
):
    """Between an update of the checkout and the restart, it can have a field unknown here."""
    path = setup.games / "testcore" / "game.toml"
    readable = path.read_text(encoding="utf-8")
    path.write_text("newer_field = 1\n" + readable, encoding="utf-8")
    receiver = setup.receiver(published=receive.Published(FakeGitHub()))
    key, _ = upload(receiver, setup.recordings[0].path)
    report = receiver.verify(key)
    assert report.status is Status.UNVERIFIABLE
    assert report.reason and "newer_field" in report.reason, "what is wrong, not `no game`"
    warning = capsys.readouterr().err
    assert f"{path} passed over" in warning and "newer_field" in warning, "a typo is seen"

    receiver.checker.published = receive.Published(FakeGitHub(configs=[readable]))
    assert receiver.verify(key).status is Status.VERIFIED
    assert "passed over" not in capsys.readouterr().err, "said once"


def test_of_two_builds_with_one_version_the_recordings_own_is_used(setup: Setup):
    other, own = (lock_text("0.1.0", digit * 64, digit * 40) for digit in "12")
    published = receive.Published(FakeGitHub(locks=[other, own]))
    checker = receive.Checker(
        setup.data, None, setup.games, pinned_lock("gth_testcore", "0" * 64, "0.2.0"), published
    )

    def pinned(commit: str | None) -> str:
        recorded = Recorded("testcore", False, 1, "0.1.0", commit, True)
        lock = checker._pinning("gth_testcore", recorded)
        assert lock is not None
        return lock.artifacts("gth_testcore")[cores.TARGET]

    assert pinned("2" * 40) == "2" * 64
    assert pinned(None) == pinned("3" * 40) == "1" * 64, "else the newest"


def test_without_a_network_it_waits_and_is_tried_again(
    moved: tuple[Setup, str, Path], monkeypatch: pytest.MonkeyPatch
):
    setup, digest, assets = moved
    github = FakeGitHub(locks=[lock_text("0.1.0", digest)])
    github.down = True
    receiver = setup.receiver(published=receive.Published(github))
    receiver.checker.builds.source = str(assets)
    keys = [upload(receiver, recorded.path)[0] for recorded in setup.recordings]
    for key in keys:
        report = receiver.verify(key)
        assert (report.status, report.reason) == (Status.UNVERIFIABLE, "no network")
    assert len(github.asked) == len(set(github.asked)), "a dead network is waited for once"
    assert receiver.recheck() == []
    now = time.monotonic()
    monkeypatch.setattr(time, "monotonic", lambda: now + HISTORY_SECONDS + 1)
    github.down = False
    assert receiver.recheck() == sorted(keys), "the network is back"
    assert receiver.verify(keys[0]).status is Status.VERIFIED

    # Main answers, only the download fails: nothing changes, so time decides.
    shutil.rmtree(setup.data / "builds")
    held = assets.rename(assets.with_name("held"))
    assert receiver.verify(keys[1]).status is Status.UNVERIFIABLE
    assert not any((setup.data / "builds").iterdir())
    held.rename(assets)
    assert receiver.recheck() == []
    monkeypatch.setattr(time, "monotonic", lambda: now + HISTORY_SECONDS + 3602)
    assert receiver.recheck() == [keys[1]]
    assert receiver.verify(keys[1]).status is Status.VERIFIED


def test_a_pin_published_later_is_noticed(moved: tuple[Setup, str, Path], monkeypatch):
    setup, digest, assets = moved
    github = FakeGitHub()
    receiver = setup.receiver(published=receive.Published(github))
    receiver.checker.builds.source = str(assets)
    key, _ = upload(receiver, setup.recordings[0].path)
    assert receiver.verify(key).status is Status.UNVERIFIABLE
    github.files["cores.lock"] = [lock_text("0.1.0", digest)]
    assert receiver.recheck() == [], "asked a moment ago"
    now = time.monotonic()
    monkeypatch.setattr(time, "monotonic", lambda: now + HISTORY_SECONDS + 1)
    assert receiver.recheck() == [key]
    assert receiver.verify(key).status is Status.VERIFIED


def test_a_wrong_build_is_never_kept(moved: tuple[Setup, str, Path]):
    setup, digest, assets = moved
    next(assets.iterdir()).write_bytes(b"not the pinned build")
    github = FakeGitHub(locks=[lock_text("0.1.0", digest)])
    receiver = setup.receiver(published=receive.Published(github))
    receiver.checker.builds.source = str(assets)
    key, _ = upload(receiver, setup.recordings[0].path)
    report = receiver.verify(key)
    assert report.status is Status.UNVERIFIABLE
    assert report.reason and "SHA-256" in report.reason
    assert not any((setup.data / "builds").iterdir())


def test_a_burst_of_builds_is_fetched_one_at_a_time_within_the_cap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    file = _native.library_file("gth_testcore", cores.TARGET)
    contents = [bytes([i]) * 1000 for i in range(12)]
    locks = [pinned_lock("gth_testcore", hashlib.sha256(data).hexdigest()) for data in contents]
    running: list[int] = []
    most = []

    def fetch_build(lock, name, target, path: Path, source) -> None:
        running.append(1)
        most.append(len(running))
        time.sleep(0.01)
        path.write_bytes(contents[locks.index(lock)])
        running.pop()

    monkeypatch.setattr(cores, "fetch_build", fetch_build)
    builds = receive.Builds(tmp_path / "builds", cap=3500)

    def held() -> set[bytes]:
        return {path.read_bytes() for path in (tmp_path / "builds").glob(f"*/{file}")}

    threads = [threading.Thread(target=builds.get, args=(lock, "gth_testcore")) for lock in locks]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(most) == len(locks) and max(most) == 1
    assert len(held()) == 3, "3500 bytes hold three of 1000"

    # The ones used last stay.
    for i in (0, 1, 2, 0, 3):
        builds.get(locks[i], "gth_testcore")
        time.sleep(0.01)
    assert held() == {contents[i] for i in (2, 0, 3)}

    usage = shutil.disk_usage(tmp_path)
    full = type(usage)(usage.total, usage.total, cores.MAX_BUILD_BYTES)
    monkeypatch.setattr(shutil, "disk_usage", lambda path: full)
    with pytest.raises(Unreachable, match="no room"):
        builds.get(locks[5], "gth_testcore")


def test_a_build_download_has_a_size_limit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    big = tmp_path / "from" / "core.bin"
    big.parent.mkdir()
    big.write_bytes(bytes(2000))
    monkeypatch.setattr(cores, "MAX_BUILD_BYTES", 1999)
    with pytest.raises(receive.ConfigError, match="not a core build"):
        cores._copy(big.parent.as_uri(), "core.bin", tmp_path / "out")


def test_a_request_is_never_answered_by_the_network(setup: Setup):
    github = FakeGitHub()
    receiver = setup.receiver(published=receive.Published(github))
    assert receiver.requeue() == []
    key, report = upload(receiver, setup.recordings[0].path)
    assert report.status is receiver.status(key).status is Status.STORED
    assert refused(lambda: receiver.status("../x")) == (400, "bad-key")
    assert github.asked == []
