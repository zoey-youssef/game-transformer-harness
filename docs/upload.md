# Uploading recordings to the Mac (`gth receive`)

Recordings made by the Android app (docs/android.md) are uploaded over the home LAN to a
receiver on the Mac, `gth receive`. It stores every complete one first, whatever it is, and
checks it later, apart from any request ("Checking"). The phone's job ends when a recording is
stored: it is then safe on the Mac. One that replays on the pinned desktop core with no desync is
`verified` and may feed `gth export-shards`. Only then does the phone delete its copy.

**Words.** "The Mac" in this document and in the code's comments is the machine the receiver runs
on, whichever it is. The app and the TV player say "the server" in every text, also where a machine
was a Mac when they were paired.

**State of this document.** The protocol below is the contract between the upload
clients, the app's (`android/.../upload/`) and the TV player's (`crates/gth-tv`, docs/tv.md,
"Upload"), and the receiver (`python/gtharness/receive/`). "The phone" below is either, unless
it says otherwise; the TV player never deletes its copy. Its names,
sizes, patterns and wire types exist as code on both sides, with shared test vectors; the
recording's names and directory-name rule come from Rust (`gth_record`). Both
are implemented and tested on the host and in CI, and recordings have been uploaded from a phone.
What is still to be checked on one is in docs/android.md, "Device checklist".

## Security model

The receiver takes files from the network and then runs an emulator on them, so:

