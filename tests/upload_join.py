"""The Mac's side of the upload join test (docs/upload.md, "Testing the join"): the real
receiver for the app's real upload client, which `UploadJoinTest.kt` runs on the JVM.
`scripts/upload-join.sh` starts this script, waits for its ready file, runs the Kotlin test
and stops it with SIGTERM, which ends the server as Ctrl-C ends ``gth receive serve``. Not a
pytest test (pytest collects only ``test_*.py``).

It records one fresh recording of the test core (no ROM: the test core's content is test
data written here), pins that test core build in a cores lock of its own (the checkout's
cores.lock pins no test core), pairs with ``receive.pair`` as ``gth receive pair`` does, and
serves with ``receive.serve``, the function ``gth receive serve`` runs, on loopback. Only the
lock and the content's location differ from ``gth receive serve``.

Argument: a work directory, empty or missing. It writes there:

- ``pairing.json``, what ``gth receive pair --adb`` would write into the app;
- ``ready.json``, written last: ``{"recording": <the recording's directory>, "inbox": <the
  receiver's inbox>, "apk": <the release it offers>, "games": <the content, parent and BIOS files
  of the test core's game, by where the app must put them>}``. The server starts listening just
  after; the client retries until it does.
"""

import hashlib
import json
import os
import shutil
import socket
import sys
import zipfile
from pathlib import Path

import numpy as np

from gtharness import _native, cores, receive
from gtharness.env import GAMES_DIR, RetroEnv
from gtharness.record import Record
from gtharness.rewards import score_delta
from testcore_files import build_testcore, write_testcore_files


def record(testcore: Path, data: Path, out: Path) -> Path:
    """One short recording of random play on the test core, a check every frame."""
    env = RetroEnv.from_game(
        "testcore",
        data,
        frameskip=3,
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
        core_path=testcore,
        record=Record(
            directory=out, recorder="scripted", player="test", license="CC0-1.0", checks_every=1
        ),
    )
    rng = np.random.default_rng(7)
    try:
        env.reset()
        for _ in range(60):
            env.step(int(rng.integers(env.config.n_actions)))
    finally:
        env.close()
    [recording] = env.recordings
    return recording


def lock_pinning(name: str, library: Path) -> _native.CoresLock:
    """A cores lock pinning ``library`` as the core ``name`` for this machine's target."""
    sha256 = hashlib.sha256(library.read_bytes()).hexdigest()
    text = (
        'build = "test/glibc-0"\n'
        'android_build = "ndk-0/api-0"\n\n'
        f"[cores.{name}]\n"
        'repo = "https://example.invalid/core"\n'
        'commit = "0123456789abcdef0123456789abcdef01234567"\n'
        f'library_version = "{_native.probe_core(library, library.parent)["library_version"]}"\n\n'
        f'[cores.{name}.artifacts]\n"{cores.TARGET}" = "{sha256}"\n'
    )
    return _native.CoresLock.parse(text, "upload join lock")


def release(releases: Path) -> Path:
    """A release of version 0.2.1 whose "APK" holds the test core's game, as ``gth receive
    publish`` would leave it: that needs a real app and the Android tools."""
    directory = releases / str(receive.version_code("0.2.1"))
    directory.mkdir(parents=True)
    apk = directory / "gth-0.2.1.apk"
    with zipfile.ZipFile(apk, "w") as archive:
        archive.write(GAMES_DIR / "testcore" / "game.toml", "assets/games/testcore/game.toml")
        archive.writestr("filler", np.random.default_rng(3).bytes(1_000_000))
    made = receive.Release(
        directory=directory,
        version_name="0.2.1",
        version_code=int(directory.name),
        size=apk.stat().st_size,
        sha256=hashlib.sha256(apk.read_bytes()).hexdigest(),
        commit="0" * 40,
        signer_sha256="0" * 64,
    )
    (directory / "release.json").write_text(made.to_json(), encoding="utf-8")
    return apk


def free_port() -> int:
    """A loopback port nothing listens on now (the pairing names the port before serving)."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def main() -> int:
    stop = receive.Stop.install()
    work = Path(sys.argv[1]).resolve()
    work.mkdir(parents=True, exist_ok=True)
    testcore = build_testcore()
    data, roms = write_testcore_files(work)
    os.environ["GTH_ROM_DIR"] = str(roms)  # for the recorder; the receiver gets rom_dir
    core = data / "cores" / _native.library_file("gth_testcore", cores.TARGET)
    core.parent.mkdir(parents=True)
    shutil.copyfile(testcore, core)
    recording = record(testcore, data, work / "recorded")

    config = work / "config"
    port = free_port()
    pairing = receive.pair(config, port, adb=False, host="127.0.0.1")
    (work / "pairing.json").write_text(pairing.to_json(), encoding="utf-8")
    inbox = work / "inbox"
    checker = receive.Checker(data, roms, GAMES_DIR, lock_pinning("gth_testcore", core), None)
    receiver = receive.Receiver(inbox, checker)
    apk = release(work / "releases")
    releases = receive.Releases(work / "releases")
    system = data / "system"
    offers = receive.Offers(releases, receive.GameFiles(releases, GAMES_DIR, roms, system))
    games = {
        "roms/received/testcore/testcore.gthc": roms / "sub" / "renamed.gthc",
        "roms/received/testcore/gth_testcore_parent.zip": roms / "sub" / "gth_testcore_parent.zip",
        "system/gth_testcore_bios.bin": system / "gth_testcore_bios.bin",
        "system/gth/gth_testcore_bios.zip": system / "gth" / "gth_testcore_bios.zip",
    }
    ready = json.dumps(
        {
            "recording": str(recording),
            "inbox": str(inbox),
            "apk": str(apk),
            "games": {name: str(path) for name, path in games.items()},
        }
    )
    (work / "ready.json.tmp").write_text(ready, encoding="utf-8")
    (work / "ready.json.tmp").replace(work / "ready.json")
    return receive.serve(receiver, config, "127.0.0.1", port, stop, offers)


if __name__ == "__main__":
    sys.exit(main())
