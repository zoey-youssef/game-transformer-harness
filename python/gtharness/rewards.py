"""Reward functions for `RetroEnv`: callables on a game's RAM variables (docs/games.md).

A reward function takes the RAM variables before and after a step, by name, and returns the
step's reward. RAM variables are for rewards, episode ends and logging, never for the policy:
they reach the reward function and ``info["ram"]``, never the observation.
"""

from __future__ import annotations

import functools
from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING

from gtharness.errors import ConfigError

if TYPE_CHECKING:
    from gtharness import _native

Reward = Callable[[Mapping[str, int], Mapping[str, int]], float]
"""``reward(previous, current) -> float``, on the RAM variables before and after a step."""


def score_delta(previous: Mapping[str, int], current: Mapping[str, int]) -> float:
    """The change of the ``score`` RAM variable (scaled, docs/games.md) over the step."""
    return float(current["score"] - previous["score"])


def dataset_reward(previous: Mapping[str, int], current: Mapping[str, int]) -> float:
    """The step's reward as an imported dataset recorded it (docs/recording-format.md,
    "Imported datasets"): the ``reward`` column, stored with the observation the step
    answers, so it reads ``previous`` alone. Only shards have it: a game's RAM has no
    ``reward`` variable, so `RetroEnv` refuses it."""
    return float(previous["reward"])


def no_reward(previous: Mapping[str, int], current: Mapping[str, int]) -> float:
    """0 every step: for an environment whose user scores episodes some other way (the
    evaluation runner, from RAM at their ends) or not at all (captures, benchmarks)."""
    del previous, current
    return 0.0


TERMS = ("stage_clear", "life_loss", "score")
"""The terms of a game's reward (docs/games.md, "Reward"), in the order `GameReward` gives
them."""


def stages_cleared(previous: Mapping[str, int], current: Mapping[str, int]) -> int:
    """How far the ``stage`` RAM variable went up over the step; 0 when it didn't."""
    return max(0, current["stage"] - previous["stage"])


def lost_a_life(previous: Mapping[str, int], current: Mapping[str, int]) -> int:
    """1 when the step lost a life, else 0: gth-play's rewind rule (docs/games.md, "RAM
    variables") plus one guard. ``lives`` went down by exactly one, or ``game_over`` went from
    0 to 1, and, for a game with ``playing``, ``playing`` was exactly 1 before the step. Reads
    whichever of the three the game has.

    Left out is gth-play's exception for endings, which an episode that stops at ``cleared``
    never reaches.

    The guard, which gth-play doesn't need (it rewinds at the first trigger): a ``lives``
    drop once ``game_over`` is already 1 isn't counted: the game had ended, and its last
    life with it. A ``game_over`` after ``lives`` reached 0 on an earlier step is counted:
    where ``lives`` counts the spare ships (Gunhed) that is the last ship, a loss of its
    own. So a game whose ``lives`` counts the ship in play must set ``game_over`` on the
    step ``lives`` reaches 0, as ALE's games do (tests/test_ale.py checks them), or have no
    ``game_over``."""
    ended = "game_over" in previous and previous["game_over"] == 1
    one_down = "lives" in current and current["lives"] + 1 == previous["lives"] and not ended
    game_ended = "game_over" in current and (previous["game_over"], current["game_over"]) == (0, 1)
    in_play = "playing" not in previous or previous["playing"] == 1
    return int((one_down or game_ended) and in_play)


def points_gained(previous: Mapping[str, int], current: Mapping[str, int]) -> int:
    """The points the ``score`` RAM variable gained over the step. A drop is a reset (a new
    game, a continue clearing the score), so the step counts the new score from 0 rather than
    a loss: for games whose score never legitimately falls."""
    gained = current["score"] - previous["score"]
    return gained if gained >= 0 else current["score"]


