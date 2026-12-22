"""scripts/pce_configs.py: PC Engine configs from a table (docs/games.md)."""

import hashlib
import importlib.util
import re
import zlib
from pathlib import Path

import pytest

from gtharness import _native

ROOT = Path(__file__).parent.parent
spec = importlib.util.spec_from_file_location("pce_configs", ROOT / "scripts" / "pce_configs.py")
pce_configs = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pce_configs)

ROM = b"not a game" * 100
ENTRY = f"""
[a-game-pce]
title = 'A "Quoted" Game'
file = "A Game (Japan) (En).pce"
size = {len(ROM)}
sha1 = "{hashlib.sha1(ROM).hexdigest()}"
crc32 = "{zlib.crc32(ROM):08x}"
buttons = {{ b = "shot", a = "bomb" }}
reset = [
  {{ press = [], frames = 300, why = "the title" }},
  {{ press = ["start"], frames = 4 }},
]
notes = "The picture is wider in the menus."
"""


class Setup:
    """A table, a games directory and a ROM directory with the entry's ROM."""

    def __init__(self, tmp_path: Path):
        self.table, self.games, self.roms = (tmp_path / n for n in ("t.toml", "games", "roms"))
        self.games.mkdir()
        self.roms.mkdir()
        self.rom = self.roms / "A Game (Japan) (En).pce"
        self.rom.write_bytes(ROM)
        self.config = self.games / "a-game-pce" / "game.toml"
        self.edit(ENTRY)

    def edit(self, text: str) -> None:
        self.table.write_text(text, encoding="utf-8")

    def run(self, *args: str) -> int:
        where = ["--table", str(self.table), "--games-dir", str(self.games)]
        return pce_configs.main([*where, *args])

    def write(self, *ids: str) -> int:
        return self.run("write", "--rom-dir", str(self.roms), *ids)


@pytest.fixture
def setup(tmp_path: Path) -> Setup:
    return Setup(tmp_path)


def test_the_configs_in_games_are_the_tables():
    """What CI checks: neither the table nor a config it wrote changes without the other."""
    assert pce_configs.differences(pce_configs.TABLE, pce_configs.GAMES_DIR) == []


def test_writes_a_config_the_harness_reads(setup: Setup):
    assert setup.run("check") == 1, "not written yet"
    assert setup.write() == 0
    config = _native.GameConfig.load(setup.config)
    assert config.title == 'A "Quoted" Game'
    assert config.core == "mednafen_pce_fast"
    assert config.find_content(setup.roms) == setup.rom
    text = setup.config.read_text(encoding="utf-8")
    assert "# The picture is wider in the menus." in text
    assert '{ press = ["start"], frames = 4 },' in text
    assert setup.run("check") == 0


def test_a_table_entry_can_say_what_gunheds_config_says():
    """The hand-written config the format follows, as the script would write it."""
    path = pce_configs.GAMES_DIR / "gunhed" / "game.toml"
    by_hand = pce_configs.tomllib.loads(path.read_text(encoding="utf-8"))
    entry = {
        "title": by_hand["title"],
        **by_hand["content"],
        "buttons": by_hand["buttons"],
        "reset": by_hand["reset"]["script"],
    }
    written = pce_configs.tomllib.loads(pce_configs.render("gunhed", entry))
    assert written.pop("episode") == {"terminate": "0"}
    assert written == {key: by_hand[key] for key in written}


def test_a_renamed_rom_is_found_and_another_is_refused(setup: Setup, capsys):
    setup.rom.rename(setup.roms / "renamed.pce")
    assert setup.write() == 0
    setup.config.unlink()
    (setup.roms / "renamed.pce").write_bytes(ROM[::-1])
    assert setup.write() == 1
    assert "size and SHA-1" in capsys.readouterr().err
    assert not setup.config.exists()


def test_a_wrong_crc32_is_refused(setup: Setup, capsys):
    setup.edit(ENTRY.replace(f"{zlib.crc32(ROM):08x}", "00000000"))
    assert setup.write() == 1
    assert f"CRC-32 {zlib.crc32(ROM):08x}" in capsys.readouterr().err
    assert not setup.config.exists()


def test_writing_needs_only_the_roms_of_what_changed(setup: Setup):
    assert setup.write() == 0
    setup.rom.unlink()
    assert setup.write() == 0, "nothing to write"
    setup.edit(ENTRY.replace("frames = 300", "frames = 301"))
    assert setup.run("check") == 1
    assert setup.write() == 1, "the ROM is gone"


