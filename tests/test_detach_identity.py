"""A --detach launch opens the browser only at its own server, and every
launch opens it where the hub says.

It binds the port -- having ridden out one held, as any launch does, joining
the hub that comes up there -- and hands it, and [::1]'s beside it, to the
headless child it starts, which serves them: the port is never let go, so
no other program can take it in between, and the child never ends up on
another port.  The launch hands the child a key of its own too, in its
environment, and opens the browser once what answers proves it holds that
key, for the address the launch asked: the child's startup splash, and the
hub after it, answering a refusal (--lan-trust off) too.

A browser opening localhost tries [::1] first, where another program may
listen if it held that before the hub started: the hub then says to open it
at 127.0.0.1 -- in its /api/whoami, to a launch that joins it, and beside its
launch proof, to the --detach launch that started it -- and every launch
opens the browser where it says.

Everything here is made up but one test's child, a second Python that
serves what it was handed.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import socket
import subprocess
import sys
import threading
import textwrap
import types

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import server                                        # noqa: E402
from config import parse_args                        # noqa: E402
from hubkit import a_hub_clock                       # noqa: E402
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
    (port, stop) -- stop failing when the splash goes on accepting past it,
    as the hand-over's join gives it seconds (_serve_with_uvicorn)."""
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
        assert not thread.is_alive(), "the splash went on accepting past its stop"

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
    monkeypatch.setattr(server, "_open_in_browser", opened.append)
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
    monkeypatch.setattr(server, "_open_in_browser", opened.append)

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

    def bind(host, port, **kw):             # held at main's bind and the wait's first
        binds.append(port)
        if len(binds) > 2:
            raise _Bound()
        raise server.PortUnavailable(port, OSError(10048, "made up: held"))

    monkeypatch.setattr(server, "_bind_port", bind)
    a_hub_clock(monkeypatch, at=0.0, sleep_moves=True)
    opened = []
    monkeypatch.setattr(server, "_open_in_browser", opened.append)
    with pytest.raises(SystemExit) as ei:
        server.main()
    assert ei.value.code == 0
    assert f"session s7 at http://{says}:8420/?rid=s7" in capsys.readouterr().out
    assert len(opened) == 1 and opened[0].startswith(f"http://{says}:8420/?rid=s7&t=")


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

