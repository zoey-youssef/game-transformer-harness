#!/usr/bin/env python3
"""Writes the play-only configs of PC Engine HuCard games, games/<id>/game.toml, from the
table scripts/pce_games.toml (docs/games.md, "PC Engine HuCards from a table").

  entry FILE...            print a table entry for each ROM, its hashes filled in
  write --rom-dir DIR [ID...]
                           write the configs that differ from the table, each only once its
                           ROM is found in DIR by size and SHA-1, with its CRC-32
  check                    compare the configs with the table; needs no ROM (CI:
                           tests/test_pce_configs.py)

An entry that isn't finished (a reset that presses nothing, a button missing) is refused
unless it says why (`stub`, `unused`).

A config it wrote starts with a line saying so, and it never touches one that doesn't: a game
that gets RAM variables is edited by hand from then on, without that line and its entry here.

Exit status: 0 when done or nothing differs, 1 for a difference or a bad table or ROM, 2 for a
bad argument.
"""

import argparse
import hashlib
import json
import re
import sys
import tomllib
import zlib
from pathlib import Path

from gtharness import _native
from gtharness.errors import HarnessError

ROOT = Path(__file__).resolve().parent.parent
TABLE = ROOT / "scripts" / "pce_games.toml"
GAMES_DIR = ROOT / "games"

MARK = "# Written by scripts/pce_configs.py from scripts/pce_games.toml: change it there."
REQUIRED = ("title", "file", "size", "sha1", "crc32", "buttons", "reset")
# `stub`: why the reset presses nothing yet. `unused`: why b or a isn't in the buttons.
OPTIONAL = ("notes", "stub", "unused")
STEP_KEYS = {"press", "frames", "why"}
# What the core calls the two buttons (docs/games.md, "Example: Gunhed").
CONSOLE_BUTTONS = {"b": "II", "a": "I"}


class Problem(Exception):
    """Something wrong with the table, a config or a ROM; the message names it."""


def quoted(text: str) -> str:
    """`text` as a TOML basic string (JSON's escapes are a subset of TOML's)."""
    return json.dumps(text, ensure_ascii=False)


def render(game_id: str, entry: dict) -> str:
    """The game.toml of a table entry, checked by the harness's own parser."""
    if not re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", game_id):
        raise Problem(f"{game_id}: an id is lowercase words and digits joined by hyphens")
    if missing := [key for key in REQUIRED if key not in entry]:
        raise Problem(f"{game_id}: no {', '.join(missing)}")
    if unknown := sorted(entry.keys() - {*REQUIRED, *OPTIONAL}):
        raise Problem(f"{game_id}: unknown {', '.join(unknown)}")
    if other := sorted(entry["buttons"].keys() - CONSOLE_BUTTONS.keys()):
        raise Problem(f"{game_id}: a HuCard game has only b (II) and a (I), not {', '.join(other)}")
    check_finished(game_id, entry)
    lines = [
        MARK,
        f"# {Path(entry['file']).stem}, a PC Engine HuCard. Play-only: no RAM variables, and",
        "# episodes never end.",
        *([f"# The reset is a stub: {entry['stub']}"] if "stub" in entry else []),
        *(f"# {line}".rstrip() for line in entry.get("notes", "").strip().splitlines()),
        "",
        f"title = {quoted(entry['title'])}",
        'core = "mednafen_pce_fast"',
        "settle_frames = 0",
        "orientation = 0",
        "",
        "[content]",
        f"file = {quoted(entry['file'])}",
        f"size = {entry['size']}",
        f"sha1 = {quoted(entry['sha1'])}",
        f"crc32 = {quoted(entry['crc32'])}",
        "",
        "[buttons]",
    ]
    for button, console in CONSOLE_BUTTONS.items():
        if button in entry["buttons"]:
            setting = f"{button} = {quoted(entry['buttons'][button])}"
            lines.append(f"{setting:<26}# {console}")
        else:
            lines.append(f"# {button} ({console}) isn't used: {entry['unused']}")
    lines += ["", "[reset]", "script = ["]
    for step in entry["reset"]:
        press = ", ".join(quoted(button) for button in step["press"])
        line = f"  {{ press = [{press}], frames = {step['frames']} }},"
        lines.append(f"{line:<40}# {step['why']}" if "why" in step else line)
    lines += ["]", "", "[episode]", 'terminate = "0"           # stub: never ends', ""]
    text = "\n".join(lines)
    _native.GameConfig.parse(text, game_id)
    return text


def check_finished(game_id: str, entry: dict) -> None:
    """Refuses what `entry` leaves to fill in, unless the entry says why it stays so. The ROM
    sweep can't tell: it takes a reset without a press for a known stub, and lets it pass."""
    texts = [(f"`{key}`", entry[key]) for key in OPTIONAL if key in entry]
    for step in entry["reset"]:
        if not {"press", "frames"} <= step.keys() <= STEP_KEYS:
            raise Problem(f"{game_id}: a reset step has press, frames and maybe why: {step}")
        if "why" in step:
            texts.append(("a reset step's `why`", step["why"]))
    for name, text in texts:
        if not text.strip() or ("\n" in text and name != "`notes`"):
            raise Problem(f"{game_id}: {name} has to be a line of text")
    presses = any(step["press"] for step in entry["reset"])
    if not presses and "stub" not in entry:
        raise Problem(f"{game_id}: its reset presses nothing: fill it in, or give `stub`, a reason")
    if presses and "stub" in entry:
        raise Problem(f"{game_id}: its reset isn't a stub any more: remove `stub`")
    missing = sorted(CONSOLE_BUTTONS.keys() - entry["buttons"].keys())
    if missing and "unused" not in entry:
        raise Problem(
            f"{game_id}: no button {' or '.join(missing)}: add it, or give `unused`, a reason"
        )
    if not missing and "unused" in entry:
        raise Problem(f"{game_id}: it uses both buttons: remove `unused`")


