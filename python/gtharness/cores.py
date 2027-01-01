"""``gth cores``: the pinned core builds in ``cores.lock`` (docs/cores.md).

``fetch`` downloads this platform's builds from the lock's GitHub release (or copies them from
a directory), checks each one's SHA-256 against the lock, loads it without a game and checks
the ``library_version`` it reports; for another target (the phone's) it only checks the
hashes. ``plan``, ``check`` and ``release`` are the cores workflow's steps. The hashing, naming
and loading are Rust (``_native``); this module moves files.
"""

from __future__ import annotations

import os
import shutil
import tempfile
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from gtharness import _native
from gtharness.errors import ConfigError, HarnessError

LOCK = Path(__file__).resolve().parents[2] / "cores.lock"
"""The checkout's ``cores.lock``."""

RELEASES = "https://github.com/zoey-youssef/game-transformer-harness/releases/download"
"""Where the cores workflow publishes each lock's builds, under the lock's release tag."""

MAX_BUILD_BYTES = 250_000_000
"""The most that is downloaded as one build; the largest, FBNeo's for Linux, is 94 MB."""

TARGET = _native.build_info()["target"]
"""This platform's target triple, the key of its builds in ``cores.lock``."""

ANDROID_TARGET = _native.ANDROID_TARGET
"""The phone's target, whose builds are a release per core (docs/cores.md, "The android
releases")."""

HIDES_FRAMES: dict[str, frozenset[str]] = {
    "fbneo": frozenset({"ddp3", "ddpdojblk", "gunbird", "ket", "s1945", "samuraia"}),
}
"""The cores that may be told not to draw the frames of a step nobody sees (`RetroEnv`'s
``hide_unseen_frames``), and for each the games shown to look and play the same that way. By
game, since a core's drivers differ: Battle Garegga's computes the palette while it draws, for
the next frame, so the frame after a hidden one has old colours. docs/libretro.md, "Hidden
frames", says how to check a game before adding it."""

Report = Callable[[str], None]


def plan(lock: _native.CoresLock) -> dict[str, Any]:
    """What the cores workflow builds: the desktop release's tag, each core's android release
    tag (``android_tags``) and the cores the lock pins an android build of
    (``android_pinned``), the Linux and android build environments the lock pins (``build``,
    ``android_build``) and each core's source."""
    cores = [{"name": name, **lock.core(name)} for name in lock.names]
    return {
        "tag": lock.release_tag,
        "android_tags": {name: lock.release_tag_for(ANDROID_TARGET, name) for name in lock.names},
        "android_pinned": [name for name in lock.names if ANDROID_TARGET in lock.artifacts(name)],
        "build": lock.build,
        "android_build": lock.android_build,
        "cores": cores,
    }


def games_by_core(games_dir: Path) -> dict[str, list[str]]:
    """The ids of the games in ``games_dir`` (``<id>/game.toml``), by the core each runs on."""
    games: dict[str, list[str]] = {}
    for path in sorted(games_dir.glob("*/game.toml")):
        games.setdefault(_native.GameConfig.load(path).core, []).append(path.parent.name)
    if not games:
        raise ConfigError(f"{games_dir} has no game (<id>/game.toml)")
    return games


def fetch(
    lock: _native.CoresLock,
    data_dir: Path,
    source: str | None,
    report: Report,
    target: str = TARGET,
    needed: Mapping[str, Sequence[str]] | None = None,
) -> list[str]:
    """Puts ``target``'s build of every core in a directory and checks its SHA-256 against
    the lock. For this platform the directory is ``data_dir/cores``, every core must be
    pinned, and each build is also loaded without a game to check the ``library_version`` it
    reports. Another target's builds (the phone's, for the APK) go in
    ``data_dir/cores/<target>``, where only their hashes are checked, since this machine can't
    load them; there a core the lock doesn't pin for ``target`` (one not yet released for the
    phone) is skipped, after reporting it, unless a game in ``needed`` (:func:`games_by_core`)
    runs on it: that is a ConfigError, before anything is fetched. ``source`` is a
    directory or URL holding the release assets; None is the GitHub release that holds each
    build. A file already there with the pinned hash isn't fetched again. Returns the cores
    that failed a check, after reporting why; a build that fails its hash is never put in place.
    Raises ConfigError if the lock has no build for ``target`` of a core it must have: any, for
    this platform; all, for another."""
    native = target == TARGET
    unpinned = [name for name in lock.names if target not in lock.artifacts(name)]
    if unpinned and (native or len(unpinned) == len(lock.names)):
        raise ConfigError(
            f"cores.lock has no {target} build of {', '.join(unpinned)}: the cores release for"
            " this lock may not have been written into it yet (docs/cores.md)"
        )
    if missing := [name for name in unpinned if (needed or {}).get(name)]:
        games = "; ".join(f"{name} (for {_some(needed[name])})" for name in missing)
        raise ConfigError(
            f"cores.lock pins no {target} build of {games}: those games couldn't be played."
            ' Publish and pin the build first (docs/cores.md, "The android releases")'
        )
    cores_dir = data_dir / "cores" if native else data_dir / "cores" / target
    cores_dir.mkdir(parents=True, exist_ok=True)
    failed = []
    for name in lock.names:
        if name in unpinned:
            report(f"{name}: skipped: cores.lock pins no {target} build of it")
            continue
        path = cores_dir / _native.library_file(name, target)
        try:
            if lock.pins(name, target, path):
                report(f"{name}: {path} has the pinned hash")
            else:
                fetch_build(lock, name, target, path, source)
                report(f"{name}: fetched {_native.asset_name(name, target)} into {path}")
            if native:
                version = _probe(lock, name, path, data_dir / "system")
                report(f"{name}: loads and reports {version!r}")
        except (HarnessError, OSError) as error:
            report(f"{name}: FAILED: {error}")
            failed.append(name)
    return failed


