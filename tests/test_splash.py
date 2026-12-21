"""The startup splash serves each connection by itself.

While the heavy stack imports, a stdlib pre-server answers on the hub's
sockets (server._serve_splash_until): the splash page, or a 503 for /api/*,
with the launch proof to a --detach launch's challenge.  Each connection it
accepts is served on a thread of its own, up to _SPLASH_CONNECTIONS at once,
the rest waiting in the backlog.  One held up between connecting and sending
-- a browser, a launch, on a machine busy with other work -- is answered
once its request has come, within _SPLASH_WAIT; one that sends nothing holds
up no other, and is closed unanswered once its wait is over; what a client
sends after its request's head is read until it closes, so that no reset
throws its answer away.  A connection the splash accepted is still its own
to answer once it has handed the sockets to uvicorn, and what it asks then
is sent back to ask again, which uvicorn answers.

Real sockets on this machine's loopback, but for the tests whose reads must
come as they say -- a request that came as the wait ended, a head in pieces
or never ended -- whose connection (_Conn) is made up, and the clock of
those that wait.
"""

from __future__ import annotations

import os
import select
import socket
import sys
import threading
import time

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import server                                        # noqa: E402
from hubkit import a_hub_clock                       # noqa: E402
from tests.test_detach_identity import KEY, NONCE, _splash, child  # noqa: E402,F401

#: What a --detach launch asks the splash (_detached_child_serving).
ASK = b"GET /api/whoami HTTP/1.1\r\nHost: 127.0.0.1\r\n"
CHALLENGE = server.LOCAL_CHALLENGE_HEADER.encode() + b": " + NONCE.encode() + b"\r\n"
WHOAMI = ASK + CHALLENGE + b"\r\n"
PAGE = b"GET /?rid=default HTTP/1.1\r\nHost: localhost\r\n\r\n"
#: A browser's cookies for localhost, every program's there: some 20 KiB of
#: a request's head.
COOKIES = b"Cookie: " + b"; ".join(b"c%d=%s" % (i, b"v" * 100) for i in range(200)) + b"\r\n"
#: Where the made-up connections (_Conn) come from.
LOCAL = ("127.0.0.1", 50000)


def _connect(port: int) -> socket.socket:
    return socket.create_connection(("127.0.0.1", port), timeout=30)


def _all_of(conn: socket.socket) -> bytes:
    """Every byte *conn* receives until the other end closes it."""
    got = b""
    while chunk := conn.recv(65536):
        got += chunk
    return got


def _answer(got: bytes) -> tuple[int, dict[str, str], bytes]:
    """(status, headers by lowercase name, body) of the answer *got*."""
    assert got, "closed unanswered"
    head, _, body = got.partition(b"\r\n\r\n")
    status, *lines = head.decode("latin-1").split("\r\n")
    headers = {name.strip().lower(): value.strip()
               for name, _, value in (line.partition(":") for line in lines)}
    return int(status.split(" ")[1]), headers, body


def _is_the_page(got: bytes) -> None:
    status, _, body = _answer(got)
    assert status == 200 and b"starting orchestrator2" in body, got[:200]


def _is_the_proof(got: bytes, port: int) -> None:
    status, headers, body = _answer(got)
    assert (status, body) == (503, b'{"ready": false}'), got[:200]
    assert headers.get(server.LAUNCH_PROOF_HEADER.lower()) == server._launch_proof(
        KEY, NONCE, "127.0.0.1", port), headers


@pytest.mark.parametrize("asks", ["the page", "the proof"])
def test_a_client_that_sends_its_request_seconds_after_connecting_is_answered(child, asks):
    """Held up between connecting and sending -- a browser, or a --detach
    launch asking for its proof, on a machine busy with other work -- its
    request is read and answered: closed before it came, the connection
    would reset the request on its way, and the reset throw the answer
    away."""
    port, stop = _splash()
    try:
        with _connect(port) as conn:
            time.sleep(1.5)
            conn.sendall(PAGE if asks == "the page" else WHOAMI)
            got = _all_of(conn)
    finally:
        stop()
    if asks == "the page":
        _is_the_page(got)
    else:
        _is_the_proof(got, port)


def test_a_client_that_sends_nothing_holds_up_no_other(monkeypatch):
    """A connection that sends nothing -- a browser's speculative preconnect
    -- is waited on by itself: the clients after it are answered meanwhile."""
    monkeypatch.setattr(server, "_SPLASH_WAIT", 300.0)     # longer than the test waits
    port, stop = _splash()
    try:
        with _connect(port), _connect(port) as asking:
            asking.sendall(PAGE)
            _is_the_page(_all_of(asking))
    finally:
        stop()


