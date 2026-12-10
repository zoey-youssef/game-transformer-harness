"""games/zanac on the real core and the user's ROM: a scripted session from the reset that
scores, loses every ship and ends at GAME OVER, then replays its recording (docs/games.md,
"Adding a game"). Skips without the ROM or the pinned core, as on CI (docs/testing.md)."""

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
from gtharness.shards import Shard, ShardOptions, export_shards
from ram_support import poke_work_ram

FRAMESKIP = 4
OBS = (84, 84)
SHOT = 1  # flat action: no direction, the shot slot (game.toml: b)
LEFT = 7 * 16  # flat action: left, no button (docs/actions.md)
SHOOTING_STEPS = 150  # the score reads 230 after them
SEARCHES = GAMES_DIR / "zanac" / "searches"
SCORE_WEIGHT = 0.000025  # game.toml's [reward] score weight


def test_a_scripted_session_scores_dies_ends_and_replays(rom, core, tmp_path: Path):
    content = rom("zanac")
    core_path = core("zanac")
    env = RetroEnv.from_game(
        "zanac",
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
            "lives": 3,
            "stage": 1,
            "playing": 1,
            "game_over": 0,
            "area_playing": 0,
        }

        # Shoot from where the ship starts: the digits of the score read as the HUD's number.
        total = 0.0
        for _ in range(SHOOTING_STEPS):
            _, reward, terminated, _, info = env.step(SHOT)
            total += reward
            assert not terminated
        assert_ram(info["ram"], "score", 230)
        assert total == 230, "score_delta pays the score's rise"
        assert_ram(info["ram"], "lives", 2)  # the first ship went at step 52

        # Keep shooting: each hit costs a ship, and the third (the first was lost above) ends the
        # game.
        deaths = []
        steps = SHOOTING_STEPS
        terminated = truncated = False
        while not (terminated or truncated):
            lives = info["ram"]["lives"]
            _, reward, terminated, truncated, info = env.step(SHOT)
            total += reward
            steps += 1
            if info["ram"]["lives"] < lives:
                deaths.append((steps, info["ram"]["lives"]))
            assert steps < 2000, "no GAME OVER"
        assert deaths == [(215, 1), (283, 0)]
        assert terminated and not truncated
        assert (steps, info["episode_frame"]) == (283, 1262)
        assert_ram(info["ram"], "lives", 0)
        assert info["ram"]["game_over"] == 1
        assert_ram(info["ram"], "stage", 1)
        assert_ram(info["ram"], "score", 1470)
        assert total == 1470
    finally:
        env.close()

    (path,) = env.recordings
    game = _native.GameConfig.load(GAMES_DIR / "zanac" / "game.toml")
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
        assert (replay.frames, replay.steps) == (284 * FRAMESKIP, 284), "the reset, then 283"
        assert replay.run_to_end() == replay.frames
    finally:
        replay.close()


def ship_x(env: RetroEnv) -> int:
    """The ship's x from the sprite copy at $0200 (4 bytes each: y, tile, attributes, x): its
    left half is the sprite with a ship tile (0x14 to 0x26) at y 152, the row it flies on."""
    oam = env.memory(2)[0x200:0x300]
    xs = [oam[i + 3] for i in range(0, 256, 4) if oam[i] == 152 and oam[i + 1] in range(0x14, 0x28)]
    assert xs, "no ship sprite"
    return min(xs)


