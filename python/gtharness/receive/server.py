"""Serving: the HTTPS server in front of a :class:`~gtharness.receive.inbox.Receiver`, its
verify worker, the mDNS advert and ``gth receive serve``."""

from __future__ import annotations

import hmac
import ipaddress
import json
import queue
import re
import signal
import socket
import ssl
import subprocess
import sys
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, BinaryIO

from gtharness.errors import ConfigError
from gtharness.receive.inbox import Receiver
from gtharness.receive.offers import Offers
from gtharness.receive.pairing import Credentials, credentials, lan_address
from gtharness.receive.protocol import (
    MAX_COMMIT_BYTES,
    MAX_FILE_BYTES,
    PROTOCOL_VERSION,
    SERVICE_TYPE,
    TAILNET,
    Manifest,
    Refused,
    check_key,
    is_lan_peer,
    is_tailnet_peer,
)


class _Body:
    """A request body: never more than ``Content-Length`` bytes of the connection."""

    def __init__(self, stream: Any, length: int) -> None:
        self.stream = stream
        self.left = length

    def read(self, size: int) -> bytes:
        data: bytes = self.stream.read(min(size, self.left))
        self.left -= len(data)
        return data


LINGER_SECONDS = 2.0
LINGER_BYTES = 1 << 20


def _linger(connection: socket.socket) -> None:
    """Closes a connection without losing the answer just sent: a close with request bytes
    still unread (a body refused before it was read) makes TCP send a reset, which can
    discard the answer before the client has read it. So the sending side is shut first
    (the client sees the end of the answer), then what the client still sends is read and
    discarded, at most ``LINGER_BYTES`` for at most ``LINGER_SECONDS``, until it closes."""
    try:
        # On a TLS socket this drops TLS (no close_notify) and shuts the TCP side; what is
        # read after it is the raw, still-encrypted stream, discarded unread.
        connection.shutdown(socket.SHUT_WR)
        deadline = time.monotonic() + LINGER_SECONDS
        left = LINGER_BYTES
        while left > 0 and (wait := deadline - time.monotonic()) > 0:
            connection.settimeout(wait)
            data = connection.recv(min(left, 65536))
            if not data:
                break
            left -= len(data)
    except OSError:
        pass  # Reset, timed out or already gone: nothing left to protect.
    finally:
        connection.close()


_GET = re.compile(r"/v1/recordings/([^/]+)")
_PUT = re.compile(r"/v1/recordings/([^/]+)/files/([^/]+)")
_POST = re.compile(r"/v1/recordings/([^/]+)/commit")
_APP_FILE = re.compile(r"/v1/app/([0-9a-f]{64})")
_GAME_FILE = re.compile(r"/v1/games/files/([0-9a-f]{64})")
_GAME_FILE_IN_LOG = re.compile(r"/v1/games/files/\S*")
_RANGE = re.compile(r"bytes=([0-9]{1,18})-")


