"""A --detach launch opens the browser only at its own server, and every
launch opens it where the hub says.

It checks the port is free, lets it go, and starts the headless child, which
binds it again; what holds the port by the time the child serves may be
another program, or another hub of the user's that a second launch started
at once.  So the launch hands the child a key of its own, in its
environment, and opens the browser only when what answers proves it holds
that key, for the address the launch asked: the child's startup splash, and
the hub after it, answering a refusal (--lan-trust off) too.

A browser opening localhost tries [::1] first, where another program may
listen if it held that before the hub started: the hub then says to open it
at 127.0.0.1 -- in its /api/whoami, to a launch that joins it, and beside its
launch proof, to the --detach launch that started it -- and every launch
opens the browser where it says.

Everything here is made up.
"""

from __future__ import annotations

import asyncio
import os
import socket
import subprocess
import sys
import threading
import time
import types

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import server                                        # noqa: E402
from config import parse_args                        # noqa: E402
from server import _ExternalAuthMiddleware           # noqa: E402
from tests.test_external_auth import _inner_app      # noqa: E402

#: The function itself, which the suite's guard (conftest._no_real_hub)
#: stands in for in every test.
_REAL_LOCAL_CONNECTION = server._local_connection
KEY = b"\x09" * 32
NONCE = "0123456789abcdef0123456789abcdef"


@pytest.fixture
def child(monkeypatch):
    """This process as a --detach launch's child, holding KEY, and said to
    be opened at localhost."""
    monkeypatch.setattr(server, "_launch_key", KEY)
    monkeypatch.setattr(server, "_browser_host", "localhost")
    monkeypatch.setattr(server, "_local_connection", _REAL_LOCAL_CONNECTION)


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
    import http.client
    conn = http.client.HTTPConnection(host.strip("[]"), port, timeout=5)
    try:
        conn.request("GET", path, headers=headers or {})
        resp = conn.getresponse()
        return resp.status, resp.headers, resp.read()
    finally:
        conn.close()


def test_the_splash_proves_it_is_the_launchs_child(splash):
    status, headers, body = _get(splash, "/api/whoami",
                                 {server.LOCAL_CHALLENGE_HEADER: NONCE})
    assert (status, body) == (503, b'{"ready": false}')
    assert headers.get(server.LAUNCH_PROOF_HEADER) == server._launch_proof(
        KEY, NONCE, "127.0.0.1", splash)
    assert headers.get(server.BROWSER_HOST_HEADER) == "localhost"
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
        assert got.get(server.BROWSER_HOST_HEADER) is None, headers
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
        + server._launch_proof(KEY, NONCE, "192.168.1.10", 8420).encode() + b"\r\n"
        + b"x-orch2-browser-host: localhost\r\n")


def test_a_splash_of_no_launchs_proves_nothing(monkeypatch):
    """A hub started by hand, or a restart's."""
    monkeypatch.setattr(server, "_launch_key", None)
    port, stop = _splash()
    try:
        _, headers, _ = _get(port, "/api/whoami", {server.LOCAL_CHALLENGE_HEADER: NONCE})
        assert headers.get(server.LAUNCH_PROOF_HEADER) is None
        assert headers.get(server.BROWSER_HOST_HEADER) is None
    finally:
        stop()


def test_the_launch_takes_its_child_for_serving(splash):
    assert server._detached_child_serving(splash, KEY) == "localhost"


def test_nor_another_launchs_child(splash):
    """Two launches let the same free port go at once: one child takes it,
    and the other's child joins that hub instead.  The first child is the
    user's too, but not the second launch's."""
    assert server._detached_child_serving(splash, b"\x0a" * 32) is None


@pytest.mark.parametrize("says,where", [
    ("localhost", "localhost"),
    ("127.0.0.1", "127.0.0.1"),     # another program held [::1] as it started
])
def test_the_launch_opens_its_child_where_the_child_says(child, monkeypatch, says, where):
    """A browser opening localhost tries [::1] first, and another program
    may hold that: the child says where (_browser_host), and the launch
    opens it there."""
    monkeypatch.setattr(server, "_browser_host", says)
    port, stop = _splash()
    try:
        assert server._detached_child_serving(port, KEY) == where
    finally:
        stop()


