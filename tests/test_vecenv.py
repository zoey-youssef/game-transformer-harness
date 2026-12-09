"""`ProcessVecEnv` on the test core: the same results as the environments run one by one,
the three autoreset modes, batched infos, attributes, and processes that fail.

Every vector env is closed even when a test fails (`vec_env`), so no process outlives a test.
The test core scores once per frame its A button (the shot slot, flat action 1) is held
(docs/libretro.md, "Test core"); `tests/vecenv_support.py` holds the factories, which the
spawned processes import by name.
"""

import contextlib
import functools
import multiprocessing.connection
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import gymnasium as gym
import numpy as np
import pytest

from gtharness import vecenv
from gtharness._isolated import ChildError, IsolatedTimeout, ProcessDied
from gtharness.vecenv import ProcessVecEnv, peak_rss
from vecenv_support import (
    PRNG,
    SHOT,
    make_dying,
    make_env,
    make_failing,
    make_stalling,
    make_tagged,
)


@contextlib.contextmanager
def vec_env(
    fns: list[Callable[[], gym.Env[Any, Any]]],
    mode: str = "NextStep",
    copy: bool = True,
    spin_wait: float = 0.0,
) -> Iterator[ProcessVecEnv]:
    envs = ProcessVecEnv(fns, autoreset_mode=mode, copy=copy, spin_wait=spin_wait)
    try:
        yield envs
    finally:
        envs.close()


def fns(testcore_path: Path, count: int, **kwargs: Any) -> list[Callable[[], gym.Env[Any, Any]]]:
    return [functools.partial(make_env, testcore_path, **kwargs)] * count


def run_alone(testcore_path: Path, actions: np.ndarray, **kwargs: Any) -> list[tuple[Any, ...]]:
    """One environment in this process, stepped with ``actions`` and reset under NEXT_STEP's
    rule: a step after an episode's end resets instead, with reward 0."""
    env = make_env(testcore_path, **kwargs)
    try:
        obs, info = env.reset(seed=0)
        results = [(obs, 0.0, False, False, info["episode_frame"], info["ram"])]
        done = False
        for action in actions:
            if done:
                obs, info = env.reset()
                reward, terminated, truncated = 0.0, False, False
            else:
                obs, reward, terminated, truncated, info = env.step(int(action))
            done = terminated or truncated
            results.append((obs, reward, terminated, truncated, info["episode_frame"], info["ram"]))
        return results
    finally:
        env.close()


@pytest.mark.parametrize(
    ("spin_wait", "ends"),
    [(0.0, "terminate"), (0.01, "terminate"), (0.0, "truncate")],
    ids=["sleep", "spin", "truncate"],
)
def test_steps_match_each_environment_run_alone(testcore_path: Path, spin_wait: float, ends: str):
    rng = np.random.default_rng(0)
    actions = rng.integers(0, 4, (40, 3))
    actions[:, 0] = SHOT  # Environment 0 scores on every frame, so it ends episodes.
    if ends == "terminate":
        kwargs: dict[str, Any] = {"terminate_at": 6, "frameskip": 2}
    else:  # Every environment ends on the cap, every sixth step.
        kwargs = {"max_episode_frames": 11, "frameskip": 2}
    expected = [run_alone(testcore_path, actions[:, i], **kwargs) for i in range(3)]
    with vec_env(fns(testcore_path, 3, **kwargs), spin_wait=spin_wait) as envs:
        assert envs.num_envs == 3 and envs.metadata["autoreset_mode"].value == "NextStep"
        assert envs.single_observation_space.shape == (24, 32, 3)
        assert envs.observation_space.shape == (3, 24, 32, 3)
        assert isinstance(envs.action_space, gym.spaces.MultiDiscrete)
        obs, infos = envs.reset(seed=0)
        got = [(obs, np.zeros(3), np.zeros(3, bool), np.zeros(3, bool), infos)]
        for step in actions:
            *result, infos = envs.step(step)
            got.append((*result, infos))
    ended = 0
    for t, (obs, rewards, terminated, truncated, infos) in enumerate(got):
        assert obs.shape == (3, 24, 32, 3)
        assert infos["_episode_frame"].all() and infos["_ram"].all()
        assert infos["ram"]["_score"].all()
        assert infos["_credit"].all() and (infos["credit"] == 1).all()
        for i in range(3):
            e_obs, e_reward, e_term, e_trunc, e_frame, e_ram = expected[i][t]
            assert np.array_equal(obs[i], e_obs), (t, i)
            assert (rewards[i], terminated[i], truncated[i]) == (e_reward, e_term, e_trunc)
            assert infos["episode_frame"][i] == e_frame
            assert infos["ram"]["score"][i] == e_ram["score"]
        ended += int((terminated if ends == "terminate" else truncated)[0])
        if ends == "truncate":
            assert not terminated.any()
    assert ended >= 5, "environment 0 ended episodes, and the vector env reset it"
    assert infos["ram"]["score"].dtype == np.int64


