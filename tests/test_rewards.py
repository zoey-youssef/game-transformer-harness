"""Reward terms (`gtharness.rewards`, docs/games.md "Reward"), alone and through RetroEnv on the
test core: A scores a point a frame, select adds a life and L takes one (docs/libretro.md,
"Test core")."""

import contextlib
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from gtharness import _native
from gtharness.env import RetroEnv
from gtharness.errors import ConfigError
from gtharness.rewards import (
    GameReward,
    lost_a_life,
    points_gained,
    required_ram,
    score_delta,
    stages_cleared,
)

LIVES = 3


def config(weights: str = "stage_clear = 0.0\nlife_loss = -2.0\nscore = 0.5", ram: str = "") -> str:
    """The test core with A as shot and L as bomb (a life lost per frame held), a reset that
    gives 3 lives, and the score and lives."""
    return f"""
core = "gth_testcore"
settle_frames = 0
orientation = 0
content = {{ file = "none.gthc", size = 0, sha1 = "{"0" * 40}", crc32 = "00000000" }}
buttons = {{ a = "shot", l = "bomb" }}
reset = {{ script = [{{ press = ["select"], frames = {LIVES} }}, {{ press = [], frames = 1 }}] }}
episode = {{ terminate = "lives == 0" }}
reward = {{ {", ".join(weights.splitlines())} }}

[ram]
score = {{ memory = "system_ram", offset = 0, size = 4, encoding = "bcd" }}
lives = {{ memory = "system_ram", offset = 8, size = 1, encoding = "le" }}
{ram}
"""


def act(shot: int = 0, bomb: int = 0) -> dict[str, Any]:
    return {"direction": 0, "buttons": np.array([shot, bomb, 0, 0], dtype=np.int8)}


@contextlib.contextmanager
def retro_env(testcore_path: Path, tmp_path: Path, game: _native.GameConfig, **kwargs):
    options = {
        "core_path": testcore_path,
        "content_path": None,
        "system_dir": tmp_path,
        "frameskip": 1,
        "obs_size": (60, 80),
        "action_format": "dict",
        "reward": GameReward(game),
        "sticky_prob": 0.0,
        "max_episode_frames": None,
        "credits": 1,
        "noop_max": 0,
        "later_episodes": "reload",
        "maxpool": False,
        "grayscale": False,
        "reset_state": None,
    } | kwargs
    env = RetroEnv(game, **options)
    try:
        yield env
    finally:
        env.close()


@pytest.fixture
def game() -> _native.GameConfig:
    return _native.GameConfig.parse(config(), "rewards")


@pytest.fixture
def env(testcore_path: Path, tmp_path: Path, game: _native.GameConfig) -> Iterator[RetroEnv]:
    with retro_env(testcore_path, tmp_path, game) as env:
        yield env


def test_stage_clear_counts_increases_only():
    assert stages_cleared({"stage": 2}, {"stage": 3}) == 1
    assert stages_cleared({"stage": 2}, {"stage": 4}) == 2
    assert stages_cleared({"stage": 2}, {"stage": 2}) == 0
    assert stages_cleared({"stage": 5}, {"stage": 0}) == 0, "a new game resets it"


def test_life_loss_is_gth_plays_rule():
    assert lost_a_life({"lives": 3}, {"lives": 2}) == 1
    assert lost_a_life({"lives": 3}, {"lives": 1}) == 0, "a drop of one only"
    assert lost_a_life({"lives": 0}, {"lives": 3}) == 0, "a continue refilling lives"
    assert lost_a_life({"lives": 255}, {"lives": 0}) == 0, "power-on RAM cleared"
    assert lost_a_life({"game_over": 0}, {"game_over": 1}) == 1
    assert lost_a_life({"game_over": 1}, {"game_over": 1}) == 0
    assert lost_a_life({"game_over": 0xFF}, {"game_over": 1}) == 0
    both = {"lives": 1, "game_over": 0}
    assert lost_a_life(both, {"lives": 0, "game_over": 1}) == 1, "one loss, not two"
    # game_over first, then lives: the game had ended, so the drop isn't another loss.
    over = {"lives": 1, "game_over": 1}
    assert lost_a_life(both, over) + lost_a_life(over, {"lives": 0, "game_over": 1}) == 1
    # lives to 0, then game_over: two losses where lives counts the spares (Gunhed's last
    # spare, then its last ship).
    spent = {"lives": 0, "game_over": 0}
    assert lost_a_life(both, spent) + lost_a_life(spent, {"lives": 0, "game_over": 1}) == 2
    assert lost_a_life({"lives": 3, "playing": 1}, {"lives": 2, "playing": 0}) == 1
    assert lost_a_life({"lives": 3, "playing": 0}, {"lives": 2, "playing": 0}) == 0
    assert lost_a_life({"lives": 3, "playing": 255}, {"lives": 2, "playing": 1}) == 0


