"""games/truxton-md on the real core and the user's ROM (docs/games.md, "Adding a game"): the
ROM audit, a random-play capture that replays, the buttons and the reset; then the RAM rules: a
scripted credit whose every lost ship counts once, a continue and its recording, a whole game to
its ending, a round clear and the ending frame by frame, and the attract demo kept out by
`playing`. Skips without the ROM or the pinned core, as on CI (docs/testing.md)."""

import itertools
import random
import tomllib

import numpy as np
import pytest

from gtharness import _native
from gtharness.capture import capture
from gtharness.cli import audit
from gtharness.env import GAMES_DIR, RetroEnv
from gtharness.errors import HarnessError
from gtharness.ramsearch import assert_ram, run_script
from gtharness.record import Record, Replayer
from gtharness.rewards import TERMS, GameReward, lost_a_life
from ram_support import poke_work_ram

GAME = "truxton-md"
FRAMES = 3000
OBS = (84, 84)


def test_the_audit_finds_the_rom(rom, core):
    content = rom(GAME)
    data = core(GAME).parent.parent
    report = audit(data, content.parent, GAMES_DIR, [GAME])
    assert report["games"][GAME]["status"] == "ok"


def test_a_random_play_capture_replays_without_desync(rom, core, tmp_path):
    content = rom(GAME)
    core_path = core(GAME)
    data = core_path.parent.parent
    path = capture(
        GAME,
        data,
        tmp_path,
        script="random-play",
        frames=FRAMES,
        frameskip=1,
        seed=0,
        license="CC0-1.0",
        checks_every=60,
        rom_dir=content.parent,
        core_path=core_path,
    )
    game = _native.GameConfig.load(GAMES_DIR / GAME / "game.toml")
    replay = Replayer(
        path, core_path, content, data / "system", *OBS, game.crop, game.orientation, "area"
    )
    try:
        # A desync check fails with DesyncError at its frame; there is none.
        assert replay.run_to_end() == replay.frames
        assert replay.frames >= FRAMES
    finally:
        replay.close()


