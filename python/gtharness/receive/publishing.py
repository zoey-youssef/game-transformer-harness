"""``gth receive publish``: checks an app build and puts it in the releases folder
(docs/upload.md, "App releases"). It runs where the app is built, since reading an APK's
manifest and signature needs the Android SDK; the receiver doesn't."""

from __future__ import annotations

import hashlib
import os
import re
import secrets
import shutil
import subprocess
import zipfile
from pathlib import Path

from gtharness import _native, cores
from gtharness._hashing import file_hexdigest
from gtharness.errors import ConfigError
from gtharness.receive._durable import _sync_dirs
from gtharness.receive.protocol import PACKAGE
from gtharness.receive.releases import Release, listed, version_code

_LIBS = "lib/arm64-v8a/"
_CORE = re.compile(re.escape(_LIBS) + r"lib([A-Za-z0-9_]+)_libretro\.so")
_BADGING = re.compile(r"package: name='([^']*)' versionCode='([0-9]+)' versionName='([^']*)'")
_SIGNER = re.compile(r"^Signer #[0-9]+ certificate SHA-256 digest: ([0-9a-f]{64})$", re.MULTILINE)


def build_tools(given: Path | None) -> Path:
    """The Android build tools' directory: ``given``, else the newest under
    ``ANDROID_HOME``."""
    if given is not None:
        return given
    home = os.environ.get("ANDROID_HOME")
    found = sorted(
        Path(home, "build-tools").glob("[0-9]*") if home else (),
        key=lambda path: [int(part) for part in re.findall(r"[0-9]+", path.name)],
    )
    if not found:
        raise ConfigError("no Android build tools: pass --build-tools, or set ANDROID_HOME")
    return found[-1]


def _output(command: list[str]) -> str:
    try:
        done = subprocess.run(command, capture_output=True, check=True, timeout=120)
    except subprocess.CalledProcessError as error:
        said = error.stderr.decode(errors="replace").strip()
        raise ConfigError(f"{Path(command[0]).name} refused the APK: {said}") from None
    except (OSError, subprocess.SubprocessError) as error:
        raise ConfigError(f"{command[0]} didn't run: {error}") from None
    return done.stdout.decode(errors="replace")


def identity(apk: Path, tools: Path) -> tuple[str, int, str, str]:
    """The APK's package, versionCode and versionName, and the SHA-256 of the one certificate
    it is signed with, after ``apksigner`` has verified the signature."""
    badging = _BADGING.search(_output([str(tools / "aapt2"), "dump", "badging", str(apk)]))
    signers = set(
        _SIGNER.findall(_output([str(tools / "apksigner"), "verify", "--print-certs", str(apk)]))
    )
    if badging is None or len(signers) != 1:
        raise ConfigError(f"{apk}: expected a package line and one signer, found {len(signers)}")
    return badging[1], int(badging[2]), badging[3], signers.pop()


def publish(apk: Path, releases_dir: Path, commit: str, tools: Path) -> Release:
    """Puts ``apk``, built from ``commit``, into ``releases_dir``. It appears there whole, by one
    rename.

    Raises ConfigError, changing nothing, unless it is our app, with a version above every
    release there and the newest one's signer, its games load, it holds exactly the cores its
    own ``cores.lock`` pins for the phone, and it carries ``commit``."""
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise ConfigError(f"--commit {commit!r} isn't a full commit hash")
    package, code, name, signer = identity(apk, tools)
    if package != PACKAGE or code != version_code(name):
        raise ConfigError(f"{apk} is {package} {name} ({code}), not a version of {PACKAGE}")
    releases_dir.mkdir(parents=True, exist_ok=True)
    taken = [int(p.name) for p in releases_dir.iterdir() if p.name.isascii() and p.name.isdigit()]
    if taken and code <= max(taken):
        raise ConfigError(f"version {name} ({code}) isn't above the published {max(taken)}")
    before = listed(releases_dir)
    if before and before[0].signer_sha256 != signer:
        raise ConfigError(
            f"{apk} is signed with another key than release {before[0].version_name}: the phone"
            " would refuse it"
        )
    work = releases_dir / f".publishing-{secrets.token_hex(8)}"
    work.mkdir()
    try:
        release = Release(
            directory=work,
            version_name=name,
            version_code=code,
            size=apk.stat().st_size,
            sha256=file_hexdigest(apk, "sha256"),
            commit=commit,
            signer_sha256=signer,
        )
        shutil.copyfile(apk, release.apk)
        _check_contents(release)
        (work / "release.json").write_text(release.to_json(), encoding="utf-8")
        _sync(work)
        final = releases_dir / str(code)
        os.rename(work, final)
        _sync_dirs(releases_dir)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return Release.load(final)


def _check_contents(release: Release) -> None:
    """Checks the copied APK's games, cores and commit."""
    release.games(skip_unreadable=False)
    with zipfile.ZipFile(release.apk) as archive:
        names = archive.namelist()
        if "assets/cores.lock" not in names or f"{_LIBS}libgth_android.so" not in names:
            raise ConfigError("the APK has no cores.lock or no libgth_android.so")
        lock = _native.CoresLock.parse(
            archive.read("assets/cores.lock").decode("utf-8", "replace"), "the APK's cores.lock"
        )
        pinned = {
            name: lock.artifacts(name)[cores.ANDROID_TARGET]
            for name in lock.names
            if cores.ANDROID_TARGET in lock.artifacts(name)
        }
        held = {
            found[1]: hashlib.sha256(archive.read(name)).hexdigest()
            for name in names
            if (found := _CORE.fullmatch(name))
        }
        if not held or held != pinned:
            wrong = sorted(n for n in held.keys() | pinned if held.get(n) != pinned.get(n))
            raise ConfigError(f"the APK's cores aren't the ones its cores.lock pins: {wrong}")
        if release.commit.encode() not in archive.read(f"{_LIBS}libgth_android.so"):
            raise ConfigError(f"the APK wasn't built from {release.commit}")


def _sync(directory: Path) -> None:
    """Syncs the files in ``directory``, so the rename that publishes it never outlives its
    contents in a power cut."""
    for path in directory.iterdir():
        with path.open("rb+") as file:
            os.fsync(file.fileno())
    _sync_dirs(directory)
