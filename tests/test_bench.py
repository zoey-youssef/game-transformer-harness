"""`gth bench` (docs/performance.md) on the test core with tiny counts, so CI checks every
measurement runs and reports; the real cores' numbers come from manual runs, and
test_bench_real_rom skips without a ROM directory."""

import hashlib
import json
import shutil
import struct
import time
import tomllib
from collections.abc import Callable
from pathlib import Path

import numpy as np
import pytest

from gtharness import _native, bench, cli, costsplit
from gtharness.env import GAMES_DIR, core_library

TINY = [
    "--steps",
    "5",
    "--rounds",
    "2",
    "--processes",
    "1",
    "2",
    "--seconds",
    "0.2",
    "--savestate-repeats",
    "3",
    "--frameskip",
    "1",
    "4",
]


@pytest.fixture
def content(testcore_data: Path) -> Path:
    return testcore_data.parent / "roms" / "sub" / "renamed.gthc"


@pytest.fixture
def data_dir(testcore_path: Path, testcore_data: Path) -> Path:
    """testcore_data with the test core where `gth bench` looks for a core."""
    path = core_library(testcore_data, "gth_testcore")
    path.parent.mkdir()
    shutil.copy(testcore_path, path)
    return testcore_data


def test_gth_bench_measures_and_replays_the_test_core(
    data_dir: Path, content: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    out, report = tmp_path / "out", tmp_path / "bench.json"
    argv = ["bench", str(data_dir), "--content", f"gth_testcore={content}", "--out", str(out)]
    argv += [*TINY, "--determinism-frames", "120", "--json", str(report)]
    assert cli.main(argv) == 0

    run = json.loads(report.read_text(encoding="utf-8"))
    assert run["machine"]["cpu_count"] >= 1 and run["settings"]["processes"] == [1, 2]
    (target,) = run["targets"]
    assert target["target"] == "renamed" and target["core"] == "gth_testcore"
    assert not target["pinned"]  # the lock pins no test core
    assert set(target["speed"]) == {"1", "4"}
    for result in target["speed"].values():
        assert result["fps"] > 0 and result["native_step_us"] > 0 and result["call_us"] >= 0
        assert result["maxpool_step_us"] > 0 and "maxpool_us" in result
    assert set(target["vecenv"]) == {"1/0", "1/0.01", "4/0", "4/0.01"}
    for frameskip in ("1", "4"):
        runs = target["parallel"][frameskip]
        assert [r["processes"] for r in runs] == [1, 2]
        assert all(len(r["per_process_fps"]) == r["processes"] and r["fps"] > 0 for r in runs)
        runs = target["vecenv"][f"{frameskip}/0"] + target["vecenv"][f"{frameskip}/0.01"]
        assert [(r["processes"], r["spin_wait"]) for r in runs] == [
            (1, 0.0),
            (2, 0.0),
            (1, 0.01),
            (2, 0.01),
        ]
        for r in runs:
            assert r["fps"] == pytest.approx(r["steps_per_s"] * int(frameskip))
            assert len(r["peak_rss"]) == r["processes"] and min(r["peak_rss"]) > 10_000_000
            assert r["parent_peak_rss"] > 10_000_000
    state = target["savestate"]
    assert state["size"] > 0 and state["reload_first_difference"] is None
    # The reset frames' step (frameskip 4), then 30 steps of 4 frames.
    result = target["determinism"]
    assert result["frames"] == result["replayed"] == 124 and result["desync"] is None
    assert Path(result["recording"]).parent == out / "renamed"

    tables = capsys.readouterr().out
    assert "Vector env (`ProcessVecEnv`" in tables
    assert "| renamed | `gth_testcore` |" in tables and "| renamed | 124 | 124 | none |" in tables


def test_replay_check_reports_the_desynced_frame(
    data_dir: Path,
    content: Path,
    tmp_path: Path,
    zstd_raw_frame: Callable[[bytes], bytes],
):
    target = bench.content_target("gth_testcore", content, data_dir)
    result = bench.determinism(target, 40, tmp_path, seed=3)
    assert result["desync"] is None
    # Rewrite inputs.bin with A toggled on one frame: the masks are the reset step's
    # no-op frames, then the seeded random actions' (as _record_worker plays them).
    table = target.config().joypad_table()
    actions = np.random.default_rng(3).integers(0, target.config().n_actions, 10)
    masks = [0] + [table[int(action)] for action in actions]
    inputs = bytearray(b"GTHINPUT")
    for mask in masks:
        for i in range(4):
            inputs += struct.pack("<HB", mask, int(i == 3))
    tampered = 17
    at = 8 + 3 * (tampered - 1)
    inputs[at : at + 2] = struct.pack("<H", struct.unpack_from("<H", inputs, at)[0] ^ 1 << 8)
    recording = Path(result["recording"])
    (recording / "inputs.bin").write_bytes(zstd_raw_frame(bytes(inputs)))

    checked = bench.replay_check(target, recording)
    assert checked["desync"]["frame"] == tampered
    assert f"frame {tampered}" in checked["desync"]["error"]


def test_game_targets_name_the_content_as_the_game_does(data_dir: Path, tmp_path: Path):
    """A game's target keeps the game's own [content] table, so recordings identify the
    content as the game's do, and a clone inside its parent's archive (in_parent), whose path
    doesn't exist, can be benchmarked (docs/performance.md)."""
    game = _native.GameConfig.load(GAMES_DIR / "testcore" / "game.toml")
    target = bench.game_target("testcore", data_dir, None)  # GTH_ROM_DIR, from testcore_data
    assert target.content_path.name == "renamed.gthc"  # found by SHA-1
    assert target.config().content_toml == game.content_toml
    result = bench.determinism(target, 40, tmp_path / "out", seed=0)
    assert result["desync"] is None and result["replayed"] == result["frames"]
    meta = tomllib.loads((Path(result["recording"]) / "meta.toml").read_text(encoding="utf-8"))
    sha1 = hashlib.sha1(target.content_path.read_bytes()).hexdigest()
    assert meta["content"] == {"file": "renamed.gthc", "sha1": sha1}

    # A merged set: the clone has no file of its own, only a place in its parent's archive.
    games = tmp_path / "games"
    (games / "merged").mkdir(parents=True)
    testcore_toml = (GAMES_DIR / "testcore" / "game.toml").read_text(encoding="utf-8")
    before, rest = testcore_toml.split("[content]")
    clone = (
        '[content]\nfile = "gth_testcore_clone.zip"\nin_parent = true\n'
        'members = [{ name = "clone.bin", size = 1, sha1 = "'
        + "0" * 40
        + '", crc32 = "00000000" }]\nparents = ['
    )
    (games / "merged" / "game.toml").write_text(
        before + clone + rest.split("parents = [", 1)[1], encoding="utf-8"
    )
    merged = _native.GameConfig.load(games / "merged" / "game.toml")
    target = bench.game_target("merged", data_dir, None, games)
    assert target.content_path.name == "gth_testcore_clone.zip"
    assert not target.content_path.exists()
    config = target.config()
    assert config.content_in_parent and config.content_toml == merged.content_toml


def test_default_processes_fit_the_machine(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(bench.os, "cpu_count", lambda: 10)
    assert bench.default_processes() == [1, 2, 4, 9]
    monkeypatch.setattr(bench.os, "cpu_count", lambda: 2)
    assert bench.default_processes() == [1, 2]
    monkeypatch.setattr(bench.os, "cpu_count", lambda: None)
    assert bench.default_processes() == [1]


def test_gth_bench_usage_errors(data_dir: Path, content: Path, tmp_path: Path):
    out = ["--out", str(tmp_path)]
    assert cli.main(["bench", str(data_dir), *out]) == 2
    assert cli.main(["bench", str(data_dir), "--content", "no-equals", *out]) == 2
    assert cli.main(["bench", str(data_dir), "--content", f"fceumm={tmp_path}/none", *out]) == 2
    # A core that isn't fetched is a config error, not a failed measurement.
    assert cli.main(["bench", str(data_dir), "--content", f"fceumm={content}", *out]) == 2
    target = ["bench", str(data_dir), "--content", f"gth_testcore={content}", *out]
    for bad in [
        ["--steps", "0"],
        ["--rounds", "0"],
        ["--savestate-repeats", "0"],
        ["--seconds", "0"],
        ["--spin-wait", "0", "-1"],
        ["--obs-size", "0", "84"],
        ["--determinism-frames", "2"],
        ["--determinism-frames", "122"],
    ]:
        assert cli.main([*target, *bad]) == 2, bad


SPLIT = ["--split", "--frameskip", "4", "--steps", "5", "--rounds", "2", "--obs-size", "24", "16"]


def split_in_process(monkeypatch: pytest.MonkeyPatch, cpu_clock_ns: Callable[[], int]) -> None:
    """Runs the split's measurements in this process, with ``cpu_clock_ns`` as its CPU clock."""
    monkeypatch.setattr(costsplit, "run_isolated", lambda f, *args, daemon: f(*args))
    monkeypatch.setattr(time, "process_time_ns", cpu_clock_ns)


def test_split_reports_every_part_of_a_step(
    data_dir: Path,
    content: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
):
    # Windows' own CPU clock is too coarse for so few steps.
    split_in_process(monkeypatch, time.perf_counter_ns)
    # Nor may this depend on the machine's speed: measured, the tick is up to 1 us, and these loops
    # last about 100 ticks, the least the split accepts. At 1 ns they always last long enough.
    monkeypatch.setattr(costsplit, "cpu_tick_ns", lambda: 1)
    report = tmp_path / "split.json"
    argv = ["bench", str(data_dir), "--content", f"gth_testcore={content}", *SPLIT]
    assert cli.main([*argv, "--maxpool", "--grayscale", "--json", str(report)]) == 0

    run = json.loads(report.read_text(encoding="utf-8"))
    assert run["settings"] == {
        "frameskip": 4,
        "obs_size": [24, 16],
        "maxpool": True,
        "grayscale": True,
        "steps": 5,
        "rounds": 2,
    }
    (result,) = run["split"]
    assert result["asks_av_enable"] and result["hidden_frames"] == 2
    assert result["env_step_us"] > 0 and result["emulate_us"] > 0
    assert result["hand_over_us"] > 0 and result["vecenv_wall_us"] > result["hand_over_us"]
    for part in ("draw_us", "sound_us", "host_us", "reads_us", "hiding_saves_us"):
        assert isinstance(result[part], float), part
    same = {"observations": True, "ram": True, "state": True}
    assert result["same"] == {
        "nothing": same,
        "hidden frames": same,
        "no sound": same,
        "nothing, after those": same,
    }
    ends = {"ram": True, "state": True}
    assert result["skipping_ends"] == dict.fromkeys(costsplit.SKIPPING, ends)
    table = capsys.readouterr().out
    assert "24x16 gray, max-pooled" in table and "| renamed | hidden frames | same |" in table
    assert "~" not in table
    assert result["steps_needed"] is None and result["spread"] >= 0
    assert "no CPU times" not in table


def test_split_prints_no_times_its_clock_cannot_measure(
    data_dir: Path,
    content: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
):
    """With Windows' CPU clock, which moves every 15.6 ms whatever Python reports, loops of a few
    steps read 0 or one tick."""
    tick, real = 15_625_000, time.perf_counter_ns
    split_in_process(monkeypatch, lambda: real() // tick * tick)
    report = tmp_path / "split.json"
    argv = ["bench", str(data_dir), "--content", f"gth_testcore={content}", *SPLIT]
    assert cli.main([*argv, "--json", str(report)]) == 0

    (result,) = json.loads(report.read_text(encoding="utf-8"))["split"]
    assert result["cpu_tick_us"] == tick / 1000
    assert result["steps_needed"] > 5
    timed = [*costsplit.parts(dict.fromkeys(("env", "native", "emulate"), 0.0)), "spread"]
    timed += ["vecenv_child_us", "vecenv_parent_us"]
    assert {name: result[name] for name in timed} == dict.fromkeys(timed)
    # What doesn't need that clock is still reported.
    assert result["hand_over_us"] > 0 and all(result["same"]["nothing"].values())
    table = capsys.readouterr().out
    assert "| renamed | `gth_testcore` | n/a | n/a | n/a | n/a | n/a | n/a | " in table
    assert "moves every 15.6 ms. Try --steps" in table


def test_split_needs_loops_of_many_clock_ticks():
    tick = 15_625_000
    assert costsplit.steps_needed(100 * tick, 1000, tick) is None
    assert costsplit.steps_needed(50 * tick, 1000, tick) == 2000
    assert costsplit.steps_needed(0, 5, tick) == 500  # under a tick: at least this many


def test_split_finds_a_core_that_keeps_other_state(
    data_dir: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    """With ``gth_testcore_skips`` (docs/libretro.md, "Test core"), frames not drawn change the
    RAM, the picture and the savestate, and frames without sound only the savestate."""
    game = tmp_path / "games" / "testcore" / "game.toml"
    game.parent.mkdir(parents=True)
    toml = (GAMES_DIR / "testcore" / "game.toml").read_text(encoding="utf-8")
    assert "settle_frames = 1" in toml, "its frames decline the question on every load"
    options = '[core_options]\ngth_testcore_skips = "on"\n'
    game.write_text(toml.replace("[core_options]\n", options), encoding="utf-8")
    report = tmp_path / "split.json"
    argv = ["bench", str(data_dir), "--game", "testcore", "--games-dir", str(tmp_path / "games")]
    argv += ["--rom-dir", str(data_dir.parent / "roms"), *SPLIT, "--json", str(report)]
    assert cli.main(argv) == 0

    (result,) = json.loads(report.read_text(encoding="utf-8"))["split"]
    same = {"observations": True, "ram": True, "state": True}
    assert result["same"] == {
        "nothing": same,
        "hidden frames": {"observations": False, "ram": False, "state": False},
        "no sound": {"observations": True, "ram": True, "state": False},
        "nothing, after those": same,
    }
    # The timed loops really skipped the work they are named for.
    assert result["skipping_ends"] == {
        "draw_us": {"ram": False, "state": False},
        "sound_us": {"ram": True, "state": False},
        "hiding_saves_us": {"ram": False, "state": False},
    }
    table = capsys.readouterr().out
    assert "| testcore | no sound | same | same | **differs** |" in table

    # With no frames to hide, no loop between the silent one and the next round's normal ones
    # answers "sound on" by itself.
    assert cli.main([*argv, "--frameskip", "1"]) == 0
    (result,) = json.loads(report.read_text(encoding="utf-8"))["split"]
    assert result["same"]["nothing, after those"] == same
    assert result["skipping_ends"]["sound_us"] == {"ram": True, "state": False}


def test_split_parts_come_from_their_own_loops():
    us = {"env": 1000, "native": 900, "emulate": 700, "no_video": 640, "no_audio": 670}
    expected = {
        "env_step_us": 1000,
        "host_us": 200,
        "reads_us": 100,
        "emulate_us": 700,
        "draw_us": 60,
        "sound_us": 30,
        "hiding_saves_us": 5,
    }
    assert costsplit.parts(us | {"hiding": 895}) == expected
    assert costsplit.parts(us) == expected | {"hiding_saves_us": None}
    asks_nothing = {name: us[name] for name in ("env", "native", "emulate")}
    skipping = dict.fromkeys(costsplit.SKIPPING)
    assert costsplit.parts(asks_nothing) == expected | skipping


def test_split_claims_nothing_about_frames_it_cannot_hide(
    data_dir: Path, content: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    report = tmp_path / "split.json"
    argv = ["bench", str(data_dir), "--content", f"gth_testcore={content}", *SPLIT]
    argv += ["--frameskip", "2", "--maxpool", "--json", str(report)]
    assert cli.main(argv) == 0
    (result,) = json.loads(report.read_text(encoding="utf-8"))["split"]
    assert result["hidden_frames"] == 0 and result["hiding_saves_us"] is None
    assert result["same"]["hidden frames"] is None
    assert "hiding_saves_us" not in result["skipping_ends"]
    assert "| renamed | hidden frames | n/a | n/a | n/a |" in capsys.readouterr().out


class FakeCore:
    """Has no RAM. ``forgetful``: its savestates miss a counter of loads, which it draws, so it
    never repeats itself. Otherwise it draws whether it ever ran without sound, which loading a
    state doesn't clear."""

    def __init__(self, *, forgetful: bool) -> None:
        self.av_enable: tuple[bool, bool] | None = None
        self.forgetful = forgetful
        self.drawn = 0

    def unserialize(self, state: bytes) -> None:
        self.drawn += self.forgetful

    def serialize(self) -> bytes:
        return b"state"

    def memory(self, memory_id: int) -> None:
        return None

    def run_inputs(self, inputs: list[tuple[int, int]]) -> None:
        pass

    def step(self, frames: int, buttons: int, sticky_prob: float) -> np.ndarray:
        if self.av_enable == (True, False):
            self.drawn += 1
        return np.array([self.drawn])


def test_compare_tells_a_core_that_does_not_repeat_itself_from_what_skipping_leaves():
    same = {"observations": True, "ram": None, "state": True}
    differs = same | {"observations": False}
    forgetful = costsplit.compare(FakeCore(forgetful=True), b"", [0, 0], 4, 2)  # type: ignore[arg-type]
    names = ("nothing", "hidden frames", "no sound", "nothing, after those")
    assert forgetful == dict.fromkeys(names, differs)
    marked = costsplit.compare(FakeCore(forgetful=False), b"", [0, 0], 4, 2)  # type: ignore[arg-type]
    assert marked == dict(zip(names, (same, same, differs, differs), strict=True))


def test_split_plays_a_game_under_its_own_config(data_dir: Path, tmp_path: Path):
    """Its RAM variables and reward are what the split's reads part times."""
    roms = data_dir.parent / "roms"
    target = bench.split_target("testcore", data_dir, roms)
    settings = costsplit.SplitSettings(
        frameskip=4, obs_size=(24, 16), maxpool=False, grayscale=False, steps=1, rounds=1
    )
    env = costsplit.make_env(target, settings)
    try:
        assert (
            env.config.ram_names
            == _native.GameConfig.load(GAMES_DIR / "testcore" / "game.toml").ram_names
        )
        env.reset(seed=0)
        assert env.step(0)[4]["ram"]
    finally:
        env.close()


def test_split_tables_mark_what_a_core_cannot_tell():
    settings = costsplit.SplitSettings(
        frameskip=2, obs_size=(84, 84), maxpool=False, grayscale=False, steps=7, rounds=1
    )
    result = {
        "target": "game",
        "core": "fceumm",
        "env_step_us": 10.0,
        "emulate_us": 8.0,
        "draw_us": None,
        "sound_us": None,
        "host_us": 1.0,
        "reads_us": 1.0,
        "hand_over_us": 5.0,
        "hiding_saves_us": None,
        "spread": 0.01,
        "cpu_tick_us": 1.0,
        "steps_needed": None,
        "skipping_ends": None,
        "same": None,
    }
    table = costsplit.markdown([result], settings)
    assert "| game | `fceumm` | 10 | 8 | n/a | n/a | 1 | 1 | 5 | n/a | 1.0% |" in table
    assert "| game | the core never asks | n/a | n/a | n/a |" in table
    differs = {"observations": True, "ram": False, "state": False}
    table = costsplit.markdown([result | {"same": {"no sound": differs}}], settings)
    assert "| game | no sound | same | **differs** | **differs** |" in table
    no_ram = {"observations": True, "ram": None, "state": True}
    table = costsplit.markdown([result | {"same": {"no sound": no_ram}}], settings)
    assert "| game | no sound | same | n/a | same |" in table
    ends = {"sound_us": {"ram": False, "state": False}, "draw_us": {"ram": True, "state": False}}
    parts = {"draw_us": 2.0, "sound_us": 3.0, "skipping_ends": ends}
    table = costsplit.markdown([result | parts], settings)
    assert "| 10 | 8 | 2 | ~3 | 1 |" in table and "~: approximate" in table
    assert "~n/a" not in costsplit.markdown([result | parts | {"sound_us": None}], settings)
    # RAM that differed on the way counts too, though the loop ended the same.
    parts["skipping_ends"] = {"sound_us": {"ram": True, "state": True}}
    table = costsplit.markdown([result | parts | {"same": {"no sound": differs}}], settings)
    assert "| 10 | 8 | 2 | ~3 | 1 |" in table


def test_split_usage_errors(data_dir: Path, content: Path, tmp_path: Path):
    target = ["bench", str(data_dir), "--content", f"gth_testcore={content}"]
    assert cli.main(target) == 2  # --out is required without --split
    assert cli.main([*target, "--split"]) == 2  # the default is several frameskips
    for flag in ("--maxpool", "--grayscale"):
        assert cli.main([*target, "--out", str(tmp_path), flag]) == 2, flag


def test_bench_real_rom(rom: Callable[[str], Path], core: Callable[..., Path], tmp_path: Path):
    """A short `gth bench --game gunhed` on its pinned core and the user's ROM: skips without
    them (docs/testing.md). Pins nothing about speed; checks the run replays."""
    content, library = rom("gunhed"), core("gunhed")
    report = tmp_path / "bench.json"
    argv = ["bench", str(library.parent.parent), "--game", "gunhed", "--out", str(tmp_path)]
    argv += ["--rom-dir", str(content.parent), *TINY, "--determinism-frames", "600"]
    assert cli.main([*argv, "--json", str(report)]) == 0

    (target,) = json.loads(report.read_text(encoding="utf-8"))["targets"]
    assert target["core"] == "mednafen_pce_fast" and target["pinned"]
    assert target["savestate"]["reload_first_difference"] is None
    result = target["determinism"]
    assert result["frames"] == result["replayed"] == 604 and result["desync"] is None