def _free_port():
    """A port nothing on this machine listens on, as far as it knows now."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _detach(monkeypatch, tmp_path, *, exits_at=None, rc=0, said="", serves=None,
            asking=None, held=False, started=None, logged=None, refused=False,
            port_flag=("--port", "8421")):
    """Run main() as a --detach launch given *port_flag* (none: the default
    port), which it binds -- a real socket, on a port of the system's, said
    to be the port asked -- with no [::1] to be had.  With *held*,
    something that is no hub holds the port asked the whole time --
    "made-up.exe (pid 99)" -- and the port the system picks instead is
    8555.  The child,
    made up, ends with *rc* at *exits_at* seconds having said *said*, or
    never ends (None); and proves itself serving on the port it was handed,
    saying to be opened at *serves*, or never (None) -- or as
    *asking*(the made-up clock, [its seconds]) answers each look, if
    given.  With *refused*, the
    spawn refuses to start a child handed sockets, as one refusing the
    handle list does.  Time is made up too, server's clock alone
    (a_hub_clock), which each of the launch's pauses moves by its 0.1 s: one
    that paused on another clock fails at the look after it.  Each child
    started goes in the list *started*, if given, as a
    dict: its command line (``argv``), Popen's arguments (``kw``), the
    launch's socket's handle (``handle``), whether it listened
    (``listening``), and whether the launch had let go of its own copy by
    the child's first look (``let_go``); a spawn refused, as ``{"refused":
    Popen's arguments}``; and each record the launch wrote to its
    --log-file in *logged*.  (exit code, the addresses it opened)."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    sock.listen(8)                          # as _bind_port's does
    monkeypatch.setattr(server, "config", None)
    cfg = parse_args(["--cwd", str(tmp_path), "--detach", "--no-continue", *port_flag])
    monkeypatch.setattr(server, "_parse_args_or_report", lambda: cfg)
    monkeypatch.setattr(server, "_probe_hub", lambda port: None)
    monkeypatch.setattr(server, "_ensure_logged_in", lambda **kw: None)
    monkeypatch.setattr(server, "_port_holder", lambda port: "made-up.exe (pid 99)")
    monkeypatch.setattr(server, "LAUNCH_ERROR_LOG", str(tmp_path / "launch-error.log"))
    monkeypatch.setenv("ORCH2_NO_DIALOG", "1")
    serving = 8555 if held else cfg.port

    def bind(host, port, **kw):
        if held and port == cfg.port:
            raise server.PortUnavailable(port, OSError(10048, "made up: held"))
        return sock, serving

    monkeypatch.setattr(server, "_bind_port", bind)
    monkeypatch.setattr(server, "_bind_loopback_v6", lambda port, wait_secs=0.0: None)
    clock, looked = a_hub_clock(monkeypatch, at=0.0, sleep_moves=True), []

    def look(port, key):
        assert not looked or clock[0] > looked[-1], \
            "the launch paused between looks on a clock other than server's"
        looked.append(clock[0])
        return (asking(clock) if asking else serves) if port == serving else None

    monkeypatch.setattr(server, "_detached_child_serving", look)
    if logged is not None:
        monkeypatch.setattr(server, "_file_log",
                            lambda level, msg, *args: logged.append(msg % args))
    files = []

    class _Child:
        pid = 4242

        def __init__(self, argv, **kw):
            if refused and server.HANDED_SOCKETS_ENV in kw["env"]:
                if started is not None:         # as it was then
                    started.append({"refused": {**kw, "env": dict(kw["env"])}})
                raise OSError("made up: the handle list refused")
            kw["stdout"].write(said)
            files.append(kw["stdout"].name)
            handle = sock.fileno()          # -1: let go of before the child started
            self.child = {"argv": argv, "kw": kw, "handle": handle, "listening": (
                handle != -1 and bool(sock.getsockopt(socket.SOL_SOCKET,
                                                      socket.SO_ACCEPTCONN)))}
            if started is not None:
                started.append(self.child)

        def poll(self):
            self.child.setdefault("let_go", sock.fileno() == -1)
            return rc if exits_at is not None and clock[0] >= exits_at else None

    monkeypatch.setattr(subprocess, "Popen", _Child)
    opened = []
    monkeypatch.setattr(server, "_open_in_browser", opened.append)
    try:
        with pytest.raises(SystemExit) as ei:
            server.main()
    finally:
        for name in files:
            with contextlib.suppress(OSError):
                os.unlink(name)
        sock.close()
    return ei.value.code, opened


def test_the_launch_opens_where_its_child_says(monkeypatch, tmp_path, capsys):
    code, opened = _detach(monkeypatch, tmp_path, serves="127.0.0.1")
    assert code == 0
    assert "orchestrator2 launched on http://127.0.0.1:8421" in capsys.readouterr().out
    assert len(opened) == 1 and opened[0].startswith("http://127.0.0.1:8421/?rid=default&t=")


def test_the_launch_hands_its_child_the_port_it_bound(monkeypatch, tmp_path):
    """Bound and listening, the port is the child's to serve at once -- its
    launch, waiting on it, is no hub to wait out -- by that socket and no
    other: the launch lets go of its own copy, and never of the port."""
    started = []
    code, opened = _detach(monkeypatch, tmp_path, serves="localhost", started=started)
    (child,) = started
    assert code == 0 and len(opened) == 1
    assert child["listening"] and child["let_go"]
    handed = json.loads(child["kw"]["env"][server.HANDED_SOCKETS_ENV])
    assert handed == {"sockets": [child["handle"]]}, handed
    if sys.platform == "win32":
        assert child["kw"]["startupinfo"].lpAttributeList["handle_list"] == [child["handle"]]
    else:
        assert child["kw"]["pass_fds"] == (child["handle"],)
    argv = child["argv"]
    assert argv[argv.index("--port") + 1] == "8421"


def _not_handed(child):
    """Whether *child* (one _detach started) was handed no socket."""
    kw = child["kw"]
    return (server.HANDED_SOCKETS_ENV not in kw["env"] and "pass_fds" not in kw
            and "startupinfo" not in kw)