def fetch_build(
    lock: _native.CoresLock, name: str, target: str, path: Path, source: str | None
) -> None:
    """Puts ``target``'s build of core ``name`` at ``path``, whole and with the hash ``lock`` pins,
    or raises and leaves ``path`` as it was. ``source`` as for :func:`fetch`."""
    partial = path.with_name(path.name + ".part")
    origin = source or f"{RELEASES}/{lock.release_tag_for(target, name)}"
    try:
        _copy(origin, _native.asset_name(name, target), partial)
        lock.check_artifact(name, target, partial)
        os.replace(partial, path)
    finally:
        partial.unlink(missing_ok=True)


def check(lock: _native.CoresLock, cores_dir: Path, report: Report) -> list[str]:
    """Loads each core's library in ``cores_dir`` (``<name>_libretro.<ext>``) without a game
    and checks the ``library_version`` it reports, as the cores workflow does for fresh builds
    on each platform. Their hashes are reported but not required to match: a build made for a
    new pin has none in the lock until its release. Each core gets an empty system (BIOS)
    directory. Returns the cores that failed."""
    with tempfile.TemporaryDirectory(prefix="gth-cores-check-") as system_dir:
        return _check(lock, cores_dir, Path(system_dir), report)


def _check(lock: _native.CoresLock, cores_dir: Path, system_dir: Path, report: Report) -> list[str]:
    failed = []
    for name in lock.names:
        path = cores_dir / _native.library_file(name, TARGET)
        try:
            version = _probe(lock, name, path, system_dir)
        except (HarnessError, OSError) as error:
            report(f"{name}: FAILED: {error}")
            failed.append(name)
            continue
        if TARGET not in lock.artifacts(name):
            pin = f"no {TARGET} hash pinned"
        else:
            pin = "the pinned hash" if lock.pins(name, TARGET, path) else "not the pinned hash"
        report(f"{name}: loads and reports {version!r}; {pin}")
    return failed


def release(
    lock: _native.CoresLock,
    builds: Path,
    out: Path,
    targets: Sequence[str],
    names: Sequence[str] | None = None,
) -> tuple[_native.CoresLock, str]:
    """Lays out one release in ``out`` from the cores workflow's builds in
    ``builds/<target>/<library file>``: the builds of the cores in ``names`` (None: every
    core) for ``targets`` under their asset names, the lock with their hashes written in
    (``cores.lock``; other cores' and targets' hashes as they were) and ``SHA256SUMS``. Returns
    that lock and the release's tag. The builds must make up exactly one release
    (``CoresLock.release_tag_for``): the desktop one, which holds every core, or one core's
    android release; raises ConfigError otherwise."""
    names = list(lock.names if names is None else names)
    for name in names:
        lock.core(name)
    if len(set(names)) != len(names):
        raise ConfigError(f"a core is named twice: {', '.join(names)}")
    tags = {lock.release_tag_for(target, name) for target in targets for name in names}
    if len(tags) != 1:
        raise ConfigError(
            f"the builds of {', '.join(names)} for {', '.join(targets)} belong to {len(tags)}"
            " releases: lay out each release on its own, the desktop targets together and"
            f" {ANDROID_TARGET} one core at a time (docs/cores.md)"
        )
    tag = tags.pop()
    if tag == lock.release_tag and sorted(names) != sorted(lock.names):
        raise ConfigError(f"the desktop release {tag} holds every core: {', '.join(lock.names)}")
    filled = lock.with_builds(builds, list(targets), names)
    out.mkdir(parents=True, exist_ok=True)
    sums = []
    for name in names:
        for target in targets:
            asset = _native.asset_name(name, target)
            shutil.copyfile(builds / target / _native.library_file(name, target), out / asset)
            sums.append(f"{filled.artifacts(name)[target]}  {asset}\n")
    (out / "cores.lock").write_text(filled.to_toml(), encoding="utf-8")
    (out / "SHA256SUMS").write_text("".join(sums), encoding="utf-8")
    return filled, tag


def pinned_lock(lock_path: Path, name: str, core_path: Path) -> _native.CoresLock | None:
    """The lock at ``lock_path`` if it pins ``core_path`` as this platform's build of core
    ``name`` (by SHA-256), else None: what a recording keeps as its core's lock entry, which
    then says exactly which build made it. None, too, when there is no lock there."""
    if not lock_path.is_file():
        return None
    lock = _native.CoresLock.load(lock_path)
    return lock if lock.pins(name, TARGET, core_path) else None


def _some(games: Sequence[str]) -> str:
    """The first games by name, and how many more there are."""
    named = ", ".join(games[:3])
    return named if len(games) <= 3 else f"{named} and {len(games) - 3} more"


def _probe(lock: _native.CoresLock, name: str, path: Path, system_dir: Path) -> str:
    """Loads the core without a game and checks its version; returns the version."""
    version = _native.probe_core(path, system_dir)["library_version"]
    lock.check_library_version(name, version)
    return version


def _copy(source: str, asset: str, dest: Path) -> None:
    """Copies ``asset`` from ``source`` (a directory, or a URL that ``asset`` is appended
    to) to ``dest``."""
    if "://" not in source:
        shutil.copyfile(Path(source) / asset, dest)
        return
    url = f"{source.rstrip('/')}/{asset}"
    with urllib.request.urlopen(url, timeout=60) as response, dest.open("wb") as file:
        left = MAX_BUILD_BYTES
        while data := response.read(1 << 20):
            left -= len(data)
            if left < 0:
                raise ConfigError(f"{url} is over {MAX_BUILD_BYTES} bytes: not a core build")
            file.write(data)
