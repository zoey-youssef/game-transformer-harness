"""Samurai Aces: how far a stage has come, its bosses and the scroll, read from the RAM as
games/samuraia/README.md, "The stage's script and the bosses" says, on the pinned core and the
user's ROM: whole games with and without shots and with other pilots, ships lost, a continue and a
GAME OVER at every boss, and the attract demo. The other variables are in tests/pce_ram.toml. Skips
without the ROM or the core, as on CI (docs/testing.md)."""

import importlib.util
import itertools
from collections import Counter
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).parent.parent
spec = importlib.util.spec_from_file_location("pce_ram", ROOT / "scripts" / "pce_ram.py")
pce_ram = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pce_ram)

# README's table: each stage's script, as its first address, the step at which its boss comes, and
# its last address. For the first two frames of a stage it stands before the first, as low as where
# the script before it in the ROM ends. A loop is three of the first four, in any order, and then
# the others.
SCRIPTS = {
    "A": (0x2825E, 0x28760, 0x28788),
    "B": (0x28AE8, 0x28D70, 0x28D78),
    "C": (0x27ED8, 0x28222, 0x28222),
    "H": (0x287D2, 0x28A6A, 0x28A6A),
    "D": (0x28DC0, 0x29140, 0x29140),
    "E": (0x29182, 0x29378, 0x29378),
    "F": (0x293DE, 0x29574, 0x29592),
    "G": (0x295CE, 0x2978A, 0x2978A),
}
EARLY = "ABCH"
# The scripts only bosses run: all stages' but one on either side of the sixth stage's middle boss.
BOSSES = ((0x48F42, 0x532AE), (0x54588, 0x5824C))
# The two last forms of the last boss; a game has one of them.
LAST_FORMS = ((0x56C66, 0x57B0C), (0x57B76, 0x5824C))
OBJECTS, SIZE, SCRIPT = 0x18000, 0x100, 0x60
LIVES, BOMBS = 0x1B04, 0x1BDE
LOOP, STAGES = 7, 14
# Where H's boss is down its wreck falls for up to this long before `boss_down`.
WRECK = 130


def running(work: np.ndarray) -> np.ndarray:
    """The address of the script in each of the 128 object slots."""
    slots = work[OBJECTS : OBJECTS + 128 * SIZE].reshape(128, SIZE)[:, SCRIPT : SCRIPT + 4]
    words = slots.copy().view("<u2").astype(np.int64)
    return words[:, 0] << 16 | words[:, 1]


def script(at: np.ndarray) -> int:
    """The address the stage's own script has come to, 0 between two stages."""
    found = at[(at >= 0x27E94) & (at <= 0x2978A)]
    assert len(found) <= 1, [hex(address) for address in found]
    return int(found[0]) if len(found) else 0


def within(at: np.ndarray, *bounds: tuple[int, int]) -> bool:
    return any(((at >= first) & (at <= last)).any() for first, last in bounds)


def boss(work: np.ndarray, ram: dict[str, int]) -> bool:
    """README's reading of "a boss is on screen": nothing remembered from other frames."""
    return bool(ram["playing"]) and not ram["boss_down"] and within(running(work), *BOSSES)


@pytest.fixture
def machine(rom, core):
    loaded = pce_ram.Machine("samuraia", rom("samuraia"), core("samuraia"))
    loaded.fire = (2, 6)
    yield loaded
    loaded.core.close()


def launch(machine, pilot: int) -> None:
    """The reset script from power-on, with the select screen's cursor moved to another pilot."""
    machine.power_on()
    for buttons, frames in machine.config.reset_inputs:
        if buttons == pce_ram.MENU["b"]:
            for _ in range(pilot):
                machine.run(pce_ram.MENU["right"], 4)
                machine.run(0, 10)
        machine.run(buttons, frames)
    assert machine.ram["playing"] and machine.ram["lives"] == 3


def whole_game(machine, inputs, stages: int, bombs: bool) -> dict:
    """Plays `inputs` with the ships filled up (and the bombs) through that many stages. Holds on
    every frame: one object runs the stage's script, which never goes back; the boss comes at its
    step, and is there until `boss_down`. Returns each stage's script and fight, a savestate 300
    frames into each fight, which last forms came, and how the picture moved with the layers."""
    names, fights, states = "", [], []
    forms, moves, before, was, on, up = set(), Counter(), None, 0, 0, 0
    for frame, buttons in enumerate(inputs, 1):
        if machine.work[LIVES] < 3:
            machine.write(LIVES, 3)
        if bombs and machine.work[BOMBS] < 2:
            machine.write(BOMBS, 3)
        machine.run(buttons)
        work, ram = machine.work, machine.ram
        at = running(work)
        if not script(at):
            up = frame  # between two stages
        address, flag = script(at), boss(work, ram)
        if ram["cleared"] or ram["stage"] >= stages:
            break
        assert frame < 200_000
        if address and len(names) == ram["stage"] and frame - up > 2:
            names += next(n for n, (low, _, last) in SCRIPTS.items() if low <= address <= last)
            was = 0
        if address and len(names) == ram["stage"] + 1:
            assert max(was, SCRIPTS[names[-1]][0]) <= address <= SCRIPTS[names[-1]][2], (
                frame,
                names,
                hex(address),
            )
            was = address
        if flag and not on:
            assert was == SCRIPTS[names[-1]][1] and len(fights) == ram["stage"], (
                frame,
                names,
                hex(was),
            )
            on, off = frame, 0
        elif on and ram["boss_down"]:
            assert not off or (names[-1] == "H" and frame - off <= WRECK), (frame, names)
            fights.append((on, frame))
            on = 0
        elif on:
            off = 0 if flag else off or frame
        if on and frame == on + 300:
            states.append(machine.core.serialize())
        if on and names[-1] == "G":
            forms |= {i for i, bounds in enumerate(LAST_FORMS) if within(at, bounds)}
        if frame % 60 == 0:
            before = (machine.picture, ram)
        elif frame % 60 == 4 and before and ram["mode"] == before[1]["mode"] == 1:
            shifted = pce_ram.shift(before[0], machine.picture)
            layers = [ram[name] - before[1][name] for name in ("scroll", "scroll_back")]
            if shifted:
                moves["right" if shifted in layers else "wrong"] += 1
    assert len(names) == len(fights) == stages, (names, fights)
    for loop in (names[:LOOP], names[LOOP:]):
        assert not loop or (len(set(loop[:3]) & set(EARLY)) == 3 and loop[3:] == "DEFG"), names
    return {"names": names, "fights": fights, "states": states, "forms": forms, "moves": moves}


