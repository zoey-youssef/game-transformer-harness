"""games/gunhed on the real core and the user's ROM: a scripted session from the reset that
scores, loses every ship and ends at GAME OVER, then replays its recording (docs/games.md,
"Adding a game"); the `[reward]` table on one credit; a continue and its recording; the RAM
rules over a whole game to the ending; the attract demo kept out by `playing`. Skips without
the ROM or the pinned core, as on CI (docs/testing.md)."""

import itertools
import random
import shutil
import tomllib
from collections import Counter
from pathlib import Path

import pytest

from gtharness import _native
from gtharness.env import GAMES_DIR, RetroEnv
from gtharness.ramsearch import assert_ram, run_script
from gtharness.record import Record, Replayer
from gtharness.rewards import (
    TERMS,
    GameReward,
    lost_a_life,
    points_gained,
    score_delta,
    stages_cleared,
)
from ram_support import poke_work_ram

FRAMESKIP = 4
OBS = (84, 84)
SHOT = 1  # flat action: no direction, the shot slot (game.toml: b)
UP = 1 * 16  # flat action: up, no button (docs/actions.md)
SHOOTING_STEPS = 150
SEARCHES = GAMES_DIR / "gunhed" / "searches"


def test_a_scripted_session_scores_dies_ends_and_replays(rom, core, tmp_path: Path):
    content = rom("gunhed")
    core_path = core("gunhed")
    env = RetroEnv.from_game(
        "gunhed",
        core_path.parent.parent,
        frameskip=FRAMESKIP,
        obs_size=OBS,
        action_format="flat",
        reward=score_delta,
        sticky_prob=0.0,
        max_episode_frames=None,
        noop_max=0,
        credits=1,
        later_episodes="reload",
        maxpool=False,
        grayscale=False,
        core_path=core_path,
        record=Record(
            directory=tmp_path,
            recorder="scripted",
            player="scripted",
            license="CC0-1.0",
            checks_every=60,
        ),
    )
    try:
        _, info = env.reset()
        assert info["ram"] == {
            "points": 0,
            "score": 0,
            "tune": 1,
            "stage": 1,
            "lives": 2,
            "bombs": 3,
            "area": 1,
            "mode": 0,
            "game_over": 0,
            "playing": 1,
            "cleared": 0,
            "section": 0,
            "scroll_row": 59,
            "scroll_pixel": 0,
            "fight": 0,
            "flying": 1,
            "position": 1000472,
            "weapon": 0,
            "power": 0,
            "gems": 0,
            "option": 0,
            "respawns": 0,
        }

        # Shoot the first wave from where the ship starts.
        total = 0.0
        for _ in range(SHOOTING_STEPS):
            _, reward, terminated, _, info = env.step(SHOT)
            total += reward
            assert not terminated
        assert_ram(info["ram"], "score", 1300)
        assert total == 1300, "score_delta pays the score's rise"

        # Then fly up into the enemies without shooting: each hit costs a ship, and the third
        # ends the game.
        deaths = []
        steps = SHOOTING_STEPS
        terminated = truncated = False
        while not (terminated or truncated):
            lives = info["ram"]["lives"]
            _, reward, terminated, truncated, info = env.step(UP)
            total += reward
            steps += 1
            if info["ram"]["lives"] < lives:
                deaths.append((steps, info["ram"]["lives"]))
            assert steps < 2000, "no GAME OVER"
        assert deaths == [(164, 1), (419, 0)]
        assert terminated and not truncated
        assert (steps, info["episode_frame"]) == (692, 3256)
        assert_ram(info["ram"], "mode", 0x40)
        assert_ram(info["ram"], "game_over", 1)
        assert_ram(info["ram"], "lives", 0)
        assert_ram(info["ram"], "score", 1300)
        assert total == 1300
    finally:
        env.close()

    (path,) = env.recordings
    game = _native.GameConfig.load(GAMES_DIR / "gunhed" / "game.toml")
    replay = Replayer(
        path,
        core_path,
        content,
        core_path.parent.parent / "system",
        *OBS,
        game.crop,
        game.orientation,
        "area",
    )
    try:
        # A desync check fails with DesyncError at its frame; there is none.
        assert (replay.frames, replay.steps) == (693 * FRAMESKIP, 693), "the reset, then 692"
        assert replay.run_to_end() == replay.frames
    finally:
        replay.close()


