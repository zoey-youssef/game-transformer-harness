"""ESP Ra.De. with another character (games/esprade/README.md): the whole game of
tests/pce_ram.toml takes the first, whose stages come in the order of their numbers. Skips without
the ROM or the pinned core, as on CI (docs/testing.md)."""

import importlib.util
import itertools
from pathlib import Path

import pytest

from gtharness.rewards import stages_cleared

ROOT = Path(__file__).parent.parent
spec = importlib.util.spec_from_file_location("pce_ram", ROOT / "scripts" / "pce_ram.py")
pce_ram = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pce_ram)

GAME = "esprade"


@pytest.mark.parametrize("character", [1, 2])
def test_stages_count_up_whatever_the_character(rom, core, character: int):
    """A protected random game from power-on, each frame of the menus included, with the d-pad
    pressed right `character` times on the select: `stage` is 0 before the game and goes up by one
    six times, to the ending."""
    machine = pce_ram.Machine(GAME, rom(GAME), core(GAME))
    try:
        machine.power_on()
        script = machine.config.reset_inputs
        pick = next(i for i, (buttons, _) in enumerate(script) if buttons == pce_ram.II)
        move = [(pce_ram.RIGHT, 6), (0, 20)] * character
        menus = [b for b, n in [*script[:pick], *move, *script[pick:]] for _ in range(n)]
        hold = [tuple(hold) for hold in pce_ram.table()[GAME]["held"]["hold"]]
        stages, before = [], machine.ram
        for buttons in menus:
            machine.run(buttons)
            stages.append(stages_cleared(before, machine.ram))
            before = machine.ram
        assert before["playing"] and not any(stages) and before["stage"] == 0
        inputs = itertools.islice(machine.random_play(11, 0.1), 200000)
        for _ in pce_ram.play(machine, inputs, hold):
            stages.append(stages_cleared(before, machine.ram))
            before = machine.ram
            if before["cleared"]:
                break
        assert before["cleared"] and before["stage"] == 6
        assert [paid for paid in stages if paid] == [1] * 6
    finally:
        machine.core.close()