def test_shot_and_bomb_act_in_play(rom, core):
    """From one savestate of the first stage, the frames differ with shot held, with bomb held
    and with neither, and a replay of the same input matches (so the difference is the button)."""
    rom(GAME)
    core_path = core(GAME)
    env = RetroEnv.from_game(
        GAME,
        core_path.parent.parent,
        frameskip=1,
        obs_size=OBS,
        action_format="flat",
        reward=lambda _previous, _current: 0.0,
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
        for _ in range(220):  # past the launch, with enemies on the screen
            env.step(0)
        state = env.save_state()

        def frames(action):
            env.reset(options={"state": state})
            out = []
            for _ in range(60):
                obs, *_ = env.step(action)
                out.append(np.array(obs))
            return np.stack(out)

        def changed(frames_a, frames_b):
            """The share of pixel values that differ, over all 60 frames."""
            return float(np.mean(frames_a != frames_b))

        none, shot, bomb = frames(0), frames(1), frames(2)  # slot 0 shot, slot 1 bomb
        assert np.array_equal(frames(0), none), "the same input must reproduce the frames"
        # Measured at 84x84: shot 0.0053 (a few bullets; shot on Y gives 0.0017), bomb 0.199 (the
        # screen-clear), so the thresholds keep a margin on both sides. A swapped map or shot on
        # the Genesis A button (RetroPad Y, which barely changes the picture) fails one of them.
        shot_share, bomb_share = changed(shot, none), changed(bomb, none)
        assert 0.003 < shot_share < 0.05, f"shot changed {shot_share:.4f} of the picture"
        assert bomb_share > 0.1, f"bomb changed {bomb_share:.4f} of the picture"
    finally:
        env.close()


SEARCHES = GAMES_DIR / GAME / "searches"
POINT = 0.000005  # the `[reward]` table's score weight (game.toml)
SHOT = 1  # flat action: no direction, the shot slot
# Work-RAM bytes the tests write (README.md, "Invincibility").
FLAGS, SPARES, SECTION, ROUND, HITBOX = 0x00, 0x4E, 0x32, 0x36, 0xC9
INVINCIBLE, HIT = 0x08, 0x40  # bits of FLAGS and HITBOX


def _env(rom, core, credits, frameskip=4, record=None):
    """Truxton on the pinned core with its own reward (`GameReward`, the `[reward]` table)."""
    content = rom(GAME)
    core_path = core(GAME)
    config = _native.GameConfig.load(GAMES_DIR / GAME / "game.toml")
    return RetroEnv(
        config,
        core_path=core_path,
        content_path=content,
        system_dir=core_path.parent.parent / "system",
        frameskip=frameskip,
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
        game_id=GAME,
    )


def _record(directory):
    return Record(
        directory=directory,
        recorder="scripted",
        player="scripted",
        license="CC0-1.0",
        checks_every=60,
    )


def _replays(rom, core, path):
    """Replays a recording to its end: a desync check fails with DesyncError at its frame."""
    core_path = core(GAME)
    game = _native.GameConfig.load(GAMES_DIR / GAME / "game.toml")
    system = core_path.parent.parent / "system"
    replay = Replayer(
        path, core_path, rom(GAME), system, 16, 16, game.crop, game.orientation, "area"
    )
    try:
        assert replay.run_to_end() == replay.frames
        return replay.frames
    finally:
        replay.close()


def _set_bit(env, offset, bit, on=True):
    byte = env._core.memory(2)[offset]
    poke_work_ram(env, offset, byte | bit if on else byte & ~bit)


def test_the_reset_ends_on_the_first_frame_that_answers(rom, core):
    """The d-pad moves the ship from the first frame after the reset script; pressed one frame
    earlier it does nothing. The ship is out then (`playing`), with three ships in all."""
    env = _env(rom, core, credits=1)
    try:
        script = env.config.reset_inputs
        (last, frames) = script[-1]
        assert last == 0 and sum(n for _, n in script) == 450
        right = 1 << 7  # RetroPad right

        def ship(*inputs):
            env._core.reset()
            env._core.run_inputs([*script[:-1], *inputs])
            return bytes(env._core.memory(2)[0xB0:0xD0])  # the ship's object, its position in it

        idle = ship((0, frames + 13))
        assert ship((0, frames), (right, 1), (0, 12)) != idle
        assert ship((0, frames - 1), (right, 1), (0, 13)) == idle

        _, info = env.reset()
        assert info["ram"] == {
            "score": 0,
            "lives": 3,
            "spares": 2,
            "bombs": 3,
            "continues": 6,
            "playing": 1,
            "game_over": 0,
            "cleared": 0,
            "stage": 0,
            "round": 0,
            "round_stage": 0,
            "section": 0,
            "mode": 3,
            "flags": 4,
            "exploding": 0,
            "launch": 3,
        }
    finally:
        env.close()


# Holding the shot from the reset at the pin: each ship's hit as (step, `lives`, `game_over`),
# and the score.
TRUXTON_CREDIT = ([(650, 2, 0), (1099, 1, 0), (1548, 0, 1)], [(684, 1), (1133, 0)], 1613, 21240)


def test_every_lost_ship_counts_once_on_one_credit(rom, core, tmp_path):
    """The shot held from the reset until GAME OVER: the score rises, each of the three ships
    gives one -1.0 on the step it is hit, the last included, and the next ship's launch, which
    takes a spare, gives none. Every step's reward is the `[reward]` table's. The recording
    replays."""
    env = _env(rom, core, credits=1, record=_record(tmp_path))
    try:
        assert env.config.reward_weights == {"stage_clear": 1.0, "life_loss": -1.0, "score": POINT}
        _, info = env.reset()
        losses, launches, points = [], [], 0
        for step in itertools.count(1):
            before = info["ram"]
            _, reward, terminated, truncated, info = env.step(SHOT)
            ram, terms = info["ram"], info["reward_terms"]
            assert not truncated
            assert reward == pytest.approx(-terms["life_loss"] + POINT * terms["score"])
            assert terms["stage_clear"] == 0
            if terms["life_loss"]:
                losses.append((step, ram["lives"], ram["game_over"]))
                assert (before["playing"], ram["playing"]) == (1, 0), "not in play as it explodes"
            if ram["spares"] < before["spares"]:
                launches.append((step, ram["spares"]))
                assert terms["life_loss"] == 0 and ram["lives"] == before["lives"], (step, ram)
            points += terms["score"]
            if terminated:
                break
            assert step < 3000, "no GAME OVER"
    finally:
        env.close()
    assert_ram(info["ram"], "score", lambda score: score == points)
    observed = (losses, launches, step, points)
    assert observed == TRUXTON_CREDIT, str(observed)
    (path,) = env.recordings
    assert _replays(rom, core, path) == (step + 1) * 4, "the reset's step, then the rest"


# The continue test at the pin: the continue's (step, episode frame), the second GAME OVER's.
TRUXTON_CONTINUE = ((445, 2468), (889, 4244))


def test_a_continue_goes_on_and_its_recording_replays(rom, core, tmp_path):
    """Sitting still from the reset on two credits: when the scene ends with no ship left the
    env runs the continue script on that step, which counts nothing (the last ship counted at its
    hit); three ships are back with the score at 0. Six ships are lost in all."""
    env = _env(rom, core, credits=2, record=_record(tmp_path))
    try:
        _, info = env.reset()
        continued, sums = None, dict.fromkeys(TERMS, 0)
        for step in itertools.count(1):
            _, _, terminated, truncated, info = env.step(0)
            assert not truncated
            ram, terms = info["ram"], info["reward_terms"]
            sums = {name: sums[name] + terms[name] for name in TERMS}
            if info["credit"] == 2 and continued is None:
                continued = (step, info["episode_frame"])
                assert terms["life_loss"] == terms["stage_clear"] == 0, terms
                assert sums["life_loss"] == 3, sums
                assert (ram["lives"], ram["spares"], ram["bombs"], ram["score"]) == (3, 2, 3, 0)
                assert (ram["playing"], ram["game_over"], ram["continues"]) == (1, 0, 5), ram
            if terminated:
                break
            assert step < 3000, "no second GAME OVER"
        assert (info["credit"], ram["lives"], ram["game_over"]) == (2, 0, 1)
        assert sums["life_loss"] == 6 and sums["stage_clear"] == 0, sums
        observed = (continued, (step, info["episode_frame"]))
        assert observed == TRUXTON_CONTINUE, str(observed)
    finally:
        env.close()
    (path,) = env.recordings
    credit = tomllib.loads((path / _native.META_TOML).read_text())["credit"]
    assert len(credit["continues"]) == 1
    _replays(rom, core, path)


# The extra-ship test at the pin, in steps after the hit: the ship earned, its launch, its own hit,
# the continue.
EXTRA_SHIP = ([(1, 0, 1, 1), (165, 0, 1, 1)], [4, 34, 230])


def test_an_extra_ship_earned_as_the_last_one_explodes_goes_on(rom, core):
    """The last ship is hit just below an extra ship's score (written into RAM) as its bomb still
    scores: the ship earned is launched, so the credit isn't over, no continue script runs in live
    play, and the hit counts once. The extra ship, left to the enemies, counts once
    more, and the credit ends 65 steps later, where the continue comes."""
    env = _env(rom, core, credits=2)
    rng = random.Random(0)
    try:
        _, info = env.reset()
        for step in range(1, 901):  # invincible to where a bomb hits something
            if info["ram"]["playing"] and not info["ram"]["flags"] & INVINCIBLE:
                _set_bit(env, FLAGS, INVINCIBLE)
            if step % 10 == 1:
                direction = rng.randrange(9)
            _, _, _, _, info = env.step(direction * 16 + SHOT * (step % 2))
        for step in range(6):
            env.step(2 if step == 0 else 0)  # slot 1: the bomb
        for i, digits in enumerate(bytes.fromhex("00006999")):  # 69990; an extra ship at 70000
            poke_work_ram(env, 0x42 + (i ^ 1), digits)
        poke_work_ram(env, SPARES, 0)
        _set_bit(env, FLAGS, INVINCIBLE, False)
        _set_bit(env, HITBOX, HIT)

        events, losses = [], []
        before = {"lives": 1, "spares": 0, "playing": 1}
        for step in itertools.count(1):
            _, _, terminated, truncated, info = env.step(0)
            ram = info["ram"]
            assert not (terminated or truncated), (step, ram)
            if info["reward_terms"]["life_loss"]:
                losses.append((step, ram["lives"], ram["game_over"], info["credit"]))
            if info["credit"] == 2:
                events.append(step)
                break
            assert (ram["mode"], ram["continues"]) == (3, 6), (step, ram)
            if ram["spares"] > before["spares"]:  # earned: not over after all
                assert (ram["lives"], ram["game_over"], ram["playing"]) == (1, 0, 0), ram
                events.append(step)
            if ram["playing"] > before["playing"]:  # launched
                assert (ram["lives"], ram["spares"], ram["score"] >= 70_000) == (1, 0, True), ram
                events.append(step)
            before = ram
            assert step < 500, "no continue"
        assert (ram["lives"], ram["continues"], ram["playing"]) == (3, 5, 1), ram
        observed = (losses, events)
        assert observed == EXTRA_SHIP, str(observed)
    finally:
        env.close()


def test_no_continue_left_is_an_error(rom, core):
    """With no continue left the game goes back to its title, so the continue script can't bring
    play back: the env raises rather than playing on there (`terminate`'s `mode != 3`)."""
    env = _env(rom, core, credits=2)
    try:
        env.reset()
        for _ in range(10):
            env.step(0)
        for offset in (SPARES, 0x30):  # the last ship, no continue
            poke_work_ram(env, offset, 0)
        _set_bit(env, HITBOX, HIT)
        with pytest.raises(HarnessError, match="continue"):
            for _ in range(100):
                env.step(0)
    finally:
        env.close()


# A whole game at the pin, in steps after the reset (frameskip 4): each `life_loss` as (step,
# credit, `lives`), the continue's step, the step and the score at each stage clear, and the steps
# scoring 50000 points or more.
TRUXTON_GAME = {
    "losses": [(5043, 1, 3), (5121, 1, 2), (5222, 1, 1), (5292, 1, 0)],
    "continued": 5356,
    "stages": [
        5014,
        10876,
        15823,
        20696,
        27502,
        32537,
        38204,
        43181,
        48256,
        55307,
        60338,
        66127,
        71017,
        75942,
        82471,
        87502,
        93171,
        98078,
        103024,
        109849,
        114898,
        120587,
        125474,
        130399,
        137481,
    ],
    "scores": [
        72010,
        73450,
        266200,
        497010,
        757120,
        859100,
        978520,
        1197590,
        1409000,
        1715750,
        1816130,
        1906560,
        2089170,
        2345120,
        2638560,
        2725060,
        2853510,
        3083050,
        3298230,
        3598900,
        3727990,
        3865990,
        4106940,
        4334330,
        4664080,
    ],
    "high": [(54762, 50000), (81967, 50000), (109338, 50000), (136758, 50000)],
}


def test_truxton_s_ram_through_a_whole_game(rom, core):
    """Truxton's rules over a scripted game to its ending, on two credits: the shot tapped and a
    seeded random direction every 10 steps. Credit 1 is invincible through stage 1, then loses
    its ships; credit 2 is invincible to the ending. `stage` goes up by one at each of the 25
    clears and never down, each hit gives one `life_loss`, a round clear and the launch after it
    none, and the episode ends when the ending sets `cleared`. Takes about three minutes."""
    env = _env(rom, core, credits=2)
    rng = random.Random(0)
    try:
        _, info = env.reset()
        losses, stages, continued, high, scores = [], [], None, [], []
        before = dict(info["ram"])
        for step in itertools.count(1):
            invincible = before["stage"] == 0 or continued is not None
            if before["playing"] and bool(before["flags"] & INVINCIBLE) != invincible:
                _set_bit(env, FLAGS, INVINCIBLE, invincible)
            if step % 10 == 1:
                direction = rng.randrange(9)
            _, reward, terminated, truncated, info = env.step(direction * 16 + SHOT * (step % 2))
            ram, terms = info["ram"], info["reward_terms"]
            assert not truncated
            expected = terms["stage_clear"] - terms["life_loss"] + POINT * terms["score"]
            assert reward == pytest.approx(expected), (step, reward, terms)
            if terms["score"] >= 50_000:
                high.append((step, terms["score"]))
            if terms["life_loss"]:
                losses.append((step, info["credit"], ram["lives"]))
            if info["credit"] == 2 and continued is None:
                continued = step
                assert ram["stage"] == before["stage"] == 1, "a continue keeps the stage"
            if ram["stage"] != before["stage"]:
                assert ram["stage"] == before["stage"] + 1 == len(stages) + 1, (step, ram)
                assert terms["stage_clear"] == 1 and terms["life_loss"] == 0, (step, terms)
                stages.append(step)
                scores.append(ram["score"])
            assert terminated == bool(ram["cleared"]), (step, ram)
            if terminated:
                break
            assert step < 200_000, "no ending"
            before = dict(ram)
    finally:
        env.close()
    assert len(stages) == 25 and ram["lives"] > 0
    observed = {
        "losses": losses,
        "continued": continued,
        "stages": stages,
        "scores": scores,
        "high": high,
    }
    assert observed == TRUXTON_GAME, str(observed)


# Frame by frame through a round clear and the ending, from the warp: each change of
# (`lives`, `spares`, `playing`, `stage`, `cleared`).
ROUND_CLEAR = [
    (10946, 2, 1, 0, 4, 0),  # the round is cleared, the controls locked
    (12269, 3, 2, 0, 5, 0),  # a spare added, `round` up
    (12270, 2, 2, 0, 5, 0),  # the scene ends (`launch` 0)
    (12274, 2, 1, 1, 5, 0),  # the next launch takes a spare
]
ENDING = [(10946, 2, 1, 0, 24, 0), (13643, 1, 0, 0, 25, 1)]


@pytest.mark.parametrize(("round_", "last", "expected"), [(0, 5, ROUND_CLEAR), (4, 25, ENDING)])
def test_a_round_clear_and_the_ending_frame_by_frame(rom, core, round_, last, expected):
    """Warped to the last checkpoint of round 1 and of round 5 and played invincibly to the
    clear, on every frame: `stage` goes up once and never down, though `round_stage` goes back to
    0 five frames after `round` goes up, and no ship counts as lost, though `spares` falls by one at
    the next launch and at the ending. Only the hit that starts the warp counts."""
    env = _env(rom, core, credits=1, frameskip=1)
    rng = random.Random(1)
    held = [0, 1 << 4, 1 << 5, 1 << 6, 1 << 7]  # RetroPad up, down, left, right
    try:
        env.reset()
        poke_work_ram(env, ROUND, round_)
        poke_work_ram(env, SECTION, 96)  # where the next ship starts
        _set_bit(env, HITBOX, HIT)
        ram, _ = env._core.read_ram(env.config)
        changes, lost, buttons = [], [], 0
        for frame in itertools.count(1):
            before = ram
            if before["playing"] and frame > 200 and not before["flags"] & INVINCIBLE:
                _set_bit(env, FLAGS, INVINCIBLE)
            if before["playing"] and round_ == 4 and before["spares"] != 1:
                poke_work_ram(env, SPARES, 1)  # the ending zeroes them: a fall of exactly one
                before, _ = env._core.read_ram(env.config)
            if frame % 40 == 0:
                buttons = rng.choice(held)
            env._core.run_inputs([(buttons | ((1 << 8) if frame % 8 < 4 else 0), 1)])
            ram, _ = env._core.read_ram(env.config)
            if lost_a_life(before, ram):
                lost.append(frame)
            names = ("lives", "spares", "playing", "stage", "cleared")
            if frame > 200 and any(ram[name] != before[name] for name in names):
                changes.append((frame, *(ram[name] for name in names)))
            if ram["stage"] == last and (ram["cleared"] or ram["playing"]):
                break
            assert frame < 60_000, "no clear"
        assert lost == [1]
        assert changes == expected, str(changes)
    finally:
        env.close()


# The demo's frames with a ship launched, the frames its `lives` or `game_over` change as at a
# death, and the reset script's first frame of play.
DEMO = (10100, [3838, 8680])
FIRST_PLAYING = 369


def test_the_attract_demo_is_not_play(rom, core):
    """From power-on with no input, through the demo, where `mode` is 3 and the demo's ship is
    launched as in a game: `playing` stays 0 and nothing is counted. In the reset script it turns
    1 as the first ship is launched."""
    env = _env(rom, core, credits=1)
    try:
        env._core.reset()
        before, launched, falls = None, 0, []
        for frame in range(1, 12_001):
            env._core.run_inputs([(0, 1)])
            ram, _ = env._core.read_ram(env.config)
            assert ram["playing"] == ram["cleared"] == 0, (frame, ram)
            launched += ram["mode"] == 3 and ram["launch"] != 0
            if before is not None:
                assert not lost_a_life(before, ram), (frame, before, ram)
                if ram["lives"] == before["lives"] - 1 or ram["game_over"] > before["game_over"]:
                    falls.append(frame)
            before = ram
        observed = (launched, falls)
        assert observed == DEMO, str(observed)
        env._core.reset()
        playing = []
        for buttons, frames in env.config.reset_inputs:
            for _ in range(frames):
                env._core.run_inputs([(buttons, 1)])
                playing.append(env._core.read_ram(env.config)[0]["playing"])
        assert playing.index(1) + 1 == FIRST_PLAYING and all(playing[FIRST_PLAYING - 1 :])
    finally:
        env.close()


@pytest.mark.parametrize("name", ["score", "spares", "bombs", "mode", "continues"])
def test_search_script_finds_the_configs_address(rom, core, name: str):
    """Each script in games/truxton-md/searches/ narrows to its game.toml variable alone: the
    evidence for the addresses, rerun so a core bump that moves them is caught."""
    env = _env(rom, core, credits=1, frameskip=1)
    try:
        env.reset()
        search, _ = run_script(env, SEARCHES / f"{name}.toml")
        found = search.candidates(10)
    finally:
        env.close()
    variable = tomllib.loads((GAMES_DIR / GAME / "game.toml").read_text())["ram"][name]
    assert {(c["memory"], c["offset"]) for c in found} == {(variable["memory"], variable["offset"])}
    assert (variable["size"], variable["encoding"]) in {(c["size"], c["encoding"]) for c in found}
