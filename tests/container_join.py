"""The receiver's container, used as on a server (docs/upload.md, "In a Linux container"): pairs,
serves, takes a made-up recording, replays it and offers an app and a game's files. CI's
`receiver-image` job runs it on the image it built. Not a pytest test.

    python tests/container_join.py --image IMAGE WORK    # the container
    python tests/container_join.py --gth PATH WORK       # an installed gth, without a container

The container needs Docker and sudo, on Linux.

WORK is a directory, empty or missing. The recording, content and core are the test core's, made
here: no ROM (docs/libretro.md, "Test core").

The container runs as a server would run it: another user than root (99:100, Unraid's), a
read-only root file system, no capabilities, the host's network, and the content and releases
mounted read-only. The receiver binds the machine's LAN address and is asked from the machine
itself. That is also how a forwarder on the server reaches it (`tailscale serve`), so the refusals
checked here are what such a connection gets.

With the image, the machine also gets two more addresses on its loopback interface for a while
(`sudo ip addr`), and connects from them: one as a tailnet's devices have, and one that is neither
the LAN's nor a tailnet's.
"""

import argparse
import contextlib
import hashlib
import http.client
import json
import os
import shutil
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path

from gtharness import _native, cores, receive
from gtharness.env import GAMES_DIR
from receive_support import Client, key_of, manifest_of, sha256
from testcore_files import ROOT, build_testcore, write_testcore_files
from upload_join import free_port, lock_text, record, release

USER = "99:100"
NAME = "gth-receiver-join"
TAILNET_PEER = "100.64.0.1"
OTHER_PEER = "192.0.2.1"  # for documentation: nobody's
HEALTHY = ROOT / "docker" / "receiver" / "healthy.py"


def wait_for(what: str, seconds: float, done: Callable[[], bool]) -> None:
    deadline = time.monotonic() + seconds
    while not done():
        if time.monotonic() > deadline:
            raise AssertionError(f"waited {seconds:g} s for {what}")
        time.sleep(0.2)


class Installed:
    """``gth`` as an executable of this machine."""

    def __init__(self, gth: str, work: Path) -> None:
        self.gth = gth
        self.given, self.state = work / "given", work / "state"
        self.games = GAMES_DIR
        self.log = work / "receive.log"
        self.log.touch()
        self.process: subprocess.Popen[bytes] | None = None

    def run(self, *arguments: object) -> None:
        subprocess.run([self.gth, *map(str, arguments)], check=True)

    def read(self, path: Path) -> str:
        return path.read_text(encoding="utf-8")

    def start(self, *arguments: object) -> None:
        with self.log.open("ab") as log:
            self.process = subprocess.Popen(
                [self.gth, *map(str, arguments)], stdout=log, stderr=log
            )

    def healthy(self, host: str, port: int) -> bool:
        command = [sys.executable, str(HEALTHY), host, str(port)]
        return subprocess.run(command, stdout=subprocess.DEVNULL).returncode == 0

    def stop(self) -> int:
        """Stops the receiver as Docker does, and returns its exit status."""
        assert self.process is not None
        self.process.terminate()
        return self.process.wait(timeout=60)

    def logs(self) -> str:
        return self.log.read_text(encoding="utf-8", errors="replace")

    def end(self) -> None:
        if self.process is not None and self.process.poll() is None:
            self.process.kill()


class Container:
    """``gth`` in the image, as a server runs it."""

    def __init__(self, image: str, work: Path) -> None:
        self.image = image
        self.given, self.state = Path("/given"), Path("/state")
        self.games = Path("/usr/share/gth/games")
        self.options = [
            *("--network", "host", "--user", USER, "--read-only", "--tmpfs", "/tmp"),
            *("--cap-drop", "ALL", "--security-opt", "no-new-privileges:true"),
            *("-v", f"{work / 'given'}:/given:ro", "-v", f"{work / 'state'}:/state"),
        ]
        self.seen = ""
        # On a server the folders are the container's user's, who is none of this machine's.
        owner = ["--user", "0", "-v", f"{work / 'state'}:/state", "--entrypoint", "chown"]
        self.docker("run", "--rm", *owner, image, "-R", USER, "/state")

    def docker(self, *arguments: str) -> str:
        done = subprocess.run(["docker", *arguments], check=True, stdout=subprocess.PIPE, text=True)
        return done.stdout

    def run(self, *arguments: object) -> None:
        print(self.docker("run", "--rm", *self.options, self.image, *map(str, arguments)), end="")

    def read(self, path: Path) -> str:
        # The credentials are their owner's alone, so this can't read them from outside.
        options = [*self.options, "--entrypoint", "cat"]
        return self.docker("run", "--rm", *options, self.image, str(path))

    def start(self, *arguments: object) -> None:
        self.docker("run", "-d", "--name", NAME, *self.options, self.image, *map(str, arguments))

    def healthy(self, host: str, port: int) -> bool:
        script = "/usr/share/gth/healthy.py"
        command = ["docker", "exec", NAME, "python3", script, host, str(port)]
        return subprocess.run(command, stdout=subprocess.DEVNULL).returncode == 0

    def stop(self) -> int:
        self.docker("stop", "--time", "60", NAME)
        status = int(self.docker("inspect", "--format", "{{.State.ExitCode}}", NAME))
        self.seen += self.logs()
        self.docker("rm", NAME)
        return status

    def logs(self) -> str:
        done = subprocess.run(
            ["docker", "logs", NAME], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True
        )
        return self.seen + (done.stdout if done.returncode == 0 else "")

    def end(self) -> None:
        subprocess.run(["docker", "rm", "-f", NAME], capture_output=True)