def test_the_ship_answers_the_d_pad_from_the_first_action(rom, core):
    """The reset script ends where the ship first answers the d-pad: after one step holding
    left the ship is left of where it stands without input (118 against 128 at frameskip 4)."""
    rom("zanac")
    core_path = core("zanac")
    positions = {}
    for name, action in {"still": 0, "left": LEFT}.items():
        env = RetroEnv.from_game(
            "zanac",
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
            env.reset()
            env.step(action)
            positions[name] = ship_x(env)
        finally:
            env.close()
    assert positions["left"] < positions["still"], positions


def test_an_area_clear_does_not_end_the_episode(rom, core):
    """`area_playing` drops while an area is cleared (`playing` stays 1), `stage` rises and
    the episode goes on. From a savestate ~600 frames before Area 1's clear (with many ships,
    so the ship survives the wait), sitting still, the clear plays out into Area 2."""
    rom("zanac")
    core_path = core("zanac")
    state = SEARCHES / "states" / "area1-end.state"
    if not state.is_file():
        pytest.skip(f"zanac: {state.name} isn't there (games/zanac/README.md)")
    env = RetroEnv.from_game(
        "zanac",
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
        assert_ram(info["ram"], "playing", 1)
        previous = (info["ram"]["area_playing"], info["ram"]["stage"])
        for step in range(1, 301):
            _, _, terminated, _, info = env.step(0)
            assert not terminated
            assert_ram(info["ram"], "playing", 1)
            now = (info["ram"]["area_playing"], info["ram"]["stage"])
            if now != previous:
                changes.append((step, *now))
            previous = now
    finally:
        env.close()
    # (step, area_playing, stage): the clear starts, the area number rises, Area 2 plays.
    assert changes == [(164, 0, 1), (241, 0, 2), (254, 1, 2)]


@pytest.mark.parametrize("name", ["lives", "stage", "area_playing"])
def test_search_script_finds_the_configs_address(rom, core, name: str):
    """Each script in games/zanac/searches/ narrows to its game.toml variable (`stage` also
    to 0x91 and `area_playing` to 0x31b, which hold the same values: nothing the scripts watch tells
    them apart), rerun so a core bump that moves them is caught. The score has none: it is
    digit bytes, which a search can't find, nor has `playing`, a mode byte found by dumping
    the RAM (games/zanac/README.md)."""
    rom("zanac")
    core_path = core("zanac")
    script = SEARCHES / f"{name}.toml"
    states = [
        SEARCHES / step["state"]
        for step in tomllib.loads(script.read_text())["step"]
        if "state" in step
    ]
    missing = [state.name for state in states if not state.is_file()]
    if missing:
        pytest.skip(
            f"zanac: {name}.toml's savestates {missing} aren't there (games/zanac/README.md)"
        )
    env = RetroEnv.from_game(
        "zanac",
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
    variable = tomllib.loads((GAMES_DIR / "zanac" / "game.toml").read_text())["ram"][name]
    offsets = {(c["memory"], c["offset"]) for c in found}
    copies = {"stage": {("system_ram", 0x91)}, "area_playing": {("system_ram", 0x31B)}}
    copies = copies.get(name, set())
    assert offsets == {(variable["memory"], variable["offset"])} | copies
    assert (variable["size"], variable["encoding"]) in {(c["size"], c["encoding"]) for c in found}


def _reward_env(rom, core, credits, record=None):
    """Zanac on the pinned core with its `[reward]` table (game.toml) as the reward."""
    content = rom("zanac")
    core_path = core("zanac")
    config = _native.GameConfig.load(GAMES_DIR / "zanac" / "game.toml")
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
        game_id="zanac",
    )
    return env, content, core_path


def test_zanac_s_reward_on_one_credit(rom, core):
    """Zanac's `[reward]` table on one credit, as training runs it: every step's reward is -1.0
    per ship lost plus 0.000025 per point; each of the three ships gives exactly one -1.0 on
    the step `lives` falls, the last on the GAME OVER step, where `game_over` goes 1 with it
    and is counted once; the score terms sum to the final score."""
    env, _, _ = _reward_env(rom, core, credits=1)
    try:
        weights = env.config.reward_weights
        assert weights == {"stage_clear": 1.0, "life_loss": -1.0, "score": SCORE_WEIGHT}
        _, info = env.reset()
        losses, points, total = [], 0, 0.0
        for step in itertools.count(1):
            before = info["ram"]
            _, reward, terminated, truncated, info = env.step(SHOT)
            ram, terms = info["ram"], info["reward_terms"]
            assert not truncated
            assert reward == pytest.approx(-terms["life_loss"] + SCORE_WEIGHT * terms["score"])
            assert terms["life_loss"] == int(ram["lives"] == before["lives"] - 1), (step, ram)
            assert terms["stage_clear"] == 0 and terms["score"] == ram["score"] - before["score"]
            total += reward
            points += terms["score"]
            if terms["life_loss"]:
                losses.append((step, ram["lives"], ram["game_over"]))
            if terminated:
                break
            assert step < 2000, "no GAME OVER"
    finally:
        env.close()
    # The session of test_a_scripted_session_scores_dies_ends_and_replays: the same steps.
    assert losses == [(52, 2, 0), (215, 1, 0), (283, 0, 1)], losses
    assert step == 283
    assert points == info["ram"]["score"] == 1470
    assert total == pytest.approx(-3.0 + SCORE_WEIGHT * 1470)


def test_zanac_continues_and_its_recording_replays_through_them(rom, core, tmp_path):
    """With two credits the env runs Zanac's continue script (game.toml: CONTINUE on the title's
    menu) at the first GAME OVER: the game goes on in the same area with 3 ships and the score
    at 0, `game_over` back to 0, to the second GAME OVER. The continue's step counts the last
    ship of credit 1 once, and the score terms sum to both credits' scores (the reset to 0 is
    not a loss). The recording marks the continue and exports in a fresh process without a
    desync, the `playing` filter going past it."""
    record = Record(
        directory=tmp_path / "recordings",
        recorder="scripted",
        player="unit test",
        license="CC0-1.0",
        checks_every=60,
    )
    env, content, core_path = _reward_env(rom, core, credits=2, record=record)
    try:
        _, info = env.reset()
        credits, total, sums, scores = [], 0.0, dict.fromkeys(TERMS, 0), []
        for step in itertools.count(1):
            before = info["ram"]
            _, reward, terminated, truncated, info = env.step(SHOT)
            assert not truncated
            terms = info["reward_terms"]
            total += reward
            sums = {name: sums[name] + terms[name] for name in TERMS}
            if info["credit"] == 2 and not credits:
                credits.append((step, dict(info["ram"])))
                scores.append(before["score"] + terms["score"])
                assert terms["life_loss"] == 1, terms
            if terminated:
                break
            assert step < 4000, "no second GAME OVER"
        ((continued, ram),) = credits
        assert continued == 283, "credit 1 ends where the one-credit session does"
        assert ram == {
            "score": 0,
            "lives": 3,
            "stage": 1,
            "playing": 1,
            "game_over": 0,
            "area_playing": 0,
        }
        assert info["credit"] == 2 and info["ram"]["lives"] == 0 and info["ram"]["game_over"] == 1
        final = info["ram"]["score"]
        assert scores == [1470] and final > 100, (scores, final)
        assert sums == {"stage_clear": 0, "life_loss": 6, "score": 1470 + final}, sums
        assert total == pytest.approx(-6.0 + SCORE_WEIGHT * (1470 + final))
    finally:
        env.close()
    (path,) = env.recordings
    continues = tomllib.loads((path / _native.META_TOML).read_text())["credit"]["continues"]
    assert len(continues) == 1
    (result,) = export_shards(
        [path],
        tmp_path / "shards",
        core_path.parent.parent,
        ShardOptions(
            obs_size=(16, 16),
            crop="game",
            orientation="game",
            frameskip="recorded",
            filter="playing",
            chunk_samples=256,
            interpolation="area",
            maxpool=False,
            grayscale=False,
            sprites=False,
            sprite_masks=False,
        ),
        jobs=1,
        rom_dir=content.parent,
        core_path=core_path,
    )
    assert result.error is None, result.error
    with Shard(result.shard) as shard:
        credit = shard.credit
        assert credit[0] == 1 and credit[-1] == 2
        names = list(shard.meta["ram_names"])
        (ends,) = shard.continue_ram.tolist()
        assert dict(zip(names, ends, strict=True))["lives"] == 0, "the GAME OVER it continues"


def test_zanac_s_area_clear_reward_and_a_continue_in_area_2(rom, core):
    """An area clear and a continue in a later area on the real game, from the reset, with no
    savestate. On two credits a ship that shoots and moves at random through Area 1, kept
    alive by setting `lives` back to 3 in the core's savestate (the work RAM is in it
    verbatim) whenever it falls: the step `stage` goes up is +1.0 (`stage_clear`) exactly
    once, `area_playing` drops before it while `playing` stays 1, every ship lost is one
    -1.0, and no step scores more than 1000 points (0.025). Once Area 2 plays the ship is
    left to lose its ships: the continue (game.toml) takes CONTINUE, not GAME START, so
    credit 2 starts in Area 2 again, with 3 ships and the score at 0, its step counting
    credit 1's last ship once."""
    env, _, _ = _reward_env(rom, core, credits=2)
    rng = random.Random(1)
    try:
        _, info = env.reset()
        stages, drops, losses, most_points = [], [], 0, 0
        area_2 = None  # the step Area 2 first plays, from which no ship is given back
        for step in itertools.count(1):
            if step % 20 == 1:
                direction = rng.randrange(9)
            before = info["ram"]
            _, reward, terminated, truncated, info = env.step(direction * 16 + step % 2)
            ram, terms = info["ram"], info["reward_terms"]
            assert not (terminated or truncated) and ram["playing"] == 1, (step, ram)
            expected = terms["stage_clear"] - terms["life_loss"] + SCORE_WEIGHT * terms["score"]
            assert reward == pytest.approx(expected), (step, reward, terms)
            if info["credit"] == 2:
                break
            assert terms["life_loss"] == int(ram["lives"] == before["lives"] - 1), (step, ram)
            losses += terms["life_loss"]
            most_points = max(most_points, terms["score"])
            if terms["stage_clear"]:
                stages.append((step, terms["stage_clear"], ram["stage"]))
            if before["area_playing"] and not ram["area_playing"]:
                drops.append(step)
            if area_2 is None and ram["stage"] == 2 and ram["area_playing"]:
                area_2 = step
            if area_2 is None and ram["lives"] < 3:
                poke_work_ram(env, 0x32, 3)  # game.toml: [ram.lives]
            assert step < 7000, "no continue in Area 2"
    finally:
        env.close()
    # Area 1's play flag drops as its clear starts, and `stage` rises 78 steps later, as
    # Area 2's banner starts: the one stage_clear.
    assert stages == [(4892, 1, 2)] and drops == [4814], (stages, drops)
    # 36 ships lost (and given back) in Area 1, then Area 2's first two.
    assert area_2 == 4904 and losses == 38, (area_2, losses)
    # The most points one step scores here: 0.025 at the score weight.
    assert most_points == 1000, most_points
    # The continue: CONTINUE restarts Area 2 (GAME START would be Area 1), 3 ships, score 0.
    assert (step, terms["life_loss"], terms["stage_clear"]) == (5247, 1, 0), (step, terms)
    assert ram == {
        "score": 0,
        "lives": 3,
        "stage": 2,
        "playing": 1,
        "game_over": 0,
        "area_playing": 0,
    }
