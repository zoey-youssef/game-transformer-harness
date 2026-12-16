"""``gth bench --split``: what one agent step of a game costs, part by part
(docs/performance.md, "Cost split").

It plays the game under its own config (reset script, RAM variables, reward), unlike the rest
of `gth bench`, since reading the game's RAM is one of the parts. Each part is the difference
between two loops over the same steps from the same state, in CPU time of the process, so other
processes disturb it less than they do wall-clock time.

Drawing and sound are measured by telling the core they aren't needed (libretro's
``GET_AUDIO_VIDEO_ENABLE``, `_native.Core.av_enable`). A core that never asks can't be split
this way: those parts are None. The split also compares each such run with the normal one
(observations, system RAM, savestate), since a core may keep other state when it skips work,
and the normal run with itself, since a core that doesn't repeat itself after a state load
would differ whatever it is told.
"""

from __future__ import annotations

import functools
import hashlib
import math
import statistics
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import gymnasium as gym
import numpy as np

from gtharness import _native
from gtharness._isolated import run as run_isolated
from gtharness.env import RetroEnv
from gtharness.rewards import GameReward, no_reward
from gtharness.vecenv import ProcessVecEnv

if TYPE_CHECKING:
    from gtharness.bench import Target

SYSTEM_RAM = 2  # RETRO_MEMORY_SYSTEM_RAM

# The parts measured by skipping work, and the loop that skips it.
SKIPPING = {"draw_us": "no_video", "sound_us": "no_audio", "hiding_saves_us": "hiding"}

# How many ticks of the CPU clock a timed loop must last: reading it is then off by at most 1%.
MIN_TICKS = 100


@dataclass(frozen=True, kw_only=True)
class SplitSettings:
    """What a step is, and how long to measure; every field is required."""

    frameskip: int
    obs_size: tuple[int, int]
    maxpool: bool
    grayscale: bool
    steps: int
    rounds: int


def make_env(target: Target, settings: SplitSettings) -> RetroEnv:
    """``target`` as training runs it: flat actions, the game's own reward when it has one."""
    config = target.config()
    return RetroEnv(
        config,
        core_path=target.core_path,
        content_path=target.content_path,
        system_dir=target.system_dir,
        frameskip=settings.frameskip,
        obs_size=settings.obs_size,
        action_format="flat",
        reward=GameReward(config) if config.reward_weights else no_reward,
        sticky_prob=0.0,
        max_episode_frames=None,
        noop_max=0,
        credits=1,
        later_episodes="reload",
        maxpool=settings.maxpool,
        grayscale=settings.grayscale,
        reset_state=None,
    )


class _Clocked(gym.Wrapper[Any, Any, Any, Any]):
    """Lets `ProcessVecEnv.call` read the environment process's CPU time and the wall-clock
    time spent in the environment's steps, and plays on past an episode's end, as the split's
    own loops do, so no reset is timed."""

    def __init__(self, env: gym.Env[Any, Any]) -> None:
        super().__init__(env)
        self._stepping_ns = 0

    def step(self, action: Any) -> tuple[Any, Any, bool, bool, dict[str, Any]]:
        start = time.perf_counter_ns()
        observation, reward, _, _, info = self.env.step(action)
        self._stepping_ns += time.perf_counter_ns() - start
        return observation, reward, False, False, info

    def clocks(self) -> tuple[int, int]:
        return time.process_time_ns(), self._stepping_ns


def _make_clocked(target: Target, settings: SplitSettings) -> gym.Env[Any, Any]:
    return _Clocked(make_env(target, settings))


def _hidden_frames(settings: SplitSettings) -> int:
    """The step's first frames, which no observation shows."""
    return max(0, settings.frameskip - (2 if settings.maxpool else 1))


def _step_hiding(core: _native.Core, frames: int, hidden: int, mask: int) -> Any:
    """One native step that tells the core its first ``hidden`` frames won't be seen."""
    if hidden:
        core.av_enable = (False, True)
        core.run_inputs([(mask, hidden)])
    core.av_enable = (True, True)
    return core.step(frames - hidden, mask, 0.0)


