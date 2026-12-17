#!/usr/bin/env python3
"""Packs the TV player for Windows (docs/tv.md, "Installing").

Usage: package-tv.py EXE OUT_DIR

Writes OUT_DIR/gth-tv-<version>-windows.zip: the program, the game configs, cores.lock, the
list of core builds to download, and the licences of everything the program contains. No core
and nothing of a game is in it. Run it where cargo runs; EXE may be any build that runs here,
but the one packed must be the Windows build.
"""

import json
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CRATE = ROOT / "crates/gth-tv"
TARGET = "x86_64-pc-windows-msvc"
LICENCE_NAMES = ("license", "licence", "copying", "notice", "unlicense")


def run(*command: str) -> str:
    result = subprocess.run(command, cwd=CRATE, capture_output=True, encoding="utf-8", check=False)
    if result.returncode != 0:
        raise SystemExit(f"{' '.join(command)} failed:\n{result.stderr}")
    return result.stdout


def linked_packages(metadata: dict) -> list[dict]:
    """The packages linked into the program, by what cargo resolves for the target. Build
    dependencies and macros run only on the build machine, but they are few and their licences
    do no harm, so only the test dependencies are left out."""
    nodes = {node["id"]: node for node in metadata["resolve"]["nodes"]}
    seen = set()
    todo = [metadata["resolve"]["root"]]
    while todo:
        package = todo.pop()
        if package in seen:
            continue
        seen.add(package)
        for dep in nodes[package]["deps"]:
            if any(kind["kind"] != "dev" for kind in dep["dep_kinds"]):
                todo.append(dep["pkg"])
    packages = [package for package in metadata["packages"] if package["id"] in seen]
    return sorted(packages, key=lambda package: (package["name"], package["version"]))


def licences(packages: list[dict]) -> str:
    """Each crate's name, licence and the licence texts it ships."""
    parts = ["The libraries in gth-tv.exe and their licences.\n"]
    for package in packages:
        if package["source"] is None:
            continue  # the harness's own, under LICENSE
        directory = Path(package["manifest_path"]).parent
        texts = sorted(
            path
            for path in directory.iterdir()
            if path.is_file() and path.name.lower().startswith(LICENCE_NAMES)
        )
        terms = package["license"] or package["license_file"]
        if not terms:
            raise SystemExit(f"{package['name']} {package['version']} names no licence")
        parts.append(f"{'=' * 78}\n{package['name']} {package['version']}: {terms}")
        if package["repository"]:
            parts.append(package["repository"])
        if not texts and package["authors"]:
            parts.append(f"By {', '.join(package['authors'])}")
        parts.extend(
            "\n" + path.read_text(encoding="utf-8", errors="replace").strip() for path in texts
        )
        parts.append("")
    return "\n".join(parts)


def main() -> int:
    if len(sys.argv) != 3:
        print(__doc__, file=sys.stderr)
        return 2
    exe, out = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()
    metadata = json.loads(
        run("cargo", "metadata", "--locked", "--format-version=1", "--filter-platform", TARGET)
    )
    packages = linked_packages(metadata)
    version = next(package["version"] for package in packages if package["name"] == "gth-tv")
    cores = run(str(exe), "--cores", str(ROOT / "cores.lock"), TARGET)
    files = {
        "version.txt": version + "\n",
        "cores.tsv": cores,
        "THIRD-PARTY.txt": licences(packages),
    }
    copies = {
        "gth-tv.exe": exe,
        "cores.lock": ROOT / "cores.lock",
        "LICENSE.txt": ROOT / "LICENSE",
        "Atkinson-Hyperlegible-OFL.txt": CRATE / "fonts/OFL.txt",
        "install.ps1": CRATE / "install.ps1",
    }
    for config in sorted((ROOT / "games").glob("*/game.toml")):
        if config.parent.name != "testcore":
            copies[f"games/{config.parent.name}/game.toml"] = config
    out.mkdir(parents=True, exist_ok=True)
    package = out / f"gth-tv-{version}-windows.zip"
    with zipfile.ZipFile(package, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for name, text in files.items():
            archive.writestr(name, text)
        for name, path in copies.items():
            archive.write(path, name)
    print(f"{package} ({package.stat().st_size / 1e6:.1f} MB, {len(packages)} packages)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