def reset_frame_alone(testcore_path: Path, seed: int) -> int:
    """The ``episode_frame`` a reset with ``seed`` gives under a seeded no-op start."""
    env = make_env(testcore_path, noop_max=30)
    try:
        return int(env.reset(seed=seed)[1]["episode_frame"])
    finally:
        env.close()


def test_seeds_reach_each_environment(testcore_path: Path):
    # The no-op start's length depends on the seed, so episode_frame shows which seed each
    # environment got: seed + i for an integer, its own for a list.
    alone = {seed: reset_frame_alone(testcore_path, seed) for seed in range(10, 13)}
    assert len(set(alone.values())) == 3, "the seeds must tell the environments apart"
    with vec_env(fns(testcore_path, 3, noop_max=30)) as envs:
        _, infos = envs.reset(seed=10)
        assert list(infos["episode_frame"]) == [alone[10], alone[11], alone[12]]
        envs.step(np.array([SHOT] * 3))
        _, infos = envs.reset(seed=[12, None, 10])
        assert infos["episode_frame"][0] == alone[12] and infos["episode_frame"][2] == alone[10]
        _, infos = envs.reset(seed=11, options={"reset_mask": np.array([False, True, False])})
        assert infos["episode_frame"][1] == alone[12], "seed + i, also under a mask"
        with pytest.raises(ValueError, match="3 environments"):
            envs.reset(seed=[1, 2])


def test_seeded_resets_replay(testcore_path: Path):
    with vec_env(fns(testcore_path, 2)) as envs:
        first, _ = envs.reset(seed=[5, None])
        envs.step(np.array([SHOT, SHOT]))
        again, _ = envs.reset(seed=[5, 7])
        assert np.array_equal(first, again)


def test_same_step_returns_the_final_observation_on_truncation(testcore_path: Path):
    with vec_env(fns(testcore_path, 2, max_episode_frames=4), mode="SameStep") as envs:
        # The cap counts from the end of the reset script, episode_frame from the reset.
        reset_obs, reset_infos = envs.reset(seed=0)
        actions = np.array([SHOT, SHOT])
        for _ in range(2):
            _, _, _, truncated, infos = envs.step(actions)
            assert not truncated.any() and "final_obs" not in infos
        obs, _, terminated, truncated, infos = envs.step(actions)
        assert truncated.all() and not terminated.any()
        assert infos["_final_obs"].all()
        assert np.array_equal(obs, reset_obs), "already reset: the reset's observation"
        start = reset_infos["episode_frame"]
        assert list(infos["final_info"]["episode_frame"]) == list(start + 3)
        assert list(infos["episode_frame"]) == list(start)


def test_same_step_returns_the_final_observation_and_info(testcore_path: Path):
    with vec_env(fns(testcore_path, 2, terminate_at=3), mode="SameStep") as envs:
        reset_obs, _ = envs.reset(seed=0)
        actions = np.array([SHOT, 0])
        for _ in range(2):
            _, _, terminated, _, infos = envs.step(actions)
            assert not terminated.any() and "final_obs" not in infos
        obs, rewards, terminated, truncated, infos = envs.step(actions)
        assert list(terminated) == [True, False] and not truncated.any()
        assert rewards[0] == 1.0
        assert list(infos["_final_obs"]) == [True, False] and infos["final_obs"][1] is None
        assert not np.array_equal(infos["final_obs"][0], obs[0])
        assert np.array_equal(obs[0], reset_obs[0]), "already reset: the reset's observation"
        assert infos["final_info"]["ram"]["score"][0] == 3
        assert list(infos["final_info"]["_ram"]) == [True, False]
        assert infos["ram"]["score"][0] == 0, "the info is the reset's"
        # And it plays on: the next step scores again from the reset.
        _, rewards, terminated, _, _ = envs.step(actions)
        assert rewards[0] == 1.0 and not terminated.any()


