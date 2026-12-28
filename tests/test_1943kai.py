"""1943 Kai's ending without help (games/1943kai/README.md): the whole game of tests/pce_ram.toml
holds the byte that marks a round flown again, and here nothing does. Skips without the ROM or the
pinned core, as on CI (docs/testing.md)."""

import importlib.util
import math
from collections.abc import Iterator
from pathlib import Path

ROOT = Path(__file__).parent.parent
spec = importlib.util.spec_from_file_location("pce_ram", ROOT / "scripts" / "pce_ram.py")
pce_ram = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pce_ram)

GAME = "1943kai"
AGAIN = 0x551  # 1 while a round is flown a second time
LAST = 9  # `stage` in the last round
LEFT, RIGHT, UP, DOWN = 1 << 6, 1 << 7, 1 << 4, 1 << 5


def sweep(machine, phase: int) -> Iterator[int]:
    """Taps the shot from side to side in front of the ship."""
    frame = 0
    while True:
        x, y = machine.ram["x"], machine.ram["y"]
        aim = 112 + 70 * math.sin(frame / 90 + phase)
        across = RIGHT if x < aim - 3 else LEFT if x > aim + 3 else 0
        along = UP if y < 150 else DOWN if y > 170 else 0
        yield across | along | (machine.shot if frame % 2 == 0 else 0)
        frame += 1


def test_sinking_the_yamato_clears_the_game(rom, core):
    """A protected random game goes through the rounds, some ships sunk and some not, each frame by
    the rules of `pce_ram.Game`. Rounds whose ship got away are flown again in every other one, and
    `stage` rises after either. The Yamato gets away once from one plane and is sunk by another
    from the same frame: only then is `cleared` 1, and it stays while the ending runs."""
    machine = pce_ram.Machine(GAME, rom(GAME), core(GAME))
    try:
        hold = [tuple(hold) for hold in pce_ram.table()[GAME]["held"]["hold"] if hold[0] != AGAIN]
        machine.reset()
        game = pce_ram.Game(machine.ram)
        again, sunk, attack = set(), set(), 0
        play = pce_ram.random_play(2, 0.02, (2, 2), machine.shot, machine.other)
        for frame in pce_ram.play(machine, play, hold):
            ram = machine.ram
            game.step(frame, ram)
            if machine.work[AGAIN] and ram["outcome"] == 3:
                again.add(ram["stage"])
            if ram["outcome"] == 2:
                sunk.add(ram["stage"])
            assert not ram["cleared"] and not ram["game_over"] and frame < 150000
            if ram["stage"] == LAST and ram["outcome"] == 1:
                attack = attack or frame
                if frame == attack + 11:
                    break
        assert len(game.stages) == LAST and not game.losses
        assert again and again <= {0, 2, 4, 6, 8} and sunk
        start = machine.core.serialize()

        def attacked(phase: int) -> dict[str, int]:
            machine.core.unserialize(start)
            for frame in pce_ram.play(machine, sweep(machine, phase), hold):
                ram = machine.ram
                assert ram["cleared"] == (ram["outcome"] == 2)
                if ram["cleared"] or frame == 5500:
                    return ram

        away = attacked(0)
        assert (away["cleared"], away["outcome"], away["stage"]) == (0, 3, LAST)
        ram = attacked(3)
        assert ram["cleared"] == 1 and ram["stage"] == LAST and machine.work[AGAIN] == 0
        assert ram["game_over"] == 0 and machine.config.terminated(ram)
        for _ in range(700):
            machine.run(0)
            assert machine.ram["cleared"] == 1 and machine.ram["game_over"] == 0
    finally:
        machine.core.close()
