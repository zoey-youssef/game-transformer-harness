"""The ``gth receive`` tests' fixtures: ``setup``, two test-core recordings and what
replaying them needs, and ``server``, the receiver over loopback TLS."""

import hashlib
import shutil
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest

from gtharness import _native, cores, receive
from gtharness.env import GAMES_DIR
from receive_support import Client, Setup, pinned_lock, record_testcore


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
