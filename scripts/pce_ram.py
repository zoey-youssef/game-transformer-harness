#!/usr/bin/env python3
"""Finds and checks the RAM variables of PC Engine games (docs/games.md, "RAM variables of a PC
Engine game", has the steps in order). A developer tool: nothing here runs in an episode.

Finding them, on a game that may still be a stub:

  look GAME OUT     random play from the reset, or power-on without input (--demo): a sheet of
                    pictures and the work RAM of every --keep frames, in OUT.png and OUT.npz
  match OUT F=V ..  the offsets that hold the values V read off the pictures at frames F
  steps OUT         the bytes that take few values: stages, states and flags
  flags --on ..     the bytes that hold, through the --on stretches, only values they never have
                    in the --off ones, each OUT, OUT:FROM-TO or OUT:FROM-TO/KEEP in frames
  armour GAME       the bytes that keep the ship from being lost: with one held (look --hold),
                    random play reaches the ending
  button GAME OUT   what a button does: pairs of pictures, without it and with it

Checking them, once game.toml has them:

  timing GAME       when the ship answers after the reset, and the continue screen takes Run
  losses GAME OUT   a picture after each lost ship, and the `lives` to compare it with
  searches GAME     writes games/<id>/searches/: per variable, savestates that single it out
  pin GAME          measures the numbers tests/test_pce_ram.py checks, into tests/pce_ram.toml

Pictures and dumps come from the user's ROM: never commit them.
"""

from __future__ import annotations

import argparse
import itertools
import random
import re
import struct
import sys
import tomllib
import zlib
from collections import Counter
from collections.abc import Iterator
from pathlib import Path

import numpy as np

from gtharness import _native, cores
from gtharness._args import add_rom_dir
from gtharness.env import GAMES_DIR
from gtharness.errors import HarnessError

ROOT = Path(__file__).resolve().parent.parent
TABLE = ROOT / "tests" / "pce_ram.toml"
CORE = "mednafen_pce_fast"

# RetroPad buttons as the core maps them: B is II, A is I (ONE), start is Run.
II, SELECT, RUN, UP, DOWN, LEFT, RIGHT, ONE = 1, 4, 8, 16, 32, 64, 128, 256
DIRECTIONS = (0, UP, UP | RIGHT, RIGHT, DOWN | RIGHT, DOWN, DOWN | LEFT, LEFT, UP | LEFT)
BUTTONS = {"b": II, "a": ONE, "select": SELECT}

Hold = tuple[int, int, int]
"""A byte kept at a value: (offset, value, every how many frames it is written)."""
Changes = list[tuple[int, int]]
"""What a byte held and from which frame."""


class Machine:
    """A game on its core, one frame at a time. One per process (docs/architecture.md)."""

    def __init__(self, game_id: str, content: Path, core_path: Path):
        self.config = _native.GameConfig.load(GAMES_DIR / game_id / "game.toml")
        if self.config.core != CORE:
            raise HarnessError(f"{game_id} runs on {self.config.core}, not {CORE}")
        self.core = _native.Core(
            core_path,
            content,
            core_path.parent.parent / "system",
            self.config.core_options,
            self.config.settle_frames,
            *(16, 16),
            None,
            0,
            "area",
            maxpool=False,
            grayscale=False,
        )

    def __enter__(self) -> Machine:
        return self

    def __exit__(self, *_: object) -> None:
        self.core.close()

    def power_on(self) -> None:
        self.core.reset()

    def reset(self) -> None:
        """Power-on, then the config's reset script: where an episode starts."""
        self.core.reset()
        self.core.run_inputs(self.config.reset_inputs)

    def run(self, buttons: int, frames: int = 1) -> None:
        self.core.run_inputs([(buttons, frames)])

    @property
    def work(self) -> np.ndarray:
        """The 8 KB work RAM, `system_ram`."""
        return np.frombuffer(self.core.memory(2), np.uint8)

    @property
    def ram(self) -> dict[str, int]:
        """The config's variables."""
        return self.core.read_ram(self.config)[0]

    @property
    def picture(self) -> np.ndarray:
        return self.core.native_frame().copy()

    def write(self, offset: int, value: int) -> None:
        """Writes a work-RAM byte, through a savestate."""
        state, at = self.state()
        state[at + offset] = value
        self.core.unserialize(bytes(state))

    def state(self) -> tuple[bytearray, int]:
        """A savestate and where the work RAM is in it."""
        state, work = self.core.serialize(), self.core.memory(2)
        if state.count(work) != 1:
            raise HarnessError("the work RAM isn't in the savestate exactly once")
        return bytearray(state), state.find(work)


def random_play(seed: int, tap: float = 0.0) -> Iterator[int]:
    """The buttons of each frame, for ever: II held and a random direction for 4 to 40 frames,
    with button I in a share `tap` of them."""
    rng = random.Random(seed)
    while True:
        buttons = II | rng.choice(DIRECTIONS)
        if tap and rng.random() < tap:
            buttons |= ONE
        yield from itertools.repeat(buttons, rng.randint(4, 40))


def play(machine: Machine, inputs: Iterator[int], holds: list[Hold]) -> Iterator[int]:
    """Plays `inputs`, a frame each, and yields the frame's number, from 1."""
    for frame, buttons in enumerate(inputs, 1):
        for offset, value, every in holds:
            if (frame - 1) % every == 0 and machine.work[offset] != value:
                machine.write(offset, value)
        machine.run(buttons)
        yield frame


