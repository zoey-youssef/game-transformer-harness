"""games/batsugun and games/batsugunsp (Toaplan's two GP9001 chips on FBNeo; the Special Version
is a clone inside batsugun.zip, content.in_parent) on the real core and the user's ROM: their
recordings replay in a fresh process, a savestate loads alike whatever the process ran before
(docs/performance.md, "FBNeo and savestates"), the reset ends where the ship first answers and
the buttons do what game.toml says.

Skips without the ROM or the pinned core, as on CI (docs/testing.md)."""

from collections.abc import Callable, Iterator
from pathlib import Path

import numpy as np
import pytest

from gtharness import _native
from gtharness.env import GAMES_DIR

GAMES = ["batsugun", "batsugunsp"]
# The upright picture's own size (height, width), so frames compare unresized.
OBS = (320, 240)
# Steps with no button held after the state, before the whole savestates are compared.
SETTLED_STEPS = 15
# RetroPad bits (RETRO_DEVICE_ID_JOYPAD_*).
B, Y, RIGHT, A = 1 << 0, 1 << 1, 1 << 7, 1 << 8


def load(
    config: _native.GameConfig, content: Path, library: Path, options: dict[str, str]
) -> _native.Core:
    """The game's core with these core options, showing the upright picture unresized."""
    return _native.Core(
        library,
        content,
        library.parent.parent / "system",
        options,
        config.settle_frames,
        *OBS,
        config.crop,
        config.orientation,
        "area",
        False,
        False,
    )


@pytest.fixture(params=GAMES)
def game(request, rom, core) -> Iterator[tuple[str, _native.Core]]:
    """The game's id and its core, one frame before the reset script's end."""
    game_id = request.param
    config = _native.GameConfig.load(GAMES_DIR / game_id / "game.toml")
    loaded = load(config, rom(game_id), core(game_id), config.core_options)
    try:
        *steps, (buttons, frames) = config.reset_inputs
        loaded.run_inputs([*steps, (buttons, frames - 1)])
        yield game_id, loaded
    finally:
        loaded.close()


def frame_after(core: _native.Core, state: bytes, inputs: list[tuple[int, int]]) -> np.ndarray:
    """The frame shown after ``inputs``, (frames, buttons) each, from ``state``."""
    core.unserialize(state)
    for frames, buttons in inputs:
        frame = core.step(frames, buttons, 0.0)
    return frame.copy()


@pytest.mark.parametrize("game_id", GAMES)
def test_recordings_replay_and_states_load_alike_in_a_fresh_process(game_id, replay_and_cold_load):
    load = replay_and_cold_load(game_id, obs=OBS, settle_frames=1, settled_steps=SETTLED_STEPS)
    # Why settling stays on: unsettled, a fresh process shows another first frame (FBNeo dupes
    # it, and the driver draws with the palette of the frame before: docs/games.md).
    assert not np.array_equal(load.fresh_first_unsettled, load.warm_first)


@pytest.mark.parametrize("game_id", GAMES)
def test_a_recording_of_play_replays_in_a_fresh_process(
    game_id, play_replays: Callable[[str], None]
):
    play_replays(game_id)


@pytest.mark.parametrize("game_id", GAMES)
def test_the_region_is_not_the_cores_default(game_id, rom, core):
    # The boot notice names the region: Japan's (game.toml), not Korea's. A core ignores an
    # option it doesn't know, so a wrong key or value would show the same notice twice.
    config = _native.GameConfig.load(GAMES_DIR / game_id / "game.toml")
    assert config.core_options == {f"fbneo-dipswitch-{game_id}-Region": "Japan"}
    notices = []
    for options in (config.core_options, {}):
        loaded = load(config, rom(game_id), core(game_id), options)
        try:
            notices.append(loaded.step(300, 0, 0.0).copy())
        finally:
            loaded.close()
    assert notices[1].any(), "the notice is up"
    assert not np.array_equal(*notices)


def test_the_reset_ends_where_the_ship_first_answers(game):
    _, core = game
    early = core.serialize()
    core.step(1, 0, 0.0)
    end = core.serialize()
    for state, answers in [(early, False), (end, True)]:
        pressed = frame_after(core, state, [(1, RIGHT), (3, 0)])
        idle = frame_after(core, state, [(4, 0)])
        assert np.array_equal(pressed, idle) != answers


def test_the_buttons(game):
    game_id, core = game
    core.step(1, 0, 0.0)
    state = core.serialize()

    def acts(buttons: int, held: int, then: int) -> bool:
        """Whether holding ``buttons`` for ``held`` frames shows ``then`` frames later."""
        idle = frame_after(core, state, [(held + then, 0)])
        inputs = [(held, buttons)] + ([(then, 0)] if then else [])
        return not np.array_equal(frame_after(core, state, inputs), idle)

    assert acts(B, 10, 0), "the shot"
    assert acts(A, 8, 30), "the bomb"
    # Two seconds on, the shot's burst is long gone, and only the Special Version's Y still fires.
    assert not acts(B, 120, 0)
    assert acts(Y, 120, 0) == (game_id == "batsugunsp")