def test_a_launch_whose_spawn_refuses_the_hand_over_starts_its_child_without_it(
        monkeypatch, tmp_path, caplog):
    """The child binds the port itself (it never moves off it, below), and
    the log says the port is unguarded until then.  (A restart's
    replacement is never started so: tests/test_restart_handover.py.)"""
    started = []
    caplog.set_level(logging.WARNING, logger="orchestrator2")
    code, opened = _detach(monkeypatch, tmp_path, serves="127.0.0.1", started=started,
                           refused=True)
    refused, child = started
    assert code == 0 and len(opened) == 1
    assert server.HANDED_SOCKETS_ENV in refused["refused"]["env"]
    assert _not_handed(child) and child["let_go"]
    assert "could not be started with the port's sockets" in caplog.text
    assert "the port is unguarded" in caplog.text


def test_a_launch_that_cannot_hand_its_sockets_over_starts_its_child_without_them(
        monkeypatch, tmp_path, caplog):
    def cannot(env, socks, **_kw):
        raise OSError("made up: not inheritable")

    monkeypatch.setattr(server, "_inherit_sockets", cannot)
    started = []
    caplog.set_level(logging.WARNING, logger="orchestrator2")
    code, opened = _detach(monkeypatch, tmp_path, serves="127.0.0.1", started=started)
    (child,) = started
    assert code == 0 and len(opened) == 1 and _not_handed(child)
    assert ("could not be started with the port's sockets (made up: not inheritable)"
            in caplog.text)
    assert "the port is unguarded" in caplog.text


def test_a_launch_whose_child_cannot_be_started_at_all_says_so_and_leaves_nothing(
        monkeypatch, tmp_path, capsys, caplog):
    """A spawn that fails without the sockets too -- no such interpreter, say
    -- is a failed start like any other: said, with no traceback, and the
    file the child's output was to go in is not left behind; nor is a port
    said unguarded for a child that never started."""
    files = []
    caplog.set_level(logging.WARNING, logger="orchestrator2")

    def popen(argv, **kw):
        files.append(kw["stdout"].name)
        raise OSError("made up: no such interpreter")

    monkeypatch.setenv("ORCH2_NO_DIALOG", "1")
    monkeypatch.setattr(server, "LAUNCH_ERROR_LOG", str(tmp_path / "launch-error.log"))
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    sock.listen(8)
    monkeypatch.setattr(server, "config", None)
    cfg = parse_args(["--cwd", str(tmp_path), "--detach", "--no-continue", "--port", "8421"])
    monkeypatch.setattr(server, "_parse_args_or_report", lambda: cfg)
    monkeypatch.setattr(server, "_probe_hub", lambda port: None)
    monkeypatch.setattr(server, "_ensure_logged_in", lambda **kw: None)
    monkeypatch.setattr(server, "_bind_port", lambda host, port, **kw: (sock, 8421))
    monkeypatch.setattr(server, "_bind_loopback_v6", lambda port, wait_secs=0.0: None)
    monkeypatch.setattr(subprocess, "Popen", popen)
    try:
        with pytest.raises(SystemExit) as ei:
            server.main()
        kept = sock.fileno() != -1
    finally:
        sock.close()
    err = capsys.readouterr().err
    assert ei.value.code == 1
    assert "the headless server could not be started (made up: no such interpreter)" in err
    assert len(files) == 2, "tried with the sockets, then without"
    assert not any(os.path.exists(name) for name in files), "its output file was left"
    assert not kept, "the launch kept the port it would have handed over"
    assert "unguarded" not in caplog.text


@pytest.mark.parametrize("rc", [0, 1])
def test_a_child_that_ends_before_serving_failed_to_start(monkeypatch, tmp_path,
                                                          capsys, rc):
    """It joins no hub -- the port it serves is the one it was handed -- so
    a child that ends at all, well or not, failed to start."""
    code, opened = _detach(monkeypatch, tmp_path, exits_at=1.0, rc=rc,
                           said="No session was picked, so nothing was started.\n")
    err = capsys.readouterr().err
    assert code == (rc or 1) and opened == []
    assert f"Failed to start (exit {rc})" in err and "No session was picked" in err


