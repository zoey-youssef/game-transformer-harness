"""``gth cores`` (docs/cores.md) with the test core standing in for a pinned core: a lock
fabricated around its build, a release laid out from it, and fetches from that directory."""

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import Any

import pytest

from gtharness import _native, cores
from gtharness.cli import main
from gtharness.env import GAMES_DIR
from gtharness.errors import ConfigError

NAME = "gth_testcore"
COMMIT = "0123456789abcdef0123456789abcdef01234567"


def lock_text(version: str, artifacts: dict[str, str] | None = None) -> str:
    lines = [
        'build = "test/glibc-0"',
        'android_build = "ndk-0/api-0"',
        "",
        f"[cores.{NAME}]",
        'repo = "https://example.invalid/gth-testcore"',
        f'commit = "{COMMIT}"',
        f'library_version = "{version}"',
        "",
        f"[cores.{NAME}.artifacts]",
        *(f'"{target}" = "{sha}"' for target, sha in (artifacts or {}).items()),
    ]
    return "\n".join(lines) + "\n"


@pytest.fixture
def version(testcore_path: Path) -> str:
    return _native.probe_core(testcore_path, testcore_path.parent)["library_version"]


@pytest.fixture
def builds(tmp_path: Path, testcore_path: Path) -> Path:
    """The cores workflow's builds directory with the test core built for this platform."""
    target_dir = tmp_path / "builds" / cores.TARGET
    target_dir.mkdir(parents=True)
    shutil.copyfile(testcore_path, target_dir / _native.library_file(NAME, cores.TARGET))
    return tmp_path / "builds"


@pytest.fixture
def released(tmp_path: Path, builds: Path, version: str) -> tuple[Path, Path]:
    """A release laid out with ``gth cores release``, and the lock with its hashes."""
    unpinned = tmp_path / "unpinned.lock"
    unpinned.write_text(lock_text(version), encoding="utf-8")
    out = tmp_path / "release"
    args = ["cores", "--lock", str(unpinned), "release", str(builds), "--out", str(out)]
    assert main([*args, "--target", cores.TARGET]) == 0
    return out, out / "cores.lock"


def run(capsys: pytest.CaptureFixture[str], lock: Path, *args: str) -> tuple[int, str]:
    code = main(["cores", "--lock", str(lock), *args])
    captured = capsys.readouterr()
    return code, captured.out + captured.err


def test_the_checkout_lock_pins_every_game_core():
    lock = _native.CoresLock.load(cores.LOCK)
    game_cores = {_native.GameConfig.load(path).core for path in GAMES_DIR.glob("*/game.toml")}
    assert game_cores - {NAME} <= set(lock.names)
    assert "fbneo" in lock.names
    plan = cores.plan(lock)
    assert plan["tag"] == lock.release_tag
    assert plan["android_tags"] == {
        name: lock.release_tag_for(cores.ANDROID_TARGET, name) for name in lock.names
    }
    assert plan["android_build"] == lock.android_build
    for name, tag in plan["android_tags"].items():
        assert re.fullmatch(f"cores-android-[0-9a-f]{{16}}-{name}", tag), tag
    assert [core["name"] for core in plan["cores"]] == lock.names


def test_release_lays_out_assets_sums_and_lock(released: tuple[Path, Path], builds: Path):
    out, lock_path = released
    asset = _native.asset_name(NAME, cores.TARGET)
    assert sorted(path.name for path in out.iterdir()) == sorted(
        [asset, "SHA256SUMS", "cores.lock"]
    )
    sha = _native.CoresLock.load(lock_path).artifacts(NAME)[cores.TARGET]
    assert (out / "SHA256SUMS").read_text(encoding="utf-8") == f"{sha}  {asset}\n"
    assert (out / asset).read_bytes() == (
        builds / cores.TARGET / _native.library_file(NAME, cores.TARGET)
    ).read_bytes()
    assert lock_path.read_text(encoding="utf-8").startswith("# Pinned libretro core builds.")


