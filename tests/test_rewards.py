"""Reward terms (`gtharness.rewards`, docs/games.md "Reward"), alone and through RetroEnv on the
test core: A scores a point a frame, select adds a life and L takes one (docs/libretro.md,
"Test core")."""

import contextlib
import itertools
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from gtharness import _native
from gtharness.env import RetroEnv
from gtharness.errors import ConfigError
from gtharness.rewards import (
    GameReward,
    SteadyScore,
    lost_a_life,
    points_gained,
    required_ram,
    score_delta,
    stages_cleared,
)
from gtharness.train import sample_rewards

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


DIPS = "stage_clear = 1.0\nlife_loss = -1.0\nscore = 0.5\nscore_can_dip = true"
STAGE = 'stage = { memory = "system_ram", offset = 9, size = 1, encoding = "le" }'


def reading(score: int, lives: int = 3, stage: int = 0) -> dict[str, int]:
    return {"score": score, "lives": lives, "stage": stage}


def paid(readings: list[dict[str, int]], weights: str = DIPS) -> list[dict[str, int]]:
    """Each step's terms over `readings`."""
    reward = GameReward(_native.GameConfig.parse(config(weights, STAGE), "dips"))
    steady = SteadyScore(reward)
    steady.start(readings[0])
    return [reward.terms(*steady.step(ram)) for ram in readings[1:]]


def points(*scores: int, weights: str = DIPS) -> list[int]:
    return [terms["score"] for terms in paid([reading(score) for score in scores], weights)]


def test_a_score_that_dips_for_a_step_is_paid_once():
    assert points(237900, 237010, 238010, 238020) == [0, 110, 10]
    assert points(99990, 0, 100000) == [0, 10], "a carry through every digit"
    assert points(99990, 90000, 100000) == [0, 10]
    assert points(500, 490, 500, 510) == [0, 0, 10], "back where it was"
    assert points(500, 490, 510, 505, 520) == [0, 10, 0, 10], "one dip after another"
    assert points(500, 490, 495, 510) == [0, 495, 15], "two steps in a row: taken for a new game"
    # On an episode's last step: nothing for that step, as no step follows to tell.
    assert points(100, 200, 190) == [100, 0]


def test_a_new_game_is_paid_from_0_a_step_late():
    assert points(900, 0, 0, 20) == [0, 0, 20]
    assert points(900, 20, 50, 60) == [0, 50, 10], "its points of both steps"
    # Without the key, and on the readings themselves, a dip pays the whole score again.
    off = DIPS.replace("true", "false")
    assert points(900, 20, 50, weights=off) == [20, 30]
    assert points(237900, 237010, 238010, weights=off) == [237010, 1000]


def test_a_dip_holds_back_the_points_alone():
    """A stage cleared and a ship lost on the step that dips are paid at once, and only once."""
    steps = paid([reading(900), reading(890, 2, 1), reading(910, 2, 1)])
    assert steps[0] == {"stage_clear": 1, "life_loss": 1, "score": 0}
    assert steps[1] == {"stage_clear": 0, "life_loss": 0, "score": 10}


def test_other_rewards_get_the_games_own_readings():
    """Unless the game asks for it, the very readings come through, so no reward changes."""
    weights = "stage_clear = 1.0\nlife_loss = -1.0\nscore = 0.5"
    game = _native.GameConfig.parse(config(weights, STAGE), "steady")
    readings = [reading(score) for score in (0, 900, 890, 0, 20)]
    for reward in (GameReward(game), score_delta, lambda previous, current: 0.0):
        steady = SteadyScore(reward)
        steady.start(readings[0])
        for before, after in itertools.pairwise(readings):
            got = steady.step(after)
            assert got[0] is before and got[1] is after


def test_score_can_dip_needs_a_score():
    text = config("stage_clear = 0.0\nlife_loss = -1.0\nscore = 0.0\nscore_can_dip = true")
    with pytest.raises(ConfigError, match="score_can_dip needs the RAM variable score"):
        _native.GameConfig.parse(text.replace("\nscore = { memory", "\npoints = { memory"), "no")


class Scripted:
    """A core whose RAM variables read as scripted: (reading, whether the episode terminates)."""

    def __init__(self, core: Any, readings: list[tuple[dict[str, int], bool]]):
        self._core, self._readings = core, iter(readings)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._core, name)

    def read_ram(self, _: _native.GameConfig) -> tuple[dict[str, int], bool]:
        return next(self._readings)


def test_the_env_holds_a_dip_until_a_reset_or_a_continue(testcore_path: Path, tmp_path: Path):
    text = config(DIPS, STAGE).replace(
        'terminate = "lives == 0"',
        'terminate = "lives == 0", continue = [{ press = ["select"], frames = 3 }]',
    )
    game = _native.GameConfig.parse(text, "dips")
    with retro_env(testcore_path, tmp_path, game, credits=2) as env:
        env._core = Scripted(
            env._core,
            [
                *((reading(score), False) for score in (0, 900, 890, 910)),
                (reading(900), False),  # a dip, and then another episode
                *((reading(score), False) for score in (0, 20)),
                (reading(10, 0), True),  # a dip on a credit's last step,
                (reading(0), False),  # the continue, whose score starts again
                (reading(30), False),
            ],
        )

        def steps(count: int) -> list[tuple[int, int]]:
            infos = [env.step(act())[-1] for _ in range(count)]
            return [(info["ram"]["score"], info["reward_terms"]["score"]) for info in infos]

        env.reset(seed=0)
        # The game's own score is what `info` has.
        assert steps(4) == [(900, 900), (890, 0), (910, 10), (900, 0)]
        env.reset()
        assert steps(3) == [(20, 20), (0, 0), (30, 30)]


def test_sample_rewards_hold_a_dip_within_a_shard_and_a_credit():
    reward = GameReward(_native.GameConfig.parse(config(DIPS, STAGE), "dips"))
    names = ["score", "lives", "stage"]
    rows = [[0, 3, 0], [900, 3, 0], [890, 3, 0], [910, 3, 0], [905, 1, 0], [0, 3, 0], [30, 3, 0]]
    shard = SimpleNamespace(
        path="a",
        meta={"ram_names": names},
        ram=np.array(rows),
        continue_ram=np.array([[915, 0, 0]]),
        credit=np.array([1, 1, 1, 1, 1, 2, 2]),
        credit_start=1,
    )
    # 905 is a dip on the credit's last sample, told by the reading where the continue starts.
    expected = [450.0, 0.0, 5.0, 0.0, 2.5 - 1, 15.0, 0.0]
    for _ in range(2):  # one reward for many shards, and again
        assert sample_rewards(shard, reward).tolist() == expected