def test_an_area_clear_does_not_end_the_episode(rom, core):
    """0x375 is 0x80 while an area is cleared and 0x40 at GAME OVER: only the second ends the
    episode. From a savestate ~600 frames before Area 1's clear, sitting still, the clear
    plays out into Area 2."""
    rom("gunhed")
    core_path = core("gunhed")
    state = SEARCHES / "states" / "area1-end.state"
    if not state.is_file():
        pytest.skip(f"gunhed: {state.name} isn't there (games/gunhed/README.md)")
    env = RetroEnv.from_game(
        "gunhed",
        core_path.parent.parent,
        frameskip=FRAMESKIP,
        obs_size=OBS,
        action_format="flat",
        reward=score_delta,
        sticky_prob=0.0,
        max_episode_frames=None,
        noop_max=0,
        credits=1,
        later_episodes="reload",
        maxpool=False,
        grayscale=False,
        core_path=core_path,
    )
    try:
        _, info = env.reset(options={"state": state.read_bytes()})
        assert_ram(info["ram"], "stage", 1)
        changes = []
        previous = (info["ram"]["mode"], info["ram"]["stage"])
        for step in range(1, 321):
            _, _, terminated, truncated, info = env.step(0)
            assert not (terminated or truncated), f"ended at step {step}: {info['ram']}"
            now = (info["ram"]["mode"], info["ram"]["stage"])
            if now != previous:
                changes.append((step, *now))
            previous = now
    finally:
        env.close()
    # (step, mode, stage): the clear starts, the area number rises, Area 2 plays.
    assert changes == [(159, 0x80, 1), (272, 0x80, 2), (295, 0, 2)]


RUN_STEPS = (480, 900, 1100, 1210, 1225, 1300, 1500, 1950, 2500, 2930, 3000, 3400, 3500, 3600)
RUN_STEPS += (3700, 4000, 4300, 4500, 4900, 5010, 5500, 6450, 7000, 7400, 7900)


@pytest.fixture(scope="module")
def run_searches(rom, core, tmp_path_factory):
    """A copy of games/gunhed/searches/ with the `states/run-<step>.state` its scripts load: the
    savestates after `RUN_STEPS` of an invincible run from the reset, the shot held and a
    seeded random direction every 20 steps, through Area 1 into Area 2."""
    directory = tmp_path_factory.mktemp("gunhed") / "searches"
    shutil.copytree(SEARCHES, directory)
    (directory / "states").mkdir(exist_ok=True)
    env, _, _ = _env(rom, core, credits=1)
    rng = random.Random(1)
    try:
        env.reset()
        for step in range(1, max(RUN_STEPS) + 1):
            if env._core.memory(2)[INVINCIBLE] != 0xFF:
                poke_work_ram(env, INVINCIBLE, 0xFF)
            if step % 20 == 1:
                direction = rng.randrange(9)
            env.step(direction * 16 + SHOT)
            if step in RUN_STEPS:
                state = directory / "states" / f"run-{step}.state"
                state.write_bytes(env._core.serialize())
    finally:
        env.close()
    return directory


SCRIPTS = ["points", "lives", "bombs", "mode", "area", "section", "scroll_row", "scroll_pixel"]
SCRIPTS += ["fight", "flying", "weapon", "power", "gems", "option"]


@pytest.mark.parametrize("name", SCRIPTS)
def test_search_script_finds_the_configs_address(rom, core, run_searches, name: str):
    """Each script in games/gunhed/searches/ narrows to its game.toml variable alone: the
    evidence for the addresses, rerun so a core bump that moves them is caught."""
    rom("gunhed")
    core_path = core("gunhed")
    script = run_searches / f"{name}.toml"
    states = [
        run_searches / step["state"]
        for step in tomllib.loads(script.read_text())["step"]
        if "state" in step
    ]
    missing = [state.name for state in states if not state.is_file()]
    if missing:
        pytest.skip(
            f"gunhed: {name}.toml's savestates {missing} aren't there (games/gunhed/README.md)"
        )
    env = RetroEnv.from_game(
        "gunhed",
        core_path.parent.parent,
        frameskip=1,
        obs_size=OBS,
        action_format="flat",
        reward=score_delta,
        sticky_prob=0.0,
        max_episode_frames=None,
        noop_max=0,
        credits=1,
        later_episodes="reload",
        maxpool=False,
        grayscale=False,
        core_path=core_path,
    )
    try:
        env.reset()
        search, _ = run_script(env, script)
        found = search.candidates(10)
    finally:
        env.close()
    variable = tomllib.loads((GAMES_DIR / "gunhed" / "game.toml").read_text())["ram"][name]
    assert {(c["memory"], c["offset"]) for c in found} == {(variable["memory"], variable["offset"])}
    assert (variable["size"], variable["encoding"]) in {(c["size"], c["encoding"]) for c in found}


