"""Super Aleste's last boss (games/super-aleste/README.md): the whole game of tests/test_pce_ram.py
stops before AREA 12 (`tested`). Skips without the ROM or the pinned core, as on CI
(docs/testing.md)."""

import importlib.util
from collections.abc import Iterator
from pathlib import Path

ROOT = Path(__file__).parent.parent
spec = importlib.util.spec_from_file_location("pce_ram", ROOT / "scripts" / "pce_ram.py")
pce_ram = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pce_ram)

GAME = "super-aleste"
# The shield, and the ship back at mid-height now and then. More often, as in the table, it has less
# room, and no play was seen to have the flash.
HOLD = [(0xBE0, 100, 20), (0x881, 130, 20)]
FLASH, WHITE = 0x2B4, 51  # the white flash of the last boss's fall, and of one of its two skulls
LAST = 11  # `stage` in AREA 12


def test_a_flash_in_the_last_fight_is_no_clear(rom, core):
    """A whole protected game whose last fight has a flash that looks like the boss's fall, hundreds
    of frames before it, and AREA 12 of that game twice more, where the flash comes early too:
    `cleared` turns 1 only at the fall, which the game pays for right after. Most plays have no such
    flash, so the seeds are chosen for it. Takes about three minutes."""
    machine = pce_ram.Machine(GAME, rom(GAME), core(GAME))
    pays = pce_ram.table()[GAME]["held"]["pays"]

    def fight(play: Iterator[int]) -> tuple[int, int]:
        """Plays AREA 12 to `cleared` and the points after it: the frames of the flash and of it."""
        flash = 0
        for frame in pce_ram.play(machine, play, HOLD):
            ram = machine.ram
            assert ram["playing"] and not ram["game_over"] and frame < 60000
            assert ram["stage"] == LAST + ram["cleared"]
            if machine.work[FLASH] == WHITE and not flash:
                flash = frame
            if ram["cleared"]:
                pce_ram.paid_out(machine, pays, ram, frame)
                return flash, frame

    try:
        machine.reset()
        play = machine.random_play(77, 0.1)
        for frame in pce_ram.play(machine, play, HOLD):
            assert not machine.ram["cleared"] and frame < 300000
            if machine.ram["stage"] == LAST:
                break
        start = machine.core.serialize()
        found = [fight(play)]
        for seed in (3, 10):
            machine.core.unserialize(start)
            found.append(fight(machine.random_play(seed, 0.1)))
        assert all(0 < flash < cleared - 100 for flash, cleared in found), found
    finally:
        machine.core.close()
