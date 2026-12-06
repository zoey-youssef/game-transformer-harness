"""The command-line options several ``gth`` commands share, so their names, defaults and help
read the same everywhere. Each adds one argument, so a command keeps its own order of options
(and of its ``--help``)."""

from __future__ import annotations

import argparse
from pathlib import Path

from gtharness.env import GAMES_DIR


def add_data_dir(
    parser: argparse.ArgumentParser, help_text: str = "data directory, as for RetroEnv.from_game"
) -> None:
    """The positional ``data_dir``; a command that reads only part of it says which part."""
    parser.add_argument("data_dir", type=Path, help=help_text)


def add_rom_dir(parser: argparse.ArgumentParser) -> None:
    """``--rom-dir``, None when not given: `find_content` then falls back to ``GTH_ROM_DIR``
    or ``rom_dir`` in the user config."""
    parser.add_argument(
        "--rom-dir", type=Path, help="default: GTH_ROM_DIR or rom_dir in the user config"
    )


def add_core_path(parser: argparse.ArgumentParser) -> None:
    """``--core-path``, None when not given: the core is then found in ``data_dir/cores/``."""
    parser.add_argument("--core-path", type=Path, help="default: data_dir/cores/")


def add_games_dir(parser: argparse.ArgumentParser) -> None:
    """``--games-dir``, default the checkout's ``games/``."""
    parser.add_argument("--games-dir", type=Path, default=GAMES_DIR)