# The `[reward]` table's score weight (game.toml).
POINT = 0.000004
INVINCIBLE = 0x1310  # the cheat files' invincibility byte: 0xff on (README.md)


def _env(rom, core, credits, record=None):
    """Gunhed on the pinned core with its own reward (`GameReward`, the `[reward]` table)."""
    content = rom("gunhed")
    core_path = core("gunhed")
    config = _native.GameConfig.load(GAMES_DIR / "gunhed" / "game.toml")
    env = RetroEnv(
        config,
        core_path=core_path,
        content_path=content,
        system_dir=core_path.parent.parent / "system",
        frameskip=FRAMESKIP,
        obs_size=(16, 16),
        action_format="flat",
        reward=GameReward(config),
        reset_state=None,
        sticky_prob=0.0,
        max_episode_frames=None,
        credits=credits,
        noop_max=0,
        later_episodes="reload",
        maxpool=False,
        grayscale=False,
        record=record,
        game_id="gunhed",
    )
    return env, content, core_path


def test_gunhed_s_reward_on_one_credit(rom, core):
    """The `[reward]` table on one credit, over the scripted session above: every step's
    reward is -1.0 per ship lost plus 0.000004 per point; the two spare ships give one -1.0
    each on the step `lives` falls, and the last, which `lives` doesn't count, one on the GAME
    OVER step through `game_over`, once; the score terms sum to the final score."""
    env, _, _ = _env(rom, core, credits=1)
    try:
        assert env.config.reward_weights == {"stage_clear": 1.0, "life_loss": -1.0, "score": POINT}
        _, info = env.reset()
        losses, points, total = [], [], 0.0
        for step in itertools.count(1):
            before = info["ram"]
            _, reward, terminated, truncated, info = env.step(
                SHOT if step <= SHOOTING_STEPS else UP
            )
            ram, terms = info["ram"], info["reward_terms"]
            assert not truncated
            assert reward == pytest.approx(-terms["life_loss"] + POINT * terms["score"])
            assert terms["stage_clear"] == 0 and terms["score"] == ram["score"] - before["score"]
            assert ram["playing"] == 1 and ram["cleared"] == 0, (step, ram)
            total += reward
            if terms["life_loss"]:
                losses.append((step, ram["lives"], ram["game_over"]))
            points.append(terms["score"])
            if terminated:
                break
            assert step < 2000, "no GAME OVER"
    finally:
        env.close()
    assert losses == [(164, 1, 0), (419, 0, 0), (692, 0, 1)], losses
    assert step == 692, "the last ship is lost on the GAME OVER step"
    assert sum(points) == info["ram"]["score"] == 1300
    assert total == pytest.approx(-3.0 + POINT * 1300)


