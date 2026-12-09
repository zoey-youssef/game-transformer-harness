"""games/thunder-force-3 on the real core and the user's ROM: the capture-ready entry
(docs/games.md, "Adding a game"). The ROM audit finds it, a random-play capture of 3,000
frames replays without desync, and attract mode draws moving frames after boot. Skips without
the ROM or the pinned core, as on CI (docs/testing.md)."""

import hashlib

import numpy as np

from gtharness import _native
from gtharness.capture import capture
from gtharness.cli import audit
from gtharness.env import GAMES_DIR, RetroEnv
from gtharness.record import Replayer

GAME = "thunder-force-3"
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
