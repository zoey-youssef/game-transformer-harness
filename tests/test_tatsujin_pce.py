"""Tatsujin (PC Engine) past its ending (games/tatsujin-pce/README.md): the game starts over, and
`cleared` and `game_over` have to follow, since the players rewind by them (docs/human-play.md,
"Rewind"). Skips without the ROM or the pinned core, as on CI (docs/testing.md)."""

import importlib.util
from itertools import islice
from pathlib import Path

from gtharness.shards import ShardOptions, export_shards

ROOT = Path(__file__).parent.parent
spec = importlib.util.spec_from_file_location("pce_ram", ROOT / "scripts" / "pce_ram.py")
pce_ram = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pce_ram)

GAME = "tatsujin-pce"
SPARES, PROTECTED, HUNDREDS = 0x54, 0x57, 0x3C
BINARY = 208834  # the frame of the held game on which 0x57 and 0x25 make 0x7c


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


def test_a_digit_above_9_in_the_score(rom, core, tmp_path: Path):
    """In the second pass the game once adds points in binary, and a byte of the score isn't BCD
    until the next points. The score reads on, and a recording of it exports. Half a minute."""
    held = pce_ram.table()[GAME]["held"]
    hold = [tuple(held_byte) for held_byte in held["hold"]]
    library = core(GAME)
    machine = pce_ram.Machine(GAME, rom(GAME), library)
    recording = tmp_path / f"{GAME}.gthrec"
    try:
        machine.reset()
        play = list(islice(machine.random_play(held["seed"]), BINARY + 120))
        for _ in pce_ram.play(machine, iter(play[: BINARY - 60]), hold):
            pass
        machine.core.start_recording(
            recording, machine.config, GAME, None, "human", "player", "CC0-1.0", 60
        )
        scores, odd = [machine.ram["score"]], 0
        for buttons in play[BINARY - 60 :]:
            machine.core.step(1, buttons, 0.0)
            odd += machine.work[HUNDREDS] == 0x7C
            if (score := machine.ram["score"]) != scores[-1]:
                scores.append(score)
        machine.core.finish_recording()
    finally:
        machine.core.close()
    assert odd == 59
    assert scores == [1765750, 1768290, 1768390, 1768640]

    options = ShardOptions(
        obs_size=(16, 16),
        crop=None,
        orientation="game",
        frameskip=4,
        filter="all",
        chunk_samples=64,
        interpolation="area",
        maxpool=False,
        grayscale=False,
        sprites=False,
        sprite_masks=False,
    )
    (result,) = export_shards(
        [recording],
        tmp_path / "shards",
        library.parent.parent,
        options,
        jobs=1,
        rom_dir=rom(GAME).parent,
        core_path=library,
    )
    assert result.error is None