@pytest.mark.parametrize("said,where", [
    ("localhost", "localhost"), ("127.0.0.1", "127.0.0.1"),
    (None, "127.0.0.1"),                # a hub that predates saying it
    ("", "127.0.0.1"), ("evil.example", "127.0.0.1"), ("[::1]", "127.0.0.1"),
])
def test_only_localhost_or_127_is_opened(said, where):
    """Whatever a hub says, a launch opens this machine, and localhost only
    when told it is the hub's."""
    assert server._browser_host_in(said) == where


@pytest.mark.parametrize("said,where", [
    ({"browser_host": "localhost"}, "localhost"),
    ({"browser_host": "127.0.0.1"}, "127.0.0.1"),
    ({"app": "orchestrator2"}, "127.0.0.1"),
])
def test_a_launch_that_joins_a_hub_opens_it_where_the_hub_says(monkeypatch, capsys,
                                                               said, where):
    """The most common launch of all: it joins the hub, which may have found
    [::1] another program's as it started."""
    opened = []
    monkeypatch.setattr(server.webbrowser, "open", opened.append)
    server._announce_joined(8420, "s5", True, said)
    assert f"session s5 at http://{where}:8420/?rid=s5" in capsys.readouterr().out
    assert len(opened) == 1 and opened[0].startswith(f"http://{where}:8420/?rid=s5&t=")


def test_the_hub_says_where_to_open_it_to_a_launch_that_joins_it(monkeypatch):
    monkeypatch.setattr(server, "_browser_host", "127.0.0.1")
    assert asyncio.run(server.api_whoami())["browser_host"] == "127.0.0.1"


class _Boom(Exception):
    """main() got as far as building the app."""


@pytest.mark.parametrize("holds,where", [(True, "localhost"), (False, "127.0.0.1")])
def test_the_hub_opens_itself_where_it_says(monkeypatch, holds, where):
    """localhost only when the hub holds [::1] itself: without it --
    another program's as the hub started, or no IPv6 the hub could bind,
    which another program may yet -- it is opened at 127.0.0.1, and says so
    to every launch from then on."""
    six = types.SimpleNamespace(close=lambda: None) if holds else None
    monkeypatch.setattr(server, "_browser_host", "unset")
    monkeypatch.setattr(server, "config", None)
    monkeypatch.setattr(sys, "argv", ["server.py", "--standalone", "--skip-auto-login",
                                      "--port", "8299", "--open"])
    monkeypatch.setattr(server, "_bind_port", lambda *a, **kw: (
        types.SimpleNamespace(close=lambda: None), 8299))
    monkeypatch.setattr(server, "_require_dependencies", lambda **kw: None)
    monkeypatch.setattr(server, "_prepare_agent_comms_env", lambda: None)
    monkeypatch.setattr(server, "_bind_loopback_v6", lambda port, wait_secs=0.0: six)
    monkeypatch.setattr(server, "_serve_splash_until",
                        lambda sock, stop, ready, more: ready.set())
    opened = []
    monkeypatch.setattr(server.webbrowser, "open", opened.append)

    def boom():
        raise _Boom()

    monkeypatch.setattr(server, "build_app", boom)
    with pytest.raises(_Boom):
        server.main()
    assert server._browser_host == where
    assert len(opened) == 1 and opened[0].startswith(f"http://{where}:8299/")


class _Bound(Exception):
    """main() went on to serve, having joined nothing."""


