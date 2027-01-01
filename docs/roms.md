# ROMs, BIOS and cores

The harness runs games from ROM and BIOS files that the user supplies from their own dumps.

## Rules

- Never download ROMs or BIOS files, and never ask a tool or service to fetch them.
- Never commit, upload or share them. The one way they travel is between the user's own
  devices: `gth receive serve --offer-games` lets the paired phone, and nothing else, download
  the files of the games it plays (docs/upload.md, "Updates and games"), and only the user's
  setup turns that on. Test fixtures, CI caches, release assets and logs that quote their
  contents are all sharing.
- Core binaries (`.so`, `.dylib`, `.dll`) are build outputs and are never committed either.
  The cores workflow builds and publishes them; get them with `gth cores fetch`
  (docs/cores.md).
- Tests that need a ROM skip with a reason when it isn't there. CI has no ROMs and runs every
  test against `gth-testcore` instead.

`.gitignore` enforces this for the usual extensions (`.zip`, `.7z`, `.chd`, `.cue`, `.bin`,
`.iso`, `.pce`, `.nes`, `.sfc`, `.smc`, `.gen`, `.smd`, `.inp`), for savestates (`.state`: made from a user's
ROM, such as the ones a RAM search script loads) and for the root directories below. Genesis
ROMs ending in `.md` can't be ignored by extension, so keep them inside `data/`.

## Where files live

Each machine keeps its ROMs in one directory outside the repo:

| Machine | ROM directory |
|---|---|
| Mac | `~/roms` (`manifest.md` there lists names, sizes and hashes) |
| TheaterPC | `D:\research\roms` |

The harness finds that directory through the `GTH_ROM_DIR` environment variable or `rom_dir` in
the user config file, never through a hard-coded path, and identifies files by SHA-1 rather
than by name.

## Finding files

`gth_config::rom_dir()` returns the ROM directory:

1. `GTH_ROM_DIR`, if set and not empty;
2. else `rom_dir` in the user config file, a TOML file whose only key is `rom_dir` (a
   relative path is relative to the file). The file is `GTH_CONFIG` if set, else
   `%APPDATA%\gtharness\config.toml` on Windows and
   `$XDG_CONFIG_HOME/gtharness/config.toml` (default `~/.config/...`) elsewhere;
3. else none: tests that need a ROM skip.

`gth_config::find_file(rom_dir, spec)` finds a game's `content` (docs/games.md) under the ROM
directory and its subdirectories: the file named `spec.file` if its size and SHA-1 match,
else any file with that size and SHA-1, so renamed dumps are found. Only files of the right
size are hashed. An archive described by `members` is found by name; its members are
checked by the audit (below). A disc (content with `tracks`, docs/games.md "Discs") is the
cue sheet named `spec.file` or any other `.cue` whose `FILE` lines name the tracks, in
order, beside it, each by size and SHA-1. Symlinked directories aren't followed. A
subdirectory or file that can't be read is skipped; if the file isn't found elsewhere, the
lookup fails with that error (the audit reports the file `unreadable`).

The content's `parents` (an arcade clone's parent set) must be in the directory where the
content was found, where the core looks for them: `GameConfig::missing_parents` checks them
there by name, and by size and SHA-1 when given. `GameConfig::missing_bios` checks each BIOS
at its path under the system directory (`fbneo/pgm.zip` is `system/fbneo/pgm.zip`).
`GameConfig::find_content` puts these together: for content `in_parent` (a clone in a
merged set) it finds the first parent instead and returns the clone's path beside it.

## Auditing

`gth audit <data_dir>` checks every game in `games/` (`--games-dir` for another directory),
but those whose `core` is the test core unless named with `--game`, against the user's files,
read-only:

- the content, found as above under the ROM directory (`--rom-dir`, else `GTH_ROM_DIR` or
  `rom_dir`), and its parents beside it;