def test_a_client_that_never_sends_is_closed_unanswered(monkeypatch):
    """Once its wait is over: closed, cleanly, rather than answered as if it
    had asked for / -- or held, and its thread with it, for as long as it
    stays connected."""
    monkeypatch.setattr(server, "_SPLASH_WAIT", 0.5)
    port, stop = _splash()
    try:
        with _connect(port) as conn:
            assert conn.recv(65536) == b""
    finally:
        stop()


class _Conn:
    """A connection to the splash on 127.0.0.1:8299, made up: each read gives
    the next of *reads* -- bytes, or what calling it returns or raises --
    and b"" once they are all given, the client gone.  A send with no wait
    at all (timeout 0.0) fails, as a real one does when the send buffer has
    no room for it.  *timeouts*: the timeout set as each read began; *sent*:
    all the splash sent."""

    def __init__(self, *reads) -> None:
        self.reads, self.timeouts, self.sent = list(reads), [], b""
        self.timeout: float | None = None

    def settimeout(self, timeout):
        self.timeout = timeout

    def recv(self, size):
        self.timeouts.append(self.timeout)
        read = self.reads.pop(0) if self.reads else b""
        return read() if callable(read) else read

    def sendall(self, data):
        if self.timeout == 0.0:
            raise BlockingIOError("made up: no room in the send buffer")
        self.sent += data

    def shutdown(self, how):
        pass

    def getsockname(self):
        return ("127.0.0.1", 8299)


def _waited_out(clock):
    """A read of a _Conn that waits its whole timeout out, and more, on the
    made-up *clock*, and finds nothing."""
    def read():
        clock[0] += server._SPLASH_WAIT + 5.0
        raise TimeoutError("timed out")
    return read


def _nothing_there():
    raise BlockingIOError("made up: nothing to read")


def test_a_request_there_as_the_wait_ends_is_answered(monkeypatch):
    """The wait for a request is over only once a read begun after it has
    found none (server._tries): a request that came as the first read waited
    the wait out, empty-handed, and the splash's thread was held up past it,
    is answered by the read after, not closed unread -- and answered under a
    wait of its own, not that last read's, which waits for nothing."""
    clock = a_hub_clock(monkeypatch, at=0.0)
    conn = _Conn(_waited_out(clock), PAGE)
    server._answer_as_splash(conn, LOCAL, threading.Event())
    assert conn.timeouts[:2] == [server._SPLASH_WAIT, 0.0], conn.timeouts
    _is_the_page(conn.sent)


def test_half_a_head_is_closed_unanswered_once_its_wait_is_over(monkeypatch):
    """A head begun and never ended is not answered as if it had asked for
    what it began to: its connection is let go unanswered, its wait over."""
    clock = a_hub_clock(monkeypatch, at=0.0)
    conn = _Conn(PAGE[:-2], _waited_out(clock), _nothing_there)
    server._answer_as_splash(conn, LOCAL, threading.Event())
    assert (conn.sent, conn.timeouts) == (
        b"", [server._SPLASH_WAIT, server._SPLASH_WAIT, 0.0]), conn.timeouts


def test_a_head_that_comes_in_pieces_is_read_whole(child):
    """The whole head is read before it is answered, however it comes: a
    launch's challenge after a browser's cookies for localhost, in a read of
    its own, is answered with its proof."""
    conn = _Conn(ASK + COOKIES, CHALLENGE + b"\r\n")
    server._answer_as_splash(conn, LOCAL, threading.Event())
    _is_the_proof(conn.sent, 8299)


def test_a_long_head_is_answered_not_reset():
    """A head longer than a read -- a browser's cookies for localhost -- is
    read whole before it is answered: closed with the rest of it unread, the
    connection would be reset, and the answer thrown away with it."""
    port, stop = _splash()
    try:
        with _connect(port) as conn:
            conn.sendall(PAGE[:-2] + COOKIES + b"\r\n")
            _is_the_page(_all_of(conn))
    finally:
        stop()


def test_a_head_longer_than_any_client_sends_is_answered_from_what_was_read(monkeypatch):
    """Past _SPLASH_HEAD_MAX bytes the splash waits for no more of it, and
    answers as its first line asks: what it holds of a connection's request
    is bounded."""
    monkeypatch.setattr(server, "_SPLASH_WAIT", 300.0)     # longer than the test waits
    port, stop = _splash()
    try:
        with _connect(port) as conn:
            conn.sendall(PAGE[:-2] + b"X-Pad: " + b"p" * server._SPLASH_HEAD_MAX)  # never ends
            _is_the_page(_all_of(conn))
    finally:
        stop()