@pytest.mark.parametrize("says", ["localhost", "127.0.0.1"])
@pytest.mark.parametrize("path", ["at once", "after the port was found held"])
def test_main_opens_a_joined_session_where_its_hub_says(monkeypatch, tmp_path,
                                                        capsys, path, says):
    """Both of main's joins: the first look, and the retries once the port
    turns out held (a hub still in its splash at the first)."""
    monkeypatch.setattr(server, "config", None)
    cfg = parse_args(["--cwd", str(tmp_path), "--no-continue", "--open"])
    monkeypatch.setattr(server, "_parse_args_or_report", lambda: cfg)
    hub = {"app": "orchestrator2", "browser_host": says}
    answers = [hub] if path == "at once" else [None, hub]
    monkeypatch.setattr(server, "_probe_hub", lambda port: answers.pop(0))
    monkeypatch.setattr(server, "_launch_into_hub", lambda port, **kw: "s7")
    monkeypatch.setattr(server, "_ensure_logged_in", lambda **kw: None)
    binds = []

    def bind(host, port, **kw):
        binds.append(port)
        if len(binds) > 1:
            raise _Bound()
        return types.SimpleNamespace(close=lambda: None), port + 1    # held

    monkeypatch.setattr(server, "_bind_port", bind)
    monkeypatch.setattr(time, "sleep", lambda s: None)
    opened = []
    monkeypatch.setattr(server.webbrowser, "open", opened.append)
    with pytest.raises(SystemExit) as ei:
        server.main()
    assert ei.value.code == 0
    assert f"session s7 at http://{says}:8420/?rid=s7" in capsys.readouterr().out
    assert len(opened) == 1 and opened[0].startswith(f"http://{says}:8420/?rid=s7&t=")


def test_a_child_that_joined_the_hub_instead_is_no_failure(monkeypatch, capsys):
    """The second launch's child found the first's hub on the port and
    opened its session there: its launch says so, in that line alone -- not
    that the child opened no tab, which it never does, nor its log -- and
    opens that session."""
    opened = []
    monkeypatch.setattr(server.webbrowser, "open", opened.append)
    said = ("2026-12-18 10:00:00 [orchestrator2] INFO: hub probe on port 8420 gave up\n"
            "Joined running orchestrator2 hub on port 8420: session s4 "
            "at http://127.0.0.1:8420/?rid=s4\n(Not opened in a tab; --open does that.)")
    assert server._detached_child_joined(said, 4242, open_browser=True)
    out = capsys.readouterr().out
    assert out == ("Joined running orchestrator2 hub on port 8420: session s4 "
                   "at http://127.0.0.1:8420/?rid=s4\n"), out
    assert len(opened) == 1 and opened[0].startswith("http://127.0.0.1:8420/?rid=s4&t=")
    assert server._detached_child_joined(said, 4242, open_browser=False)
    assert len(opened) == 1
    assert "(Not opened in a tab; --open does that.)" in capsys.readouterr().out


@pytest.mark.parametrize("said", [
    "No session was picked, so nothing was started.",
    "",
    # Only this machine is opened, whatever the child's output holds.
    "Joined running orchestrator2 hub on port 8420: session s4 at http://evil.example/?rid=s4",
])
def test_a_child_that_ended_well_without_joining_joined_nothing(monkeypatch, capsys, said):
    opened = []
    monkeypatch.setattr(server.webbrowser, "open", opened.append)
    assert not server._detached_child_joined(said, 4242, open_browser=True)
    assert capsys.readouterr().out == "" and opened == []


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
    monkeypatch.setattr(server, "_local_connection", _REAL_LOCAL_CONNECTION)
    try:
        assert not server._detached_child_serving(squatter.server_address[1], KEY)
    finally:
        squatter.shutdown()
        squatter.server_close()


def test_nor_a_port_nothing_listens_on(monkeypatch):
    monkeypatch.setattr(server, "_local_connection", _REAL_LOCAL_CONNECTION)
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    assert server._detached_child_serving(port, KEY) is None


def test_nor_a_program_that_accepts_and_says_nothing(monkeypatch):
    monkeypatch.setattr(server, "_local_connection", _REAL_LOCAL_CONNECTION)
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    sock.listen(4)
    try:
        assert server._detached_child_serving(sock.getsockname()[1], KEY) is None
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
    assert headers[b"x-orch2-browser-host"] == b"localhost"
    # Not to a challenge from elsewhere.
    elsewhere = _challenged(mw, client="203.0.113.9")[1]
    assert b"x-orch2-launch-proof" not in elsewhere
    assert b"x-orch2-browser-host" not in elsewhere


def test_a_hub_of_no_launchs_says_nothing_of_where_to_open_it(monkeypatch):
    """Its launches ask its /api/whoami."""
    monkeypatch.setattr(server, "_launch_key", None)
    mw = _ExternalAuthMiddleware(_inner_app, password=None, lan_trust="on",
                                 local_token=b"\x05" * 32)
    assert b"x-orch2-browser-host" not in _challenged(mw)[1]


