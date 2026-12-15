"""The systems ``gth dump`` knows, and what follows from that list."""

from __future__ import annotations

from gtharness.dump import genesis, pce, pce_cd, sega_cd, snes
from gtharness.dump.system import Source, System
from gtharness.errors import ConfigError

SYSTEMS: tuple[System, ...] = (
    sega_cd.SYSTEM,  # before Genesis, whose ids it answers too
    genesis.SYSTEM,
    pce_cd.SYSTEM,  # before PC Engine, whose ids it answers too
    pce.SYSTEM,
    snes.SYSTEM,
)
"""Every system, in the order `system_of` tries them. Add new ones at the end, unless their core
also answers an earlier system's ids."""

DUMP_FILES: tuple[str, ...] = (
    *dict.fromkeys(name for system in SYSTEMS for name in system.files),
    "screenshot.png",
    "info.txt",
)
"""Every file a dump may write: a dump into a reused directory removes the ones it doesn't."""

SCAN_COLUMNS: tuple[str, ...] = (
    "frame",
    "width",
    "height",
    *dict.fromkeys(column for system in SYSTEMS for column in system.scan_columns),
)
"""``--scan``'s CSV header; a cell that doesn't apply to the system is empty."""


def _framing_options() -> dict[str, dict[str, str]]:
    merged: dict[str, dict[str, str]] = {}
    for system in SYSTEMS:
        for core, options in system.framing_options.items():
            merged.setdefault(core, {}).update(options)
    return merged


FRAMING_OPTIONS = _framing_options()
"""Core options every dump sets, by core: they go in before the core runs, so before the system
is known."""


def system_of(source: Source) -> System:
    """The system ``source`` runs, by which memory ids its core answers and what its memory map
    holds; `ConfigError` when it answers none's (not one of our forks)."""
    for system in SYSTEMS:
        if all(source.memory(id) is not None for id in system.ids) and (
            system.mapped is None or source.read_mapped(system.mapped, 1) is not None
        ):
            return system
    names = ", ".join(system.name for system in SYSTEMS)
    raise ConfigError(
        f"the core exposes the video memory ids of none of {names}: gth dump needs one of our"
        " core forks (docs/libretro.md, 'Private memory ids')"
    )