def test_a_child_that_never_proves_itself_is_said_and_not_opened(monkeypatch, tmp_path,
                                                                 capsys):
    """Slow or stuck, on a port no other program can hold: said so, at an
    address no other program can hold either, and nothing opened."""
    logged = []
    code, opened = _detach(monkeypatch, tmp_path, logged=logged)
    out = capsys.readouterr().out
    assert code == 0 and opened == []
    assert (f"on port 8421, but has not proved it is serving there within "
            f"{server._DETACH_START_WAIT:.0f} s, so no browser was opened. If it is "
            "only slow, it will be at http://127.0.0.1:8421;") in out
    assert logged == [f"launch: started a headless server, pid 4242, on port 8421, "
                      f"which was not serving after {server._DETACH_START_WAIT:.0f} s"]


def test_a_child_that_served_as_its_launch_was_held_up_past_its_wait_is_opened(
        monkeypatch, tmp_path, capsys):
    """A look begun in time finds the child not serving yet, and the launch
    is then held up past its wait -- a busy machine -- as the child comes
    up: one more look, begun after the wait, finds it, and the browser is
    opened, not "has not proved it is serving there within 20 s"."""
    looks = []

    def asking(clock):
        looks.append(clock[0])
        if len(looks) > 1:
            return "localhost"
        clock[0] += server._DETACH_START_WAIT + 5       # held up past the wait
        return None

    code, opened = _detach(monkeypatch, tmp_path, asking=asking)
    out = capsys.readouterr().out
    assert code == 0 and len(opened) == 1, out
    assert "orchestrator2 launched on http://localhost:8421" in out
    assert len(looks) == 2 and looks[1] - looks[0] > server._DETACH_START_WAIT, looks


def test_a_child_that_ended_during_its_launchs_last_look_failed_to_start(
        monkeypatch, tmp_path, capsys):
    """It ends while the launch looks for it the last time, the wait over:
    it failed to start, and is said so, with what it said -- not taken for
    a child that is only slow, "if it is only slow, it will be at ..."."""
    looks = []

    def asking(clock):
        looks.append(clock[0])
        clock[0] += server._DETACH_START_WAIT + 5 if len(looks) == 1 else 1.0
        return None

    code, opened = _detach(monkeypatch, tmp_path, asking=asking, rc=1,
                           exits_at=server._DETACH_START_WAIT + 5.5,
                           said="made up: it gave up\n")
    err = capsys.readouterr().err
    assert code == 1 and opened == []
    assert "Failed to start (exit 1)" in err and "made up: it gave up" in err, err
    assert len(looks) == 2, looks


def test_a_detach_launch_whose_port_is_held_joins_the_hub_that_comes_up_there(
        monkeypatch, tmp_path, capsys):
    """Two --detach launches a few seconds apart: the first's child holds
    the port but serves only its splash yet, which is no hub to join.  The
    second launch rides that out, as any launch that finds its port held
    does, and joins the hub once it is up -- rather than start a second hub
    on another port, which no later launch would find."""
    monkeypatch.setattr(server, "config", None)
    cfg = parse_args(["--cwd", str(tmp_path), "--detach", "--no-continue",
                      "--port", "8421"])
    monkeypatch.setattr(server, "_parse_args_or_report", lambda: cfg)
    hub = {"app": "orchestrator2", "browser_host": "localhost"}
    answers = [None, None, None, hub]
    monkeypatch.setattr(server, "_probe_hub",
                        lambda port: answers.pop(0) if len(answers) > 1 else answers[0])
    monkeypatch.setattr(server, "_launch_into_hub", lambda port, **kw: "s7")
    monkeypatch.setattr(server, "_ensure_logged_in", lambda **kw: None)

    def held(host, port, **kw):
        raise server.PortUnavailable(port, OSError(10048, "made up: held"))

    monkeypatch.setattr(server, "_bind_port", held)
    a_hub_clock(monkeypatch, at=0.0, sleep_moves=True)
    monkeypatch.setattr(subprocess, "Popen",
                        lambda *a, **kw: pytest.fail("a second hub was started"))
    opened = []
    monkeypatch.setattr(server, "_open_in_browser", opened.append)
    with pytest.raises(SystemExit) as ei:
        server.main()
    assert ei.value.code == 0
    assert "session s7 at http://localhost:8421/?rid=s7" in capsys.readouterr().out
    assert len(opened) == 1 and opened[0].startswith("http://localhost:8421/?rid=s7&t=")