def test_gunhed_continues_and_its_recording_replays_through_them(rom, core, tmp_path):
    """With two credits the env runs Gunhed's continue script (game.toml) at the first GAME
    OVER, sitting still from the reset: the ships come back (2) with the score at 0, play
    resumes (`mode` 0) on the same area, the episode goes on to the second GAME OVER, and its
    recording marks the continue and replays without a desync. The continue's step counts the
    last ship of credit 1, and the episode six ships in all."""
    record = Record(
        directory=tmp_path,
        recorder="scripted",
        player="scripted",
        license="CC0-1.0",
        checks_every=60,
    )
    env, content, core_path = _env(rom, core, credits=2, record=record)
    try:
        _, info = env.reset()
        continues, sums = [], dict.fromkeys(TERMS, 0)
        for step in itertools.count(1):
            _, _, terminated, truncated, info = env.step(0)
            assert not truncated
            terms = info["reward_terms"]
            sums = {name: sums[name] + terms[name] for name in TERMS}
            if info["credit"] == 2 and not continues:
                continues.append((step, info["episode_frame"]))
                assert terms == {"stage_clear": 0, "life_loss": 1, "score": 0}, terms
                ram = info["ram"]
                assert (ram["lives"], ram["bombs"], ram["score"], ram["stage"]) == (2, 3, 0, 1)
                assert (ram["mode"], ram["game_over"], ram["playing"]) == (0, 0, 1), ram
            if terminated:
                break
            assert step < 2000, "no second GAME OVER"
        assert info["credit"] == 2 and info["ram"]["game_over"] == 1
        assert sums["life_loss"] == 6 and sums["stage_clear"] == 0, sums
        assert (continues, step, info["episode_frame"]) == GUNHED_CONTINUE, (
            continues,
            step,
            info["episode_frame"],
        )
    finally:
        env.close()
    (path,) = env.recordings
    continued = tomllib.loads((path / _native.META_TOML).read_text())["credit"]["continues"]
    assert len(continued) == 1
    game = _native.GameConfig.load(GAMES_DIR / "gunhed" / "game.toml")
    replay = Replayer(
        path,
        core_path,
        content,
        core_path.parent.parent / "system",
        16,
        16,
        game.crop,
        game.orientation,
        "area",
    )
    try:
        # A desync check fails with DesyncError at its frame; there is none.
        assert replay.run_to_end() == replay.frames
    finally:
        replay.close()


# The continue test's numbers at the pin: the continue's (step, episode frame), and the
# second GAME OVER's step and episode frame.
GUNHED_CONTINUE = ([(465, 3276)], 928, 5128)

# A whole game at the pin, in steps after the reset (frameskip 4): credit 1's ships lost, the
# continue's step, each step `stage` goes up (Areas 1 to 8's clears), the step it falls back to 1 at
# the ending, the step the ending sets
# `cleared`, the most points another step scores, and the steps scoring 100000 or more: the
# bosses of Areas 4 to 8, about 213 steps before their stage goes up, and the last boss's
# 10000000 (README.md, "Reward").
GUNHED_GAME = {
    "deaths": [(7059, 3), (7222, 2), (7593, 1), (7901, 0)],
    "continue": 8206,
    "stages": [6653, 14854, 19466, 24973, 30978, 36595, 44820, 52057],
    "ending": 81928,
    "cleared": 81928,
    "most_points": 80000,
    "bonuses": [
        *((24760, 100000), (30765, 200000), (36382, 120000), (44607, 300000), (51844, 500000)),
        (81677, 10000000),  # Area 9's last boss
    ],
    # {position: steps} of every fight that holds the stage in Areas 1 to 8.
    "held": {
        1102408: 1112,
        1203120: 1475,
        2105880: 1311,
        2203360: 903,
        3202704: 1623,
        4114632: 781,
        4214600: 1612,
        5204480: 2491,
        6306800: 2422,
        7000888: 446,
        7200800: 578,
        7202880: 3321,
        8204640: 1531,
    },
    # Where each of credit 1's spare ships was lost, and where the next one started.
    "back": [
        (2002863, 2000248),
        (2001724, 2000248),
        (2002561, 2000248),
        (2002308, 2000248),
    ],
    # Weapon changes, and the steps of those with no item seen at the ship the step before: shot
    # free of its carrier and picked up within the step.
    "weapons": (21, [1329, 1339, 4799, 14629, 16516, 32023, 38040]),
    # Changes of the other things the ship has, while it flies.
    "changes": {
        "power up": 7,
        "power down": 1,
        "gems up": 29,
        "gems down": 6,
        "option up": 15,
        "option down": 10,
        "respawns up": 3,
    },
}