def test_every_boss_through_both_loops_lost_ships_a_continue_and_a_game_over(machine):
    """A whole game of random play: 14 bosses, and the picture moves as one of the two layers says.
    Then the last ships lost in each fight, a continue, and the countdown without one."""
    machine.reset()
    found = whole_game(machine, machine.random_play(1, tap=0.1), STAGES, bombs=False)
    assert found["names"] == "ABCDEFGHACDEFG"
    moves = found["moves"]
    assert moves["right"] > 0.95 * moves.total() and moves.total() > 1000, moves
    assert len(found["states"]) == STAGES
    for stage, state in enumerate(found["states"]):
        lose_at(machine, stage, state)


def lose_at(machine, stage: int, state: bytes) -> None:
    """From a fight: the flag stays on through a lost ship and GAME OVER, in the next credit's play,
    and also when it's read from a savestate alone. Without a coin it goes off as the countdown
    ends, and doesn't come back."""
    machine.core.unserialize(state)
    assert boss(machine.work, machine.ram), stage
    machine.write(LIVES, 2)
    lives = [2]
    for buttons in itertools.islice(machine.random_play(3), 9000):
        machine.run(buttons)
        assert boss(machine.work, machine.ram), stage
        if machine.ram["lives"] != lives[-1]:
            lives.append(machine.ram["lives"])
        if machine.ram["game_over"]:
            break
    assert lives == [2, 1, 0], stage
    over = machine.core.serialize()
    for buttons, frames in machine.config.continue_inputs:
        for _ in range(frames):
            machine.run(buttons)
            assert boss(machine.work, machine.ram), stage
    ram = machine.ram
    assert ram["lives"] == 3 and ram["stage"] == stage and not ram["game_over"]

    machine.core.unserialize(over)
    flags = []
    for _ in range(3000):
        machine.run(0)
        flags.append(boss(machine.work, machine.ram))
    assert 940 <= flags.index(False) <= 980 and not any(flags[980:]), stage


@pytest.mark.parametrize(
    ("pilot", "seed", "tap", "names", "form"),
    [
        (1, 41, 0.03, "ACHDEFG", 1),
        (3, 23, 0.3, "ABHDEFG", 0),
        (4, 24, 0.3, "CBADEFG", 0),
        (5, 25, 0.3, "BHCDEFG", 0),
    ],
)
def test_other_pilots_orders_and_fast_kills(machine, pilot, seed, tap, names, form):
    """A loop by another pilot, with many bombs, refilled, and with few: other orders of the early
    stages, short fights, and both last forms of the last boss."""
    launch(machine, pilot)
    found = whole_game(machine, machine.random_play(seed, tap=tap), LOOP, bombs=tap > 0.1)
    assert (found["names"], found["forms"]) == (names, {form})


def test_every_boss_goes_by_itself(machine):
    """A loop without a shot or a bomb: each boss falls or leaves after a while, `stage` goes up all
    the same, and no point is paid."""
    machine.reset()
    moves = pce_ram.MENU["a"] | pce_ram.MENU["b"]
    inputs = (buttons & ~moves for buttons in machine.random_play(3))
    found = whole_game(machine, inputs, LOOP, bombs=False)
    assert machine.ram["score"] == 0
    lengths = {
        name: off - on for name, (on, off) in zip(found["names"], found["fights"], strict=True)
    }
    assert {name: lengths[name] for name in "ADEF"} == {"A": 3720, "D": 3896, "E": 4409, "F": 3791}
    assert max(lengths.values()) < 10_000, lengths


def test_no_boss_outside_a_game(machine):
    """In the attract demo a boss's objects run, and only `playing` keeps the flag off there, from
    power-on and through the reset script."""
    machine.power_on()
    demo = 0
    for _ in range(12000):
        machine.run(0)
        assert not boss(machine.work, machine.ram)
        demo += within(running(machine.work), *BOSSES)
    assert demo > 500
    machine.power_on()
    for buttons, frames in machine.config.reset_inputs:
        for _ in range(frames):
            machine.run(buttons)
            assert not boss(machine.work, machine.ram)