def _load_normal(core: _native.Core, state: bytes) -> None:
    """Loads ``state`` with the core set to draw and sound everything.

    The split never declines the core's question between its runs: `genesis_plus_gx`, once told
    there is no sound, keeps it off when it is declined, and then ignores a later "sound on". Nor
    can the load come first, since its settle frames always decline. So one frame that uses
    everything runs before it."""
    core.av_enable = (True, True)
    core.run_inputs([(0, 1)])
    core.unserialize(state)


def cpu_tick_ns() -> int:
    """How far apart the process CPU clock's readings are: the smallest step it takes while this
    process is busy, or what Python reports if that is more. Python reports 100 ns on Windows,
    where the clock moves about every 15.6 ms."""
    steps: list[int] = []
    last = time.process_time_ns()
    while len(steps) < 5:
        now = time.process_time_ns()
        if now != last:
            steps.append(now - last)
            last = now
    return max(min(steps), round(time.get_clock_info("process_time").resolution * 1e9))


def steps_needed(shortest_ns: float, steps: int, tick_ns: int) -> int | None:
    """None if a loop of ``steps`` steps that took ``shortest_ns`` was long enough to time, else
    about how many steps would be. A loop under a tick may read 0: at least that many, then."""
    if shortest_ns >= MIN_TICKS * tick_ns:
        return None
    return math.ceil(steps * MIN_TICKS * tick_ns / max(shortest_ns, tick_ns))


def parts(us: dict[str, float]) -> dict[str, float | None]:
    """The split's parts from the loops' times (`_split_worker`'s ``loops``), in the same unit.
    A part whose loop didn't run is None."""

    def saved(normal: str, skipping: str) -> float | None:
        return us[normal] - us[skipping] if skipping in us else None

    return {
        "env_step_us": us["env"],
        "host_us": us["native"] - us["emulate"],
        "reads_us": us["env"] - us["native"],
        "emulate_us": us["emulate"],
        "draw_us": saved("emulate", SKIPPING["draw_us"]),
        "sound_us": saved("emulate", SKIPPING["sound_us"]),
        "hiding_saves_us": saved("native", SKIPPING["hiding_saves_us"]),
    }


def _split_worker(target: Target, settings: SplitSettings) -> dict[str, Any]:
    env = make_env(target, settings)
    try:
        env.reset(seed=0)
        core = env._core
        frames, hidden = settings.frameskip, _hidden_frames(settings)
        rng = np.random.default_rng(1)
        actions = [int(a) for a in rng.integers(0, env.config.n_actions, settings.steps)]
        table = env.config.joypad_table()
        masks = [table[action] for action in actions]
        state = core.serialize()

        # The reset has run frames, so a core that asks has asked.
        asks = core.asks_av_enable
        same = compare(core, state, masks, frames, hidden) if asks else None

        def emulate(enable: tuple[bool, bool]) -> Callable[[], None]:
            def loop() -> None:
                core.av_enable = enable
                for mask in masks:
                    core.run_inputs([(mask, frames)])

            return loop

        def env_steps() -> None:
            for action in actions:
                env.step(action)

        def native() -> None:
            for mask in masks:
                core.step(frames, mask, 0.0)

        def hiding() -> None:
            for mask in masks:
                _step_hiding(core, frames, hidden, mask)

        loops = {
            "env": env_steps,
            "native": native,
            "emulate": emulate((True, True)),
        }
        if asks:
            loops["no_video"] = emulate((False, True))
            loops["no_audio"] = emulate((True, False))
            if hidden:
                loops["hiding"] = hiding
        runs: dict[str, list[int]] = {name: [] for name in loops}
        ends: dict[str, dict[str, bytes | None]] = {}
        for _ in range(settings.rounds):
            for name, loop in loops.items():
                _load_normal(core, state)
                start = time.process_time_ns()
                loop()
                runs[name].append(time.process_time_ns() - start)
                ends[name] = {"ram": core.memory(SYSTEM_RAM), "state": core.serialize()}
        medians = {name: statistics.median(values) for name, values in runs.items()}
        tick = cpu_tick_ns()
        needed = steps_needed(min(medians.values()), settings.steps, tick)
        split = parts({name: ns / settings.steps / 1000 for name, ns in medians.items()})
        spread = None
        if needed is None:
            spread = max((max(v) - min(v)) / medians[name] for name, v in runs.items())
        else:
            # Every part is taken from loops this clock can't time.
            split = dict.fromkeys(split)
        result: dict[str, Any] = {
            "library_version": env.system_info()["library_version"],
            "asks_av_enable": asks,
            "hidden_frames": hidden,
            "cpu_tick_us": tick / 1000,
            "steps_needed": needed,
            "spread": spread,
            "skipping_ends": None,
            "same": same,
        } | split
        if asks:
            # Whether the loops that skip work ended where the normal one did: a part measured
            # against a loop that played another game is approximate.
            result["skipping_ends"] = {
                part: {what: _equal(ends[name][what], end) for what, end in ends["emulate"].items()}
                for part, name in SKIPPING.items()
                if name in ends
            }
        return result
    finally:
        env.close()