class Course:
    """Checks `position` and what the ship has, one step after another (README.md, "The stage's
    position" and "What the ship has"). Holds what the whole-game test pins of them."""

    def __init__(self, ram, memory):
        self.before, self.best, self.dips = ram, ram["position"], 0
        self.held = {}  # {position: steps the stage stood still there in a fight}
        self.back = []  # where each lost ship was, and where the next one starts
        self.lost = None  # while no ship flies: where the last one was, and its `respawns`
        self.memory = memory
        self.changes = Counter()  # {"<variable> up" or "down": times}, of a ship in play
        self.picked, self.loose = 0, []

    def step(self, step, ram, memory, continued):
        was, self.before = self.before, ram
        memory_before, self.memory = self.memory, memory
        now, area = ram["position"], ram["stage"]
        if continued:  # the continue script has played on into the section
            lost, _ = self.lost
            assert now // 100_000 == lost // 100_000 and now < lost, (step, ram)
            self.lost, self.best = None, now
            return
        assert (now > 0) == (ram["mode"] == 0 and ram["playing"] == 1), (step, ram)
        assert ram["weapon"] <= 3 and ram["power"] <= 6 and ram["option"] <= 4, (step, ram)
        if was["flying"] and not ram["flying"] and was["mode"] == ram["mode"] == 0:
            self.lost = was["position"], was["respawns"]
        if not now or not was["position"]:
            return
        if self.lost is not None:
            # The next ship appears in place if one of `respawns` is left, and uses it up. Else it
            # starts in the first 32 rows of the section the last one was lost in.
            if ram["flying"] and not was["flying"]:
                assert (ram["weapon"], ram["power"], ram["option"]) == (0, 0, 0), (step, ram)
                lost, respawns = self.lost
                self.back.append((lost, now))
                assert ram["respawns"] == max(0, respawns - 1), (step, was, ram)
                if respawns:
                    assert 0 <= now - lost <= 256, (step, lost, ram)
                else:
                    assert now // 100_000 == lost // 100_000 and now % 100_000 <= 256, (step, ram)
                self.lost, self.best = None, now
            return
        if ram["fight"] >= 5 and was["fight"] >= 5 and area < 9:
            assert now == was["position"], (step, was, ram)
            self.held[now] = self.held.get(now, 0) + 1
        if area < 9:
            # Only up, but for the steps on which `section` hasn't caught up.
            self.dips = self.dips + 1 if now < self.best else 0
            assert self.dips <= 9 and now > self.best - 100_000, (step, self.best, was, ram)
        self.best = max(self.best, now)
        if ram["flying"] and was["flying"]:
            for name in ("power", "gems", "option", "respawns"):
                if ram[name] != was[name]:
                    up = ram[name] > was[name]
                    self.changes[f"{name} {'up' if up else 'down'}"] += 1
                    if name in ("gems", "respawns"):  # one by one; the gems back to 0 at a level
                        assert ram[name] == (was[name] + 1 if up else 0), (step, was, ram)
            if ram["weapon"] != was["weapon"]:
                self.picked += 1
                if not items_near_ship(memory_before):
                    self.loose.append(step)


def items_near_ship(memory):
    """The kinds of the letters, gems and numbers (README.md, "Items") within 40 pixels of the
    ship."""
    x, y, kind, what = 0x11F0, 0x1160, 0x1100, 0x1250
    return [
        memory[kind + slot]
        for slot in range(1, 48)
        if memory[what + slot] == 0x2B
        and memory[kind + slot] in (0x08, 0x19, 0x1A, 0x1B)
        and abs(memory[x + slot] - memory[x]) <= 40
        and abs(memory[y + slot] - memory[y]) <= 40
    ]


class Paid:
    """The game's variables on every frame that `run` plays from now on, none of them paid."""

    def __init__(self, env):
        self.core, self.config, self.demos = env._core, env.config, 0
        self.ram, _ = self.core.read_ram(self.config)

    def run(self, buttons: int, frames: int) -> None:
        for _ in range(frames):
            self.core.run_inputs([(buttons, 1)])
            was, now = self.ram, self.core.read_ram(self.config)[0]
            stages, points = stages_cleared(was, now), points_gained(was, now)
            # In a soft reset's first frames a ship may still be hit or score.
            played = was["playing"] and was["flying"] and now["playing"]
            assert not stages and points <= 2000 * played, (was, now)
            assert played or not lost_a_life(was, now), (was, now)
            self.demos += not now["playing"] and now["area"] > max(was["area"], 1)
            self.ram = now

    def new_game(self) -> None:
        """Run, pressed again and again, skips the intro and starts a game from the title."""
        for _ in range(20):
            self.run(START, 4)
            if self.ram["playing"]:
                break
            self.run(0, 60)
        for _ in range(700):
            if self.ram["flying"]:
                break
            self.run(0, 1)
        ram = self.ram
        assert ram["playing"] and ram["flying"], ram
        assert (ram["score"], ram["stage"], ram["lives"]) == (0, 1, 2), ram


def after_the_ending(env) -> None:
    """Without input to the title and its demos, then a new game: the score and the area of the game
    that was cleared aren't paid again, nor the demos'."""
    paid = Paid(env)
    paid.run(0, 60000)
    assert paid.demos and not paid.ram["playing"] and not paid.ram["cleared"], paid.ram
    paid.new_game()


