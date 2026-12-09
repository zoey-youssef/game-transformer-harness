"""games/truxton-md on the real core and the user's ROM: the capture-ready entry
(docs/games.md, "Adding a game"). The ROM audit finds it, a random-play capture of 3,000
frames replays without desync, attract mode draws moving frames after boot, and the shot and
bomb buttons act in play. Skips without the ROM or the pinned core, as on CI (docs/testing.md)."""

import hashlib

import numpy as np

from gtharness import _native
from gtharness.capture import capture
from gtharness.cli import audit
from gtharness.env import GAMES_DIR, RetroEnv
from gtharness.record import Replayer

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


def test_attract_reaches_play_frames(rom, core):
    """After boot the picture changes: the frames of the first steps differ from later ones."""
    rom(GAME)
    core_path = core(GAME)
    env = RetroEnv.from_game(
        GAME,
        core_path.parent.parent,
        frameskip=4,
        obs_size=OBS,
        action_format="flat",
        reward=lambda _previous, _current: 0.0,  # the stub has no RAM variables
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
        obs, _ = env.reset()
        hashes = {hashlib.sha256(np.ascontiguousarray(obs).tobytes()).hexdigest()}
        for _ in range(900):  # 3,600 frames of attract mode
            obs, *_ = env.step(0)
            hashes.add(hashlib.sha256(np.ascontiguousarray(obs).tobytes()).hexdigest())
        assert len(hashes) > 1, "the picture never changed after boot"
    finally:
        env.close()


START = 8  # RetroPad start, pressed here by hand: the stub reset presses nothing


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
        # Boot, then Start twice (title, then the mode screen) to reach the first stage. This
        # calls the core's private run_inputs because the stub reset presses nothing; it goes
        # away once the entry has a real reset script.
        env._core.run_inputs([(0, 300), (START, 4), (0, 200), (START, 4), (0, 300)])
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