# Pictures


def write_png(path: Path, image: np.ndarray) -> None:
    """An RGB image as a PNG (the harness has no imaging library)."""
    height, width, _ = image.shape

    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    rows = b"".join(b"\0" + row.tobytes() for row in image)
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    parts = [chunk(b"IHDR", header), chunk(b"IDAT", zlib.compress(rows)), chunk(b"IEND", b"")]
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + b"".join(parts))


def sheet(pictures: list[np.ndarray], columns: int) -> np.ndarray:
    """The pictures in reading order, with a gap between them."""
    height = max(picture.shape[0] for picture in pictures) + 4
    width = max(picture.shape[1] for picture in pictures) + 4
    out = np.full((-(-len(pictures) // columns) * height, columns * width, 3), 90, np.uint8)
    for index, picture in enumerate(pictures):
        y, x = index // columns * height, index % columns * width
        out[y : y + picture.shape[0], x : x + picture.shape[1]] = picture
    return out


# Looking through dumps


def readings(dump: np.ndarray) -> Iterator[tuple[str, np.ndarray]]:
    """Every way to read a number at every offset of `dump` (frames x offsets): plain bytes and
    BCD, both byte orders, and a digit a byte. Bytes that aren't BCD or a digit read negative."""
    raw = dump.astype(np.int64)
    high, low = raw >> 4, raw & 15
    bad = -(10**12)
    bcd = np.where((high < 10) & (low < 10), high * 10 + low, bad)
    digit = np.where(raw < 10, raw, bad)
    for name, base, table, sizes in (
        ("", 256, raw, (1, 2, 3)),
        ("bcd ", 100, bcd, (1, 2, 3, 4)),
        ("digits ", 10, digit, (4, 5, 6, 7, 8)),
    ):
        for size in sizes:
            columns = [table[:, i : table.shape[1] - size + 1 + i] for i in range(size)]
            for order, parts in (("low first", columns), ("high first", columns[::-1])):
                yield (
                    f"{name}{size} bytes {order}",
                    sum(p * base**i for i, p in enumerate(parts)),
                )
                if size == 1:
                    break


def match(dump: np.ndarray, values: dict[int, int]) -> list[tuple[int, str, int]]:
    """(offset, reading, scale) of every number equal to `values` ({row: value}); also tried in
    tens and hundreds, as scores often are kept."""
    rows, wanted = dump[list(values)], np.array(list(values.values()))
    found = []
    for name, numbers in readings(rows):
        for scale in (1, 10, 100):
            if (wanted % scale == 0).all():
                same = (numbers == (wanted // scale)[:, None]).all(axis=0)
                found += [(int(offset), name, scale) for offset in np.flatnonzero(same)]
    return sorted(found)


def changes(column: np.ndarray, limit: int) -> Changes:
    """The first `limit` values a byte took, and the rows it took them at."""
    at = np.flatnonzero(np.diff(column.astype(int))) + 1
    return [(int(row), int(column[row])) for row in [0, *at[:limit]]]


# The checks


class Game:
    """The rules every finished game keeps, checked frame by frame in play (docs/games.md, "RAM
    variables"): a lost ship takes `lives` down by one or `game_over` to 1, the score never
    falls, `stage` goes up by one, and `playing` stays 1."""

    def __init__(self, ram: dict[str, int]):
        self.before = ram
        self.losses: list[list[int]] = []  # [frame, lives, game_over] after each lost ship
        self.extends: list[int] = []
        self.stages: list[int] = []
        self.check(0, ram["playing"] == 1 and not ram["game_over"] and not ram["cleared"], ram)

    def check(self, frame: int, right: bool, ram: dict[str, int]) -> None:
        if not right:
            raise HarnessError(f"frame {frame}: {self.before} -> {ram}")

    def step(self, frame: int, ram: dict[str, int]) -> None:
        was, more = self.before, ram["lives"] - self.before["lives"]
        over = ram["game_over"] - was["game_over"]
        self.check(frame, ram["playing"] == 1, ram)
        self.check(frame, more in (-1, 0, 1) and over in (0, 1), ram)
        # With the last ship `lives` stays at 0, or falls to it if it counts the ship in play.
        self.check(frame, not over or (more <= 0 and ram["lives"] == 0), ram)
        self.check(frame, ram["score"] >= was["score"], ram)
        self.check(frame, ram["stage"] - was["stage"] in (0, 1), ram)
        if more < 0 or over:
            self.losses.append([frame, ram["lives"], ram["game_over"]])
        if more > 0:
            self.extends.append(frame)
        if ram["stage"] > was["stage"]:
            self.stages.append(frame)
        self.before = ram


def scripted(machine: Machine, script: list[tuple[int, int]]) -> None:
    """Runs a reset or continue script; no frame of it may count as a lost ship, as `lives` going
    down with the launch of the first one would with `playing` 1 (docs/human-play.md, "Rewind")."""
    before = machine.ram
    frame = 0
    for buttons, frames in script:
        for _ in range(frames):
            machine.run(buttons)
            frame += 1
            ram = machine.ram
            fell = ram["lives"] < before["lives"] or ram["game_over"] > before["game_over"]
            if before["playing"] and fell:
                raise HarnessError(f"frame {frame} of a script loses a ship: {before} -> {ram}")
            before = ram


def random_game(machine: Machine, seed: int, limit: int = 60000) -> dict:
    """One credit of random play, from the reset to the episode's end, which is GAME OVER."""
    machine.reset()
    game = Game(machine.ram)
    spare = game.before["lives"]
    for frame in play(machine, random_play(seed, tap=0.1), []):
        game.step(frame, machine.ram)
        if machine.config.terminated(game.before):
            break
        game.check(frame, frame < limit, game.before)
    end = game.before
    game.check(frame, end["game_over"] == 1 and end["cleared"] == 0, end)
    # `lives` counts the spare ships (its last loss is GAME OVER's) or the ship in play too.
    counts_all = game.losses[-1][1] == 0 and spare + len(game.extends) == len(game.losses)
    counts_spare = spare + len(game.extends) + 1 == len(game.losses)
    game.check(frame, counts_all or counts_spare, end)
    return {"seed": seed, "losses": game.losses, "score": end["score"], "stage": end["stage"]}


def held_game(machine: Machine, entry: dict, save: dict[int, bytes | None], limit=600000) -> dict:
    """A whole game with the ship kept alive (`armour`), to its ending. Fills in `save`
    ({frame: savestate})."""
    machine.reset()
    game = Game(machine.ram)
    holds = [tuple(hold) for hold in entry["hold"]]
    for frame in play(machine, random_play(entry["seed"], entry.get("tap", 0.0)), holds):
        ram = machine.ram
        if frame in save:
            save[frame] = machine.core.serialize()
        if ram["cleared"]:
            break
        game.step(frame, ram)
        game.check(frame, not machine.config.terminated(ram) and frame < limit, ram)
    ending = ram
    game.check(frame, machine.config.terminated(ending) and not ending["game_over"], ending)
    return {
        "stages": game.stages,
        "cleared": frame,
        "score": ending["score"],
        "lives": ending["lives"],
        "lost": len(game.losses),
    }


# Frames from a boundary: in the boss fight, before the end of the stage and after it.
NEAR = (-1500, -400, -100, 20, 100, 300, 700, 1500)


def boundary_frames(entry: dict) -> list[list[int]]:
    """The frames of the held game to lose ships from, a list for each time `stage` goes up and one
    for the ending."""
    held = entry["held"]
    ends = [*held["stages"], held["cleared"]]
    frames = [[end + gap for gap in NEAR if end + gap < held["cleared"]] for end in ends]
    return [found for found in frames if found]


def let_go(machine: Machine, held: dict) -> None:
    """Takes the hold off: 0 in its bytes, since a flag, unlike a timer, doesn't run out."""
    for offset, _, _ in held["hold"]:
        machine.write(offset, 0)


def lose_near(machine: Machine, entry: dict, states: dict[int, bytes | None]) -> list[list[int]]:
    """Loses two ships from each of `boundary_frames` (or the last one), under `Game`'s rules: a
    `stage` that rises before the game keeps the progress goes back with the ship, and would
    then count twice. Returns how many frames later the first is lost, 0 if the ending comes
    before."""
    found = []
    for frames in boundary_frames(entry):
        found.append([])
        for start in frames:
            machine.core.unserialize(states[start])
            let_go(machine, entry["held"])
            game = Game(machine.ram)
            for frame in play(machine, random_play(start), []):
                ram = machine.ram
                if ram["cleared"]:
                    break
                try:
                    game.step(frame, ram)
                except HarnessError as error:
                    raise HarnessError(f"from frame {start} of the held game, {error}") from error
                if len(game.losses) == 2 or ram["game_over"]:
                    break
                game.check(frame, frame < 60000, game.before)
            found[-1].append(game.losses[0][0] if game.losses else 0)
    return found


def demo(machine: Machine, settings: dict) -> list[int]:
    """The attract demo without input, from power-on and again after a random game: `playing` and
    `cleared` stay 0. Returns how often `lives` fell or `game_over` rose in each, which `playing`
    keeps from counting; the reset script loses none either. Run, from eight places in the first,
    starts a game with `playing` 1. `settings`: the `frames` of each, and for a menu after GAME OVER
    that waits for good, how many times `down` leads to its way out."""
    frames = settings["frames"]
    machine.power_on()
    scripted(machine, machine.config.reset_inputs)
    machine.power_on()
    states: dict[int, bytes | None] = {frames * part // 8: None for part in range(1, 9)}
    falls = [idle(machine, frames, states, over=False)]
    for frame, state in states.items():
        if not starts_a_game(machine, state):
            raise HarnessError(f"Run at frame {frame} of the demo starts no game (`playing` 0)")
    random_game(machine, 1)
    if down := settings.get("down"):
        wait = machine.config.continue_inputs[0][1]
        machine.core.run_inputs([(0, wait), *[(DOWN, 4), (0, 20)] * down, (RUN, 8)])
    return [*falls, idle(machine, frames, {}, over=True)]


def starts_a_game(machine: Machine, state: bytes) -> bool:
    """Whether pressing Run now and then from an attract mode's `state` turns `playing` to 1."""
    machine.core.unserialize(state)
    for _ in range(10):
        machine.run(RUN, 6)
        for _ in range(300):
            machine.run(0)
            if machine.ram["playing"]:
                return True
    return False


def idle(machine: Machine, frames: int, save: dict[int, bytes | None], over: bool) -> int:
    """`demo`'s idle frames; `over`: they start at GAME OVER, where `playing` may still be 1
    until it first turns 0 (or for good, on a continue screen that waits), with no ship lost."""
    falls, before = 0, None
    for frame in range(1, frames + 1):
        machine.run(0)
        if frame in save:
            save[frame] = machine.core.serialize()
        ram = machine.ram
        over = over and ram["playing"] == 1
        fell = before is not None and (
            ram["lives"] < before["lives"] or ram["game_over"] > before["game_over"]
        )
        if ram["cleared"] or (fell if over else ram["playing"]):
            raise HarnessError(f"frame {frame} without input: {ram}")
        falls += fell
        before = ram
    return falls


def second_stage(machine: Machine, held: dict, inputs: Iterator[int]) -> Game:
    """Plays the `held` run to 1200 frames into the second stage, then takes the hold off."""
    machine.reset()
    game = Game(machine.ram)
    after = 0
    for frame in play(machine, inputs, [tuple(hold) for hold in held["hold"]]):
        game.step(frame, machine.ram)
        after += bool(game.stages)
        if after == 1200:
            break
    let_go(machine, held)
    return game


def to_game_over(machine: Machine, game: Game, inputs: Iterator[int]) -> int:
    """Random play from here to GAME OVER, without a hold. Returns its frame."""
    for frame in play(machine, inputs, []):
        game.step(frame, machine.ram)
        if game.before["game_over"]:
            return frame
        game.check(frame, frame < 60000, game.before)
    raise AssertionError("random play never ends")


def continued(machine: Machine, entry: dict, times: int = 3) -> list[dict[str, int]]:
    """The variables after each of `times` continues in a row, the first in the second stage."""
    held = entry["held"]
    inputs = random_play(held["seed"], held.get("tap", 0.0))
    game = second_stage(machine, held, inputs)
    found = []
    for _ in range(times):
        frame = to_game_over(machine, game, inputs)
        scripted(machine, machine.config.continue_inputs)
        ram = machine.ram
        back = ram["playing"] == 1 and not ram["game_over"] and not ram["cleared"]
        game.check(frame, back and ram["stage"] == game.before["stage"], ram)
        found.append({name: ram[name] for name in ("lives", "score", "stage")})
        game = Game(ram)
    return found


# When a press counts


def answers(machine: Machine, state: bytes, wait: int, buttons: int) -> bool:
    """Whether `buttons`, held for 4 frames after `wait` idle ones, change the picture."""
    pictures = []
    for pressed in (0, buttons):
        machine.core.unserialize(state)
        if wait:
            machine.run(0, wait)
        machine.core.run_inputs([(pressed, 4), (0, 4)])
        pictures.append(machine.picture)
    return pictures[0].shape != pictures[1].shape or bool((pictures[0] != pictures[1]).any())


def first_answer(machine: Machine, state: bytes, last: int) -> int | None:
    """The first idle wait after which left and right both move the ship, and on every later
    one tried."""
    for wait in range(0, last):
        if all(answers(machine, state, w, b) for w in (wait, wait + 5) for b in (LEFT, RIGHT)):
            return wait
    return None


def takes_run(machine: Machine, state: bytes, wait: int, after: int = 400) -> bool:
    """Whether Run after `wait` idle frames at GAME OVER brings back a game."""
    machine.core.unserialize(state)
    machine.core.run_inputs([(0, wait), (RUN, 8), (0, after)])
    ram = machine.ram
    return ram["playing"] == 1 and ram["game_over"] == 0


# Search scripts


def raw_variables(game_id: str) -> dict[str, dict]:
    """The config's variables with bytes of their own, the first name of each place only, but
    for those the table says no script can find (`unsearched`)."""
    skipped = table().get(game_id, {}).get("unsearched", [])
    text = (GAMES_DIR / game_id / "game.toml").read_text(encoding="utf-8")
    seen, out = set(), {}
    for name, variable in tomllib.loads(text)["ram"].items():
        if name in skipped or "sum" in variable or "mask" in variable or variable["offset"] in seen:
            continue
        seen.add(variable["offset"])
        out[name] = variable
    return out


def view(variable: dict) -> str:
    """The search view that reads the variable; a single digit is a plain byte."""
    encoding, size = variable["encoding"], variable["size"]
    return "le1" if (encoding, size) == ("digits", 1) else f"{encoding}{size}"


def moments(entry: dict) -> dict[str, list[int]]:
    """The frames whose savestates the search scripts may load, by run."""
    over = entry["games"][0]["losses"][-1][0]
    ends = [frame + 400 for frame in entry["held"]["stages"]]
    cleared = entry["held"]["cleared"]
    held = {*range(500, cleared, max(500, cleared // 40)), *(f for f in ends if f < cleared)}
    return {
        "play": [*range(100, over, 150), over],
        "held": sorted({*held, cleared}),
        "demo": list(range(400, entry["demo"]["frames"], 400)),
    }


def save_moments(machine: Machine, entry: dict, wanted: dict[str, list[int]]) -> dict[str, bytes]:
    """The savestates of `wanted` frames, by name (`play-100`), from the entry's runs."""
    saved: dict[str, bytes] = {}
    machine.reset()
    frames = wanted.get("play", [])
    if frames:
        inputs = random_play(entry["games"][0]["seed"], tap=0.1)
        for frame in play(machine, itertools.islice(inputs, max(frames)), []):
            if frame in frames:
                saved[f"play-{frame}"] = machine.core.serialize()
    if frames := wanted.get("held", []):
        machine.reset()
        hold = entry["held"]
        inputs = itertools.islice(random_play(hold["seed"], hold.get("tap", 0.0)), max(frames))
        for frame in play(machine, inputs, [tuple(h) for h in hold["hold"]]):
            if frame in frames:
                saved[f"held-{frame}"] = machine.core.serialize()
    if frames := wanted.get("demo", []):
        machine.power_on()
        for frame in range(1, max(frames) + 1):
            machine.run(0)
            if frame in frames:
                saved[f"demo-{frame}"] = machine.core.serialize()
    return saved


def write_searches(machine: Machine, game_id: str, entry: dict) -> dict[str, list[int]]:
    """games/<id>/searches/<variable>.toml for each variable: the fewest savestates found whose
    values leave its bytes alone. Returns the offsets left, by variable."""
    works = {}
    for name, state in save_moments(machine, entry, moments(entry)).items():
        machine.core.unserialize(state)
        works[name] = machine.work.copy()
    names = list(works)
    dump = np.array([works[name] for name in names])
    tables = {}
    for label, numbers in readings(dump):
        kind, _, rest = label.rpartition(f"{label.split(' bytes')[0].split()[-1]} bytes")
        size = label.split(" bytes")[0].split()[-1]
        order = "le" if "low" in rest else "be"
        if kind == "":
            tables[f"{order}{size}"] = numbers
        elif kind == "bcd " and (size == "1" or order == "be"):
            tables[f"bcd{size}"] = numbers
    directory = GAMES_DIR / game_id / "searches"
    directory.mkdir(exist_ok=True)
    left = {}
    for name, variable in raw_variables(game_id).items():
        if variable["size"] not in (1, 2, 4):
            raise HarnessError(f"no search view reads the {variable['size']} bytes of `{name}`")
        numbers = tables[view(variable)]
        target = numbers[:, variable["offset"]]
        same = numbers == target[:, None]
        alive, chosen = (target >= 0).all() & np.ones(same.shape[1], bool), []
        while alive.sum() > 1:
            counts = (same & alive).sum(axis=1)
            best = int(counts.argmin())
            if counts[best] == alive.sum():
                break
            alive &= same[best]
            chosen.append(best)
        left[name] = [int(offset) for offset in np.flatnonzero(alive)]
        lines = [
            f"# Finds `{name}` ({variable['offset']:#x}) again, by its value in savestates of the",
            "# runs tests/test_pce_ram.py makes (`play-`: random play, `held-`: the ship kept",
            "# alive, `demo-`: power-on without input; the number is the frame). Written by",
            "# scripts/pce_ram.py searches.",
            'space = "system_ram"',
            f'views = ["{view(variable)}"]',
        ]
        for index in chosen:
            lines += [
                "",
                "[[step]]",
                f'state = "states/{names[index]}.state"',
                'expect = "equals"',
                f"value = {target[index]}",
            ]
        (directory / f"{name}.toml").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return left


# Commands


def look(machine: Machine, args: argparse.Namespace) -> None:
    pictures, dump = [], []
    if args.demo:
        machine.power_on()
        inputs: Iterator[int] = itertools.repeat(0)
    else:
        machine.reset()
        inputs = itertools.repeat(0) if args.idle else random_play(args.seed, tap=args.tap)
        if args.stop:
            inputs = itertools.chain(itertools.islice(inputs, args.stop), itertools.repeat(0))
    every = args.every or -(-args.frames // 60)
    for frame in play(machine, itertools.islice(inputs, args.frames), args.hold):
        if frame % args.keep == 0:
            dump.append(machine.work.copy())
        if frame % every == 0:
            pictures.append(machine.picture)
    np.savez_compressed(args.out.with_suffix(".npz"), work=np.array(dump))
    write_png(args.out.with_suffix(".png"), sheet(pictures, args.columns))
    print(f"{len(pictures)} pictures, one every {every} frames; {len(dump)} rows of work RAM,")
    print(f"one every {args.keep} frames: row r is frame (r + 1) * {args.keep}")


def show_match(args: argparse.Namespace) -> None:
    dump = np.load(args.out.with_suffix(".npz"))["work"]
    values = dict(tuple(map(int, pair.split("="))) for pair in args.values)
    values = {frame // args.keep - 1: value for frame, value in values.items()}
    for offset, name, scale in match(dump, values):
        print(f"{offset:#06x}  {name}" + (f", times {scale}" if scale > 1 else ""))


def show_steps(args: argparse.Namespace) -> None:
    dump = np.load(args.out.with_suffix(".npz"))["work"]
    moves = np.diff(dump.astype(int), axis=0)
    chosen = args.offsets or [
        offset
        for offset in range(dump.shape[1])
        if args.least <= np.count_nonzero(moves[:, offset]) <= args.most
        and (not args.rising or (moves[:, offset] < 0).sum() <= 1)
    ]
    for offset in chosen:
        listed = changes(dump[:, offset], args.limit)
        print(f"{offset:#06x} ", *(f"{(row + 1) * args.keep}:{value}" for row, value in listed))


def stretch(text: str) -> np.ndarray:
    """The rows of OUT, OUT:FROM-TO or OUT:FROM-TO/KEEP (as `look --keep`)."""
    out, _, frames = text.partition(":")
    dump = np.load(Path(out).with_suffix(".npz"))["work"]
    if not frames:
        return dump
    span, _, keep = frames.partition("/")
    first, last = (int(frame) // int(keep or 1) for frame in span.split("-"))
    return dump[max(0, first - 1) : last]


def held_values(stretches: list[np.ndarray], offsets: int) -> np.ndarray:
    """Whether each offset (row) ever holds each byte value (column)."""
    seen = np.zeros((offsets, 256), bool)
    for rows in stretches:
        for offset in range(offsets):
            seen[offset, np.unique(rows[:, offset])] = True
    return seen


def show_flags(args: argparse.Namespace) -> None:
    on, off = ([stretch(text) for text in texts] for texts in (args.on, args.off))
    size = on[0].shape[1]
    seen_on, seen_off = held_values(on, size), held_values(off, size)
    for offset in np.flatnonzero(~(seen_on & seen_off).any(axis=1)):
        values, others = np.flatnonzero(seen_on[offset]), np.flatnonzero(seen_off[offset])
        if len(values) <= args.most:
            print(f"{offset:#06x}  on", *values, " off", *others[:12], "..." * (len(others) > 12))


def armour(machine: Machine, args: argparse.Namespace) -> None:
    """Writes each byte just before the first ship is lost, and prints those that keep `--lives`
    as it was, with a ship that still answers the d-pad 100 frames later (a frozen explosion or a
    crashed game keeps it too)."""
    inputs = list(itertools.islice(random_play(args.seed, tap=0.1), args.lost + 110))
    machine.reset()
    start = args.lost - args.lead
    machine.core.run_inputs([(buttons, 1) for buttons in inputs[:start]])
    state, at = machine.state()
    work = machine.work.copy()
    after = [(buttons, 1) for buttons in inputs[start : args.lost + 10]]
    later = [(buttons, 1) for buttons in inputs[args.lost + 10 :]]

    def lives(offset: int, value: int) -> int:
        changed = bytearray(state)
        changed[at + offset] = value
        machine.core.unserialize(bytes(changed))
        machine.core.run_inputs(after)
        return int(machine.work[args.lives])

    def flies() -> bool:
        machine.core.run_inputs(later)
        there, pictures = machine.core.serialize(), []
        for direction in (LEFT, RIGHT):
            machine.core.unserialize(there)
            machine.run(direction, 25)
            pictures.append(machine.picture)
        return bool((pictures[0] != pictures[1]).any())

    spare = int(work[args.lives])
    if lives(args.lives, spare) == spare:
        raise HarnessError(f"no ship is lost by frame {args.lost}")
    for value in args.values:
        for offset in range(len(work)):
            # $2100-$21FF is the CPU's stack.
            if offset == args.lives or work[offset] == value or 0x100 <= offset < 0x200:
                continue
            if lives(offset, value) == spare and flies():
                print(f"{offset:#06x} = {value} (was {work[offset]})", flush=True)


def button(machine: Machine, args: argparse.Namespace) -> None:
    machine.reset()
    pictures, tried, moved = [], 0, Counter()
    for frame in play(machine, itertools.islice(random_play(args.seed), args.frames), args.hold):
        if frame % args.every:
            continue
        state, both, works = machine.core.serialize(), [], []
        for pressed in (0, BUTTONS[args.button]):
            machine.core.unserialize(state)
            machine.core.run_inputs([(II | pressed, 4), (II, args.after)])
            both.append(machine.picture)
            works.append(machine.work.copy())
        machine.core.unserialize(state)
        tried += 1
        if (both[0] != both[1]).any():
            moved.update(np.flatnonzero(works[0] != works[1]).tolist())
            pictures += both
    print(f"the picture differs at {len(pictures) // 2} of {tried} moments")
    print("bytes that differ:", *(f"{offset:#x} ({n})" for offset, n in moved.most_common(20)))
    if pictures:
        shown = pictures[: 4 * (args.columns // 2 * 2)]
        write_png(args.out.with_suffix(".png"), sheet(shown, args.columns // 2 * 2))


def timing(machine: Machine, args: argparse.Namespace) -> None:
    script = machine.config.reset_inputs
    presses = [index for index, (buttons, _) in enumerate(script) if buttons]
    machine.power_on()
    machine.core.run_inputs(script[: presses[-1] + 1])
    waited = sum(frames for _, frames in script[presses[-1] + 1 :])
    answer = first_answer(machine, machine.core.serialize(), waited + 900)
    print(
        f"reset: the ship answers {answer} frames after the last press (the script waits {waited})"
    )
    random_game(machine, args.seed)
    over = machine.core.serialize()
    first = continue_timing(machine, over, args.longest, "first stage")
    if first is None:
        return
    held = table().get(args.game, {}).get("held", {})
    if "stages" in held:  # pinned
        starts = [frame + 1200 for frame in held["stages"] if frame + 1200 < held["cleared"]]
        states: dict[int, bytes | None] = dict.fromkeys(starts)
        held_game(machine, held, states)
        for number, start in enumerate(starts, 2):
            machine.core.unserialize(states[start])
            let_go(machine, held)
            to_game_over(machine, Game(machine.ram), random_play(start))
            state = machine.core.serialize()
            if number == 2:
                continue_timing(machine, state, args.longest, "stage 2")
            else:
                answer = continue_answer(machine, state, first + 30)
                print(f"continue, stage {number}: the ship answers {answer} frames after Run")
    # The other choice: the title and its demo after a game, where `playing` has to be 0 again.
    machine.core.unserialize(over)
    machine.core.run_inputs([(0, first + 30), *[(DOWN, 4), (0, 20)] * args.down, (RUN, 8)])
    before: dict[str, int] = {}
    for frame in range(args.demo):
        machine.run(0)
        now = {name: machine.ram[name] for name in ("playing", "game_over", "lives", "stage")}
        if now != before:
            print(f"after the game, frame {frame}: {now}")
        before = now


def continue_timing(machine: Machine, over: bytes, longest: int, where: str) -> int | None:
    """Prints when Run counts after the GAME OVER state `over`, and when the ship answers after
    it. Returns the first frame Run counts from."""
    found = [wait for wait in range(10, longest, 10) if takes_run(machine, over, wait)]
    if not found:
        print(f"{where}: no Run within {longest} frames of GAME OVER brings back a game")
        return None
    near = range(max(1, found[0] - 10), found[0] + 1)
    first = next(wait for wait in near if takes_run(machine, over, wait))
    gaps = [b for a, b in itertools.pairwise(found) if b - a > 10]
    answer = continue_answer(machine, over, first + 30)
    print(f"continue, {where}: Run counts {first} to {found[-1]} frames after GAME OVER, gaps at")
    print(f"  {gaps}; the ship answers {answer} frames after Run is let go")
    return first


def continue_answer(machine: Machine, over: bytes, wait: int) -> int | None:
    """The frames from Run, pressed after `wait` idle ones, to the ship's first answer."""
    machine.core.unserialize(over)
    machine.core.run_inputs([(0, wait), (RUN, 8)])
    return first_answer(machine, machine.core.serialize(), 1500)


def losses(machine: Machine, args: argparse.Namespace) -> None:
    """`--after` frames after each lost ship, in random games one after another."""
    pictures = []
    for seed in itertools.count(args.seed):
        machine.reset()
        game, due, listed = Game(machine.ram), [], []
        for frame in play(machine, random_play(seed, tap=0.1), []):
            game.step(frame, machine.ram)
            if len(game.losses) > len(listed) + len(due):
                due.append(frame + args.after)
            if due and frame == due[0]:
                due.pop(0)
                pictures.append(machine.picture)
                names = ("lives", "game_over", "score", "stage")
                values = ", ".join(f"{name} {game.before[name]}" for name in names)
                listed.append(f"frame {frame}: {values}")
            if game.before["game_over"] and not due:
                break
        for number, line in enumerate(listed, len(pictures) - len(listed)):
            row, column = divmod(number, args.columns)
            print(f"{row + 1}.{column + 1} seed {seed} {line}")
        if len(pictures) >= args.count:
            break
    write_png(args.out.with_suffix(".png"), sheet(pictures, args.columns))


def table() -> dict[str, dict]:
    return tomllib.loads(TABLE.read_text(encoding="utf-8"))


def pin(machine: Machine, game_id: str, args: argparse.Namespace) -> None:
    """Measures a game's entry anew and writes it to the table once all of it is known. What is
    set by hand stays: comments, `unsearched`, the settings of `held` and `demo`."""
    entry = table()[game_id]
    held, settings = entry["held"], entry["demo"]
    kept = {key: held[key] for key in ("seed", "hold", "tap") if key in held}
    games = [random_game(machine, seed) for seed in range(1, args.games + 1)]
    measured = ["games = [", *(f"  {inline(game)}," for game in games), "]"]
    if machine.config.continue_inputs:
        measured.append(f"continued = [{', '.join(map(inline, continued(machine, entry)))}]")
    entry = {"held": kept | held_game(machine, held, {})}
    measured.append(f"held = {inline(entry['held'])}")
    states: dict[int, bytes | None] = dict.fromkeys(itertools.chain(*boundary_frames(entry)))
    held_game(machine, held, states)
    measured.append(f"near = {lose_near(machine, entry, states)}")
    measured.append(f"demo = {inline(settings | {'falls': demo(machine, settings)})}")
    text = TABLE.read_text(encoding="utf-8")
    TABLE.write_text(replaced(text, game_id, measured), encoding="utf-8", newline="\n")
    print("\n".join(measured))


def replaced(text: str, game_id: str, measured: list[str]) -> str:
    """The table's `text` with `measured` in place of the entry's measured lines."""
    before, header, rest = text.partition(f"[{game_id}]\n")
    end = rest.find("\n[")
    entry, after = (rest, "") if end < 0 else (rest[:end], rest[end:])
    entry = re.sub(r"^games = \[\n(  .*\n)*\]\n", "", entry, flags=re.MULTILINE)
    entry = re.sub(r"^(continued|held|near|demo) = .*\n?", "", entry, flags=re.MULTILINE)
    return (
        before
        + header
        + entry.strip("\n")
        + "\n" * bool(entry.strip())
        + "\n".join(measured)
        + "\n"
        + after
    )


def inline(values: dict) -> str:
    return "{ " + ", ".join(f"{key} = {value}" for key, value in values.items()) + " }"


def hold_argument(text: str) -> Hold:
    """OFFSET=VALUE or OFFSET=VALUE:EVERY."""
    offset, _, rest = text.partition("=")
    value, _, every = rest.partition(":")
    return int(offset, 0), int(value, 0), int(every or 1)


def number(text: str) -> int:
    return int(text, 0)


def parser() -> argparse.ArgumentParser:
    top = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    add_rom_dir(top)
    top.add_argument("--data-dir", type=Path, default=ROOT / "data", help="holds cores/")
    commands = top.add_subparsers(dest="command", required=True)

    def command(name: str, out: bool, game: bool = True) -> argparse.ArgumentParser:
        added = commands.add_parser(name)
        if game:
            added.add_argument("game")
        if out:
            added.add_argument("out", type=Path)
        added.add_argument("--columns", type=int, default=10)
        added.add_argument("--seed", type=int, default=1)
        added.add_argument("--hold", type=hold_argument, action="append", default=[])
        return added

    looking = command("look", out=True)
    looking.add_argument("--frames", type=int, default=9000)
    looking.add_argument("--every", type=int, help="frames between pictures; default: 60 in all")
    looking.add_argument("--keep", type=int, default=1, help="frames between rows of work RAM")
    looking.add_argument("--tap", type=float, default=0.1, help="share of the time with button I")
    looking.add_argument("--demo", action="store_true", help="from power-on, without input")
    looking.add_argument(
        "--stop", type=int, help="no input from this frame on: the title and the demo after a game"
    )
    looking.add_argument("--idle", action="store_true", help="from the reset, without input")
    matching = command("match", out=True, game=False)
    matching.add_argument("values", nargs="+", metavar="FRAME=VALUE")
    matching.add_argument("--keep", type=int, default=1)
    stepping = command("steps", out=True, game=False)
    stepping.add_argument("offsets", nargs="*", type=number)
    stepping.add_argument("--keep", type=int, default=1)
    stepping.add_argument("--least", type=int, default=1)
    stepping.add_argument("--most", type=int, default=10)
    stepping.add_argument("--limit", type=int, default=12)
    stepping.add_argument("--rising", action="store_true", help="only bytes that go up")
    flagging = command("flags", out=False, game=False)
    flagging.add_argument("--on", nargs="+", required=True, metavar="STRETCH")
    flagging.add_argument("--off", nargs="+", required=True, metavar="STRETCH")
    flagging.add_argument("--most", type=int, default=1, help="values the byte may hold while on")
    guard = command("armour", out=False)
    guard.add_argument(
        "--lives", type=number, required=True, help="the lives, or a byte the hit changes"
    )
    guard.add_argument("--lost", type=int, required=True, help="frame it first changes at")
    guard.add_argument("--lead", type=int, default=75, help="frames before that to write at")
    guard.add_argument("--values", type=number, nargs="+", default=[255, 1, 64])
    pressing = command("button", out=True)
    pressing.add_argument("--button", choices=BUTTONS, default="a")
    pressing.add_argument("--frames", type=int, default=60000)
    pressing.add_argument("--every", type=int, default=600)
    pressing.add_argument("--after", type=int, default=30)
    clocking = command("timing", out=False)
    clocking.add_argument("--longest", type=int, default=2000)
    clocking.add_argument("--down", type=int, default=1, help="presses to the menu's way out")
    clocking.add_argument("--demo", type=int, default=12000, help="frames watched after a game")
    losing = command("losses", out=True)
    losing.add_argument("--count", type=int, default=12)
    losing.add_argument("--after", type=int, default=150)
    command("searches", out=False)
    command("pin", out=False).add_argument("--games", type=int, default=5)
    return top


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    readers = {"match": show_match, "steps": show_steps, "flags": show_flags}
    if args.command in readers:
        readers[args.command](args)
        return 0
    core_path = args.data_dir / "cores" / _native.library_file(CORE, cores.TARGET)
    rom_dir = args.rom_dir or _native.rom_dir()
    try:
        config = _native.GameConfig.load(GAMES_DIR / args.game / "game.toml")
        content = config.find_content(rom_dir) if rom_dir else None
        if content is None:
            raise HarnessError(f"{config.content_file} isn't in {rom_dir} (--rom-dir)")
        with Machine(args.game, content, core_path) as machine:
            if args.command == "pin":
                pin(machine, args.game, args)
            elif args.command == "searches":
                for name, offsets in write_searches(machine, args.game, table()[args.game]).items():
                    print(name, *(f"{offset:#x}" for offset in offsets))
            else:
                run = {"look": look, "armour": armour, "button": button}
                run |= {"timing": timing, "losses": losses}
                run[args.command](machine, args)
    except HarnessError as error:
        print(f"pce_ram: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