def prepare(work: Path) -> tuple[Path, Path]:
    """Lays out what a server has: ``given`` (mounted read-only) and ``state``. Returns a fresh
    recording and the release's APK."""
    made = work / "made"
    data, roms = write_testcore_files(made)
    os.environ["GTH_ROM_DIR"] = str(roms)  # for the recorder; the receiver gets --rom-dir
    core = data / "cores" / _native.library_file("gth_testcore", cores.TARGET)
    core.parent.mkdir(parents=True)
    shutil.copyfile(build_testcore(), core)
    recording = record(core, data, made / "recorded")

    given, state = work / "given", work / "state"
    shutil.copytree(roms, given / "roms")
    (given / "cores.lock").write_text(lock_text("gth_testcore", core), encoding="utf-8")
    apk = release(given / "releases")
    shutil.copytree(data, state / "data")
    (state / "inbox").mkdir()
    (state / "credentials").mkdir()
    return recording, apk


def send(client: Client, recording: Path) -> str:
    """Uploads and commits ``recording`` as the phone does; returns its key."""
    key = key_of(recording)
    for name in receive.FILE_NAMES:
        body = (recording / name).read_bytes()
        headers = {"X-Sha256": hashlib.sha256(body).hexdigest()}
        answer = client.request("PUT", f"/recordings/{key}/files/{name}", body, headers)
        assert answer == (200, {"stored": True}), answer
    commit = json.dumps({"dir_name": recording.name, "files": manifest_of(recording).files})
    status, answer = client.request("POST", f"/recordings/{key}/commit", commit.encode())
    assert status == 200, answer
    return key


def download(client: Client, path: str) -> bytes:
    connection = client.connection()
    try:
        connection.request("GET", f"/v1{path}", headers={"Authorization": f"Bearer {client.token}"})
        response = connection.getresponse()
        assert response.status == 200, (path, response.status)
        return response.read()
    finally:
        connection.close()


def check_refusals(client: Client, key: str) -> None:
    """Being on the server's own address opens nothing: the token decides, for every request,
    and no request pairs."""
    connection = client.connection()
    try:
        connection.request("GET", "/v1/app")
        assert connection.getresponse().status == 401, "answered without a token"
    finally:
        connection.close()
    for method, path in [
        ("GET", "/app"),
        ("GET", "/games"),
        ("GET", f"/recordings/{key}"),
        ("PUT", f"/recordings/{key}/files/meta.toml"),
        ("POST", f"/recordings/{key}/commit"),
        ("POST", "/pair"),
    ]:
        body = None if method == "GET" else b"x"
        status, answer = client.request(method, path, body, token="0" * 64)
        assert (status, answer["code"]) == (401, "unauthorized"), (method, path, status)
    for path in ("/pair", "/pairing"):
        for method, body in (("GET", None), ("POST", b"{}")):
            status, answer = client.request(method, path, body)
            assert (status, answer["code"]) == (404, "not-found"), (method, path, status)


@contextlib.contextmanager
def own_addresses(*addresses: str) -> Iterator[None]:
    """Gives this machine ``addresses`` meanwhile, to connect from."""
    change = ("sudo", "-n", "ip", "addr")
    added = []
    try:
        for address in addresses:
            subprocess.run([*change, "add", f"{address}/32", "dev", "lo"], check=True)
            added.append(address)
        yield
    finally:
        for address in added:
            subprocess.run([*change, "del", f"{address}/32", "dev", "lo"], check=True)


