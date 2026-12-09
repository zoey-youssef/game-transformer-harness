"""Environment factories for tests/test_vecenv.py. `ProcessVecEnv` spawns its processes, so
each factory must be importable by name in a fresh interpreter: test files aren't (pytest
imports them with ``--import-mode=importlib``), modules in ``tests/`` are (``pythonpath``)."""

import os
import time
from pathlib import Path
from typing import Any

import gymnasium as gym

from gtharness import _native
from gtharness.env import RetroEnv
from gtharness.rewards import score_delta

SHOT = 1
"""The flat action holding the shot slot (A), which the test core scores on every frame."""


def config_toml(terminate_at: int, extra_ram: str = "") -> str:
    """The test core with A as shot, a one-frame reset script, and its score, ending the
    episode once the score reaches ``terminate_at``."""
    return f"""
core = "gth_testcore"
settle_frames = 0
orientation = 0
content = {{ file = "none.gthc", size = 0, sha1 = "{"0" * 40}", crc32 = "00000000" }}
buttons = {{ a = "shot", b = "bomb" }}
reset = {{ script = [{{ press = [], frames = 1 }}] }}
episode = {{ terminate = "score >= {terminate_at}" }}
[ram]
score = {{ memory = "system_ram", offset = 0, size = 4, encoding = "bcd" }}
{extra_ram}"""


PRNG = 'prng = { memory = "system_ram", offset = 4, size = 4, encoding = "le" }'
"""A second RAM variable, for environments whose variables differ."""


def make_env(
    core_path: str | os.PathLike[str],
    *,
    terminate_at: int = 1000,
    extra_ram: str = "",
    frameskip: int = 1,
    obs_size: tuple[int, int] = (24, 32),
    max_episode_frames: int | None = None,
    noop_max: int = 0,
) -> RetroEnv:
    """The test core's environment. Its frames don't depend on the seed; with ``noop_max``
    the no-op start does (its length, so ``info["episode_frame"]`` after a reset)."""
    config = _native.GameConfig.parse(config_toml(terminate_at, extra_ram), "vecenv test")
    return RetroEnv(
        config,
        core_path=core_path,
        content_path=None,
        system_dir=Path(core_path).parent,
        frameskip=frameskip,
        obs_size=obs_size,
        action_format="flat",
        reward=score_delta,
        reset_state=None,
        sticky_prob=0.0,
        max_episode_frames=max_episode_frames,
        credits=1,
        noop_max=noop_max,
        later_episodes="reload",
        maxpool=False,
        grayscale=False,
    )


class TaggedInfo(gym.Wrapper[Any, Any, Any, Any]):
    """Adds ``info["tag"]`` (a string, which shared memory doesn't carry) to every step."""

    def step(self, action: Any) -> Any:
        observation, reward, terminated, truncated, info = self.env.step(action)
        return observation, reward, terminated, truncated, {**info, "tag": f"step{action}"}


def make_tagged(core_path: str | os.PathLike[str]) -> gym.Env[Any, Any]:
    return TaggedInfo(make_env(core_path))


class DiesOnStep(gym.Wrapper[Any, Any, Any, Any]):
    """Ends its process without a word on action 2, as a crashing core would."""

    def step(self, action: Any) -> Any:
        if action == 2:
            os._exit(3)
        return self.env.step(action)


def make_dying(core_path: str | os.PathLike[str]) -> gym.Env[Any, Any]:
    return DiesOnStep(make_env(core_path))


def make_failing(core_path: str | os.PathLike[str]) -> gym.Env[Any, Any]:
    raise ValueError(f"no environment here ({Path(core_path).name})")


class StallsOnStep(gym.Wrapper[Any, Any, Any, Any]):
    """Sleeps ``delay`` seconds before stepping on action 3, as a slow or hung core would."""

    def __init__(self, env: gym.Env[Any, Any], delay: float) -> None:
        super().__init__(env)
        self.delay = delay

    def step(self, action: Any) -> Any:
        if action == 3:
            time.sleep(self.delay)
        return self.env.step(action)


def make_stalling(core_path: str | os.PathLike[str], delay: float) -> gym.Env[Any, Any]:
    return StallsOnStep(make_env(core_path), delay)
