"""RetroEnv: one game on a libretro core behind the gymnasium API (docs/architecture.md).

Each step is two calls into the extension: one runs `frameskip` frames with the action held
(sticky actions included) and returns only the last frame, converted to the observation
size; the other reads the game's RAM variables and evaluates the episode end. One core per
process: parallel environments are separate processes.
"""

from __future__ import annotations

import functools
import itertools
import os
import sys
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Literal

import gymnasium as gym
import numpy as np
import numpy.typing as npt

from gtharness import _native, cores
from gtharness.errors import ConfigError, HarnessError
from gtharness.record import Record
from gtharness.rewards import GameReward, Reward, SteadyScore, required_ram

Observation = npt.NDArray[np.uint8]
Action = int | np.integer | Mapping[str, Any]
ActionFormat = Literal["dict", "flat"]

GAMES_DIR = Path(__file__).resolve().parents[2] / "games"
"""The checkout's ``games/`` directory, the default for `RetroEnv.from_game`."""

INTERPOLATIONS = ("area", "bilinear", "bicubic")
"""The ``interpolation`` values the env (and the shard exporter) resize frames with."""
ORIENTATIONS = (0, 90, 270)
"""Clockwise rotations a game config, a shard export or a protocol can ask for."""
LATER_EPISODES = ("reload", "chain")
"""How the env's episodes after the first start (``later_episodes``); a protocol's
``start.later_episodes`` takes the same values."""

_LIBRARY_SUFFIX = {"win32": ".dll", "darwin": ".dylib"}.get(sys.platform, ".so")

_RECORDING_NUMBERS = itertools.count()
"""Numbers this process's recordings, so their names are unique even within one second."""