- **Who may connect.** It binds the LAN interface's address only, never `0.0.0.0`. Before looking at
  anything else it refuses any peer that is neither on the LAN (private (RFC 1918), link-local,
  unique-local or loopback: `is_lan_peer`) nor at a tailnet's address (100.64.0.0/10:
  `is_tailnet_peer`), so the phone also gets through with Tailscale on. `--lan-only` refuses the
  tailnet too. Internet providers use that range as well: ["From a tailnet"](#from-a-tailnet) says
  what keeps their other customers out, and that where it doesn't, the certificate and the token are
  what protects. The start's log says what is accepted.
- **Who is trusted.** Every request carries `Authorization: Bearer <token>`, 32 random
  bytes shared once over USB (below), compared in constant time.
- **Confidentiality.** HTTPS with a self-signed certificate. The phone pins the
  certificate's SHA-256 and trusts nothing else: not the system's authorities, not the host
  name, not what mDNS answers. Recordings hold start states derived from ROMs, which must
  not be shared (docs/roms.md), even on the home LAN.
- **Nothing from the client names a path or a core.** The key, the file names and the
  directory name are checked against fixed patterns. What a recording says of itself, its
  `game.toml` included (it names files and a core), is client data that is only stored and
  compared: a replay happens only with a game config of ours that matches it ("Checking"), and
  takes the content and BIOS from this machine, and a core one of our `cores.lock`s pins. Every
  destination is resolved and checked to lie under the inbox, and nothing is ever overwritten.
- **What goes out is read-only and chosen here.** The phone can ask for the newest app and for
  the ROM and BIOS files of games ("Updates and games"), by the content's hash and only from
  the list the receiver made. ROMs go out only with `--offer-games`, only to a client with the
  token, and the log never says which. The app's signature, which Android checks, not this
  receiver, is what decides whether an update installs.
- **Sizes are capped** before a byte is read: a request with a body must give its
  `Content-Length` (chunked bodies are refused), which is checked against the file's cap
  (`MAX_FILE_BYTES`) or the commit's (`MAX_COMMIT_BYTES`), and no more than that is read.
  Decompression is capped when a recording is opened (docs/recording-format.md), and a
  recording of more than `MAX_FRAMES` frames is never replayed.

## Pairing

Once, with the phone on USB:

```sh
gth receive pair --adb
```

makes (or reuses) the receiver's certificate and token in its credentials directory
(`--credentials-dir`, default `<config dir>/receiver/`) and writes `pairing.json` into the
app's files (`adb shell run-as io.github.zoeyyoussef.gth`, which needs a debug build), then
reads it back to check it. `<config dir>` is the user
config file's directory (`GTH_CONFIG`'s, else `~/.config/gtharness`; docs/roms.md). The
certificate is an EC P-256 key self-signed for 100 years, since the phone pins it rather
than trusting its dates. The key, certificate and token are files with `0600` permissions
in a `0700` directory, made once and reused, so pairing again (a new phone, a reinstalled
app) keeps an already paired phone working; delete the directory to revoke them. They, not the
address, are what the phone knows the receiver by. `--host`
sets the fallback address (default: the LAN interface's, the one `serve` binds) and
`--port` the port. Without `--adb` or `--file` nothing is sent; the certificate's
fingerprint is always printed. The pairing:

```json
{
  "version": 1,
  "host": "192.168.1.20",
  "port": 47873,
  "token": "<64 hex digits: 32 random bytes>",
  "cert_sha256": "<64 hex digits: SHA-256 of the certificate in DER>",
  "name": "<the machine's name, under which the TV player also looks for it (<name>.local)>"
}
```

**The TV player** (docs/tv.md, "Upload") takes the same pairing as a file:
`gth receive pair --file ~/pairing.json`. Only its owner can read the file, and it holds the
token: keep it out of a checkout, copy it over ssh, never through the repo or a chat, and delete
the Mac's copy. Deleting the receiver's directory
revokes the phone and the TV player alike, since they share the token.

The token is never printed or logged on either side. After pairing, the phone finds the Mac
by mDNS (`_gthrec._tcp`, advertised with `dns-sd -R` on macOS, TXT `v=1`), falling back to
`host` and `port`. A discovered address is only a hint: a host that can't present the
pinned certificate is not the Mac.

## Requests

Base `https://<host>:<port>/v1`. Bodies and responses are JSON (`application/json`) except
a file's bytes. Every request is safe to repeat.

A recording's **key** is the SHA-256 of its manifest's lines, 64 lowercase hex digits: the
ASCII bytes `<name> <sha256>\n` for each of the five files in upload order (below), each
`<sha256>` the file's SHA-256 in lowercase hex, and nothing else. It covers every file's
bytes (`meta.toml` alone wouldn't: it holds no hash of `inputs.bin` or `checks.bin`), so a
key names exactly one complete recording. The phone computes it before uploading anything.

| Request | Body | Success |
|---|---|---|
| `GET /recordings/{key}` | none | `200` and a status (below). A key never seen is `uploading` with all five files missing |
| `PUT /recordings/{key}/files/{name}` | the file's bytes, with `Content-Length` and `X-Sha256: <hex of the body>` | `200 {"stored": true}`. The same content again changes nothing, also once the key is committed |
| `POST /recordings/{key}/commit` | `{"dir_name": "<name>.gthrec", "files": {"<name>": "<sha256>", ...all five}}`, with `Content-Length` | `200` and a status. Committing again with the same `dir_name` returns the current status, also after the receiver restarted |

`{name}` is one of `game.toml`, `start.state`, `inputs.bin`, `checks.bin`, `meta.toml`,
uploaded in that order. A commit with files still missing answers `uploading` with
`missing_files`, as a `GET` would.

A commit looks only at whether the upload is whole: that the key is the manifest's
(`key-mismatch`), and that every file is there (else `uploading`) with the manifest's hash
(`bad-recording`). It reads nothing of what the recording says. Any game, core build, settings or
label is stored, and so is one that doesn't open. If another recording already has the
`dir_name`, this one is stored under `<key>.gthrec`.

### Statuses

```json
{"status": "uploading", "missing_files": ["inputs.bin", "meta.toml"]}
{"status": "stored"}
{"status": "verifying"}
{"status": "verified"}
{"status": "desynced", "frame": 1234, "detail": "frame hash differs"}
{"status": "unverifiable", "reason": "gunhed: gunhed.zip (by SHA-1) isn't in ~/roms"}
```

| Status | Means | The phone |
|---|---|---|
| `uploading` | Not all files are there | PUTs `missing_files`, then commits |
| `stored` | **Safe on the Mac** (synced to its disk), not checked yet | has nothing left to send |
| `verifying` | Safe; being replayed | the same |
| `verified` | Replayed with no desync | **deletes its copy** |
| `desynced` | Safe; the replay differed at `frame` | keeps its copy |
| `unverifiable` | Safe; couldn't be replayed here (`reason`) so far | keeps its copy |

A status can still change, from `unverifiable` too. One the client doesn't know isn't taken for
safe: it asks again later, and no app update installs meanwhile. So a new status needs a new
protocol version, or must never go to an app that doesn't know it.

**`verified` is said only of the very files that were sent**, since the phone deletes its copy on
it. The key is made of their hashes, so the receiver computes it again from the files it stored,
before it checks them and each time it answers `verified`. If they were changed, replaced or
removed since, it answers `unverifiable`.

**Requests for one recording may overlap** (the phone repeats a request whose answer it
lost while the first is still being handled). The receiver handles commits one at a time
and replaces a key's record whole, so a repeated commit answers the status of the first
and never a refusal, and two recordings claiming one `dir_name` are both stored.

**A committed key stays known.** The receiver writes the key's record to disk before it
moves the files, so after a restart (the Mac slept, the process was killed) a `GET` for a
committed key still answers `stored` or later, never `uploading`, and recordings that were
waiting for their check are queued again. `verified` is answered only once the recording
is in `verified/` (or `practice/`): a move that a crash interrupted is finished first.

### Refusals

A refused request answers `{"error": "<for a person>", "code": "<slug>"}`. The refusals
about a recording (400, 409, 411, 413, 422) end its upload: a retry would be refused again by this
receiver, so the app shows it and tries again only when it next opens. 401, 403 and 404 say
nothing about the recording (a wrong token, the wrong network, a receiver of another version):
they block every upload until the pairing, network or receiver changes, and the app retries later.
`5xx` (a full disk is one) and a failed connection are retried.

The receiver reads a refused request's body to its end before answering (up to the file's
cap for one of the five files, the commit's otherwise), so a client that sends the whole
body first still gets the answer, except where reading it is the problem: a peer off the LAN
(403), no usable `Content-Length` (411), or one over the cap (413). Those bodies are never
read as a request, and the connection closes after the answer (`Connection: close`). Every
connection closes lingering: the receiver ends its sending side, then discards what the
client still sends (at most 1 MiB, for at most 2 s) until the client closes, since a close
with unread bytes would make TCP send a reset that can destroy the answer before the client
reads it.

| Status | `code` | When |
|---|---|---|
| 400 | `bad-key` | the key isn't 64 lowercase hex digits |
| 400 | `bad-file-name` | not one of the five names |
| 400 | `bad-hash` | the body's SHA-256 isn't `X-Sha256` |
| 400 | `bad-manifest` | the commit body isn't `{dir_name, files}` with exactly the five files and hex hashes |
| 401 | `unauthorized` | a missing or wrong token |
| 403 | `forbidden-peer` | the peer is neither on the LAN nor in a tailnet, or with `--lan-only` not on the LAN |
| 404 | `not-found` | no such request (method and path) |
| 404 | `not-offered` | no file with that hash is offered (any more) |
| 416 | `bad-range` | a `Range` that starts at or past the file's end |
| 409 | `conflict` | different content for a file already uploaded or committed under this key |
| 411 | `length-required` | a PUT or commit without `Content-Length` (chunked bodies included) |
| 413 | `too-large` | `Content-Length` over the file's cap, or over the commit's |
| 422 | `bad-dir-name` | `dir_name` fails the pattern |
| 422 | `key-mismatch` | the key isn't the SHA-256 of the manifest's lines |
| 422 | `bad-recording` | a file's hash differs from the manifest |
| 500 | `internal` | the receiver failed (logged on the Mac); retried |
| 507 | `no-space` | the body would leave under 500 MB free on the inbox's disk; retried |

**`dir_name`** is kept as the phone names it, because rewind clips name their parent by
directory name (`[branch] parent`, `[[rewind]] clip`). It must be one plain path component
ending in the recording suffix, by the rule of `gth_record::is_recording_dir_name`
(`crates/gth-record/src/files.rs` states it, with `RECORDING_SUFFIX` and
`MAX_DIR_NAME_BYTES`), which the receiver calls through `_native`; the five file names are
`gth_record::RECORDING_FILES`, in upload order.

### Caps

| File | Largest PUT |
|---|---|
| `meta.toml` | 64 KiB |
| `game.toml` | 256 KiB |
| `inputs.bin` | 16 MiB |
| `start.state`, `checks.bin` | 64 MiB |
| the commit body | 16 KiB |

A recording of more than 1,000,000 frames is stored but never replayed (a phone recording is
split every 5 minutes, about 18,000 frames).

### Test vectors

The file list, the directory-name rule (suffix, byte limit, valid and invalid names) and the
protocol version and service type are in one file,
`android/app/src/test/resources/upload/protocol-vectors.json`, which three tests read: Rust's
(`crates/gth-record/tests/vectors.rs`, against `gth_record`, the one source of the names), the
app's (`ProtocolVectorsTest.kt`, against `Protocol.kt`'s copies) and the receiver's
(`tests/receive/test_protocol.py`). Change a name in Rust and the vectors, and the app's test fails
until `Protocol.kt` follows.

Both sides also test these (`tests/receive/test_protocol.py`, `ProtocolTest.kt`):

- a recording whose five files all have the SHA-256 of no bytes
  (`e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855`) has the key
  `5ac6fd4c0fefbf2e55f03e007355e4f25ba09bcfeaa5956d46d817c01d7552ed`;
- the app's test recording (`android/app/src/test/resources/upload/`, file hashes
  `0fc0cd6d…`, `826d5882…`, `8a3865ec…`, `25581aaf…`, `e9a8a018…` in upload order) has the key
  `900989b535d7b6759dfcdfe3edf614c5461f54050bcd4b0bb5104ae697e77476`;