def test_score_counts_gains_and_detects_resets():
    assert points_gained({"score": 100}, {"score": 130}) == 30
    assert points_gained({"score": 100}, {"score": 100}) == 0
    assert points_gained({"score": 900}, {"score": 0}) == 0, "a reset to 0"
    assert points_gained({"score": 900}, {"score": 20}) == 20, "a reset, then 20 points"


def test_game_reward_weighs_the_terms(game: _native.GameConfig):
    reward = GameReward(game)
    assert reward.weights == {"stage_clear": 0.0, "life_loss": -2.0, "score": 0.5}
    assert set(required_ram(reward)) == {"lives", "score"}, "no stage variable, weight 0"
    terms = reward.terms({"lives": 3, "score": 10}, {"lives": 2, "score": 14})
    assert terms == {"life_loss": 1, "score": 4}, "stage_clear isn't counted without stage"
    assert reward.total(terms) == reward({"lives": 3, "score": 10}, {"lives": 2, "score": 14})
    assert reward.total(terms) == -2.0 + 2.0

    staged = _native.GameConfig.parse(
        config(ram='stage = { memory = "system_ram", offset = 9, size = 1, encoding = "le" }'),
        "staged",
    )
    assert GameReward(staged).terms(
        {"lives": 3, "score": 0, "stage": 0}, {"lives": 3, "score": 0, "stage": 1}
    ) == {"stage_clear": 1, "life_loss": 0, "score": 0}, "a weight of 0 still counts"


def test_game_reward_needs_the_reward_table():
    text = config().replace("reward = {", "# {")
    with pytest.raises(ConfigError, match=r"no \[reward\] table"):
        GameReward(_native.GameConfig.parse(text, "no reward"))


def test_env_reports_each_term(env: RetroEnv):
    _, info = env.reset(seed=0)
    assert info["ram"]["lives"] == LIVES
    assert info["reward_terms"] == {"life_loss": 0, "score": 0}
    _, reward, terminated, _, info = env.step(act(shot=1))
    assert (reward, info["reward_terms"]) == (0.5, {"life_loss": 0, "score": 1})
    _, reward, terminated, _, info = env.step(act(bomb=1))
    assert (reward, info["reward_terms"]) == (-2.0, {"life_loss": 1, "score": 0})
    assert not terminated, "a life lost isn't the end"
    env.frameskip = 2
    _, reward, terminated, _, info = env.step(act(shot=1, bomb=1))
    assert info["ram"]["lives"] == 0 and terminated
    assert info["reward_terms"] == {"life_loss": 0, "score": 2}, "two lives in one step: no rule"


def test_env_checks_a_game_rewards_variables(testcore_path: Path, tmp_path: Path, game):
    other = _native.GameConfig.parse(
        config(weights="stage_clear = 0.0\nlife_loss = 0.0\nscore = 1.0")
        .replace('lives = { memory = "system_ram", offset = 8, size = 1, encoding = "le" }', "")
        .replace("lives == 0", "score > 9"),
        "no lives",
    )
    needs = r"GameReward.* needs the RAM variables \['lives'\]"
    with (
        pytest.raises(ConfigError, match=needs),
        retro_env(testcore_path, tmp_path, other, reward=GameReward(game)),
    ):
        pass
    assert required_ram(score_delta) == ("score",)
