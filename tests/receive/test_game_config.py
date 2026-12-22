"""``game_config_matches``: which differences between an uploaded ``game.toml`` and the
checkout's still let a recording be replayed (docs/upload.md, "Statuses")."""

import re
from pathlib import Path

import pytest

from gtharness import _native
from gtharness.env import GAMES_DIR
from gtharness.receive.checking import (
    GAME_CONFIG_COMPARED,
    GAME_CONFIG_IGNORED,
    game_config_matches,
)

CHECKOUT = _native.GameConfig.load(GAMES_DIR / "testcore" / "game.toml").recorded_toml()
"""The test core's canonical game.toml: what a recorder writes into a recording."""


def changed(old: str, new: str) -> bytes:
    assert CHECKOUT.count(old) >= 1, old
    return CHECKOUT.replace(old, new, 1).encode()


def test_an_identical_game_toml_matches():
    assert game_config_matches(CHECKOUT.encode(), CHECKOUT)


def test_a_title_isnt_compared():
    """Neither ours, which no recording keeps, nor one an app might send."""
    ours = _native.GameConfig.load(GAMES_DIR / "testcore" / "game.toml").to_toml()
    assert 'title = "' in ours and "title" not in CHECKOUT
    assert game_config_matches(CHECKOUT.encode(), ours)
    assert game_config_matches(b'title = "Another"\n' + CHECKOUT.encode(), CHECKOUT)


def test_a_reformatted_game_toml_matches():
    """The comparison is of the parsed fields, not the bytes."""
    assert game_config_matches(("# a comment\n" + CHECKOUT).encode(), CHECKOUT)


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("[ram.score]", '[ram.lives]\naddress = 8\nsize = 1\nencoding = "le"\n\n[ram.score]'),
        ("scale = 10\n", "scale = 100\n"),
        ("score = 0.5", "score = 2.0"),
        ('terminate = "score >= 20 && prng != 0"', 'terminate = "score >= 30"'),
        ('press = ["select"]\nframes = 2', 'press = ["select"]\nframes = 7'),
    ],
    ids=["ram-added", "ram-changed", "reward", "terminate", "continue"],
)
def test_rules_from_ram_may_differ(old: str, new: str):
    assert game_config_matches(changed(old, new), CHECKOUT)


def test_tables_from_ram_may_be_missing():
    """An app from before a game had RAM rules: no [ram] or [reward]."""
    text = re.sub(r"\[{1,2}ram\.[\w.]+\]{1,2}\n(?:[^\[\n].*\n)*\n?", "", CHECKOUT)
    text = re.sub(r"\[reward\]\n(?:[^\[\n].*\n)*\n?", "", text)
    text = text.replace('terminate = "score >= 20 && prng != 0"', 'terminate = "0"')
    assert "[ram." not in text and "[reward]" not in text
    assert game_config_matches(text.encode(), CHECKOUT)


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ('core = "gth_testcore"', 'core = "../x"'),
        ("settle_frames = 1", "settle_frames = 0"),
        ('file = "testcore.gthc"', 'file = "other.gthc"'),
        ('file = "gth_testcore_parent.zip"', 'file = "../../etc/passwd"'),
        ('file = "gth_testcore_bios.bin"', 'file = "elsewhere.bin"'),
        ('gth_testcore_step = "4"', 'gth_testcore_step = "5"'),
        ('a = "shot"', 'a = "bomb"'),
        ('{ press = ["a"], frames = 3 }', '{ press = ["a"], frames = 4 }'),
        ("orientation = 90", "orientation = 270"),
        ("crop = [0, 0, 320, 232]", "crop = [0, 0, 320, 224]"),
    ],
    ids=[
        "core",
        "settle_frames",
        "content",
        "parents",
        "bios",
        "core_options",
        "buttons",
        "reset",
        "orientation",
        "crop",
    ],
)
def test_what_the_game_is_must_match(old: str, new: str):
    assert not game_config_matches(changed(old, new), CHECKOUT)


@pytest.mark.parametrize(
    "uploaded",
    [
        b"",
        b"core = ",
        b"\xff\xfe not UTF-8",
        CHECKOUT.encode() + b"\nunknown_field = 1\n",
        CHECKOUT.replace("settle_frames = 1\n", "").encode(),
    ],
    ids=["empty", "not-toml", "not-utf8", "unknown-field", "missing-field"],
)
def test_a_malformed_game_toml_doesnt_match(uploaded: bytes):
    assert not game_config_matches(uploaded, CHECKOUT)


def test_every_game_config_field_is_compared_or_ignored():
    """Adding a field to gth-config's GameConfig fails this until it joins one of the two
    sets (a decision on whether a recording made without it can still be replayed)."""
    assert not GAME_CONFIG_COMPARED & GAME_CONFIG_IGNORED
    source = (Path(__file__).parents[2] / "crates/gth-config/src/game.rs").read_text("utf-8")
    struct = re.search(r"pub struct GameConfig \{(.*?)\n\}", source, re.S)
    assert struct
    body = struct.group(1)
    fields = set(re.findall(r"^\s*pub (\w+):", body, re.M))
    declared = re.findall(r"^\s*(?:pub(?:\([^)]*\))?\s+)?\w+\s*:", body, re.M)
    assert len(declared) == len(fields), "a field that isn't plain `pub`: read it by hand"
    assert "rename" not in body, "a renamed field: read its TOML name"
    assert "flatten" not in body, "a flattened field: its fields are top-level keys"
    assert fields == GAME_CONFIG_COMPARED | GAME_CONFIG_IGNORED