def test_a_detach_launch_whose_port_stays_held_hands_its_child_another(
        monkeypatch, tmp_path, capsys):
    """Held by something that is no hub for as long as a launch waits, the
    default port, on a launch nobody reaches from elsewhere: the launch
    binds a port the system picks, hands its child that one, and says why
    the hub is there and what held its port, on its console and in the
    --log-file."""
    started, logged = [], []
    code, opened = _detach(monkeypatch, tmp_path, serves="127.0.0.1", held=True,
                           started=started, logged=logged, port_flag=())
    out = capsys.readouterr().out
    argv = started[0]["argv"]
    assert code == 0 and argv[argv.index("--port") + 1] == "8555"
    assert ("Port 8420 is busy, held by made-up.exe (pid 99), and no hub of yours "
            "there could be joined, so orchestrator2 starts on port 8555 instead.\n") in out
    assert ("launch: port 8420 is busy, held by made-up.exe (pid 99), and no hub of "
            "yours there could be joined, so the hub serves on port 8555 instead") in logged
    assert len(opened) == 1 and opened[0].startswith("http://127.0.0.1:8555/?rid=default&t=")


def test_a_detach_launch_given_a_busy_port_refuses_naming_what_holds_it(
        monkeypatch, tmp_path, capsys):
    """--port given: a hub on another port is not where it was asked to be,
    so the launch itself refuses, before any child is started, and says
    what holds the port."""
    started = []
    code, opened = _detach(monkeypatch, tmp_path, serves="127.0.0.1", held=True,
                           started=started)
    err = capsys.readouterr().err
    assert code == 1 and started == [] and opened == []
    assert ("Port 8421 is busy, held by made-up.exe (pid 99), and no hub of yours "
            "there could be joined, so orchestrator2 does not start: port 8421 was "
            "given with --port") in err


def _as_child(monkeypatch, tmp_path, *, handed, take=None, bound=None):
    """Run main() as a --detach launch's child for port 8299: holding its
    launch's key, and handed *handed* in its environment (None: nothing),
    which _take_handed_sockets makes *take*.  _bind_port gives *bound*, a
    (socket, port), or raises it if an exception (the port held by
    "made-up.exe (pid 99)"), or fails the test if None.  It asks for no hub on the
    port, nor joins one, whatever happens.  (what it ended with: the
    SystemExit, or None once it went on to build the hub; the sockets it
    served; what it asked _take_handed_sockets)."""
    monkeypatch.setenv(server.LAUNCH_KEY_ENV, KEY.hex())
    if handed is None:
        monkeypatch.delenv(server.HANDED_SOCKETS_ENV, raising=False)
    else:
        monkeypatch.setenv(server.HANDED_SOCKETS_ENV, json.dumps(handed))
    monkeypatch.setattr(server, "config", None)
    monkeypatch.setattr(server, "_launch_key", None)
    monkeypatch.setattr(server, "_browser_host", "unset")
    monkeypatch.setattr(server, "LAUNCH_ERROR_LOG", str(tmp_path / "launch-error.log"))
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setattr(sys, "argv", ["server.py", "--skip-auto-login", "--port", "8299",
                                      "--no-continue"])
    taken = []
    monkeypatch.setattr(server, "_take_handed_sockets",
                        lambda handed, port: taken.append((handed, port)) or take)
    monkeypatch.setattr(server, "_probe_hub",
                        lambda port: pytest.fail("it asked for a hub on its own port"))
    monkeypatch.setattr(server, "_launch_into_hub",
                        lambda *a, **kw: pytest.fail("it joined a hub"))
    def bind(*a, **kw):
        if isinstance(bound, BaseException):
            raise bound
        return bound or pytest.fail("it bound")

    monkeypatch.setattr(server, "_bind_port", bind)
    monkeypatch.setattr(server, "_port_holder", lambda port: "made-up.exe (pid 99)")
    monkeypatch.setattr(server, "_bind_loopback_v6", lambda port, wait_secs=0.0: None)
    monkeypatch.setattr(server, "_require_dependencies", lambda **kw: None)
    monkeypatch.setattr(server, "_prepare_agent_comms_env", lambda: None)
    served = []
    monkeypatch.setattr(server, "_serve_splash_until",
                        lambda sock, stop, ready, more: served.append(sock) or ready.set())

    def boom():
        raise _Boom()

    monkeypatch.setattr(server, "build_app", boom)
    try:
        server.main()
    except _Boom:
        return None, served, taken
    except SystemExit as exc:
        return exc, served, taken
    pytest.fail("main returned")