- `ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad` (the SHA-256 of `abc`)
  is a key; its uppercase form is not.

### Testing the join

The vectors above keep the two sides' constants equal; the join test checks that they
actually talk. `scripts/upload-join.sh` (CI's `upload-join` job, on every push) starts the
real receiver on loopback (`tests/upload_join.py`: a fresh test-core recording, the pairing
from `receive.pair`, `receive.serve` with a cores lock pinning the test core) and runs
`UploadJoinTest.kt` on the JVM: `UploadWorker.step` over `HttpsUploadClient`, with the
`pairing.json` the receiver wrote, pass after pass until the receiver answers `verified`, then
the phone's deletion. A second test downloads the release and the game files that the receiver
offers, and compares them with the originals. Only WorkManager and mDNS discovery are left out
(the address is the pairing's). Outside the script the Kotlin test skips; the script fails unless
the test's JUnit report shows it ran and passed, so a skip can't pass for a join. Locally, with the
Python env and JDK 21:

```sh
JAVA_HOME=$(/usr/libexec/java_home -v 21) scripts/upload-join.sh -Pgth.native=skip
```

`scripts/upload-join.sh --tv` does the same with the TV player's client (docs/tv.md, "Upload";
`crates/gth-tv/tests/upload.rs`), in tv.yml's `upload-join` job: a run and a practice try are
sent until both are verified and filed, and a receiver with another certificate gets nothing. It
needs the Python env only.

A field renamed on one side only (say the commit's `dir_name`, with the Kotlin tests updated
to match) passes every Kotlin unit test and fails this one (`bad-manifest`).

## Files on the Mac

Under `--inbox`:

| Path | Holds |
|---|---|
| `.staging/<key>/<name>` | an upload in progress |
| `.staging/.partial/` | PUT bodies being received, renamed into place once whole and checked |
| `keys/<key>.json` | the key's record, written at commit before the files move: `dir_name`, `folder` (the name it is stored under: its own, or one made of its key if another record or folder has that), the manifest's `files` and the commit time; its check adds `game_id`, `practice`, `game_config_identical` and the outcome |
| `received/<folder>/` | stored: not checked yet, or it couldn't be |
| `verified/<game_id>/<folder>/` | replayed with no desync: what `gth export-shards` reads |
| `practice/<game_id>/<folder>/` | the same for practice tries (`[practice]`, docs/recording-format.md, "Practice"): apart, since `verified/` holds whole runs for training |
| `desynced/<folder>/` | kept for the investigation; the frame and detail are in its record and receipt |
| `receipts.jsonl` | one JSON line per check (a log; `keys/` is what the receiver reads) |

A record is only ever replaced whole (a temporary file, fsync, rename, directory fsync), and
every rename of a staged file or recording directory is followed by syncing both directories. A
commit writes the record, then renames `.staging/<key>` to `received/<folder>`; a check
writes the outcome, then moves the directory. A crash between the two is finished by the
next request for the key or the next start, so the record is the truth.

## Checking

A stored recording is checked in the background, one at a time, oldest first. The check never
deletes a recording, and a request never waits for it. It needs, in this order:

1. **The recording opens**: `meta.toml` names a game and a core, has at most 1,000,000 frames,
   names parents and clips that could be recordings' names, and the files pass the checks and
   decompression caps of docs/recording-format.md.
2. **Our settings of its game**: a `games/<id>/game.toml` of ours that its own matches. Both
   parse, and every top-level field is equal except `title`, `ram`, `reward` and `episode`.
3. **The game's files**: the content, found as `gth` finds it (`--rom-dir`, `GTH_ROM_DIR` or the
   user config), and the BIOS in `<data dir>/system/`.