class _Handler(BaseHTTPRequestHandler):
    server: ReceiverServer
    protocol_version = "HTTP/1.1"
    timeout = 120  # seconds of silence before a connection is dropped
    server_version = "gth-receive"
    sys_version = ""

    def setup(self) -> None:
        # The TLS handshake runs here, in the request's thread, so a slow client never holds
        # up accept().
        self.request.settimeout(self.timeout)
        self.request = self.server.context.wrap_socket(self.request, server_side=True)
        super().setup()

    def finish(self) -> None:
        try:
            super().finish()
        finally:
            _linger(self.request)

    def do_GET(self) -> None:
        self._handle("GET")

    def do_PUT(self) -> None:
        self._handle("PUT")

    def do_POST(self) -> None:
        self._handle("POST")

    def _handle(self, method: str) -> None:
        body: _Body | None = None
        try:
            self._check_peer(str(self.client_address[0]))
            given = self.headers.get("Authorization", "").encode("latin-1", "replace")
            expected = f"Bearer {self.server.token}".encode()
            if not hmac.compare_digest(given, expected):
                raise Refused(401, "unauthorized", "a missing or wrong token")
            if method != "GET":
                body = _Body(self.rfile, self._content_length())
            if method == "GET" and (file := self._file()) is not None:
                self._send_file(*file)
                return
            status, answer = 200, self._route(method, body)
        except Refused as refused:
            status, answer = refused.status, refused.body()
        except ConnectionError:
            self.close_connection = True
            return
        except Exception:
            traceback.print_exc()
            status, answer = 500, {"error": "internal error", "code": "internal"}
        if method != "GET" and status != 403:
            body = self._drain(body)
        if method != "GET" and (status == 403 or body is None or body.left):
            self.close_connection = True
        self._respond(status, answer)

    def _check_peer(self, address: str) -> None:
        """Refuses a peer that is neither on the LAN nor, unless ``--lan-only``, in a tailnet."""
        lan_only = self.server.lan_only
        if is_lan_peer(address) or (not lan_only and is_tailnet_peer(address)):
            return
        who = "on the LAN" if lan_only else f"on the LAN or in a tailnet ({TAILNET})"
        raise Refused(403, "forbidden-peer", f"only peers {who} may connect")

    def _file(self) -> tuple[BinaryIO, int] | None:
        """The open file and its size that a GET of an offered file's bytes answers, None for
        any other request."""
        if found := _APP_FILE.fullmatch(self.path):
            return self.server.offers.app_file(found.group(1))
        if found := _GAME_FILE.fullmatch(self.path):
            return self.server.offers.game_file(found.group(1))
        return None

    def _send_file(self, file: BinaryIO, size: int) -> None:
        """Answers with ``file``'s bytes: from N on for ``Range: bytes=N-`` (206), which is how
        the phone goes on after a lost connection, whole for any other range. The request
        names the content's hash, so the rest is always the same file's. A failure
        after the first byte can only close the connection: the phone sees it is short."""
        with file:
            asked = _RANGE.fullmatch(self.headers.get("Range", ""))
            start = int(asked.group(1)) if asked else 0
            if start >= size and asked:
                raise Refused(416, "bad-range", f"the file has {size} bytes")
            self.send_response(206 if asked else 200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(size - start))
            if asked:
                self.send_header("Content-Range", f"bytes {start}-{size - 1}/{size}")
            self.end_headers()
            try:
                file.seek(start)
                left = size - start
                while left:
                    data = file.read(min(left, 1 << 18))
                    if not data:
                        raise ConnectionError("the file ended early")
                    self.wfile.write(data)
                    left -= len(data)
            except OSError:
                self.close_connection = True

    def _drain(self, body: _Body | None) -> _Body | None:
        """Reads and discards what is left of a body within its request's cap, so a client
        that sends the whole body before reading gets the answer rather than a reset (a
        refusal, or a PUT of content already there). A body with no usable length, or over
        the cap, is never read: the connection closes after the answer instead. Returns the
        body, None if it has no usable length."""
        if body is None:
            try:
                body = _Body(self.rfile, self._content_length())
            except Refused:
                return None
        if body.left > self._cap():
            return body
        try:
            while body.left and body.read(1 << 20):
                pass
        except OSError:
            pass  # body.left stays nonzero: the connection closes.
        return body

    def _cap(self) -> int:
        """The most bytes of this request's body drained before a refusal: the file's cap
        for a PUT of one of the five files, the commit's cap for anything else."""
        if self.command == "PUT" and (found := _PUT.fullmatch(self.path)):
            return MAX_FILE_BYTES.get(found.group(2), MAX_COMMIT_BYTES)
        return MAX_COMMIT_BYTES

    def _content_length(self) -> int:
        """The body's length, before a byte of it is read: 411 without one (chunked
        bodies included)."""
        length = self.headers.get("Content-Length")
        if self.headers.get("Transfer-Encoding") is not None or length is None:
            raise Refused(411, "length-required", "a body needs a Content-Length")
        if not length.isascii() or not length.isdigit():
            raise Refused(411, "length-required", "Content-Length isn't a number")
        return int(length)

    def _route(self, method: str, body: _Body | None) -> dict[str, Any]:
        path = self.path
        if method == "GET" and (found := _GET.fullmatch(path)):
            return self.server.receiver.status(found.group(1)).to_json()
        if method == "GET" and path == "/v1/app":
            return self.server.offers.app()
        if method == "GET" and path == "/v1/games":
            return self.server.offers.game_list()
        if method == "PUT" and body is not None and (found := _PUT.fullmatch(path)):
            key, name = found.groups()
            sha256 = self.headers.get("X-Sha256", "")
            self.server.receiver.put_file(key, name, sha256, body.left, body)
            return {"stored": True}
        if method == "POST" and body is not None and (found := _POST.fullmatch(path)):
            check_key(found.group(1))
            if body.left > MAX_COMMIT_BYTES:
                raise Refused(413, "too-large", f"a commit is at most {MAX_COMMIT_BYTES} bytes")
            data = body.read(body.left)
            while body.left and (more := body.read(body.left)):
                data += more
            if body.left:
                raise ConnectionError("the commit's body ended early")
            manifest = Manifest.parse(data)
            return self.server.receiver.commit(found.group(1), manifest).to_json()
        raise Refused(404, "not-found", f"no such request: {method} {path}")

    def _respond(self, status: int, body: dict[str, Any]) -> None:
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        if self.close_connection:
            self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(data)

    def log_request(self, code: int | str = "-", size: int | str = "-") -> None:
        # A game file's hash says which game it is: the log keeps only that one was asked for.
        line = _GAME_FILE_IN_LOG.sub("/v1/games/files/...", self.requestline)
        self.log_message('"%s" %s %s', line, str(int(code) if code != "-" else code), str(size))

    def log_message(self, format: str, *args: Any) -> None:
        # The request line and status only: never a header (the token is one).
        sys.stderr.write(f"gth receive: {self.client_address[0]} {format % args}\n")