def test_a_config_edited_by_hand_is_left_alone(setup: Setup, capsys):
    assert setup.write() == 0
    text = setup.config.read_text(encoding="utf-8").replace(pce_configs.MARK, "# By hand.")
    setup.config.write_text(text, encoding="utf-8")
    assert setup.write() == 1
    assert setup.config.read_text(encoding="utf-8") == text
    assert setup.run("check") == 1
    assert "edited by hand" in capsys.readouterr().err
    setup.edit("")
    assert setup.run("check") == 0, "with its entry gone, it is an ordinary config"


def test_a_written_config_without_an_entry_is_found(setup: Setup, capsys):
    assert setup.write() == 0
    setup.edit("")
    assert setup.run("check") == 1
    assert "no entry for it" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (("a-game-pce", "A_Game"), "lowercase"),
        (("title =", "name ="), "no title"),
        (('notes = "', 'note = "'), "unknown note"),
        (('a = "bomb"', 'x = "bomb"'), "only b (II) and a (I)"),
        (('a = "bomb"', 'a = "jump"'), "jump"),
        (('why = "the title"', 'because = "the title"'), "reset step"),
        (('press = ["start"]', 'press = ["run"]'), "run"),
    ],
)
def test_a_bad_entry_is_refused(setup: Setup, capsys, change: tuple[str, str], message: str):
    assert change[0] in ENTRY
    setup.edit(ENTRY.replace(*change))
    assert setup.run("check") == 1
    assert message in capsys.readouterr().err


PRESSLESS = '  { press = ["start"], frames = 4 },\n'


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ((PRESSLESS, ""), "a-game-pce: its reset presses nothing"),
        ((', a = "bomb"', ""), "a-game-pce: no button a"),
        (('b = "shot", a = "bomb"', ""), "a-game-pce: no button a or b"),
        (('why = "the title"', 'why = ""'), "a-game-pce: a reset step's `why`"),
        (('why = "the title"', 'why = "two\\nlines"'), "a-game-pce: a reset step's `why`"),
        (("notes =", 'stub = "later"\nnotes ='), "a-game-pce: its reset isn't a stub"),
        (("notes =", 'unused = "why"\nnotes ='), "a-game-pce: it uses both buttons"),
        ((PRESSLESS + "]", ']\nstub = ""'), "a-game-pce: `stub`"),
    ],
)
def test_an_unfinished_entry_is_refused(
    setup: Setup, capsys, change: tuple[str, str], message: str
):
    """By `write` too, which writes nothing: the ROM sweep would let such a game pass."""
    assert change[0] in ENTRY
    setup.edit(ENTRY.replace(*change))
    assert setup.write() == 1
    assert message in capsys.readouterr().err
    assert not setup.config.exists()


def test_an_entry_as_printed_is_refused_until_its_reset_is_filled_in(setup: Setup, capsys):
    assert setup.run("entry", str(setup.rom)) == 0
    printed = capsys.readouterr().out
    with_buttons = printed.replace('b = "", a = ""', 'b = "shot", a = "bomb"')
    assert with_buttons != printed
    for text in (
        printed,
        with_buttons,
        with_buttons.replace(', why = ""', ""),
        re.sub(r"reset = \[.*?\n\]", "reset = []", with_buttons, flags=re.S),
    ):
        setup.edit(text)
        assert setup.write() == 1
        assert "a-game-pce" in capsys.readouterr().err
    assert not setup.config.exists()


def test_a_stub_and_an_unused_button_say_why_in_the_config(setup: Setup):
    text = ENTRY.replace(PRESSLESS, "").replace(', a = "bomb"', "")
    setup.edit(text + 'stub = "the menu isn\'t mapped"\nunused = "it does nothing"\n')
    assert setup.write() == 0
    config = setup.config.read_text(encoding="utf-8")
    assert "# The reset is a stub: the menu isn't mapped\n" in config
    assert "# a (I) isn't used: it does nothing\n" in config


def test_one_rom_twice_is_refused(setup: Setup, capsys):
    setup.edit(ENTRY + ENTRY.replace("a-game-pce", "b-game-pce").replace("Quoted", "Other"))
    assert setup.run("check") == 1
    assert "are both" in capsys.readouterr().err


def test_entry_prints_what_the_file_tells(setup: Setup, capsys):
    assert setup.run("entry", str(setup.rom)) == 0
    entry = pce_configs.tomllib.loads(capsys.readouterr().out)["a-game-pce"]
    expected = pce_configs.tomllib.loads(ENTRY)["a-game-pce"]
    for key in ("file", "size", "sha1", "crc32"):
        assert entry[key] == expected[key]
    assert entry["title"] == "A Game"
