"""Credits (`RetroEnv(credits=...)`, docs/games.md "Credits"): one credit, continues fed at the
continue screen, the credit in ``info``, recordings and saved-state starts, on the test core,
where L takes a life a frame and select gives one (the "continue" refills the lives)."""

import tomllib
from pathlib import Path

import numpy as np
import pytest

from gtharness import _native
from gtharness.errors import ConfigError, HarnessError
from gtharness.record import Record, Replayer
from test_rewards import LIVES, act, config, retro_env

CONTINUE = '[{ press = ["select"], frames = 3 }, { press = [], frames = 1 }]'
CONTINUE_FRAMES = 4


def game(script: str | None = CONTINUE) -> _native.GameConfig:
    episode = 'episode = { terminate = "lives == 0" }'
    text = config()
    if script is not None:
        text = text.replace(
            episode, f'episode = {{ terminate = "lives == 0", continue = {script} }}'
        )
    return _native.GameConfig.parse(text, "credits")


def lose_all(env) -> tuple:
    """Steps with bomb held (a life a frame at frameskip 1) until the lives run out."""
    for _ in range(LIVES - 1):
        _, _, terminated, _, info = env.step(act(bomb=1))
        assert not terminated and info["ram"]["lives"] > 0
    return env.step(act(bomb=1))


def test_one_credit_ends_at_the_game_over(testcore_path: Path, tmp_path: Path):
    with retro_env(testcore_path, tmp_path, game()) as env:
        assert (env.credits, env.credit) == (1, 1)
        _, info = env.reset(seed=0)
        assert info["credit"] == 1
        _, _, terminated, _, info = lose_all(env)
        assert terminated and info["credit"] == 1 and info["ram"]["lives"] == 0


def test_continues_are_fed_until_the_last_credit(testcore_path: Path, tmp_path: Path):
    with retro_env(testcore_path, tmp_path, game(), credits=3) as env:
        _, info = env.reset(seed=0)
        start = info["episode_frame"]
        for credit in (2, 3):
            _, reward, terminated, truncated, info = lose_all(env)
            assert not (terminated or truncated)
            assert info["credit"] == env.credit == credit
            assert info["ram"]["lives"] == LIVES, "the continue's lives"
            # The reward covers the action's frame: the life lost, not the continue's refill.
            assert (reward, info["reward_terms"]) == (-2.0, {"life_loss": 1, "score": 0})
        assert info["episode_frame"] == start + 2 * (LIVES + CONTINUE_FRAMES)
        _, _, terminated, _, info = lose_all(env)
        assert terminated and info["credit"] == 3
        _, info = env.reset()
        assert info["credit"] == 1, "a reset starts on the first credit"


def test_no_credit_limit(testcore_path: Path, tmp_path: Path):
    with retro_env(testcore_path, tmp_path, game(), credits=None) as env:
        env.reset(seed=0)
        for credit in range(2, 7):
            _, _, terminated, _, info = lose_all(env)
            assert not terminated and info["credit"] == credit


def test_a_continue_needs_a_script_that_reaches_the_game(testcore_path: Path, tmp_path: Path):
    with pytest.raises(ConfigError, match=r"no episode\.continue script"):
        retro_env(testcore_path, tmp_path, game(None), credits=2).__enter__()
    for credits in (0, 1.0, True):
        with pytest.raises(ValueError, match="credits must be an integer"):
            retro_env(testcore_path, tmp_path, game(), credits=credits).__enter__()
    # A script that never gives a life back misses the continue screen.
    with retro_env(testcore_path, tmp_path, game("[{ press = [], frames = 2 }]"), credits=2) as env:
        env.reset(seed=0)
        with pytest.raises(HarnessError, match="misses the continue screen"):
            lose_all(env)


def test_the_cap_ends_the_episode_without_a_continue(testcore_path: Path, tmp_path: Path):
    # The reset's frame, then three steps: the third reaches the cap and the game over. A
    # continue would follow, so the game over isn't terminal: the cap truncates.
    with retro_env(testcore_path, tmp_path, game(), credits=2, max_episode_frames=4) as env:
        env.reset(seed=0)
        _, _, terminated, truncated, info = lose_all(env)
        assert (terminated, truncated, info["credit"]) == (False, True, 1)
    # On the last credit the game over is terminal, at the cap too.
    with retro_env(testcore_path, tmp_path, game(), credits=1, max_episode_frames=4) as env:
        env.reset(seed=0)
        _, _, terminated, truncated, info = lose_all(env)
        assert (terminated, truncated, info["credit"]) == (True, True, 1)