def test_a_detach_child_serves_the_port_its_launch_handed_it(monkeypatch, tmp_path):
    """main, as the child: it asks no hub on the port -- what answers there
    is itself -- binds nothing, and serves what it was handed."""
    four = types.SimpleNamespace(close=lambda: None)
    ended, served, taken = _as_child(monkeypatch, tmp_path, handed={"sockets": [1]},
                                     take=(four, None))
    assert ended is None and taken == [({"sockets": [1]}, 8299)] and served == [four]


@pytest.mark.parametrize("handed", [{"sockets": [1]}, None],
                         ids=["handed what it cannot take", "handed nothing"])
def test_a_detach_child_without_its_sockets_binds_the_port_again(monkeypatch, tmp_path,
                                                                handed):
    """Where its launch could not hand the port over, or it could not take
    what was handed: it binds that port itself, joining no hub there."""
    four = types.SimpleNamespace(close=lambda: None)
    ended, served, _taken = _as_child(monkeypatch, tmp_path, handed=handed,
                                      bound=(four, 8299))
    assert ended is None and served == [four]


@pytest.mark.parametrize("handed", [{"sockets": [1]}, None],
                         ids=["handed what it cannot take", "handed nothing"])
def test_a_detach_child_whose_port_is_held_stops(monkeypatch, tmp_path, capsys, handed):
    """Held meanwhile: it serves no other port, nor joins the hub there --
    its launch opens that port alone, and would say it failed to start, or
    give an address nothing serves -- but stops, saying why and what holds
    it, which its launch relays."""
    ended, served, _taken = _as_child(
        monkeypatch, tmp_path, handed=handed,
        bound=server.PortUnavailable(8299, OSError(10048, "made up: held")))
    assert ended is not None and ended.code == 1 and served == []
    assert ("Port 8299, which this server's --detach launch bound for it, is busy, held "
            "by made-up.exe (pid 99), so it does not start") in capsys.readouterr().err


#: A --detach launch's child, as far as serving goes: takes what its launch
#: handed it, as main does, says how many sockets that was, and serves its
#: startup splash there, which proves it holds the launch's key.
CHILD = textwrap.dedent("""
    import os, sys, threading
    sys.path.insert(0, {root!r})
    import server

    port = int(sys.argv[1])
    server._launch_key = bytes.fromhex(os.environ.pop(server.LAUNCH_KEY_ENV))
    handed = server._handed_sockets_in_env()
    socks = server._take_handed_sockets(handed, port) if handed else None
    if not socks:
        sys.exit("nothing was handed over")
    four, six = socks
    with open(sys.argv[2], "w", encoding="utf-8") as f:
        f.write(str(1 + (six is not None)))
    server._browser_host = "localhost" if six is not None else "127.0.0.1"
    stop, ready = threading.Event(), threading.Event()
    threading.Thread(target=server._serve_splash_until,
                     args=(four, stop, ready, (six,) if six is not None else ())).start()
    ready.wait(10)
    server._release_detach_output()
""")


