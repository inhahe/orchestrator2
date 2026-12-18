"""A --detach launch opens the browser only at its own server.

It checks the port is free, lets it go, and starts the headless child, which
binds it again; another program that takes the port in between used to be
taken for the child as soon as it accepted a connection, and the browser
was opened at it.  Now the launch waits until what answers proves it holds
the user's local token (as a hub does, and the child's startup splash too),
and opens the browser only then.

Everything here is made up.
"""

from __future__ import annotations

import json
import os
import socket
import sys
import threading
import urllib.error
import urllib.request

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import hubkit                                        # noqa: E402
import server                                        # noqa: E402
import session                                       # noqa: E402

#: The function itself, which the suite's guard (conftest._no_real_hub)
#: stands in for in every test.
_REAL_LOCAL_URLOPEN = server._local_urlopen
TOKEN = b"\x09" * 32
NONCE = "0123456789abcdef0123456789abcdef"


@pytest.fixture
def splash():
    """A startup splash on a port of its own, its token TOKEN, as the child
    of a --detach launch serves one: the port, until the test ends."""
    server._write_secret(session.local_token_path(), TOKEN, replace=True)
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    stop, ready = threading.Event(), threading.Event()
    thread = threading.Thread(target=server._serve_splash_until,
                              args=(sock, stop, ready), daemon=True)
    thread.start()
    assert ready.wait(5)
    yield sock.getsockname()[1]
    stop.set()
    thread.join(5)
    sock.close()


def _get(port, path, headers=None):
    """(status, headers, body) of a GET of *path* on this machine's *port*."""
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", headers=headers or {})
    try:
        with _REAL_LOCAL_URLOPEN(req, timeout=5) as resp:
            return resp.status, resp.headers, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.headers, exc.read()


def test_the_splash_proves_it_holds_the_token(splash):
    status, headers, _ = _get(splash, "/api/whoami",
                              {server.LOCAL_CHALLENGE_HEADER: NONCE})
    assert status == 503
    assert headers.get(server.LOCAL_PROOF_HEADER) == server._local_proof(
        TOKEN, NONCE, "127.0.0.1", splash)


def test_the_splash_is_what_it_was_otherwise(splash):
    for headers in ({}, {server.LOCAL_CHALLENGE_HEADER: "not of a launch's form"}):
        status, got, body = _get(splash, "/api/whoami", headers)
        assert status == 503 and json.loads(body) == {"ready": False, "pid": os.getpid()}
        assert got.get(server.LOCAL_PROOF_HEADER) is None, headers
    status, _, body = _get(splash, "/?rid=default")
    assert status == 200 and b"<" in body


def test_the_launch_takes_its_child_for_serving(splash, monkeypatch):
    monkeypatch.setattr(server, "_local_urlopen", _REAL_LOCAL_URLOPEN)
    assert server._detached_child_serving(splash, os.getpid())


def test_nor_another_launchs_child(splash, monkeypatch):
    """Two launches let the same free port go at once: one child takes it,
    the other a random one.  The first child's proof is good -- it is the
    user's -- but it is not the second launch's."""
    monkeypatch.setattr(server, "_local_urlopen", _REAL_LOCAL_URLOPEN)
    assert not server._detached_child_serving(splash, os.getpid() + 1)


def test_nor_a_program_that_took_the_port(monkeypatch):
    """It accepts the connection, and answers like a hub, but holds no
    copy of the user's token."""
    import http.server

    class Squatter(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"app": "orchestrator2", "pid": 1}')

        def log_message(self, *a):
            pass

    server._write_secret(session.local_token_path(), TOKEN, replace=True)
    squatter = http.server.HTTPServer(("127.0.0.1", 0), Squatter)
    threading.Thread(target=squatter.serve_forever, daemon=True).start()
    monkeypatch.setattr(server, "_local_urlopen", _REAL_LOCAL_URLOPEN)
    try:
        assert not server._detached_child_serving(squatter.server_address[1], 1)
    finally:
        squatter.shutdown()
        squatter.server_close()


def test_nor_a_port_nothing_listens_on(monkeypatch):
    monkeypatch.setattr(server, "_local_urlopen", _REAL_LOCAL_URLOPEN)
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    assert not server._detached_child_serving(port, os.getpid())


def test_the_hub_the_splash_hands_over_to_is_serving(monkeypatch):
    """The child once its splash has handed over: the hub proves it as the
    splash did, and its /api/whoami names its pid."""
    class _Resp:
        def read(self, *_):
            return b'{"app": "orchestrator2", "pid": 4242}'

        def close(self):
            pass

    hubkit.stand_in_hub(monkeypatch, lambda req, timeout=None: _Resp())
    assert server._detached_child_serving(8420, 4242)
    assert not server._detached_child_serving(8420, 4243)
