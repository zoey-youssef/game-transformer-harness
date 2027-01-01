#!/usr/bin/env python3
"""Finds and checks the RAM variables of PC Engine, arcade and Mega Drive games (docs/games.md, "RAM
variables of a PC Engine game" and below, has the steps in order). A developer tool: nothing here
runs in an episode.

Finding them, on a game that may still be a stub:

  look GAME OUT     random play from the reset, or power-on without input (--demo): a sheet of
                    pictures and the work RAM of every --keep frames, in OUT.png and OUT.npz
  match OUT F=V ..  the offsets that hold the values V read off the pictures at frames F
  steps OUT         the bytes that take few values: stages, states and flags
  flags --on ..     the bytes that hold, through the --on stretches, only values they never have
                    in the --off ones, each OUT, OUT:FROM-TO or OUT:FROM-TO/KEEP in frames
  armour GAME       the bytes that keep the ship from being lost: with one held (look --hold),
                    random play reaches the ending
  ship GAME         the words that hold the ship's position
  button GAME OUT   what a button does: pairs of pictures, without it and with it

Checking them, once game.toml has them:

  timing GAME       when the ship answers after the reset, and the continue screen takes Run
  losses GAME OUT   a picture after each lost ship, and the `lives` to compare it with
  searches GAME     writes games/<id>/searches/: per variable, savestates that single it out
  pin GAME          measures the numbers tests/test_pce_ram.py checks, into tests/pce_ram.toml
  points GAME       the points of each stage in whole games, for `[reward]`, into the same table

Pictures and dumps come from the user's ROM: never commit them.
"""

from __future__ import annotations

import argparse
import bisect
import itertools
import json
import random
import re
import statistics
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
from gtharness.rewards import lost_a_life, points_gained, stages_cleared

ROOT = Path(__file__).resolve().parent.parent
TABLE = ROOT / "tests" / "pce_ram.toml"

# RetroPad buttons as the core maps them: B is II, A is I (ONE), start is Run.
# On the Mega Drive B is B, A is C and Y is A; on the Super Nintendo each is the button of its name.
II, Y, SELECT, RUN, UP, DOWN, LEFT, RIGHT, ONE = 1, 2, 4, 8, 16, 32, 64, 128, 256
DIRECTIONS = (0, UP, UP | RIGHT, RIGHT, DOWN | RIGHT, DOWN, DOWN | LEFT, LEFT, UP | LEFT)
BUTTONS = {"b": II, "a": ONE, "y": Y, "select": SELECT}
MENU = BUTTONS | {"start": RUN, "up": UP, "down": DOWN, "left": LEFT, "right": RIGHT, "": 0}

Hold = tuple[int, int, int]
"""A byte kept at a value: (offset, value, every how many frames it is written)."""
Changes = list[tuple[int, int]]
"""What a byte held and from which frame."""