@pytest.mark.parametrize("room", [1, CONTINUE_FRAMES])
def test_a_continue_the_cap_would_cut_ends_the_episode(
    testcore_path: Path, tmp_path: Path, room: int
):
    """The game over ``room`` frames below the cap: a continue of CONTINUE_FRAMES would reach
    it, so the episode ends there, truncated (the time limit's end, not the game's), without
    spending a credit or passing the cap."""
    cap = 1 + LIVES + room
    with retro_env(testcore_path, tmp_path, game(), credits=2, max_episode_frames=cap) as env:
        start = env.reset(seed=0)[1]["episode_frame"]
        _, _, terminated, truncated, info = lose_all(env)
        assert (terminated, truncated, info["credit"]) == (False, True, 1)
        assert info["episode_frame"] == start + LIVES


def test_a_continue_with_play_left_before_the_cap(testcore_path: Path, tmp_path: Path):
    cap = 1 + LIVES + CONTINUE_FRAMES + 1
    with retro_env(testcore_path, tmp_path, game(), credits=2, max_episode_frames=cap) as env:
        start = env.reset(seed=0)[1]["episode_frame"]
        _, _, terminated, truncated, info = lose_all(env)
        assert (terminated, truncated, info["credit"]) == (False, False, 2)
        _, _, terminated, truncated, info = env.step(act())
        assert (terminated, truncated) == (False, True)
        assert info["episode_frame"] == start + cap - 1, "the cap counts the reset's frame"


def test_continues_are_recorded_and_replay(testcore_path: Path, tmp_path: Path):
    record = Record(
        directory=tmp_path / "recordings",
        recorder="scripted",
        player="unit test",
        license="CC0-1.0",
        checks_every=1,
    )
    with retro_env(
        testcore_path, tmp_path, game(), credits=3, record=record, game_id="credits"
    ) as env:
        env.reset(seed=0)
        env.step(act(shot=1))
        _, _, _, _, info = lose_all(env)
        assert info["credit"] == 2
        state = env.save_state()
        env.step(act(shot=1))
        last, *_ = env.step(act(shot=1))
        # A saved-state start on the second credit: its recording starts there.
        _, info = env.reset(options={"state": state, "credit": 2})
        assert info["credit"] == 2
        _, _, terminated, _, info = lose_all(env)
        assert not terminated and info["credit"] == 3
        _, _, terminated, _, _ = lose_all(env)
        assert terminated
    first, second = env.recordings

    def meta(path: Path) -> dict:
        replay = Replayer(path, testcore_path, None, tmp_path, 60, 80, None, 0, "area")
        try:
            observations = []
            while (step := replay.step()) is not None:
                observations.append(step[2])
            return tomllib.loads(replay.meta_toml) | {"last": observations[-1]}
        finally:
            replay.close()

    # The reset's frame, a shot, three lives: the continue starts at frame 5.
    one = meta(first)
    assert one["credit"] == {"start": 1, "continues": [1 + 1 + LIVES]}
    assert one["frames"] == 1 + 1 + LIVES + CONTINUE_FRAMES + 2
    np.testing.assert_array_equal(one["last"], last)
    two = meta(second)
    assert two["credit"] == {"start": 2, "continues": [1 + LIVES]}, "the last game over: none"


def test_a_credit_goes_with_a_state(testcore_path: Path, tmp_path: Path):
    with retro_env(testcore_path, tmp_path, game(), credits=2) as env:
        env.reset(seed=0)
        state = env.save_state()
        with pytest.raises(ValueError, match="goes with"):
            env.reset(options={"credit": 2})
        with pytest.raises(ValueError, match=r'needs options\["credit"\] under credits=2'):
            env.reset(options={"state": state})
        with pytest.raises(ValueError, match="past the env's 2 credits"):
            env.reset(options={"state": state, "credit": 3})
        with pytest.raises(ValueError, match="an integer >= 1"):
            env.reset(options={"state": state, "credit": 0})
        assert env.reset(options={"state": state, "credit": 2})[1]["credit"] == 2
        _, _, terminated, _, _ = lose_all(env)
        assert terminated, "the second credit was the last"


def test_a_state_s_credit_is_its_only_one_under_one_credit(testcore_path: Path, tmp_path: Path):
    with retro_env(testcore_path, tmp_path, game(), credits=1) as env:
        env.reset(seed=0)
        assert env.reset(options={"state": env.save_state()})[1]["credit"] == 1
