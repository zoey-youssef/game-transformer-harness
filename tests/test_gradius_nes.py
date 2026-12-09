"""games/gradius-nes on the real core and the user's ROM: the capture-ready entry
(docs/games.md, "Adding a game"). The ROM audit finds it, a random-play capture of 3,000
frames replays without desync, attract mode draws moving frames after boot, and the shot and
power-up buttons act in play. Skips without the ROM or the pinned core, as on CI
(docs/testing.md). Savestates are made in memory; nothing derived from the ROM is stored."""

import hashlib

import numpy as np

from gtharness import _native
from gtharness.capture import capture
from gtharness.cli import audit
from gtharness.env import GAMES_DIR, RetroEnv
from gtharness.record import Replayer

GAME = "gradius-nes"
FRAMES = 3000
OBS = (84, 84)
START = 8  # RetroPad start, pressed here by hand: the stub reset presses nothing
A_BUTTON = 0x100  # RetroPad A (the shot), for the hand-made inputs below
UP, DOWN = 0x10, 0x20
HUD_ROWS = slice(72, None)  # the power-up meter along the bottom of the 84x84 picture
# Boot, Start on the title (the cursor is on 1 PLAYER), Start again, then 400 frames to the
# first stage with control of the ship.
TO_PLAY = [(0, 120), (START, 4), (0, 150), (START, 4), (0, 400)]
# Shooting while sweeping up and down: the ship collects a power-up capsule about the 98th sweep.
MAX_SWEEPS = 150


def _env(core_path, frameskip):
    return RetroEnv.from_game(
        GAME,
        core_path.parent.parent,
        frameskip=frameskip,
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
    """After boot the picture changes: the frames of the first steps differ with later ones."""
    rom(GAME)
    core_path = core(GAME)
    env = _env(core_path, frameskip=4)
    try:
        obs, _ = env.reset()
        hashes = {hashlib.sha256(np.ascontiguousarray(obs).tobytes()).hexdigest()}
        for _ in range(900):  # 3,600 frames of attract mode
            obs, *_ = env.step(0)
            hashes.add(hashlib.sha256(np.ascontiguousarray(obs).tobytes()).hexdigest())
        assert len(hashes) > 1, "the picture never changed after boot"
    finally:
        env.close()


def _frames_from(env, state, action, steps=60):
    env.reset(options={"state": state})
    return np.stack([np.array(env.step(action)[0]) for _ in range(steps)])


def test_shot_and_power_up_act_in_play(rom, core):
    """From in-memory savestates in the first stage: the shot (RetroPad A, slot 0) draws
    bullets, the power-up select (RetroPad B, aux1) draws nothing, and once a capsule is
    collected it changes the meter. A replay of the same input matches, so the difference is
    the button."""
    rom(GAME)
    core_path = core(GAME)
    env = _env(core_path, frameskip=1)
    try:
        env.reset()
        # This calls the core's private run_inputs because the stub reset presses nothing; it
        # goes away once the entry has a real reset script.
        env._core.run_inputs(TO_PLAY)
        state = env.save_state()

        none = _frames_from(env, state, 0)
        assert np.array_equal(_frames_from(env, state, 0), none), "input must reproduce"
        shot = _frames_from(env, state, 1)  # slot 0 shot
        select = _frames_from(env, state, 4)  # slot 2, aux1: the power-up select
        # Measured at 84x84: shot 0.0069 (a few bullets), the select 0.0 with no capsule.
        # Shot on the wrong RetroPad button (B) would change nothing and fail the first.
        shot_share = float(np.mean(shot != none))
        select_share = float(np.mean(select != none))
        assert 0.003 < shot_share < 0.05, f"shot changed {shot_share:.4f} of the picture"
        assert select_share < 0.001, f"the select changed {select_share:.4f} with no capsule"

        # Shoot and sweep up and down; after each sweep, from a savestate, compare the meter
        # rows with the select held and not. They differ once a capsule is collected (the
        # sweep after 97 earlier ones on the pinned core).
        env.reset()
        env._core.run_inputs(TO_PLAY)
        hud = 0.0
        for i in range(MAX_SWEEPS):
            env._core.run_inputs([(A_BUTTON | (UP if i % 2 else DOWN), 20)])
            state = env.save_state()
            none = _frames_from(env, state, 0, steps=6)
            select = _frames_from(env, state, 4, steps=6)
            hud = float(np.mean(select[:, HUD_ROWS] != none[:, HUD_ROWS]))
            if hud > 0:
                break
        assert hud > 0.005, f"the select never changed the meter rows (last {hud:.4f})"
    finally:
        env.close()