- for a disc, its cue sheet (`bad-hash` if it names another number of files than
  `tracks`, or isn't a cue sheet) and each track, role `track`, beside it under the name its
  `FILE` line gives (under `game.toml`'s name when the sheet is missing or bad), by size,
  CRC-32 and SHA-1. A disc that isn't found is looked for by its sheet's name at the top of
  the ROM directory, so a bad track there is reported with its hashes;
- the BIOS files at their paths under `<data_dir>/system`;
- every member of each archive, by size, CRC-32 and SHA-1. A member matches any entry with
  those, whatever its name (preferring its own name), since MAME's merged sets keep clone
  files in `<clone>/` and FBNeo finds members by CRC whatever their name; several members may
  match one entry (a ROM listed twice). With no match, the entry with its name, if any, is
  reported as bad or unreadable: `<set>/<name>` first, where `<set>` is the archive's name
  without its extension, so a bad clone member in a merged set is `bad-hash`, not
  `missing`; else `<name>`. A clone `in_parent` is audited inside its parent's archive.

Each file and member is `ok`, `missing`, `bad-hash` (the size or a hash differs, including a
plain file's `md5` when `game.toml` gives one; for an archive, a member is missing or bad) or `unreadable` (an I/O error, also while searching the
ROM directory; a zip that doesn't parse; a member that fails its own CRC or uses a
compression method other than store and deflate). Content with the wrong hashes is found by
its name at the top of the ROM directory only; elsewhere it's `missing`. The report gives the
size and hashes found for anything bad, and lists the archive members that match no expected
member (not an error: a merged set holds its clones), with their hashes or error. For a
plain file with an `md5` in `game.toml` (the Atari games, whose MD5s are ALE's game table's)
it gives that MD5 and the file's whenever the file was read, ok or not. A game's
status is the worst of its files', from best to worst `ok`, `missing`, `bad-hash`,
`unreadable`: a game whose files are absent is `missing`, one with a bad dump `bad-hash`. It
prints a table, or with `--json` the report as JSON:

```json
{"rom_dir": "...", "system_dir": "...", "games": {"<game-id>": {"status": "ok", "files": [
  {"role": "content | parent | bios | track", "file": "<game.toml name>", "status": "ok",
   "path": "...", "found": {"size": 0, "crc32": "...", "sha1": "..."},
   "md5": {"expected": "<game.toml's>", "found": "..."},
   "members": [{"name": "...", "status": "ok", "found_as": "<clone>/...", "found": {}}],
   "extra": [{"name": "...", "size": 0, "crc32": "...", "sha1": "...", "error": "..."}],
   "error": "..."}]}}}
```

Optional keys appear only when they apply; the table counts the other members and how many
of them are unreadable. The exit status is 0 when every audited game is ok, 1 otherwise and 2
on a usage or config error (no ROM directory, one that doesn't exist, or no game to audit).
The work is `GameConfig::audit` in `gth-config` (`audit.rs`); the CLI is
`python/gtharness/cli.py`.

### Content tables

| Game | `games/<id>` | Hashes from |
|---|---|---|
| Gunhed | `gunhed` | the user's dump (`~/roms/manifest.md`); the rest of the config: `games/gunhed/README.md` |
| Zanac | `zanac` | the user's dump (`~/roms/manifest.md`); the rest of the config: `games/zanac/README.md` |
| Truxton | `truxton-md` | the user's dump (`~/roms/manifest.md`); the rest of the config: `games/truxton-md/README.md` |
| Lightening Force | `lightening-force` | the user's dump (`~/roms/manifest.md`); only `[content]` is final until G3 |
| Robo Aleste (Sega CD, USA) | `robo-aleste` | the tracks: Redump disc 59313, matched by the user's dump; the BIOS (`bios_CD_U.bin`): the user's dump; the rest of the config: `games/robo-aleste/README.md` |
| Winds of Thunder (PC Engine CD, Japan) | `winds-of-thunder` | the tracks: Redump; the System Card (`syscard3.pce`): libretro-database's `System.dat`; the rest of the config: `games/winds-of-thunder/README.md` |
| Donkey Kong Country (SNES, USA, Rev 2), F-Zero (SNES, USA) | `donkey-kong-country`, `f-zero` | No-Intro, from libretro-database's `metadat/no-intro/` at `ede7f0e`; play-only: `[content]`, the core and `orientation` are final, the rest is a stub |
| MUSHA (Genesis, USA) | `musha` | No-Intro, as the row above, with RAM variables (`games/musha/README.md`); all of it is final |
| Gley Lancer (Mega Drive, Japan) | `gley-lancer` | No-Intro, as the rows above, with RAM variables (`games/gley-lancer/README.md`); all of it is final |
| Power Strike (USA, Europe, Brazil), Power Strike II (Europe, Brazil) (Master System) | `power-strike-sms`, `power-strike-ii-sms` | No-Intro, from libretro-database's `metadat/no-intro/` (`Sega - Master System - Mark III.dat`), with RAM variables (each game's README); all of it is final |
| Super Aleste (SNES, Japan) | `super-aleste` | No-Intro, from libretro-database's `metadat/no-intro/` (`Nintendo - Super Nintendo Entertainment System.dat`), with RAM variables (`games/super-aleste/README.md`); all of it is final |
| 1943 Kai, Aero Blasters, Air Zonk, Armed F, Atomic Robo-Kid Special, Barunba, Burning Angels, Coryoon, Cyber-Core, Daisenpuu, Darius Alpha, Darius Plus, Dead Moon, Deep Blue, Detana!! TwinBee, Down Load, Dragon Saber, Dragon Spirit, Fantasy Zone, Final Blaster, Final Soldier's Special Version, Galaga '90, Gradius, Gunhed's Special Version, Hana Taaka Daka!?, Hanii in the Sky, Heavy Unit, ImageFight, Kyuukyoku Tiger, Magical Chase, Mr. Heli no Daibouken, Ordyne, Override, P-47, Parodius Da!, Psycho Chaser, Psychosis, R-Type, Rabio Lepus Special, Raiden, Rock-On, Salamander, SideArms, Sinistron, Soldier Blade's Special Version, Space Invaders: Fukkatsu no Hi, Tenseiryuu: Saint Dragon, Terra Cresta II, Toilet Kids, Toy Shop Boys, Veigues, W Ring, Xevious: Fardraut Densetsu (PC Engine) | `<name>-pce`, written from `scripts/pce_games.toml` (docs/games.md, "PC Engine HuCards from a table") | No-Intro, from libretro-database's `metadat/no-intro/` at `ede7f0e`; play-only: no RAM variables, so `[episode]` is a stub, and the rest is final, except the slot of button I in Armed F, Burning Angels, Final Soldier's Special Version, Psychosis, R-Type, Soldier Blade's Special Version and Terra Cresta II, a guess |
| Final Soldier, Soldier Blade, Super Star Soldier, Tatsujin (PC Engine) | `final-soldier-pce`, `soldier-blade-pce`, `super-star-soldier-pce`, `tatsujin-pce` | No-Intro, as the row above, with RAM variables (each game's README) |
| Alien, Assault, Demon Attack, Gravitar, Ms. Pac-Man, Phoenix, Pong, Robot Tank, Seaquest, Space Invaders, Stargunner, Yars' Revenge | `atari-<rom>` (`atari-ms-pacman`, docs/games.md, "Atari (ALE core)") | the ROMs ale-py 0.12.1 bundles ("Atari ROMs" below); MD5s from ALE's game table |
| Battle Garegga, Ketsui, DoDonPachi III and DoDonPachi Dai-Ou-Jou Black Label, Gunbird, Strikers 1945 | `bgaregga`, `ket`, `ddp3`, `ddpdojblk` (in `ddp3.zip`, `in_parent`), `gunbird`, `s1945` | names, sizes and CRC-32s from the pinned FBNeo's driver tables (`a836e52`, below); SHA-1s from MAME 0.289 (below); `[content]` and `orientation` (270) are final for all six; the rest is final for `gunbird` and `s1945` (`[buttons]`, `[ram]`, `[reset]` and `[episode]`), and for `bgaregga`, `ket` and `ddp3` (each game's README), and a stub for the others |
| 1943 Kai, Aero Fighters 2, Batsugun, DoDonPachi, ESP Ra.De., Espgaluda, Fire Shark (as Same! Same! Same!), Sorcer Striker | `1943kai`, `sonicwi2`, `batsugun`, `ddonpach`, `esprade`, `espgal`, `samesame` (in `fireshrk.zip`, `in_parent`), `sstriker` | as the row above, with RAM variables (each game's README); all of it is final. The region is a DIP switch set in `[core_options]` for `batsugun` (Japan), and `sonicwi2` runs on a Japanese BIOS set there; the others keep their set's defaults, which each `game.toml` names |
| Batsugun's Special Version | `batsugunsp` (in `batsugun.zip`, `in_parent`) | as the row above, with RAM variables (`games/batsugunsp/README.md`); all of it is final. The region is a DIP switch set in `[core_options]` (Japan) |
| Armed Police Batrider, Battle Bakraid Unlimited | `batrideru`, `bbakraidj` (in `bbakraid.zip`, `in_parent`) | as the row above, with RAM variables (each game's README); all of it is final |
| Dogyuun | `dogyuun` | as the rows above, with RAM variables (`games/dogyuun/README.md`); all of it is final. It keeps its set's default settings but for the region (below) |
| Grind Stormer (as V-V), Truxton II | `vfive` (in `grindstm.zip`, `in_parent`), `truxton2` | as the rows above; play-only: no RAM variables, so `[episode]` is a stub, and the rest is final. Both keep their set's default settings but for Truxton II's region (below), which each `game.toml` names |
| 1941: Counter Attack, 1943: The Battle of Midway (as Midway Kaisen), Dragon Spirit, Image Fight, Pulstar, R-Type, R-Type II, R-Type Leo, Salamander | `1941`, `1943j` (in `1943.zip`, `in_parent`), `dspirit`, `imgfight`, `pulstar`, `rtype`, `rtype2j` (in `rtype2.zip`, `in_parent`), `rtypeleoj` (in `rtypeleo.zip`, `in_parent`), `salamand` | as the row above, but `1941` is set to Normal, MAME's default, where FBNeo's is the easiest |
| Samurai Aces, Tengai | `samuraia`, `tengai` | as the arcade rows above, with RAM variables (each game's README); all of it is final. Both keep their set's default settings |
| Gunbird 2, Strikers 1945 II | `gunbird2`, `s1945ii` | as the row above, with RAM variables (each game's README); all of it is final. Both keep FBNeo's default region (International Ver B, World), as the Japanese one plays the same |
| Strikers 1945 III | `s1945iii` | as the row above, with RAM variables (`games/s1945iii/README.md`); all of it is final. It runs as the Japanese version, Strikers 1999, a region switch set in its config; its README compares it with the international one |
| Dragon Blaze | `dragnblz` | as the row above, with RAM variables (`games/dragnblz/README.md`); all of it is final. It runs as the Japanese version, a region switch set in its config |
| DonPachi | `donpachi` | as the row above, with RAM variables (`games/donpachi/README.md`); all of it is final. It keeps its set's default settings; the set is American, the only one in the zip |
| Grind Stormer (Genesis, USA) | `grind-stormer-md` | No-Intro, from libretro-database's `metadat/no-intro/` at `ede7f0e`; play-only, as the row above |

FBNeo's driver tables list each member's name, size and CRC-32 but no SHA-1, which `members`
needs, so the arcade tables take each member's name, size and CRC-32 from FBNeo at the
`cores.lock` pin (upstream `a836e52`, which our fork's commits leave alone, docs/cores.md),
the core that loads them, and its SHA-1 from MAME's driver for the same set, used only where
MAME's CRC-32 and size match FBNeo's:

| Sets | FBNeo `a836e52` | MAME 0.289 |
|---|---|---|
| `bgaregga` | [`toaplan/d_battleg.cpp`](https://github.com/libretro/FBNeo/blob/a836e52198aa5ce1f54be7b050e44872a1223797/src/burn/drv/toaplan/d_battleg.cpp) | [`toaplan/raizing.cpp`](https://github.com/mamedev/mame/blob/mame0289/src/mame/toaplan/raizing.cpp) |
| `batsugun`, `batsugunsp` | [`toaplan/d_batsugun.cpp`](https://github.com/libretro/FBNeo/blob/a836e52198aa5ce1f54be7b050e44872a1223797/src/burn/drv/toaplan/d_batsugun.cpp) | [`toaplan/batsugun.cpp`](https://github.com/mamedev/mame/blob/mame0289/src/mame/toaplan/batsugun.cpp) |
| `ket`, `ddp3`, `ddpdojblk`, `espgal` | [`pgm/d_pgm.cpp`](https://github.com/libretro/FBNeo/blob/a836e52198aa5ce1f54be7b050e44872a1223797/src/burn/drv/pgm/d_pgm.cpp) | [`igs/pgm.cpp`](https://github.com/mamedev/mame/blob/mame0289/src/mame/igs/pgm.cpp) |
| `gunbird`, `s1945` | [`psikyo/d_psikyo.cpp`](https://github.com/libretro/FBNeo/blob/a836e52198aa5ce1f54be7b050e44872a1223797/src/burn/drv/psikyo/d_psikyo.cpp) | [`psikyo/psikyo.cpp`](https://github.com/mamedev/mame/blob/mame0289/src/mame/psikyo/psikyo.cpp) |
| `batrideru` | [`toaplan/d_batrider.cpp`](https://github.com/libretro/FBNeo/blob/a836e52198aa5ce1f54be7b050e44872a1223797/src/burn/drv/toaplan/d_batrider.cpp) | [`toaplan/raizing_batrider.cpp`](https://github.com/mamedev/mame/blob/mame0289/src/mame/toaplan/raizing_batrider.cpp) |
| `bbakraidj` | [`toaplan/d_bbakraid.cpp`](https://github.com/libretro/FBNeo/blob/a836e52198aa5ce1f54be7b050e44872a1223797/src/burn/drv/toaplan/d_bbakraid.cpp) | [`toaplan/raizing_batrider.cpp`](https://github.com/mamedev/mame/blob/mame0289/src/mame/toaplan/raizing_batrider.cpp) |
| `sstriker` | [`toaplan/d_mahoudai.cpp`](https://github.com/libretro/FBNeo/blob/a836e52198aa5ce1f54be7b050e44872a1223797/src/burn/drv/toaplan/d_mahoudai.cpp) | [`toaplan/raizing.cpp`](https://github.com/mamedev/mame/blob/mame0289/src/mame/toaplan/raizing.cpp) |
| `dogyuun` | [`toaplan/d_dogyuun.cpp`](https://github.com/libretro/FBNeo/blob/a836e52198aa5ce1f54be7b050e44872a1223797/src/burn/drv/toaplan/d_dogyuun.cpp) | [`toaplan/dogyuun.cpp`](https://github.com/mamedev/mame/blob/mame0289/src/mame/toaplan/dogyuun.cpp) |
| `truxton2` | [`toaplan/d_truxton2.cpp`](https://github.com/libretro/FBNeo/blob/a836e52198aa5ce1f54be7b050e44872a1223797/src/burn/drv/toaplan/d_truxton2.cpp) | [`toaplan/truxton2.cpp`](https://github.com/mamedev/mame/blob/mame0289/src/mame/toaplan/truxton2.cpp) |
| `vfive` | [`toaplan/d_vfive.cpp`](https://github.com/libretro/FBNeo/blob/a836e52198aa5ce1f54be7b050e44872a1223797/src/burn/drv/toaplan/d_vfive.cpp) | [`toaplan/vfive.cpp`](https://github.com/mamedev/mame/blob/mame0289/src/mame/toaplan/vfive.cpp) |
| `samesame` | [`toaplan/d_toaplan1.cpp`](https://github.com/libretro/FBNeo/blob/a836e52198aa5ce1f54be7b050e44872a1223797/src/burn/drv/toaplan/d_toaplan1.cpp) | [`toaplan/fireshrk.cpp`](https://github.com/mamedev/mame/blob/mame0289/src/mame/toaplan/fireshrk.cpp) |
| `donpachi` | [`cave/d_donpachi.cpp`](https://github.com/libretro/FBNeo/blob/a836e52198aa5ce1f54be7b050e44872a1223797/src/burn/drv/cave/d_donpachi.cpp) | [`atlus/cave.cpp`](https://github.com/mamedev/mame/blob/mame0289/src/mame/atlus/cave.cpp) |
| `ddonpach` | [`cave/d_dodonpachi.cpp`](https://github.com/libretro/FBNeo/blob/a836e52198aa5ce1f54be7b050e44872a1223797/src/burn/drv/cave/d_dodonpachi.cpp) | [`atlus/cave.cpp`](https://github.com/mamedev/mame/blob/mame0289/src/mame/atlus/cave.cpp) |
| `esprade` | [`cave/d_esprade.cpp`](https://github.com/libretro/FBNeo/blob/a836e52198aa5ce1f54be7b050e44872a1223797/src/burn/drv/cave/d_esprade.cpp) | [`atlus/cave.cpp`](https://github.com/mamedev/mame/blob/mame0289/src/mame/atlus/cave.cpp) |
| `1941` | [`capcom/d_cps1.cpp`](https://github.com/libretro/FBNeo/blob/a836e52198aa5ce1f54be7b050e44872a1223797/src/burn/drv/capcom/d_cps1.cpp) | [`capcom/cps1.cpp`](https://github.com/mamedev/mame/blob/mame0289/src/mame/capcom/cps1.cpp) |
| `1943j`, `1943kai` | [`pre90s/d_1943.cpp`](https://github.com/libretro/FBNeo/blob/a836e52198aa5ce1f54be7b050e44872a1223797/src/burn/drv/pre90s/d_1943.cpp) | [`capcom/1943.cpp`](https://github.com/mamedev/mame/blob/mame0289/src/mame/capcom/1943.cpp) |
| `imgfight`, `rtype`, `rtype2j` | [`irem/d_m72.cpp`](https://github.com/libretro/FBNeo/blob/a836e52198aa5ce1f54be7b050e44872a1223797/src/burn/drv/irem/d_m72.cpp) | [`irem/m72.cpp`](https://github.com/mamedev/mame/blob/mame0289/src/mame/irem/m72.cpp) |
| `rtypeleoj` | [`irem/d_m92.cpp`](https://github.com/libretro/FBNeo/blob/a836e52198aa5ce1f54be7b050e44872a1223797/src/burn/drv/irem/d_m92.cpp) | [`irem/m92.cpp`](https://github.com/mamedev/mame/blob/mame0289/src/mame/irem/m92.cpp) |
| `salamand` | [`konami/d_nemesis.cpp`](https://github.com/libretro/FBNeo/blob/a836e52198aa5ce1f54be7b050e44872a1223797/src/burn/drv/konami/d_nemesis.cpp) | [`konami/nemesis.cpp`](https://github.com/mamedev/mame/blob/mame0289/src/mame/konami/nemesis.cpp) |
| `dspirit` | [`pre90s/d_namcos1.cpp`](https://github.com/libretro/FBNeo/blob/a836e52198aa5ce1f54be7b050e44872a1223797/src/burn/drv/pre90s/d_namcos1.cpp) | [`namco/namcos1.cpp`](https://github.com/mamedev/mame/blob/mame0289/src/mame/namco/namcos1.cpp) |
| `pulstar`, `sonicwi2` | [`neogeo/d_neogeo.cpp`](https://github.com/libretro/FBNeo/blob/a836e52198aa5ce1f54be7b050e44872a1223797/src/burn/drv/neogeo/d_neogeo.cpp) | [`hash/neogeo.xml`](https://github.com/mamedev/mame/blob/mame0289/hash/neogeo.xml), [`snk/neogeo.cpp`](https://github.com/mamedev/mame/blob/mame0289/src/mame/snk/neogeo.cpp) |
| `samuraia`, `tengai` | [`psikyo/d_psikyo.cpp`](https://github.com/libretro/FBNeo/blob/a836e52198aa5ce1f54be7b050e44872a1223797/src/burn/drv/psikyo/d_psikyo.cpp) | [`psikyo/psikyo.cpp`](https://github.com/mamedev/mame/blob/mame0289/src/mame/psikyo/psikyo.cpp) |
| `gunbird2`, `s1945ii`, `s1945iii`, `dragnblz` | [`psikyo/d_psikyosh.cpp`](https://github.com/libretro/FBNeo/blob/a836e52198aa5ce1f54be7b050e44872a1223797/src/burn/drv/psikyo/d_psikyosh.cpp) | [`psikyo/psikyosh.cpp`](https://github.com/mamedev/mame/blob/mame0289/src/mame/psikyo/psikyosh.cpp) |

MAME 0.289 is the latest MAME release before the FBNeo pin (2026-07-30; the pin is from
2026-11-10), so its tables are the closest to what FBNeo follows, and the user's sets are MAME
merged sets. Every member's CRC-32 and size agree between the two (MAME loads Aero Fighters 2's
`075-p1.p1` and 1941's `41_9.12b` in two parts and gives the size of one), so no member lacks
a SHA-1.
A set's table is FBNeo's driver table plus the BIOS table it adds (`STDROMPICKEXT`): the
PGM sets carry their BIOS ROMs inside their own zip, so they have no `[[bios]]`. Neither have
`sonicwi2` and `pulstar`, whose zips hold the Neo Geo's BIOS: of FBNeo's many versions, all
optional but one (`sp-s3.sp1`), they list the Japanese one they run on, and `sonicwi2` that one
too. `pulstar`'s zip lacks it, and the game runs without it. Members
that were never dumped (`NODUMP` in both drivers: the PGM sets' `*_igs027a.bin`, Gunbird's
`3020.u19` and `3021.u69`, Strikers 1945's `4-u59.bin`) are left out, as no set holds them.
Tengai's `4.u59`, optional in FBNeo, is left out too (`games/tengai/README.md`).
When the FBNeo pin moves, compare its tables again (docs/cores.md, "Bumping a pin").

### Releases left out

Some PC Engine games came out in several regions, or under another name, on nearly the same
card. Each gets one config: for the American release where there is one, as its text is in
English, and for Gunhed the Japanese one, which had a config already. The others (No-Intro's
names) are known and left out on purpose. Configs for the games on the left are added through
the table (docs/games.md, "PC Engine HuCards from a table"), Gunhed's aside; a left-out release
can be added there as a game of its own. The "Special Version" cards of Gunhed, Final Soldier
and Soldier Blade, made for score contests, are games of their own, not releases.

| Game | Left out |
|---|---|
| Aero Blasters (USA) | Aero Blasters (Japan) (En) |
| Gunhed (Japan) (`gunhed`) | Blazing Lazers (USA) |
| Cyber-Core (USA) | Cyber Core (Japan) (En) |
| Dead Moon (USA) | Dead Moon - Getsu Sekai no Akumu (Japan) (En) |
| Deep Blue (USA) | Deep Blue - Kaitei Shinwa (Japan) (En) |
| Dragon Spirit (USA) | Dragon Spirit (Japan) (En) |
| Fantasy Zone (USA) | Fantasy Zone (Japan) (En) |
| Galaga '90 (USA) | Galaga '88 (Japan) (En); Galaga '90 (Hong Kong) (En) (Unl) |
| SideArms (USA) | Hyper Dyne - SideArms (Hong Kong) (En) (Unl); Hyper Dyne - SideArms (Japan) (En) |
| Magical Chase (USA) | Magical Chase (Japan) |
| Ordyne (USA) | Ordyne (Japan) |
| Psychosis (USA) | Paranoia (Japan) (En) |
| R-Type (USA) | R-Type I (Hong Kong) (En) (Unl); R-Type I (Japan) (En); R-Type II (Hong Kong) (En) (Unl); R-Type II (Japan) (En) (V1.1); R-Type II (Japan) (En) |
| Raiden (USA) | Raiden (Japan) (En) |
| Soldier Blade (USA) | Soldier Blade (Japan) (En) |
| Super Star Soldier (USA) | Super Star Soldier (Japan) |
| Veigues (USA) | Veigues - Tactical Gladiator (Japan) (En) |
| Sinistron (USA) | Violent Soldier (Japan) (En) |

A new arcade game runs as its Japanese version, whether or not that plays differently, unless the
[Shmups Wiki](https://shmups.wiki) says players treat another as the reference; an American set
stays American. A World set that had its config before this rule stays too where no difference in
play was found, as agents and recordings of it exist: `gunbird`, `s1945`, `gunbird2`, `s1945ii`. The
other releases in a merged set get no config of their own. Of the sets here:

- `dogyuun` and `truxton2` switch by a core option, and `sonicwi2` and `pulstar` by the BIOS they
  run on;
- `s1945iii` and `dragnblz` switch by a core option too, though no difference in play was found
  (their READMEs);
- `samuraia` and `tengai` (World) can't switch, and the Japanese sets aren't in their zips;
- Fire Shark and Grind Stormer can't switch, but their zips hold the Japanese sets, `samesame`
  (the one-player original) and `vfive`, which play by other rules (their `game.toml`s say how);
- `sstriker` stays European: FBNeo offers no Japan for it, and the Japanese set, `mahoudai`, isn't
  in its zip;
- 1943 (Europe), R-Type II (World) and R-Type Leo (World) can't switch either, and run as the
  Japanese sets in their zips: `1943j`, `rtype2j` (the World version is easier) and `rtypeleoj`
  (the World version has no checkpoints and another second button);
- `ddonpach`, `esprade`, `rtype` and `salamand` stay as they are: the wiki names no
  difference in play that matters. Neither do `1941`, about whose versions it says nothing, and
  `imgfight`, on which it has no article, change;
- Battle Bakraid can't switch either, and runs as the Japanese set in its zip, `bbakraidj`;
- `batrideru` is American, as its zip has only the European and the American program; `donpachi`
  (its zip holds no other set) is too, and `espgal`, `1943kai` and `dspirit` are Japanese already.

Gunlock (`gunlock`, Taito F3) is left out until our FBNeo fork saves its EEPROM: a recording from
power-on may not replay (docs/cores.md, on `gunlock`).

Four arcade sets on Cave's CV1000 board are left out as well: Mushihimesama (`mushisam`),
Mushihimesama Futari Black Label (`futaribl`), Espgaluda II (`espgal2`) and DoDonPachi
DaiFukkatsu (`ddpdfk`). The pinned FBNeo runs them, but they can't be recorded: their savestates
are about 143 to 152 MB, and a recording's start state may be at most 64 MiB
(docs/recording-format.md).

### Atari ROMs

The Atari games' ROMs are the ones the ale-py wheel bundles (ale-py 0.12.1, the release our
ALE fork is pinned to), by the user's decision for this project: the one exception to "never
download". Install ale-py into a virtual environment outside the checkout (or in a
git-ignored directory) and use its `ale_py/roms/` directory as it is, as the ROM directory
(`--rom-dir`, `GTH_ROM_DIR` or `rom_dir`): never copy the ROMs anywhere else, commit or upload
them. `scripts/ale_parity.py` imports ale-py from that venv (docs/cores.md, "ALE parity").

```sh
uv venv ../alepy && uv pip install --python ../alepy ale-py==0.12.1
uv run gth audit data --rom-dir ../alepy/lib/python3.12/site-packages/ale_py/roms --game atari-pong
```

## Data directory

`RetroEnv.from_game(game_id, data_dir, ...)` takes everything but the content from a data
directory (the git-ignored `data/` in a checkout, or anywhere else):

```
<data_dir>/
  system/                 BIOS files at their game.toml paths, checked by name and SHA-1
                          (an archive by name); e.g. fbneo/pgm.zip; the Sega CD's
                          bios_CD_U.bin, bios_CD_E.bin and bios_CD_J.bin, all three, and
                          the PC Engine CD's syscard3.pce (docs/games.md, "Discs")
  cores/                  <core>_libretro.<so|dylib|dll>, unless core_path is given;
                          `gth cores fetch <data_dir>` puts the pinned builds here
  states/<game-id>/       reset savestates (game.toml `reset.state`, checked by SHA-1)
```

## Tests

Tests that need a user's ROM take the `rom` fixture, which skips without the ROM
(docs/testing.md, "ROM tests"). Tests of the lookup itself use `games/testcore`, whose files
the `testcore_data` fixture writes to a temporary directory.

## Local copies

Inside a checkout, the git-ignored `data/` directory holds local copies when a layout is needed,
for example for arcade sets that a core loads by set name:

```
data/
  roms/          content: <set>.zip for arcade, cartridge files, CD images (.cue + tracks or .chd)
  system/        BIOS files, e.g. syscard3.pce
    fbneo/       FBNeo BIOS zips, e.g. pgm.zip
```

Arcade sets are MAME zips named after the set: non-merged, split or merged all work with
FBNeo (docs/games.md, "Content and BIOS files"). A non-merged set is one zip. A split clone
has its own zip and lists its parent in `content.parents`, kept beside it. A merged clone
(`ddpdojblk` inside `ddp3.zip`) has no zip of its own: its content is `in_parent`, and the
harness finds it through the parent. Whether a set's contents
match what the pinned core expects is checked by hash in the audit (above), not assumed from
the name.

`roms/`, `system/`, `cores/` and `runs/` at the repo root are ignored as well, so a stray copy
there is never committed.