def test_fetch_from_a_directory_checks_hash_and_version(
    released: tuple[Path, Path], tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    out, lock_path = released
    data = tmp_path / "data"
    code, text = run(capsys, lock_path, "fetch", str(data), "--from", str(out))
    assert code == 0, text
    assert f"{NAME}: fetched" in text
    assert "loads and reports" in text
    path = data / "cores" / _native.library_file(NAME, cores.TARGET)
    assert path.is_file()
    assert [p.name for p in (data / "cores").iterdir()] == [path.name]

    code, text = run(capsys, lock_path, "fetch", str(data), "--from", str(tmp_path / "nowhere"))
    assert code == 0, text
    assert "has the pinned hash" in text, "a pinned file isn't fetched again"


def test_fetch_never_puts_a_build_with_the_wrong_hash_in_place(
    released: tuple[Path, Path], tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    out, lock_path = released
    asset = out / _native.asset_name(NAME, cores.TARGET)
    asset.write_bytes(asset.read_bytes() + b"\0")
    data = tmp_path / "data"
    code, text = run(capsys, lock_path, "fetch", str(data), "--from", str(out))
    assert code == 1, text
    assert "but cores.lock pins" in text
    assert list((data / "cores").iterdir()) == []


def test_fetch_checks_the_reported_version(
    released: tuple[Path, Path], tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    out, lock_path = released
    text = lock_path.read_text(encoding="utf-8")
    lock = _native.CoresLock.parse(text, "lock")
    version = lock.core(NAME)["library_version"]
    wrong = tmp_path / "wrong-version.lock"
    wrong.write_text(text.replace(f'"{version}"', '"9.9.9"'), encoding="utf-8")
    code, text = run(capsys, wrong, "fetch", str(tmp_path / "data"), "--from", str(out))
    assert code == 1, text
    assert f"reports library_version {version!r}".replace("'", '"') in text


def test_fetch_needs_the_hashes_of_this_platform(
    tmp_path: Path, version: str, capsys: pytest.CaptureFixture[str]
):
    unpinned = tmp_path / "unpinned.lock"
    unpinned.write_text(lock_text(version), encoding="utf-8")
    code, text = run(capsys, unpinned, "fetch", str(tmp_path / "data"))
    assert code == 2
    assert f"no {cores.TARGET} build of {NAME}" in text
    with pytest.raises(ConfigError):
        cores.fetch(_native.CoresLock.load(unpinned), tmp_path, None, print)


def test_check_loads_each_build(
    builds: Path, tmp_path: Path, version: str, capsys: pytest.CaptureFixture[str]
):
    unpinned = tmp_path / "unpinned.lock"
    unpinned.write_text(lock_text(version), encoding="utf-8")
    code, text = run(capsys, unpinned, "check", str(builds / cores.TARGET))
    assert code == 0, text
    assert f"no {cores.TARGET} hash pinned" in text
    code, text = run(capsys, unpinned, "check", str(tmp_path))
    assert code == 1, text
    assert f"{NAME}: FAILED" in text


def test_plan_prints_json(tmp_path: Path, version: str, capsys: pytest.CaptureFixture[str]):
    lock = tmp_path / "cores.lock"
    lock.write_text(lock_text(version), encoding="utf-8")
    code, text = run(capsys, lock, "plan")
    assert code == 0
    plan = json.loads(text)
    assert plan["cores"] == [
        {
            "name": NAME,
            "repo": "https://example.invalid/gth-testcore",
            "commit": COMMIT,
            "library_version": version,
        }
    ]
    assert plan["tag"].startswith("cores-")
    assert re.fullmatch(f"cores-android-[0-9a-f]{{16}}-{NAME}", plan["android_tags"][NAME])
    assert plan["build"] == "test/glibc-0"
    assert plan["android_build"] == "ndk-0/api-0"
    assert plan["android_pinned"] == []


def test_a_broken_lock_is_a_config_error(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    lock = tmp_path / "cores.lock"
    lock.write_text("[cores.x]\nrepo = 1\n", encoding="utf-8")
    code, text = run(capsys, lock, "plan")
    assert code == 2
    assert "gth cores plan:" in text


def test_fetch_from_a_url(
    released: tuple[Path, Path], tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    out, lock_path = released
    code, text = run(capsys, lock_path, "fetch", str(tmp_path / "data"), "--from", out.as_uri())
    assert code == 0, text
    assert f"{NAME}: fetched" in text


def test_pinned_lock_needs_the_pinned_build(
    released: tuple[Path, Path], builds: Path, tmp_path: Path, testcore_path: Path
):
    _, lock_path = released
    lock = cores.pinned_lock(lock_path, NAME, testcore_path)
    assert lock is not None
    assert lock.core(NAME)["commit"] == COMMIT
    assert cores.pinned_lock(lock_path, "fbneo", testcore_path) is None
    assert cores.pinned_lock(tmp_path / "missing.lock", NAME, testcore_path) is None
    other = tmp_path / "other"
    other.write_bytes(testcore_path.read_bytes() + b"\0")
    assert cores.pinned_lock(lock_path, NAME, other) is None


def test_recordings_keep_the_lock_entry_of_a_pinned_build(
    released: tuple[Path, Path],
    testcore_path: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    from gtharness.env import RetroEnv
    from gtharness.record import Record
    from gtharness.rewards import score_delta

    _, lock_path = released
    game = _native.GameConfig.load(GAMES_DIR / "testcore" / "game.toml")
    options = {
        "core_path": testcore_path,
        "content_path": None,
        "system_dir": tmp_path,
        "frameskip": 1,
        "obs_size": (60, 80),
        "action_format": "flat",
        "reward": score_delta,
        "sticky_prob": 0.0,
        "max_episode_frames": None,
        "credits": 1,
        "noop_max": 0,
        "later_episodes": "reload",
        "maxpool": False,
        "grayscale": False,
        "reset_state": None,
        "game_id": "testcore",
    }

    def record_one(directory: Path) -> dict[str, Any]:
        record = Record(
            directory=directory,
            recorder="scripted",
            player="random",
            license="CC0-1.0",
            checks_every=60,
        )
        env = RetroEnv(game, record=record, **options)
        try:
            env.reset()
            env.step(0)
        finally:
            env.close()
        return tomllib.loads((env.recordings[0] / "meta.toml").read_text(encoding="utf-8"))

    monkeypatch.setattr(cores, "LOCK", lock_path)
    lock = record_one(tmp_path / "pinned")["core"]["lock"]
    assert (lock["commit"], lock["repo"]) == (COMMIT, "https://example.invalid/gth-testcore")
    monkeypatch.setattr(cores, "LOCK", tmp_path / "missing.lock")
    assert "lock" not in record_one(tmp_path / "unpinned")["core"]

    core = _native.Core(testcore_path, None, tmp_path, {}, 0, 60, 80, None, 0, "area", False, False)
    try:
        other = _native.CoresLock.parse(
            lock_text("1").replace(f"cores.{NAME}", "cores.other"), "other.lock"
        )
        with pytest.raises(ConfigError, match="no core gth_testcore"):
            core.start_recording(
                tmp_path / "x.gthrec", game, "testcore", other, "policy", "p", "l", 60
            )
    finally:
        core.close()


ANDROID = cores.ANDROID_TARGET
OTHER = """
[cores.other]
repo = "https://example.invalid/other"
commit = "89abcdef0123456789abcdef0123456789abcdef"
library_version = "1"

[cores.other.artifacts]
"""
"""A second core for a lock, with no builds."""


@pytest.fixture
def android_builds(tmp_path: Path, testcore_path: Path) -> Path:
    """A builds directory with the test core's bytes standing in for its android build
    (nothing loads them)."""
    target_dir = tmp_path / "android-builds" / ANDROID
    target_dir.mkdir(parents=True)
    shutil.copyfile(testcore_path, target_dir / _native.library_file(NAME, ANDROID))
    return target_dir.parent


@pytest.fixture
def android_released(
    released: tuple[Path, Path], tmp_path: Path, android_builds: Path
) -> tuple[Path, Path, Path]:
    """The test core's android release laid out over the desktop release's lock: its
    directory, its lock and the desktop lock it started from."""
    _, desktop_lock = released
    out = tmp_path / "android-release"
    args = ["cores", "--lock", str(desktop_lock), "release", str(android_builds)]
    assert main([*args, "--out", str(out), "--target", ANDROID, "--core", NAME]) == 0
    return out, out / "cores.lock", desktop_lock


def test_an_android_release_adds_only_its_core_s_android_hash(
    android_released: tuple[Path, Path, Path],
    android_builds: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
):
    out, lock_path, desktop_lock = android_released
    asset = _native.asset_name(NAME, ANDROID)
    assert asset == f"{NAME}_libretro.{ANDROID}.so"
    assert sorted(path.name for path in out.iterdir()) == sorted(
        [asset, "SHA256SUMS", "cores.lock"]
    )
    desktop = tomllib.loads(desktop_lock.read_text(encoding="utf-8"))
    android = tomllib.loads(lock_path.read_text(encoding="utf-8"))
    sha = android["cores"][NAME]["artifacts"].pop(ANDROID)
    assert cores.plan(_native.CoresLock.load(lock_path))["android_pinned"] == [NAME]
    assert android == desktop, "the lock gains the android hash and changes nothing else"
    assert (out / "SHA256SUMS").read_text(encoding="utf-8") == f"{sha}  {asset}\n"

    # With another core in the lock, which has no android build: it is left as it was.
    two = tmp_path / "two.lock"
    two.write_text(desktop_lock.read_text(encoding="utf-8") + OTHER, encoding="utf-8")
    again = tmp_path / "again"
    code, text = run(
        capsys,
        two,
        *("release", str(android_builds), "--out", str(again)),
        *("--target", ANDROID, "--core", NAME),
    )
    assert code == 0, text
    # The other core moves the desktop tag, but not this core's android one.
    one, both = _native.CoresLock.load(desktop_lock), _native.CoresLock.load(two)
    assert one.release_tag != both.release_tag
    tag = one.release_tag_for(ANDROID, NAME)
    assert both.release_tag_for(ANDROID, NAME) == tag
    assert text == f"{tag}: {again}\n"
    before = tomllib.loads(two.read_text(encoding="utf-8"))
    after = tomllib.loads((again / "cores.lock").read_text(encoding="utf-8"))
    assert after["cores"][NAME]["artifacts"].pop(ANDROID) == sha
    assert after == before


@pytest.mark.parametrize(
    ("targets", "names", "error"),
    [
        ([cores.TARGET, ANDROID], [NAME], "belong to 2 releases"),
        ([ANDROID], [], "belong to 2 releases"),  # an android release per core
        ([cores.TARGET], [NAME], "holds every core"),
        ([ANDROID], ["nope"], "no core nope"),
        ([ANDROID], [NAME, NAME], "named twice"),
    ],
)
def test_a_release_is_one_tag(
    builds: Path,
    tmp_path: Path,
    version: str,
    capsys: pytest.CaptureFixture[str],
    targets: list[str],
    names: list[str],
    error: str,
):
    lock = tmp_path / "two.lock"
    lock.write_text(lock_text(version) + OTHER, encoding="utf-8")
    args = ["release", str(builds), "--out", str(tmp_path / "out")]
    args += [arg for target in targets for arg in ("--target", target)]
    args += [arg for name in names for arg in ("--core", name)]
    code, text = run(capsys, lock, *args)
    assert code == 2, text
    assert error in text
    assert not (tmp_path / "out").exists()


def test_fetch_lays_out_the_android_builds_without_loading_them(
    android_released: tuple[Path, Path, Path],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
):
    out, lock_path, _ = android_released
    data = tmp_path / "data"
    code, text = run(capsys, lock_path, "fetch", str(data), "--from", str(out), "--target", ANDROID)
    assert code == 0, text
    assert f"{NAME}: fetched" in text
    assert "loads and reports" not in text
    android_dir = data / "cores" / ANDROID
    assert [p.name for p in android_dir.iterdir()] == [f"{NAME}_libretro.so"]
    assert [p.name for p in (data / "cores").iterdir()] == [ANDROID], "no desktop build"

    asset = out / _native.asset_name(NAME, ANDROID)
    asset.write_bytes(asset.read_bytes() + b"\0")
    (android_dir / f"{NAME}_libretro.so").unlink()
    code, text = run(capsys, lock_path, "fetch", str(data), "--from", str(out), "--target", ANDROID)
    assert code == 1, text
    assert "but cores.lock pins" in text
    assert list(android_dir.iterdir()) == []


def test_fetch_of_android_builds_skips_cores_not_yet_pinned_for_android(
    android_released: tuple[Path, Path, Path],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
):
    out, lock_path, _ = android_released
    two = tmp_path / "two.lock"
    two.write_text(lock_path.read_text(encoding="utf-8") + OTHER, encoding="utf-8")
    data = tmp_path / "data"
    code, text = run(capsys, two, "fetch", str(data), "--from", str(out), "--target", ANDROID)
    assert code == 0, text
    assert f"other: skipped: cores.lock pins no {ANDROID} build of it" in text
    assert [p.name for p in (data / "cores" / ANDROID).iterdir()] == [f"{NAME}_libretro.so"]
    # This platform's fetch still needs every core.
    code, text = run(capsys, two, "fetch", str(data), "--from", str(out))
    assert code == 2, text
    assert f"no {cores.TARGET} build of other" in text


def test_fetch_for_games_refuses_a_core_that_a_game_needs(
    android_released: tuple[Path, Path, Path],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
):
    """What an app is built from: without the core of one of its games, nothing is fetched."""
    out, lock_path, _ = android_released
    two = tmp_path / "two.lock"
    two.write_text(lock_path.read_text(encoding="utf-8") + OTHER, encoding="utf-8")
    games = tmp_path / "games"
    config = (GAMES_DIR / "testcore" / "game.toml").read_text(encoding="utf-8")
    assert config.count(f'core = "{NAME}"') == 1
    data = tmp_path / "data"
    args = ["fetch", str(data), "--from", str(out), "--target", ANDROID, "--for-games", str(games)]

    def add(game: str, core: str) -> None:
        (games / game).mkdir(parents=True)
        text = config.replace(f'core = "{NAME}"', f'core = "{core}"')
        (games / game / "game.toml").write_text(text, encoding="utf-8")

    code, text = run(capsys, two, *args)
    assert code == 2 and "has no game" in text, text

    # No game runs on the core without a build, so it is skipped as before.
    add("a", NAME)
    code, text = run(capsys, two, *args)
    assert code == 0, text
    assert "other: skipped" in text

    shutil.rmtree(data)
    for game in ("b", "c", "d", "e"):
        add(game, "other")
    code, text = run(capsys, two, *args)
    assert code == 2, text
    assert f"cores.lock pins no {ANDROID} build of other (for b, c, d and 1 more)" in text
    assert NAME not in text
    assert not data.exists(), "nothing is fetched"


@pytest.mark.skipif(sys.platform == "win32", reason="a bash script for the Mac")
def test_no_app_is_built_without_a_core_that_its_games_need(
    android_released: tuple[Path, Path, Path], tmp_path: Path
):
    """scripts/publish-app.sh on a lock whose second core has no phone build, as a bump of its pin
    leaves it. Git and Gradle are stand-ins, and so is uv, which runs this Python's `gth`."""
    _, lock_path, _ = android_released
    root = tmp_path / "checkout"
    script = root / "scripts" / "publish-app.sh"
    script.parent.mkdir(parents=True)
    shutil.copyfile(cores.LOCK.parent / "scripts" / "publish-app.sh", script)
    lock = root / "cores.lock"
    lock.write_text(lock_path.read_text(encoding="utf-8") + OTHER, encoding="utf-8")
    config = (GAMES_DIR / "testcore" / "game.toml").read_text(encoding="utf-8")
    (root / "games" / "b").mkdir(parents=True)
    (root / "games" / "b" / "game.toml").write_text(
        config.replace(f'core = "{NAME}"', 'core = "other"'), encoding="utf-8"
    )
    # uv run --locked gth cores ... -> gth cores --lock <the lock above> ...
    gth = f'{shlex.quote(sys.executable)} -m gtharness.cli "$1" --lock {shlex.quote(str(lock))}'
    stubs = {
        tmp_path / "bin" / "git": "exit 0",
        tmp_path / "bin" / "uv": f'shift 3\nexec {gth} "${{@:2}}"',
        root / "android" / "gradlew": f"touch {shlex.quote(str(tmp_path / 'built'))}",
    }
    for path, body in stubs.items():
        path.parent.mkdir(exist_ok=True)
        path.write_text(f"#!/usr/bin/env bash\n{body}\n", encoding="utf-8")
        path.chmod(0o755)
    ran = subprocess.run(
        ["bash", str(script), "9.9.9", str(tmp_path / "releases")],
        env={**os.environ, "PATH": f"{tmp_path / 'bin'}{os.pathsep}{os.environ['PATH']}"},
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert ran.returncode == 2, ran.stdout + ran.stderr
    assert f"cores.lock pins no {ANDROID} build of other (for b)" in ran.stderr
    assert not (tmp_path / "built").exists()


def test_fetch_of_the_android_builds_defaults_to_each_core_s_release(
    android_released: tuple[Path, Path, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    _, lock_path, _ = android_released
    lock = _native.CoresLock.load(lock_path)
    sources = []

    def fake_copy(source: str, asset: str, dest: Path) -> None:
        sources.append(source)
        raise OSError("offline")

    monkeypatch.setattr(cores, "_copy", fake_copy)
    assert cores.fetch(lock, tmp_path, None, lambda _: None, ANDROID) == [NAME]
    assert sources == [f"{cores.RELEASES}/{lock.release_tag_for(ANDROID, NAME)}"]
    assert sources[0].removeprefix(f"{cores.RELEASES}/").startswith("cores-android-")
    assert cores.fetch(lock, tmp_path, None, lambda _: None) == [NAME]
    assert sources[1] == f"{cores.RELEASES}/{lock.release_tag}"


def test_desktop_fetch_ignores_the_android_hashes(
    released: tuple[Path, Path], tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    out, lock_path = released
    text = lock_path.read_text(encoding="utf-8")
    with_android = tmp_path / "with-android.lock"
    with_android.write_text(text + f'"{ANDROID}" = "{"0" * 64}"\n', encoding="utf-8")
    assert ANDROID in _native.CoresLock.load(with_android).artifacts(NAME)
    data = tmp_path / "data"
    code, text = run(capsys, with_android, "fetch", str(data), "--from", str(out))
    assert code == 0, text
    assert [p.name for p in (data / "cores").iterdir()] == [
        _native.library_file(NAME, cores.TARGET)
    ]


def test_fetch_needs_an_android_hash_for_the_android_target(
    released: tuple[Path, Path], tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    _, lock_path = released
    code, text = run(capsys, lock_path, "fetch", str(tmp_path / "data"), "--target", ANDROID)
    assert code == 2, text
    assert f"no {ANDROID} build of {NAME}" in text
