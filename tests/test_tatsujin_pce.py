"""Tatsujin (PC Engine) past its ending (games/tatsujin-pce/README.md): the game starts over, and
`cleared` and `game_over` have to follow, since the players rewind by them (docs/human-play.md,
"Rewind"). Skips without the ROM or the pinned core, as on CI (docs/testing.md)."""

import importlib.util
from itertools import islice
from pathlib import Path

ROOT = Path(__file__).parent.parent
spec = importlib.util.spec_from_file_location("pce_ram", ROOT / "scripts" / "pce_ram.py")
pce_ram = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pce_ram)

GAME = "tatsujin-pce"
SPARES, PROTECTED = 0x54, 0x57


def test_the_second_pass_is_a_game_again(rom, core):
    """The test's whole game of tests/test_pce_ram.py to its ending, and on with one ship in
    reserve: `cleared` holds until the second pass is launched. There the last ship in reserve is
    lost, and then the last one, a GAME OVER. A continue goes on in that pass, to another."""
    held = pce_ram.table()[GAME]["held"]
    hold = [tuple(held_byte) for held_byte in held["hold"]]
    machine = pce_ram.Machine(GAME, rom(GAME), core(GAME))

    def losses(play) -> list[tuple[int, int]]:
        """Plays to GAME OVER: (`lives`, `game_over`) after each ship lost, all in play."""
        found, before = [], machine.ram
        for buttons in islice(play, 20000):
            machine.run(buttons)
            ram = machine.ram
            if ram["lives"] < before["lives"] or ram["game_over"] > before["game_over"]:
                found.append((ram["lives"], ram["game_over"]))
                assert before["playing"] and not before["cleared"]
            if ram["game_over"]:
                break
            before = ram
        return found

    try:
        machine.reset()
        for frame in pce_ram.play(machine, machine.random_play(held["seed"]), hold):
            if machine.ram["cleared"]:
                break
            assert frame < held["cleared"]
        assert frame == held["cleared"]
        # As many as last: one more comes at the ending's end, and the launch takes it again.
        machine.write(SPARES, 1)
        for _ in range(3000):
            before = machine.ram
            machine.run(0)
            if not machine.ram["cleared"]:
                break
        ram = machine.ram
        assert before["cleared"] and ram["playing"] and not ram["game_over"]
        assert (ram["stage"], ram["lives"]) == (0, 1)
        machine.write(PROTECTED, 0)
        assert losses(machine.random_play(7, 0.1)) == [(0, 0), (0, 1)]

        for buttons, frames in machine.config.continue_inputs:
            for _ in range(frames):
                machine.run(buttons)
        ram = machine.ram
        assert ram["playing"] and not ram["game_over"] and not ram["cleared"] and ram["lives"] == 2
        assert losses(machine.random_play(9, 0.1)) == [(1, 0), (0, 0), (0, 1)]
    finally:
        machine.core.close()