def rendered(table: Path) -> dict[str, str]:
    """Every entry's game.toml by id. Two entries for one ROM or one title are an error."""
    entries = tomllib.loads(table.read_text(encoding="utf-8"))
    seen: dict[str, str] = {}
    texts = {}
    for game_id, entry in entries.items():
        texts[game_id] = render(game_id, entry)
        for value in (entry["title"], entry["sha1"]):
            if (other := seen.setdefault(value, game_id)) != game_id:
                raise Problem(f"{game_id} and {other} are both {value}")
    return texts


def current(games_dir: Path, game_id: str) -> str | None:
    """The game's config as it is, or None without one."""
    path = games_dir / game_id / "game.toml"
    return path.read_text(encoding="utf-8") if path.exists() else None


def differences(table: Path, games_dir: Path) -> list[str]:
    """What keeps the configs in `games_dir` from being the table's, a line each."""
    texts = rendered(table)
    found = []
    for game_id, text in texts.items():
        now = current(games_dir, game_id)
        if now is None:
            found.append(f"{game_id}: no game.toml (pce_configs.py write)")
        elif not now.startswith(MARK):
            found.append(f"{game_id}: edited by hand, so its entry has to go from the table")
        elif now != text:
            found.append(f"{game_id}: differs from the table (pce_configs.py write)")
    for path in sorted(games_dir.glob("*/game.toml")):
        game_id = path.parent.name
        if game_id not in texts and path.read_text(encoding="utf-8").startswith(MARK):
            found.append(f"{game_id}: says it comes from the table, which has no entry for it")
    return found


def write(table: Path, games_dir: Path, rom_dir: Path, only: list[str]) -> list[str]:
    """Writes the configs that differ from the table (of `only`, if any) and returns their
    ids. Checks every ROM first, so an error leaves nothing written."""
    texts = rendered(table)
    if unknown := sorted(set(only) - texts.keys()):
        raise Problem(f"not in the table: {', '.join(unknown)}")
    todo = {}
    for game_id in only or texts:
        now = current(games_dir, game_id)
        if now == texts[game_id]:
            continue
        if now is not None and not now.startswith(MARK):
            raise Problem(f"{game_id}: its game.toml is edited by hand; not overwriting it")
        config = _native.GameConfig.parse(texts[game_id], game_id)
        rom = config.find_content(rom_dir)
        if rom is None:
            raise Problem(f"{game_id}: no file in {rom_dir} has the table's size and SHA-1")
        crc32 = f"{zlib.crc32(rom.read_bytes()):08x}"
        if f'crc32 = "{crc32}"' not in texts[game_id]:
            raise Problem(f"{game_id}: {rom.name} has CRC-32 {crc32}, not the table's")
        todo[game_id] = texts[game_id]
    for game_id, text in todo.items():
        (games_dir / game_id).mkdir(exist_ok=True)
        (games_dir / game_id / "game.toml").write_text(text, encoding="utf-8", newline="\n")
    return list(todo)


def entry(rom: Path) -> str:
    """A table entry for the ROM, with what the file tells filled in."""
    data = rom.read_bytes()
    name = re.sub(r"\s*\(.*", "", rom.stem)
    words = re.findall(r"[a-z0-9]+", name.lower().replace("'", ""))
    return "\n".join(
        [
            f"[{'-'.join(words)}-pce]",
            f"title = {quoted(name)}",
            f"file = {quoted(rom.name)}",
            f"size = {len(data)}",
            f"sha1 = {quoted(hashlib.sha1(data).hexdigest())}",
            f'crc32 = "{zlib.crc32(data):08x}"',
            'buttons = { b = "", a = "" }',
            "reset = [",
            '  { press = [], frames = 1, why = "" },',
            "]",
            "",
        ]
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--table", type=Path, default=TABLE)
    parser.add_argument("--games-dir", type=Path, default=GAMES_DIR)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("entry").add_argument("roms", type=Path, nargs="+", metavar="FILE")
    writing = commands.add_parser("write")
    writing.add_argument("--rom-dir", type=Path, required=True)
    writing.add_argument("ids", nargs="*", metavar="ID")
    commands.add_parser("check")
    args = parser.parse_args(argv)
    try:
        if args.command == "entry":
            print("\n".join(entry(rom) for rom in args.roms), end="")
        elif args.command == "write":
            written = write(args.table, args.games_dir, args.rom_dir, args.ids)
            print(f"wrote {', '.join(written) or 'nothing: no config differs from the table'}")
        elif found := differences(args.table, args.games_dir):
            print("\n".join(found), file=sys.stderr)
            return 1
    except (Problem, HarnessError, OSError, tomllib.TOMLDecodeError) as error:
        print(f"pce_configs: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
