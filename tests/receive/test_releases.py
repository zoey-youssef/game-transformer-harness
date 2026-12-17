"""The releases folder (docs/upload.md, "App releases"): what ``gth receive publish`` refuses
and writes, and which releases a receiver uses."""

import json
import os
import shutil
from pathlib import Path

import pytest

from gtharness import _native, receive
from gtharness.cli import main
from gtharness.env import GAMES_DIR
from gtharness.receive import publishing
from receive_support import (
    COMMIT,
    SIGNER,
    make_apk,
    publish_testcore,
    sha256,
)

GAME = (GAMES_DIR / "testcore" / "game.toml").read_text(encoding="utf-8")


def names(directory: Path) -> list[str]:
    return sorted(path.name for path in directory.iterdir())


def test_version_codes_follow_the_gradle_rule():
    assert receive.version_code("0.1.0") == 1000
    assert receive.version_code("1.2.3") == 1_002_003
    for bad in ("0.0.0", "1.2", "01.2.3", "1.1000.0", "1.0.1000", "2000.0.0", "1.2.3-rc", ""):
        with pytest.raises(receive.ConfigError):
            receive.version_code(bad)


def test_publish_lays_a_release_out_whole(monkeypatch, tmp_path: Path):
    releases = tmp_path / "releases"
    apk = make_apk(tmp_path / "app.apk", GAME)
    first = publish_testcore(monkeypatch, releases, apk)
    assert names(releases) == ["2000"], "nothing of the work in progress is left"
    assert names(first.directory) == ["gth-0.2.0.apk", "release.json"]
    assert json.loads((first.directory / "release.json").read_text()) == {
        "version": 1,
        "version_name": "0.2.0",
        "version_code": 2000,
        "size": apk.stat().st_size,
        "sha256": sha256(apk),
        "commit": COMMIT,
        "signer_sha256": SIGNER,
    }
    assert {
        game: config.to_toml() for game, config in first.games(skip_unreadable=False).items()
    } == {"testcore": _native.GameConfig.parse(GAME, "game.toml").to_toml()}

    found = receive.Releases(releases)
    assert found.usable() == [first]
    second = publish_testcore(monkeypatch, releases, apk, "0.10.0")
    assert found.usable() == [second, first], "seen without a restart, newest first by code"


def test_publish_refuses_and_changes_nothing(monkeypatch, tmp_path: Path):
    releases = tmp_path / "releases"
    good = make_apk(tmp_path / "good.apk", GAME)
    publish_testcore(monkeypatch, releases, good)

    def refuse(match: str, apk: Path = good, version: str = "0.3.0", **options) -> None:
        with pytest.raises(receive.ConfigError, match=match):
            publish_testcore(monkeypatch, releases, apk, version, **options)
        assert names(releases) == ["2000"]

    refuse("isn't above", version="0.2.0")
    refuse("isn't above", version="0.1.9")
    refuse("another key", signer="cd" * 32)
    refuse("not a version of", package="com.example.other")
    bad = tmp_path / "bad.apk"
    bad.write_bytes(b"not a zip")
    refuse("isn't an APK", bad)
    refuse("testcore/game.toml", make_apk(bad, "not a game"))
    refuse("no cores.lock", make_apk(bad, GAME, cores=None))
    refuse("wasn't built from", make_apk(bad, GAME, libgth_android=b"another"))
    refuse("cores aren't the ones", make_apk(bad, GAME, libgth_testcore_libretro=b"x"))
    refuse("cores aren't the ones", make_apk(bad, GAME, libgth_testcore_libretro=None))


def test_a_release_that_doesnt_check_out_isnt_used(
    monkeypatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    """A folder half copied to another machine, or a damaged file: left out, with the reason
    once, and used again when the files are right."""
    releases = tmp_path / "releases"
    release = publish_testcore(monkeypatch, releases, make_apk(tmp_path / "app.apk", GAME))
    found = receive.Releases(releases)
    assert found.usable() == [release]
    kept = release.apk.read_bytes()
    for damage in (kept[:-1], kept[:-1] + b"?", None):
        if damage is None:
            release.apk.unlink()
        else:
            release.apk.write_bytes(damage)
            os.utime(release.apk, ns=(1, len(damage)))
        assert found.usable() == []
        assert "release 0.2.0 not used" in capsys.readouterr().err
        assert found.usable() == [] and capsys.readouterr().err == ""
        release.apk.write_bytes(kept)
        assert found.usable() == [release]

    described = release.directory / "release.json"
    kept = described.read_bytes()
    for damage in (b"{", b"[]", kept.replace(b"0.2.0", b"../../x"), kept.replace(b"2000", b"9")):
        described.write_bytes(damage)
        assert found.usable() == []
    described.write_bytes(kept)
    shutil.copytree(release.directory, releases / ".publishing-x")
    shutil.copytree(release.directory, releases / "3000")
    assert found.usable() == [release], "only <versionCode>/ of that very version"
    with pytest.raises(receive.ConfigError, match="doesn't exist"):
        receive.Releases(tmp_path / "missing")


def test_the_android_tools_output_is_read(monkeypatch, tmp_path: Path):
    said = {
        "aapt2": "package: name='io.github.zoeyyoussef.gth' versionCode='2000'"
        " versionName='0.2.0' platformBuildVersionName='16'\nsdkVersion:'26'\n",
        "apksigner": "Signer #1 certificate DN: CN=gth debug\n"
        f"Signer #1 certificate SHA-256 digest: {SIGNER}\n"
        "Signer #1 certificate SHA-1 digest: 00\n",
    }
    monkeypatch.setattr(publishing, "_output", lambda command: said[Path(command[0]).name])
    identity = publishing.identity(tmp_path / "app.apk", tmp_path)
    assert identity == (receive.PACKAGE, 2000, "0.2.0", SIGNER)
    said["apksigner"] += f"Signer #2 certificate SHA-256 digest: {'cd' * 32}\n"
    with pytest.raises(receive.ConfigError, match="one signer"):
        publishing.identity(tmp_path / "app.apk", tmp_path)


def test_the_command_finds_the_newest_build_tools(tmp_path: Path, monkeypatch, capsys):
    for version in ("9.0.0", "36.0.0", "35.0.1"):
        (tmp_path / "build-tools" / version).mkdir(parents=True)
    monkeypatch.setenv("ANDROID_HOME", str(tmp_path))
    assert publishing.build_tools(None).name == "36.0.0"
    monkeypatch.delenv("ANDROID_HOME")
    command = ["receive", "publish", "x.apk", "--releases-dir", str(tmp_path / "r")]
    assert main([*command, "--commit", COMMIT]) == 2
    assert "no Android build tools" in capsys.readouterr().err
    assert not (tmp_path / "r").exists()