class RetroEnv(gym.Env[Observation, Action]):
    """A game (its `GameConfig`, docs/games.md) on a libretro core, as a gymnasium environment.

    Actions are the same in every game (docs/actions.md): a direction (0 neutral, 1-8
    clockwise from up) and the four button slots (shot, bomb, aux1, aux2) held for the whole
    step; a slot the game doesn't map does nothing. With ``action_format="dict"`` an action is
    ``{"direction": Discrete(9), "buttons": MultiBinary(4)}``; with ``"flat"`` it is one
    ``Discrete(144)`` integer, ``direction * 16 + buttons`` (bit i of buttons = slot i). Coin
    and start are never actions: only the reset script presses them.

    Observations are ``uint8[height, width, 3]`` RGB arrays, cropped and turned as the game
    config says, that the caller owns. Game RAM is never part of an observation: the game's
    RAM variables go to the reward function and to ``info["ram"]``, which is for logging and
    rewards and must not be fed to a policy.

    The reward is ``reward(previous_ram, current_ram)`` over each step (`gtharness.rewards`).
    With a `gtharness.rewards.GameReward` (the game's ``[reward]`` weights), ``info`` also
    has ``"reward_terms"``: each term's unweighted count over the step (0 after a reset), so
    each can be logged on its own; the reward is their weighted sum.
    ``terminated`` is the game's ``episode.terminate`` condition on the RAM variables after the
    step; ``truncated`` is True once the episode has run ``max_episode_frames`` frames, or when
    the cap leaves no room for a continue (see the credits below). Every
    RAM variable's location is checked against the core's memory when the environment is
    made, so a read can fail mid-episode only on bytes that don't decode (a BCD variable
    holding a non-BCD byte), and `step` or `reset` then raises `HarnessError` naming it.

    With ``record``, every episode is recorded (docs/recording-format.md): from the end of
    its reset's script or state load, so the first observation's frames are in it, to the
    next reset or `close`. `recordings` lists the finished ones. When ``core_path`` is the
    build the checkout's ``cores.lock`` pins (by SHA-256, docs/cores.md), each recording keeps
    the core's lock entry. Starting a recording reloads
    the state, so the first frames match the replay rather than an unrecorded run (a core that
    repeats its frame shows a blank first observation).

    The evaluation protocol's knobs (docs/evaluation.md) are required arguments, so none is a
    silent default; the env's random numbers come from one RNG in Rust, seeded by
    ``reset(seed=...)`` and running on across episodes until seeded again:

    - Sticky actions, ALE's (Machado et al. 2018): on every emulated frame of a step, with
      probability ``sticky_prob`` the previous frame's RetroPad mask repeats instead of the
      action's. The frame before an episode's first holds nothing. Recordings keep the masks
      the core ran with, so a sticky episode replays exactly without the RNG.
    - No-op starts: with ``noop_max`` > 0, after the reset's script or state load, a number of
      frames with no button held drawn uniformly from 1..noop_max inclusive (baselines'
      ``NoopResetEnv``, counted in emulated frames), before the first observation's frames.
      ``noop_max`` 0: none.
    - The episode cap: ``truncated`` turns True when the episode has run
      ``max_episode_frames`` emulated frames (or a continue no longer fits before it,
      below), counted from the end of the reset's script or state load (no-ops and the first
      observation's frames included, the script's not). The step that reaches the cap is
      shortened to end on it exactly. None: no cap (for tools and captures; evaluations
      always set one).
    - Later episodes: with ``later_episodes="reload"`` every reset starts from the same state
      (the load state and the reset script, or the reset savestate). After the first, a
      reset from the load state loads the state cached near the script's end and runs the
      script's last frames rather than the whole script, which gives the same episodes
      (`_reload`, docs/games.md, "Reset"). With ``"chain"``, a reset
      without a seed after the env's first is the core's own soft reset (`retro_reset`) from
      wherever the last episode ended, then the reset script: what ALE v5's environments do,
      whose ``reset()`` runs ALE's ``reset_game()`` alone, so an episode can start from a
      state the previous one left (docs/cores.md, "ALE parity"). The first reset and a seeded
      one start from the load state, as ALE v5's seeded ``reset`` reloads the ROM, so
      ``reset(seed=s)`` and the same actions still replay the same episodes. Chain needs a
      game reset by script (a savestate start is a reload).

    Credits: an arcade game shows a continue screen at its game over, where another coin plays
    on. With ``credits=1`` an episode is one credit, and ``terminated`` is the game over (what
    evaluations use: a one-credit clear, a 1CC, is the first thing they rank, docs/games.md,
    "Credits"). With ``credits=n`` (> 1), or None for no limit, the step on which
    ``episode.terminate`` holds while credits remain runs the game's ``episode.continue``
    script after the action's frames (the observation is the script's last frame, and the
    frames count in ``info["episode_frame"]`` and the cap), the credit goes up by one, and the
    episode goes on: ``terminated`` is False. The step's reward covers the action's frames
    only, not the continue's (which resets lives and often the score). ``info["credit"]`` is
    the credit the observation was taken on (1 for the first), and recordings mark each
    continue (docs/recording-format.md, "Credits"). A continue script that leaves
    ``terminate`` holding raises `HarnessError`. Under the episode cap a credit is spent only
    when the whole script fits before the cap with play left after it. Otherwise the episode
    ends there, on the credit it was on, ``truncated`` and not ``terminated``: with credits
    left the game over isn't terminal (it continues everywhere else), so the end is the time
    limit's, and a learner bootstraps from that state. The cap still ends every step on it
    exactly, and no credit is spent on a truncated episode.

    ``info["episode_frame"]`` counts the frames run since the last reset, including the
    reset's own (script, no-ops and first observation). It is counted here rather than read from the
    core, because gymnasium's ``check_env`` requires the same info after the same seeded reset
    and actions, and the core's own frame count survives resets and savestate loads.

    Args:
        config: the game config.
        core_path: the core's dynamic library.
        content_path: the game's content file, or None for cores that run without one.
        system_dir: where the core looks for BIOS files.
        frameskip: frames run per step with the action held (>= 1); settable at runtime.
            With a cap, ``noop_max + frameskip`` must stay below it.
        obs_size: ``(height, width)`` of observations.
        action_format: "dict" or "flat" (above).
        reward: the reward function, for example `gtharness.rewards.score_delta`, or
            ``GameReward(config)`` for the game's own weighted terms.
        reset_state: the savestate a ``reset = { state = ... }`` game starts from (the file's
            bytes, checked against its SHA-1 in game.toml); None for a game with a reset
            script.
        sticky_prob: the sticky-action probability, in [0, 1); 0 turns them off.
        max_episode_frames: the episode cap in emulated frames (>= 1), or None for none.
        credits: the credits an episode may play (>= 1), or None for no limit (above,
            "Credits"); more than 1 needs the game's ``episode.continue`` script.
        noop_max: the most no-op frames an episode starts with (>= 0); 0 turns them off.
        later_episodes: "reload" or "chain" (above): whether a reset without a seed starts
            from the game's reset or soft-resets from where the last episode ended.
        maxpool: whether each observation is the per-channel maximum of the step's last two
            frames (DQN's, which keeps sprites drawn every other frame visible); settable at
            runtime. At ``frameskip`` 1 the second frame is the previous step's, as in Mnih
            et al. (2015); Gymnasium's ``AtariPreprocessing`` doesn't pool at frameskip 1.
        grayscale: whether observations are one channel of BT.601 luma,
            ``uint8[height, width, 1]``, instead of RGB, ``uint8[height, width, 3]``; gray
            pixels (r = g = b) keep their value. Taken after max-pooling, before resizing.
        interpolation: "area" (averages, best for shrinking), "bilinear" or "bicubic"
            (Pillow's).
        record: where and how to record episodes (`gtharness.record.Record`), or None.
        game_id: the game's directory under ``games/``, kept in recordings; required with
            ``record`` and ``hide_unseen_frames`` (`from_game` passes it).
        hide_unseen_frames: whether each step tells the core not to draw the frames its
            observation doesn't use: all but the last, or the last two under ``maxpool``.
            Observations, RAM and savestates stay the same and the step is cheaper (a Gunbird
            step by about a tenth, docs/performance.md). Only for the cores and games in
            `gtharness.cores.HIDES_FRAMES` (by ``game_id``), and not with ``record``: ValueError
            otherwise. Off unless asked for, so nothing but the caller switches it on.
    """

    metadata: dict[str, Any] = {"render_modes": []}  # noqa: RUF012 (gymnasium's convention)

    def __init__(
        self,
        config: _native.GameConfig,
        *,
        core_path: str | os.PathLike[str],
        content_path: str | os.PathLike[str] | None,
        system_dir: str | os.PathLike[str],
        frameskip: int,
        obs_size: tuple[int, int],
        action_format: ActionFormat,
        reward: Reward,
        reset_state: bytes | None,
        sticky_prob: float,
        max_episode_frames: int | None,
        credits: int | None,
        noop_max: int,
        later_episodes: str,
        maxpool: bool,
        grayscale: bool,
        interpolation: str = "area",
        record: Record | None = None,
        game_id: str | None = None,
        hide_unseen_frames: bool = False,
    ) -> None:
        super().__init__()
        if (
            isinstance(sticky_prob, bool)
            or not isinstance(sticky_prob, float | int | np.floating | np.integer)
            or not 0 <= sticky_prob < 1
        ):
            raise ValueError(f"sticky_prob must be a number in [0, 1), not {sticky_prob!r}")
        for name, value in (
            ("maxpool", maxpool),
            ("grayscale", grayscale),
            ("hide_unseen_frames", hide_unseen_frames),
        ):
            if not isinstance(value, bool | np.bool_):
                raise ValueError(f"{name} must be True or False, not {value!r}")
        if not _is_int(noop_max) or noop_max < 0:
            raise ValueError(f"noop_max must be an integer >= 0, not {noop_max!r}")
        if max_episode_frames is not None and (
            not _is_int(max_episode_frames) or max_episode_frames < 1
        ):
            raise ValueError(
                f"max_episode_frames must be an integer >= 1 or None, not {max_episode_frames!r}"
            )
        if credits is not None and (not _is_int(credits) or credits < 1):
            raise ValueError(f"credits must be an integer >= 1 or None, not {credits!r}")
        if credits != 1 and not config.continue_inputs:
            raise ConfigError(
                f"credits={credits!r} feeds credits at the continue screen, and the game has no"
                " episode.continue script"
            )
        if record is not None and not game_id:
            raise ValueError("record needs the game_id")
        if hide_unseen_frames and record is not None:
            raise ValueError("hide_unseen_frames: a recorded episode is run with every frame drawn")
        if hide_unseen_frames and game_id not in cores.HIDES_FRAMES.get(config.core, ()):
            raise ValueError(
                f"hide_unseen_frames: {game_id} on {config.core} isn't listed as looking and"
                " playing the same with frames undrawn (gtharness.cores.HIDES_FRAMES)"
            )
        if action_format not in ("dict", "flat"):
            raise ValueError(f'action_format must be "dict" or "flat", not {action_format!r}')
        if (reset_state is None) != (config.reset_state is None):
            needs = "needs" if config.reset_state else "takes no"
            raise ValueError(f"reset_state: the game {needs} a reset savestate")
        if reset_state is not None:
            config.check_reset_state(reset_state)
        if later_episodes not in LATER_EPISODES:
            raise ValueError(f'later_episodes must be "reload" or "chain", not {later_episodes!r}')
        if later_episodes == "chain" and reset_state is not None:
            raise ValueError(
                "later_episodes: chain soft-resets the core, and this game starts from a reset"
                " savestate, which only a reload reaches"
            )
        # A built-in reward, also inside functools.partial, is found by identity (so an
        # unhashable callable works); any other wrapper skips this check.
        missing = [name for name in required_ram(reward) if name not in config.ram_names]
        if missing:
            base = reward
            while isinstance(base, functools.partial):
                base = base.func
            name = getattr(base, "__name__", None) or repr(base)
            raise ConfigError(f"{name} needs the RAM variables {missing}")
        self._sticky_prob = float(sticky_prob)
        self._grayscale = bool(grayscale)
        self._noop_max = int(noop_max)
        self._later_episodes = later_episodes
        self._started = False
        """Whether an episode has started, so a chained reset has one to continue from."""
        self._max_episode_frames = None if max_episode_frames is None else int(max_episode_frames)
        self.frameskip = frameskip
        self._config = config
        self._reward = reward
        self._game_reward = reward if isinstance(reward, GameReward) else None
        self._steady = SteadyScore(reward)
        self._reset_state = reset_state
        self._reset_inputs = config.reset_inputs or []
        # The reset cache (`_reload`): the script's last settle_frames + 1 frames run live
        # after every load, the rest only once.
        self._script_head, self._script_tail = _split_inputs(
            self._reset_inputs, config.settle_frames + 1
        )
        self._script_state: bytes | None = None
        """The core's state after the script's head, once taken (`_reload`)."""
        self._cache_script = bool(self._script_head)
        """Whether `_reload` may still take or use `_script_state`."""
        self._credits = None if credits is None else int(credits)
        self._continue_inputs = config.continue_inputs
        self._continue_frames = sum(frames for _, frames in self._continue_inputs)
        self._credit = 1
        self._action_format = action_format
        self._joypad = config.joypad_table()
        self._button_bits = 1 << np.arange(4, dtype=np.uint32)
        self._episode_frames = 0
        self._capped_frames = 0
        """Frames since the reset's script or state load, which the cap counts."""
        self._seeded = False
        self._ram: dict[str, int] = {}
        self._record = record
        self._game_id = game_id
        self._core_path = Path(core_path)
        self._core_lock: _native.CoresLock | Literal[False] | None = False
        self.recordings: list[Path] = []
        """The episodes recorded and finished so far, oldest first."""
        height, width = obs_size
        try:
            # Private, so the policy-facing API offers no core; gtharness.ramsearch, a
            # developer tool, drives it directly.
            self._core = _native.Core(
                core_path,
                content_path,
                system_dir,
                config.core_options,
                config.settle_frames,
                height,
                width,
                config.crop,
                config.orientation,
                interpolation,
                bool(maxpool),
                bool(grayscale),
            )
        except ConfigError as error:
            if not config.content_in_parent:
                raise
            raise ConfigError(
                f"{config.content_file} is in its parent's archive (content.in_parent), which"
                f" needs a core that loads content from its path: {error}"
            ) from error
        try:
            self._core.check_ram(config)
            self._core.hide_unseen_frames = bool(hide_unseen_frames)
        except BaseException:
            self._core.close()
            raise
        channels = self._core.channels
        self.observation_space = gym.spaces.Box(0, 255, (height, width, channels), np.uint8)
        if action_format == "flat":
            self.action_space: gym.spaces.Space[Any] = gym.spaces.Discrete(config.n_actions)
        else:
            self.action_space = gym.spaces.Dict(
                {
                    "direction": gym.spaces.Discrete(9),
                    "buttons": gym.spaces.MultiBinary(4),
                }
            )

    @classmethod
    def from_game(
        cls,
        game_id: str,
        data_dir: str | os.PathLike[str],
        *,
        frameskip: int,
        obs_size: tuple[int, int],
        action_format: ActionFormat,
        reward: Reward,
        sticky_prob: float,
        max_episode_frames: int | None,
        credits: int | None,
        noop_max: int,
        later_episodes: str,
        maxpool: bool,
        grayscale: bool,
        rom_dir: str | os.PathLike[str] | None = None,
        core_path: str | os.PathLike[str] | None = None,
        games_dir: str | os.PathLike[str] = GAMES_DIR,
        interpolation: str = "area",
        record: Record | None = None,
        hide_unseen_frames: bool = False,
    ) -> RetroEnv:
        """The game ``games_dir/<game_id>/game.toml``, with its files found (docs/roms.md).

        The content is found by SHA-1 under ``rom_dir`` (default: `GTH_ROM_DIR` or the user
        config file's ``rom_dir``), and its parents must be next to it; content ``in_parent``
        (a clone in a merged set) is found through its first parent. ``data_dir`` holds the
        rest: BIOS files in ``system/``, the core in ``cores/<core>_libretro.<ext>`` unless
        ``core_path`` is given, and a reset savestate in ``states/<game_id>/``. Raises
        `ConfigError` naming what is missing or doesn't match its hash.
        """
        data = Path(data_dir)
        config = _native.GameConfig.load(Path(games_dir) / game_id / "game.toml")
        content = find_content(config, game_id, rom_dir)
        system = data / "system"
        missing = config.missing_bios(system)
        if missing:
            raise ConfigError(f"{game_id}: BIOS files missing from {system}: {missing}")
        state = None
        if config.reset_state is not None:
            path = data / "states" / game_id / config.reset_state
            try:
                state = path.read_bytes()
            except OSError as error:
                raise ConfigError(f"{game_id}: cannot read the reset state: {error}") from error
        return cls(
            config,
            core_path=core_path or core_library(data, config.core),
            content_path=content,
            system_dir=system,
            frameskip=frameskip,
            obs_size=obs_size,
            action_format=action_format,
            reward=reward,
            reset_state=state,
            sticky_prob=sticky_prob,
            max_episode_frames=max_episode_frames,
            credits=credits,
            noop_max=noop_max,
            later_episodes=later_episodes,
            maxpool=maxpool,
            grayscale=grayscale,
            interpolation=interpolation,
            record=record,
            game_id=game_id,
            hide_unseen_frames=hide_unseen_frames,
        )

    @property
    def config(self) -> _native.GameConfig:
        return self._config

    @property
    def maxpool(self) -> bool:
        """Whether observations max-pool the step's last two frames; settable."""
        return self._core.maxpool

    @maxpool.setter
    def maxpool(self, maxpool: bool) -> None:
        if not isinstance(maxpool, bool | np.bool_):
            raise ValueError(f"maxpool must be True or False, not {maxpool!r}")
        self._core.maxpool = bool(maxpool)

    @property
    def hide_unseen_frames(self) -> bool:
        """Whether steps leave the frames the observation doesn't use undrawn."""
        return self._core.hide_unseen_frames

    @property
    def audio_capture(self) -> bool:
        """Whether the core's sound is kept for `take_audio`; settable, and off until set (the
        sound is then dropped without a copy). While on, samples pile up without a limit until
        taken, about 192 kB per emulated second at 48 kHz, so turn it on only to take them.
        Turning it off discards what was kept."""
        return self._core.audio_capture

    @audio_capture.setter
    def audio_capture(self, capture: bool) -> None:
        if not isinstance(capture, bool | np.bool_):
            raise ValueError(f"audio_capture must be True or False, not {capture!r}")
        self._core.audio_capture = bool(capture)

    @property
    def grayscale(self) -> bool:
        """Whether observations are one gray channel (fixed: it sets the observation space)."""
        return self._grayscale

    @property
    def frameskip(self) -> int:
        """Frames run per step; change it between steps (for example per curriculum stage)."""
        return self._frameskip

    @frameskip.setter
    def frameskip(self, frames: int) -> None:
        if not _is_int(frames) or frames < 1:
            raise ValueError(f"frameskip must be an integer >= 1, not {frames!r}")
        cap = self._max_episode_frames
        if cap is not None and self._noop_max + frames >= cap:
            raise ValueError(
                f"noop_max + frameskip ({self._noop_max} + {frames}) must be below"
                f" max_episode_frames ({cap}), so the reset leaves the episode a step"
            )
        self._frameskip = int(frames)

    @property
    def sticky_prob(self) -> float:
        """The sticky-action probability."""
        return self._sticky_prob

    @property
    def max_episode_frames(self) -> int | None:
        """The episode cap in emulated frames, or None."""
        return self._max_episode_frames

    @property
    def credits(self) -> int | None:
        """The credits an episode may play, or None for no limit."""
        return self._credits

    @property
    def credit(self) -> int:
        """The credit the episode is on: 1 for the first, one more after each continue."""
        return self._credit

    @property
    def noop_max(self) -> int:
        """The most no-op frames an episode starts with."""
        return self._noop_max

    @property
    def later_episodes(self) -> str:
        """How episodes after the first start: "reload" or "chain"."""
        return self._later_episodes

    @property
    def resets_to_load_state(self) -> bool:
        """Whether `reset` starts from the state right after loading (True) or from the core's
        own soft reset, which may keep RAM between episodes (False)."""
        return self._core.resets_to_load_state

    def reset(
        self, *, seed: int | None = None, options: dict[str, Any] | None = None
    ) -> tuple[Observation, dict[str, Any]]:
        """Starts an episode: the game's reset savestate, or the state right after loading
        followed by the game's reset script; ``options["state"]`` (bytes from `save_state`)
        replaces both, for starts from saved states (a curriculum's, as in Salimans & Chen
        2018), and ``options["credit"]`` (with a state only) is the credit that state is on,
        as `credit` gave it when it was saved: required with a state unless ``credits`` is 1
        (whose only credit is 1), since the credits left depend on it. Under
        ``later_episodes="chain"`` a reset without a seed or a state, after the first, is the
        core's soft reset and the script instead. Resets from the load state after the first
        load the state cached near the script's end and run only its last frames, with the
        same result (`_reload`). Then runs the no-op start (1..noop_max
        frames with no button held, none when noop_max is 0) and `frameskip` frames with no
        button held, and returns the last.

        Those frames give the first observation a real frame (a core draws only while it runs,
        and a savestate holds no frame) and keep steps on frameskip boundaries. The emulation
        is deterministic; the env's randomness (sticky actions, the no-op count) comes from
        its RNG. ``seed`` seeds it and ``np_random``; without one the RNG runs on from the last
        episode (the first reset without a seed seeds it from ``np_random``'s entropy). So
        ``reset(seed=s)`` followed by the same actions plays the same episode. A core that
        can't serialize at load time gets its own soft reset instead, which may keep RAM
        between episodes; `resets_to_load_state` says which one this core gets.
        """
        super().reset(seed=seed)
        if seed is not None:
            self._core.seed(seed)
        elif not self._seeded:
            self._core.seed(int(self.np_random.integers(2**63)))
        self._seeded = True
        self._finish_recording()
        self._episode_frames = 0
        options = options or {}
        credit = options.get("credit", 1)
        if "credit" in options and "state" not in options:
            raise ValueError('options["credit"] goes with options["state"], the state it is on')
        if "state" in options and "credit" not in options and self._credits != 1:
            raise ValueError(
                f'options["state"] needs options["credit"] under credits={self._credits}:'
                " the credit the state was saved on (env.credit)"
            )
        if not _is_int(credit) or credit < 1:
            raise ValueError(f'options["credit"] must be an integer >= 1, not {credit!r}')
        if self._credits is not None and credit > self._credits:
            raise ValueError(
                f'options["credit"] {credit} is past the env\'s {self._credits} credits'
            )
        self._credit = int(credit)
        state = options.get("state", self._reset_state)
        chain = (
            self._later_episodes == "chain"
            and self._started
            and seed is None
            and "state" not in options
        )
        self._started = True
        if chain or state is None:
            if chain:
                self._core.soft_reset()
                self._core.run_inputs(self._reset_inputs)
            else:
                self._reload()
            self._episode_frames += sum(frames for _, frames in self._reset_inputs)
        else:
            self._core.unserialize(state)
        if self._record is not None:
            self._start_recording(self._record)
            if self._credit != 1:
                self._core.set_start_credit(self._credit)
        noops = 1 + self._core.random_below(self._noop_max) if self._noop_max else 0
        if noops:
            self._core.run_inputs([(0, noops)])
        self._episode_frames += noops
        self._capped_frames = noops
        # No sticky draws: the frame before holds nothing, as the action does.
        observation = self._run(0, self._frameskip, 0.0)
        self._ram, _ = self._core.read_ram(self._config)
        self._steady.start(self._ram)
        terms = None
        if self._game_reward is not None:
            terms = self._game_reward.terms(self._ram, self._ram)
        return observation, self._info(terms)

    def step(self, action: Action) -> tuple[Observation, float, bool, bool, dict[str, Any]]:
        """Holds ``action`` for `frameskip` frames (fewer on the step that reaches the cap),
        with sticky actions; returns the last frame."""
        buttons = self._joypad[self._flat(action)]
        frames = self._frameskip
        cap = self._max_episode_frames
        if cap is not None and self._capped_frames < cap:
            frames = min(frames, cap - self._capped_frames)
        observation = self._run(buttons, frames, self._sticky_prob)
        ram, terminated = self._core.read_ram(self._config)
        before, after = self._steady.step(ram)
        terms = None
        if self._game_reward is not None:
            terms = self._game_reward.terms(before, after)
            reward = self._game_reward.total(terms)
        else:
            reward = float(self._reward(before, after))
        # A credit is spent only when the script ends before the cap, with play left after it:
        # the cap never cuts a continue, and a truncated episode spends none.
        fits = cap is None or self._capped_frames + self._continue_frames < cap
        credits_left = self._credits is None or self._credit < self._credits
        cut = terminated and credits_left and not fits
        if terminated and credits_left and fits:
            observation = self._continue()
            ram, terminated = self._core.read_ram(self._config)
            if terminated:
                raise HarnessError(
                    f"the game's episode.continue script ran on credit {self._credit - 1} and"
                    " episode.terminate still holds: the script misses the continue screen, or"
                    " the episode ended where no continue follows (the game cleared, as"
                    " Gunbird's, Strikers 1945's and Gunhed's `cleared` end it: the env doesn't"
                    " yet tell a clear from a GAME OVER, so such a game needs credits=1)"
                )
            self._steady.start(ram)
        self._ram = ram
        if cut:
            # The cap, not the game, ends this episode: a continue would have followed.
            terminated = False
        truncated = cut or (cap is not None and self._capped_frames >= cap)
        return observation, reward, terminated, truncated, self._info(terms)

    def save_state(self) -> bytes:
        """The core's savestate, for ``reset(options={"state": ...})``."""
        return self._core.serialize()

    def take_audio(self) -> npt.NDArray[np.int16]:
        """The sound of every frame run since the last call, which it then forgets:
        ``int16[samples, 2]``, left then right, at `audio_sample_rate` Hz; empty while
        `audio_capture` is off. For rewards and tools, never for a policy.

        Called after each `step`, it is that step's sound (a continue script's included).
        `reset` drops nothing: call this after it too, and don't compare episodes by what it
        returns there, since a reset that loads the cached script state runs fewer frames
        than the first (`_reload`)."""
        return self._core.take_audio()

    @property
    def audio_sample_rate(self) -> float:
        """The samples a second of `take_audio`, as the core reports it."""
        return self._core.av_info()["sample_rate"]

    def memory(self, memory_id: int) -> bytes | None:
        """A copy of the core's memory ``RETRO_MEMORY_*``, or None if it exposes none. Like
        ``info["ram"]``, for tools and tests, never for a policy."""
        return self._core.memory(memory_id)

    def area(self, name: str) -> bytes | None:
        """A copy of the core's state area ``name`` (docs/libretro.md, "Named areas"), or None
        if it has none: a board's palette or owner plane (which `set_control` turns on), for
        labels and tests, never for a policy."""
        return self._core.area(name)

    def control(self, name: str) -> int | None:
        """The core's setting or counter ``name`` (docs/libretro.md, "Controls"), or None if it
        has none."""
        return self._core.control(name)

    def set_control(self, name: str, value: int) -> None:
        """Sets the core's setting ``name`` for as long as this environment lives. Raises
        ``ValueError`` if the core has no such setting or refuses ``value``."""
        self._core.set_control(name, value)

    def system_info(self) -> dict[str, str]:
        """The core's library name, version and content extensions."""
        return self._core.system_info()

    def close(self) -> None:
        """Finishes the recording in progress and unloads the core, so another environment
        can load one in this process."""
        try:
            if not self._core.closed:
                self._finish_recording()
        finally:
            self._core.close()
            super().close()

    def _flat(self, action: Action) -> int:
        """The flat action of ``action`` in this environment's format; ValueError if invalid."""
        if self._action_format == "flat":
            if isinstance(action, bool) or not isinstance(action, int | np.integer):
                raise ValueError(f"action must be an integer, not {action!r}")
            if not 0 <= action < len(self._joypad):
                raise ValueError(f"action {action} is out of range (0..{len(self._joypad)})")
            return int(action)
        if not isinstance(action, Mapping) or set(action) != {"direction", "buttons"}:
            raise ValueError(f'action must be {{"direction", "buttons"}}, not {action!r}')
        buttons = np.asarray(action["buttons"])
        if buttons.shape != self._button_bits.shape or not np.isin(buttons, (0, 1)).all():
            n = len(self._button_bits)
            raise ValueError(f"action buttons must be {n} values of 0 or 1, not {buttons!r}")
        direction = action["direction"]
        if (
            isinstance(direction, bool)
            or not isinstance(direction, int | np.integer)
            or not 0 <= direction < 9
        ):
            raise ValueError(f"action direction must be an integer in 0..9, not {direction!r}")
        return self._config.encode(
            int(direction), int(buttons.astype(np.uint32) @ self._button_bits)
        )

    def _run(self, buttons: int, frames: int, sticky_prob: float) -> Observation:
        observation = self._core.step(frames, buttons, sticky_prob)
        self._episode_frames += frames
        self._capped_frames += frames
        return observation

    def _reload(self) -> None:
        """Returns to the load state and runs the reset script, loading the cached state after
        the script's head instead of rerunning it where it can (the reset cache, docs/games.md,
        "Reset").

        The first reload runs the head from the load state and saves the core's state after
        it; later ones load that state. Either way the script's tail, its last
        ``settle_frames + 1`` frames, then runs live: the frame right after a load is the only
        one that may depend on what the process ran before (docs/games.md, "Settle frames"),
        so after the tail the last frame drawn, the frame before it (maxpool), the buttons
        held and the core's state outside its savestates are what the whole script leaves.
        No randomness is drawn either way. A core that doesn't return to its load state
        (`resets_to_load_state` False: its soft reset may keep RAM between episodes) or
        that can't save or load the state runs the whole script every time.
        """
        if self._cache_script and self._script_state is not None:
            try:
                self._core.unserialize(self._script_state)
            except HarnessError:
                self._script_state = None
                self._cache_script = False
        if self._script_state is None:
            self._core.reset()
            self._core.run_inputs(self._script_head)
            if self._cache_script and self._core.resets_to_load_state:
                try:
                    self._script_state = self._core.serialize()
                except HarnessError:
                    self._cache_script = False
            else:
                self._cache_script = False
        self._core.run_inputs(self._script_tail)

    def _continue(self) -> Observation:
        """Runs the continue script (marked in the recording) and returns its last frame."""
        if self._core.recording is not None:
            self._core.mark_continue()
        *steps, (buttons, frames) = self._continue_inputs
        if steps:
            self._core.run_inputs(steps)
            ran = sum(n for _, n in steps)
            self._episode_frames += ran
            self._capped_frames += ran
        self._credit += 1
        # The last step goes through the core's step, unsticky, to return its frame. The core
        # remembers its buttons as the last ones, which the policy's next step repeats with
        # sticky_prob: a script that ends with a wait (no buttons) hands over none.
        return self._run(buttons, frames, 0.0)

    def _start_recording(self, record: Record) -> None:
        stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
        number = next(_RECORDING_NUMBERS)
        name = f"{self._game_id}-{stamp}-{os.getpid()}-{number:04d}{_native.RECORDING_SUFFIX}"
        if self._core_lock is False:
            self._core_lock = cores.pinned_lock(cores.LOCK, self._config.core, self._core_path)
        self._core.start_recording(
            Path(record.directory) / name,
            self._config,
            self._game_id,
            self._core_lock,
            record.recorder,
            record.player,
            record.license,
            record.checks_every,
        )

    def _finish_recording(self) -> None:
        path = self._core.finish_recording()
        if path is not None:
            self.recordings.append(path)

    def _info(self, terms: dict[str, int] | None) -> dict[str, Any]:
        info: dict[str, Any] = {
            "episode_frame": self._episode_frames,
            "credit": self._credit,
            "ram": dict(self._ram),
        }
        if terms is not None:
            info["reward_terms"] = terms
        return info