def test_disabled_autoreset_resets_only_the_masked_envs(testcore_path: Path):
    with vec_env(fns(testcore_path, 2, terminate_at=2), mode="Disabled") as envs:
        envs.reset(seed=0)
        for _ in range(2):
            obs, _, terminated, _, _ = envs.step(np.array([SHOT, SHOT]))
        assert terminated.all()
        stepped = obs.copy()
        obs, infos = envs.reset(options={"reset_mask": np.array([True, False])})
        assert np.array_equal(obs[1], stepped[1]), "environment 1 kept its last observation"
        assert list(infos["_episode_frame"]) == [True, False]
        assert infos["episode_frame"][0] == 2 and infos["ram"]["score"][0] == 0
        for bad in (np.array([True]), np.array([0, 1]), np.array([False, False])):
            with pytest.raises(ValueError, match="reset_mask"):
                envs.reset(options={"reset_mask": bad})


def test_different_games_mask_the_ram_they_lack(testcore_path: Path):
    plain = functools.partial(make_env, testcore_path)
    with_prng = functools.partial(make_env, testcore_path, extra_ram=PRNG)
    with vec_env([plain, with_prng]) as envs:
        _, infos = envs.reset(seed=0)
        ram = infos["ram"]
        assert list(ram["_score"]) == [True, True] and list(ram["_prng"]) == [False, True]
        _, _, _, _, infos = envs.step(np.array([SHOT, SHOT]))
        assert list(infos["ram"]["score"]) == [1, 1]


def test_other_infos_cross_by_pickle(testcore_path: Path):
    with vec_env([functools.partial(make_tagged, testcore_path)] * 2) as envs:
        _, infos = envs.reset(seed=0)
        assert "tag" not in infos
        _, _, _, _, infos = envs.step(np.array([1, 3]))
        assert list(infos["tag"]) == ["step1", "step3"] and infos["_tag"].all()
        assert infos["ram"]["score"][0] == 1, "the RAM still comes through"
        assert set(infos) == {
            "tag",
            "_tag",
            "ram",
            "_ram",
            "episode_frame",
            "_episode_frame",
            "credit",
            "_credit",
        }


def test_copy_false_returns_the_shared_buffer(testcore_path: Path):
    with vec_env(fns(testcore_path, 2), copy=False) as envs:
        first, _ = envs.reset(seed=0)
        kept = first.copy()
        second, *_ = envs.step(np.array([0, 0]))
        assert second is first or np.shares_memory(first, second)
        assert not np.array_equal(first, kept), "the next step overwrote it"
    with vec_env(fns(testcore_path, 2), copy=True) as envs:
        first, _ = envs.reset(seed=0)
        kept = first.copy()
        envs.step(np.array([0, 0]))
        assert np.array_equal(first, kept)


def test_attributes_calls_and_their_errors(testcore_path: Path):
    with vec_env(fns(testcore_path, 2)) as envs:
        assert envs.get_attr("frameskip") == (1, 1)
        envs.set_attr("frameskip", [2, 3])
        assert envs.get_attr("frameskip") == (2, 3)
        envs.reset(seed=0)
        _, _, _, _, infos = envs.step(np.array([SHOT, SHOT]))
        assert list(infos["episode_frame"]) == [1 + 2 + 2, 1 + 3 + 3]
        assert all(isinstance(state, bytes) for state in envs.call("save_state"))
        with pytest.raises(ValueError, match="frameskip"):
            envs.set_attr("frameskip", 0)
        with pytest.raises(AttributeError):
            envs.get_attr("no_such_attribute")
        with pytest.raises(ValueError, match="3 values"):
            envs.set_attr("frameskip", [1, 2, 3])
        envs.step(np.array([0, 0]))  # Still usable.
        rss = envs.peak_rss()
        assert len(rss) == 2 and all(r > 10_000_000 for r in rss), "a process holds megabytes"
    assert peak_rss() > 10_000_000


def test_actions_are_checked(testcore_path: Path):
    with vec_env(fns(testcore_path, 2)) as envs:
        envs.reset(seed=0)
        for bad in (np.array([0]), np.array([0.0, 1.0]), np.array([0, 144]), np.array([-1, 0])):
            with pytest.raises(ValueError, match="actions"):
                envs.step(bad)
        with pytest.raises(RuntimeError, match="step_async"):
            envs.step_wait()
        envs.step_async(np.array([0, 0]))
        with pytest.raises(RuntimeError, match="in progress"):
            envs.step(np.array([0, 0]))
        envs.step_wait()