# ---------------------------------------------------------------------------
# The launch itself (main), with its child made up
# ---------------------------------------------------------------------------

def _detach(monkeypatch, tmp_path, *, exits_at=None, rc=0, said="", serves=None,
            probed=None):
    """Run main() as a --detach launch whose child, made up, ends with *rc*
    at *exits_at* seconds having said *said*, or never ends (None); and
    which proves itself serving on port 8421, the one it was given, saying
    to be opened at *serves*, or never (None).  Time is made up too: each
    wait of the launch's is 0.1 s.  Each port the launch asks is added to
    the list *probed*, if given.  (exit code, the addresses it opened)."""
    monkeypatch.setattr(server, "config", None)
    cfg = parse_args(["--cwd", str(tmp_path), "--detach", "--no-continue"])
    monkeypatch.setattr(server, "_parse_args_or_report", lambda: cfg)
    monkeypatch.setattr(server, "_probe_hub", lambda port: None)
    monkeypatch.setattr(server, "_ensure_logged_in", lambda **kw: None)
    monkeypatch.setattr(server, "_bind_port", lambda host, port, **kw: (
        types.SimpleNamespace(close=lambda: None), 8421))
    clock = [0.0]
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(time, "sleep", lambda s: clock.__setitem__(0, clock[0] + s))

    def serving(port, key):
        if probed is not None:
            probed.append(port)
        return serves if port == 8421 else None

    monkeypatch.setattr(server, "_detached_child_serving", serving)
    files = []

    class _Child:
        pid = 4242

        def __init__(self, argv, **kw):
            kw["stdout"].write(said)
            files.append(kw["stdout"].name)

        def poll(self):
            return rc if exits_at is not None and clock[0] >= exits_at else None

    monkeypatch.setattr(subprocess, "Popen", _Child)
    opened = []
    monkeypatch.setattr(server.webbrowser, "open", opened.append)
    try:
        with pytest.raises(SystemExit) as ei:
            server.main()
    finally:
        for name in files:
            with __import__("contextlib").suppress(OSError):
                os.unlink(name)
    return ei.value.code, opened


def test_the_launch_opens_where_its_child_says(monkeypatch, tmp_path, capsys):
    code, opened = _detach(monkeypatch, tmp_path, serves="127.0.0.1")
    assert code == 0
    assert "orchestrator2 launched on http://127.0.0.1:8421" in capsys.readouterr().out
    assert len(opened) == 1 and opened[0].startswith("http://127.0.0.1:8421/?rid=default&t=")


JOINED = ("2026-12-18 10:00:00 [orchestrator2] INFO: hub probe on port 8420 gave up\n"
          "Joined running orchestrator2 hub on port 8420: session s4 "
          "at http://localhost:8420/?rid=s4\n(Not opened in a tab; --open does that.)\n")


def test_a_child_that_joins_while_its_launch_waits_is_its_join(monkeypatch, tmp_path,
                                                                capsys):
    """Two launches at once: the second's child waits up to _JOIN_WAIT for
    the first's hub to come up from its splash, as any launch that finds its
    port held does, and joins it then; its launch waits for that too, and
    opens the session, rather than say nothing answered."""
    code, opened = _detach(monkeypatch, tmp_path, exits_at=25.0, said=JOINED)
    out = capsys.readouterr().out
    assert code == 0 and "nothing on port" not in out
    assert "session s4 at http://localhost:8420/?rid=s4" in out
    assert "Not opened in a tab" not in out and "INFO" not in out
    assert len(opened) == 1 and opened[0].startswith("http://localhost:8420/?rid=s4&t=")


def test_a_child_that_ends_well_without_joining_failed_to_start(monkeypatch, tmp_path,
                                                                capsys):
    """Only a child that says it joined a hub joined one."""
    code, opened = _detach(monkeypatch, tmp_path, exits_at=1.0,
                           said="No session was picked, so nothing was started.\n")
    err = capsys.readouterr().err
    assert code == 1 and opened == []
    assert "Failed to start (exit 0)" in err and "No session was picked" in err


