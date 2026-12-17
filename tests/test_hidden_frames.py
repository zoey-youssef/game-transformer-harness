"""`RetroEnv`'s ``hide_unseen_frames`` (docs/libretro.md, "Hidden frames"): the same
observations, RAM, rewards and savestates with the frames nobody sees undrawn, on the test core
and, with the user's ROMs and the pinned cores, on every game in `gtharness.cores.HIDES_FRAMES`;
and refused for anything else."""

from pathlib import Path
from typing import Any

import numpy as np
import pytest

from gtharness import cores
from gtharness.env import GAMES_DIR, RetroEnv
from gtharness.rewards import no_reward
from record_support import record
from test_env import make

LISTED = sorted((core, game) for core, games in cores.HIDES_FRAMES.items() for game in games)
HIDE = {"hide_unseen_frames": True, "game_id": "testcore"}


@pytest.fixture
def listed(monkeypatch: pytest.MonkeyPatch) -> None:
    """The test core, listed."""
    monkeypatch.setitem(cores.HIDES_FRAMES, "gth_testcore", frozenset({"testcore"}))


def play(env: RetroEnv, steps: int) -> list[Any]:
    """What a policy and the next load would see of ``steps`` random steps."""
    rng = np.random.default_rng(5)
    seen: list[Any] = [env.reset(seed=3)[0].tobytes()]
    for i in range(steps):
        obs, reward, terminated, truncated, info = env.step(int(rng.integers(env.action_space.n)))
        seen.append((obs.tobytes(), reward, terminated, truncated, info["ram"], env.memory(2)))
        if i % 50 == 0:
            seen.append(env.save_state())
        if terminated or truncated:
            seen.append(env.reset()[0].tobytes())
    return seen


@pytest.mark.parametrize("maxpool", [False, True])
@pytest.mark.parametrize("frameskip", [1, 2, 4])
def test_a_step_is_the_same_and_draws_less(
    testcore_path: Path, tmp_path: Path, listed: None, frameskip: int, maxpool: bool
):
    runs, drawn = [], []
    for hide in (False, True):
        env = make(
            testcore_path,
            tmp_path,
            frameskip=frameskip,
            maxpool=maxpool,
            action_format="flat",
            sticky_prob=0.25,
            game_id="testcore",
            hide_unseen_frames=hide,
            # The last step of an episode is cut to 1 to 3 frames.
            max_episode_frames=99,
        )
        try:
            assert env.hide_unseen_frames is hide
            runs.append(play(env, 120))
            before = env.control("frames drawn")
            env.reset(seed=1)
            for _ in range(10):
                env.step(0)
            drawn.append(env.control("frames drawn") - before)
        finally:
            env.close()
    assert runs[0] == runs[1]
    # 11 steps, the reset's included.
    assert drawn[0] - drawn[1] == 11 * max(0, frameskip - (2 if maxpool else 1))


def test_maxpool_can_change_while_hiding(testcore_path: Path, tmp_path: Path, listed: None):
    seen = []
    for hide in (False, True):
        env = make(testcore_path, tmp_path, frameskip=4, **(HIDE | {"hide_unseen_frames": hide}))
        try:
            env.reset(seed=0)
            frames = []
            for i in range(12):
                env.maxpool = i % 4 < 2
                action = {"direction": i % 9, "buttons": np.array([i % 2, 0, 0, 0])}
                frames.append(env.step(action)[0])
            seen.append(np.stack(frames))
        finally:
            env.close()
    np.testing.assert_array_equal(*seen)


def test_hiding_is_off_and_refused_unless_listed(
    testcore_path: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    env = make(testcore_path, tmp_path)
    assert not env.hide_unseen_frames
    env.close()
    with pytest.raises(ValueError, match="testcore on gth_testcore isn't listed"):
        make(testcore_path, tmp_path, **HIDE)
    with pytest.raises(ValueError, match="hide_unseen_frames must be True or False"):
        make(testcore_path, tmp_path, hide_unseen_frames=1)
    monkeypatch.setitem(cores.HIDES_FRAMES, "gth_testcore", frozenset({"testcore"}))
    with pytest.raises(ValueError, match="None on gth_testcore isn't listed"):
        make(testcore_path, tmp_path, hide_unseen_frames=True)
    with pytest.raises(ValueError, match="every frame drawn"):
        make(testcore_path, tmp_path, record=record(tmp_path), **HIDE)


def test_a_recording_draws_every_frame(testcore_path: Path, tmp_path: Path, listed: None):
    """Below `RetroEnv`, which refuses both: the native recorder never hides."""
    env = make(testcore_path, tmp_path, frameskip=4, action_format="flat", **HIDE)
    try:
        env.reset(seed=0)
        env._start_recording(record(tmp_path))
        before = env.control("frames drawn")
        env.step(0)
        assert env.control("frames drawn") - before == 4
    finally:
        env.close()


def test_the_list_names_games_on_their_core():
    assert LISTED
    for core, game in LISTED:
        assert (GAMES_DIR / game / "game.toml").is_file()
        assert f'core = "{core}"' in (GAMES_DIR / game / "game.toml").read_text(encoding="utf-8")


@pytest.mark.parametrize("maxpool", [False, True])
@pytest.mark.parametrize(("core_name", "game_id"), LISTED)
def test_listed_games_look_and_play_the_same(
    rom, core, core_name: str, game_id: str, maxpool: bool
):
    content = rom(game_id)
    path = core(game_id)
    runs = []
    for hide in (False, True):
        env = RetroEnv.from_game(
            game_id,
            path.parent.parent,
            rom_dir=content.parent,
            frameskip=4,
            obs_size=(224, 320),
            action_format="flat",
            reward=no_reward,
            sticky_prob=0.25,
            max_episode_frames=4000,
            credits=1,
            noop_max=30,
            later_episodes="reload",
            maxpool=maxpool,
            grayscale=False,
            hide_unseen_frames=hide,
        )
        try:
            runs.append(play(env, 1500))
        finally:
            env.close()
    assert runs[0] == runs[1]
