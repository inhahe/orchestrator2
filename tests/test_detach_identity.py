"""A --detach launch opens the browser only at its own server.

It checks the port is free, lets it go, and starts the headless child, which
binds it again; what holds the port by the time the child serves may be
another program, or another hub of the user's that a second launch started
at once.  So the launch hands the child a key of its own, in its
environment, and opens the browser only when what answers proves it holds
that key, for the address the launch asked: the child's startup splash, and
the hub after it, answering a refusal (--lan-trust off) too.

Everything here is made up.
"""

from __future__ import annotations

import os
import socket
import sys
import threading
import urllib.error
import urllib.request

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import server                                        # noqa: E402
from server import _ExternalAuthMiddleware           # noqa: E402
from tests.test_external_auth import _inner_app      # noqa: E402

#: The function itself, which the suite's guard (conftest._no_real_hub)
#: stands in for in every test.
_REAL_LOCAL_URLOPEN = server._local_urlopen
KEY = b"\x09" * 32
NONCE = "0123456789abcdef0123456789abcdef"


@pytest.fixture
def child(monkeypatch):
    """This process as a --detach launch's child, holding KEY."""
    monkeypatch.setattr(server, "_launch_key", KEY)
    monkeypatch.setattr(server, "_local_urlopen", _REAL_LOCAL_URLOPEN)


def _splash(more=()):
    """Serve the startup splash on a fresh loopback port (and *more*):
    (port, stop)."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    stop, ready = threading.Event(), threading.Event()
    thread = threading.Thread(target=server._serve_splash_until,
                              args=(sock, stop, ready, tuple(more)), daemon=True)
    thread.start()
    assert ready.wait(5)

    def stopped():
        stop.set()
        thread.join(5)
        sock.close()
        for s in more:
            s.close()

    return sock.getsockname()[1], stopped


@pytest.fixture
def splash(child):
    port, stop = _splash()
    yield port
    stop()


def _get(port, path, headers=None, host="127.0.0.1"):
    """(status, headers, body) of a GET of *path* on this machine's *port*."""
    req = urllib.request.Request(f"http://{host}:{port}{path}", headers=headers or {})
    try:
        with _REAL_LOCAL_URLOPEN(req, timeout=5) as resp:
            return resp.status, resp.headers, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.headers, exc.read()


def test_the_splash_proves_it_is_the_launchs_child(splash):
    status, headers, body = _get(splash, "/api/whoami",
                                 {server.LOCAL_CHALLENGE_HEADER: NONCE})
    assert (status, body) == (503, b'{"ready": false}')
    assert headers.get(server.LAUNCH_PROOF_HEADER) == server._launch_proof(
        KEY, NONCE, "127.0.0.1", splash)
    # For that address: what holds the port the launch asked cannot pass on
    # the child's answer from elsewhere.
    proofs = {server._launch_proof(KEY, NONCE, host, port)
              for host, port in (("127.0.0.1", 8420), ("127.0.0.1", 8421),
                                 ("192.168.1.10", 8420))}
    assert len(proofs) == 3


def test_the_splash_is_what_it_was_otherwise(splash):
    for headers in ({}, {server.LOCAL_CHALLENGE_HEADER: "not of a launch's form"}):
        status, got, body = _get(splash, "/api/whoami", headers)
        assert (status, body) == (503, b'{"ready": false}')
        assert got.get(server.LAUNCH_PROOF_HEADER) is None, headers
    status, _, body = _get(splash, "/?rid=default")
    assert status == 200 and b"<" in body


def test_the_splash_proves_nothing_to_another_machine(child):
    """Its launch is on this machine; to any other the proof would only say
    the key is held."""
    class Conn:
        def getsockname(self):
            return ("192.168.1.10", 8420)

    lines = [b"Host: x", b"X-Orch2-Local-Challenge: " + NONCE.encode()]
    assert server._splash_proof(lines, Conn(), ("203.0.113.9", 5)) == b""
    assert server._splash_proof(lines, Conn(), ("127.0.0.1", 5)) == (
        b"x-orch2-launch-proof: "
        + server._launch_proof(KEY, NONCE, "192.168.1.10", 8420).encode() + b"\r\n")


def test_a_splash_of_no_launchs_proves_nothing(monkeypatch):
    """A hub started by hand, or a restart's."""
    monkeypatch.setattr(server, "_launch_key", None)
    port, stop = _splash()
    try:
        _, headers, _ = _get(port, "/api/whoami", {server.LOCAL_CHALLENGE_HEADER: NONCE})
        assert headers.get(server.LAUNCH_PROOF_HEADER) is None
    finally:
        stop()


def test_the_launch_takes_its_child_for_serving(splash):
    assert server._detached_child_serving(splash, KEY)


def test_nor_another_launchs_child(splash):
    """Two launches let the same free port go at once: one child takes it,
    and the other's child joins that hub instead.  The first child is the
    user's too, but not the second launch's."""
    assert not server._detached_child_serving(splash, b"\x0a" * 32)


def test_a_child_that_joined_the_hub_instead_is_no_failure(monkeypatch, capsys):
    """The second launch's child found the first's hub on the port and
    opened its session there: its launch says so, and opens that session."""
    opened = []
    monkeypatch.setattr(server.webbrowser, "open", opened.append)
    said = ("orchestrator2 x\nJoined running orchestrator2 hub on port 8420: session s4 "
            "at http://localhost:8420/?rid=s4\n(Not opened in a tab; --open does that.)")
    server._detached_child_joined(said, 4242, open_browser=True)
    assert "session s4 at http://localhost:8420/?rid=s4" in capsys.readouterr().out
    assert len(opened) == 1 and opened[0].startswith("http://localhost:8420/?rid=s4&t=")
    server._detached_child_joined(said, 4242, open_browser=False)
    assert len(opened) == 1


