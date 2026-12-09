"""gtharness.importers.rl_unplugged: RL Unplugged Atari files, written here as the dataset
stores them (the conftest's ``rlu_file``), imported as shards and read back through the
training windows."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import numpy as np
import pytest

from gtharness import _native, cli
from gtharness.env import GAMES_DIR
from gtharness.errors import ConfigError
from gtharness.importers import rl_unplugged
from gtharness.shards import Shard

PAD = rl_unplugged.PADDING
NAME = "run_2-{:05}-of-00050"


def _episode(
    rng: np.random.Generator, steps: int, *, checkpoint: int, index: int, terminal: bool = True
) -> dict:
    unclipped = rng.choice([-1.0, 0.0, 0.0, 1.0, 4.0], steps)
    discounts = np.ones(steps, dtype=np.float32)
    if terminal:
        discounts[-1] = 0
    return {
        "frames": rng.integers(1, 256, (steps, 84, 84), dtype=np.uint8),
        "actions": rng.integers(0, 6, steps),
        "clipped_rewards": np.clip(unclipped, -1, 1),
        "unclipped_rewards": unclipped,
        "discounts": discounts,
        "checkpoint_idx": checkpoint,
        "episode_idx": index,
    }


def _padded(episode: dict) -> dict:
    """``episode`` after the run's first episode's zero padding steps."""
    pad = {
        "frames": np.zeros((PAD, 84, 84), dtype=np.uint8),
        "actions": np.zeros(PAD, dtype=np.int64),
        "clipped_rewards": np.zeros(PAD),
        "unclipped_rewards": np.zeros(PAD),
        "discounts": np.ones(PAD, dtype=np.float32),
    }
    return episode | {name: np.concatenate([pad[name], episode[name]]) for name in pad}


def _steps(episodes: list[dict]) -> dict[str, np.ndarray]:
    names = ("frames", "actions", "clipped_rewards", "unclipped_rewards", "discounts")
    return {name: np.concatenate([e[name] for e in episodes]) for name in names}


def _pong() -> np.ndarray:
    config = _native.GameConfig.load(GAMES_DIR / "atari-pong" / "game.toml")
    return np.array([config.from_atari(a) for a in config.atari_minimal_actions])


def _write(
    rlu_file: Callable[..., Path], root: Path, file: int, episodes: list[dict]
) -> rl_unplugged.Source:
    (root / "Pong").mkdir(parents=True, exist_ok=True)
    return rl_unplugged.source(rlu_file(root / "Pong" / NAME.format(file), episodes))


def test_the_run_s_first_file_drops_its_padding(tmp_path: Path, rlu_file: Callable[..., Path]):
    rng = np.random.default_rng(1)
    episodes = [
        _padded(_episode(rng, 6, checkpoint=0, index=0)),
        _episode(rng, 5, checkpoint=0, index=1),
        _episode(rng, 4, checkpoint=0, index=2, terminal=False),  # goes on in the next file
    ]
    src = _write(rlu_file, tmp_path / "data", 0, episodes)
    assert (src.game, src.run, src.file, src.source_id) == ("Pong", 2, 0, "rlu-Pong-2-ckpt0")
    # From inside the padding to inside the last episode.
    start, count = 1, 16
    result = rl_unplugged.import_slice(
        src, tmp_path / "shards", game_id="atari-pong", start=start, count=count, chunk_samples=4
    )
    steps = _steps(episodes)
    keep = np.arange(start, start + count)
    keep = keep[keep >= PAD]
    assert (result.samples, result.padding, result.terminals) == (len(keep), PAD - start, 2)
    assert result.reward_sum == float(steps["clipped_rewards"][keep].sum())
    assert [path.name for path in result.shards] == [
        f"rlu-Pong-2-ckpt0_{first:07}.npz" for first in (PAD, PAD + 6, PAD + 11)
    ]
    np.testing.assert_array_equal(result.expected["frame"][..., 0], steps["frames"][keep])
    np.testing.assert_array_equal(result.expected["action"], _pong()[steps["actions"][keep]])
    np.testing.assert_array_equal(
        result.expected["unclipped_reward"], steps["unclipped_rewards"][keep]
    )

    expect = [(0, PAD, 0, 6, True), (1, PAD + 6, 0, 5, True), (2, PAD + 11, 0, 3, False)]
    for path, (index, first, step, samples, terminated) in zip(result.shards, expect, strict=True):
        with Shard(path) as shard:
            meta = shard.meta
            assert (meta["label_source"], meta["shard_version"]) == ("dataset", 6)
            assert (meta["episode_id"], meta["samples"], meta["terminated"]) == (
                index,
                samples,
                terminated,
            )
            assert meta["ram_names"] == ["reward", "terminal", "unclipped_reward"]
            assert (meta["obs_size"], meta["channels"], meta["frameskip"]) == ([84, 84], 1, 4)
            dataset = meta["dataset"]
            assert dataset["url"] == f"{rl_unplugged.BUCKET}/Pong/{NAME.format(0)}"
            assert (dataset["record"], dataset["first"], dataset["checkpoint"]) == (
                index,
                first,
                0,
            )
            assert dataset["episode_start_known"]
            # Episode frames count agent steps from the first frame after the padding.
            assert list(shard.label("episode_frame")) == [4 * (step + i) for i in range(samples)]

    report = rl_unplugged.verify(result)
    assert report["ok"], report
    assert report["terminated_shards"] == report["source_terminals"] == 2
    assert report["source_unclipped_reward_sum"] == float(steps["unclipped_rewards"][keep].sum())
    # A difference from the source fails the check.
    result.expected["unclipped_reward"][0] += 1
    report = rl_unplugged.verify(result)
    assert not report["ok"] and report["checks"] == dict.fromkeys(report["checks"], True) | {
        "unclipped_reward": False
    }


def test_a_later_file_s_first_episode_began_before_it(
    tmp_path: Path, rlu_file: Callable[..., Path]
):
    rng = np.random.default_rng(2)
    episodes = [
        _episode(rng, 7, checkpoint=41, index=0),  # the rest of the last file's episode
        _episode(rng, 5, checkpoint=41, index=1),
    ]
    src = _write(rlu_file, tmp_path / "data", 41, episodes)
    result = rl_unplugged.import_slice(
        src, tmp_path / "shards", game_id="atari-pong", start=3, count=9, chunk_samples=8
    )
    assert (result.samples, result.padding, len(result.shards)) == (9, 0, 2)
    with Shard(result.shards[0]) as first, Shard(result.shards[1]) as second:
        assert not first.meta["dataset"]["episode_start_known"]
        assert first.meta["dataset"]["first_episode_step"] == 3
        # Counted from the record's start: the episode's own start is in the last file.
        assert first.label("episode_frame")[0] == 4 * 3
        assert second.meta["dataset"]["episode_start_known"]
        assert second.label("episode_frame")[0] == 0
    assert rl_unplugged.verify(result)["ok"]


def test_the_command_writes_and_verifies(
    tmp_path: Path, rlu_file: Callable[..., Path], capsys: pytest.CaptureFixture[str]
):
    rng = np.random.default_rng(3)
    episodes = [_episode(rng, 8, checkpoint=7, index=0), _episode(rng, 6, checkpoint=7, index=1)]
    src = _write(rlu_file, tmp_path / "data", 7, episodes)
    argv = [
        "import-rlu", str(src.path), "--game", "atari-pong", "--start", "2", "--count", "10",
        "--out", str(tmp_path / "shards"), "--chunk-samples", "16", "--verify",
    ]  # fmt: skip
    assert cli.main(argv) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["verify"]["ok"] and report["samples"] == report["verify"]["windows"] == 10
    unclipped = _steps(episodes)["unclipped_rewards"][2:12].sum()
    assert report["unclipped_reward_sum"] == float(unclipped)
    # Existing shards aren't replaced.
    assert cli.main(argv) == 2
    assert "already exist" in capsys.readouterr().err
    # Neither is a slice past the file's end imported.
    argv[argv.index("--count") + 1] = "13"
    assert cli.main(argv) == 2
    assert "past the file's 14 steps" in capsys.readouterr().err


def test_bad_sources_are_refused(tmp_path: Path, rlu_file: Callable[..., Path]):
    rng = np.random.default_rng(4)
    good = [
        _padded(_episode(rng, 5, checkpoint=0, index=0)),
        _episode(rng, 4, checkpoint=0, index=1),
    ]

    def run(episodes: list[dict], **changes):
        src = _write(rlu_file, tmp_path / "data", 0, episodes)
        kwargs = dict(game_id="atari-pong", start=0, count=12, chunk_samples=4) | changes
        return rl_unplugged.import_slice(src, tmp_path / "out", **kwargs)

    def edit(episode: int, name: str, step: int, value: object) -> list[dict]:
        episodes = [dict(e) for e in good]
        episodes[episode][name] = episodes[episode][name].copy()
        episodes[episode][name][step] = value
        return episodes

    with pytest.raises(ConfigError, match="all padding"):
        run(good, count=PAD)
    with pytest.raises(ConfigError, match="minimal_actions"):
        run(good, game_id="testcore")
    with pytest.raises(ConfigError, match="start >= 0 and count >= 1"):
        run(good, count=0)
    with pytest.raises(ConfigError, match="step 1 should be Dopamine's zero padding"):
        run(edit(0, "frames", 1, 7))
    with pytest.raises(ConfigError, match="step 2 should be Dopamine's zero padding"):
        run(edit(0, "actions", 2, 1))
    with pytest.raises(ConfigError, match="unclipped reward isn't a whole number"):
        run(edit(1, "unclipped_rewards", 0, 0.5))
    with pytest.raises(ConfigError, match="minimal set of 6"):
        run(edit(1, "actions", 1, 6))
    # Padding where the rule says there is none is refused, not imported as real steps.
    with pytest.raises(ConfigError, match="step 8 \\(episode 1's first\\) looks like"):
        run([good[0], _padded(good[1])])
    with pytest.raises(ConfigError, match="checkpoint 3's, not file 0's"):
        run([good[0], good[1] | {"checkpoint_idx": 3}])
    # A frame whose size differs from the others' is the Rust reader's to refuse.
    small = edit(1, "frames", 0, 0)
    small[1]["frames"] = small[1]["frames"][:, :80]
    with pytest.raises(ConfigError, match="not 84x84 like the first"):
        run(small)
    assert not (tmp_path / "out").exists()

    with pytest.raises(ConfigError, match="isn't an RL Unplugged"):
        rl_unplugged.source(rlu_file(tmp_path / "pong.tfrecord", good))
    with pytest.raises(ConfigError, match="missing RL Unplugged file"):
        rl_unplugged.source(tmp_path / "Pong" / NAME.format(3))


@pytest.mark.skipif(sys.platform == "win32" or shutil.which("bash") is None, reason="a bash script")
@pytest.mark.parametrize("budget, status", [(2000, 0), (1999, 1)])
def test_the_fetch_script_copies_only_within_the_budget(tmp_path: Path, budget: int, status: int):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "gsutil.log"
    # A gsutil that sizes every file at 1000 bytes and logs the copy.
    gsutil = bin_dir / "gsutil"
    gsutil.write_text(
        "#!/usr/bin/env bash\n"
        'if [ "$1" = du ]; then shift 2; for f in "$@"; do echo "1000  $f"; done;'
        ' echo "$(( $# * 1000 ))  total"; else echo "$@" >> "$GSUTIL_LOG"; fi\n'
    )
    gsutil.chmod(0o755)
    script = Path(__file__).parent.parent / "scripts" / "fetch-rlu-atari.sh"
    env = os.environ | {
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "GSUTIL_LOG": str(log),
    }

    def fetch(*files: str) -> subprocess.CompletedProcess[str]:
        argv = ["bash", str(script), "Pong", "1", str(tmp_path / "data"), str(budget), *files]
        return subprocess.run(argv, env=env, capture_output=True, text=True)

    run = fetch("0", "049")
    assert run.returncode == status, run.stderr
    src = f"{rl_unplugged.BUCKET}/Pong"
    names = [f"{src}/run_1-00000-of-00050", f"{src}/run_1-00049-of-00050"]
    for name in names:
        assert f"1000  {name}" in run.stdout
    if status == 0:
        out = tmp_path / "data" / "Pong"
        options = "-o GSUtil:parallel_process_count=1 -m"
        assert log.read_text() == f"{options} cp {' '.join(names)} {out}/\n"
    else:
        assert "over the budget of 1999: not copying" in run.stderr
        assert not log.exists() and not (tmp_path / "data").exists()
    bad = fetch("50")
    assert bad.returncode == 2 and "a <file> is 0-49, not 50" in bad.stderr
    # A gsutil that can't size the files (not signed in, a missing file) isn't "over budget".
    gsutil.write_text("#!/usr/bin/env bash\necho 'No URLs matched' >&2; exit 1\n")
    failed = fetch("0")
    assert failed.returncode == 2 and "gsutil du failed" in failed.stderr
