"""Super Star Soldier's last boss (games/super-star-soldier-pce/README.md): its fall is the clear,
also where the game never shows its own. Skips without the ROM or the pinned core, as on CI
(docs/testing.md)."""

import importlib.util
import itertools
from collections.abc import Iterator
from pathlib import Path

import pytest

from gtharness.rewards import lost_a_life, points_gained, stages_cleared

ROOT = Path(__file__).parent.parent
spec = importlib.util.spec_from_file_location("pce_ram", ROOT / "scripts" / "pce_ram.py")
pce_ram = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pce_ram)

GAME = "super-star-soldier-pce"
SPARE, SHIELD = 0x6F, 0x6A
SLOTS, CLUSTER = range(0x90, 0xB8), 160  # the types of the game's objects; 0 is a free slot
LAST_PART, CORE = 544, 156  # `part` and `core` while the last boss is in its last form
FALL = 229612  # the frame of the held game with seed 2 on which the last boss falls


@pytest.fixture(scope="module")
def fight(rom, core):
    """The machine, the state 30 frames before the last boss falls in a game whose clear never
    comes, the state one frame before, and that frame's buttons. Takes about a minute."""
    machine = pce_ram.Machine(GAME, rom(GAME), core(GAME))
    hold = [tuple(held) for held in pce_ram.table()[GAME]["held"]["hold"]]
    buttons = list(itertools.islice(machine.random_play(2), FALL))
    machine.reset()
    before = b""
    for frame in pce_ram.play(machine, iter(buttons[:-1]), hold):
        assert not machine.ram["cleared"]
        if frame == FALL - 30:
            before = machine.core.serialize()
    yield machine, before, machine.core.serialize(), buttons[-1]
    machine.core.close()


def paid(machine, buttons: Iterator[int]) -> tuple[int, int]:
    """Plays them: the stages and the lost ships the reward counts."""
    stages = ships = 0
    was = machine.ram
    for pressed in buttons:
        machine.run(pressed)
        now = machine.ram
        stages += stages_cleared(was, now)
        ships += lost_a_life(was, now)
        was = now
    return stages, ships


def test_a_fall_with_no_free_slot_is_a_clear(fight):
    """The game's own clear never comes, and `cleared` stays 1."""
    machine, _, last, pressed = fight
    machine.core.unserialize(last)
    assert machine.ram["stage"] == 7
    assert paid(machine, [pressed]) == (1, 0)
    assert all(machine.work[slot] for slot in SLOTS)
    for _ in range(3):
        assert paid(machine, itertools.islice(machine.random_play(3), 500)) == (0, 0)
        ram = machine.ram
        assert (ram["cleared"], ram["stage"], ram["area"]) == (1, 8, 7)


def test_a_fall_with_free_slots_pays_once(fight):
    """Not again with the game's own clear, 523 frames later. The same fall, with three clusters
    taken off a frame before."""
    machine, _, last, pressed = fight
    machine.core.unserialize(last)
    for slot in [slot for slot in SLOTS if machine.work[slot] == CLUSTER][:3]:
        machine.write(slot, 0)
    assert paid(machine, [pressed]) == (1, 0)
    own = 0
    for frame in range(1, 701):
        assert paid(machine, [0]) == (0, 0)
        assert machine.ram["cleared"] == 1 and machine.ram["stage"] == 8
        own = own or (frame if machine.ram["area"] == 8 else 0)
    assert own == 523


def test_no_ship_is_lost_after_the_fall(fight):
    """Up to the game's own clear and beyond, without the shield: a recording that goes on pays
    nothing."""
    machine, _, last, pressed = fight
    for seed in range(10):
        machine.core.unserialize(last)
        machine.run(pressed)
        machine.write(SHIELD, 0)
        was = machine.ram
        assert paid(machine, itertools.islice(machine.random_play(seed), 700)) == (0, 0)
        now = machine.ram
        assert now["lives"] == was["lives"] and not now["game_over"]
        assert points_gained(was, now) == 0


def falls_with_the_ship(machine, before: bytes, spare: int) -> bool:
    """Plays on without the shield until the boss falls while the ship explodes. Whether it came."""
    for seed in range(40):
        machine.core.unserialize(before)
        machine.write(SPARE, spare)
        machine.write(SHIELD, 0)
        for pressed in itertools.islice(machine.random_play(seed), 70):
            machine.run(pressed)
            ram = machine.ram
            if ram["part"] == LAST_PART and ram["core"] != CORE:
                if ram["ship"] >= 5:
                    return True
                break
    return False


def test_the_last_ship_that_goes_down_with_the_boss_is_game_over(fight):
    """It gets no clear, and the continue pays nothing either."""
    machine, before, _, _ = fight
    assert falls_with_the_ship(machine, before, 0)
    assert paid(machine, [0] * 100) == (0, 1)
    assert machine.ram["game_over"] and not machine.ram["cleared"]
    script = [pressed for pressed, frames in machine.config.continue_inputs for _ in range(frames)]
    assert paid(machine, [*script, *[0] * 300]) == (0, 0)
    assert machine.ram["playing"] and machine.ram["stage"] == 7


def test_a_ship_that_goes_down_with_the_boss_plays_stage_8_again(fight):
    """With ships left: nothing is cleared in the whole second pass, until the boss falls once more.
    Takes about half a minute."""
    machine, before, _, _ = fight
    assert falls_with_the_ship(machine, before, 2)
    assert paid(machine, [0] * 200) == (0, 1)
    parts = {machine.ram["part"]}
    was = machine.ram
    for _ in pce_ram.play(
        machine, itertools.islice(machine.random_play(4, 0.1), 130000), [(SHIELD, 3, 20)]
    ):
        now = machine.ram
        parts.add(now["part"])
        assert not lost_a_life(was, now) and now["stage"] == 7 + now["cleared"], (was, now)
        if now["cleared"]:
            break
        was = now
    assert now["cleared"] and len(parts) > 100
    assert points_gained(was, now) >= 500000  # what the fall itself pays