def test_a_launch_that_cannot_tell_says_what_it_may_be(monkeypatch, tmp_path, capsys):
    """Slow, still joining a hub that took the port, or serving on a port of
    its own: it says so, at an address no other program can hold, and opens
    nothing."""
    code, opened = _detach(monkeypatch, tmp_path)
    out = capsys.readouterr().out
    waited = server._DETACH_START_WAIT + server._JOIN_WAIT
    assert code == 0 and opened == []
    assert f"within {waited:.0f} s" in out and "http://127.0.0.1:8421" in out
    assert "opens its session in the hub there" in out and "port of its own" in out


# ---------------------------------------------------------------------------
# A child on a port of its own: the launch follows it there, once proved
# ---------------------------------------------------------------------------

def _free_port():
    """A port nothing on this machine listens on, as far as it knows now."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _moved(given, port, host="localhost"):
    """What a child given the port *given*, which it found held by something
    that is no hub to join, says up to its "starting on" line, made as main
    makes it, on a port of its own, *port*."""
    return (f"Port {given} in use but couldn't join the hub — starting a separate "
            f"server.\nPort {given} in use — using {port} instead.\n"
            + server._starting_line(f"http://{host}:{port}", None) + "\n")


def _launch(monkeypatch, tmp_path, start):
    """Run main() as a --detach launch for port 8420 that finds it held and
    gives its child a free port instead, on which nothing listens, and asks
    what answers for real
    (_detached_child_serving).  The child is made up: *start*(key, given)
    runs as it starts, with the key the launch handed it in its environment
    and the port it was given, and returns what it says.  By the launch's
    first look the child has deleted the file its output went to, as it does
    once its splash listens (_release_detach_output).  Time is made up: each
    wait of the launch's is 5 s.  A namespace: the exit *code*, the
    addresses *opened*, the records *logged* to the --log-file, the port
    *given*, and whether the child could delete the file (*released*)."""
    got = types.SimpleNamespace(given=_free_port(), released=None, logged=[], opened=[])
    monkeypatch.setattr(server, "config", None)
    cfg = parse_args(["--cwd", str(tmp_path), "--detach", "--no-continue"])
    monkeypatch.setattr(server, "_parse_args_or_report", lambda: cfg)
    monkeypatch.setattr(server, "_probe_hub", lambda port: None)
    monkeypatch.setattr(server, "_ensure_logged_in", lambda **kw: None)
    monkeypatch.setattr(server, "_bind_port", lambda host, port, **kw: (
        types.SimpleNamespace(close=lambda: None), got.given))
    monkeypatch.setattr(server, "_local_connection", _REAL_LOCAL_CONNECTION)
    clock = [0.0]
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(time, "sleep", lambda s: clock.__setitem__(0, clock[0] + 5.0))
    monkeypatch.setattr(server, "_file_log",
                        lambda level, msg, *args: got.logged.append(msg % args))
    monkeypatch.setattr(server.webbrowser, "open", got.opened.append)
    paths = []

    class _Child:
        pid = 4242

        def __init__(self, argv, **kw):
            paths.append(kw["stdout"].name)
            kw["stdout"].write(start(bytes.fromhex(kw["env"][server.LAUNCH_KEY_ENV]),
                                     got.given))
            kw["stdout"].flush()

        def poll(self):
            if got.released is None:
                try:
                    os.unlink(paths[0])
                    got.released = True
                except OSError:
                    got.released = False
            return None

    monkeypatch.setattr(subprocess, "Popen", _Child)
    try:
        with pytest.raises(SystemExit) as ei:
            server.main()
    finally:
        for name in paths:
            with __import__("contextlib").suppress(OSError):
                os.unlink(name)
    got.code = ei.value.code
    return got


@pytest.mark.parametrize("host", ["localhost", "127.0.0.1"])
def test_the_launch_follows_its_child_to_a_port_of_its_own(monkeypatch, tmp_path,
                                                           capsys, host):
    """The port the launch gave its child was taken before the child could
    bind it, by something that is no hub to join: the child serves on a port
    of its own, and says which as it starts.  The launch proves what answers
    there is its child, as it would at the port it gave, and opens it at the
    host the child's proof names -- having read that line though the child
    deleted the file it went to as its splash started to listen.  It says
    why the hub is there, on its console and in the --log-file."""
    splash = {}

    def start(key, given):
        monkeypatch.setattr(server, "_launch_key", key)
        monkeypatch.setattr(server, "_browser_host", host)
        splash["port"], splash["stop"] = _splash()
        return _moved(given, splash["port"], host)

    try:
        got = _launch(monkeypatch, tmp_path, start)
    finally:
        if "stop" in splash:
            splash["stop"]()
    out, port = capsys.readouterr().out, splash["port"]
    assert got.code == 0 and got.released, got
    assert len(got.opened) == 1, got.opened
    assert got.opened[0].startswith(f"http://{host}:{port}/?rid=default&t=")
    assert f"Port {got.given} was busy, so orchestrator2 is on port {port} instead.\n" in out
    assert f"orchestrator2 launched on http://{host}:{port}\n" in out
    # Twice moved: the launch found 8420 held and gave its child another
    # port, which was taken in turn before the child could bind it.
    assert got.logged == [
        f"launch: port 8420 is busy, so the headless server is to start on port "
        f"{got.given} instead",
        f"launch: started a headless server, pid 4242, on port {port}, as port "
        f"{got.given} was busy"], got.logged


@pytest.mark.parametrize("answer", ["as a hub", "with the child's proof for its own port",
                                    "with another launch's child's proof"])
def test_a_port_the_child_names_is_not_opened_unproved(monkeypatch, tmp_path, capsys,
                                                       answer):
    """What a child says is a claim, not proof.  Here what answers on the
    port it names is another program -- answering as a hub would, or with a
    proof that is not its own for that port: the child's for where it was
    reached, passed on, or another launch's child's.  It is sent a challenge
    and nothing else, and nothing is opened; the launch says which port the
    child named."""
    import http.server
    asked, child = [], {}

    class Squatter(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self._answer()

        def do_POST(self):
            self._answer()

        def _answer(self):
            length = int(self.headers.get("Content-Length") or 0)
            asked.append((self.command, self.path, {h.lower() for h in self.headers},
                          self.rfile.read(length)))
            nonce = self.headers.get(server.LOCAL_CHALLENGE_HEADER, "")
            here = self.server.server_address[1]
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            if answer == "with the child's proof for its own port":
                self.send_header(server.LAUNCH_PROOF_HEADER, server._launch_proof(
                    child["key"], nonce, "127.0.0.1", child["given"]))
            elif answer == "with another launch's child's proof":
                self.send_header(server.LAUNCH_PROOF_HEADER, server._launch_proof(
                    b"\x0a" * 32, nonce, "127.0.0.1", here))
            self.send_header(server.BROWSER_HOST_HEADER, "localhost")
            self.end_headers()
            self.wfile.write(b'{"app": "orchestrator2", "pid": 1}')

        def log_message(self, *a):
            pass

    squatter = http.server.HTTPServer(("127.0.0.1", 0), Squatter)
    threading.Thread(target=squatter.serve_forever, daemon=True).start()
    named = squatter.server_address[1]

    def start(key, given):
        child.update(key=key, given=given)
        return _moved(given, named)

    try:
        got = _launch(monkeypatch, tmp_path, start)
    finally:
        squatter.shutdown()
        squatter.server_close()
    out = capsys.readouterr().out
    assert got.code == 0 and got.opened == []
    assert (f"Port {got.given} was busy, and it said it serves on port {named} "
            f"instead, but nothing on port {named} has proved to be it") in out
    assert "no browser was opened" in out and "launched on" not in out
    assert any(f"said port {got.given} was busy and it serves on port {named} instead, "
               "but nothing there proved to be it" in record for record in got.logged)
    # Asked, and sent the challenge alone: no token, no body, nothing else.
    assert asked
    for method, path, headers, body in asked:
        assert (method, path, body) == ("GET", "/api/whoami", b"")
        assert headers == {"host", "accept-encoding", "x-orch2-local-challenge"}, headers


@pytest.mark.parametrize("said", [
    "",
    # Before it moves: the port it was given is held, and no more.
    "Port 8421 in use but couldn't join the hub — starting a separate server.\n",
    # Still writing the line: it names no port yet.
    "Port 8421 in use — using 51234 instead.\norchestrator2 starting on http://localhost:51",
    # The line, for the port it was given.
    "orchestrator2 starting on http://localhost:8421\n",
    # The line's words inside another line.
    "12:00:00 [orchestrator2] INFO: orchestrator2 starting on http://localhost:51234\n",
])
def test_a_child_that_names_no_port_of_its_own_is_asked_where_it_was_told(
        monkeypatch, tmp_path, capsys, said):
    """Until the child says, whole, that it serves on a port of its own, the
    launch asks only the port it gave it; and, nothing proved there, says
    what it said before it could follow a child anywhere."""
    probed = []
    code, opened = _detach(monkeypatch, tmp_path, said=said, probed=probed)
    out = capsys.readouterr().out
    waited = server._DETACH_START_WAIT + server._JOIN_WAIT
    assert code == 0 and opened == []
    assert probed and set(probed) == {8421}
    assert (f"nothing on port 8421 has proved to be it within {waited:.0f} s, so no "
            "browser was opened. If it is only slow, it will be at "
            "http://127.0.0.1:8421.") in out
    assert "serves on a port of its own, which its --log-file names." in out
    assert "51234" not in out


@pytest.mark.parametrize("config_dir", [False, True])
@pytest.mark.parametrize("six,host", [(True, "localhost"), (False, "127.0.0.1")])
def test_what_a_child_on_a_port_of_its_own_says_is_what_its_launch_reads(
        monkeypatch, tmp_path, capsys, config_dir, six, host):
    """The child's side: the port it was given held by something that is no
    hub to join, it serves on one of its own, and the line it prints names
    that port as its launch reads it (_claimed_port), whatever it says
    beside it; and its --log-file says why it is there."""
    import locale
    monkeypatch.setattr(server, "config", None)
    monkeypatch.setattr(server, "_browser_host", "unset")
    monkeypatch.setattr(server, "_launch_key", None)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    args = ["--cwd", str(tmp_path), "--no-continue", "--skip-auto-login", "--port", "8299"]
    if config_dir:
        (tmp_path / "account").mkdir()
        args += ["--config-dir", str(tmp_path / "account")]
    cfg = parse_args(args)
    monkeypatch.setattr(server, "_parse_args_or_report", lambda: cfg)
    monkeypatch.setattr(server, "_probe_hub", lambda port: None)
    binds = iter([8300, 51234])         # the port it was given is held; then its own
    monkeypatch.setattr(server, "_bind_port", lambda host, port, **kw: (
        types.SimpleNamespace(close=lambda: None), next(binds)))
    clock = [0.0]
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(time, "sleep", lambda s: clock.__setitem__(0, clock[0] + s))
    monkeypatch.setattr(server, "_require_dependencies", lambda **kw: None)
    monkeypatch.setattr(server, "_prepare_agent_comms_env", lambda: None)
    sock6 = types.SimpleNamespace(close=lambda: None) if six else None
    monkeypatch.setattr(server, "_bind_loopback_v6", lambda port, wait_secs=0.0: sock6)
    monkeypatch.setattr(server, "_serve_splash_until",
                        lambda sock, stop, ready, more: ready.set())
    logged = []
    monkeypatch.setattr(server, "_file_log",
                        lambda level, msg, *args: logged.append(msg % args))

    def boom():
        raise _Boom()

    monkeypatch.setattr(server, "build_app", boom)
    with pytest.raises(_Boom):
        server.main()
    out = capsys.readouterr().out
    assert f"orchestrator2 starting on http://{host}:51234" in out
    written = out.encode(locale.getpreferredencoding(False), "replace")
    assert server._claimed_port(server._child_said(written)) == 51234
    assert "launch: port 8299 is busy, so this hub serves on port 51234 instead" in logged


@pytest.mark.parametrize("said,port", [
    ("orchestrator2 starting on http://localhost:51234\r\n", 51234),
    ("orchestrator2 starting on http://127.0.0.1:1  (config-dir: C:\\a b)\n", 1),
    ("orchestrator2 starting on http://localhost:0\n", None),
    ("orchestrator2 starting on http://localhost:65536\n", None),
])
def test_only_a_port_there_can_be_is_a_claim(said, port):
    assert server._claimed_port(server._child_said(said.encode("ascii"))) == port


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