START, SELECT = 1 << 3, 1 << 2


def test_a_new_game_after_game_over_or_a_soft_reset_pays_nothing(rom, core):
    """From a game lost in Area 2, by GAME OVER on its last screen to the title: a new game at once,
    with the intro skipped, and after the demos. Then after the game's soft reset (Run with Select),
    at GAME OVER and in Area 2. From Run on, `playing` is 1 for up to 157 frames with the old
    points."""
    env, _, _ = _env(rom, core, credits=1)
    rng = random.Random(0)
    try:
        _, info = env.reset()
        for step in itertools.count():
            if env._core.memory(2)[INVINCIBLE] != 0xFF:
                poke_work_ram(env, INVINCIBLE, 0xFF)
            if step % 20 == 0:
                direction = rng.randrange(9)
            _, _, over, _, info = env.step(direction * 16 + SHOT)
            assert not over and step < 20_000
            if info["ram"]["stage"] == 2 and info["ram"]["mode"] == 0:
                break
        poke_work_ram(env, INVINCIBLE, 0)
        in_play = env._core.serialize()
        while not over:
            _, _, over, _, info = env.step(SHOT)
        assert info["ram"]["game_over"] and info["ram"]["score"] > 50_000, info["ram"]
        lost = env._core.serialize()
        for demo in (0, 9000):
            env._core.unserialize(lost)
            paid = Paid(env)
            paid.run(0, 720)
            for buttons, frames in ((SELECT, 4), (0, 20), (START, 8), (0, 200 + demo)):
                paid.run(buttons, frames)
            assert not paid.ram["playing"] and paid.ram["points"] > 50_000, paid.ram
            assert bool(paid.demos) == bool(demo)
            paid.new_game()
        for state in (lost, in_play):
            env._core.unserialize(state)
            paid = Paid(env)
            paid.run(START, 10)
            paid.run(START | SELECT, 10)
            paid.run(0, 400)
            assert not paid.ram["playing"], paid.ram
            paid.new_game()
    finally:
        env.close()


def test_gunhed_s_ram_through_a_whole_game(rom, core):
    """Gunhed's RAM rules over a scripted game to its ending, on two credits: the shot held and
    a seeded random direction every 20 steps, from the reset. Credit 1 plays invincible (the
    cheat byte) through Area 1, then without it from Area 2 until its three ships are lost;
    the continue keeps Area 2, and credit 2 plays invincible to the ending. `stage` goes up by
    one at each of Areas 1 to 8's clears (with `mode` 0x80) and never down before the ending;
    `playing` reads 1 throughout but at the ending; `cleared` reads 1 only there, where the
    episode ends with ships left, on the step `stage` goes back to 1. Every step's reward
    is the `[reward]` table's, and no ship is lost outside play. Only boss kills score 100000
    points or more in a step: Areas 4 to 8's (up to 500000, 2.0 reward) and the last boss's
    10000000 (40.0), once. Takes about 80 seconds."""
    env, _, _ = _env(rom, core, credits=2)
    rng = random.Random(0)
    try:
        _, info = env.reset()
        deaths, stages, credit_2, most_points, bonuses, ending = [], [], None, 0, [], None
        before = dict(info["ram"])
        course = Course(before, env.memory(2))
        for step in itertools.count(1):
            invincible = before["stage"] == 1 or credit_2 is not None
            if invincible != (env._core.memory(2)[INVINCIBLE] == 0xFF):
                poke_work_ram(env, INVINCIBLE, 0xFF if invincible else 0)
            if step % 20 == 1:
                direction = rng.randrange(9)
            _, reward, terminated, truncated, info = env.step(direction * 16 + SHOT)
            ram, terms = info["ram"], info["reward_terms"]
            expected = terms["stage_clear"] - terms["life_loss"] + POINT * terms["score"]
            assert reward == pytest.approx(expected), (step, reward, terms)
            if terms["score"] >= 100_000:
                bonuses.append((step, terms["score"]))
            else:
                most_points = max(most_points, terms["score"])
            assert not truncated
            course.step(step, dict(ram), env.memory(2), info["credit"] == 2 and credit_2 is None)
            assert ram["playing"] == 1 - ram["cleared"], (step, ram)
            assert (ram["score"], ram["stage"]) == (ram["points"], ram["area"]), (step, ram)
            if ram["lives"] < before["lives"]:
                assert terms["life_loss"] == 1, (step, before, ram)
            if credit_2 is None and info["credit"] == 2:
                credit_2 = step
                assert terms["life_loss"] == 1 and ram["lives"] == 2, (step, terms, ram)
                assert ram["stage"] == before["stage"] == 2, "a continue keeps the area"
            elif credit_2 is None and terms["life_loss"]:
                deaths.append((step, ram["lives"]))
            if ram["stage"] > before["stage"]:
                assert ram["stage"] == before["stage"] + 1 == len(stages) + 2, (step, ram)
                assert terms["stage_clear"] == 1 and ram["mode"] == 0x80, (step, terms, ram)
                stages.append(step)
            elif ram["stage"] < before["stage"]:
                assert (before["stage"], ram["stage"], ram["mode"]) == (9, 1, 0x80), (step, ram)
                assert terms["stage_clear"] == 0
                ending = step
            assert ram["game_over"] == 0, (step, ram)  # ships left, or a continue on its step
            assert terminated == bool(ram["cleared"]), (step, ram)
            if terminated:
                assert ram["lives"] > 0 and ram["stage"] == 1, ram
                assert step == ending, (ending, step)
                break
            assert step < 100_000, "no ending"
            before = dict(ram)
        after_the_ending(env)
    finally:
        env.close()
    observed = {
        "deaths": deaths,
        "continue": credit_2,
        "stages": stages,
        "ending": ending,
        "cleared": step,
        "most_points": most_points,
        "bonuses": bonuses,
        "held": course.held,
        "back": course.back,
        "weapons": (course.picked, course.loose),
        "changes": dict(course.changes),
    }
    assert observed == GUNHED_GAME, str(observed)


