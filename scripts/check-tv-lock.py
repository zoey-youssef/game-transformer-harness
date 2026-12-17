#!/usr/bin/env python3
"""Checks that crates/gth-tv/Cargo.lock builds the harness crates it uses (gth-play and all
under it, which write the recordings) from the versions the root Cargo.lock pins.

The TV player has a lock of its own (docs/tv.md, "Its own workspace"), so a version bumped in
one lock only would go unnoticed. Exits 1 naming every crate that differs.
"""

import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def packages(lock: Path) -> dict[str, list[dict]]:
    by_name: dict[str, list[dict]] = {}
    for package in tomllib.loads(lock.read_text(encoding="utf-8"))["package"]:
        by_name.setdefault(package["name"], []).append(package)
    return by_name


def closure(by_name: dict[str, list[dict]], start: str) -> set[tuple[str, str]]:
    """`start` and everything it depends on, as (name, version)."""
    seen: set[tuple[str, str]] = set()
    todo = [start]
    while todo:
        # A dependency is "name", or "name version" when the lock holds several versions.
        name, _, version = todo.pop().partition(" ")
        for package in by_name[name]:
            key = (name, package["version"])
            if key in seen or (version and version != package["version"]):
                continue
            seen.add(key)
            todo.extend(package.get("dependencies", []))
    return seen


def main() -> int:
    root = packages(ROOT / "Cargo.lock")
    used = closure(packages(ROOT / "crates/gth-tv/Cargo.lock"), "gth-play")
    differ = []
    for name, version in sorted(used):
        pinned = [package["version"] for package in root.get(name, [])]
        # One the root lock doesn't have at all comes from a feature that another of the
        # player's libraries turns on in a shared crate: there's no version to agree with.
        if pinned and version not in pinned:
            differ.append(f"{name} {version}: the root lock has {', '.join(pinned)}")
    if differ:
        print("crates/gth-tv/Cargo.lock and Cargo.lock differ:", *differ, sep="\n  ")
        return 1
    print(f"{len(used)} shared crates, all at the root lock's versions")
    return 0


if __name__ == "__main__":
    sys.exit(main())