def test_the_browser_goes_to_127_when_another_program_holds_ipv6s_loopback(
        child, monkeypatch):
    """A browser opening localhost tries [::1] first: if what answers there
    is not the child, the launch opens 127.0.0.1, where the child proved
    itself."""
    answers = {}
    monkeypatch.setattr(server, "_launch_answers",
                        lambda port, key, host="127.0.0.1": answers[host])
    for v6, where in ((True, "localhost"), (None, "localhost"), (False, "127.0.0.1")):
        answers["::1"] = v6
        assert server._browser_address(8420, KEY) == where, v6


def test_what_answers_on_ipv6s_loopback(child):
    """Nothing there: None.  The child there: True.  Something else: False."""
    six = socket.socket(socket.AF_INET6, socket.SOCK_STREAM) if socket.has_ipv6 else None
    try:
        six.bind(("::1", 0))
    except (OSError, AttributeError):
        if six:
            six.close()
        pytest.skip("no IPv6 loopback here")
    port = six.getsockname()[1]
    six.close()
    assert server._launch_answers(port, KEY, host="::1") is None
    six = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
    six.bind(("::1", port))
    four, stop = _splash(more=(six,))
    try:
        assert server._launch_answers(port, KEY, host="::1") is True
        assert server._launch_answers(port, b"\x0b" * 32, host="::1") is False
    finally:
        stop()


def test_nor_a_program_that_took_the_port(monkeypatch):
    """It accepts the connection, and answers like a hub."""
    import http.server

    class Squatter(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"app": "orchestrator2", "pid": 1}')

        def log_message(self, *a):
            pass

    squatter = http.server.HTTPServer(("127.0.0.1", 0), Squatter)
    threading.Thread(target=squatter.serve_forever, daemon=True).start()
    monkeypatch.setattr(server, "_local_urlopen", _REAL_LOCAL_URLOPEN)
    try:
        assert not server._detached_child_serving(squatter.server_address[1], KEY)
    finally:
        squatter.shutdown()
        squatter.server_close()


def test_nor_a_port_nothing_listens_on(monkeypatch):
    monkeypatch.setattr(server, "_local_urlopen", _REAL_LOCAL_URLOPEN)
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    assert not server._detached_child_serving(port, KEY)
    # Nobody there, not something silent: Windows refuses only after ~2 s.
    assert server._launch_answers(port, KEY) is None


def test_nor_a_program_that_accepts_and_says_nothing(monkeypatch):
    monkeypatch.setattr(server, "_local_urlopen", _REAL_LOCAL_URLOPEN)
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    sock.listen(4)
    try:
        assert server._launch_answers(sock.getsockname()[1], KEY) is False
    finally:
        sock.close()


def _challenged(mw, client="127.0.0.1"):
    """The headers the middleware *mw* answers a launch's challenge from
    *client* with."""
    import asyncio
    scope = {"type": "http", "path": "/api/whoami", "client": (client, 5),
             "server": ("127.0.0.1", 8420), "query_string": b"", "scheme": "http",
             "method": "GET", "headers": [(b"x-orch2-local-challenge", NONCE.encode())]}
    sent = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        sent.append(message)

    asyncio.run(mw(scope, receive, send))
    return sent[0]["status"], dict(sent[0]["headers"])


@pytest.mark.parametrize("trust,status", [("on", 200), ("off", 401)])
def test_the_hub_the_splash_hands_over_to_proves_it_too(child, trust, status):
    """Once its splash has handed over: on whatever it answers, a refusal of
    a hub that trusts no address among them, which carries no JSON."""
    mw = _ExternalAuthMiddleware(_inner_app, password=None, lan_trust=trust,
                                 local_token=b"\x05" * 32)
    got, headers = _challenged(mw)
    assert got == status
    assert headers[b"x-orch2-launch-proof"] == server._launch_proof(
        KEY, NONCE, "127.0.0.1", 8420).encode()
    # Not to a challenge from elsewhere.
    assert b"x-orch2-launch-proof" not in _challenged(mw, client="203.0.113.9")[1]


def test_the_child_takes_the_key_out_of_its_environment(monkeypatch):
    """Nothing the child starts -- a CLI, a hook, a command an agent runs --
    inherits it."""
    monkeypatch.setenv(server.LAUNCH_KEY_ENV, KEY.hex())
    monkeypatch.setattr(server, "_launch_key", None)
    monkeypatch.setattr(server, "_parse_args_or_report",
                        lambda: (_ for _ in ()).throw(SystemExit(0)))
    with pytest.raises(SystemExit):
        server.main()
    assert server._launch_key == KEY
    assert server.LAUNCH_KEY_ENV not in os.environ


def test_the_splash_serves_ipv6s_loopback_too(child):
    """The hub's [::1] socket (_bind_loopback_v6) is served from the start,
    as a browser opening localhost tries it first."""
    six = socket.socket(socket.AF_INET6, socket.SOCK_STREAM) if socket.has_ipv6 else None
    try:
        six.bind(("::1", 0))
    except (OSError, AttributeError):
        if six:
            six.close()
        pytest.skip("no IPv6 loopback here")
    port, stop = _splash(more=(six,))
    try:
        status, _, body = _get(six.getsockname()[1], "/", host="[::1]")
        assert status == 200 and b"<" in body
        assert _get(port, "/")[0] == 200
    finally:
        stop()