class _Stopped(Exception):
    """Ends the serving loop."""


class ReceiverServer(ThreadingHTTPServer):
    """The HTTPS server in front of a :class:`Receiver`, and its verify worker: one thread
    that replays one recording at a time (the receiver's lock serialises it with the
    requests). Bound to ``bind``, which may not be an unspecified address (``0.0.0.0``).
    Peers on the LAN may connect and, unless ``lan_only``, those of a tailnet."""

    daemon_threads = True

    stop: Stop | None = None
    """Once it is asked, the serving loop ends."""

    def __init__(
        self,
        receiver: Receiver,
        made: Credentials,
        bind: str,
        port: int,
        offers: Offers | None = None,
        lan_only: bool = False,
    ) -> None:
        try:
            address = ipaddress.ip_address(bind)
        except ValueError:
            raise ConfigError(f"--bind {bind!r} isn't an IP address") from None
        if address.is_unspecified:
            raise ConfigError(f"refusing to bind {bind}: give the LAN interface's address")
        self.address_family = socket.AF_INET6 if address.version == 6 else socket.AF_INET
        self.receiver = receiver
        self.offers = offers or Offers()
        self.lan_only = lan_only
        self.token = made.token
        self.context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.context.minimum_version = ssl.TLSVersion.TLSv1_2
        self.context.load_cert_chain(made.cert_path, made.key_path)
        super().__init__((bind, port), _Handler)
        self._worker = threading.Thread(target=self._verify_all, name="gth-verify", daemon=True)

    def service_actions(self) -> None:
        """Called by the serving loop at least every half second."""
        if self.stop is not None and self.stop.asked:
            raise _Stopped

    def start_worker(self) -> None:
        """Queues what :meth:`Receiver.requeue` finds, then starts the verify worker."""
        for key in self.receiver.requeue():
            self.receiver.pending.put(key)
        self._worker.start()

    def stop_worker(self) -> None:
        """Stops the worker after the verify it is running, if any."""
        if self._worker.is_alive():
            self.receiver.pending.put("")
            self._worker.join()

    def handle_error(self, request: Any, client_address: Any) -> None:
        """One line, not a traceback, for a connection that failed before a request (a TLS
        handshake with a port scanner, or a phone pinning another certificate)."""
        error = sys.exc_info()[1]
        if isinstance(error, (ssl.SSLError, OSError)):
            print(f"gth receive: {client_address[0]}: {error}", file=sys.stderr)
        else:
            super().handle_error(request, client_address)

    def _verify_all(self) -> None:
        while True:
            try:
                key = self.receiver.pending.get(timeout=RECHECK_SECONDS)
            except queue.Empty:
                key = None
            if key == "":
                return
            try:
                if key is None:
                    for again in self.receiver.recheck():
                        self.receiver.pending.put(again)
                else:
                    report = self.receiver.verify(key)
                    print(f"gth receive: {key[:12]}: {report.status.value}", file=sys.stderr)
            except Exception:  # The only worker: nothing may end it.
                traceback.print_exc()