def _equal(value: object, normal: object) -> bool | None:
    """None when the core has no such thing to compare."""
    return None if value is None or normal is None else value == normal


def compare(
    core: _native.Core, state: bytes, masks: list[int], frames: int, hidden: int
) -> dict[str, dict[str, bool | None] | None]:
    """What each way of skipping work changed over the steps of ``masks`` from ``state``: per
    part, whether it was the normal run's after every step, or None for a part the core doesn't
    have. "Hidden frames" is None when a step has none to hide. "Nothing" is the normal run
    again: at once, whether the core repeats itself at all, and after the others, whether skipping
    left something behind that loading a state doesn't clear."""

    def outcome(step: Callable[[int], Any]) -> dict[str, str | None]:
        return _outcome(core, state, masks, step)

    def normally(mask: int) -> Any:
        return core.step(frames, mask, 0.0)

    def silently(mask: int) -> Any:
        core.av_enable = (True, False)
        return core.step(frames, mask, 0.0)

    hide = functools.partial(_step_hiding, core, frames, hidden)
    # In this order: the dict's values run as they are written.
    normal = outcome(normally)
    runs = {
        "nothing": outcome(normally),
        "hidden frames": outcome(hide) if hidden else None,
        "no sound": outcome(silently),
        "nothing, after those": outcome(normally),
    }
    return {
        name: None if run is None else {part: _equal(run[part], normal[part]) for part in normal}
        for name, run in runs.items()
    }


def _outcome(
    core: _native.Core, state: bytes, masks: list[int], step: Callable[[int], Any]
) -> dict[str, str | None]:
    """Digests of every step's observation, system RAM (None if the core has none) and
    savestate, from ``state``."""
    _load_normal(core, state)
    has_ram = core.memory(SYSTEM_RAM) is not None
    digests = {name: hashlib.sha1() for name in ("observations", "ram", "state")}
    for mask in masks:
        digests["observations"].update(step(mask).tobytes())
        digests["ram"].update(core.memory(SYSTEM_RAM) or b"")
        digests["state"].update(core.serialize())
    return {
        name: digest.hexdigest() if name != "ram" or has_ram else None
        for name, digest in digests.items()
    }


def _hand_over(target: Target, settings: SplitSettings) -> dict[str, float | None]:
    """A step through `ProcessVecEnv` with one environment, stepped back to back: wall-clock
    time, what of it was outside the environment's own steps (the hand-over), and the CPU time
    of the environment's process and of this one (None when too short for its clock)."""
    envs = ProcessVecEnv(
        [functools.partial(_make_clocked, target, settings)],
        autoreset_mode="SameStep",
        copy=False,
        spin_wait=0.0,
    )
    try:
        envs.reset(seed=0)
        n = envs.single_action_space.n  # type: ignore[attr-defined]
        actions = np.random.default_rng(1).integers(0, n, (settings.steps, 1))
        wall, outside, child, parent = [], [], [], []
        for _ in range(settings.rounds):
            # The reset puts every round at the same point of the game.
            envs.reset(seed=0)
            ((cpu, stepping),) = envs.call("clocks")
            start_wall, start = time.perf_counter_ns(), time.process_time_ns()
            for action in actions:
                envs.step(action)
            elapsed = time.perf_counter_ns() - start_wall
            parent.append(time.process_time_ns() - start)
            ((cpu_after, stepping_after),) = envs.call("clocks")
            wall.append(elapsed / settings.steps / 1000)
            outside.append((elapsed - (stepping_after - stepping)) / settings.steps / 1000)
            child.append(cpu_after - cpu)
    finally:
        envs.close()
    tick = cpu_tick_ns()

    def cpu_us(values: list[int]) -> float | None:
        ns = statistics.median(values)
        short = steps_needed(ns, settings.steps, tick) is not None
        return None if short else ns / settings.steps / 1000

    return {
        "hand_over_us": statistics.median(outside),
        "vecenv_wall_us": statistics.median(wall),
        "vecenv_child_us": cpu_us(child),
        "vecenv_parent_us": cpu_us(parent),
    }