def test_mismatched_spaces_are_refused(testcore_path: Path):
    small = functools.partial(make_env, testcore_path, obs_size=(24, 32))
    large = functools.partial(make_env, testcore_path, obs_size=(48, 64))
    with pytest.raises(ValueError, match="environment 1's observation space"):
        ProcessVecEnv([small, large], autoreset_mode="NextStep", copy=True, spin_wait=0)
    with pytest.raises(ValueError, match="spin_wait"):
        ProcessVecEnv([small], autoreset_mode="NextStep", copy=True, spin_wait=-1)
    with pytest.raises(ValueError, match="empty"):
        ProcessVecEnv([], autoreset_mode="NextStep", copy=True, spin_wait=0)


def test_a_factory_error_is_raised_in_the_parent(testcore_path: Path):
    good = functools.partial(make_env, testcore_path)
    with pytest.raises(ValueError, match="no environment here"):
        ProcessVecEnv(
            [good, functools.partial(make_failing, testcore_path)],
            autoreset_mode="NextStep",
            copy=True,
            spin_wait=0,
        )


def test_a_process_that_dies_closes_the_vector_env(testcore_path: Path):
    envs = ProcessVecEnv(
        [functools.partial(make_dying, testcore_path)] * 2,
        autoreset_mode="NextStep",
        copy=True,
        spin_wait=0.01,  # A death seen while spinning.
    )
    try:
        envs.reset(seed=0)
        envs.step(np.array([0, 1]))
        with pytest.raises((ProcessDied, ChildError)):
            envs.step(np.array([0, 2]))
        assert envs.closed
        with pytest.raises(RuntimeError, match="closed"):
            envs.step(np.array([0, 0]))
    finally:
        envs.close()


def test_an_interrupted_step_closes_the_vector_env(
    testcore_path: Path, monkeypatch: pytest.MonkeyPatch
):
    # Left open, the next step would read this step's replies, one step behind for good.
    real_wait = multiprocessing.connection.wait
    interrupts = [KeyboardInterrupt()]

    def wait(*args: Any, **kwargs: Any) -> Any:
        if interrupts:
            raise interrupts.pop()
        return real_wait(*args, **kwargs)

    with vec_env(fns(testcore_path, 2)) as envs:
        envs.reset(seed=0)
        monkeypatch.setattr(multiprocessing.connection, "wait", wait)
        with pytest.raises(KeyboardInterrupt):
            envs.step(np.array([SHOT, SHOT]))
        assert envs.closed
        with pytest.raises(RuntimeError, match="closed"):
            envs.step(np.array([SHOT, SHOT]))


def test_step_wait_has_one_deadline(testcore_path: Path):
    # Replies 0.3 s apart: each within 0.5 s of the last, but not all within 0.5 s. A timeout
    # restarted per reply gets all three and doesn't raise; the bound is 4x for slow runners.
    stalls = [functools.partial(make_stalling, testcore_path, 0.3 * (i + 1)) for i in range(3)]
    with vec_env(stalls) as envs:
        envs.reset(seed=0)
        envs.step_async(np.array([3, 3, 3]))
        start = time.monotonic()
        with pytest.raises(IsolatedTimeout):
            envs.step_wait(timeout=0.5)
        assert time.monotonic() - start < 2.0
        assert envs.closed


def test_close_waits_for_every_process_at_once(
    testcore_path: Path, monkeypatch: pytest.MonkeyPatch
):
    # Ten processes hung in a step: one grace period for all, then killed (0.5 s; waiting
    # for each in turn, 5 s). The bound is 5x for slow runners.
    monkeypatch.setattr(vecenv, "EXIT_GRACE", 0.5)
    envs = ProcessVecEnv(
        [functools.partial(make_stalling, testcore_path, 60.0)] * 10,
        autoreset_mode="NextStep",
        copy=True,
        spin_wait=0,
    )
    envs.reset(seed=0)
    envs.step_async(np.full(10, 3))
    start = time.monotonic()
    envs.close()
    assert time.monotonic() - start < 2.5
    assert envs.closed


def test_gymnasium_vector_wrappers_run_on_it(testcore_path: Path):
    with vec_env(fns(testcore_path, 2, terminate_at=4)) as envs:
        wrapped = gym.wrappers.vector.RecordEpisodeStatistics(envs)
        wrapped.reset(seed=0)
        episodes = []
        for _ in range(10):
            *_, infos = wrapped.step(np.array([SHOT, 0]))
            if "episode" in infos:
                episodes.append((infos["_episode"].copy(), infos["episode"]["r"].copy()))
        assert episodes and all(list(mask) == [True, False] for mask, _ in episodes)
        assert all(returns[0] == 4.0 for _, returns in episodes)