4. **Its core**: a build that a `cores.lock` of ours pins for this machine, by SHA-256, of the
   version and, if any has it, the source commit its `meta.toml` gives.

Then it is replayed in a process of its own (one core per process), stopped if it runs past a
minute plus ten seconds per minute of game time. That allows replay at 6x realtime; the slowest
game measured, `ddp3` on the pinned FBNeo, replays at about 21x on an M4 Mac under load.

With no desync it is `verified`, with one `desynced`: both are settled. Without one of the four,
or if the replay fails, it is `unverifiable` with the reason and stays in `received/`. It is
tried again when the receiver starts; a few minutes after a change to the checkout's games, the
cores, the BIOS files, the ROMs or what main has published; and every hour if only the network
was missing or the receiver itself failed (a full disk). A desync on a core from another source
commit than the recording's counts as `unverifiable`: the core may be what differs.

### Where its settings and core come from

The phone's app and the receiver's checkout pin different cores, or have different settings, for
a while around every bump, and a new game may reach the app first. So after the checkout's own,
the receiver goes through what this repo has published (`receive/published.py`): every version of
`cores.lock` and of `games/<id>/game.toml` in `main`'s history on GitHub, newest first. The first
that fits the recording is used, also when main has since removed the game. No other branch, fork or pull request counts.

The core is loaded from `<data dir>/cores/` if it has the pinned hash. Otherwise it is downloaded
from our core releases (docs/cores.md), checked against the `cores.lock` that pins it, and kept in
`<data dir>/builds/<sha256>/`. So the receiver needs no `gth cores fetch`, and checks recordings of
newer and older apps without a new checkout or image. What does need one is a new recording format
or a change to the native module.