def split(target: Target, settings: SplitSettings) -> dict[str, Any]:
    """The cost split of ``target``, as a JSON-able dict (module docstring)."""
    result = run_isolated(_split_worker, target, settings, daemon=False)
    result |= run_isolated(_hand_over, target, settings, daemon=False)
    return {"target": target.name, "core": target.core} | result


def markdown(results: list[dict[str, Any]], settings: SplitSettings) -> str:
    """The cost split's tables."""

    def us(value: float | None) -> str:
        return "n/a" if value is None else f"{value:.0f}"

    def skipped(r: dict[str, Any], part: str) -> str:
        """The part, marked when the game's RAM differed: at the end of the timed loop, or after
        any step of the same skipping in `compare`."""
        ends = (r["skipping_ends"] or {}).get(part)
        run = {"sound_us": "no sound", "hiding_saves_us": "hidden frames"}.get(part, "")
        steps = (r["same"] or {}).get(run)
        approximate = any(seen and seen["ram"] is False for seen in (ends, steps))
        return ("~" if approximate and r[part] is not None else "") + us(r[part])

    def cell(same: bool | None) -> str:
        return "n/a" if same is None else "same" if same else "**differs**"

    height, width = settings.obs_size
    pooled = ", max-pooled" if settings.maxpool else ""
    color = "gray" if settings.grayscale else "RGB"
    lines = [
        f"One step of {settings.frameskip} frames, {height}x{width} {color}{pooled}: CPU µs"
        " (hand-over: wall-clock µs).",
        "",
        "| Target | Core | Step | Emulate | of it drawing | of it sound | Resize | Reads"
        " | Hand-over | Hiding unseen frames saves | Spread |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in results:
        lines.append(
            f"| {r['target']} | `{r['core']}` | {us(r['env_step_us'])} | {us(r['emulate_us'])} |"
            f" {skipped(r, 'draw_us')} | {skipped(r, 'sound_us')} | {us(r['host_us'])} |"
            f" {us(r['reads_us'])} | {us(r['hand_over_us'])} |"
            f" {skipped(r, 'hiding_saves_us')} |"
            f" {'n/a' if r['spread'] is None else format(r['spread'], '.1%')} |"
        )
    if any(skipped(r, part).startswith("~") for r in results for part in SKIPPING):
        lines += ["", "~: approximate, since skipping the work changed the game's RAM."]
    for r in results:
        if r["steps_needed"] is not None:
            lines += [
                "",
                f"{r['target']}: no CPU times, since {settings.steps} steps are too few for this"
                f" machine's CPU clock, which moves every {r['cpu_tick_us'] / 1000:.3g} ms. Try"
                f" --steps {r['steps_needed']} or more.",
            ]
    lines += [
        "",
        f"Whether {settings.steps} steps end each the same as when the core does everything.",
        "",
        "| Target | Skipped | Observations | RAM | Savestate |",
        "|---|---|---|---|---|",
    ]
    for r in results:
        if r["same"] is None:
            lines.append(f"| {r['target']} | the core never asks | n/a | n/a | n/a |")
            continue
        for name, same in r["same"].items():
            parts = ("observations", "ram", "state")
            cells = " | ".join(cell(same[part] if same else None) for part in parts)
            lines.append(f"| {r['target']} | {name} | {cells} |")
    return "\n".join(lines)