def _advertise(port: int) -> subprocess.Popen[bytes] | None:
    """Advertises the receiver over mDNS with macOS's ``dns-sd -R`` (a child process, stopped
    on exit). Other OSes: none; the phone falls back to the paired host."""
    if sys.platform != "darwin":
        print("gth receive: no mDNS advert on this OS: the phone uses the paired host")
        return None
    name = f"gth receive on {socket.gethostname().removesuffix('.local')}"
    command = ["dns-sd", "-R", name, SERVICE_TYPE, "local", str(port), f"v={PROTOCOL_VERSION}"]
    try:
        return subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError as error:
        print(f"gth receive: no mDNS advert ({error}): the phone uses the paired host")
        return None


RECHECK_SECONDS = 300.0
"""How often the worker, when idle, looks whether a recording that couldn't be checked can be
now."""


class Stop:
    """SIGTERM (launchd, a container) or Ctrl-C, once :meth:`install` has been called. The
    handler only sets :attr:`asked`, which the serving loop reads (:meth:`ReceiverServer
    .service_actions`): an exception raised from it would land wherever the main thread
    happens to be, inside a lock's bookkeeping or between starting a child and the code that
    stops it."""

    def __init__(self) -> None:
        self.asked = False

    @classmethod
    def install(cls) -> Stop:
        """From the main thread, before anything that has to be stopped."""
        stop = cls()
        for number in (signal.SIGTERM, signal.SIGINT):
            signal.signal(number, stop._ask)
        return stop

    def _ask(self, number: int, frame: object) -> None:
        self.asked = True


def serve(
    receiver: Receiver,
    credentials_dir: Path,
    bind: str | None,
    port: int,
    stop: Stop,
    offers: Offers | None = None,
    lan_only: bool = False,
) -> int:
    """``gth receive serve``: the HTTPS server and its verify worker, until ``stop`` is asked,
    also before it serves."""
    made = credentials(credentials_dir, create=False)
    bind = bind or lan_address()
    server = ReceiverServer(receiver, made, bind, port, offers, lan_only)
    server.stop = stop
    advert = None
    try:
        if not ipaddress.ip_address(server.server_address[0]).is_loopback:
            advert = _advertise(server.server_address[1])
        print(
            f"gth receive: https://{bind}:{server.server_address[1]}/v1, inbox {receiver.inbox},"
            f" certificate SHA-256 {made.cert_sha256}"
        )
        tailnet = "" if lan_only else f" and from a tailnet ({TAILNET}; --lan-only refuses it)"
        print(f"gth receive: accepts connections from the LAN{tailnet}")
        server.start_worker()
        server.offers.start()
        server.serve_forever()
    except _Stopped:
        pass
    finally:
        server.server_close()
        if advert is not None:
            advert.terminate()
            advert.wait()
    return 0
