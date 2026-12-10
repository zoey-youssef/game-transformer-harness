"""games/gunhed on the real core and the user's ROM: a scripted session from the reset that
scores, loses every ship and ends at GAME OVER, then replays its recording (docs/games.md,
"Adding a game"); the `[reward]` table on one credit; a continue and its recording; the RAM
rules over a whole game to the ending; the attract demo kept out by `playing`. Skips without
the ROM or the pinned core, as on CI (docs/testing.md)."""

import itertools
import random
import tomllib
from pathlib import Path

import pytest

from gtharness import _native
from gtharness.env import GAMES_DIR, RetroEnv
from gtharness.ramsearch import assert_ram, run_script
from gtharness.record import Record, Replayer
from gtharness.rewards import TERMS, GameReward, score_delta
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
            "score": 0,
            "lives": 2,
            "bombs": 3,
            "stage": 1,
            "mode": 0,
            "game_over": 0,
            "playing": 1,
            "cleared": 0,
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


@pytest.mark.parametrize("name", ["score", "lives", "bombs", "mode", "stage"])
def test_search_script_finds_the_configs_address(rom, core, name: str):
    """Each script in games/gunhed/searches/ narrows to its game.toml variable alone: the
    evidence for the addresses, rerun so a core bump that moves them is caught."""
    rom("gunhed")
    core_path = core("gunhed")
    script = SEARCHES / f"{name}.toml"
    states = [
        SEARCHES / step["state"]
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
}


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
            assert ram["playing"] == 1 - ram["cleared"], (step, ram)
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
    }
    assert observed == GUNHED_GAME, str(observed)


def test_the_attract_demo_is_not_play(rom, core):
    """From power-on with no input the attract demo plays, losing ships and reaching its own
    GAME OVERs (frames 9855 and 16757); `playing` reads 0 there (the state byte is 0 on
    the title reached without input, 1 in the demo), so no death counts, and it turns 1 at Run
    on the title in the reset script."""
    env, _, _ = _env(rom, core, credits=1)
    config = env.config
    try:
        env._core.reset()
        before, falls = None, []
        for frame in range(1, 17001):
            env._core.run_inputs([(0, 1)])
            ram, _ = env._core.read_ram(config)
            if before is not None and (
                ram["lives"] < before["lives"] or ram["game_over"] > before["game_over"]
            ):
                falls.append(frame)
                assert before["playing"] == 0 and ram["cleared"] == 0, (frame, before, ram)
            assert ram["playing"] == 0, (frame, ram)
            before = ram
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