**A new `game.toml` field: update the receiver first**, then release the app. A receiver from before
the field can't read a config that has it. It skips those versions of our settings, published or in its checkout (which it says once
on stderr, as the file could also have a typo), so it still
checks recordings of games that have an older version without the field, but a game that never had
one is `unverifiable` until the receiver is updated, which then tries it again. It also offers no
files for the games whose config it can't read (below). Nothing is lost or refused meanwhile.
`title` is such a field. Recordings leave it out, so the receiver reads the uploads themselves
either way. A receiver from before `title` skips only the published versions: once its checkout
has the titles, every game in it is `unverifiable` until the new receiver starts, so update the
checkout and restart it together.

The recording only selects. Its game id, whose form is checked, names a path in this repo. Its core
version and commit are compared with our pins, and a build's hash always comes from a lock. One
build is downloaded at a time, at most 250 MB, and only for a recording that has everything else.
At most 2 GB of them are kept, the ones used longest ago going first, and none is fetched when the
disk is nearly full.

GitHub answers 60 requests for a file's history an hour without an account. A history is kept for
10 minutes, also when it couldn't be had, so a burst of recordings asks once. Without a network
the last known one still counts.

**Matching** (step 2) is about the replay only. A title only names the game, and no recording
keeps it. The three other fields that may differ are rules computed from RAM after the fact, tuned as a game is worked on: the replay drives the core with the
recorded inputs alone (a continue script's frames are in `inputs.bin`) and checks the RAM
variables the recording was made with, so they can't change its outcome. Every other field must
be equal: the core, `settle_frames`, `core_options`, content and BIOS, which the replay loads the
core with, and the buttons, reset, orientation, crop, `sprite_hw` and Atari action set, which it
doesn't read but which define the game a recording is of. The two lists are
`GAME_CONFIG_COMPARED` and `GAME_CONFIG_IGNORED` in `python/gtharness/receive/checking.py`; a
test fails when a `GameConfig` field is in neither. The record and each receipt keep
`game_config_identical`, whether the file is byte for byte the canonical form
(`GameConfig.recorded_toml()`, what a recorder writes) of ours, so drift in the ignored fields stays
visible. A verified recording keeps its own `game.toml`, and `gth export-shards` labels it from
that (its RAM variables, continue-script frames). A recording made before a game had today's RAM
rules gives shards without the newer RAM columns, so reward and score code that needs them skips
or refuses it; `game_config_identical: false` flags such recordings.

## Updates and games

Four more requests, all `GET`, let the phone update its app and fetch what its games need. They
take the same token and the same checks as the others.

| Request | Success |
|---|---|
| `GET /app` | `200 {"release": {"version_name", "version_code", "size", "sha256"}, "also_at": [{"host", "port"}]}`: the newest release ("App releases"), or `null` |
| `GET /app/{sha256}` | the APK's bytes |
| `GET /games` | `200 {"ready": true, "games": {"<id>": {"files": [{"role", "name", "size", "sha256"}]}}}` |
| `GET /games/files/{sha256}` | the file's bytes |

- **Going on after a lost connection.** Both byte requests take `Range: bytes=N-` (`206`, with
  `Content-Range`). A hash names one content, so what follows is always the same file's, even
  if a newer release was published meanwhile. Any other range is answered whole.
- **Games** are offered only with `--offer-games`, which needs `--rom-dir` on the command line:
  the folder ROMs are offered from is never a default. The games are the newest release's (the
  checkout's, without releases), so the list doesn't wait for a new checkout or image either. A game
  is listed when every file it needs passes the audit (docs/roms.md, "Auditing"), from the ROM
  directory and `<data dir>/system`, and this receiver can read its `game.toml`. Nothing else in
  those directories is listed. `role` is
  `content`, `parent`, `track` or `bios`. `name` is the one the core looks for (game.toml's, or
  for a track its cue sheet's), under `system/` for a `bios`, where it may have directories
  (`fbneo/pgm.zip`).
- **Hashing** every file takes a while, so a thread does it at the start (`ready` is false until
  then), and again after a `GET /games` finds a new release, or a file added, changed or removed.
  That request is answered with the old list, the next ones with the new. A file that changed
  since it was hashed isn't sent.
- **The log** shows `GET /v1/games/files/...` and how many games are offered, never a file's
  name, path or hash.
- **Game configs aren't offered**: `game.toml` comes with the app, as its cores do, so a new game
  is a new app release, plus its files from here.

### Moving the receiver

The phone knows its receiver by the certificate and token, not by its address, so a receiver can
move to another machine without pairing again:

1. On another kind of machine, first see that your recordings replay there: copy some to it, and
   let `gth receive check` go through them with that machine's cores, ROMs and BIOS files. It
   prints each one's outcome, changes nothing in the folder, and ends with 0 only if all are
   verified. The old receiver keeps running meanwhile.

   ```sh
   gth receive check FOLDER --data-dir DIR --rom-dir DIR [--games-dir DIR] [--lock FILE]
   ```

2. While the old one runs, start it with `--also-at <new host>[:port]`. The phone keeps the
   address from its next `GET /app` and tries it after the others. The host is a name or an IPv4
   address: the app takes no IPv6 one.
3. Stop the old one. Copy its credentials directory, its inbox (so that what was verified stays
   known) and its releases folder.
4. Start the new one with them. One receiver at a time: two would split the inbox.

If the phone missed step 2, type the new address in the app's Settings ("Server's address").

## App releases

The receiver knows the app's builds from one folder, `--releases-dir`, which it only reads.
A build gets there from the machine that made it, with the Android SDK at hand. From a clean
checkout of main, `scripts/publish-app.sh` does it all (docs/android.md, "Publishing an update"); its
last step alone is:

```sh
gth receive publish app-debug.apk --releases-dir DIR --commit <full hash>
```

```
<releases dir>/<versionCode>/
  release.json             format version, version name and code, the APK's size and SHA-256,
                           the commit, the SHA-256 of the signing certificate
  gth-<version>.apk
```

`publish` changes nothing unless the APK is this app, its signature verifies, its version is
above every release there (versionCode follows docs/android.md, "Releases"), its signer is the
newest release's, its games load, its cores are exactly the ones its own `cores.lock` pins for
the phone, and its native library carries `--commit`. The finished folder appears by one rename.

The folder is read again whenever it is needed, so a new release needs no restart. A release counts
only while its APK has the right hash: one still being copied to another machine, or damaged, is
left out, and the log says why. Only the newest is needed: a recording's check doesn't use the
folder. The signing key is never read by any of this: Gradle signs the APK, and `publish` only looks
at the result.

## Running the receiver

```sh
gth receive serve --inbox ~/gth-inbox --data-dir data [--rom-dir ~/roms] [--port 47873] [--bind ADDR] \
    [--releases-dir DIR] [--offer-games] [--also-at HOST[:PORT]] [--lan-only] \
    [--credentials-dir DIR] \
    [--games-dir DIR] [--lock FILE]
```

It serves HTTPS on the LAN interface's address (`--bind` picks another; `0.0.0.0` and `::`
are refused) and prints the address and the certificate's fingerprint. On macOS it
advertises itself over mDNS with `dns-sd -R`. It checks what the last run left waiting
before new uploads. It needs `gth receive pair` first; the cores it fetches itself
("Where its settings and core come from"). Exit status: 0 on Ctrl-C or SIGTERM, 2 on a usage or config error.

- **macOS firewall.** The first time it listens, macOS asks whether Python may accept
  incoming connections: allow it, or the phone can't connect.
- **Running at login** (optional): a LaunchAgent in
  `~/Library/LaunchAgents/io.github.zoeyyoussef.gth.receive.plist`, loaded with
  `launchctl bootstrap gui/$(id -u) <plist>`. Replace the `/ABSOLUTE/PATH/TO` paths:

  ```xml
  <?xml version="1.0" encoding="UTF-8"?>
  <!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
  <plist version="1.0">
  <dict>
    <key>Label</key><string>io.github.zoeyyoussef.gth.receive</string>
    <key>ProgramArguments</key>
    <array>
      <string>/ABSOLUTE/PATH/TO/checkout/.venv/bin/gth</string>
      <string>receive</string><string>serve</string>
      <string>--inbox</string><string>/ABSOLUTE/PATH/TO/inbox</string>
      <string>--data-dir</string><string>/ABSOLUTE/PATH/TO/checkout/data</string>
    </array>
    <key>RunAtLoad</key><true/>
    <key>KeepAlive</key><true/>
    <key>StandardErrorPath</key><string>/ABSOLUTE/PATH/TO/inbox/receive.log</string>
  </dict>
  </plist>
  ```

- **Other OSes.** The receiver runs, but advertises nothing over mDNS: the phone uses the
  host and port it was paired with.
- **In a Linux container**, on a server: the next section.
- **A `desynced` recording** is in `desynced/<folder>/`, with its first bad frame and the
  detail in `keys/<key>.json` and `receipts.jsonl`. It is never exported, and the phone
  keeps its copy. It usually means the app's core build or core options differ from the
  Mac's in a way that changes emulation: compare `[core]` in its `meta.toml` with
  `cores.lock`, and step through the frames before the desync with
  `gtharness.record.Replayer` (`run_to`, `native_frame`, `memory`).
- **An `unverifiable` recording** says why in its status and receipt. Add the ROM or BIOS it names;
  the rest the receiver tries again by itself ("Checking").
- **`recorded with ..., which no cores.lock here or published pins for ...`**: the app was built
  with a core that isn't on `main` (a test build of a branch), or there is no build of it for
  this machine. It is tried again when `main`'s pins change.

## In a Linux container

`docker/receiver/Dockerfile` builds an image of the receiver for x86-64 Linux. It holds this repo's
code, the game configs and `cores.lock`: no ROM, BIOS file, core, recording or key. This repo is
public, so a server's addresses and paths belong in its own compose file, not here.

```sh
docker build --platform linux/amd64 -f docker/receiver/Dockerfile -t gth-receiver .   # or pull it
docker run -d --network host --user UID:GID --read-only --tmpfs /tmp \
    --cap-drop ALL --security-opt no-new-privileges:true \
    -v INBOX:/inbox -v DATA:/data -v CREDENTIALS:/credentials \
    -v ROMS:/roms:ro -v RELEASES:/releases:ro \
    gth-receiver receive serve --bind LAN_ADDRESS \
    --inbox /inbox --data-dir /data --credentials-dir /credentials \
    --rom-dir /roms --releases-dir /releases --offer-games \
    --games-dir /usr/share/gth/games --lock /usr/share/gth/cores.lock
```

- **Every path is an option,** so nothing is read from a home directory. The last two are in the
  image; the rest are mounted. `/data` needs `system/` with the BIOS files, and must allow
  executing files (no `noexec`): the cores it fetches are loaded from there.
- **The user** you give must own `INBOX`, `DATA` and `CREDENTIALS` (`chown -R UID:GID`), being able
  to write there isn't enough: `gth receive pair` closes the credentials to everyone else, which
  only their owner may do.
- **The host's network, or an address of its own on the LAN,** never Docker's default bridge with a
  published port. Behind that, a connection can appear to come from the bridge's own private address
  wherever it started, and the check for LAN peers ("Security model") would let every one through,
  leaving the token as the only lock.
- **Devices in a tailnet** are accepted too, unless `--lan-only`: ["From a tailnet"](#from-a-tailnet).
- **No mDNS advert:** give the phone the addresses with `--also-at`, once per address, before the
  move ("Moving the receiver") and on the new receiver too.
- **Health:** `python3 /usr/share/gth/healthy.py ADDRESS [PORT]` in the container ends with 0 if the
  receiver there answers.
- **Updating.** The Mac's receiver can follow `main` from a checkout; an image changes only when it
  is built again. It still checks recordings of newer apps ("Where its settings and core come
  from"), except after a new recording format or `game.toml` field: then update the image first.

`main` publishes the image as `ghcr.io/zoey-youssef/gth-receiver:0.1.<n>`, a public package, when
something that goes into it changed (`.github/workflows/receiver-image.yml`). Use it by version and
digest, which the run's summary gives; a version is never replaced. Only that job may write
packages, and it publishes the very image it has just checked. Branches do the same checks and
publish nothing. GitHub makes a new package private: after the first publish, the owner sets it to
public once, in the package's settings.

The checks look through every file in every layer (`tests/image_files.py`), then run it as above
(`tests/container_join.py`): it pairs, refuses requests without the token, takes a test-core
recording until it is `verified`, hands out a release and a game's files, starts again on the same
folders, refuses a tailnet's address with `--lan-only` only, and `gth receive check` finds the
recording verified. Then they load every pinned core in it. What that leaves out: real games on
Linux (docs/cores.md, "Cross-platform replay"), so check copies of your own recordings there before
you move the receiver ("Moving the receiver").

## From a tailnet

A phone with Tailscale on can reach the receiver's LAN address through the tailnet, at home and
away, if the server is a subnet router for that address
(`tailscale set --advertise-routes=LAN_ADDRESS/32`, allowed in the admin console). Its connections
then come from its tailnet address, in 100.64.0.0/10 (RFC 6598), which isn't the LAN's. The receiver
accepts that range by default, or uploads would stop whenever Tailscale is on. Nothing else changes:
the phone checks the pinned certificate, and every request needs the token.

```sh
gth receive serve ... --lan-only    # refuses the range: 403 forbidden-peer
```

A tailnet's IPv6 addresses (`fd7a:115c:a1e0::/48`) are unique-local, so a receiver bound to an IPv6
address takes them for the LAN's, also with `--lan-only`. An IPv4-mapped peer
(`::ffff:100.64.0.1`) counts as its IPv4 address.

**Can a device outside the tailnet come from such an address?** The receiver sees only the address,
so it relies on the server's firewall:

- Tailscale on Linux drops what comes from 100.64.0.0/10 on any interface but its own (`ts-input`;
  `iptables -S ts-input` shows it, or `nft list ruleset`), before it reaches the receiver. That
  holds for the host's network, not for a container with an address of its own on the LAN: use
  `--lan-only` there.
- It lets through 100.115.92.0/23, which ChromeOS uses inside a machine and Tailscale gives to no
  device.
- The rule is missing with `--netfilter-mode=off`, while Tailscale isn't running, where the
  tailnet's policy sets `disable-linux-cgnat-drop-rule`, and on systems other than Linux.
- Internet providers use the same range between their routers and their customers (carrier-grade
  NAT). Without the rule, a neighbour there could reach the receiver if the server were connected to
  the provider's network directly. Behind a home router it isn't: only someone on the LAN could make
  up such an address, who is accepted anyway.

In each of these cases the certificate and the token are what protects: use `--lan-only` where no
tailnet is used and the server isn't behind a router. Every device of the tailnet passes this check,
shared ones too, unless the tailnet's own rules keep it from the port.

**Without a subnet route,** a forwarder on the server that only the tailnet reaches can pass
connections on, such as `tailscale serve --tcp=47873 tcp://LAN_ADDRESS:47873`, with the server's
tailnet name in `--also-at`. It passes the bytes on as they are, so the pin and the token work as
always. To the receiver such a connection comes from the server itself, so it gets through with
`--lan-only` too, and the log can't say which device it was. Never put a forwarder the internet can
reach (`tailscale funnel`, a router's port) in front of the receiver.

## Client

The app's side, in `android/.../upload/` (docs/android.md, "Upload", for where it sits in
the app). `UploadWorker.kt`'s class comment lists one pass's steps.

**The queue.** Every finished recording and every rewind clip is enqueued as WorkManager
work unique to its directory name (`upload:<name>`), so enqueuing twice is harmless. The
recordings directory is the queue's truth: a recording is queued while its complete
directory exists. When the app starts it finishes what a killed pass left and enqueues every
recording again but the `desynced` ones, which are settled: those still to send, the refused ones
(a newer receiver may take them), and the safe ones, since their check may have ended. That is
when a copy verified meanwhile is deleted. "Starts" is whenever Home comes back, at most every
10 minutes.

**When it runs.** Only on an unmetered network, with exponential backoff from 30 s. So never over
mobile data, at home or away. A VPN says itself whether it is metered: Tailscale's app passes on
what the network under it is, so it changes nothing here. The app opens ordinary connections, which
Android sends through the VPN unless the app is excluded there.

A connection that fails, a 5xx, a response that isn't a status, or a status this build doesn't
know is a retry. Any status from `stored` on ends the work: nobody waits for the check. A
refusal of the phone rather than the recording (`401`, `403`, `404`: a token rotated by
pairing again, a phone off the LAN, a receiver without this API) is retried as well, and Home
and Settings say why while a recording waits, until the Mac accepts a request again. The
phone notes which pairing was refused: when Home shows after `gth receive pair` replaced it,
the waiting work restarts at once instead of after its backoff. Any other 4xx ends that
recording's work as `refused`, until the app next starts or the user presses "Retry uploads now"
in Settings. Passes that overlap (a retry, "Retry uploads now") need nothing special: the Mac
answers the same PUT again with `200`, also after commit, and a repeated commit with the
current status. A `409` means the Mac holds other content under the key: refused.

**One pass.** Hash the five files (streamed), compute the key, `GET` the status. On
`uploading`, `PUT` each file in `missing_files` in upload order, then `POST` the commit.
Every step can be repeated after a kill, so a pass resumes where the Mac's `missing_files`
say. A `missing_files` entry that isn't one of the five names is a refusal: the phone never
sends anything else. On `verified` the phone deletes its copy; every other status keeps it,
with the Mac's detail. A recording the Mac no longer knows (`uploading` again) is sent again.

**Finding the Mac.** Each pass tries, in order, until one completes a TLS handshake with the
pinned certificate: the address typed in Settings, if any; the addresses advertising
`_gthrec._tcp` with `v=1` (an NsdManager browse of 2 s in all, then up to 2 s to resolve each
of at most four services, IPv4 only); the address that last accepted a request; the ones the
receiver said it can also be found at (`also_at`, "Updates and games"); and the pairing's own.
A refused connection or another certificate moves on to the next address, and so does a `403`: the
receiver may see the phone come from elsewhere at another of its addresses (a forwarder's, "From a
tailnet"). Only if no other address accepts it is the phone refused. The token is sent only after
the pinned handshake. The pin is the whole identity: the certificate's host name and validity dates
are not checked.

**What the player sees.** Home shows how many recordings wait for the server and how many are safe on
it (the ones the phone has deleted too), and how many it refused, if any, with a button saying
why; and why the server refuses the phone if it does. Settings shows the same, when and where the
server last accepted a request, "Retry uploads now" (re-enqueues everything not running, restarting the
backoff), and, if some are safe but `desynced` or `unverifiable`, one button that lists them with
the Mac's detail. The phone's copies of those and of the refused ones can be deleted there, after a
confirmation.

**Updates and games.** A pass of their own (`UpdateWorker`) asks for `GET /app` and `GET /games` when
Home shows and after the last waiting recording is safe, and downloads what the phone needs
(docs/android.md, "Updates" and "Games from the receiver"). It fails and retries apart from the
uploads; a 404 from an older receiver means there is nothing.

**State on the phone.** Beside the recordings, never in WorkManager's data:
`<name>.gthrec.upload` is the status the worker last saw for that recording (status,
detail, time), and `uploads.json` holds the number of recordings verified so far, the
address and time of the Mac's last accepted request, the address typed in Settings, the
receiver's `also_at`, and why it refuses the phone, if it does.