def test_a_lost_ship_comes_back_in_place_while_respawns_are_left(rom, core):
    """At Area 1's boss with 2 `respawns` (written), two ships come back in the fight and use
    them up; the third lost ship starts the section again (README.md, "The stage's position")."""
    env, _, _ = _env(rom, core, credits=1)
    rng = random.Random(4)
    try:
        _, info = env.reset()
        course = Course(info["ram"], env.memory(2))
        for step in range(5700):
            if step % 20 == 0:
                direction = rng.randrange(9)
            if step < 5200:
                poke_work_ram(env, INVINCIBLE, 0xFF)
            if step == 5200:
                poke_work_ram(env, 0x389, 2)
                course.before["respawns"] = 2
            _, _, terminated, _, info = env.step(direction * 16 + SHOT)
            assert not terminated, (step, info["ram"])
            course.step(step, dict(info["ram"]), env.memory(2), False)
    finally:
        env.close()
    assert course.back == [(1203120, 1203120), (1203120, 1203120), (1203120, 1200248)]


def test_the_attract_demo_is_not_play(rom, core):
    """From power-on with no input the attract demo plays, losing ships and reaching its own
    GAME OVERs (frames 9855 and 16757); `playing` reads 0 there (the state byte is 0 on
    the title reached without input, 1 in the demo), so no death counts, and it turns 1 at Run
    on the title in the reset script."""
    env, _, _ = _env(rom, core, credits=1)
    config = env.config
    try:
        env._core.reset()
        before, falls, areas = None, [], 0
        for frame in range(1, 17001):
            env._core.run_inputs([(0, 1)])
            ram, _ = env._core.read_ram(config)
            if before is not None and (
                ram["lives"] < before["lives"] or ram["game_over"] > before["game_over"]
            ):
                falls.append(frame)
                assert before["playing"] == 0 and ram["cleared"] == 0, (frame, before, ram)
            assert (ram["playing"], ram["score"], ram["stage"]) == (0, 0, 1), (frame, ram)
            areas += before is not None and ram["area"] > max(before["area"], 1)
            before = ram
        assert areas > 0, "the demo goes on to a later area"
        assert len(falls) >= 6, falls  # two demo games: two spares and a GAME OVER each
        env._core.reset()
        playing = []
        for buttons, frames in config.reset_inputs:
            for _ in range(frames):
                env._core.run_inputs([(buttons, 1)])
                playing.append(env._core.read_ram(config)[0]["playing"])
        assert playing.index(1) + 1 == 131 and all(playing[130:]), "Run on the title"
    finally:
        env.close()