def test_a_body_sent_after_the_head_does_not_reset_the_answer():
    """What follows the head is read until the client closes, the answer
    sent: closed with it unread, the connection would be reset, and the
    reset throw away the answer the client had not read yet -- a stale tab's
    POST, say, answered "not ready" while the hub starts."""
    port, stop = _splash()
    body = b"x" * (256 * 1024)
    try:
        with _connect(port) as conn:
            conn.sendall(b"POST /api/session/launch HTTP/1.1\r\nHost: 127.0.0.1\r\n"
                         b"Content-Length: %d\r\n\r\n" % len(body) + body)
            got = _all_of(conn)
    finally:
        stop()
    assert _answer(got)[0] == 503, got[:200]


def test_connections_past_the_splashs_slots_wait_in_the_backlog(monkeypatch):
    """The splash serves _SPLASH_CONNECTIONS connections at once: with that
    many served, the next waits in the backlog -- neither refused nor reset
    -- and is served once one of them ends."""
    monkeypatch.setattr(server, "_SPLASH_CONNECTIONS", 2)
    monkeypatch.setattr(server, "_SPLASH_WAIT", 300.0)
    port, stop = _splash()
    try:
        with _connect(port) as first, _connect(port), _connect(port) as third:
            third.sendall(PAGE)
            assert not select.select([third], [], [], 1.0)[0], "served past its slots"
            first.close()
            _is_the_page(_all_of(third))
    finally:
        stop()


def test_the_splash_stops_accepting_with_every_slot_taken(monkeypatch):
    """Every connection it serves waiting for a request, the splash still
    stops within a poll when the hand-over asks: its join gives it seconds
    (_serve_with_uvicorn), and a splash accepting past them would take
    uvicorn's connections from it."""
    monkeypatch.setattr(server, "_SPLASH_CONNECTIONS", 1)
    monkeypatch.setattr(server, "_SPLASH_WAIT", 300.0)     # longer than the test waits
    serving, answer = threading.Event(), server._answer_as_splash
    monkeypatch.setattr(server, "_answer_as_splash",
                        lambda *args: serving.set() or answer(*args))
    port, stop = _splash()
    try:
        with _connect(port):
            assert serving.wait(30), "the connection was never served"
            stop()                          # fails if the splash goes on
    finally:
        stop()


def test_a_connection_with_no_thread_to_be_had_is_served_all_the_same(monkeypatch):
    """Where no thread can be started for a connection -- none left, or the
    interpreter exiting -- it is served on the splash's own, and the splash
    goes on accepting: not dropped unanswered, its client reset, and every
    connection after it left in the backlog."""
    port, stop = _splash()
    start = threading.Thread.start

    def no_thread(thread):
        if thread.name == "splash-connection":
            raise RuntimeError("made up: can't start new thread")
        start(thread)

    monkeypatch.setattr(threading.Thread, "start", no_thread)
    try:
        for _ in range(2):
            with _connect(port) as conn:
                conn.sendall(PAGE)
                _is_the_page(_all_of(conn))
    finally:
        stop()


@pytest.mark.parametrize("asked, again", [
    (PAGE, "/?rid=default"),
    (WHOAMI, "/api/whoami"),
    (b"GET //elsewhere.example/x HTTP/1.1\r\nHost: localhost\r\n\r\n",
     "/elsewhere.example/x"),
], ids=["the page", "an API call", "a path that names a host"])
def test_a_request_after_the_hand_over_is_sent_back_to_ask_uvicorn(asked, again):
    """The splash stops accepting to hand its sockets to uvicorn (what comes
    then waits in the backlog for it), but a connection it accepted before,
    slow to send -- a browser's spare one, opened ahead, or a launch's -- is
    still its own: what it asks is answered with a 307 to the same path, on
    this host whatever that path says, which the client asks again on a
    connection of its own, and uvicorn answers.  Not the splash's page or
    its 503 in the real app's place, nor closed under the request on its
    way, which would reset it."""
    port, stop = _splash()
    try:
        with _connect(port) as slow:
            with _connect(port) as after:   # answered after it, so it was accepted
                after.sendall(PAGE)
                _is_the_page(_all_of(after))
            stop()                          # and again below: stopping twice is nothing
            slow.sendall(asked)
            got = _all_of(slow)
    finally:
        stop()
    status, headers, body = _answer(got)
    assert (status, headers.get("location"), body) == (307, again, b""), got[:200]
