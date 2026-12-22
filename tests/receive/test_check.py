"""``gth receive check``: a folder of recordings replayed without a receiver."""

from pathlib import Path
from types import SimpleNamespace

import pytest

from gtharness.cli import main
from gtharness.receive import FILE_NAMES
from gtharness.receive.checking import check_all
from receive_support import Setup, copy_recording, rewrite_meta, sha256
from upload_join import lock_text


@pytest.fixture(autouse=True)
def offline(monkeypatch: pytest.MonkeyPatch) -> None:
    """Without what the repo has published, which is asked over the network."""
    monkeypatch.setattr("gtharness.receive.cli.Published", lambda: None)


def run(setup: Setup, folder: Path, tmp_path: Path) -> int:
    [core] = (setup.data / "cores").iterdir()
    lock = tmp_path / "cores.lock"
    lock.write_text(lock_text("gth_testcore", core), encoding="utf-8")
    options = ["--data-dir", setup.data, "--games-dir", setup.games, "--lock", lock]
    return main(["receive", "check", str(folder), *map(str, options)])


@pytest.fixture
def folder(setup: Setup, tmp_path: Path) -> Path:
    """Two recordings at different depths, as an inbox files them."""
    first, second = (recorded.path for recorded in setup.recordings)
    copy_recording(first, tmp_path / "copy" / "verified" / "testcore" / first.name)
    copy_recording(second, tmp_path / "copy" / second.name)
    return tmp_path / "copy"


def files(folder: Path) -> dict[Path, str]:
    return {path: sha256(path) for path in folder.rglob("*") if path.is_file()}


def test_every_recording_in_a_folder_is_replayed(setup, folder, tmp_path, capsys):
    before = files(folder)
    assert len(before) == 2 * len(FILE_NAMES)
    assert run(setup, folder, tmp_path) == 0
    lines = capsys.readouterr().out.splitlines()
    first, second = (recorded.path.name for recorded in setup.recordings)
    deeper = Path("verified", "testcore", first)
    assert set(lines[:-1]) == {f"{second}: verified", f"{deeper}: verified"}
    assert lines[-1] == "2 recordings: 2 verified"
    assert files(folder) == before


def test_one_that_is_not_verified_fails_it_and_says_why(setup, folder, tmp_path, capsys):
    broken = folder / setup.recordings[1].path.name
    rewrite_meta(broken, lambda text: text.replace('game_id = "testcore"', 'game_id = "gone"'))
    assert run(setup, folder, tmp_path) == 1
    out = capsys.readouterr().out
    assert f"{broken.name}: unverifiable: no game 'gone' here or published" in out
    assert out.endswith("2 recordings: 1 unverifiable, 1 verified\n")


def test_a_desync_says_where(tmp_path):
    (tmp_path / "a.gthrec").mkdir()
    outcome = {"status": "desynced", "frame": 31, "detail": "frame hash differs"}
    checker = SimpleNamespace(check=lambda _: SimpleNamespace(outcome=outcome))
    lines: list[str] = []
    assert not check_all(checker, tmp_path, lines.append)
    assert lines == [
        "a.gthrec: desynced at frame 31: frame hash differs",
        "1 recordings: 1 desynced",
    ]


def test_a_folder_without_recordings_is_an_error(setup, tmp_path, capsys):
    (tmp_path / "empty").mkdir()
    assert run(setup, tmp_path / "empty", tmp_path) == 2
    assert "no recordings" in capsys.readouterr().err
