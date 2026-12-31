"""What the ``gth receive`` tests (``tests/receive/``) share beyond their fixtures: recordings
of the test core, a receiver on them, uploads and the HTTPS client. A plain module on
pytest's ``pythonpath``, as ``testcore_files.py`` is."""

import hashlib
import http.client
import io
import json
import shutil
import ssl
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pytest

from gtharness import _native, cores, receive
from gtharness.env import RetroEnv
from gtharness.receive import Manifest, Refused
from gtharness.record import Record
from gtharness.rewards import score_delta

_ABC_SHA256 = "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"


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
        credits=1,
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

    def receiver(
        self, lock: _native.CoresLock | None = None, published: receive.Published | None = None
    ) -> receive.Receiver:
        """A new receiver on the inbox: a new one is what a restart makes."""
        checker = receive.Checker(self.data, None, self.games, lock or self.lock, published)
        return receive.Receiver(self.inbox, checker)


def pinned_lock(name: str, sha256: str | None, library_version: str = "0.1.0") -> _native.CoresLock:
    artifacts = f'"{cores.TARGET}" = "{sha256}"\n' if sha256 else ""
    text = (
        'build = "test/glibc-0"\n'
        'android_build = "ndk-0/api-0"\n\n'
        f"[cores.{name}]\n"
        'repo = "https://example.invalid/core"\n'
        'commit = "0123456789abcdef0123456789abcdef01234567"\n'
        f'library_version = "{library_version}"\n\n'
        f"[cores.{name}.artifacts]\n{artifacts}"
    )
    return _native.CoresLock.parse(text, "test lock")


COMMIT = "0123456789abcdef0123456789abcdef01234567"
SIGNER = "ab" * 32
PHONE_CORE = b"stands in for the test core's build for the phone"


def phone_lock_text() -> str:
    """A cores lock pinning ``PHONE_CORE`` as the test core's build for the phone."""
    return (
        'build = "test/glibc-0"\n'
        'android_build = "ndk-0/api-0"\n\n'
        "[cores.gth_testcore]\n"
        'repo = "https://example.invalid/core"\n'
        f'commit = "{COMMIT}"\n'
        'library_version = "0.1.0"\n\n'
        "[cores.gth_testcore.artifacts]\n"
        f'{cores.ANDROID_TARGET} = "{hashlib.sha256(PHONE_CORE).hexdigest()}"\n'
    )


def make_apk(path: Path, game_toml: str, **changes: bytes | None) -> Path:
    """The parts of an app build ``publish`` reads, zipped: the lock, the test core's game, its
    phone build and a native library with the commit in it. ``changes`` replaces a member's
    bytes, or leaves it out (None), by its file name without the extension."""
    members = {
        "assets/cores.lock": phone_lock_text().encode(),
        "assets/games/testcore/game.toml": game_toml.encode(),
        "lib/arm64-v8a/libgth_testcore_libretro.so": PHONE_CORE,
        "lib/arm64-v8a/libgth_android.so": b"\0" + COMMIT.encode() + b"\0",
    }
    with zipfile.ZipFile(path, "w") as archive:
        for name, data in members.items():
            changed = changes.get(Path(name).stem, data)
            if changed is not None:
                archive.writestr(name, changed)
    return path


def publish_testcore(
    monkeypatch: pytest.MonkeyPatch,
    releases: Path,
    apk: Path,
    version: str = "0.2.0",
    signer: str = SIGNER,
    package: str = receive.PACKAGE,
) -> receive.Release:
    """Publishes ``apk`` as ``version``, with what the Android tools would say of it."""
    said = (package, receive.version_code(version), version, signer)
    monkeypatch.setattr("gtharness.receive.publishing.identity", lambda apk, tools: said)
    return receive.publish(apk, releases, COMMIT, Path("tools"))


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


@dataclass
class Client:
    port: int
    token: str
    cert_sha256: str
    host: str = "127.0.0.1"
    source: str | None = None
    """This machine's address to connect from, the receiver's peer; None leaves it to the system."""

    def connection(self) -> http.client.HTTPSConnection:
        """A connection that trusts only the pinned certificate, as the phone does."""
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
        source = None if self.source is None else (self.source, 0)
        connection = http.client.HTTPSConnection(
            self.host, self.port, context=context, timeout=60, source_address=source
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