class GameReward:
    """A game's own reward (docs/games.md, "Reward"): ``stage_clear * stages + life_loss *
    losses + score * points`` over each step, with the weights from its ``[reward]`` table.

    `terms` gives each term's count before weighting, which `RetroEnv` puts in
    ``info["reward_terms"]`` so each can be logged on its own. A term is counted when the game
    has its RAM variables, whatever its weight, so a weight of 0 still logs it.

    It is a function of the two readings alone, so one can serve many environments and shards.
    Where the score can read too low for a step (`score_can_dip`), give it the readings of a
    `SteadyScore`, as `RetroEnv` and `gtharness.train` do: on the game's own, a dip is taken for
    a new game and the whole score paid again.
    """

    def __init__(self, config: _native.GameConfig) -> None:
        weights = config.reward_weights
        if weights is None:
            raise ConfigError("the game has no [reward] table, so no reward weights")
        names = set(config.ram_names)
        self.weights: dict[str, float] = {term: weights[term] for term in TERMS}
        """Each term's weight, by name."""
        self.score_can_dip: bool = config.score_can_dip
        """The `[reward]` key of that name: whether `SteadyScore` holds the score on a drop."""
        reads = {
            "stage_clear": ("stage",),
            "life_loss": tuple(n for n in ("lives", "game_over", "playing") if n in names),
            "score": ("score",),
        }
        counted = {
            "stage_clear": "stage" in names,
            "life_loss": bool({"lives", "game_over"} & names),
            "score": "score" in names,
        }
        self._terms = [term for term in TERMS if counted[term]]
        self.required_ram: tuple[str, ...] = tuple(
            dict.fromkeys(name for term in self._terms for name in reads[term])
        )
        """The RAM variables it reads, which `RetroEnv` checks the game has."""
        # GameConfig already refuses these; kept for a config the checks change under.
        missing = [t for t in TERMS if self.weights[t] != 0 and t not in self._terms]
        if missing:
            raise ConfigError(f"non-zero reward weights for terms the game can't count: {missing}")

    def terms(self, previous: Mapping[str, int], current: Mapping[str, int]) -> dict[str, int]:
        """Each counted term over the step, unweighted, by name."""
        count = {"stage_clear": stages_cleared, "life_loss": lost_a_life, "score": points_gained}
        return {term: count[term](previous, current) for term in self._terms}

    def total(self, terms: Mapping[str, int]) -> float:
        """The reward of a step with these `terms`."""
        return float(sum(self.weights[term] * count for term, count in terms.items()))

    def __call__(self, previous: Mapping[str, int], current: Mapping[str, int]) -> float:
        return self.total(self.terms(previous, current))

    def __repr__(self) -> str:
        return f"GameReward({self.weights})"


class SteadyScore:
    """The readings to pay over one run of play, in order: the game's own, but where its
    ``[reward]`` has ``score_can_dip``, a drop of ``score`` is held for a step. The step that
    drops reads the last score again, and pays no points; the next tells what it was. At or above
    that score, it was a dip (the step ended while the game was adding, before a carry), and the
    points since are paid. Below it, a new game began, and its score is paid, as `points_gained`
    does. Ships and stages are read as they are, at once.

    One per environment or shard, as it keeps the last reading: `start` it again at a reset and
    after a continue. With any other reward or game it changes nothing.

    Three limits: a dip on the last step of an episode pays nothing for that step's points, as no
    step follows to tell; two steps in a row that dip below the last whole score are taken for a
    new game, and the whole score is paid again; and a new game that passes the old score within
    one step pays only the difference.
    """

    def __init__(self, reward: Reward) -> None:
        base = _base(reward)
        self._can_dip = isinstance(base, GameReward) and base.score_can_dip
        self._last: Mapping[str, int] = {}
        self._held = False

    def start(self, ram: Mapping[str, int]) -> None:
        """Play begins, or goes on after a continue, at the reading ``ram``."""
        self._last, self._held = ram, False

    def step(self, ram: Mapping[str, int]) -> tuple[Mapping[str, int], Mapping[str, int]]:
        """The readings before and after a step that ends at ``ram``, for the reward."""
        before = self._last
        self._held = self._can_dip and not self._held and ram["score"] < before["score"]
        self._last = {**ram, "score": before["score"]} if self._held else ram
        return before, self._last


REQUIRED_RAM: dict[Reward, tuple[str, ...]] = {
    score_delta: ("score",),
    dataset_reward: ("reward",),
}
"""The RAM variables each built-in reward reads, checked when an environment is made.

`RetroEnv` finds the reward here by identity, looking through `functools.partial`; a reward
wrapped any other way isn't checked, and a missing variable raises `KeyError` at its first
step instead."""


PREVIOUS_ONLY: tuple[Reward, ...] = (dataset_reward,)
"""The built-in rewards that read only the RAM before the step, so the training windows give
a shard's last sample its reward too (docs/training.md, "Rewards and returns-to-go")."""


def _base(reward: Reward) -> Reward:
    while isinstance(reward, functools.partial):
        reward = reward.func
    return reward


def required_ram(reward: Reward) -> tuple[str, ...]:
    """The RAM variables ``reward`` reads: a `GameReward`'s own, or from `REQUIRED_RAM`,
    looking through `functools.partial`; ``()`` for a reward it doesn't list."""
    base = _base(reward)
    if isinstance(base, GameReward):
        return base.required_ram
    return next((names for known, names in REQUIRED_RAM.items() if known is base), ())


def reads_previous_only(reward: Reward) -> bool:
    """Whether ``reward`` is in `PREVIOUS_ONLY`, looking through `functools.partial`."""
    base = _base(reward)
    return any(known is base for known in PREVIOUS_ONLY)