def _split_inputs(
    inputs: list[tuple[int, int]], tail_frames: int
) -> tuple[list[tuple[int, int]], list[tuple[int, int]]]:
    """``inputs`` split into a head and a tail of its last ``tail_frames`` frames (all of
    them when it has no more), a step that straddles the split cut in two."""
    head = list(inputs)
    tail: list[tuple[int, int]] = []
    left = tail_frames
    while head and left > 0:
        buttons, frames = head.pop()
        if frames > left:
            head.append((buttons, frames - left))
            frames = left
        tail.insert(0, (buttons, frames))
        left -= frames
    return head, tail


def _is_int(value: object) -> bool:
    return not isinstance(value, bool) and isinstance(value, int | np.integer)


def find_content(
    config: _native.GameConfig, game_id: str, rom_dir: str | os.PathLike[str] | None
) -> Path:
    """``config``'s content file, found by SHA-1 under ``rom_dir`` (default: `GTH_ROM_DIR` or
    the user config file's ``rom_dir``), with its parent sets beside it; for a disc, the cue
    sheet whose tracks match (docs/roms.md). Raises
    `ConfigError` naming ``game_id`` and what is missing."""
    roms = Path(rom_dir) if rom_dir is not None else _native.rom_dir()
    if roms is None:
        raise ConfigError(
            f"{game_id}: no ROM directory: set GTH_ROM_DIR or rom_dir in the user config"
            f" ({_native.user_config_path()})"
        )
    content = config.find_content(roms)
    if content is None:
        if config.content_in_parent:
            raise ConfigError(
                f"{game_id}: the parent archive holding {config.content_file}"
                f" (content.in_parent) isn't in {roms}"
            )
        if config.content_is_disc:
            raise ConfigError(
                f"{game_id}: the disc {config.content_file} (a cue sheet naming its tracks,"
                f" each by SHA-1) isn't in {roms}"
            )
        raise ConfigError(f"{game_id}: {config.content_file} (by SHA-1) isn't in {roms}")
    parents = config.missing_parents(content)
    if parents:
        raise ConfigError(f"{game_id}: parent sets missing from beside {content}: {parents}")
    return content


def core_library(data_dir: str | os.PathLike[str], core: str) -> Path:
    """Where a data directory keeps core ``core``: ``cores/<core>_libretro.<ext>``."""
    return Path(data_dir) / "cores" / f"{core}_libretro{_LIBRARY_SUFFIX}"