def test_the_port_is_never_free_from_the_launchs_bind_to_its_child_serving(
        monkeypatch, tmp_path, capsys):
    """For real: the launch binds the port, and [::1]'s where it can, and
    hands them to its child -- a second Python -- which serves them.  A
    probe binding the port as another program would never can, from the
    launch's bind on; and the launch opens the browser there once the child
    proves itself, at the host its proof names."""
    from tests.test_restart_handover import _probing
    script, said = tmp_path / "child.py", tmp_path / "said.txt"
    script.write_text(CHILD.format(root=ROOT), encoding="utf-8")
    monkeypatch.setattr(server, "config", None)
    cfg = parse_args(["--cwd", str(tmp_path), "--detach", "--no-continue",
                      "--port", str(_free_port())])
    monkeypatch.setattr(server, "_parse_args_or_report", lambda: cfg)
    monkeypatch.setattr(server, "_probe_hub", lambda port: None)
    monkeypatch.setattr(server, "_ensure_logged_in", lambda **kw: None)
    monkeypatch.setattr(server, "_local_connection", _REAL_LOCAL_CONNECTION)
    monkeypatch.setattr(server, "_detach_child_argv", lambda argv, cfg, port: [
        sys.executable, str(script), str(port), str(said)])
    real_bind, probes, frees, bound = server._bind_port, contextlib.ExitStack(), [], []

    def bind(host, port, **kw):
        got = real_bind("127.0.0.1", port, **kw)    # this machine's alone: no firewall asks
        bound.append(got[1])
        frees.append(probes.enter_context(_probing(got[1])))
        return got

    monkeypatch.setattr(server, "_bind_port", bind)
    real_six, six = server._bind_loopback_v6, []
    monkeypatch.setattr(server, "_bind_loopback_v6",
                        lambda port, wait_secs=0.0: six.append(real_six(port)) or six[-1])
    real_popen, children = subprocess.Popen, []
    monkeypatch.setattr(subprocess, "Popen",
                        lambda *a, **kw: children.append(real_popen(*a, **kw)) or children[-1])
    opened = []
    monkeypatch.setattr(server, "_open_in_browser", opened.append)
    try:
        with pytest.raises(SystemExit) as ei:
            server.main()
    finally:
        probes.close()
        for child in children:                      # ours: started just above
            with contextlib.suppress(Exception):
                child.kill()
                child.wait(10)
    out = capsys.readouterr()
    assert len(six) == 1, "[::1] was not bound to be handed over"
    host = "localhost" if six[0] is not None else "127.0.0.1"
    assert ei.value.code == 0, out
    assert len(opened) == 1, out
    assert opened[0].startswith(f"http://{host}:{bound[0]}/?rid=default&t="), opened
    assert not any(free.is_set() for free in frees), "another program could have taken the port"
    assert said.read_text(encoding="utf-8") == ("2" if host == "localhost" else "1")


@pytest.mark.parametrize("detach_child", [True, False],
                         ids=["a --detach child", "any launch"])
def test_a_launch_prints_what_its_code_page_lacks_escaped(monkeypatch, tmp_path,
                                                          detach_child):
    """A --detach child's stdout is a file, and any launch's may be (or a
    pipe, or the null device), in the code page's encoding (cp1252 here): a
    session's title it prints in another script is escaped, as stderr
    escapes it, rather than end it before it serves.  The child's is
    line-buffered too, so that a notice lands before a traceback after it."""
    import io
    out = io.TextIOWrapper(io.BytesIO(), encoding="cp1252")
    monkeypatch.setattr(sys, "stdout", out)
    if detach_child:
        monkeypatch.setenv(server.DETACH_OUTPUT_ENV, str(tmp_path / "out.log"))
    else:
        monkeypatch.delenv(server.DETACH_OUTPUT_ENV, raising=False)
    monkeypatch.setattr(server, "_launch_key", None)
    monkeypatch.setattr(server, "_parse_args_or_report",
                        lambda: (_ for _ in ()).throw(SystemExit(0)))
    with pytest.raises(SystemExit):
        server.main()
    print("Resuming the session titled 日本語の会話 — as it was.")
    out.flush()
    assert out.line_buffering == detach_child
    assert out.buffer.getvalue().replace(b"\r\n", b"\n") == (
        b"Resuming the session titled \\u65e5\\u672c\\u8a9e\\u306e\\u4f1a\\u8a71 "
        b"\x97 as it was.\n")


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