def check_peers(client: Client, accepted: bool) -> None:
    """Whether a tailnet's device may ask, as ``accepted`` says: with the token only. One from
    anywhere else never may."""
    with own_addresses(TAILNET_PEER, OTHER_PEER):
        for source in (TAILNET_PEER, OTHER_PEER):
            peer = replace(client, source=source)
            if accepted and source == TAILNET_PEER:
                assert peer.request("GET", "/app")[0] == 200, source
                expected = (401, "unauthorized")
            else:
                status, answer = peer.request("GET", "/app")
                assert (status, answer["code"]) == (403, "forbidden-peer"), source
                expected = (403, "forbidden-peer")
            status, answer = peer.request("GET", "/app", token="0" * 64)
            assert (status, answer["code"]) == expected, source


def check(gth: Installed | Container, work: Path, recording: Path, apk: Path) -> None:
    host, port = receive.lan_address(), free_port()
    credentials = gth.state / "credentials"
    pairing_file = credentials / "pairing.json"
    pair = ("receive", "pair", "--credentials-dir", credentials, "--host", host, "--port", port)
    gth.run(*pair, "--file", pairing_file)
    pairing = json.loads(gth.read(pairing_file))
    client = Client(port, pairing["token"], pairing["cert_sha256"], host)
    checked_with = (
        *("--data-dir", gth.state / "data", "--rom-dir", gth.given / "roms"),
        *("--games-dir", gth.games, "--lock", gth.given / "cores.lock"),
    )
    serve = (
        *("receive", "serve", "--bind", host, "--port", port, "--credentials-dir", credentials),
        *("--inbox", gth.state / "inbox", *checked_with),
        *("--releases-dir", gth.given / "releases", "--offer-games"),
        *("--also-at", "receiver.invalid"),
    )
    assert not gth.healthy(host, port), "healthy before it runs"
    gth.start(*serve)
    wait_for("the receiver", 60, lambda: gth.healthy(host, port))

    key = key_of(recording)
    check_refusals(client, key)
    if isinstance(gth, Container):
        check_peers(client, accepted=True)
    assert send(client, recording) == key

    def verified() -> bool:
        _, answer = client.request("GET", f"/recordings/{key}")
        assert answer["status"] in ("stored", "verifying", "verified"), answer
        return answer["status"] == "verified"

    wait_for("the recording to be verified", 120, verified)
    filed = work / "state" / "inbox" / "verified" / "testcore" / recording.name
    for name in receive.FILE_NAMES:
        assert sha256(filed / name) == sha256(recording / name), name

    _, offer = client.request("GET", "/app")
    assert offer["also_at"] == [{"host": "receiver.invalid", "port": receive.DEFAULT_PORT}], offer
    assert download(client, f"/app/{offer['release']['sha256']}") == apk.read_bytes()
    wait_for("the games", 60, lambda: client.request("GET", "/games")[1]["ready"])
    games = client.request("GET", "/games")[1]["games"]
    for file in games["testcore"]["files"]:
        data = download(client, f"/games/files/{file['sha256']}")
        assert hashlib.sha256(data).hexdigest() == file["sha256"], file["name"]

    # A new container on the same folders, as after an update, for the LAN alone.
    assert gth.stop() == 0
    gth.start(*serve, "--lan-only")
    wait_for("the receiver again", 60, lambda: gth.healthy(host, port))
    check_refusals(client, key)
    if isinstance(gth, Container):
        check_peers(client, accepted=False)
    assert client.request("GET", f"/recordings/{key}") == (200, {"status": "verified"})
    assert gth.stop() == 0
    assert client.token not in gth.logs(), "the token is in the log"
    gth.run("receive", "check", gth.state / "inbox", *checked_with)

    if isinstance(gth, Container):
        owner = filed.stat()
        assert f"{owner.st_uid}:{owner.st_gid}" == USER, "the recording has another owner"


def main() -> int:
    parser = argparse.ArgumentParser(description="See the module's docstring.")
    which = parser.add_mutually_exclusive_group(required=True)
    which.add_argument("--image")
    which.add_argument("--gth")
    parser.add_argument("work", type=Path)
    args = parser.parse_args()
    work = args.work.resolve()
    work.mkdir(parents=True, exist_ok=True)
    recording, apk = prepare(work)
    gth = Container(args.image, work) if args.image else Installed(args.gth, work)
    try:
        check(gth, work, recording, apk)
    except (AssertionError, OSError, http.client.HTTPException, subprocess.SubprocessError):
        print(f"--- the receiver's log\n{gth.logs()}---", file=sys.stderr)
        raise
    finally:
        gth.end()
    print("container-join: paired, refused, stored, verified, offered and restarted")
    return 0


if __name__ == "__main__":
    sys.exit(main())