class Machine:
    """A game on its core, one frame at a time. One per process (docs/architecture.md)."""

    def __init__(self, game_id: str, content: Path, core_path: Path):
        self.game_id = game_id
        self.config = _native.GameConfig.load(GAMES_DIR / game_id / "game.toml")
        entry = table().get(game_id, {})
        self.fire, self.torn = tuple(entry.get("fire", (1, 0))), entry.get("torn", False)
        self.every = entry.get("extend_every", 0)
        self.between = entry.get("between", "")
        # The shot and the other main button: II and I, the other way round (M.U.S.H.A.), or Y and B
        # on the Super Nintendo.
        named = raw_config(game_id)["buttons"]
        self.shot = next((BUTTONS[key] for key in BUTTONS if named.get(key) == "shot"), II)
        self.other = ONE if self.shot == II else II
        self.residue, self.ready = entry.get("residue", False), None
        self.map = [tuple(region) for region in entry.get("map", [])]
        # What goes on after GAME OVER: the config's continue script from its first to its last
        # press, or Run.
        self.start = list(
            itertools.dropwhile(lambda step: not step[0], self.config.continue_inputs)
        )
        while self.start and not self.start[-1][0]:
            self.start.pop()
        self.start = self.start or [(RUN, 8)]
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
        """Power-on, then the config's reset script: where an episode starts. With `residue` only
        the first time, and then a savestate of it."""
        if self.ready is not None:
            self.core.unserialize(self.ready)
            return
        self.core.reset()
        self.core.run_inputs(self.config.reset_inputs)
        if self.residue:
            self.ready = self.core.serialize()

    def run(self, buttons: int, frames: int = 1) -> None:
        self.core.run_inputs([(buttons, frames)])

    @property
    def work(self) -> np.ndarray:
        """The work RAM, as game.toml's offsets count it: `system_ram`, or the first region of the
        table's `map`."""
        return np.frombuffer(self.work_bytes(), np.uint8)

    def work_bytes(self) -> bytes:
        return self.core.read_mapped(*self.map[0]) if self.map else self.core.memory(2)

    def searched(self) -> np.ndarray:
        """All a search script looks at: the work RAM, then the other regions of `map`."""
        others = [self.core.read_mapped(*region) for region in self.map[1:]]
        return np.frombuffer(b"".join([self.work_bytes(), *others]), np.uint8)

    @property
    def ram(self) -> dict[str, int]:
        """The config's variables."""
        return self.core.read_ram(self.config)[0]

    @property
    def picture(self) -> np.ndarray:
        """The frame, turned upright."""
        return np.rot90(self.core.native_frame(), -self.config.orientation // 90).copy()

    def random_play(self, seed: int, tap: float = 0.0) -> Iterator[int]:
        """`random_play` with the shot as the game's table entry fires it."""
        return random_play(seed, tap, self.fire, self.shot, self.other)

    def write(self, offset: int, value: int) -> None:
        """Writes a work-RAM byte, through a savestate."""
        state, at = self.state()
        state[at + offset] = value
        self.core.unserialize(bytes(state))

    def state(self) -> tuple[bytearray, int]:
        """A savestate and where the work RAM is in it."""
        state, work = self.core.serialize(), self.work_bytes()
        if state.count(work) != 1:
            raise HarnessError("the work RAM isn't in the savestate exactly once")
        return bytearray(state), state.find(work)


def random_play(
    seed: int,
    tap: float = 0.0,
    fire: tuple[int, int] = (1, 0),
    shot_button: int = II,
    other_button: int = ONE,
) -> Iterator[int]:
    """The buttons of each frame, for ever: the shot and a random direction for 4 to 40 frames,
    with the other button in a share `tap` of them. The shot is held, or pressed for the first and
    let go for the second number of frames of `fire`, where a press fires once."""
    rng = random.Random(seed)
    shot = itertools.cycle([shot_button] * fire[0] + [0] * fire[1])
    while True:
        buttons = rng.choice(DIRECTIONS)
        if tap and rng.random() < tap:
            buttons |= other_button
        for _ in range(rng.randint(4, 40)):
            yield buttons | next(shot)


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
        ("", 256, raw, (1, 2, 3, 4)),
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

# Frames after a loss in which no extra ship comes.
BLINK = 30


class Game:
    """The rules every finished game keeps, checked frame by frame in play (docs/games.md, "RAM
    variables"): a lost ship takes `lives` down by one or `game_over` to 1, the score never
    falls, `stage` goes up by one, and `playing` stays 1. `torn`: a frame may end while the game
    adds to the score, between a digit and the carry out of it, so that it reads too low; the
    next frame then has to read at least what the one before did. `every`: the points between two
    extra ships, for a game that may pay past several such marks at once: a frame then wins one ship
    more for each time it pays as much."""

    def __init__(self, ram: dict[str, int], torn: bool = False, every: int = 0):
        self.before = ram
        self.torn, self.least, self.every = torn, 0, every
        self.losses: list[list[int]] = []  # [frame, lives, game_over] after each lost ship
        self.extends: list[int] = []
        self.stages: list[int] = []
        self.scores: list[int] = [ram["score"]]  # at the start and as each stage ends
        self.check(0, ram["playing"] == 1 and not ram["game_over"] and not ram["cleared"], ram)

    def check(self, frame: int, right: bool, ram: dict) -> None:
        if not right:
            raise HarnessError(f"frame {frame}: {self.before} -> {ram}")

    def step(self, frame: int, ram: dict[str, int]) -> None:
        was, more = self.before, ram["lives"] - self.before["lives"]
        over = ram["game_over"] - was["game_over"]
        self.check(frame, ram["playing"] == 1, ram)
        won = 1 + (ram["score"] - was["score"]) // self.every if self.every else 1
        self.check(frame, -1 <= more <= max(won, 1) and over in (0, 1), ram)
        # With the last ship `lives` stays at 0, or falls to it if it counts the ship in play.
        self.check(frame, not over or (more <= 0 and ram["lives"] == 0), ram)
        self.check(frame, ram["score"] >= self.least, ram)
        whole = ram["score"] >= was["score"]
        self.check(frame, whole or (self.torn and not self.least), ram)
        self.least = 0 if whole else was["score"]
        self.check(frame, ram["stage"] - was["stage"] in (0, 1), ram)
        if more < 0 or over:
            self.losses.append([frame, ram["lives"], ram["game_over"]])
        if more > 0:
            self.extends += [frame] * more
        if ram["stage"] > was["stage"]:
            self.stages.append(frame)
            self.scores.append(ram["score"])
        self.before = ram

    def over(self, frame: int, ships: int) -> None:
        """A whole credit, started with `lives` at `ships`: it lost as many as that and the extra
        ones, and none came back at once, as one only `lives` lost does. `lives` counts the spare
        ships (its last loss is GAME OVER's) or the ship in play too."""
        for back in self.extends:
            soon = any(0 < back - lost <= BLINK for lost, *_ in self.losses)
            self.check(back, not soon, {"losses": self.losses, "extends": self.extends})
        had = ships + len(self.extends)
        counts_all = self.losses[-1][1] == 0 and had == len(self.losses)
        self.check(frame, counts_all or had + 1 == len(self.losses), self.before)

    def clear(self, frame: int, ram: dict[str, int]) -> None:
        """The frame `cleared` turns 1, the episode's last: nothing on it may read as a lost ship
        either, as `lives` at 0 once the last stage is over would on the last ship."""
        kept = ram["lives"] >= self.before["lives"] and not ram["game_over"]
        self.check(frame, kept and ram["score"] >= self.before["score"], ram)


# Frames between a ship `lives` takes off and the game's own count of it, at most.
OWED = 300


class Protected:
    """The losses of a game whose ship a hold keeps alive, checked frame by frame. A shield lets
    none happen, so any loss is one `lives` or `game_over` made up. A hold that refills the count
    of ships instead lets them happen: then each loss has to be one the game counts too, its byte
    going down, and no other."""

    def __init__(self, machine: Machine, game: Game, holds: list[Hold]):
        counts = lives_offsets(raw_config(machine.game_id)["ram"])
        self.machine, self.game = machine, game
        self.counted = [offset for offset, *_ in holds if offset in counts]
        self.ships, self.taken, self.since = self.count(), 0, 0
        self.before = len(game.losses)

    def count(self) -> list[int]:
        return [int(self.machine.work[offset]) for offset in self.counted]

    def step(self, frame: int) -> None:
        """After `Game.step`."""
        losses, ships = len(self.game.losses) - self.before, self.count()
        self.taken += any(now < was for now, was in zip(ships, self.ships, strict=True))
        self.ships = ships
        self.since = 0 if losses == self.taken else self.since + 1
        if self.since > (OWED if self.counted else 0):
            raise HarnessError(
                f"frame {frame}: {losses} ships lost in a protected game, "
                f"{self.taken} by the game's count: {self.game.losses[-3:]}"
            )


# Frames the game's own count may take to follow a loss in `lives`: Same! Same! Same! takes the ship
# off as the next one starts, 308 frames after the hit.
FOLLOW = 600


class Tally:
    """The ships the game itself takes and gives in an unprotected run, where `lives` is a sum: by
    its count (`ships`, `reserve`) or its flags (`*_down`), which may follow `lives` by a while. A
    hit that costs no ship takes `lives` down and brings it back, and no count falls (Dogyuun's
    robot). Where `lives` is the game's own byte there is no count to ask, and a ship back within
    `BLINK` frames has to do.

    `between`: the variable that is 1 while the game counts the ship in play into `reserve`, as
    Robo Aleste does from one stage to the next. What the counts do then is no ship taken or given:
    the fall at the next stage's start would stand for a lost ship that never was."""

    def __init__(self, game_id: str, game: Game, between: str = ""):
        ram = raw_config(game_id)["ram"]
        own = "offset" in ram["lives"]
        self.counts = [] if own else [name for name in ("ships", "reserve") if name in ram]
        self.flags = [] if own else [name for name in ram if name.endswith("_down")]
        self.game, self.before, self.had = game, game.before, len(game.losses)
        # Frames may be counted from 1 again here, so what came before says nothing.
        self.had_extends = len(game.extends)
        self.between = between
        self.taken = self.given = self.since = 0

    def step(self, frame: int) -> None:
        """After `Game.step`."""
        was, now = self.before, self.game.before
        self.before = now
        # A reserve of 255 is one below 0: the last ship is in play, or gone.
        changes = [(now[name] - was[name] + 128) % 256 - 128 for name in self.counts]
        changes += [(was[name] > 0) - (now[name] > 0) for name in self.flags]
        if self.between and (was[self.between] or now[self.between]):
            changes = []
        self.taken += sum(change < 0 for change in changes)
        # CONTINUE? clears the flags and fills the counts too, for nothing won.
        self.given += any(change > 0 for change in changes) and not now["game_over"]
        owed = len(self.game.losses) - self.had - now["game_over"] > self.taken
        self.since = self.since + 1 if owed and (self.counts or self.flags) else 0
        lost = [loss for loss, *_ in self.game.losses[self.had :]]
        extends = self.game.extends[self.had_extends :]
        back = any(0 < frame - loss <= BLINK for loss in lost) and frame in extends
        if self.since > FOLLOW or (back and not self.counts and not self.flags):
            raise HarnessError(
                f"frame {frame}: {self.game.losses[-3:]} lost, {self.taken} by the game's count, "
                f"extra ships at {self.game.extends[-3:]}"
            )

    def settled(self, frame: int) -> bool:
        """Whether the last loss can't turn out to be none any more."""
        return not self.since and frame - self.game.losses[-1][0] >= BLINK


def stays_over(machine: Machine) -> bool:
    """Whether `game_over` stays 1 for `BLINK` frames from here. Leaves the machine as it was."""
    state = machine.core.serialize()
    stays = True
    for _ in range(BLINK):
        machine.run(0)
        stays = stays and machine.ram["game_over"] == 1
    machine.core.unserialize(state)
    return stays


def scripted(machine: Machine, script: list[tuple[int, int]], pays: bool = True) -> None:
    """Runs a reset or continue script; no frame of it may count as a lost ship, as `lives` going
    down with the launch of the first one would with `playing` 1 (docs/human-play.md, "Rewind").
    Without `pays`, none may clear a stage either."""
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
            if not pays and stages_cleared(before, ram):
                raise HarnessError(f"frame {frame} of a script clears a stage: {before} -> {ram}")
            before = ram


def random_game(machine: Machine, seed: int, limit: int = 60000) -> dict:
    """One credit of random play, from the reset to the episode's end, which is GAME OVER."""
    machine.reset()
    game = Game(machine.ram, machine.torn, machine.every)
    spare = game.before["lives"]
    for frame in play(machine, machine.random_play(seed, tap=0.1), []):
        game.step(frame, machine.ram)
        if machine.config.terminated(game.before):
            break
        game.check(frame, frame < limit, game.before)
    end = game.before
    game.check(frame, end["game_over"] == 1 and end["cleared"] == 0, end)
    game.over(frame, spare)
    return {"seed": seed, "losses": game.losses, "score": end["score"], "stage": end["stage"]}


def held_game(
    machine: Machine,
    entry: dict,
    save: dict[int, bytes | None],
    limit: int = 600000,
    stop: int | None = None,
) -> dict:
    """A whole game with the ship kept alive (`armour`), to its ending. Fills in `save`
    ({frame: savestate}). With `stop`, only up to that frame: returns the `stages` until then. A
    game with `boss` and no `scroll`, which `scrolling` leaves out, gets its `fights` too, as
    [frame `boss` turns 1, frame it turns 0]: one a stage, over before the stage is. Over the whole
    game it also gets the values the variables of `boss`'s conditions (`names`) had together in the
    fights, `on`, and outside them, `off`: a test holds the config to them, later stages too, and
    a boss's tune the config doesn't know shows among the `off` ones."""
    machine.reset()
    game = Game(machine.ram, machine.torn, machine.every)
    fights = [] if "boss" in machine.ram and "scroll" not in machine.ram else None
    names = [] if fights is None else boss_inputs(raw_config(machine.game_id))
    seen: list[set[tuple[int, ...]]] = [set(), set()]
    holds = [tuple(hold) for hold in entry["hold"]]
    protected = Protected(machine, game, holds)
    for frame in play(machine, machine.random_play(entry["seed"], entry.get("tap", 0.0)), holds):
        ram = machine.ram
        if frame in save:
            save[frame] = machine.core.serialize()
        if names:
            seen[ram["boss"]].add(tuple(ram[name] for name in names))
        if fights is not None and ram["boss"] != bool(fights and len(fights[-1]) == 1):
            if ram["boss"]:
                fights.append([frame])
            else:
                fights[-1].append(frame)
        if ram["cleared"]:
            game.clear(frame, ram)
            break
        game.step(frame, ram)
        protected.step(frame)
        game.check(frame, not machine.config.terminated(ram) and frame < limit, ram)
        if fights is not None and frame in game.stages[-1:]:
            game.check(frame, fought(fights, len(game.stages)), ram | {"fights": fights})
        if frame == stop:
            return {"stages": game.stages} | ({} if fights is None else {"fights": fights})
    ending = ram
    game.check(frame, machine.config.terminated(ending) and not ending["game_over"], ending)
    if fights is not None:
        game.check(frame, fought(fights, len(game.stages) + 1), ending | {"fights": fights})
    if "pays" in entry:
        paid_out(machine, entry["pays"], ending, frame)
    off, on = (sorted(map(list, values)) for values in seen)
    found = {} if fights is None else {"fights": fights, "names": names, "on": on, "off": off}
    return found | {
        "stages": game.stages,
        "cleared": frame,
        "score": ending["score"],
        "lives": ending["lives"],
        "lost": len(game.losses),
        "points": points(game.scores, ending["score"]),
    }


def paid_out(machine: Machine, pays: list[int], ram: dict[str, int], frame: int) -> None:
    """After the frame `cleared` turned 1: the game pays the last boss's points, `pays[0]` at once,
    within `pays[1]` frames, and `cleared` stays 1 until then. So a flash in the fight that looks
    like the boss's fall isn't taken for it."""
    for _ in range(pays[1]):
        before = ram
        machine.run(0)
        ram = machine.ram
        if not ram["cleared"]:
            break
        if ram["score"] - before["score"] >= pays[0]:
            return
    raise HarnessError(f"frame {frame}: `cleared`, but the game doesn't pay for it: {ram}")


# Frames `game_over` has to stay 1 for after a credit of `choices`, with nothing pressed.
STAYS = 120

# What a choice of `choices` is, as opposed to what `pin` measures of it.
CHOICE = ("what", "menu", "seed", "hold", "extra")


def chosen_game(machine: Machine, entry: dict, choice: dict) -> dict:
    """A game with other choices than the reset script's, since people make them: from power-on, the
    presses of the entry's `boot` and then the choice's `menu`, and random play under `Game`'s
    rules. With `hold`, the ship is kept alive up to `cleared` and none may be lost (`Protected`);
    else it is one credit, with as many ships as the reset script's, all of them lost, and its
    `game_over` has to stay. `extra` is a score written
    at the frame `at`, just below an extra ship's, to `offsets` if the game keeps it elsewhere than
    `points`, and has to bring that ship; with a `hold` of its own, from then on, the game ends
    with it."""
    machine.power_on()
    machine.core.run_inputs([(MENU[name], n) for name, n in [*entry["boot"], *choice["menu"]]])
    game = Game(machine.ram, machine.torn, machine.every)
    ships = entry["continued"][0]["lives"]
    game.check(0, game.before["lives"] == ships, game.before)
    extra, holds = choice.get("extra", {}), [tuple(hold) for hold in choice.get("hold", [])]
    tally = Tally(machine.game_id, game, machine.between)
    inputs = machine.random_play(choice["seed"], tap=0.1)
    if extra:
        for frame in play(machine, itertools.islice(inputs, extra["at"]), holds):
            game.step(frame, machine.ram)
            if not holds:
                tally.step(frame)
            tally.before = game.before
        config = raw_config(machine.game_id)["ram"]
        for name in ("points", "points_low", "points_high"):
            points = config.get(name, {"offset": 0})
            for start in extra.get("offsets", [points["offset"]]) if name in config else []:
                for offset, byte in encoded(points | {"offset": start}, extra["score"]):
                    machine.write(offset, byte)
        holds = [tuple(hold) for hold in extra.get("hold", [])]
    protected = Protected(machine, game, holds) if holds else None
    had = tally.given, len(game.extends)
    for frame in play(machine, inputs, holds):
        frame += extra.get("at", 0)
        ram = machine.ram
        game.check(frame, frame < 300000, ram)
        if holds and ram["cleared"]:
            whole = ram["playing"] == 1 and ram["stage"] == len(game.stages) + 1
            game.check(frame, whole, ram)
            game.clear(frame, ram)
            return {"stages": game.stages, "cleared": frame, "extends": game.extends}
        game.step(frame, ram)
        if protected:
            protected.step(frame)
        else:
            tally.step(frame)
        game.check(frame, not ram["cleared"], ram)
        if holds and extra and game.extends:
            return {"losses": game.losses, "extends": game.extends}
        if ram["game_over"]:
            break
    game.over(frame, ships)
    game.check(frame, not extra or (tally.given, len(game.extends)) != had, {"extra": "no ship"})
    for _ in range(STAYS):
        machine.run(0)
        game.check(frame, machine.ram["game_over"] == 1, machine.ram)
    return {"losses": game.losses, "extends": game.extends}


def encoded(variable: dict, value: int) -> list[tuple[int, int]]:
    """The bytes of a big-endian binary or BCD variable at `value`, as (offset, byte): of a number
    kept in two variables, the digits this one has."""
    swapped, size = 1 if variable.get("swap16") else 0, variable["size"]
    value //= variable.get("scale", 1)
    if variable["encoding"] == "be":
        data = value.to_bytes(size, "big")
    elif variable["encoding"] == "bcd":
        data = bytes.fromhex(f"{value % 100**size:0{2 * size}d}")
    else:
        raise HarnessError(f"can't write a {variable['encoding']} variable")
    return [(variable["offset"] + (at ^ swapped), byte) for at, byte in enumerate(data)]


def boss_inputs(config: dict) -> list[str]:
    """The variables the conditions of the config's `boss` read."""
    conditions = " ".join(term["when"] for term in config["ram"]["boss"]["sum"])
    return sorted(set(re.findall(r"[a-z_]\w*", conditions)))


def boss_of(text: str, values: dict[str, int]) -> int:
    """What the `boss` of a config, its `text`, is at these values of its variables."""
    found = 0
    for term in tomllib.loads(text)["ram"]["boss"]["sum"]:
        # The bindings evaluate one condition: the episode's.
        line = f"terminate = {json.dumps(term['when'])}"
        asked = re.sub(r"^terminate = .*$", lambda _, line=line: line, text, flags=re.MULTILINE)
        found += _native.GameConfig.parse(asked, "boss").terminated(values)
    return found


def fought(fights: list[list[int]], stages: int) -> bool:
    """Whether each of the `stages` cleared so far had one fight, all of them over."""
    return len(fights) == stages and all(len(fight) == 2 for fight in fights)


def points(scores: list[int], end: int) -> list[int]:
    """What each stage paid, from the score as the game starts and at each rise of `stage`, and at
    the ending. The last clear may raise `stage` too: what comes after it is no stage of its own."""
    paid = [after - before for before, after in itertools.pairwise([*scores, end])]
    return paid if paid[-1] else paid[:-1]


# Frames from a boundary: in the boss fight, before the end of the stage and after it.
NEAR = (-1500, -400, -100, 20, 100, 300, 700, 1500)


def boundary_frames(entry: dict) -> list[list[int]]:
    """The frames of the held game to lose ships from, a list for each time `stage` goes up and one
    for the ending, with the entry's `absorbed` in the list of the stage they are in. With `tested`,
    only for the first stages it counts."""
    held = entry["held"]
    ends = [*held["stages"], held["cleared"]]
    frames = [[end + gap for gap in NEAR if end + gap < held["cleared"]] for end in ends]
    for frame in entry.get("absorbed", []):
        frames[bisect.bisect_left(ends, frame)].append(frame)
    frames = [sorted(found) for found in frames]
    return [found for found in frames if found][: entry.get("tested")]


def tested_until(entry: dict) -> int | None:
    """The last frame of the held game the test plays, None for all of it (`tested`)."""
    return boundary_frames(entry)[-1][-1] if "tested" in entry else None


def lives_offsets(ram: dict[str, dict]) -> set[int]:
    """The offsets `lives` is read from: its own, or those of the variables it sums."""
    lives = ram["lives"]
    names = [term["var"] for term in lives.get("sum", []) if "var" in term]
    return {part["offset"] for part in (lives, *(ram[name] for name in names)) if "offset" in part}


# The settings of a `held` run, written by hand.
HELD = ("seed", "hold", "tap", "freed", "pays")


def let_go(machine: Machine, held: dict) -> None:
    """Takes the hold off: 0 in its bytes, since a flag, unlike a timer, doesn't run out, or
    `freed` where 0 is what keeps the ship. The bytes of `lives`, which a hold may refill where
    nothing keeps every ship, stay as they are."""
    kept = lives_offsets(raw_config(machine.game_id)["ram"])
    for offset, _, _ in held["hold"]:
        if offset not in kept:
            machine.write(offset, held.get("freed", 0))


def lose_near(machine: Machine, entry: dict, states: dict[int, bytes | None]) -> list[list[int]]:
    """Loses two ships from each of `boundary_frames` (or the last one), under `Game`'s rules: a
    `stage` that rises before the game keeps the progress goes back with the ship, and would
    then count twice. Each ship has to be one the game takes too (`Tally`), and GAME OVER has to
    stay. Returns how many frames later the first is lost, 0 if the ending comes before."""
    found = []
    for frames in boundary_frames(entry):
        found.append([])
        for start in frames:
            machine.core.unserialize(states[start])
            let_go(machine, entry["held"])
            game = Game(machine.ram, machine.torn, machine.every)
            tally = Tally(machine.game_id, game, machine.between)
            for frame in play(machine, machine.random_play(start), []):
                ram = machine.ram
                if ram["cleared"]:
                    break
                try:
                    game.step(frame, ram)
                    tally.step(frame)
                    game.check(frame, not ram["game_over"] or stays_over(machine), ram)
                except HarnessError as error:
                    raise HarnessError(f"from frame {start} of the held game, {error}") from error
                if ram["game_over"] or (len(game.losses) >= 2 and tally.settled(frame)):
                    break
                game.check(frame, frame < 60000, game.before)
            found[-1].append(game.losses[0][0] if game.losses else 0)
    return found


# The variables against the picture

# Frames a value has to be old before the HUD has to show it, a shape's least pixels, and the frames
# the HUD may take to follow a lost ship.
SETTLED, LEAST, FOLLOWS = 40, 6, 120

# A lit pixel's least brightest channel, over the near-black of an energy bar's empty part.
LIT = 64

# Frames a ship may fly on with no energy left, as in 1943 Kai, until a hit or the time takes it.
EMPTY = 240


def shapes(
    values: np.ndarray, patches: np.ndarray, steady: float = 0.97
) -> dict[int, tuple[np.ndarray, np.ndarray]]:
    """What a piece of the HUD looks like for each value a variable has: the pixels that have one
    color in a `steady` share of the frames with that value, and those colors. The background moves
    behind it, so a variable the piece doesn't show leaves no such pixels."""
    colors = patches.astype(np.int64) @ (1 << 16, 1 << 8, 1)
    found = {}
    for value in np.unique(values):
        same = colors[values == value].reshape((values == value).sum(), -1)
        ordered = np.sort(same, axis=0)
        color = ordered[len(ordered) // 2]
        found[int(value)] = ((same == color).mean(axis=0) >= steady, color)
    return found


def in_own_colors(marks: np.ndarray) -> np.ndarray:
    """Which frames show a piece of the HUD that never changes as most of them do: its steady
    pixels, those with one color in over half the frames, have that color, 95% of them. In the
    others the whole picture is tinted, or the HUD isn't there."""
    colors = (marks.astype(np.int64) @ (1 << 16, 1 << 8, 1)).reshape(len(marks), -1)
    usual = np.sort(colors, axis=0)[len(colors) // 2]
    steady = (colors == usual).mean(axis=0) > 0.5
    if steady.sum() < LEAST:
        raise HarnessError(f"`hud.mark` has {steady.sum()} steady pixels")
    return (colors[:, steady] == usual[steady]).mean(axis=1) >= 0.95


def read_back(
    patches: np.ndarray, known: dict[int, tuple[np.ndarray, np.ndarray]], share: float = 0.95
) -> np.ndarray:
    """The value each patch shows, -1 if none: of the shapes it has a `share` of, the one with the
    most pixels right, less three for each wrong one. So an 8 isn't read as a 3, whose pixels it has
    too, nor a 6 as an 8, which has a pixel or two more."""
    colors = (patches.astype(np.int64) @ (1 << 16, 1 << 8, 1)).reshape(len(patches), -1)
    best, most = np.full(len(patches), -1), np.full(len(patches), -np.inf)
    for value, (mask, color) in known.items():
        size = mask.sum()
        if size < LEAST:
            continue
        right = (colors[:, mask] == color[mask]).sum(axis=1)
        points = right - 3 * (size - right)
        better = (right >= share * size) & (points > most)
        best[better], most[better] = value, points[better]
    return best


def filled(patch: np.ndarray, width: int, least: int) -> int:
    """How many of a row of slots, each `width` pixels wide, hold a teal icon: `least` pixels of
    that color. For icons that turn, which `shapes` finds no steady pixels in."""
    red, green, blue = np.moveaxis(patch.astype(int), 2, 0)
    teal = (green > red + 60) & (blue > red + 20) & (green > 90)
    slots = teal.reshape(len(patch), -1, width)
    return int((slots.sum(axis=(0, 2)) >= least).sum())


def flickering(patch: np.ndarray, before: np.ndarray) -> np.ndarray:
    """Two frames as one: of each pixel, the stronger color. For icons that are drawn every other
    frame only."""
    strength = [np.ptp(p.astype(int), axis=2) for p in (patch, before)]
    return np.where((strength[0] >= strength[1])[..., None], patch, before)


def screen(machine: Machine, entry: dict) -> dict[str, int]:
    """Reads the score's digits and the ships in reserve off the picture of every frame of the
    entry's random games and compares them with the variables, whatever frames those change at.
    A digit is read once it has settled, and the place left of the number has to show none then.
    `hud.digits`: top, left, height and width of the ones digit; `hud.ships`: top, left, height
    and width of the ships, or, in a game of one ship, `hud.bar`: of its energy (`lit_bars`);
    `hud.zeros`: the number is filled up with zeros, to that many places, so the place left of
    its first digit has to show one; `hud.after`: frames after a lost ship in which it may be
    gone or behind, and isn't read (without it the digits are, and the ships after `FOLLOWS`);
    `hud.start`: frames of a game before the HUD is there, which aren't read; `hud.blank`: a
    score of 0 isn't drawn, so its digit isn't read; `hud.pushed`: a byte of the work RAM and how
    many rows lower the ships are while it isn't 0, for the bar of a boss (they aren't read while
    they move); `hud.share`: how much of a digit's shape has to be there; `hud.steady`: in how
    many of the frames a pixel of the shape has its color (`shapes`), for digits that drop out;
    `hud.teal`: the ships are teal icons that turn, counted by `filled` (its width and least), the
    fewest in 30 frames, as teal shots pass behind the empty places; `hud.flicker`: they are drawn
    every other frame at times (`flickering`); `hud.lead`: frames the picture loses a ship before
    `lives`; `hud.mark`: top, left, height and width of a part that never changes, for a game that
    tints the whole picture now and then, or hides the HUD: the frames in which it looks otherwise
    (`in_own_colors`) aren't read and are counted as `hidden`. Returns the digits compared, how many
    of them the picture didn't show clearly, how often the place left of the number was looked at,
    and the ships whose loss the picture shows too."""
    top, left, height, width = entry["hud"]["digits"]
    # Without ships in reserve, the bar of the one ship's energy.
    y, x, tall, wide = entry["hud"].get("ships") or entry["hud"]["bar"]
    pusher, lower = entry["hud"].get("pushed", (None, 0))
    quiet, places = entry["hud"].get("after", 0), entry["hud"].get("zeros", 0)
    start, blank = entry["hud"].get("start", 0), entry["hud"].get("blank", False)
    mark = entry["hud"].get("mark")
    digits, left_of, ships, energy, marks = [], [], [], [], []
    look, looks = -1, []  # the frame's place in `marks`, and that of each of `ships`
    for number, game in enumerate(entry["games"]):
        machine.reset()
        last, since, same = "", np.zeros(12, int), 0
        pushed, moving, drawn = False, 0, None
        fell = {frame + gap for frame, *_ in game["losses"] for gap in range(quiet)}
        inputs = itertools.islice(machine.random_play(game["seed"], tap=0.1), game["losses"][-1][0])
        for frame in play(machine, inputs, []):
            if frame <= start:
                continue
            ram, picture = machine.ram, machine.picture
            if mark:
                marks.append(picture[mark[0] : mark[0] + mark[2], mark[1] : mark[1] + mark[3]])
            look += 1
            text = str(ram["score"])[::-1]
            for place, digit in enumerate(text):
                since[place] = since[place] + 1 if last[place : place + 1] == digit else 0
                hidden = blank and not ram["score"]
                if since[place] >= SETTLED and frame not in fell and not hidden:
                    at = left - place * width
                    shown = picture[top : top + height, at : at + width]
                    digits.append((int(digit), shown, look))
            # Not before the first points: the HUD may write a score of 0 with two digits.
            same = same + 1 if len(text) == len(last) and ram["score"] else 0
            if same >= SETTLED and frame not in fell and len(text) != places:
                at = left - len(text) * width
                left_of.append((picture[top : top + height, at : at + width], look))
            last = text
            if pusher is not None and pushed != bool(machine.work[pusher]):
                pushed, moving = not pushed, SETTLED
            if moving:
                moving -= 1
                continue
            at = y + lower * pushed
            patch = picture[at : at + tall, x : x + wide]
            if entry["hud"].get("flicker"):
                patch, drawn = flickering(patch, patch if drawn is None else drawn), patch
            ships.append((number, frame, ram["lives"], patch))
            energy.append(ram.get("energy", 0))
            looks.append(look)
    clear = in_own_colors(np.array(marks)) if mark else np.ones(look + 1, bool)
    digits = [(value, patch) for value, patch, at in digits if clear[at]]
    left_of = [patch for patch, at in left_of if clear[at]]
    ships, energy = (list(itertools.compress(rows, clear[looks])) for rows in (ships, energy))
    values = np.array([value for value, _ in digits])
    patches = np.array([patch for _, patch in digits])
    known = shapes(values, patches, entry["hud"].get("steady", 0.97))
    share = entry["hud"].get("share", 0.95)
    seen = read_back(patches, known, share)
    wrong = (seen >= 0) & (seen != values)
    if set(known) != set(range(10)) or min(mask.sum() for mask, _ in known.values()) < LEAST:
        raise HarnessError(
            f"no shape for some digits: { {k: int(v[0].sum()) for k, v in known.items()} }"
        )
    if wrong.any():
        raise HarnessError(
            f"{wrong.sum()} of {len(values)} digits on the screen aren't the score's"
        )
    beside = read_back(np.array(left_of), known, share)
    more = int((beside != 0).sum() if places else (beside >= 0).sum())
    if more:
        raise HarnessError(f"{more} of {len(left_of)} numbers on the screen are longer")
    counts = {"digits": len(values), "unread": int((seen < 0).sum()), "ends": len(left_of)}
    if mark:
        counts["hidden"] = int((~clear).sum())
    if "bar" in entry["hud"]:
        return counts | lit_bars(ships, energy)
    shown = None
    if "teal" in entry["hud"]:
        counted = [filled(patch, *entry["hud"]["teal"]) for *_, patch in ships]
        shown = np.array([min(counted[max(0, i - 29) : i + 1]) for i in range(len(counted))])
    after, lead = entry["hud"].get("after", FOLLOWS), entry["hud"].get("lead", 0)
    return counts | shown_losses(ships, after, shown, lead)


def lit_bars(ships: list[tuple[int, int, int, np.ndarray]], energy: list[int]) -> dict[str, int]:
    """Compares the energy bar on the picture with `energy` and `lives` on every frame of whole
    games: as many of its columns are lit as `energy` says, and it is empty when the ship is lost
    and for at most `EMPTY` frames before."""
    lit = [int((patch.max(axis=(0, 2)) > LIT).sum()) for *_, patch in ships]
    lost = empty = 0
    for (game, frame, lives, _), shown, wanted in zip(ships, lit, energy, strict=True):
        empty = 0 if shown or not lives else empty + 1
        if shown != wanted or (shown and not lives) or empty > EMPTY:
            raise HarnessError(
                f"game {game}, frame {frame}: `lives` {lives}, `energy` {wanted}, {shown} lit"
            )
        lost += lives == 0
    return {"ships": lost}


def shown_losses(
    ships: list[tuple[int, int, int, np.ndarray]],
    after: int = FOLLOWS,
    shown: np.ndarray | None = None,
    lead: int = 0,
) -> dict[str, int]:
    """Compares the ships in reserve on the picture with `lives` over whole games: the picture has
    to lose one where `lives` does, at most `after` frames later, and nowhere else. `shown`: the
    ships each picture shows, where they are counted (`filled`) and not told by their shapes;
    `lead`: how many frames before `lives` the picture may lose one. Returns the losses it could
    tell."""
    games, frames, lives = (np.array([row[i] for row in ships]) for i in range(3))
    patches = np.array([row[3] for row in ships])
    # Each stretch between lost and won ships, less the time the HUD takes to follow, shows one
    # value.
    stretches = []
    for game in np.unique(games):
        mine = games == game
        more = np.diff(lives[mine])
        falls = set(frames[mine][1:][more < 0].tolist())
        edges = [frames[mine][0] - after - 1, *frames[mine][1:][more != 0], frames[mine][-1] + 1]
        for start, end in itertools.pairwise(edges):
            inside = mine & (frames > start + after) & (frames < end - lead)
            if inside.any():
                stretches.append((game, start, end, inside, int(start) in falls))
    settled = np.any([inside for *_, inside, _ in stretches], axis=0)
    known = shapes(lives[settled], patches[settled])
    sizes = {value: int(mask.sum()) for value, (mask, _) in known.items()}
    seen, compared = read_back(patches, known) if shown is None else shown, 0
    for game, start, end, inside, lost in stretches:
        value = int(lives[inside][0])
        reading = Counter(seen[inside].tolist())
        wanted = value if shown is not None or sizes[value] >= LEAST else -1
        if reading.most_common(1)[0][0] != wanted or reading[wanted] < 0.8 * inside.sum():
            raise HarnessError(
                f"game {game}, frames {start} to {end}: `lives` {value}, screen {reading}"
            )
        # Without a shape for the ships before or after, the picture says nothing of this one.
        told = shown is not None or max(sizes[value], sizes.get(value + 1, 0)) >= LEAST
        compared += lost and told
    return {"ships": compared}


def demo(machine: Machine, settings: dict) -> list[int]:
    """The attract demo without input, from power-on and again after a random game: `playing` and
    `cleared` stay 0. Returns how often `lives` fell or `game_over` rose in each, which `playing`
    keeps from counting; the reset script loses none either. The buttons that start a game do so
    from eight places in the first, with `playing` 1. `settings`: the `frames` of each, and for a
    menu after GAME OVER that waits for good, how many times `down` leads to its way out, and the
    `seed` of a game that gets there without a name entry (1 otherwise); `still`, the variables
    that are 0 whenever `playing` is."""
    frames = settings["frames"]
    machine.power_on()
    scripted(machine, machine.config.reset_inputs)
    first = machine.ram["stage"]
    machine.power_on()
    states: dict[int, bytes | None] = {frames * part // 8: None for part in range(1, 9)}
    still = settings.get("still", [])
    falls = [idle(machine, frames, states, over=False, still=still)]
    for frame, state in states.items():
        if not starts_a_game(machine, state, first):
            raise HarnessError(f"frame {frame} of the demo: no game starts (`playing` 0)")
    random_game(machine, settings.get("seed", 1))
    if down := settings.get("down"):
        wait = machine.config.continue_inputs[0][1]
        machine.core.run_inputs([(0, wait), *[(DOWN, 4), (0, 20)] * down, (RUN, 8)])
    return [*falls, idle(machine, frames, {}, over=True, still=still)]


class Start:
    """The rules from power-on, or from a demo, to a game's first frames, which a person's recording
    has too: what a demo or the RAM test left never reads as play, points or a lost ship. `playing`
    turns 1 once and stays 1, `game_over` is 0 with it, and the reward's terms count nothing.
    `first`: the `stage` a game starts with, 1 where it isn't a count of stages cleared."""

    def __init__(self, ram: dict[str, int], first: int):
        self.ram, self.first = ram, first

    def step(self, ram: dict[str, int]) -> None:
        """Checks one frame against the one before."""
        before, self.ram = self.ram, ram
        for wrong, what in (
            (ram["playing"] and ram["game_over"], "`playing` with `game_over`"),
            (before["playing"] and not ram["playing"], "`playing` back to 0"),
            (lost_a_life(before, ram), "a lost ship"),
            (stages_cleared(before, ram) and ram["stage"] > self.first, "a cleared stage"),
            (not before["playing"] and points_gained(before, ram), "points outside play"),
        ):
            if wrong:
                raise HarnessError(f"{what} before the game: {before}, then {ram}")


def starts_a_game(machine: Machine, state: bytes, first: int) -> bool:
    """Whether the reset script's presses (Run; a coin first in an arcade game), now and then from
    an attract mode's `state`, turn `playing` to 1, by the rules of `Start` to 60 frames later.
    `first`: the `stage` it starts with."""
    machine.core.unserialize(state)
    machine.run(0)
    start = Start(machine.ram, first)
    for _ in range(10):
        for buttons in filter(None, (pressed for pressed, _ in machine.config.reset_inputs)):
            for pressed in [buttons] * 6 + [0] * 300:
                machine.run(pressed)
                start.step(machine.ram)
                if start.ram["playing"]:
                    for _ in range(60):
                        machine.run(0)
                        start.step(machine.ram)
                    return True
    return False


def idle(
    machine: Machine, frames: int, save: dict[int, bytes | None], over: bool, still: list[str]
) -> int:
    """`demo`'s idle frames; `over`: they start at GAME OVER, where `playing` may still be 1
    until it first turns 0 (or for good, on a continue screen that waits), with no ship lost.
    No stage is paid, and the variables in `still` are 0 while `playing` is."""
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
        if before is not None and stages_cleared(before, ram):
            raise HarnessError(f"frame {frame} without input pays a stage: {before}, then {ram}")
        if not ram["playing"] and any(ram[name] for name in still):
            raise HarnessError(f"frame {frame} without input, {still} not 0: {ram}")
        falls += fell
        before = ram
    return falls


def new_game(machine: Machine, over: bytes, entry: dict, leave: list, pick: list) -> int:
    """From `over`, a savestate at the end of a game, to a new one and not a continue: the presses
    `leave` ("start+select" is both at once), to the title and there, then `pick` until a game
    starts (in a demo the first ones only end it), and 300 frames of the game. The reward's terms
    count nothing on the way, whatever the last game and the demos left. Returns how many ships the
    demos on the title lost and, in a game with `demo`, how often one began, or how often
    `new_game.began` changed out of play."""
    began = entry["new_game"].get("began")
    first, ships = entry["games"][0]["stage"], entry["continued"][0]["lives"]
    machine.core.unserialize(over)
    was, falls = machine.ram, 0

    def run(steps: list[list], start: bool) -> bool:
        """Runs them, with `start` only until `playing` turns 1. Returns whether it did."""
        nonlocal was, falls
        for names, frames in steps:
            buttons = sum(MENU[name] for name in names.split("+"))
            for _ in range(frames):
                machine.run(buttons)
                now = machine.ram
                falls += now["lives"] + 1 == was["lives"] and not was["playing"]
                falls += now.get("demo", 0) > was.get("demo", 0)
                out = not was["playing"] and not now["playing"]
                falls += bool(began) and out and now[began] != was[began]
                started = now["playing"] and not was["playing"]
                # A few hundred points: enemies that run into the idle ship.
                # The `first` stage may count as one, as in `Start`.
                cleared = stages_cleared(was, now) and now["stage"] > first
                paid = points_gained(was, now) > 1000 or cleared
                if paid or lost_a_life(was, now):
                    raise HarnessError(f"a new game pays: {was}, then {now}")
                was = now
                if start and started:
                    return True
        return False

    run(leave, start=False)
    demos = falls  # before the first launch of the new game, which may take a ship off too
    started = any(run(pick, start=True) for _ in range(5))
    run([["", 300]], start=False)
    begun = was["playing"] and not was["game_over"]
    if not (started and begun and (was["stage"], was["lives"]) == (first, ships)):
        raise HarnessError(f"no new game: {was}")
    return demos


def second_stage(machine: Machine, held: dict, inputs: Iterator[int]) -> Game:
    """Plays the `held` run to 1200 frames into the second stage, then takes the hold off."""
    machine.reset()
    game = Game(machine.ram, machine.torn, machine.every)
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
    tally = Tally(machine.game_id, game, machine.between)
    for frame in play(machine, inputs, []):
        game.step(frame, machine.ram)
        tally.step(frame)
        if game.before["game_over"]:
            return frame
        game.check(frame, frame < 60000, game.before)
    raise AssertionError("random play never ends")


def continued(machine: Machine, entry: dict, times: int = 3) -> list[dict[str, int]]:
    """The variables after each of `times` continues in a row, the first in the second stage. A
    person's recording has the frames in between, so none may pay the cleared stages again
    (but where `restaged` says `stage` is 0 on a screen in between)."""
    held = entry["held"]
    inputs = machine.random_play(held["seed"], held.get("tap", 0.0))
    game = second_stage(machine, held, inputs)
    found = []
    for _ in range(times):
        frame = to_game_over(machine, game, inputs)
        scripted(machine, machine.config.continue_inputs, pays=entry.get("restaged", False))
        ram = machine.ram
        back = ram["playing"] == 1 and not ram["game_over"] and not ram["cleared"]
        game.check(frame, back and ram["stage"] == game.before["stage"], ram)
        found.append({name: ram[name] for name in ("lives", "score", "stage")})
        game = Game(ram, machine.torn, machine.every)
    return found


def last_ship(machine: Machine, entry: dict) -> None:
    """Leaves the ship in play as the last one, but where `lives` counts a list of flags
    (`*_down`). The table's losses say whether `lives` counts the one in play."""
    if len(entry["games"][0]["losses"]) == 1:
        return  # one ship a credit
    variables = raw_variables(machine.game_id)
    counted = entry["games"][0]["losses"][-2][1]
    if "lives" in variables:
        machine.write(variables["lives"]["offset"], counted)
    elif "ships" in variables:  # a sum that takes a lost ship off before the game does
        ram = machine.ram
        machine.write(variables["ships"]["offset"], counted + ram["ships"] - ram["lives"])
    elif "reserve" in variables:  # a sum with the ship in play as a term of its own
        machine.write(variables["reserve"]["offset"], 0)
    elif not re.search(r"_down\b", str(raw_config(machine.game_id)["ram"]["lives"])):
        raise HarnessError(f"{machine.game_id}: no count of ships to write")
    # A list with a flag for each lost ship stays as it is, and the game goes on until all are lost:
    # Batrider resets in the continue if one it didn't lose itself is marked.


def continue_near(
    machine: Machine, entry: dict, states: dict[int, bytes | None]
) -> list[list[int | str]]:
    """Loses the last ship from each of `boundary_frames` and runs the continue script: late stages
    with their high scores, bosses, and the scenes between stages. Returns how much higher `stage`
    is after it, "refused" if the game isn't back in play with a credit's ships, or "ending" if it
    comes first. All but 0 and "ending" has to be in the entry's `odd`."""
    ships = entry["continued"][0]["lives"]
    found: list[list[int | str]] = []
    for frames in boundary_frames(entry):
        found.append([])
        for start in frames:
            machine.core.unserialize(states[start])
            let_go(machine, entry["held"])
            last_ship(machine, entry)
            ram = machine.ram
            game = Game(ram, machine.torn, machine.every)
            tally = Tally(machine.game_id, game, machine.between)
            for frame in play(machine, itertools.islice(machine.random_play(start), 60000), []):
                was, ram = ram, machine.ram
                if ram["cleared"]:
                    break
                try:
                    game.step(frame, ram)
                    tally.step(frame)
                except HarnessError as error:
                    raise HarnessError(f"from frame {start} of the held game, {error}") from error
                if ram["game_over"]:
                    break
            if ram["cleared"]:
                if ram["lives"] < was["lives"] or ram["game_over"] > was["game_over"]:
                    raise HarnessError(f"the clear loses the last ship: {was} -> {ram}")
                if "pays" in entry["held"]:
                    paid_out(machine, entry["held"]["pays"], ram, start)
                found[-1].append("ending")
                continue
            if not ram["game_over"]:
                raise HarnessError(f"from frame {start} of the held game: no GAME OVER")
            if not stays_over(machine):
                raise HarnessError(f"from frame {start} of the held game: GAME OVER goes at once")
            machine.core.run_inputs(machine.config.continue_inputs)
            now = machine.ram
            back = now["playing"] and not now["game_over"] and not now["cleared"]
            if now["playing"] and now["cleared"]:  # a course that ends under GAME OVER
                found[-1].append("ending")
                continue
            right = back and now["lives"] == ships
            result = now["stage"] - ram["stage"] if right else "refused"
            if result != 0 and result not in entry.get("odd", []):
                raise HarnessError(f"from frame {start} of the held game, {result}: {ram} -> {now}")
            found[-1].append(result)
    return found


# The scroll against the picture

# Every how many frames of the whole game two pictures are compared, and how far apart they are: a
# slow layer moves a pixel in 8 frames.
LOOK, APART = 50, 8

# How far the background is looked for, down and to the sides, in pixels.
DOWN_BY, ACROSS = range(-2, 49), range(-8, 9)

# Frames a fight goes on for before a ship is lost in it (`fight_lost`).
INTO_FIGHT = 400

# Frames after `boss` turns 1 at which the WARNING is on the picture, in every fight alike, unless
# the table says others (`sign_at`).
SIGN = 36


def shift(before: np.ndarray, after: np.ndarray, points: int = 3000) -> int | None:
    """How many rows down the background went between two upright pictures, or None where no one
    shift explains them (bombs, flashes, layers at several speeds). Takes the pixels of `before`
    that differ from the ones above and beside them, and finds the shift at which most of them have
    the same color in `after`: at least 40%, and a tenth more of them than at any shift with
    another number of rows. Knows nothing of the RAM."""
    old, new = (picture.astype(np.int64) @ (1 << 16, 1 << 8, 1) for picture in (before, after))
    top, bottom, side = 40, old.shape[0] - 24, -ACROSS[0]
    detail = np.zeros(old.shape, bool)
    detail[1:, 1:] = (old[1:, 1:] != old[:-1, 1:]) & (old[1:, 1:] != old[1:, :-1])
    rows, columns = np.nonzero(detail[top : bottom - DOWN_BY[-1], side:-side])
    if len(rows) < 500:
        return None
    chosen = np.linspace(0, len(rows) - 1, min(points, len(rows))).astype(int)
    rows, columns = rows[chosen] + top, columns[chosen] + side
    colors = old[rows, columns]
    found = {
        down: max(float((new[rows + down, columns + x] == colors).mean()) for x in ACROSS)
        for down in DOWN_BY
    }
    best, second = sorted(found, key=found.__getitem__, reverse=True)[:2]
    if found[best] < 0.4 or found[best] < found[second] + 0.1:
        return None
    return best


def shared(pictures: list[np.ndarray]) -> int:
    """How many pixels, away from the HUD at the top and bottom, are the same in all pictures."""
    first, *others = (picture[40:280] for picture in pictures)
    return int(np.all([(first == other).all(axis=2) for other in others], axis=0).sum())


def scrolling(machine: Machine, entry: dict, save: dict[int, bytes] | None = None) -> dict:
    """The `held` game again, `scroll` and `boss` against its pictures. Returns

    - `fights`: for each time `boss` turns 1, its frame, the frame it turns 0, and the share of the
      readable pairs of pictures in which the background moved between them, in percent;
    - `sign`: the pixels all the fights share `SIGN` frames after their start, or the table's
      `sign_at` (`shared`). Over other ground each time, only the game's WARNING leaves many: few
      if `boss` starts later than the sign lasts;
    - `moves`: outside the fights, the pairs `scroll` changed between, as [the picture moved, it
      stood, it can't be read], and `stands`, those it stayed the same in, likewise;
    - `steps`: outside the fights, the steps of 4 frames `scroll` changed in and those it didn't.

    `save` gets a savestate `INTO_FIGHT` frames into each fight."""
    held = entry["held"]
    machine.reset()
    before = machine.ram
    fights, pairs = [], {"moves": [0, 0, 0], "stands": [0, 0, 0]}
    steps, inside, signs = [0, 0], [0, 0], []
    first = step = (before["scroll"], before["boss"])
    old = machine.picture
    inputs = machine.random_play(held["seed"], held.get("tap", 0.0))
    for frame in play(machine, inputs, [tuple(hold) for hold in held["hold"]]):
        ram = machine.ram
        if ram["boss"] and ram["scroll"]:
            raise HarnessError(f"frame {frame}: `scroll` isn't 0 in a fight: {ram}")
        if ram["boss"] > before["boss"]:
            fights.append([frame, 0, 0])
            inside = [0, 0]
        if ram["boss"] < before["boss"]:
            fights[-1][1:] = frame, round(100 * inside[0] / max(sum(inside), 1))
        if fights and frame == fights[-1][0] + entry.get("sign_at", SIGN):
            signs.append(machine.picture)
        if save is not None and fights and frame == fights[-1][0] + INTO_FIGHT:
            save[frame] = machine.core.serialize()
        before = ram
        if ram["cleared"]:
            break
        now = (ram["scroll"], ram["boss"])
        if frame % 4 == 0:
            if not (now[1] or step[1]):
                steps[now[0] == step[0]] += 1
            step = now
        if frame % LOOK == LOOK - APART:
            first, old = now, machine.picture
        if frame % LOOK == 0 and first[1] == now[1]:
            moved = shift(old, machine.picture)
            if now[1]:
                if moved is not None:
                    inside[moved == 0] += 1
            else:
                kind = "stands" if first[0] == now[0] else "moves"
                pairs[kind][2 if moved is None else int(moved == 0)] += 1
    return {"fights": fights, "sign": shared(signs), **pairs, "steps": steps}


def fight_lost(machine: Machine, entry: dict, states: dict[int, bytes]) -> list[int]:
    """From `INTO_FIGHT` frames into each fight, the last ship is lost: `boss` stays 1 to GAME OVER
    and through the continue script, and without a coin it is 0 as soon as `playing` is. Returns
    how many frames after the savestate the ship is lost."""
    found = []
    for start, state in states.items():
        machine.core.unserialize(state)
        let_go(machine, entry["held"])
        last_ship(machine, entry)
        for frame in play(machine, itertools.islice(machine.random_play(start), 5000), []):
            ram = machine.ram
            if not ram["boss"]:
                raise HarnessError(f"{frame} frames after frame {start}, no `boss`: {ram}")
            if ram["game_over"]:
                break
        if not ram["game_over"]:
            raise HarnessError(f"from frame {start} of the held game: no GAME OVER")
        found.append(frame)
        over = machine.core.serialize()
        for buttons, frames in machine.config.continue_inputs:
            for _ in range(frames):
                machine.run(buttons)
                if machine.ram["boss"] != 1:
                    raise HarnessError(f"from frame {start}, a continue ends `boss`: {machine.ram}")
        if not machine.ram["playing"] or machine.ram["game_over"]:
            raise HarnessError(f"from frame {start}: no continue: {machine.ram}")
        machine.core.unserialize(over)
        for _ in range(3000):
            machine.run(0)
            ram = machine.ram
            if ram["boss"] and not ram["playing"]:
                raise HarnessError(f"from frame {start}, `boss` outlives the game: {ram}")
        if ram["playing"] and ram["boss"]:
            raise HarnessError(f"from frame {start}: CONTINUE? never ends: {ram}")
    return found


def follows_ship(machine: Machine, frames: int = 600) -> int:
    """How many of the first `frames` of an episode `scroll` differs on between a ship held to the
    left and one held to the right, whose pictures differ."""
    machine.reset()
    state, runs, pictures = machine.core.serialize(), [], []
    for direction in (LEFT, RIGHT):
        machine.core.unserialize(state)
        runs.append([])
        for _ in range(frames):
            machine.run(direction)
            runs[-1].append(machine.ram["scroll"])
        pictures.append(machine.picture)
    if (pictures[0] == pictures[1]).all() or len(set(runs[0])) < 2:
        raise HarnessError("the ship doesn't answer, or `scroll` never moves")
    return sum(left != right for left, right in zip(*runs, strict=True))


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
    """Whether `machine.start` after `wait` idle frames at GAME OVER brings back the game, in the
    same stage. In the first stage a new game looks the same."""
    machine.core.unserialize(state)
    stage = machine.ram["stage"]
    machine.core.run_inputs([(0, wait), *machine.start, (0, after)])
    ram = machine.ram
    return ram["playing"] == 1 and ram["game_over"] == 0 and ram["stage"] == stage


# Search scripts


def raw_config(game_id: str) -> dict:
    """The game's config. A variable with an `address` gets the `offset` it has in the work RAM,
    the first region of the table's `map`."""
    config = tomllib.loads((GAMES_DIR / game_id / "game.toml").read_text(encoding="utf-8"))
    for variable in config.get("ram", {}).values():
        if "address" in variable:
            variable["offset"] = variable["address"] - table()[game_id]["map"][0][0]
    return config


def address(regions: list[tuple[int, int]], position: int) -> int:
    """The address of a byte of `Machine.searched`, or its offset in `system_ram` without a map."""
    for start, size in regions:
        if position < size:
            return start + position
        position -= size
    return position


def raw_variables(game_id: str) -> dict[str, dict]:
    """The config's variables with bytes of their own, the first name of each place only, but
    for those the table says no script can find (`unsearched`)."""
    skipped = table().get(game_id, {}).get("unsearched", [])
    seen, out = set(), {}
    for name, variable in raw_config(game_id)["ram"].items():
        if name in skipped or "sum" in variable or "mask" in variable or variable["offset"] in seen:
            continue
        seen.add(variable["offset"])
        out[name] = variable
    return out


def view(variable: dict) -> str:
    """The search view that reads the variable; a single digit is a plain byte."""
    encoding, size = variable["encoding"].removeprefix("s"), variable["size"]
    if (encoding, size) == ("digits", 1):
        return "le1"
    return f"{encoding}{size}" + "-swap16" * variable.get("swap16", False)


def viewed(dump: np.ndarray, variable: dict) -> np.ndarray:
    """The number `view` reads at every offset of `dump` (frames x offsets); -1 where it isn't
    BCD, which a search drops, or where the view doesn't start: past the end, or at an odd offset
    with `swap16`."""
    size, swap = variable["size"], variable.get("swap16", False)
    bcd = variable["encoding"] == "bcd"
    starts = np.arange(0, dump.shape[1] - size + 1, 2 if swap else 1)
    total, good = np.zeros((len(dump), len(starts)), np.int64), True
    for index in range(size):
        byte = dump[:, starts + (index ^ 1 if swap else index)].astype(np.int64)
        good &= (byte >> 4 < 10) & (byte & 15 < 10) if bcd else True
        value, base = (byte - 6 * (byte >> 4), 100) if bcd else (byte, 256)
        low_first = variable["encoding"].removeprefix("s") == "le"
        total += value * base ** (index if low_first else size - 1 - index)
    out = np.full(dump.shape, -1, np.int64)
    out[:, starts] = np.where(good, total, -1)
    return out


def moments(entry: dict) -> dict[str, list[int]]:
    """The frames whose savestates the search scripts may load, by run: those the test plays."""
    lost = [frame for frame, *_ in entry["games"][0]["losses"]]
    # In the scene after a stage, which may last only a frame or 16, and in the next stage.
    ends = [frame + after for frame in entry["held"]["stages"] for after in (0, 5, 400)]
    last = tested_until(entry) or entry["held"]["cleared"]
    held = {*range(500, last, max(500, last // 40)), *(f for f in ends if f < last)}
    return {
        "play": sorted({*range(100, lost[-1], 150), *lost}),
        "held": sorted({*held, last}),
        "demo": list(range(400, entry["demo"]["frames"], 400)),
    }


def save_moments(machine: Machine, entry: dict, wanted: dict[str, list[int]]) -> dict[str, bytes]:
    """The savestates of `wanted` frames, by name (`play-100`), from the entry's runs."""
    saved: dict[str, bytes] = {}
    machine.reset()
    frames = wanted.get("play", [])
    if frames:
        inputs = machine.random_play(entry["games"][0]["seed"], tap=0.1)
        for frame in play(machine, itertools.islice(inputs, max(frames)), []):
            if frame in frames:
                saved[f"play-{frame}"] = machine.core.serialize()
    if frames := wanted.get("held", []):
        machine.reset()
        hold = entry["held"]
        inputs = itertools.islice(
            machine.random_play(hold["seed"], hold.get("tap", 0.0)), max(frames)
        )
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
        works[name] = machine.searched()
    names = list(works)
    dump = np.array([works[name] for name in names])
    directory = GAMES_DIR / game_id / "searches"
    directory.mkdir(exist_ok=True)
    left = {}
    for name, variable in raw_variables(game_id).items():
        if variable["size"] not in (1, 2, 4):
            raise HarnessError(f"no search view reads the {variable['size']} bytes of `{name}`")
        numbers = viewed(dump, variable)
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
        left[name] = [address(machine.map, int(at)) for at in np.flatnonzero(alive)]
        place = address(machine.map, variable["offset"])
        lines = [
            f"# Finds `{name}` ({place:#x}) again, by its value in savestates of the",
            "# runs tests/test_pce_ram.py makes (`play-`: random play, `held-`: the ship kept",
            "# alive, `demo-`: power-on without input; the number is the frame). Written by",
            "# scripts/pce_ram.py searches.",
            f'space = "{"memory_map" if machine.map else "system_ram"}"',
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
        inputs = itertools.repeat(0) if args.idle else machine.random_play(args.seed, tap=args.tap)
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
    # A 68000's memory on FBNeo is host-endian words: `swap16` reads these.
    swapped = dump[:, np.arange(dump.shape[1] // 2 * 2) ^ 1]
    for offset, name, scale in match(swapped, values):
        if offset % 2 == 0 and "1 bytes" not in name:
            print(f"{offset:#06x}  {name}, swap16" + (f", times {scale}" if scale > 1 else ""))


def show_steps(args: argparse.Namespace) -> None:
    dump = np.load(args.out.with_suffix(".npz"))["work"]
    moves = np.count_nonzero(dump[1:] != dump[:-1], axis=0)
    falls = np.count_nonzero(dump[1:] < dump[:-1], axis=0)
    chosen = args.offsets or [
        int(offset)
        for offset in np.flatnonzero((moves >= args.least) & (moves <= args.most))
        if not args.rising or falls[offset] <= 1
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
    inputs = list(itertools.islice(machine.random_play(args.seed, tap=0.1), args.lost + 110))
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
    for frame in play(
        machine, itertools.islice(machine.random_play(args.seed), args.frames), args.hold
    ):
        if frame % args.every:
            continue
        state, both, works = machine.core.serialize(), [], []
        for pressed in (0, BUTTONS[args.button]):
            machine.core.unserialize(state)
            machine.core.run_inputs([(machine.shot | pressed, 4), (machine.shot, args.after)])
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


def ship(machine: Machine, args: argparse.Namespace) -> None:
    """The 16-bit words that hold the ship's x or y: from moments of random play, they go one way
    with one direction of the d-pad, the other way with the other, and not with the other two."""
    machine.reset()
    moved = {"x": [], "y": []}
    inputs = itertools.islice(machine.random_play(args.seed), args.frames)
    for frame in play(machine, inputs, args.hold):
        if frame % args.every:
            continue
        state, words = machine.core.serialize(), {}
        for direction in (LEFT, RIGHT, UP, DOWN):
            machine.core.unserialize(state)
            machine.run(direction, 12)
            work = machine.core.memory(2)
            words[direction] = np.frombuffer(work, args.words, len(work) // 2).astype(int)
        machine.core.unserialize(state)
        across, along = (
            (words[one] - words[other] + 0x8000) % 0x10000 - 0x8000
            for one, other in ((RIGHT, LEFT), (DOWN, UP))
        )
        moved["x"].append(np.where(along == 0, across, 0))
        moved["y"].append(np.where(across == 0, along, 0))
    for name, found in moved.items():
        gaps = np.array(found)
        for sign in (1, -1):
            # At the screen's edge the ship moves one way only, or not at all.
            right = (gaps * sign >= 0).all(axis=0) & (np.median(gaps * sign, axis=0) >= 4)
            for word in np.flatnonzero(right & (np.abs(gaps).max(axis=0) < 64 * 256)):
                gap = int(np.median(gaps[:, word]))
                print(f"{name} {word * 2:#06x}: {gap} apart after 12 frames each way")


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
            to_game_over(
                machine, Game(machine.ram, machine.torn, machine.every), machine.random_play(start)
            )
            state = machine.core.serialize()
            if number == 2:
                continue_timing(machine, state, args.longest, "stage 2")
            else:
                answer = continue_answer(machine, state, first + 30)
                print(f"continue, stage {number}: the ship answers {answer} frames later")
    # The other choice (without a coin, the countdown's end): the title and its demo after a game,
    # where `playing` has to be 0 again.
    machine.core.unserialize(over)
    if machine.start == [(RUN, 8)]:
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
    it. Returns the first frame Run counts from. Only a later stage than the first shows when the
    presses begin to start a new game instead."""
    found = [wait for wait in range(20, longest, 20) if takes_run(machine, over, wait)]
    if not found:
        print(f"{where}: no press within {longest} frames of GAME OVER brings back a game")
        return None
    near = range(max(1, found[0] - 20), found[0] + 1)
    first = next(wait for wait in near if takes_run(machine, over, wait))
    gaps = [b for a, b in itertools.pairwise(found) if b - a > 20]
    answer = continue_answer(machine, over, first + 30)
    print(f"continue, {where}: the presses count {first} to {found[-1]} frames after GAME OVER,")
    print(f"  gaps at {gaps}; the ship answers {answer} frames after the last")
    return first


def continue_answer(machine: Machine, over: bytes, wait: int) -> int | None:
    """The frames from `machine.start`, after `wait` idle ones, to the ship's first answer."""
    machine.core.unserialize(over)
    machine.core.run_inputs([(0, wait), *machine.start])
    return first_answer(machine, machine.core.serialize(), 1500)


def losses(machine: Machine, args: argparse.Namespace) -> None:
    """`--after` frames after each lost ship, in random games one after another."""
    pictures = []
    for seed in itertools.count(args.seed):
        machine.reset()
        game, due, listed = Game(machine.ram, machine.torn, machine.every), [], []
        for frame in play(machine, machine.random_play(seed, tap=0.1), []):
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
    set by hand stays: comments, `unsearched`, `odd`, the settings of `held` and `demo`. It plays
    the whole game even if the test doesn't (`tested`)."""
    entry = {key: value for key, value in table()[game_id].items() if key != "tested"}
    held, settings = entry["held"], entry["demo"]
    kept = {key: held[key] for key in HELD if key in held}
    games = [random_game(machine, seed) for seed in range(1, args.games + 1)]
    measured = ["games = [", *(f"  {inline(game)}," for game in games), "]"]
    again = continued(machine, entry) if machine.config.continue_inputs else []
    if again:
        measured.append(f"continued = [{', '.join(map(inline, again))}]")
    if "hud" in entry:
        shown = screen(machine, {"hud": entry["hud"], "games": games})
        measured.append(f"screen = {inline(shown)}")
    if "choices" in entry:
        measured += ["choices = [", *choices(machine, entry | {"continued": again}), "]"]
    whole = held_game(machine, held, {})
    paid = whole.pop("points")
    if "points" in entry and entry["points"][0] != paid:
        print(f"`points` of the held game are {paid} now: run `points` again", file=sys.stderr)
    entry |= {"games": games, "continued": again, "held": kept | whole}
    measured.append(f"held = {inline(entry['held'])}")
    states: dict[int, bytes | None] = dict.fromkeys(itertools.chain(*boundary_frames(entry)))
    held_game(machine, held, states)
    measured.append(f"near = {lose_near(machine, entry, states)}")
    if again:
        measured.append(f"near_continued = {continue_near(machine, entry, states)}")
    measured.append(f"demo = {inline(settings | {'falls': demo(machine, settings)})}")
    if "scroll" in raw_config(game_id)["ram"] and "boss" in raw_config(game_id)["ram"]:
        fights: dict[int, bytes] = {}
        measured.append(f"scrolling = {inline(scrolling(machine, entry, fights))}")
        measured.append(f"fight_lost = {fight_lost(machine, entry, fights)}")
    text = TABLE.read_text(encoding="utf-8")
    TABLE.write_text(replaced(text, game_id, measured), encoding="utf-8", newline="\n")
    print("\n".join(measured))


def choices(machine: Machine, entry: dict) -> list[str]:
    """The lines of the entry's `choices`, each played anew (`chosen_game`)."""
    lines = []
    for choice in entry["choices"]:
        kept = {key: choice[key] for key in CHOICE if key in choice}
        found = chosen_game(machine, entry, kept)
        print(f"{choice['what']}: {found}", file=sys.stderr, flush=True)
        written = {key: toml(value) for key, value in (kept | found).items()}
        lines.append(f"  {inline(written)},")
    return lines


def toml(value: object) -> str:
    """A string, number, list or table as TOML on one line."""
    if isinstance(value, dict):
        return inline({key: toml(part) for key, part in value.items()})
    return json.dumps(value)


def show_points(machine: Machine, game_id: str, args: argparse.Namespace) -> None:
    """Plays the entry's whole game with `--games` seeds, from its own on, and writes what each
    stage paid to the table. Prints the weight that makes a typical stage's points 1."""
    held = table()[game_id]["held"]
    rows = []
    for seed in range(held["seed"], held["seed"] + args.games):
        rows.append(held_game(machine, held | {"seed": seed}, {})["points"])
        print(f"seed {seed}: {rows[-1]}", flush=True)
    text = TABLE.read_text(encoding="utf-8")
    text = replaced(text, game_id, [f"points = {rows}"], "points")
    TABLE.write_text(text, encoding="utf-8", newline="\n")
    middle = statistics.median(itertools.chain(*rows))
    print(f"median {middle:.0f} points a stage: a weight of {1 / middle:.2g}")


MEASURED = "continued|screen|held|near|near_continued|demo|scrolling|fight_lost"


def replaced(text: str, game_id: str, measured: list[str], names: str = MEASURED) -> str:
    """The table's `text` with `measured` in place of the entry's lines of `names`, and of its
    `games` and `choices` with `pin`'s."""
    before, header, rest = text.partition(f"[{game_id}]\n")
    end = rest.find("\n[")
    entry, after = (rest, "") if end < 0 else (rest[:end], rest[end:])
    if names == MEASURED:
        entry = re.sub(r"^(games|choices) = \[\n(  .*\n)*\]\n", "", entry, flags=re.MULTILINE)
    entry = re.sub(rf"^({names}) = .*\n?", "", entry, flags=re.MULTILINE)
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
    flying = command("ship", out=False)
    flying.add_argument("--frames", type=int, default=2400)
    flying.add_argument("--every", type=int, default=120)
    flying.add_argument("--words", choices=("<i2", ">i2"), default="<i2", help="byte order")
    clocking = command("timing", out=False)
    clocking.add_argument("--longest", type=int, default=2000)
    clocking.add_argument("--down", type=int, default=1, help="presses to the menu's way out")
    clocking.add_argument("--demo", type=int, default=12000, help="frames watched after a game")
    losing = command("losses", out=True)
    losing.add_argument("--count", type=int, default=12)
    losing.add_argument("--after", type=int, default=150)
    command("searches", out=False)
    command("pin", out=False).add_argument("--games", type=int, default=5)
    command("points", out=False).add_argument("--games", type=int, default=3)
    return top


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    readers = {"match": show_match, "steps": show_steps, "flags": show_flags}
    if args.command in readers:
        readers[args.command](args)
        return 0
    rom_dir = args.rom_dir or _native.rom_dir()
    try:
        config = _native.GameConfig.load(GAMES_DIR / args.game / "game.toml")
        content = config.find_content(rom_dir) if rom_dir else None
        if content is None:
            raise HarnessError(f"{config.content_file} isn't in {rom_dir} (--rom-dir)")
        core_path = args.data_dir / "cores" / _native.library_file(config.core, cores.TARGET)
        with Machine(args.game, content, core_path) as machine:
            if args.command == "pin":
                pin(machine, args.game, args)
            elif args.command == "points":
                show_points(machine, args.game, args)
            elif args.command == "searches":
                for name, offsets in write_searches(machine, args.game, table()[args.game]).items():
                    print(name, *(f"{offset:#x}" for offset in offsets))
            else:
                run = {"look": look, "armour": armour, "button": button, "ship": ship}
                run |= {"timing": timing, "losses": losses}
                run[args.command](machine, args)
    except HarnessError as error:
        print(f"pce_ram: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
