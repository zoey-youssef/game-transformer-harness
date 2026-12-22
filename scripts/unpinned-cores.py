#!/usr/bin/env python3
"""Prints, on one line, the cores a cores.lock pins no build of for a target.

    unpinned-cores.py <cores.lock> <target>

Nothing printed means every core has its hash. A core lacks one between a pin bump and the
commit of its release's hashes (docs/cores.md, "Bumping a pin"): the release of the lock's tag
doesn't exist yet, so nothing can be downloaded from it. tv.yml's `package` job asks, to leave
out the steps that install the player then. Exits 0 either way, 2 when the lock can't be read.
"""

import sys
import tomllib
from pathlib import Path


def unpinned(lock: Path, target: str) -> list[str]:
    cores = tomllib.loads(lock.read_text(encoding="utf-8"))["cores"]
    return sorted(name for name, core in cores.items() if target not in core.get("artifacts", {}))


def main() -> int:
    if len(sys.argv) != 3:
        print(__doc__, file=sys.stderr)
        return 2
    try:
        names = unpinned(Path(sys.argv[1]), sys.argv[2])
    except (OSError, KeyError, tomllib.TOMLDecodeError) as error:
        print(f"{sys.argv[1]}: {error!r}", file=sys.stderr)
        return 2
    print(" ".join(names))
    return 0


if __name__ == "__main__":
    sys.exit(main())
